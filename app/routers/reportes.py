from fastapi import APIRouter, Depends, Query, Response, HTTPException
from sqlalchemy import Float, and_, case, cast, null
from sqlmodel import Session, select, func
from app.core.auth import ahora_utc
from app.core.config import settings
from app.db.session import get_session
from openpyxl.utils import get_column_letter
from typing import Literal, Optional, List
from pydantic import BaseModel
import pandas as pd
import math
from io import BytesIO
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from fastapi.responses import StreamingResponse
from app.core.pagination import Page
from app.schemas.inventory import StockItem
from app.models.inventory import Movimiento, TipoMovimiento, Producto, Periodo, Semana, TipoDestino

# --- IMPORTANTE: Importamos el servicio que creamos para generar el PDF ---
# Si aún no has creado el archivo en app/services/pdf_service.py, esto dará error.
from app.services.pdf_service import generar_pdf_entrega

router = APIRouter(prefix="/reportes", tags=["Reportes e Indicadores"])

# Situación del saldo de un producto
EstadoStock = Literal["disponible", "bajo", "agotado", "negativo"]

def ahora_local() -> datetime:
    return ahora_utc().replace(tzinfo=timezone.utc).astimezone(ZoneInfo(settings.ZONA_HORARIA))

class DatosActaGlobal(BaseModel):
    folio_id: str
    project_name: str
    responsable_entrega_nombre: str
    responsable_entrega_cargo: str
    responsable_recibe_nombre: str
    responsable_recibe_cargo: str
    # Filtros para que el backend busque TODO
    search: Optional[str] = None
    categoria: Optional[str] = None
    periodo_id: Optional[int] = None
    estado: Optional[EstadoStock] = None

def consulta_productos(
    search: Optional[str], categoria: Optional[str], periodo_id: Optional[int], estado: Optional[EstadoStock] = None
):
    """Filtros comunes del tablero, el Excel y el acta. Devuelve (consulta, columna con el saldo)."""
    con_signo = case((Movimiento.tipo == TipoMovimiento.ENTRADA, Movimiento.cantidad), else_=-Movimiento.cantidad)
    saldos = select(Movimiento.producto_id, func.sum(con_signo).label("saldo")).group_by(Movimiento.producto_id)
    if periodo_id:
        saldos = saldos.where(Movimiento.periodo_id == periodo_id)
    saldos = saldos.subquery()
    saldo = func.coalesce(saldos.c.saldo, 0)

    query = select(Producto).outerjoin(saldos, saldos.c.producto_id == Producto.id)
    if search:
        query = query.where(Producto.nombre.ilike(f"%{search}%"))
    if categoria and categoria != 'all':
        query = query.where(Producto.categoria == categoria)
    if estado:
        query = query.where(condicion_estado(saldo, estado, minimo_aplicable(periodo_id)))
    return query, saldo

def presentacion(prod: Producto) -> dict:
    return {
        "unidad": prod.unidad, "contenido": prod.contenido,
        "contenido_medida": prod.contenido_medida, "empaques": prod.empaques,
    }

def minimo_aplicable(periodo_id: Optional[int]):
    """El mínimo se compara con las existencias reales, no con el saldo de un solo periodo."""
    return cast(null(), Float) if periodo_id else Producto.stock_minimo

def condicion_estado(saldo, estado: EstadoStock, minimo):
    # El margen evita que la imprecisión de los decimales cuente como saldo
    margen = 0.0001
    return {
        "disponible": saldo > margen,
        "bajo": and_(saldo > margen, saldo <= minimo), # También cuenta como disponible
        "negativo": saldo < -margen,
        "agotado": saldo.between(-margen, margen),
    }[estado]

def saldos_iniciales(session: Session, periodo_id: int, producto_ids: List[int]) -> dict:
    """Saldo con el que cada producto llega al periodo: la suma de todos los periodos anteriores."""
    periodos = session.exec(select(Periodo.id).order_by(Periodo.fecha_inicio, Periodo.id)).all()
    if periodo_id not in periodos:
        return {}
    anteriores = periodos[:periodos.index(periodo_id)]
    con_signo = case((Movimiento.tipo == TipoMovimiento.ENTRADA, Movimiento.cantidad), else_=-Movimiento.cantidad)
    return dict(session.exec(
        select(Movimiento.producto_id, func.sum(con_signo))
        .where(Movimiento.periodo_id.in_(anteriores), Movimiento.producto_id.in_(producto_ids))
        .group_by(Movimiento.producto_id)
    ).all())

