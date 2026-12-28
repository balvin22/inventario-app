from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import joinedload
from sqlmodel import Session, desc, select, func
from app.core.auth import get_usuario_actual, requiere_admin
from app.db.session import get_session
from app.core.pagination import paginate, Page, PaginationParams
from app.models.inventory import Movimiento, Periodo, Producto, Semana, CategoriaProducto, TipoMovimiento, TipoDestino, Usuario
from app.schemas.inventory import DespachoCreate, MovimientoCreate, MovimientoRead, MovimientoUpdate, MovimientoPaginated
from typing import Optional
import math

router = APIRouter(prefix="/movimientos", tags=["Movimientos"])

def entrada_requiere_semana(session: Session, categoria: CategoriaProducto, periodo_id: int) -> bool:
    """GALERIA siempre se registra por semana; ASEO solo si el periodo tiene semanas creadas."""
    if categoria == CategoriaProducto.ASEO:
        return session.exec(select(Semana.id).where(Semana.periodo_id == periodo_id)).first() is not None
    return categoria == CategoriaProducto.GALERIA

def validar_periodo_y_semana(session: Session, periodo_id: int, semana_id: Optional[int]) -> None:
    if not session.get(Periodo, periodo_id):
        raise HTTPException(status_code=404, detail="Periodo no encontrado")
    if semana_id is not None:
        semana = session.get(Semana, semana_id)
        if not semana or semana.periodo_id != periodo_id:
            raise HTTPException(status_code=400, detail="La semana no pertenece al periodo seleccionado.")

def validar_destino(destino_tipo: Optional[TipoDestino], ruta_nombre: Optional[str], nota_terceros: Optional[str]) -> None:
    if not destino_tipo:
        raise HTTPException(status_code=400, detail="Falta especificar RUTA o TERCERO.")
    if destino_tipo == TipoDestino.TERCERO and not nota_terceros:
        raise HTTPException(status_code=400, detail="Nota obligatoria para terceros.")
    if destino_tipo == TipoDestino.RUTA and not ruta_nombre:
        raise HTTPException(status_code=400, detail="Nombre de ruta obligatorio.")

CAMPOS_EMPAQUE = ("empaque_nombre", "empaque_unidades", "empaque_cantidad")

def validar_empaque(m) -> None:
    """Los empaques completos no pueden sumar más que la cantidad total; lo que sobra son unidades sueltas."""
    valores = [getattr(m, campo) for campo in CAMPOS_EMPAQUE]
    if all(v is None for v in valores):
        return
    nombre, unidades, empaques = valores
    if not nombre or not unidades or not empaques or not (0 < unidades < math.inf) or empaques < 0:
        raise HTTPException(status_code=400, detail="Faltan datos del empaque.")
    if unidades * empaques > m.cantidad + 0.0001:
        raise HTTPException(status_code=400, detail="La cantidad no coincide con los empaques indicados.")

@router.post("/despacho")
def registrar_despacho(
    despacho: DespachoCreate,
    session: Session = Depends(get_session),
    usuario: Usuario = Depends(get_usuario_actual)
):
    """Registra una salida por producto en una sola transacción: se guardan todas o ninguna."""
    validar_destino(despacho.destino_tipo, despacho.ruta_nombre, despacho.nota_terceros)
    validar_periodo_y_semana(session, despacho.periodo_id, despacho.semana_id)

    ids = [i.producto_id for i in despacho.items]
    categorias = dict(session.exec(select(Producto.id, Producto.categoria).where(Producto.id.in_(ids))).all())
    if len(categorias) != len(ids):
        raise HTTPException(status_code=404, detail="Uno de los productos ya no existe. Actualiza la página.")

    a_ruta = despacho.destino_tipo == TipoDestino.RUTA
    comunes = {
        "tipo": TipoMovimiento.SALIDA, "periodo_id": despacho.periodo_id, "usuario_id": usuario.id,
        "destino_tipo": despacho.destino_tipo,
        "ruta_nombre": despacho.ruta_nombre if a_ruta else None,
        "nota_terceros": None if a_ruta else despacho.nota_terceros,
    }
    if despacho.fecha:
        comunes["fecha"] = despacho.fecha
    for item in despacho.items:
        validar_empaque(item)
        # El grano se controla por periodo, no por semana
        semana_id = None if categorias[item.producto_id] == CategoriaProducto.GRANO else despacho.semana_id
        session.add(Movimiento(**item.model_dump(), semana_id=semana_id, **comunes))
    session.commit()
    return {"registrados": len(ids)}

