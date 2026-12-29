from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import joinedload
from sqlmodel import Session, desc, select, func
from app.core.auth import ahora_utc, get_usuario_actual, requiere_jefe, requiere_registro
from app.db.session import esperar_turno, get_session
from app.core.pagination import paginate, Page, PaginationParams
from app.routers.productos import calcular_stock
from app.models.inventory import VIGENTE, Movimiento, Periodo, Producto, Rol, Semana, CategoriaProducto, TipoMovimiento, TipoDestino, Usuario
from app.schemas.inventory import AjusteCreate, AnulacionCreate, DespachoCreate, MovimientoCreate, MovimientoRead, MovimientoUpdate, MovimientoPaginated
from typing import Optional
from datetime import timedelta
import math

router = APIRouter(prefix="/movimientos", tags=["Movimientos"])

def entrada_requiere_semana(session: Session, categoria: CategoriaProducto, periodo_id: int) -> bool:
    """GALERIA siempre se registra por semana; ASEO solo si el periodo tiene semanas creadas."""
    if categoria == CategoriaProducto.ASEO:
        return session.exec(select(Semana.id).where(Semana.periodo_id == periodo_id)).first() is not None
    return categoria == CategoriaProducto.GALERIA

def validar_periodo_y_semana(session: Session, periodo_id: int, semana_id: Optional[int], actual: Optional[int] = None) -> None:
    """actual: el periodo que ya tiene el movimiento; se puede conservar aunque después se haya desactivado."""
    periodo = session.get(Periodo, periodo_id)
    if not periodo:
        raise HTTPException(status_code=404, detail="Periodo no encontrado")
    if not periodo.activo and periodo_id != actual:
        raise HTTPException(status_code=400, detail=f"«{periodo.nombre.strip()}» está desactivado: elige otro periodo.")
    if semana_id is not None:
        semana = session.get(Semana, semana_id)
        if not semana or semana.periodo_id != periodo_id:
            raise HTTPException(status_code=400, detail="La semana no pertenece al periodo seleccionado.")

def validar_activo(producto: Producto) -> None:
    if not producto.activo:
        raise HTTPException(status_code=400, detail=f"«{producto.nombre.strip()}» está desactivado: no admite registros nuevos.")

def validar_destino(destino_tipo: Optional[TipoDestino], ruta_nombre: Optional[str], nota_terceros: Optional[str]) -> None:
    if not destino_tipo:
        raise HTTPException(status_code=400, detail="Falta especificar RUTA o TERCERO.")
    if destino_tipo == TipoDestino.TERCERO and not nota_terceros:
        raise HTTPException(status_code=400, detail="Nota obligatoria para terceros.")
    if destino_tipo == TipoDestino.RUTA and not ruta_nombre:
        raise HTTPException(status_code=400, detail="Nombre de ruta obligatorio.")

def validar_empaques(cantidad: float, empaques: Optional[list]) -> None:
    """Los empaques no pueden sumar más que la cantidad total; lo que sobra son unidades sueltas."""
    en_empaques = sum(e["unidades"] * e["cantidad"] for e in empaques or [])
    if en_empaques > cantidad + 0.0001:
        raise HTTPException(status_code=400, detail="La cantidad no coincide con los empaques indicados.")

def puede_corregir(usuario: Usuario, movimiento: Movimiento) -> bool:
    """El operador corrige lo suyo mientras es reciente. Lo anterior a esta regla no tiene hora de registro."""
    registrado = movimiento.registrado_en
    return movimiento.usuario_id == usuario.id and registrado is not None and ahora_utc() - registrado < timedelta(hours=24)

CAMPOS_ENVIO = ("fecha", "producto_id", "cantidad", "tipo", "periodo_id", "semana_id", "destino_tipo", "ruta_nombre", "nota_terceros")

def buscar_envio(session: Session, nuevos: list[Movimiento], campos: tuple = CAMPOS_ENVIO) -> list[Movimiento]:
    """Lo que ya se guardó con este mismo envío. Vacío si es la primera vez que llega."""
    envio_id = nuevos[0].envio_id
    if not envio_id:
        return []
    esperar_turno(session, f"envio:{envio_id}")
    guardados = session.exec(select(Movimiento).where(Movimiento.envio_id == envio_id)).all()
    contenido = lambda movimientos: {tuple(getattr(m, c) for c in campos) for m in movimientos}
    if guardados and contenido(guardados) != contenido(nuevos):
        raise HTTPException(
            status_code=409,
            detail="Esto ya se había guardado con otros datos. Revísalo en Movimientos; si es un registro distinto, vuelve a enviarlo."
        )
    return guardados

