from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI
from sqlmodel import Session, select
from app.core import historial as _historial # noqa: F401  (activa el registro de cambios)
from app.core.auth import get_usuario_actual
from app.core.config import settings
from app.core.security import hash_password
from app.db.session import bloqueo_de_arranque, create_db_and_tables, engine
from app.models.inventory import Rol, Usuario
from app.schemas.usuario import UsuarioCreate
from fastapi.middleware.cors import CORSMiddleware
# 1. Importar el router
from app.routers import auth, historial, periodos, productos, movimientos, reportes, rutas, usuarios

def crear_primer_admin():
    """Crea el administrador inicial desde las variables de entorno si no hay usuarios."""
    with Session(engine) as session:
        if session.exec(select(Usuario.id)).first():
            return
        if not settings.ADMIN_PASSWORD:
            print("AVISO: no hay usuarios. Define ADMIN_PASSWORD (y ADMIN_USUARIO) y reinicia para crear el administrador.")
            return
        datos = UsuarioCreate(
            usuario=settings.ADMIN_USUARIO, nombre="Administrador",
            password=settings.ADMIN_PASSWORD, rol=Rol.ADMIN
        )
        session.add(Usuario(
            usuario=datos.usuario, nombre=datos.nombre,
            password_hash=hash_password(datos.password), rol=datos.rol
        ))
        session.commit()

@asynccontextmanager
async def lifespan(app: FastAPI):
    with bloqueo_de_arranque():
        create_db_and_tables()
        crear_primer_admin()
    yield

app = FastAPI(
    title="Sistema de Inventario",
    lifespan=lifespan
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins, # Se configura con CORS_ORIGINS
    allow_methods=["*"],
    allow_headers=["*"],
    max_age=7200, # El navegador recuerda el permiso y evita una consulta previa en cada petición
)
# 2. Incluir el router en la app
app.include_router(auth.router)
app.include_router(usuarios.router)
app.include_router(historial.router)

# Todo lo demás exige sesión; las acciones que dependen del rol se marcan en cada router
con_sesion = [Depends(get_usuario_actual)]
app.include_router(periodos.router, dependencies=con_sesion)
app.include_router(productos.router, dependencies=con_sesion)
app.include_router(movimientos.router, dependencies=con_sesion)
app.include_router(reportes.router, dependencies=con_sesion)
app.include_router(rutas.router, dependencies=con_sesion)

@app.get("/")
def read_root():
    return {"mensaje": "API lista y organizada"}