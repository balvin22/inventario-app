from typing import Annotated, Optional
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from app.models.inventory import Rol

# El nombre de usuario no distingue mayúsculas
NombreUsuario = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, min_length=3, max_length=50)]
Nombre = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Password = Annotated[str, Field(min_length=8, max_length=128)]

class LoginDatos(BaseModel):
    usuario: Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, max_length=50)]
    password: Annotated[str, Field(max_length=128)]

class UsuarioCreate(BaseModel):
    # Que la contraseña no aparezca en los logs si falla la validación al arrancar
    model_config = ConfigDict(hide_input_in_errors=True)

    usuario: NombreUsuario
    nombre: Nombre
    password: Password
    rol: Rol = Rol.OPERADOR

class UsuarioUpdate(BaseModel):
    nombre: Optional[Nombre] = None
    password: Optional[Password] = None
    rol: Optional[Rol] = None
    activo: Optional[bool] = None

    @field_validator("*")
    @classmethod
    def rechazar_nulos(cls, v):
        # Se pueden omitir, pero no enviar como null
        if v is None:
            raise ValueError("Este campo no puede ser nulo")
        return v

class CambioPassword(BaseModel):
    actual: Annotated[str, Field(max_length=128)]
    nueva: Password

class UsuarioRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    usuario: str
    nombre: str
    rol: Rol
    activo: bool

class LoginRespuesta(BaseModel):
    token: str
    usuario: UsuarioRead