@router.post("/despacho", dependencies=[Depends(requiere_registro)])
def registrar_despacho(
    despacho: DespachoCreate,
    session: Session = Depends(get_session),
    usuario: Usuario = Depends(get_usuario_actual)
):
    """Registra una salida por producto en una sola transacción: se guardan todas o ninguna."""
    validar_destino(despacho.destino_tipo, despacho.ruta_nombre, despacho.nota_terceros)
    validar_periodo_y_semana(session, despacho.periodo_id, despacho.semana_id)

    ids = [i.producto_id for i in despacho.items]
    productos = session.exec(select(Producto).where(Producto.id.in_(ids))).all()
    categorias = {p.id: p.categoria for p in productos}
    if len(categorias) != len(ids):
        raise HTTPException(status_code=404, detail="Uno de los productos ya no existe. Actualiza la página.")
    for producto in productos:
        validar_activo(producto)

    a_ruta = despacho.destino_tipo == TipoDestino.RUTA
    comunes = {
        "tipo": TipoMovimiento.SALIDA, "periodo_id": despacho.periodo_id, "usuario_id": usuario.id,
        "destino_tipo": despacho.destino_tipo,
        "ruta_nombre": despacho.ruta_nombre if a_ruta else None,
        "nota_terceros": None if a_ruta else despacho.nota_terceros,
    }
    if despacho.fecha:
        comunes["fecha"] = despacho.fecha
    salidas = []
    for item in despacho.items:
        # El grano se controla por periodo, no por semana
        semana_id = None if categorias[item.producto_id] == CategoriaProducto.GRANO else despacho.semana_id
        datos_item = item.model_dump()
        validar_empaques(item.cantidad, datos_item["empaques"])
        salidas.append(Movimiento(**datos_item, semana_id=semana_id, envio_id=despacho.envio_id, **comunes))
    if not buscar_envio(session, salidas):
        session.add_all(salidas)
        session.commit()
    return {"registrados": len(ids)}

@router.post("/", response_model=MovimientoRead, dependencies=[Depends(requiere_registro)])
def registrar_movimiento(
    movimiento: MovimientoCreate,
    session: Session = Depends(get_session),
    usuario: Usuario = Depends(get_usuario_actual)
):
    producto = session.get(Producto, movimiento.producto_id)
    if not producto:
        raise HTTPException(status_code=404, detail="Producto no encontrado")

    entrada_de_grano = producto.categoria == CategoriaProducto.GRANO and movimiento.tipo == TipoMovimiento.ENTRADA
    if entrada_de_grano:
        movimiento.semana_id = None
    db_movimiento = Movimiento.model_validate(movimiento.model_dump(exclude_none=True))
    db_movimiento.usuario_id = usuario.id

    if guardados := buscar_envio(session, [db_movimiento]):
        return guardados[0]

    # --- VALIDACIONES DE NEGOCIO ---
    validar_activo(producto)
    if movimiento.tipo == TipoMovimiento.ENTRADA and not movimiento.semana_id:
        if entrada_requiere_semana(session, producto.categoria, movimiento.periodo_id):
            raise HTTPException(status_code=400, detail=f"Las entradas de {producto.categoria.name} requieren semana.")

    if movimiento.tipo == TipoMovimiento.SALIDA:
        validar_destino(movimiento.destino_tipo, movimiento.ruta_nombre, movimiento.nota_terceros)

    validar_periodo_y_semana(session, movimiento.periodo_id, movimiento.semana_id)
    validar_empaques(movimiento.cantidad, movimiento.model_dump()["empaques"])

    session.add(db_movimiento)
    session.commit()
    session.refresh(db_movimiento)
    return db_movimiento

