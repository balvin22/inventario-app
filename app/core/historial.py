"""
Deja constancia de cada edición y borrado hecho desde la aplicación: quién, cuándo y cómo estaba antes.
Se aplica al guardar, en la misma transacción que el cambio, así ninguna ruta puede olvidarse de anotarlo.
"""
from datetime import datetime
from enum import Enum
from sqlalchemy import event, inspect
from sqlmodel import Session
from app.models.inventory import Cambio, Movimiento, Periodo, Producto, Ruta, Semana

ENTIDADES = {Movimiento: "movimiento", Producto: "producto", Periodo: "periodo", Semana: "semana", Ruta: "ruta"}

def _valor(valor):
    if isinstance(valor, Enum):
        return valor.value
    return valor.isoformat() if isinstance(valor, datetime) else valor

def _antes_y_despues(objeto) -> tuple[dict, dict]:
    """Todos los campos como estaban en la BD, y solo los que cambian con su valor nuevo."""
    antes, despues = {}, {}
    estado = inspect(objeto)
    for columna in estado.mapper.column_attrs:
        historia = estado.attrs[columna.key].history
        actual = getattr(objeto, columna.key)
        antes[columna.key] = _valor(historia.deleted[0] if historia.deleted else actual)
        if _valor(actual) != antes[columna.key]:
            despues[columna.key] = _valor(actual)
    return antes, despues

# Campo que marca el estado de cada registro, y las acciones de quitarlo y recuperarlo
ESTADOS = {
    "anulado_en": ("anular", "restaurar"), "desactivado_en": ("desactivar", "reactivar"),
    "activo": ("reactivar", "desactivar"), "activa": ("reactivar", "desactivar"),
}

def _accion(despues: dict) -> str:
    for campo, (con_valor, sin_valor) in ESTADOS.items():
        if campo in despues:
            return con_valor if despues[campo] else sin_valor
    return "editar"

def _titulo(session: Session, entidad: str, antes: dict) -> str:
    if entidad == "movimiento":
        producto = session.get(Producto, antes["producto_id"])
        return producto.nombre if producto else "Producto desconocido"
    return f"Semana {antes['numero']}" if entidad == "semana" else antes["nombre"]

@event.listens_for(Session, "before_flush")
def anotar_cambios(session: Session, *_):
    pendientes = [("editar", o) for o in session.dirty] + [("eliminar", o) for o in session.deleted]
    for accion, objeto in pendientes:
        entidad = ENTIDADES.get(type(objeto))
        if not entidad:
            continue
        antes, despues = _antes_y_despues(objeto)
        if accion == "editar" and not despues:
            continue
        with session.no_autoflush:
            titulo = _titulo(session, entidad, antes)
        session.add(Cambio(
            usuario_id=session.info.get("usuario_id"), accion=_accion(despues) if accion == "editar" else accion, entidad=entidad, entidad_id=antes["id"],
            titulo=titulo, antes=antes, despues=despues if accion == "editar" else None,
        ))
