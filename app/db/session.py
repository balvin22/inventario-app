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
    echo=True, # Muestra el SQL en consola (útil para debug)
    hide_parameters=True, # Evita que hashes de contraseñas y datos queden en los logs
    connect_args=connect_args
)

def get_session():
    """Dependency para inyección de DB en las rutas"""
    with Session(engine) as session:
        yield session

def create_db_and_tables():
    """Crea las tablas definidas en los modelos"""
    SQLModel.metadata.create_all(engine)
    agregar_autor_a_movimientos()

def agregar_autor_a_movimientos():
    """create_all no modifica tablas existentes: agrega movimiento.usuario_id a las bases anteriores."""
    if "usuario_id" in {c["name"] for c in inspect(engine).get_columns("movimiento")}:
        return
    # En PostgreSQL, IF NOT EXISTS cubre el arranque simultáneo de varios procesos
    si_no_existe = "IF NOT EXISTS " if engine.dialect.name == "postgresql" else ""
    with engine.begin() as conexion:
        conexion.execute(text(
            f"ALTER TABLE movimiento ADD COLUMN {si_no_existe}usuario_id INTEGER REFERENCES usuario(id)"
        ))