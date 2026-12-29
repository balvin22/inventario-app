from fastapi import APIRouter, Depends, Query, Response, HTTPException
from sqlalchemy import Float, and_, case, cast, null, or_
from sqlmodel import Session, select, func
from app.core.auth import ahora_utc
from app.core.config import settings
from app.db.session import get_session
from typing import Literal, Optional, List
from pydantic import BaseModel
import logging
import math
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from fastapi.responses import StreamingResponse
from app.core.pagination import Page
from app.schemas.inventory import StockItem
from app.routers.productos import calcular_stock
from app.models.inventory import VIGENTE, Movimiento, TipoMovimiento, Producto, Periodo, Semana, TipoDestino

from app.core.unidades import equivalencia, presentacion as presentacion_escrita, redondear
from app.services.excel_service import generar_excel_inventario
from app.services.pdf_service import generar_pdf_entrega

logger = logging.getLogger("uvicorn.error")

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
    saldos = select(Movimiento.producto_id, func.sum(con_signo).label("saldo")).where(VIGENTE).group_by(Movimiento.producto_id)
    if periodo_id:
        saldos = saldos.where(Movimiento.periodo_id == periodo_id)
    saldos = saldos.subquery()
    saldo = func.coalesce(saldos.c.saldo, 0)

    query = select(Producto).outerjoin(saldos, saldos.c.producto_id == Producto.id)
    # Un producto desactivado se sigue viendo mientras tenga existencias (o movimientos, si se mira un periodo)
    query = query.where(or_(
        Producto.desactivado_en.is_(None), saldos.c.producto_id.is_not(None) if periodo_id else func.abs(saldo) > 0.0001
    ))
    if search:
        query = query.where(Producto.nombre.ilike(f"%{search}%"))
    if categoria and categoria != 'all':
        query = query.where(Producto.categoria == categoria)
    if estado:
        query = query.where(condicion_estado(saldo, estado, minimo_aplicable(periodo_id)))
    return query, saldo

def consulta_periodos(periodo_id: Optional[int] = None):
    """Los periodos en orden. Uno desactivado se sigue viendo si tiene movimientos."""
    query = select(Periodo).order_by(Periodo.fecha_inicio, Periodo.id)
    if periodo_id:
        return query.where(Periodo.id == periodo_id)
    return query.where(or_(Periodo.activo == True, Periodo.id.in_(select(Movimiento.periodo_id).where(VIGENTE))))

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
        .where(VIGENTE, Movimiento.periodo_id.in_(anteriores), Movimiento.producto_id.in_(producto_ids))
        .group_by(Movimiento.producto_id)
    ).all())

