from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import field_validator

class Settings(BaseSettings):
    PROJECT_NAME: str = "Inventario API"
    VERSION: str = "1.0.0"
    
    # Esta línea es la clave: 
    # Busca la variable DATABASE_URL en el sistema (Render). 
    # Si no la encuentra, usa sqlite (Local).
    DATABASE_URL: str = "sqlite:///./database.db"

    # Dominios del frontend autorizados (separados por comas)
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Primer administrador: se crea al arrancar solo si no hay usuarios
    ADMIN_USUARIO: str = "admin"
    ADMIN_PASSWORD: Optional[str] = None

    SESION_HORAS: int = 12

    # Para las fechas que se imprimen: el servidor trabaja en UTC
    ZONA_HORARIA: str = "America/Bogota"

    # Muestra cada consulta SQL en consola (solo para depurar)
    SQL_ECHO: bool = False

    model_config = SettingsConfigDict(
        env_file=".env",
        case_sensitive=True,
        extra="ignore"
    )

    @field_validator("DATABASE_URL", mode="before")
    def corregir_url_postgres(cls, v: str):
        if v and v.startswith("postgres://"):
            return v.replace("postgres://", "postgresql://", 1)
        return v

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.CORS_ORIGINS.split(",") if o.strip()]

settings = Settings()