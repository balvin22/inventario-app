from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session, delete, select
from app.core.auth import get_sesion_actual, requiere_admin
from app.core.security import hash_password
from app.db.session import get_session
from app.models.inventory import Rol, Sesion, Usuario
from app.schemas.usuario import UsuarioCreate, UsuarioRead, UsuarioUpdate

router = APIRouter(prefix="/usuarios", tags=["Usuarios"], dependencies=[Depends(requiere_admin)])

@router.get("/", response_model=list[UsuarioRead])
def listar_usuarios(session: Session = Depends(get_session)):
    return session.exec(select(Usuario).order_by(Usuario.nombre)).all()

@router.post("/", response_model=UsuarioRead)
def crear_usuario(datos: UsuarioCreate, session: Session = Depends(get_session)):
    if session.exec(select(Usuario).where(Usuario.usuario == datos.usuario)).first():
        raise HTTPException(status_code=409, detail="Ya existe un usuario con ese nombre")
    db_usuario = Usuario(
        usuario=datos.usuario,
        nombre=datos.nombre,
        rol=datos.rol,
        password_hash=hash_password(datos.password)
    )
    session.add(db_usuario)
    session.commit()
    session.refresh(db_usuario)
    return db_usuario

# Los usuarios no se eliminan, se desactivan: así los movimientos conservan su autor
@router.patch("/{usuario_id}", response_model=UsuarioRead)
def actualizar_usuario(
    usuario_id: int,
    datos: UsuarioUpdate,
    sesion: Sesion = Depends(get_sesion_actual),
    session: Session = Depends(get_session)
):
    db_usuario = session.get(Usuario, usuario_id)
    if not db_usuario:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")

    cambios = datos.model_dump(exclude_unset=True)
    # Evita que un administrador se bloquee a sí mismo; siempre queda al menos uno activo
    if usuario_id == sesion.usuario_id and (
        cambios.get("activo") is False or cambios.get("rol", Rol.ADMIN) != Rol.ADMIN
    ):
        raise HTTPException(status_code=400, detail="No puedes desactivarte ni quitarte el rol de administrador")

    password = cambios.pop("password", None)
    if password:
        db_usuario.password_hash = hash_password(password)
    for key, value in cambios.items():
        setattr(db_usuario, key, value)

    # Cambiar la contraseña o desactivar cierra las sesiones abiertas (salvo la actual)
    if password or cambios.get("activo") is False:
        session.exec(delete(Sesion).where(Sesion.usuario_id == usuario_id, Sesion.id != sesion.id))

    session.add(db_usuario)
    session.commit()
    session.refresh(db_usuario)
    return db_usuario
