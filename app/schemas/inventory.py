from sqlmodel import Field, SQLModel
from datetime import datetime, timezone
from pydantic import field_serializer, field_validator, model_validator
from typing import Literal, Optional, List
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

# --- EMPAQUES ---
class Empaque(SQLModel):
    nombre: str
    unidades: float

    @field_validator("nombre")
    @classmethod
    def validar_nombre(cls, v):
        v = v.strip()
        if not 0 < len(v) <= 20:
            raise ValueError("El nombre del empaque debe tener entre 1 y 20 caracteres")
        return v

    @field_validator("unidades")
    @classmethod
    def validar_unidades(cls, v):
        if not (0 < v < math.inf):
            raise ValueError("Las unidades por empaque deben ser mayores que cero")
        return v

class EmpaqueContado(Empaque):
    """Cuántos empaques completos se contaron: 10 cajas de 24."""
    cantidad: int

    @field_validator("cantidad")
    @classmethod
    def validar_cantidad(cls, v):
        if v <= 0:
            raise ValueError("El número de empaques debe ser mayor que cero")
        return v

def sin_repetir(empaques: Optional[list]) -> Optional[list]:
    if empaques and len({(e.nombre.lower(), e.unidades) for e in empaques}) != len(empaques):
        raise ValueError("Hay dos empaques iguales")
    return empaques or None

class ConEmpaques(SQLModel):
    # Puede combinar varios; lo que falte hasta la cantidad total son unidades sueltas
    empaques: Optional[List[EmpaqueContado]] = None

    @field_validator("empaques")
    @classmethod
    def validar_empaques(cls, v):
        return sin_repetir(v)

# --- MOVIMIENTOS ---

class ConEnvio(SQLModel):
    # Lo genera el formulario. Repetir la petición con el mismo valor no registra nada nuevo
    envio_id: Optional[str] = Field(default=None, min_length=16, max_length=64)

# Campos comunes, sin validar: las lecturas no deben fallar por datos antiguos
class MovimientoBase(ConEmpaques):
    fecha: Optional[datetime] = None
    producto_id: int
    cantidad: float
    tipo: TipoMovimiento
    periodo_id: int
    semana_id: Optional[int] = None
    destino_tipo: Optional[TipoDestino] = None
    ruta_nombre: Optional[str] = None
    nota_terceros: Optional[str] = None

class MovimientoCreate(MovimientoBase, ConEnvio):
    @field_validator("fecha")
    @classmethod
    def normalizar_fecha(cls, v):
        return a_utc_naive(v)

    @field_validator("cantidad")
    @classmethod
    def validar_cantidad(cls, v):
        return cantidad_positiva(v)

class ItemDespacho(ConEmpaques):
    producto_id: int
    cantidad: float

    @field_validator("cantidad")
    @classmethod
    def validar_cantidad(cls, v):
        return cantidad_positiva(v)

class DespachoCreate(ConEnvio):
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

class AjusteCreate(ConEnvio):
    """Deja las existencias de un producto en lo que se contó en bodega."""
    producto_id: int
    periodo_id: int
    contado: float
    esperado: float # Las existencias que mostraba la pantalla al contar
    motivo: Literal["conteo", "dano", "vencimiento", "perdida"] = "conteo"

    @field_validator("contado")
    @classmethod
    def validar_contado(cls, v):
        if not (0 <= v < math.inf):
            raise ValueError("Lo contado no puede ser menor que cero")
        return v

class AnulacionCreate(SQLModel):
    motivo: str

    @field_validator("motivo")
    @classmethod
    def validar_motivo(cls, v):
        v = v.strip()
        if not 3 <= len(v) <= 200:
            raise ValueError("Escribe el motivo (entre 3 y 200 caracteres)")
        return v

class MovimientoUpdate(ConEmpaques):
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
    ajuste: Optional[str] = None
    contado: Optional[float] = None
    registrado_en: Optional[datetime] = None
    anulado_en: Optional[datetime] = None
    anulado_por_nombre: Optional[str] = None
    motivo_anulacion: Optional[str] = None
    # Opcional: Agregar nombre del producto para evitar joins extras en frontend
    # producto_nombre: Optional[str] = None 

    @field_serializer("fecha", "registrado_en", "anulado_en")
    def fecha_en_utc(self, v: Optional[datetime]) -> Optional[str]:
        # Se indica la zona (UTC) para que el navegador la convierta a la hora local
        return v and v.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")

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
    contenido: Optional[float] = None
    contenido_medida: Optional[str] = None
    empaques: Optional[List[Empaque]] = None

class ProductoCreate(ProductoBase):
    contenido_medida: Optional[Literal["g", "kg", "lb", "ml", "L", "m"]] = None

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

    @field_validator("contenido")
    @classmethod
    def validar_contenido(cls, v):
        if v is not None and not (0 < v < math.inf):
            raise ValueError("El contenido debe ser mayor que cero")
        return v

    @field_validator("empaques")
    @classmethod
    def validar_empaques(cls, v):
        return sin_repetir(v)

    @model_validator(mode="after")
    def validar_medida(self):
        if (self.contenido is None) != (self.contenido_medida is None):
            raise ValueError("Indica cuánto trae cada unidad y en qué medida")
        return self

class ProductoRead(ProductoBase):
    id: int
    activo: bool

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