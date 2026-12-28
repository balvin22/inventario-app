from contextlib import contextmanager
from sqlalchemy import inspect, text
from sqlmodel import SQLModel, create_engine, Session
from app.core.config import settings

# 1. Obtenemos la URL desde nuestra configuración
connection_string = settings.DATABASE_URL

# 2. Argumentos especiales solo para SQLite (para que no falle con hilos)
connect_args = {}
if "sqlite" in connection_string:
    connect_args["check_same_thread"] = False

# 3. Creamos el motor de base de datos
engine = create_engine(
    connection_string, 
    echo=settings.SQL_ECHO,
    pool_pre_ping=True, # Neon cierra las conexiones inactivas: se comprueban antes de reutilizarlas
    hide_parameters=True, # Evita que hashes de contraseñas y datos queden en los logs
    connect_args=connect_args
)

def get_session():
    """Dependency para inyección de DB en las rutas"""
    with Session(engine) as session:
        yield session

@contextmanager
def bloqueo_de_arranque():
    """Evita que varios procesos preparen la BD a la vez. Solo hace falta en PostgreSQL."""
    if engine.dialect.name != "postgresql":
        yield
        return
    with engine.begin() as conexion:
        # Se libera solo al terminar la transacción; el número es un identificador arbitrario
        conexion.execute(text("SELECT pg_advisory_xact_lock(727001)"))
        yield

def create_db_and_tables():
    """Crea las tablas definidas en los modelos"""
    SQLModel.metadata.create_all(engine)
    agregar_autor_a_movimientos()

def agregar_autor_a_movimientos():
    """create_all no modifica tablas existentes: agrega movimiento.usuario_id a las bases anteriores."""
    if "usuario_id" in {c["name"] for c in inspect(engine).get_columns("movimiento")}:
        return
    with engine.begin() as conexion:
        conexion.execute(text("ALTER TABLE movimiento ADD COLUMN usuario_id INTEGER REFERENCES usuario(id)"))