def totales_por_producto_y_periodo(
    session: Session,
    periodo_id: Optional[int] = None,
    producto_ids: Optional[List[int]] = None
) -> dict:
    """Suma las cantidades en una sola consulta: {(producto_id, periodo_id, tipo): total}."""
    query = select(
        Movimiento.producto_id, Movimiento.periodo_id, Movimiento.tipo, func.sum(Movimiento.cantidad)
    ).group_by(Movimiento.producto_id, Movimiento.periodo_id, Movimiento.tipo)
    if periodo_id:
        query = query.where(Movimiento.periodo_id == periodo_id)
    if producto_ids is not None:
        query = query.where(Movimiento.producto_id.in_(producto_ids))
    return {(prod, per, tipo): total for prod, per, tipo, total in session.exec(query).all()}

# 1. Endpoint para saber el STOCK ACTUAL de un producto
@router.get("/inventario-paginado", response_model=Page[StockItem])
def reporte_inventario_paginado(
    session: Session = Depends(get_session),
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    search: Optional[str] = None
):
    # A. Query Base sobre PRODUCTOS
    query = select(Producto)
    
    if search:
        query = query.where(Producto.nombre.ilike(f"%{search}%"))
        
    # B. Paginación Manual (Porque necesitamos calcular stock después)
    total_count = session.exec(select(func.count()).select_from(query.subquery())).one()
    
    offset = (page - 1) * limit
    total_pages = math.ceil(total_count / limit)
    
    productos_pagina = session.exec(query.offset(offset).limit(limit)).all()
    
    # C. Calcular Stock para estos productos
    reporte_data = []
    
    for prod in productos_pagina:
        entradas = session.exec(select(func.sum(Movimiento.cantidad)).where(
            Movimiento.producto_id == prod.id,
            Movimiento.tipo == TipoMovimiento.ENTRADA
        )).one() or 0
        
        salidas_rutas = session.exec(select(func.sum(Movimiento.cantidad)).where(
            Movimiento.producto_id == prod.id,
            Movimiento.tipo == TipoMovimiento.SALIDA,
            Movimiento.destino_tipo == TipoDestino.RUTA
        )).one() or 0
        
        salidas_terceros = session.exec(select(func.sum(Movimiento.cantidad)).where(
            Movimiento.producto_id == prod.id,
            Movimiento.tipo == TipoMovimiento.SALIDA,
            Movimiento.destino_tipo == TipoDestino.TERCERO
        )).one() or 0
        
        total_salidas = salidas_rutas + salidas_terceros
        stock = entradas - total_salidas
        
        reporte_data.append(StockItem(
            producto_id=prod.id,
            nombre=prod.nombre,
            categoria=prod.categoria,
            total_entradas=entradas,
            total_salidas=salidas_rutas,
            stock_actual=stock,
            total_terceros=salidas_terceros
        ))
        
    # D. Retornar estructura Page
    return Page(
        data=reporte_data,
        total=total_count,
        page=page,
        limit=limit,
        total_pages=total_pages
    )

# 2. Dashboard Normal (Lista simple o filtrada por semana)
@router.get("/dashboard/{periodo_id}")
def reporte_dashboard_periodo(
    periodo_id: int, 
    semana_id: Optional[int] = None, 
    session: Session = Depends(get_session)
):
    productos = session.exec(select(Producto)).all()
    reporte = []
    
    for prod in productos:
        query_entradas = select(func.sum(Movimiento.cantidad)).where(
            Movimiento.producto_id == prod.id,
            Movimiento.periodo_id == periodo_id,
            Movimiento.tipo == TipoMovimiento.ENTRADA
        )
        
        query_salidas = select(func.sum(Movimiento.cantidad)).where(
            Movimiento.producto_id == prod.id,
            Movimiento.periodo_id == periodo_id,
            Movimiento.tipo == TipoMovimiento.SALIDA
        )

        if semana_id:
            query_entradas = query_entradas.where(Movimiento.semana_id == semana_id)
            query_salidas = query_salidas.where(Movimiento.semana_id == semana_id)

        total_entradas = session.exec(query_entradas).one() or 0
        total_salidas = session.exec(query_salidas).one() or 0
        balance = total_entradas - total_salidas
        
        if total_entradas > 0 or total_salidas > 0:
            reporte.append({
                "producto_id": prod.id,
                "producto_nombre": prod.nombre,
                "categoria": prod.categoria,
                "entradas": total_entradas,
                "salidas": total_salidas,
                "balance": balance
            })
            
    return reporte

