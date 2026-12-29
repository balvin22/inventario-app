from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import case
from sqlmodel import Session, select, func
from app.core.auth import ahora_utc, requiere_jefe
from app.db.session import get_session
from app.core.pagination import paginate, Page, PaginationParams
from typing import Optional
from app.models.inventory import VIGENTE, Movimiento, Producto, CategoriaProducto, TipoMovimiento
from app.schemas.inventory import ProductoCreate, ProductoRead

router = APIRouter(prefix="/productos", tags=["Productos"])

# 1. LISTAR (GET)
@router.get("/", response_model=Page[ProductoRead])
def listar_productos(
    session: Session = Depends(get_session),
    pagination: PaginationParams = Depends(),
    search: Optional[str] = None,
    categoria: Optional[CategoriaProducto] = None, # <--- Recibimos el parámetro
    activo: Optional[bool] = None # Sin indicarlo, todos: las listas necesitan también los nombres antiguos
):
    query = select(Producto)
    
    # 1. Filtro por buscador
    if search:
        query = query.where(Producto.nombre.ilike(f"%{search}%"))
        
    if activo is not None:
        query = query.where(Producto.desactivado_en.is_(None) if activo else Producto.desactivado_en.is_not(None))

    # 2. CORRECCIÓN: Filtro por categoría (Faltaba esto)
    if categoria:
        query = query.where(Producto.categoria == categoria)
        
    # Sin un orden único, PostgreSQL puede repetir u omitir filas entre páginas
    return paginate(session, query.order_by(func.lower(Producto.nombre), Producto.id), pagination)

@router.get("/stats")
def obtener_estadisticas(session: Session = Depends(get_session)):
    conteo = dict(session.exec(
        select(Producto.categoria, func.count(Producto.id)).where(Producto.desactivado_en.is_(None)).group_by(Producto.categoria)
    ).all())
    inactivos = session.exec(select(func.count(Producto.id)).where(Producto.desactivado_en.is_not(None))).one()
    return {"all": sum(conteo.values()), "inactivos": inactivos, **{c.value: conteo.get(c, 0) for c in CategoriaProducto}}

@router.get("/stock")
def obtener_stock_de_todos(session: Session = Depends(get_session)):
    """Stock actual por producto: {producto_id: stock}. Los que no tienen movimientos no aparecen."""
    con_signo = case((Movimiento.tipo == TipoMovimiento.ENTRADA, Movimiento.cantidad), else_=-Movimiento.cantidad)
    saldos = session.exec(select(Movimiento.producto_id, func.sum(con_signo)).where(VIGENTE).group_by(Movimiento.producto_id)).all()
    return {producto_id: round(saldo, 4) for producto_id, saldo in saldos}

def calcular_stock(session: Session, producto_id: int, excluir_movimiento_id: Optional[int] = None) -> float:
    """Existencias sumando todos los periodos."""
    query = select(Movimiento.tipo, func.sum(Movimiento.cantidad)).where(Movimiento.producto_id == producto_id, VIGENTE)
    if excluir_movimiento_id is not None:
        query = query.where(Movimiento.id != excluir_movimiento_id)
    totales = dict(session.exec(query.group_by(Movimiento.tipo)).all())
    # Se redondea para no arrastrar imprecisiones de los decimales
    return round(totales.get(TipoMovimiento.ENTRADA, 0) - totales.get(TipoMovimiento.SALIDA, 0), 4)

@router.get("/{producto_id}/stock")
def obtener_stock(
    producto_id: int,
    excluir_movimiento_id: Optional[int] = None,
    session: Session = Depends(get_session)
):
    """Stock de todos los periodos. Al editar, se excluye el propio movimiento para no contarlo dos veces."""
    if not session.get(Producto, producto_id):
        raise HTTPException(status_code=404, detail="Producto no encontrado")

    return {"producto_id": producto_id, "stock_actual": calcular_stock(session, producto_id, excluir_movimiento_id)}

# 2. CREAR (POST)
@router.post("/", response_model=ProductoRead, dependencies=[Depends(requiere_jefe)])
def crear_producto(producto: ProductoCreate, session: Session = Depends(get_session)):
    db_producto = Producto.model_validate(producto.model_dump())
    session.add(db_producto)
    session.commit()
    session.refresh(db_producto)
    return db_producto

# 3. ACTUALIZAR (PUT) - NUEVO
@router.put("/{producto_id}", response_model=ProductoRead, dependencies=[Depends(requiere_jefe)])
def actualizar_producto(producto_id: int, datos_nuevos: ProductoCreate, session: Session = Depends(get_session)):
    db_producto = session.get(Producto, producto_id)
    if not db_producto:
        raise HTTPException(status_code=404, detail="Producto no encontrado")
    
    # Actualizamos solo los campos que nos envían
    producto_data = datos_nuevos.model_dump(exclude_unset=True)
    # Los espacios sobrantes de un nombre antiguo no se corrigen al editar otra cosa
    if producto_data["nombre"] == db_producto.nombre.strip():
        del producto_data["nombre"]
    for key, value in producto_data.items():
        setattr(db_producto, key, value)
        
    session.add(db_producto)
    session.commit()
    session.refresh(db_producto)
    return db_producto

# 4. DESACTIVAR Y REACTIVAR. Los productos no se eliminan: así se conservan sus movimientos y reportes
def cambiar_estado(session: Session, producto_id: int, desactivado_en: Optional[datetime]) -> Producto:
    producto = session.get(Producto, producto_id)
    if not producto:
        raise HTTPException(status_code=404, detail="Producto no encontrado")
    if producto.activo == (desactivado_en is None):
        raise HTTPException(status_code=409, detail=f"El producto ya estaba {'activo' if producto.activo else 'desactivado'}")
    producto.desactivado_en = desactivado_en
    session.commit()
    session.refresh(producto)
    return producto

@router.post("/{producto_id}/desactivar", response_model=ProductoRead, dependencies=[Depends(requiere_jefe)])
def desactivar_producto(producto_id: int, session: Session = Depends(get_session)):
    return cambiar_estado(session, producto_id, ahora_utc())

@router.post("/{producto_id}/reactivar", response_model=ProductoRead, dependencies=[Depends(requiere_jefe)])
def reactivar_producto(producto_id: int, session: Session = Depends(get_session)):
    return cambiar_estado(session, producto_id, None)
