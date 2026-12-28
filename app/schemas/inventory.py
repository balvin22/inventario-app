from sqlmodel import SQLModel
from datetime import datetime, timezone
from pydantic import field_serializer, field_validator
from typing import Optional, List
from app.models.inventory import CategoriaProducto, TipoMovimiento, TipoDestino
import math

def a_utc_naive(valor: Optional[datetime]) -> Optional[datetime]:
    """La BD guarda las fechas en UTC sin zona horaria."""
    if valor is not None and valor.tzinfo is not None:
        return valor.astimezone(timezone.utc).replace(tzinfo=None)
    return valor

def cantidad_positiva(valor: Optional[float]) -> Optional[float]:
    if valor is not None and not (0 < valor < math.inf):
        raise ValueError("La cantidad debe ser mayor que cero")
    return valor

# --- MOVIMIENTOS ---

# Campos comunes, sin validar: las lecturas no deben fallar por datos antiguos
class MovimientoBase(SQLModel):
    fecha: Optional[datetime] = None
    producto_id: int
    cantidad: float
    tipo: TipoMovimiento
    periodo_id: int
    semana_id: Optional[int] = None
    destino_tipo: Optional[TipoDestino] = None
    ruta_nombre: Optional[str] = None
    nota_terceros: Optional[str] = None

class MovimientoCreate(MovimientoBase):
    @field_validator("fecha")
    @classmethod
    def normalizar_fecha(cls, v):
        return a_utc_naive(v)

    @field_validator("cantidad")
    @classmethod
    def validar_cantidad(cls, v):
        return cantidad_positiva(v)

class ItemDespacho(SQLModel):
    producto_id: int
    cantidad: float

    @field_validator("cantidad")
    @classmethod
    def validar_cantidad(cls, v):
        return cantidad_positiva(v)

class DespachoCreate(SQLModel):
    """Salida de varios productos hacia un mismo destino."""
    fecha: Optional[datetime] = None
    periodo_id: int
    semana_id: Optional[int] = None
    destino_tipo: TipoDestino
    ruta_nombre: Optional[str] = None
    nota_terceros: Optional[str] = None
    items: List[ItemDespacho]

    @field_validator("fecha")
    @classmethod
    def normalizar_fecha(cls, v):
        return a_utc_naive(v)

    @field_validator("items")
    @classmethod
    def validar_items(cls, v):
        if not v:
            raise ValueError("El despacho no tiene productos")
        if len({i.producto_id for i in v}) != len(v):
            raise ValueError("Hay productos repetidos en el despacho")
        return v

class MovimientoUpdate(SQLModel):
    fecha: Optional[datetime] = None
    producto_id: Optional[int] = None
    cantidad: Optional[float] = None
    tipo: Optional[TipoMovimiento] = None
    periodo_id: Optional[int] = None
    semana_id: Optional[int] = None
    destino_tipo: Optional[TipoDestino] = None
    ruta_nombre: Optional[str] = None
    nota_terceros: Optional[str] = None

    @field_validator("fecha")
    @classmethod
    def normalizar_fecha(cls, v):
        return a_utc_naive(v)

    @field_validator("cantidad")
    @classmethod
    def validar_cantidad(cls, v):
        return cantidad_positiva(v)

    @field_validator("fecha", "producto_id", "cantidad", "tipo", "periodo_id")
    @classmethod
    def rechazar_nulos(cls, v):
        # Se pueden omitir, pero no enviar como null: son obligatorios en la BD
        if v is None:
            raise ValueError("Este campo no puede ser nulo")
        return v

class MovimientoRead(MovimientoBase):
    id: int
    fecha: datetime
    usuario_id: Optional[int] = None
    usuario_nombre: Optional[str] = None
    # Opcional: Agregar nombre del producto para evitar joins extras en frontend
    # producto_nombre: Optional[str] = None 

    @field_serializer("fecha")
    def fecha_en_utc(self, v: datetime) -> str:
        # Se indica la zona (UTC) para que el navegador la convierta a la hora local
        return v.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")

# --- NUEVO: SCHEMA DE PAGINACIÓN ---
# Esto es lo que devolveremos al frontend
class MovimientoPaginated(SQLModel):
    data: List[MovimientoRead]
    total: int
    page: int
    limit: int
    total_pages: int

# --- PERIODOS ---
class PeriodoCreate(SQLModel):
    nombre: str
    fecha_inicio: datetime
    fecha_fin: datetime
    activo: bool = True

class PeriodoRead(PeriodoCreate):
    id: int

# --- SEMANAS ---
class SemanaCreate(SQLModel):
    numero: int
    fecha_inicio: datetime
    fecha_fin: datetime
    periodo_id: int

class SemanaRead(SemanaCreate):
    id: int

# --- PRODUCTOS ---
class ProductoBase(SQLModel):
    nombre: str
    categoria: CategoriaProducto
    descripcion: Optional[str] = None
    unidad: Optional[str] = None
    stock_minimo: Optional[float] = None

class ProductoCreate(ProductoBase):
    @field_validator("nombre")
    @classmethod
    def validar_nombre(cls, v):
        v = v.strip()
        if not v:
            raise ValueError("El nombre es obligatorio")
        return v

    @field_validator("unidad")
    @classmethod
    def validar_unidad(cls, v):
        v = (v or "").strip()
        if len(v) > 20:
            raise ValueError("La unidad admite hasta 20 caracteres")
        return v or None

    @field_validator("stock_minimo")
    @classmethod
    def validar_minimo(cls, v):
        if v is not None and not (0 < v < math.inf):
            raise ValueError("El stock mínimo debe ser mayor que cero")
        return v

class ProductoRead(ProductoBase):
    id: int

# --- RUTAS ---
class RutaCreate(SQLModel):
    nombre: str
    descripcion: Optional[str] = None

class RutaRead(RutaCreate):
    id: int
    activa: bool
    
class StockItem(SQLModel):
    producto_id: int
    nombre: str
    categoria: str
    total_entradas: float
    total_salidas: float
    stock_actual: float
    total_terceros: float = 0