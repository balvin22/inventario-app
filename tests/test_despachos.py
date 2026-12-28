import pytest


@pytest.fixture
def base(datos):
    datos.ruta()
    periodo = datos.periodo()
    return {
        "arroz": datos.producto("Arroz"), "jabon": datos.producto("Jabón", "aseo"),
        "cuerpo": {"periodo_id": periodo, "destino_tipo": "ruta", "ruta_nombre": "Ruta Norte", "fecha": "2026-01-05T10:00:00-05:00"},
    }


def enviar(cliente, base, items, **cambios):
    items = [{"producto_id": p, "cantidad": c} for p, c in items]
    return cliente.post("/movimientos/despacho", json={**base["cuerpo"], "items": items, **cambios})


def movimientos(cliente):
    return cliente.get("/movimientos/", params={"limit": 100}).json()["data"]


def test_registra_una_salida_por_producto(admin, operador, base):
    respuesta = enviar(operador, base, [(base["arroz"], 5), (base["jabon"], 2.5)])
    assert respuesta.status_code == 200
    assert respuesta.json() == {"registrados": 2}
    guardados = movimientos(admin)
    assert {(m["producto_id"], m["cantidad"]) for m in guardados} == {(base["arroz"], 5), (base["jabon"], 2.5)}
    for m in guardados:
        assert (m["tipo"], m["ruta_nombre"], m["nota_terceros"], m["usuario_nombre"]) == ("salida", "Ruta Norte", None, "Ana Díaz")
        assert m["fecha"] == "2026-01-05T15:00:00Z"
    assert admin.get("/productos/stock").json() == {str(base["arroz"]): -5, str(base["jabon"]): -2.5}


def test_si_un_producto_falla_no_se_guarda_ninguno(admin, base):
    assert enviar(admin, base, [(base["arroz"], 5), (9999, 1)]).status_code == 404
    assert enviar(admin, base, [(base["arroz"], 5), (base["jabon"], 0)]).status_code == 422
    assert enviar(admin, base, [(base["arroz"], 5), (base["arroz"], 1)]).status_code == 422
    assert enviar(admin, base, []).status_code == 422
    assert movimientos(admin) == []


def test_valida_destino_periodo_y_semana(admin, datos, base):
    items = [(base["arroz"], 5)]
    otra = datos.semana(datos.periodo("Febrero"))
    assert enviar(admin, base, items, ruta_nombre="").status_code == 400
    assert enviar(admin, base, items, destino_tipo="tercero").status_code == 400
    assert enviar(admin, base, items, periodo_id=9999).status_code == 404
    assert enviar(admin, base, items, semana_id=otra).status_code == 400
    assert movimientos(admin) == []


def test_la_semana_no_se_aplica_al_grano_y_el_tercero_no_lleva_ruta(admin, datos, base):
    semana = datos.semana(base["cuerpo"]["periodo_id"])
    respuesta = enviar(admin, base, [(base["arroz"], 5), (base["jabon"], 2)],
                       semana_id=semana, destino_tipo="tercero", nota_terceros="Donación")
    assert respuesta.status_code == 200
    guardados = {m["producto_id"]: m for m in movimientos(admin)}
    assert guardados[base["arroz"]]["semana_id"] is None
    assert guardados[base["jabon"]]["semana_id"] == semana
    assert guardados[base["arroz"]]["ruta_nombre"] is None


def test_stock_sin_movimientos(admin, base):
    assert admin.get("/productos/stock").json() == {}
