from datetime import timedelta
from threading import Lock
from time import monotonic
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlmodel import Session, delete, select
from app.core.auth import ahora_utc, get_sesion_actual, get_usuario_actual
from app.core.config import settings
from app.core.security import HASH_FICTICIO, generar_token, hash_password, hash_token, verificar_password
from app.db.session import get_session
from app.models.inventory import Sesion, Usuario
from app.schemas.usuario import CambioPassword, LoginDatos, LoginRespuesta, UsuarioRead

router = APIRouter(prefix="/auth", tags=["Autenticación"])

# --- FRENO A INTENTOS REPETIDOS (en memoria, por proceso) ---
MAX_INTENTOS = 10
VENTANA_SEGUNDOS = 300
_intentos: dict[tuple[str, str], list[float]] = {}
_lock = Lock()

def registrar_intento(clave: tuple[str, str]) -> None:
    """Cuenta el intento antes de verificar la contraseña; un login correcto lo reinicia."""
    limite = monotonic() - VENTANA_SEGUNDOS
    with _lock:
        for k in [k for k, v in _intentos.items() if v[-1] < limite]:
            del _intentos[k]
        recientes = [t for t in _intentos.get(clave, []) if t >= limite]
        if len(recientes) >= MAX_INTENTOS:
            raise HTTPException(status_code=429, detail="Demasiados intentos. Espera unos minutos.")
        _intentos[clave] = recientes + [monotonic()]

@router.post("/login", response_model=LoginRespuesta)
def iniciar_sesion(datos: LoginDatos, request: Request, session: Session = Depends(get_session)):
    clave = (request.client.host if request.client else "", datos.usuario)
    registrar_intento(clave)

    usuario = session.exec(select(Usuario).where(Usuario.usuario == datos.usuario)).first()
    password_ok = verificar_password(datos.password, usuario.password_hash if usuario else HASH_FICTICIO)
    if not usuario or not password_ok or not usuario.activo:
        raise HTTPException(status_code=401, detail="Usuario o contraseña incorrectos")

    with _lock:
        _intentos.pop(clave, None)

    session.exec(delete(Sesion).where(Sesion.expira <= ahora_utc()))
    token = generar_token()
    session.add(Sesion(
        token_hash=hash_token(token),
        usuario_id=usuario.id,
        expira=ahora_utc() + timedelta(hours=settings.SESION_HORAS)
    ))
    session.commit()
    session.refresh(usuario)
    return LoginRespuesta(token=token, usuario=UsuarioRead.model_validate(usuario))

@router.post("/logout")
def cerrar_sesion(sesion: Sesion = Depends(get_sesion_actual), session: Session = Depends(get_session)):
    session.delete(sesion)
    session.commit()
    return {"mensaje": "Sesión cerrada"}

@router.post("/cambiar-password")
def cambiar_password(
    datos: CambioPassword,
    request: Request,
    sesion: Sesion = Depends(get_sesion_actual),
    session: Session = Depends(get_session)
):
    """Cambia la contraseña propia y cierra las demás sesiones de la cuenta."""
    clave = (request.client.host if request.client else "", f"cambio:{sesion.usuario_id}")
    registrar_intento(clave)
    # 400 y no 401: la sesión sigue siendo válida
    if not verificar_password(datos.actual, sesion.usuario.password_hash):
        raise HTTPException(status_code=400, detail="La contraseña actual no es correcta")
    with _lock:
        _intentos.pop(clave, None)

    sesion.usuario.password_hash = hash_password(datos.nueva)
    session.exec(delete(Sesion).where(Sesion.usuario_id == sesion.usuario_id, Sesion.id != sesion.id))
    session.commit()
    return {"mensaje": "Contraseña actualizada"}

@router.get("/me", response_model=UsuarioRead)
def usuario_actual(usuario: Usuario = Depends(get_usuario_actual)):
    return usuario
