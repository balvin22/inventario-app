"""Repetir un envío no duplica registros, y las reglas se cumplen aunque lleguen varios a la vez."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest

from tests.test_reportes import ACTA

ENVIO = "a" * 32


@pytest.fixture
def base(datos):
    datos.ruta()
    return {"periodo": datos.periodo(), "arroz": datos.producto(), "jabon": datos.producto("Jabón", "aseo")}


def despacho(base, cantidad=5, envio=ENVIO):
    return {
        "envio_id": envio, "fecha": "2026-01-05T10:00:00.123-05:00", "periodo_id": base["periodo"],
        "destino_tipo": "ruta", "ruta_nombre": "Ruta Norte",
        "items": [{"producto_id": base["arroz"], "cantidad": cantidad}, {"producto_id": base["jabon"], "cantidad": 2.5}],
    }


def entrada(base, **cambios):
    return {"fecha": "2026-01-05T15:00:00.123Z", "producto_id": base["arroz"], "periodo_id": base["periodo"], "tipo": "entrada", "cantidad": 10, **cambios}


def total(cliente):
    return cliente.get("/movimientos/").json()["total"]


def a_la_vez(cliente, url, cuerpos):
    with ThreadPoolExecutor(len(cuerpos)) as hilos:
        return sorted(r.status_code for r in hilos.map(lambda c: cliente.post(url, json=c), cuerpos))


def test_repetir_un_despacho_no_lo_duplica(admin, base):
    for _ in range(3):
        respuesta = admin.post("/movimientos/despacho", json=despacho(base))
        assert (respuesta.status_code, respuesta.json()) == (200, {"registrados": 2})
    assert total(admin) == 2
    # Otro envío igual es un despacho distinto: puede haber dos iguales el mismo día
    assert admin.post("/movimientos/despacho", json=despacho(base, envio="b" * 32)).status_code == 200
    assert total(admin) == 4


def test_repetir_un_movimiento_devuelve_el_mismo(admin, base):
    primero, segundo = (admin.post("/movimientos/", json=entrada(base, envio_id=ENVIO)) for _ in range(2))
    assert primero.status_code == segundo.status_code == 200
    assert primero.json() == segundo.json()
    assert total(admin) == 1


def test_avisa_si_el_envio_se_guardo_con_otros_datos(admin, base):
    assert admin.post("/movimientos/despacho", json=despacho(base)).status_code == 200
    respuesta = admin.post("/movimientos/despacho", json=despacho(base, cantidad=6))
    assert respuesta.status_code == 409
    assert "Revísalo en Movimientos" in respuesta.json()["detail"]
    assert total(admin) == 2


def test_sin_envio_funciona_como_antes(admin, base):
    """La web anterior no lo envía."""
    for _ in range(2):
        assert admin.post("/movimientos/despacho", json=despacho(base, envio=None)).status_code == 200
    assert total(admin) == 4
    assert admin.post("/movimientos/despacho", json=despacho(base, envio="corto")).status_code == 422


def test_peticiones_simultaneas(admin, base, base_vacia):
    if base_vacia.dialect.name != "postgresql":
        pytest.skip("El turno solo aplica a PostgreSQL")
    assert a_la_vez(admin, "/movimientos/despacho", [despacho(base)] * 5) == [200] * 5
    assert total(admin) == 2
    assert a_la_vez(admin, "/movimientos/", [entrada(base, envio_id=ENVIO[::-1] + "e")] * 5) == [200] * 5
    assert total(admin) == 3
    # Varios ajustes a la vez no suman la misma diferencia
    producto = entrada(base)["producto_id"]
    actual = admin.get(f"/productos/{producto}/stock").json()["stock_actual"]
    ajuste = {"producto_id": producto, "periodo_id": entrada(base)["periodo_id"], "contado": 500, "esperado": actual}
    assert a_la_vez(admin, "/movimientos/ajuste", [{**ajuste, "envio_id": str(i) * 32} for i in range(5)]) == [200] + [409] * 4
    assert admin.get(f"/productos/{producto}/stock").json()["stock_actual"] == 500


def test_el_acta_lleva_la_fecha_de_colombia(admin, monkeypatch):
    recibido = {}
    monkeypatch.setattr("app.routers.reportes.generar_pdf_entrega", lambda d: recibido.update(d) or b"%PDF")
    monkeypatch.setattr("app.routers.reportes.ahora_utc", lambda: datetime(2026, 12, 29, 1, 0))  # 8 p. m. del 28
    assert admin.post("/reportes/descargar-acta-pdf", json=ACTA).status_code == 200
    assert recibido["fecha"] == "28/12/2026"
