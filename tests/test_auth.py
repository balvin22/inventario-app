from datetime import datetime

import pytest
from sqlmodel import Session, select

from app.models.inventory import Sesion, Usuario
from tests.conftest import ADMIN_PASSWORD, iniciar_sesion


def entrar(cliente, usuario, password):
    return cliente.post("/auth/login", json={"usuario": usuario, "password": password})


def id_de(admin, usuario):
    return next(u["id"] for u in admin.get("/usuarios/").json() if u["usuario"] == usuario)


def test_login_no_distingue_mayusculas_ni_expone_el_hash(anonimo):
    respuesta = entrar(anonimo, " ADMIN ", ADMIN_PASSWORD)
    assert respuesta.status_code == 200
    assert respuesta.json()["usuario"]["rol"] == "admin"
    assert "hash" not in respuesta.text


def test_en_la_base_no_se_guardan_ni_la_clave_ni_el_token(anonimo, base_vacia):
    token = entrar(anonimo, "admin", ADMIN_PASSWORD).json()["token"]
    with Session(base_vacia) as session:
        assert ADMIN_PASSWORD not in session.exec(select(Usuario)).one().password_hash
        assert session.exec(select(Sesion)).one().token_hash != token


def test_mismo_error_para_clave_incorrecta_y_usuario_inexistente(anonimo):
    mala, nadie = entrar(anonimo, "admin", "incorrecta"), entrar(anonimo, "nadie", "incorrecta")
    assert mala.status_code == nadie.status_code == 401
    assert mala.json() == nadie.json()


def test_bloqueo_tras_muchos_intentos_solo_para_ese_usuario(anonimo):
    estados = [entrar(anonimo, "nadie", "incorrecta").status_code for _ in range(11)]
    assert estados == [401] * 10 + [429]
    assert entrar(anonimo, "admin", ADMIN_PASSWORD).status_code == 200


def test_cerrar_sesion_invalida_el_token(admin):
    assert admin.get("/auth/me").status_code == 200
    assert admin.post("/auth/logout").status_code == 200
    assert admin.get("/auth/me").status_code == 401


def test_sesion_expirada(admin, base_vacia):
    with Session(base_vacia) as session:
        sesion = session.exec(select(Sesion)).one()
        sesion.expira = datetime(2020, 1, 1)
        session.add(sesion)
        session.commit()
    assert admin.get("/auth/me").status_code == 401


def test_desactivar_un_usuario_cierra_su_sesion_y_le_impide_entrar(admin, operador, anonimo):
    ana = id_de(admin, "ana")
    assert admin.patch(f"/usuarios/{ana}", json={"activo": False}).status_code == 200
    assert operador.get("/auth/me").status_code == 401
    assert entrar(anonimo, "ana", "clave-ana-1").status_code == 401
    assert admin.patch(f"/usuarios/{ana}", json={"activo": True}).status_code == 200
    assert entrar(anonimo, "ana", "clave-ana-1").status_code == 200


def test_cambiar_la_clave_cierra_las_otras_sesiones(admin, operador):
    assert admin.patch(f"/usuarios/{id_de(admin, 'ana')}", json={"password": "clave-ana-2"}).status_code == 200
    assert operador.get("/auth/me").status_code == 401

    otra = iniciar_sesion("admin", ADMIN_PASSWORD)
    assert admin.patch(f"/usuarios/{id_de(admin, 'admin')}", json={"password": "clave-nueva-1"}).status_code == 200
    assert otra.get("/auth/me").status_code == 401
    assert admin.get("/auth/me").status_code == 200  # la sesión que hizo el cambio sigue abierta


@pytest.mark.parametrize("cambio", [{"activo": False}, {"rol": "operador"}])
def test_un_administrador_no_puede_bloquearse_a_si_mismo(admin, cambio):
    assert admin.patch(f"/usuarios/{id_de(admin, 'admin')}", json=cambio).status_code == 400


def test_usuarios_duplicados_y_claves_cortas(admin, operador):
    base = {"usuario": "ANA", "nombre": "Otra", "password": "clave-larga-1"}
    assert admin.post("/usuarios/", json=base).status_code == 409
    assert admin.post("/usuarios/", json={**base, "usuario": "eva", "password": "corta"}).status_code == 422


@pytest.mark.parametrize("origen, permitido", [("http://localhost:5173", True), ("https://otro.example", False)])
def test_cors_solo_acepta_los_origenes_configurados(anonimo, origen, permitido):
    cabecera = anonimo.get("/", headers={"Origin": origen}).headers.get("access-control-allow-origin")
    assert (cabecera == origen) is permitido
