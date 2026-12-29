from contextlib import contextmanager
from sqlalchemy import func, inspect, text
from sqlmodel import SQLModel, create_engine, select, Session
from app.core.config import settings
from app.models.inventory import Rol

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

def esperar_turno(session: Session, clave: str) -> None:
    """
    Hace que las peticiones con la misma clave pasen de una en una hasta que termine su transacción.
    Así, comprobar y guardar es seguro aunque lleguen a la vez. Solo hace falta en PostgreSQL.
    """
    if engine.dialect.name == "postgresql":
        session.exec(select(func.pg_advisory_xact_lock(func.hashtext(clave))))

def create_db_and_tables():
    """Crea las tablas definidas en los modelos"""
    SQLModel.metadata.create_all(engine)
    agregar_columnas_nuevas()
    agregar_roles_nuevos()

# create_all no modifica las tablas que ya existen. Aquí solo se añaden columnas que admiten vacío:
# nunca se cambian ni se borran datos guardados
COLUMNAS_NUEVAS = {
    "movimiento": {
        "usuario_id": "INTEGER REFERENCES usuario(id)",
        "empaques": "JSON", "envio_id": "VARCHAR",
        "ajuste": "VARCHAR", "contado": "FLOAT", "registrado_en": "TIMESTAMP",
        "anulado_en": "TIMESTAMP", "anulado_por": "INTEGER REFERENCES usuario(id)", "motivo_anulacion": "VARCHAR",
    },
    "producto": {
        "unidad": "VARCHAR", "stock_minimo": "FLOAT",
        "contenido": "FLOAT", "contenido_medida": "VARCHAR", "empaques": "JSON",
        "desactivado_en": "TIMESTAMP",
    },
}

def agregar_columnas_nuevas():
    inspector = inspect(engine)
    pendientes = [
        f"ALTER TABLE {tabla} ADD COLUMN {nombre} {tipo}"
        for tabla, columnas in COLUMNAS_NUEVAS.items()
        for nombre, tipo in columnas.items()
        if nombre not in {c["name"] for c in inspector.get_columns(tabla)}
    ]
    if pendientes:
        with engine.begin() as conexion:
            for orden in pendientes:
                conexion.execute(text(orden))

def agregar_roles_nuevos():
    """En PostgreSQL los roles son una lista cerrada: se amplía sin tocar a los usuarios."""
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conexion:
        existentes = set(conexion.execute(text("SELECT unnest(enum_range(NULL::rol))::text")).scalars())
        for rol in Rol:
            if rol.name not in existentes:
                conexion.execute(text(f"ALTER TYPE rol ADD VALUE IF NOT EXISTS '{rol.name}'"))