@router.post("/ajuste", response_model=MovimientoRead, dependencies=[Depends(requiere_jefe)])
def registrar_ajuste(
    ajuste: AjusteCreate,
    session: Session = Depends(get_session),
    usuario: Usuario = Depends(get_usuario_actual)
):
    """Registra la diferencia entre lo contado y las existencias. No modifica los movimientos anteriores."""
    if not session.get(Producto, ajuste.producto_id):
        raise HTTPException(status_code=404, detail="Producto no encontrado")
    validar_periodo_y_semana(session, ajuste.periodo_id, None)

    diferencia = round(ajuste.contado - ajuste.esperado, 4)
    movimiento = Movimiento(
        producto_id=ajuste.producto_id, periodo_id=ajuste.periodo_id, usuario_id=usuario.id, envio_id=ajuste.envio_id,
        tipo=TipoMovimiento.ENTRADA if diferencia > 0 else TipoMovimiento.SALIDA, cantidad=abs(diferencia),
        ajuste=ajuste.motivo, contado=ajuste.contado,
    )
    if guardados := buscar_envio(session, [movimiento], ("producto_id", "periodo_id", "tipo", "cantidad", "ajuste", "contado")):
        return guardados[0]

    # De uno en uno: dos ajustes a la vez sumarían la misma diferencia dos veces
    esperar_turno(session, f"ajuste:{ajuste.producto_id}")
    if abs(calcular_stock(session, ajuste.producto_id) - ajuste.esperado) > 0.0001:
        raise HTTPException(status_code=409, detail="Las existencias cambiaron mientras contabas. Revisa la diferencia y vuelve a guardar.")
    if not diferencia:
        raise HTTPException(status_code=400, detail="Lo contado coincide con el sistema: no hay nada que ajustar.")
    if diferencia > 0 and ajuste.motivo != "conteo":
        raise HTTPException(status_code=400, detail="Ese motivo solo sirve cuando falta producto.")

    session.add(movimiento)
    session.commit()
    session.refresh(movimiento)
    return movimiento

# --- ENDPOINT OPTIMIZADO: PAGINACIÓN Y FILTRADO ---
@router.get("/", response_model=Page[MovimientoRead]) # <--- Usamos Page[...]
def listar_movimientos(
    session: Session = Depends(get_session),
    # 2. Inyectamos la paginación automática (page, limit)
    pagination: PaginationParams = Depends(), 
    # 3. Filtros opcionales
    search: Optional[str] = None,
    tipo: Optional[TipoMovimiento] = None,
    ajuste: Optional[bool] = None, # Solo los ajustes, o todo menos los ajustes
    anulado: Optional[bool] = None, # Solo los anulados, o solo los vigentes
    producto_id: Optional[int] = None,
    periodo_id: Optional[int] = None,
    semana_id: Optional[int] = None,
    ruta_nombre: Optional[str] = None,
    destino_tipo: Optional[TipoDestino] = None
):
    # A. Construir la Query Base (con Join para buscar por nombre de producto)
    query = select(Movimiento).join(Producto).options(joinedload(Movimiento.usuario), joinedload(Movimiento.anulador))

    # B. Aplicar Filtros Dinámicos
    if search:
        query = query.where(Producto.nombre.ilike(f"%{search}%"))
    if tipo:
        query = query.where(Movimiento.tipo == tipo)
    if ajuste is not None:
        query = query.where(Movimiento.ajuste.is_not(None) if ajuste else Movimiento.ajuste.is_(None))
    if anulado is not None:
        query = query.where(~VIGENTE if anulado else VIGENTE)
    if producto_id:
        query = query.where(Movimiento.producto_id == producto_id)
    if periodo_id:
        query = query.where(Movimiento.periodo_id == periodo_id)
    if semana_id:
        query = query.where(Movimiento.semana_id == semana_id)
    if ruta_nombre and ruta_nombre != 'todos':
        query = query.where(Movimiento.ruta_nombre == ruta_nombre)
    if destino_tipo:
        query = query.where(Movimiento.destino_tipo == destino_tipo)

    # C. Ordenar (Más reciente primero; el id desempata para no repetir filas entre páginas)
    query = query.order_by(desc(Movimiento.fecha), desc(Movimiento.id))

    # D. ¡MAGIA! Paginar y retornar
    return paginate(session, query, pagination)

