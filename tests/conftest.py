"""
Las pruebas BORRAN todas las tablas de la base que usan. Por eso ignoran DATABASE_URL y el
archivo .env: trabajan con un SQLite temporal o con TEST_DATABASE_URL, cuyo nombre de base
debe contener "test".
"""
import os
import tempfile

from sqlalchemy.engine import make_url

ADMIN_PASSWORD = "clave-admin-pruebas"

url_pruebas = os.environ.get("TEST_DATABASE_URL")
if url_pruebas:
    if "test" not in (make_url(url_pruebas).database or ""):
        raise RuntimeError('TEST_DATABASE_URL debe apuntar a una base cuyo nombre contenga "test"')
else:
    url_pruebas = f"sqlite:///{tempfile.mkdtemp()}/test.db"

# Se definen antes de importar la app; tienen prioridad sobre el .env
os.environ.update(
    DATABASE_URL=url_pruebas,
    ADMIN_USUARIO="admin",
    ADMIN_PASSWORD=ADMIN_PASSWORD,
    CORS_ORIGINS="http://localhost:5173",
    SESION_HORAS="12",
)

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlmodel import SQLModel

from app.db.session import engine
from app.main import app
from app.routers import auth

engine.echo = False

if engine.dialect.name == "sqlite":
    # SQLite no comprueba las claves foráneas por defecto; PostgreSQL sí
    @event.listens_for(engine, "connect")
    def activar_claves_foraneas(conexion, _):
        conexion.execute("PRAGMA foreign_keys=ON")


@pytest.fixture
def base_vacia():
    """Base sin tablas y sin intentos de inicio de sesión acumulados."""
    SQLModel.metadata.drop_all(engine)
    auth._intentos.clear()
    yield engine
    SQLModel.metadata.drop_all(engine)


@pytest.fixture
def anonimo(base_vacia):
    """Cliente sin sesión. Al entrar se ejecuta el arranque real de la app."""
    with TestClient(app) as cliente:
        yield cliente


def iniciar_sesion(usuario: str, password: str) -> TestClient:
    respuesta = TestClient(app).post("/auth/login", json={"usuario": usuario, "password": password})
    assert respuesta.status_code == 200, respuesta.text
    return TestClient(app, headers={"Authorization": f"Bearer {respuesta.json()['token']}"})


@pytest.fixture
def admin(anonimo):
    return iniciar_sesion("admin", ADMIN_PASSWORD)


@pytest.fixture
def operador(admin):
    datos = {"usuario": "ana", "nombre": "Ana Díaz", "password": "clave-ana-1"}
    assert admin.post("/usuarios/", json=datos).status_code == 200
    return iniciar_sesion("ana", "clave-ana-1")


def crear_usuario(admin, rol):
    clave = f"clave-{rol}-1"
    assert admin.post("/usuarios/", json={"usuario": rol, "nombre": f"Persona {rol}", "password": clave, "rol": rol}).status_code == 200
    return iniciar_sesion(rol, clave)


@pytest.fixture
def jefe(admin):
    return crear_usuario(admin, "jefe")


@pytest.fixture
def consulta(admin):
    return crear_usuario(admin, "consulta")


class Datos:
    """Atajos para crear datos a través de la API."""

    def __init__(self, cliente):
        self.cliente = cliente

    def _crear(self, url, datos):
        respuesta = self.cliente.post(url, json=datos)
        assert respuesta.status_code == 200, respuesta.text
        return respuesta.json()

    def producto(self, nombre="Arroz", categoria="grano"):
        return self._crear("/productos/", {"nombre": nombre, "categoria": categoria})["id"]

    def periodo(self, nombre="Enero"):
        return self._crear("/periodos/", {
            "nombre": nombre, "fecha_inicio": "2026-01-01T00:00", "fecha_fin": "2026-01-31T00:00"
        })["id"]

    def semana(self, periodo_id, numero=1):
        return self._crear(f"/periodos/{periodo_id}/semanas", {
            "numero": numero, "periodo_id": periodo_id,
            "fecha_inicio": "2026-01-01T00:00", "fecha_fin": "2026-01-07T00:00"
        })["id"]

    def ruta(self, nombre="Ruta Norte"):
        return self._crear("/rutas/", {"nombre": nombre})["id"]

    def entrada(self, producto_id, periodo_id, cantidad=10, **extra):
        return self._crear("/movimientos/", {
            "producto_id": producto_id, "periodo_id": periodo_id, "cantidad": cantidad, "tipo": "entrada", **extra
        })

    def salida(self, producto_id, periodo_id, cantidad=1, ruta="Ruta Norte", **extra):
        return self._crear("/movimientos/", {
            "producto_id": producto_id, "periodo_id": periodo_id, "cantidad": cantidad,
            "tipo": "salida", "destino_tipo": "ruta", "ruta_nombre": ruta, **extra
        })


@pytest.fixture
def datos(admin):
    return Datos(admin)