# MATRIZ GLOBAL (TODOS LOS PERIODOS)
@router.get("/dashboard/matrix/global")
def reporte_matrix_global(
    session: Session = Depends(get_session),
    page: int = Query(1, ge=1),
    limit: int = Query(10, ge=1, le=100),
    search: Optional[str] = None,
    categoria: Optional[str] = None,
    periodo_id: Optional[int] = None,
    estado: Optional[EstadoStock] = None
):
    # A. Obtener Headers (Periodos)
    query_periodos = select(Periodo).order_by(Periodo.fecha_inicio)
    if periodo_id:
        query_periodos = query_periodos.where(Periodo.id == periodo_id)
    
    periodos = session.exec(query_periodos).all()
    
    # B. Paginar las Filas (Productos)
    query_prod, _ = consulta_productos(search, categoria, periodo_id, estado)
    
    total_count = session.exec(select(func.count()).select_from(query_prod.subquery())).one()
    
    total_pages = math.ceil(total_count / limit) if limit > 0 else 1
    offset = (page - 1) * limit
    
    productos_pagina = session.exec(query_prod.order_by(Producto.id).offset(offset).limit(limit)).all()
    
    # C. Construir la data
    totales = totales_por_producto_y_periodo(session, periodo_id, [p.id for p in productos_pagina])
    matrix = []
    
    for prod in productos_pagina:
        fila = {
            "producto_id": prod.id,
            "nombre": prod.nombre,
            "categoria": prod.categoria,
            **presentacion(prod),
            "stock_minimo": prod.stock_minimo,
            "periodos": {},
            "global": {"entradas": 0, "salidas": 0, "balance": 0} 
        }
        
        g_in = 0
        g_out = 0
        
        for per in periodos:
            t_in = totales.get((prod.id, per.id, TipoMovimiento.ENTRADA), 0)
            t_out = totales.get((prod.id, per.id, TipoMovimiento.SALIDA), 0)
            
            fila["periodos"][per.id] = { "entradas": t_in, "salidas": t_out, "balance": t_in - t_out }
            g_in += t_in
            g_out += t_out

        fila["global"] = { "entradas": g_in, "salidas": g_out, "balance": g_in - g_out }
        matrix.append(fila)
    # Cuántos productos hay en cada situación, sin aplicar el filtro de estado
    query_todos, saldo = consulta_productos(search, categoria, periodo_id)
    todos = query_todos.with_only_columns(
        saldo.label("saldo"), minimo_aplicable(periodo_id).label("minimo")
    ).subquery()
    estados = ("disponible", "bajo", "agotado", "negativo")
    conteo = session.exec(select(
        func.count(), *[func.count(case((condicion_estado(todos.c.saldo, e, todos.c.minimo), 1))) for e in estados]
    ).select_from(todos)).one()
            
    return {
        "resumen": dict(zip(("total", *estados), conteo)),
        "headers": [{"id": p.id, "nombre": p.nombre} for p in periodos],
        "data": matrix,
        "pagination": {
            "total": total_count,
            "page": page,
            "limit": limit,
            "total_pages": total_pages
        }
    }
    
