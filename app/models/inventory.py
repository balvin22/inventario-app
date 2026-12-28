from typing import Optional
from sqlmodel import SQLModel, Field, Relationship
from enum import Enum
from datetime import datetime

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
    OPERADOR = "operador"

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
    usuario: Optional[Usuario] = Relationship()

    # Salidas
    destino_tipo: Optional[TipoDestino] = None
    ruta_nombre: Optional[str] = None
    nota_terceros: Optional[str] = None

    @property
    def usuario_nombre(self) -> Optional[str]:
        return self.usuario.nombre if self.usuario else None

class Ruta(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    nombre: str = Field(index=True, unique=True)
    descripcion: Optional[str] = None
    activa: bool = True 