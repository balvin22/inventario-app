import re
from datetime import timedelta

import pytest
from sqlmodel import Session, update

from app.main import app
from app.models.inventory import Movimiento
from app.core.auth import ahora_utc

PUBLICAS = {("GET", "/"), ("POST", "/auth/login")}

# Toda ruta nueva exige sesión; si además depende del rol, se agrega aquí
SOLO_JEFATURA = {
    ("GET", "/historial/"),
    ("POST", "/movimientos/{movimiento_id}/anular"), ("POST", "/movimientos/{movimiento_id}/restaurar"),
    ("POST", "/movimientos/ajuste"),
    ("POST", "/productos/"), ("PUT", "/productos/{producto_id}"), 
    ("POST", "/productos/{producto_id}/desactivar"), ("POST", "/productos/{producto_id}/reactivar"),
    ("POST", "/periodos/"), ("PUT", "/periodos/{id}"), 
    ("POST", "/periodos/{id}/desactivar"), ("POST", "/periodos/{id}/reactivar"),
    ("POST", "/periodos/{periodo_id}/semanas"),
    ("PUT", "/periodos/semanas/{semana_id}"), ("DELETE", "/periodos/semanas/{semana_id}"),
    ("POST", "/rutas/"), ("PUT", "/rutas/{ruta_id}"), 
    ("POST", "/rutas/{ruta_id}/desactivar"), ("POST", "/rutas/{ruta_id}/reactivar"),
}
SOLO_ADMIN = {("GET", "/usuarios/"), ("POST", "/usuarios/"), ("PATCH", "/usuarios/{usuario_id}"), ("GET", "/historial/resumen")}
REGISTRAR = {("POST", "/movimientos/"), ("POST", "/movimientos/despacho"), ("PATCH", "/movimientos/{movimiento_id}")}

RUTAS = {(metodo.upper(), ruta) for ruta, metodos in app.openapi()["paths"].items() for metodo in metodos}


def rutas_con_estado(cliente, estado, rutas):
    return {
        (metodo, ruta) for metodo, ruta in rutas
        if cliente.request(metodo, re.sub(r"\{.*?\}", "999999", ruta)).status_code == estado
    }


def test_sin_sesion_solo_responden_las_rutas_publicas(anonimo):
    assert RUTAS - rutas_con_estado(anonimo, 401, RUTAS) == PUBLICAS


def test_token_invalido(anonimo):
    assert anonimo.get("/productos/", headers={"Authorization": "Bearer inventado"}).status_code == 401


@pytest.mark.parametrize("rol, prohibidas", [
    ("admin", set()), ("jefe", SOLO_ADMIN), ("operador", SOLO_ADMIN | SOLO_JEFATURA), ("consulta", SOLO_ADMIN | SOLO_JEFATURA | REGISTRAR),
])
def test_acciones_prohibidas_por_rol(request, rol, prohibidas):
    # /auth/logout cerraría la sesión con la que se está probando
    assert rutas_con_estado(request.getfixturevalue(rol), 403, RUTAS - {("POST", "/auth/logout")}) == prohibidas


def test_el_operador_registra_y_edita_pero_no_anula(datos, operador):
    producto, periodo = datos.producto(), datos.periodo()
    mov = operador.post("/movimientos/", json={
        "producto_id": producto, "periodo_id": periodo, "cantidad": 5, "tipo": "entrada"
    }).json()
    assert operador.patch(f"/movimientos/{mov['id']}", json={"cantidad": 6}).status_code == 200
    assert operador.post(f"/movimientos/{mov['id']}/anular", json={"motivo": "Repetido"}).status_code == 403


def test_el_operador_solo_corrige_lo_suyo_y_reciente(admin, jefe, operador, datos, base_vacia):
    producto, periodo = datos.producto(), datos.periodo()
    ajeno = datos.entrada(producto, periodo)["id"]
    propio = operador.post("/movimientos/", json={"producto_id": producto, "periodo_id": periodo, "cantidad": 5, "tipo": "entrada"}).json()
    editar = lambda quien, cual: quien.patch(f"/movimientos/{cual}", json={"cantidad": 6}).status_code
    assert propio["registrado_en"].endswith("Z")
    assert (editar(operador, propio["id"]), editar(operador, ajeno), editar(jefe, ajeno)) == (200, 403, 200)
    # Cambiar la fecha del movimiento no alarga el plazo. Los registros antiguos no tienen hora
    for registrado in (ahora_utc() - timedelta(hours=25), None):
        with Session(base_vacia) as session:
            session.exec(update(Movimiento).where(Movimiento.id == propio["id"]).values(registrado_en=registrado))
            session.commit()
        assert (editar(operador, propio["id"]), editar(jefe, propio["id"])) == (403, 200)


def test_el_administrador_ve_lo_que_ajustan_y_anulan_los_demas(admin, jefe, datos):
    producto, periodo, ruta = datos.producto(), datos.periodo(), datos.ruta()
    entrada = datos.entrada(producto, periodo, 10)["id"]
    ajuste = {"producto_id": producto, "periodo_id": periodo, "contado": 8, "esperado": 10}
    assert admin.get("/historial/resumen").json() == []
    assert jefe.post("/movimientos/ajuste", json=ajuste).status_code == 200
    assert jefe.post(f"/movimientos/{entrada}/anular", json={"motivo": "Repetido"}).status_code == 200
    assert jefe.put(f"/rutas/{ruta}", json={"nombre": "Ruta Sur"}).status_code == 200  # editar no cuenta
    assert jefe.post(f"/rutas/{ruta}/desactivar").status_code == 200
    # Lo que hace quien consulta no se le avisa a sí mismo
    assert admin.post("/movimientos/ajuste", json={**ajuste, "contado": 3, "esperado": -2}).status_code == 200
    assert admin.get("/historial/resumen").json() == [{"nombre": "Persona jefe", "ajustes": 1, "anulaciones": 1, "desactivaciones": 1}]


def test_solo_se_eliminan_las_semanas():
    """Todo lo demás se anula o se desactiva, para no perder información."""
    assert {ruta for metodo, ruta in RUTAS if metodo == "DELETE"} == {"/periodos/semanas/{semana_id}"}
