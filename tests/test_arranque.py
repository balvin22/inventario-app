import subprocess
import sys

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text
from sqlmodel import SQLModel

from app.main import app
from tests.conftest import ADMIN_PASSWORD, iniciar_sesion


def test_actualiza_una_base_anterior_sin_perder_datos(base_vacia):
    """Simula la base previa a la autenticación: sin usuarios y sin movimiento.usuario_id."""
    tablas = SQLModel.metadata.tables
    SQLModel.metadata.create_all(base_vacia, tables=[tablas[t] for t in ("periodo", "producto", "semana", "ruta")])
    with base_vacia.begin() as conexion:
        conexion.execute(text(
            "CREATE TABLE movimiento (id INTEGER PRIMARY KEY, fecha TIMESTAMP, cantidad FLOAT, producto_id INTEGER)"
        ))
        conexion.execute(text("INSERT INTO movimiento VALUES (1, '2026-01-01 10:00:00', 7, 1)"))

        for columna in ("unidad", "stock_minimo", "contenido", "contenido_medida", "empaques"):
            conexion.execute(text(f"ALTER TABLE producto DROP COLUMN {columna}"))
        conexion.execute(text("INSERT INTO producto (id, nombre, categoria) VALUES (1, 'Arroz ', 'GRANO')"))

    for _ in range(2):  # la segunda vez no debe cambiar nada
        with TestClient(app):
            pass

    assert "usuario_id" in {c["name"] for c in inspect(base_vacia).get_columns("movimiento")}
    with base_vacia.connect() as conexion:
        assert conexion.execute(text("SELECT cantidad, usuario_id FROM movimiento")).one() == (7, None)
        assert conexion.execute(text("SELECT nombre, unidad, empaques FROM producto")).one() == ("Arroz ", None, None)
        assert conexion.execute(text("SELECT count(*) FROM usuario")).scalar() == 1


def test_admin_password_solo_sirve_para_crear_la_primera_cuenta(admin, monkeypatch):
    monkeypatch.setattr("app.main.settings.ADMIN_PASSWORD", "otra-clave-distinta")
    with TestClient(app) as cliente:
        entrar = lambda clave: cliente.post("/auth/login", json={"usuario": "admin", "password": clave}).status_code
        assert entrar("otra-clave-distinta") == 401
        assert entrar(ADMIN_PASSWORD) == 200


def test_varios_procesos_pueden_arrancar_a_la_vez(base_vacia):
    if base_vacia.dialect.name != "postgresql":
        pytest.skip("El bloqueo de arranque solo aplica a PostgreSQL")
    codigo = "from fastapi.testclient import TestClient; from app.main import app\nwith TestClient(app): pass"
    procesos = [subprocess.Popen([sys.executable, "-c", codigo], stdout=subprocess.DEVNULL) for _ in range(4)]
    assert [p.wait(timeout=60) for p in procesos] == [0] * 4
    with base_vacia.connect() as conexion:
        assert conexion.execute(text("SELECT count(*) FROM usuario")).scalar() == 1


def test_se_recupera_si_la_base_cierra_la_conexion(admin, base_vacia):
    """Neon cierra las conexiones cuando se queda en reposo."""
    if base_vacia.dialect.name != "postgresql":
        pytest.skip("Solo aplica a PostgreSQL")
    assert admin.get("/productos/").status_code == 200
    with base_vacia.connect() as conexion:
        conexion.execution_options(isolation_level="AUTOCOMMIT").execute(text(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = current_database() AND pid <> pg_backend_pid()"
        ))
    assert admin.get("/productos/").status_code == 200


def test_amplia_los_roles_de_una_base_anterior(base_vacia):
    """La base publicada solo conocía ADMIN y OPERADOR."""
    if base_vacia.dialect.name != "postgresql":
        pytest.skip("Solo aplica a PostgreSQL")
    with base_vacia.begin() as conexion:
        conexion.execute(text("DROP TYPE IF EXISTS rol"))
        conexion.execute(text("CREATE TYPE rol AS ENUM ('ADMIN', 'OPERADOR')"))
    for _ in range(2):
        with TestClient(app):
            pass
    datos = {"usuario": "jefa", "nombre": "Jefa", "password": "clave-jefa-1", "rol": "jefe"}
    assert iniciar_sesion("admin", ADMIN_PASSWORD).post("/usuarios/", json=datos).json()["rol"] == "jefe"