@router.patch("/{movimiento_id}", response_model=MovimientoRead, dependencies=[Depends(requiere_registro)])
def actualizar_movimiento(
    movimiento_id: int, 
    movimiento_data: MovimientoUpdate, 
    session: Session = Depends(get_session),
    usuario: Usuario = Depends(get_usuario_actual)
):
    db_movimiento = session.get(Movimiento, movimiento_id)
    if not db_movimiento:
        raise HTTPException(status_code=404, detail="Movimiento no encontrado")
    if db_movimiento.anulado_en:
        raise HTTPException(status_code=400, detail="Está anulado: restáuralo antes de editarlo.")
    if usuario.rol == Rol.OPERADOR and not puede_corregir(usuario, db_movimiento):
        raise HTTPException(status_code=403, detail="Solo puedes corregir lo que registraste tú en las últimas 24 horas. Pídeselo al jefe de bodega.")
    if db_movimiento.ajuste:
        raise HTTPException(status_code=400, detail="Un ajuste no se edita: anúlalo y registra otro.")

    update_data = movimiento_data.model_dump(exclude_unset=True)
    if "producto_id" in update_data:
        nuevo = session.get(Producto, update_data["producto_id"])
        if not nuevo:
            raise HTTPException(status_code=404, detail="Producto no encontrado")
        if nuevo.id != db_movimiento.producto_id:
            validar_activo(nuevo)

    validar_periodo_y_semana(
        session,
        update_data.get("periodo_id", db_movimiento.periodo_id),
        update_data.get("semana_id", db_movimiento.semana_id),
        actual=db_movimiento.periodo_id
    )

    # Si cambia la cantidad o el producto sin indicar empaques, los anteriores ya no describen lo registrado
    if "empaques" not in update_data and any(
        campo in update_data and update_data[campo] != getattr(db_movimiento, campo) for campo in ("cantidad", "producto_id")
    ):
        update_data["empaques"] = None

    for key, value in update_data.items():
        setattr(db_movimiento, key, value)
    validar_empaques(db_movimiento.cantidad, db_movimiento.empaques)

    # RE-VALIDAR INTEGRIDAD
    producto = session.get(Producto, db_movimiento.producto_id)
    if not producto:
        raise HTTPException(status_code=404, detail="Producto no encontrado")
    
    if producto.categoria == CategoriaProducto.GRANO and db_movimiento.tipo == TipoMovimiento.ENTRADA:
        db_movimiento.semana_id = None

    elif db_movimiento.tipo == TipoMovimiento.ENTRADA and not db_movimiento.semana_id:
        if entrada_requiere_semana(session, producto.categoria, db_movimiento.periodo_id):
            raise HTTPException(status_code=400, detail=f"Falta semana para {producto.categoria.name}.")

    if db_movimiento.tipo == TipoMovimiento.SALIDA:
        if not db_movimiento.destino_tipo:
            raise HTTPException(status_code=400, detail="Falta destino.")
        if db_movimiento.destino_tipo == TipoDestino.TERCERO and not db_movimiento.nota_terceros:
            raise HTTPException(status_code=400, detail="Nota requerida.")
        if db_movimiento.destino_tipo == TipoDestino.RUTA and not db_movimiento.ruta_nombre:
            raise HTTPException(status_code=400, detail="Ruta requerida.")

    session.add(db_movimiento)
    session.commit()
    session.refresh(db_movimiento)
    return db_movimiento

def buscar_movimiento(session: Session, movimiento_id: int) -> Movimiento:
    movimiento = session.get(Movimiento, movimiento_id)
    if not movimiento:
        raise HTTPException(status_code=404, detail="Movimiento no encontrado")
    return movimiento

# Los movimientos no se eliminan: se anulan y se pueden restaurar
@router.post("/{movimiento_id}/anular", response_model=MovimientoRead)
def anular_movimiento(
    movimiento_id: int, datos: AnulacionCreate,
    session: Session = Depends(get_session), usuario: Usuario = Depends(requiere_jefe)
):
    movimiento = buscar_movimiento(session, movimiento_id)
    if movimiento.anulado_en:
        raise HTTPException(status_code=409, detail="Este movimiento ya estaba anulado")
    movimiento.anulado_en, movimiento.anulado_por, movimiento.motivo_anulacion = ahora_utc(), usuario.id, datos.motivo
    session.commit()
    session.refresh(movimiento)
    return movimiento

@router.post("/{movimiento_id}/restaurar", response_model=MovimientoRead, dependencies=[Depends(requiere_jefe)])
def restaurar_movimiento(movimiento_id: int, session: Session = Depends(get_session)):
    movimiento = buscar_movimiento(session, movimiento_id)
    if not movimiento.anulado_en:
        raise HTTPException(status_code=409, detail="Este movimiento no está anulado")
    # Quién lo anuló y por qué queda en el historial
    movimiento.anulado_en = movimiento.anulado_por = movimiento.motivo_anulacion = None
    session.commit()
    session.refresh(movimiento)
    return movimiento