@router.post("/", response_model=MovimientoRead)
def registrar_movimiento(
    movimiento: MovimientoCreate,
    session: Session = Depends(get_session),
    usuario: Usuario = Depends(get_usuario_actual)
):
    producto = session.get(Producto, movimiento.producto_id)
    if not producto:
        raise HTTPException(status_code=404, detail="Producto no encontrado")

    # --- VALIDACIONES DE NEGOCIO ---
    if producto.categoria == CategoriaProducto.GRANO and movimiento.tipo == TipoMovimiento.ENTRADA:
        query = select(Movimiento).where(
            Movimiento.producto_id == movimiento.producto_id,
            Movimiento.periodo_id == movimiento.periodo_id,
            Movimiento.tipo == TipoMovimiento.ENTRADA
        )
        if session.exec(query).first():
            raise HTTPException(status_code=400, detail="El GRANO solo puede tener una entrada por periodo.")
        movimiento.semana_id = None

    elif movimiento.tipo == TipoMovimiento.ENTRADA and not movimiento.semana_id:
        if entrada_requiere_semana(session, producto.categoria, movimiento.periodo_id):
            raise HTTPException(status_code=400, detail=f"Las entradas de {producto.categoria.name} requieren semana.")

    if movimiento.tipo == TipoMovimiento.SALIDA:
        validar_destino(movimiento.destino_tipo, movimiento.ruta_nombre, movimiento.nota_terceros)

    validar_periodo_y_semana(session, movimiento.periodo_id, movimiento.semana_id)
    validar_empaque(movimiento)

    db_movimiento = Movimiento.model_validate(movimiento.model_dump(exclude_none=True))
    db_movimiento.usuario_id = usuario.id
    session.add(db_movimiento)
    session.commit()
    session.refresh(db_movimiento)
    return db_movimiento

# --- ENDPOINT OPTIMIZADO: PAGINACIÓN Y FILTRADO ---
@router.get("/", response_model=Page[MovimientoRead]) # <--- Usamos Page[...]
def listar_movimientos(
    session: Session = Depends(get_session),
    # 2. Inyectamos la paginación automática (page, limit)
    pagination: PaginationParams = Depends(), 
    # 3. Filtros opcionales
    search: Optional[str] = None,
    tipo: Optional[TipoMovimiento] = None,
    periodo_id: Optional[int] = None,
    semana_id: Optional[int] = None,
    ruta_nombre: Optional[str] = None,
    destino_tipo: Optional[TipoDestino] = None
):
    # A. Construir la Query Base (con Join para buscar por nombre de producto)
    query = select(Movimiento).join(Producto).options(joinedload(Movimiento.usuario))

    # B. Aplicar Filtros Dinámicos
    if search:
        query = query.where(Producto.nombre.ilike(f"%{search}%"))
    if tipo:
        query = query.where(Movimiento.tipo == tipo)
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

@router.patch("/{movimiento_id}", response_model=MovimientoRead)
def actualizar_movimiento(
    movimiento_id: int, 
    movimiento_data: MovimientoUpdate, 
    session: Session = Depends(get_session)
):
    db_movimiento = session.get(Movimiento, movimiento_id)
    if not db_movimiento:
        raise HTTPException(status_code=404, detail="Movimiento no encontrado")

    update_data = movimiento_data.model_dump(exclude_unset=True)
    if "producto_id" in update_data and not session.get(Producto, update_data["producto_id"]):
        raise HTTPException(status_code=404, detail="Producto no encontrado")

    validar_periodo_y_semana(
        session,
        update_data.get("periodo_id", db_movimiento.periodo_id),
        update_data.get("semana_id", db_movimiento.semana_id)
    )

    # Si cambia la cantidad o el producto sin indicar empaque, el anterior ya no describe lo registrado
    if not any(campo in update_data for campo in CAMPOS_EMPAQUE) and any(
        campo in update_data and update_data[campo] != getattr(db_movimiento, campo) for campo in ("cantidad", "producto_id")
    ):
        update_data.update(dict.fromkeys(CAMPOS_EMPAQUE))

    for key, value in update_data.items():
        setattr(db_movimiento, key, value)
    validar_empaque(db_movimiento)

    # RE-VALIDAR INTEGRIDAD
    producto = session.get(Producto, db_movimiento.producto_id)
    if not producto:
        raise HTTPException(status_code=404, detail="Producto no encontrado")
    
    if producto.categoria == CategoriaProducto.GRANO and db_movimiento.tipo == TipoMovimiento.ENTRADA:
        query = select(Movimiento).where(
            Movimiento.producto_id == db_movimiento.producto_id,
            Movimiento.periodo_id == db_movimiento.periodo_id,
            Movimiento.tipo == TipoMovimiento.ENTRADA,
            Movimiento.id != movimiento_id
        )
        if session.exec(query).first():
            raise HTTPException(status_code=400, detail="Ya existe otra entrada de GRANO en este periodo.")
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

@router.delete("/{movimiento_id}", dependencies=[Depends(requiere_admin)])
def eliminar_movimiento(movimiento_id: int, session: Session = Depends(get_session)):
    db_movimiento = session.get(Movimiento, movimiento_id)
    if not db_movimiento:
        raise HTTPException(status_code=404, detail="Movimiento no encontrado")
    
    session.delete(db_movimiento)
    session.commit()
    return {"mensaje": "Movimiento eliminado correctamente"}