from datetime import datetime, timedelta, timezone
from typing import Literal, Optional
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, field_serializer
from sqlalchemy.orm import joinedload
from sqlmodel import Session, and_, desc, func, or_, select
from app.core.auth import ahora_utc, requiere_admin, requiere_jefe
from app.core.pagination import Page, PaginationParams, paginate
from app.db.session import get_session
from app.models.inventory import Cambio, Movimiento, Usuario

router = APIRouter(prefix="/historial", tags=["Historial"], dependencies=[Depends(requiere_jefe)])

class CambioRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    fecha: datetime
    usuario_nombre: Optional[str]
    accion: str
    entidad: str
    entidad_id: int
    titulo: str
    antes: dict
    despues: Optional[dict]

    @field_serializer("fecha")
    def fecha_en_utc(self, v: datetime) -> str:
        return v.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")

# Solo lectura: el historial no se puede editar ni borrar desde la aplicación
@router.get("/", response_model=Page[CambioRead])
def listar_cambios(
    session: Session = Depends(get_session),
    pagination: PaginationParams = Depends(),
    accion: Optional[Literal["editar", "eliminar"]] = None,
):
    query = select(Cambio).options(joinedload(Cambio.usuario))
    if accion:
        query = query.where(Cambio.accion == accion)
    return paginate(session, query.order_by(desc(Cambio.id)), pagination)


@router.get("/resumen")
def resumen_de_la_semana(session: Session = Depends(get_session), usuario: Usuario = Depends(requiere_admin)):
    """Ajustes y eliminaciones que hicieron las demás personas en los últimos 7 días."""
    desde = ahora_utc() - timedelta(days=7)
    # Eliminar una ruta solo la desactiva: se anota como edición
    ruta_quitada = and_(Cambio.entidad == "ruta", Cambio.accion == "editar", Cambio.despues["activa"].as_boolean().is_(False))
    consultas = {
        "ajustes": select(Movimiento.usuario_id, func.count()).where(
            Movimiento.ajuste.is_not(None), Movimiento.registrado_en >= desde, Movimiento.usuario_id != usuario.id
        ).group_by(Movimiento.usuario_id),
        "eliminaciones": select(Cambio.usuario_id, func.count()).where(
            Cambio.fecha >= desde, or_(Cambio.accion == "eliminar", ruta_quitada), Cambio.usuario_id != usuario.id
        ).group_by(Cambio.usuario_id),
    }
    conteos = {clave: dict(session.exec(consulta).all()) for clave, consulta in consultas.items()}
    personas = session.exec(select(Usuario).where(Usuario.id.in_({i for c in conteos.values() for i in c})).order_by(Usuario.nombre)).all()
    return [{"nombre": p.nombre, **{clave: conteo.get(p.id, 0) for clave, conteo in conteos.items()}} for p in personas]