# 3. MATRIZ SEMANAL POR PERIODO
@router.get("/dashboard/matrix/{periodo_id}")
def reporte_matrix_semanal(
    periodo_id: int, 
    session: Session = Depends(get_session),
    page: int = Query(1, ge=1),
    limit: int = Query(10, ge=1, le=100)
):
    # A. Obtener Headers (Semanas)
    semanas = session.exec(select(Semana).where(Semana.periodo_id == periodo_id).order_by(Semana.numero)).all()
    
    # --- DATOS COMPLETOS DE RUTAS Y TERCEROS (SIN PAGINACIÓN) ---
    todas_rutas = {}
    todos_terceros = {}
    
    # Mapear semana_id a numero de semana
    semana_id_a_numero = {s.id: s.numero for s in semanas}
    primera_semana = semanas[0].numero if semanas else 1
    
    movs_periodo_todos = session.exec(select(Movimiento).where(
        Movimiento.periodo_id == periodo_id,
        Movimiento.tipo == TipoMovimiento.SALIDA
    )).all()
    
    productos_por_id = {p.id: p for p in session.exec(select(Producto)).all()}
    
    for m in movs_periodo_todos:
        prod = productos_por_id.get(m.producto_id)
        nombre_prod = prod.nombre if prod else 'Desconocido'
        cat_prod = prod.categoria if prod else 'desconocido'
        
        # Determinar semana: si tiene semana_id usar esa, sino semana 1
        num_semana = semana_id_a_numero.get(m.semana_id, primera_semana) if m.semana_id else primera_semana
        
        if m.destino_tipo == TipoDestino.RUTA and m.ruta_nombre:
            if m.ruta_nombre not in todas_rutas:
                todas_rutas[m.ruta_nombre] = {}
            if num_semana not in todas_rutas[m.ruta_nombre]:
                todas_rutas[m.ruta_nombre][num_semana] = []
            todas_rutas[m.ruta_nombre][num_semana].append({
                "producto": nombre_prod,
                "categoria": cat_prod,
                "cantidad": m.cantidad
            })
        elif m.destino_tipo == TipoDestino.TERCERO and m.nota_terceros:
            if m.nota_terceros not in todos_terceros:
                todos_terceros[m.nota_terceros] = {}
            if num_semana not in todos_terceros[m.nota_terceros]:
                todos_terceros[m.nota_terceros][num_semana] = []
            todos_terceros[m.nota_terceros][num_semana].append({
                "producto": nombre_prod,
                "categoria": cat_prod,
                "cantidad": m.cantidad
            })
    # -----------------------------------------------------------
    
    # B. Paginar Productos
    query_prod = select(Producto)
    total_count = session.exec(select(func.count()).select_from(query_prod.subquery())).one()
    total_pages = math.ceil(total_count / limit)
    offset = (page - 1) * limit
    
    productos_pagina = session.exec(query_prod.order_by(Producto.id).offset(offset).limit(limit)).all()
    
    # C. Construir Data
    matrix = []
    
    # Obtener todas las rutas únicas del periodo para el header
    rutas_periodo = session.exec(
        select(Movimiento.ruta_nombre).where(
            Movimiento.periodo_id == periodo_id,
            Movimiento.destino_tipo == TipoDestino.RUTA,
            Movimiento.ruta_nombre.isnot(None)
        ).distinct()
    ).all()
    
    terceros_periodo = session.exec(
        select(Movimiento.nota_terceros).where(
            Movimiento.periodo_id == periodo_id,
            Movimiento.destino_tipo == TipoDestino.TERCERO,
            Movimiento.nota_terceros.isnot(None)
        ).distinct()
    ).all()
    
    movs_por_producto = {p.id: [] for p in productos_pagina}
    iniciales = saldos_iniciales(session, periodo_id, list(movs_por_producto))
    for m in session.exec(select(Movimiento).where(
        Movimiento.periodo_id == periodo_id,
        Movimiento.producto_id.in_(list(movs_por_producto))
    ).order_by(Movimiento.id)).all():
        movs_por_producto[m.producto_id].append(m)
    
    for prod in productos_pagina:
        fila = {
            "producto_id": prod.id,
            "nombre": prod.nombre,
            "categoria": prod.categoria,
            **presentacion(prod),
            "semanas": {},
            "resumen": {"entradas": 0, "salidas": 0, "balance": 0},
            "rutas": {},
            "terceros": {}
        }
        
        movs_periodo = movs_por_producto[prod.id]

        t_in = sum(m.cantidad for m in movs_periodo if m.tipo == TipoMovimiento.ENTRADA)
        t_out = sum(m.cantidad for m in movs_periodo if m.tipo == TipoMovimiento.SALIDA)
        inicial = iniciales.get(prod.id, 0)
        fila["resumen"] = {
            "inicial": inicial, "entradas": t_in, "salidas": t_out,
            "balance": t_in - t_out, "final": inicial + t_in - t_out
        }

        # Si hay semanas, distribuir por semana
        if semanas:
            primera_sem_id = semanas[0].id
            
            for sem in semanas:
                # Granos: pueden tener semana_id=NULL o algún número
                # Si tiene semana_id = NULL, va a la primera semana
                # Si tiene semana_id = X, va a esa semana
                if prod.categoria == 'grano':
                    movs_semana = [m for m in movs_periodo if m.semana_id is None or m.semana_id == sem.id]
                else:
                    # Galeria/Aseo: tienen semana_id específica
                    movs_semana = [m for m in movs_periodo if m.semana_id == sem.id]

                val_in = sum(m.cantidad for m in movs_semana if m.tipo == TipoMovimiento.ENTRADA)
                val_out = sum(m.cantidad for m in movs_semana if m.tipo == TipoMovimiento.SALIDA)
                
                detalles_rutas = {} 
                detalles_terceros = {}
                for m in movs_semana:
                    if m.tipo == TipoMovimiento.SALIDA:
                        if m.destino_tipo == TipoDestino.RUTA and m.ruta_nombre:
                            detalles_rutas[m.ruta_nombre] = detalles_rutas.get(m.ruta_nombre, 0) + m.cantidad
                        elif m.destino_tipo == TipoDestino.TERCERO and m.nota_terceros:
                            detalles_terceros[m.nota_terceros] = detalles_terceros.get(m.nota_terceros, 0) + m.cantidad

                fila["semanas"][sem.numero] = { "entradas": val_in, "salidas": val_out, "rutas": detalles_rutas, "terceros": detalles_terceros }
        
        # Siempre calcular rutas y terceros directamente del periodo (para cuando no hay semanas O para completar datos)
        for m in movs_periodo:
            if m.tipo == TipoMovimiento.SALIDA:
                if m.destino_tipo == TipoDestino.RUTA and m.ruta_nombre:
                    fila["rutas"][m.ruta_nombre] = fila["rutas"].get(m.ruta_nombre, 0) + m.cantidad
                elif m.destino_tipo == TipoDestino.TERCERO and m.nota_terceros:
                    fila["terceros"][m.nota_terceros] = fila["terceros"].get(m.nota_terceros, 0) + m.cantidad
            
        matrix.append(fila)
        
    return {
        "semanas_header": [s.numero for s in semanas] if semanas else [],
        "rutas_header": [r for r in rutas_periodo if r],
        "terceros_header": [t for t in terceros_periodo if t],
        "data": matrix,
        "rutas_completas": todas_rutas,
        "terceros_completos": todos_terceros,
        "pagination": {
            "total": total_count,
            "page": page,
            "limit": limit,
            "total_pages": total_pages
        }
    }

