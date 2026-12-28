from datetime import datetime, timezone
from typing import Literal, Optional
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, field_serializer
from sqlalchemy.orm import joinedload
from sqlmodel import Session, desc, select
from app.core.auth import requiere_admin
from app.core.pagination import Page, PaginationParams, paginate
from app.db.session import get_session
from app.models.inventory import Cambio

router = APIRouter(prefix="/historial", tags=["Historial"], dependencies=[Depends(requiere_admin)])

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
