import re

from app.main import app

PUBLICAS = {("GET", "/"), ("POST", "/auth/login")}

# Toda ruta nueva exige sesión; si además es solo para administradores, se agrega aquí
SOLO_ADMIN = {
    ("GET", "/historial/"),
    ("DELETE", "/movimientos/{movimiento_id}"),
    ("POST", "/movimientos/ajuste"),
    ("POST", "/productos/"), ("PUT", "/productos/{producto_id}"), ("DELETE", "/productos/{producto_id}"),
    ("POST", "/periodos/"), ("PUT", "/periodos/{id}"), ("DELETE", "/periodos/{id}"),
    ("POST", "/periodos/{periodo_id}/semanas"),
    ("PUT", "/periodos/semanas/{semana_id}"), ("DELETE", "/periodos/semanas/{semana_id}"),
    ("POST", "/rutas/"), ("PUT", "/rutas/{ruta_id}"), ("DELETE", "/rutas/{ruta_id}"),
    ("GET", "/usuarios/"), ("POST", "/usuarios/"), ("PATCH", "/usuarios/{usuario_id}"),
}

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


def test_acciones_prohibidas_para_el_operador(operador):
    # /auth/logout cerraría la sesión con la que se está probando
    assert rutas_con_estado(operador, 403, RUTAS - {("POST", "/auth/logout")}) == SOLO_ADMIN


def test_el_operador_registra_y_edita_pero_no_borra(datos, operador):
    producto, periodo = datos.producto(), datos.periodo()
    mov = operador.post("/movimientos/", json={
        "producto_id": producto, "periodo_id": periodo, "cantidad": 5, "tipo": "entrada"
    }).json()
    assert operador.patch(f"/movimientos/{mov['id']}", json={"cantidad": 6}).status_code == 200
    assert operador.delete(f"/movimientos/{mov['id']}").status_code == 403