def totales_por_producto_y_periodo(
    session: Session,
    periodo_id: Optional[int] = None,
    producto_ids: Optional[List[int]] = None
) -> dict:
    """
    Suma las cantidades en una sola consulta: {(producto_id, periodo_id, tipo): total}.
    Los ajustes por conteo van aparte y con signo, en (producto_id, periodo_id, "ajuste").
    """
    es_ajuste = Movimiento.ajuste.is_not(None)
    query = select(
        Movimiento.producto_id, Movimiento.periodo_id, Movimiento.tipo, es_ajuste, func.sum(Movimiento.cantidad)
    ).where(VIGENTE).group_by(Movimiento.producto_id, Movimiento.periodo_id, Movimiento.tipo, es_ajuste)
    if periodo_id:
        query = query.where(Movimiento.periodo_id == periodo_id)
    if producto_ids is not None:
        query = query.where(Movimiento.producto_id.in_(producto_ids))
    totales = {}
    for prod, per, tipo, ajuste, total in session.exec(query).all():
        if ajuste:
            clave = (prod, per, "ajuste")
            totales[clave] = totales.get(clave, 0) + (total if tipo == TipoMovimiento.ENTRADA else -total)
        else:
            totales[prod, per, tipo] = total
    return totales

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
            VIGENTE,
            Movimiento.producto_id == prod.id,
            Movimiento.tipo == TipoMovimiento.ENTRADA
        )).one() or 0
        
        salidas_rutas = session.exec(select(func.sum(Movimiento.cantidad)).where(
            VIGENTE,
            Movimiento.producto_id == prod.id,
            Movimiento.tipo == TipoMovimiento.SALIDA,
            Movimiento.destino_tipo == TipoDestino.RUTA
        )).one() or 0
        
        salidas_terceros = session.exec(select(func.sum(Movimiento.cantidad)).where(
            VIGENTE,
            Movimiento.producto_id == prod.id,
            Movimiento.tipo == TipoMovimiento.SALIDA,
            Movimiento.destino_tipo == TipoDestino.TERCERO
        )).one() or 0
        
        stock = calcular_stock(session, prod.id)
        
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
            VIGENTE,
            Movimiento.producto_id == prod.id,
            Movimiento.periodo_id == periodo_id,
            Movimiento.tipo == TipoMovimiento.ENTRADA
        )
        
        query_salidas = select(func.sum(Movimiento.cantidad)).where(
            VIGENTE,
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
    periodos = session.exec(consulta_periodos(periodo_id)).all()
    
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
            "activo": prod.activo,
            "periodos": {},
            "global": {}
        }
        
        g_in = 0
        g_out = 0
        g_aj = 0
        
        for per in periodos:
            t_in = totales.get((prod.id, per.id, TipoMovimiento.ENTRADA), 0)
            t_out = totales.get((prod.id, per.id, TipoMovimiento.SALIDA), 0)
            
            t_aj = totales.get((prod.id, per.id, "ajuste"), 0)

            fila["periodos"][per.id] = { "entradas": t_in, "salidas": t_out, "ajustes": t_aj, "balance": t_in - t_out + t_aj }
            g_in += t_in
            g_out += t_out
            g_aj += t_aj

        fila["global"] = { "entradas": g_in, "salidas": g_out, "ajustes": g_aj, "balance": g_in - g_out + g_aj }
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
        VIGENTE,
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
    
    # B. Paginar Productos. Los desactivados, solo si tienen algo que mostrar en este periodo
    con_signo = case((Movimiento.tipo == TipoMovimiento.ENTRADA, Movimiento.cantidad), else_=-Movimiento.cantidad)
    query_prod = select(Producto).where(or_(
        Producto.desactivado_en.is_(None),
        Producto.id.in_(select(Movimiento.producto_id).where(VIGENTE, Movimiento.periodo_id == periodo_id)),
        Producto.id.in_(select(Movimiento.producto_id).where(VIGENTE).group_by(Movimiento.producto_id).having(func.abs(func.sum(con_signo)) > 0.0001)),
    ))
    total_count = session.exec(select(func.count()).select_from(query_prod.subquery())).one()
    total_pages = math.ceil(total_count / limit)
    offset = (page - 1) * limit
    
    productos_pagina = session.exec(query_prod.order_by(Producto.id).offset(offset).limit(limit)).all()
    
    # C. Construir Data
    matrix = []
    
    # Obtener todas las rutas únicas del periodo para el header
    rutas_periodo = session.exec(
        select(Movimiento.ruta_nombre).where(
            VIGENTE,
            Movimiento.periodo_id == periodo_id,
            Movimiento.destino_tipo == TipoDestino.RUTA,
            Movimiento.ruta_nombre.isnot(None)
        ).distinct()
    ).all()
    
    terceros_periodo = session.exec(
        select(Movimiento.nota_terceros).where(
            VIGENTE,
            Movimiento.periodo_id == periodo_id,
            Movimiento.destino_tipo == TipoDestino.TERCERO,
            Movimiento.nota_terceros.isnot(None)
        ).distinct()
    ).all()
    
    movs_por_producto = {p.id: [] for p in productos_pagina}
    iniciales = saldos_iniciales(session, periodo_id, list(movs_por_producto))
    for m in session.exec(select(Movimiento).where(
        VIGENTE,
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
            "activo": prod.activo,
            "semanas": {},
            "resumen": {"entradas": 0, "salidas": 0, "balance": 0},
            "rutas": {},
            "terceros": {}
        }
        
        # Los ajustes por conteo se muestran aparte: no son recibos ni entregas
        ajustes = sum(m.cantidad if m.tipo == TipoMovimiento.ENTRADA else -m.cantidad for m in movs_por_producto[prod.id] if m.ajuste)
        movs_periodo = [m for m in movs_por_producto[prod.id] if not m.ajuste]

        t_in = sum(m.cantidad for m in movs_periodo if m.tipo == TipoMovimiento.ENTRADA)
        t_out = sum(m.cantidad for m in movs_periodo if m.tipo == TipoMovimiento.SALIDA)
        inicial = iniciales.get(prod.id, 0)
        fila["resumen"] = {
            "inicial": inicial, "entradas": t_in, "salidas": t_out, "ajustes": ajustes,
            "balance": t_in - t_out + ajustes, "final": inicial + t_in - t_out + ajustes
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
            VIGENTE,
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
    
CATEGORIAS = {"grano": "Grano", "galeria": "Galería", "aseo": "Aseo"}
ESTADOS = {"disponible": "Con existencias", "bajo": "Por agotarse", "agotado": "En cero", "negativo": "En negativo"}

def estado_de(saldo: float, minimo: Optional[float]) -> str:
    """El mismo criterio que condicion_estado."""
    if saldo > 0.0001:
        return ESTADOS["bajo" if minimo and saldo <= minimo else "disponible"]
    return ESTADOS["negativo" if saldo < -0.0001 else "agotado"]

def describir_saldo(saldo: float, prod: Producto, si_es_negativo: str) -> str:
    texto = equivalencia(saldo, prod)
    return f"{si_es_negativo} {texto}" if texto and saldo < 0 else texto

def preparar_reporte(session: Session, search: Optional[str], categoria: Optional[str], periodo_id: Optional[int], estado: Optional[EstadoStock]) -> dict:
    """Lo que muestran el Excel y el acta: todos los productos que cumplen los filtros, sin paginar."""
    periodos = [{"id": p.id, "nombre": p.nombre.strip()} for p in session.exec(consulta_periodos(periodo_id)).all()]
    query, _ = consulta_productos(search, categoria, periodo_id, estado)
    totales = totales_por_producto_y_periodo(session, periodo_id)

    filas = []
    for prod in session.exec(query).all():
        por_periodo = {
            p["id"]: tuple(redondear(totales.get((prod.id, p["id"], clave), 0)) for clave in (TipoMovimiento.ENTRADA, TipoMovimiento.SALIDA, "ajuste"))
            for p in periodos
        }
        entradas, salidas, ajustes = (redondear(sum(valores[i] for valores in por_periodo.values())) for i in range(3))
        saldo = redondear(entradas - salidas + ajustes)
        filas.append({
            "ref": prod.id,
            "producto": " ".join(prod.nombre.split()) + ("" if prod.activo else " (inactivo)"),
            "categoria": CATEGORIAS[prod.categoria.value],
            "presentacion": presentacion_escrita(prod),
            "entradas": entradas, "salidas": salidas, "ajustes": ajustes, "saldo": saldo,
            "periodos": por_periodo,
            "balances": {p: redondear(e - s + a) for p, (e, s, a) in por_periodo.items()},
            # Dentro de un solo periodo no es lo que falta en bodega: también cuenta lo que venía de antes
            "equivale": describir_saldo(saldo, prod, "Déficit:" if periodo_id else "Faltan"),
            "estado": estado_de(saldo, None if periodo_id else prod.stock_minimo),
        })
    orden = list(CATEGORIAS.values())
    filas.sort(key=lambda f: (orden.index(f["categoria"]), f["producto"].lower()))

    alcance = [("Periodo", periodos[0]["nombre"] if periodo_id and periodos else "Todos")]
    if categoria and categoria != "all":
        alcance.append(("Categoría", CATEGORIAS.get(categoria, categoria)))
    if estado:
        alcance.append(("Estado", ESTADOS[estado]))
    if search:
        alcance.append(("Búsqueda", search))
    return {
        "filas": filas, "periodos": periodos, "alcance": alcance, "fecha": ahora_local().strftime("%d/%m/%Y"),
        # Sin ajustes, la columna sobra
        "con_ajustes": any(a for f in filas for _, _, a in f["periodos"].values()),
        "etiqueta_saldo": "Balance del periodo" if periodo_id else "Existencias",
    }

@router.get("/exportar-excel")
def exportar_inventario_excel(
    session: Session = Depends(get_session),
    search: Optional[str] = None,
    categoria: Optional[str] = None,
    periodo_id: Optional[int] = None,
    estado: Optional[EstadoStock] = None
):
    reporte = preparar_reporte(session, search, categoria, periodo_id, estado)
    alcance = [("Fecha", reporte["fecha"]), *reporte["alcance"], ("Productos", len(reporte["filas"]))]
    return StreamingResponse(
        generar_excel_inventario(reporte["filas"], reporte["periodos"], alcance, reporte["etiqueta_saldo"], reporte["con_ajustes"]),
        headers={"Content-Disposition": 'attachment; filename="Reporte_Inventario.xlsx"'},
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

@router.post("/descargar-acta-pdf")
def descargar_acta_entrega(
    datos: DatosActaGlobal,
    session: Session = Depends(get_session)
):
    """Acta con todos los productos que cumplen los filtros, para firmar."""
    reporte = preparar_reporte(session, datos.search, datos.categoria, datos.periodo_id, datos.estado)
    try:
        pdf_bytes = generar_pdf_entrega({**datos.model_dump(), **reporte})
    except Exception:
        # El detalle queda en los registros del servidor; a la persona no le sirve
        logger.exception("No se pudo generar el acta")
        raise HTTPException(status_code=500, detail="No se pudo generar el acta")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="Acta_Global_{datos.folio_id}.pdf"'}
    )