# 4. Reporte Consumo Ruta
@router.get("/consumo-ruta")
def reporte_consumo_ruta(
    ruta_nombre: str, 
    periodo_id: int, 
    semana_id: int = None, 
    session: Session = Depends(get_session)
):
    query = select(Movimiento.producto_id, func.sum(Movimiento.cantidad).label("total_gastado"))\
        .where(
            Movimiento.tipo == TipoMovimiento.SALIDA,
            Movimiento.ruta_nombre == ruta_nombre,
            Movimiento.periodo_id == periodo_id
        )\
        .group_by(Movimiento.producto_id)

    if semana_id:
        query = query.where(Movimiento.semana_id == semana_id)

    resultados = session.exec(query).all()

    reporte = []
    for prod_id, total in resultados:
        nombre_prod = session.get(Producto, prod_id).nombre
        reporte.append({
            "producto": nombre_prod,
            "cantidad_gastada": total
        })

    return {
        "ruta": ruta_nombre,
        "periodo_id": periodo_id,
        "semana_id": semana_id,
        "detalle": reporte
    }
    
@router.get("/exportar-excel")
def exportar_inventario_excel(
    session: Session = Depends(get_session),
    search: Optional[str] = None,
    categoria: Optional[str] = None,
    periodo_id: Optional[int] = None,
    estado: Optional[EstadoStock] = None
):
    # 1. Obtener Periodos
    query_periodos = select(Periodo).order_by(Periodo.fecha_inicio)
    if periodo_id:
        query_periodos = query_periodos.where(Periodo.id == periodo_id)
    periodos = session.exec(query_periodos).all()

    # 2. Obtener Productos
    query_prod, _ = consulta_productos(search, categoria, periodo_id, estado)
    productos = session.exec(query_prod.order_by(Producto.id)).all()
    
    totales = totales_por_producto_y_periodo(session, periodo_id)
    data_para_excel = []
    
    for prod in productos:
        fila = {
            "ID": prod.id,
            "Producto": prod.nombre,
            "Categoría": prod.categoria.capitalize(),
        }
        
        balance_global = 0
        g_in = 0
        g_out = 0
        
        for per in periodos:
            t_in = totales.get((prod.id, per.id, TipoMovimiento.ENTRADA), 0)
            t_out = totales.get((prod.id, per.id, TipoMovimiento.SALIDA), 0)
            
            balance = t_in - t_out
            g_in += t_in
            g_out += t_out
            balance_global += balance
            
            fila[f"{per.nombre} (Ent)"] = t_in
            fila[f"{per.nombre} (Sal)"] = t_out
            fila[f"{per.nombre} (Balance)"] = balance

        fila["Total Entradas"] = g_in
        fila["Total Salidas"] = g_out
        fila["Balance Total"] = balance_global
        
        data_para_excel.append(fila)

    # 3. Generar Excel
    df = pd.DataFrame(data_para_excel)
    output = BytesIO()
    
    if df.empty:
        df = pd.DataFrame(columns=["ID", "Producto", "Mensaje"])
        df.loc[0] = ["-", "-", "No se encontraron datos con los filtros aplicados"]

    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='Inventario Filtrado')
        
        worksheet = writer.sheets['Inventario Filtrado']
        
        for idx, col in enumerate(df.columns):
            max_len = 0
            if not df.empty:
                series_len = df[col].astype(str).map(len).max()
                if pd.isna(series_len): series_len = 0
                max_len = max(series_len, len(str(col))) + 2
            else:
                max_len = len(str(col)) + 5
            
            final_width = min(max_len, 50) 
            col_letter = get_column_letter(idx + 1) 
            worksheet.column_dimensions[col_letter].width = final_width

    output.seek(0)

    headers = {
        'Content-Disposition': 'attachment; filename="Reporte_Inventario.xlsx"'
    }
    return StreamingResponse(output, headers=headers, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

@router.post("/descargar-acta-pdf")
def descargar_acta_entrega(
    datos: DatosActaGlobal,
    session: Session = Depends(get_session)
):
    """
    Recibe filtros, recalcula todo el inventario (SIN paginación) y genera el PDF.
    """
    try:
        # --- A. LÓGICA DE BÚSQUEDA (Copia de Matrix Global pero SIN LIMIT/OFFSET) ---
        
        # 1. Obtener Periodos
        query_periodos = select(Periodo).order_by(Periodo.fecha_inicio)
        if datos.periodo_id and datos.periodo_id != 0: # Asumiendo que 0 o None es 'todos'
            query_periodos = query_periodos.where(Periodo.id == datos.periodo_id)
        periodos = session.exec(query_periodos).all()
        
        # 2. Obtener TODOS los Productos filtrados
        query_prod, _ = consulta_productos(datos.search, datos.categoria, datos.periodo_id, datos.estado)
            
        # ¡AQUÍ ESTÁ LA CLAVE! -> .all() sin .limit() ni .offset()
        todos_productos = session.exec(query_prod.order_by(Producto.nombre)).all()
        
        # --- B. CALCULAR SALDOS ---
        totales = totales_por_producto_y_periodo(session, datos.periodo_id)
        items_para_pdf = []
        
        for prod in todos_productos:
            g_in = 0
            g_out = 0
            
            # Sumamos movimientos de los periodos seleccionados
            for per in periodos:
                t_in = totales.get((prod.id, per.id, TipoMovimiento.ENTRADA), 0)
                t_out = totales.get((prod.id, per.id, TipoMovimiento.SALIDA), 0)
                
                g_in += t_in
                g_out += t_out

            balance = g_in - g_out
            
            # Agregamos a la lista solo si quieres mostrar todo, 
            # o podrías filtrar los que tienen movimiento (opcional)
            items_para_pdf.append({
                "ref": str(prod.id),
                "description": prod.nombre,
                "quantity": balance,
                "status": f"Ent: {g_in} | Sal: {g_out}"
            })

        # --- C. PREPARAR DATOS PARA JINJA ---
        data_dict = datos.model_dump()
        data_dict["items"] = items_para_pdf # Inyectamos la lista calculada
        data_dict["date"] = ahora_local().strftime("%d/%m/%Y")
        
        # --- D. GENERAR PDF ---
        pdf_bytes = generar_pdf_entrega(data_dict)
        
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="Acta_Global_{datos.folio_id}.pdf"'
            }
        )
    except Exception as e:
        print(f"Error generando PDF: {e}")
        raise HTTPException(status_code=500, detail=f"Error interno: {str(e)}")