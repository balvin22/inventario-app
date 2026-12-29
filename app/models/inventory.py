from typing import Optional
from sqlmodel import SQLModel, Field, Relationship
from enum import Enum
from datetime import datetime
from sqlalchemy import JSON, Column

# --- ENUMS ---
class CategoriaProducto(str, Enum):
    GRANO = "grano"
    GALERIA = "galeria"
    ASEO = "aseo"

class TipoMovimiento(str, Enum):
    ENTRADA = "entrada"
    SALIDA = "salida"

class TipoDestino(str, Enum):
    RUTA = "ruta"
    TERCERO = "tercero"

class Rol(str, Enum):
    ADMIN = "admin"
    JEFE = "jefe" # Jefe de bodega: todo menos los usuarios
    OPERADOR = "operador"
    CONSULTA = "consulta" # Solo ve y descarga

# --- TABLAS (MODELOS) ---

class Usuario(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    usuario: str = Field(index=True, unique=True)
    nombre: str
    password_hash: str
    rol: Rol = Rol.OPERADOR
    activo: bool = True

class Sesion(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    token_hash: str = Field(index=True, unique=True)
    usuario_id: int = Field(foreign_key="usuario.id", index=True)
    expira: datetime
    usuario: Usuario = Relationship()

class Periodo(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    nombre: str
    fecha_inicio: datetime
    fecha_fin: datetime
    activo: bool = True
    semanas: list["Semana"] = Relationship(back_populates="periodo")

class Semana(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    numero: int
    fecha_inicio: datetime
    fecha_fin: datetime
    periodo_id: int = Field(foreign_key="periodo.id")
    periodo: Periodo = Relationship(back_populates="semanas")

class Producto(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    nombre: str
    categoria: CategoriaProducto 
    descripcion: Optional[str] = None
    unidad: Optional[str] = None # En qué se cuentan las cantidades: bolsa, libra, taco...
    contenido: Optional[float] = None # Lo que trae cada unidad: 500
    contenido_medida: Optional[str] = None # ... g
    # Formas en que puede venir: [{"nombre": "caja", "unidades": 24}, ...]. La primera es la habitual
    empaques: Optional[list] = Field(default=None, sa_column=Column(JSON(none_as_null=True)))
    stock_minimo: Optional[float] = None # Por debajo o igual, se avisa de que está por agotarse
    desactivado_en: Optional[datetime] = None # Con fecha: no se ofrece en registros nuevos

    @property
    def activo(self) -> bool:
        return self.desactivado_en is None

class Movimiento(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    fecha: datetime = Field(default_factory=datetime.utcnow)
    cantidad: float
    tipo: TipoMovimiento 
    
    # Relaciones
    producto_id: int = Field(foreign_key="producto.id")
    periodo_id: int = Field(foreign_key="periodo.id")
    semana_id: Optional[int] = Field(default=None, foreign_key="semana.id")
    
    # Quién lo registró (vacío en los movimientos anteriores a la autenticación)
    usuario_id: Optional[int] = Field(default=None, foreign_key="usuario.id")
    usuario: Optional[Usuario] = Relationship(sa_relationship_kwargs={"foreign_keys": "Movimiento.usuario_id"})

    # Un movimiento anulado se conserva, pero no cuenta en las existencias ni en los reportes
    anulado_en: Optional[datetime] = None
    anulado_por: Optional[int] = Field(default=None, foreign_key="usuario.id")
    anulador: Optional[Usuario] = Relationship(sa_relationship_kwargs={"foreign_keys": "Movimiento.anulado_por"})
    motivo_anulacion: Optional[str] = None

    # Cómo se contó, si fue por empaques: [{"nombre": "caja", "unidades": 24, "cantidad": 10}, ...].
    # "cantidad" siempre es el total en unidades, sueltas incluidas.
    # Se copia del producto para que cambiar sus empaques no altere lo ya registrado
    empaques: Optional[list] = Field(default=None, sa_column=Column(JSON(none_as_null=True)))

    # Solo en los ajustes de existencias: el motivo y lo que se contó en bodega. La cantidad es la diferencia
    ajuste: Optional[str] = None
    contado: Optional[float] = None

    # Cuándo se anotó (UTC). La fecha del movimiento la escribe la persona; esta, no
    registrado_en: Optional[datetime] = Field(default_factory=datetime.utcnow)

    # Identifica el envío del formulario: si se repite por un corte de conexión, no se registra dos veces
    envio_id: Optional[str] = None

    # Salidas
    destino_tipo: Optional[TipoDestino] = None
    ruta_nombre: Optional[str] = None
    nota_terceros: Optional[str] = None

    @property
    def usuario_nombre(self) -> Optional[str]:
        return self.usuario.nombre if self.usuario else None

    @property
    def anulado_por_nombre(self) -> Optional[str]:
        return self.anulador.nombre if self.anulador else None

# Toda suma de cantidades debe llevar esta condición
VIGENTE = Movimiento.anulado_en.is_(None)

class Ruta(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    nombre: str = Field(index=True, unique=True)
    descripcion: Optional[str] = None
    activa: bool = True 

class Cambio(SQLModel, table=True):
    """Historial de ediciones y borrados. Lo escribe app/core/historial.py."""
    id: Optional[int] = Field(default=None, primary_key=True)
    fecha: datetime = Field(default_factory=datetime.utcnow)
    usuario_id: Optional[int] = Field(default=None, foreign_key="usuario.id")
    usuario: Optional[Usuario] = Relationship()
    accion: str # editar | eliminar | anular | restaurar | desactivar | reactivar
    entidad: str
    entidad_id: int
    titulo: str
    antes: dict = Field(sa_column=Column(JSON, nullable=False))
    despues: Optional[dict] = Field(default=None, sa_column=Column(JSON))

    @property
    def usuario_nombre(self) -> Optional[str]:
        return self.usuario.nombre if self.usuario else None
