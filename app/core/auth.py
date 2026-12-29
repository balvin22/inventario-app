from datetime import datetime, timezone
from typing import Optional
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlmodel import Session, select
from app.core.security import hash_token
from app.db.session import get_session
from app.models.inventory import Rol, Sesion, Usuario

esquema_bearer = HTTPBearer(auto_error=False)

def ahora_utc() -> datetime:
    """UTC sin zona horaria, igual que el resto de fechas de la BD."""
    return datetime.now(timezone.utc).replace(tzinfo=None)

def get_sesion_actual(
    credenciales: Optional[HTTPAuthorizationCredentials] = Depends(esquema_bearer),
    session: Session = Depends(get_session)
) -> Sesion:
    if credenciales:
        sesion = session.exec(
            select(Sesion).where(Sesion.token_hash == hash_token(credenciales.credentials))
        ).first()
        if sesion and sesion.expira > ahora_utc() and sesion.usuario.activo:
            session.info["usuario_id"] = sesion.usuario_id # Autor de los cambios en el historial
            return sesion
    raise HTTPException(
        status_code=401,
        detail="Sesión no válida o expirada",
        headers={"WWW-Authenticate": "Bearer"}
    )

def get_usuario_actual(sesion: Sesion = Depends(get_sesion_actual)) -> Usuario:
    return sesion.usuario

def requiere_rol(*roles: Rol):
    def comprobar(usuario: Usuario = Depends(get_usuario_actual)) -> Usuario:
        if usuario.rol not in roles:
            raise HTTPException(status_code=403, detail="Tu rol no permite esta acción")
        return usuario
    return comprobar

requiere_admin = requiere_rol(Rol.ADMIN)
requiere_jefe = requiere_rol(Rol.ADMIN, Rol.JEFE)
requiere_registro = requiere_rol(Rol.ADMIN, Rol.JEFE, Rol.OPERADOR) # Todos menos Consulta
