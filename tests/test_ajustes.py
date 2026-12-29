from io import BytesIO

import pytest
from openpyxl import load_workbook

from app.services import pdf_service


@pytest.fixture
def base(datos):
    """Arroz con 100 entradas y 30 salidas: el sistema dice 70."""
    producto, periodo = datos.producto(), datos.periodo()
    datos.entrada(producto, periodo, 100)
    datos.salida(producto, periodo, 30)
    return {"producto_id": producto, "periodo_id": periodo, "contado": 64.5, "esperado": 70, "motivo": "dano"}


def ajustar(cliente, base, **cambios):
    return cliente.post("/movimientos/ajuste", json={**base, **cambios})


def stock(cliente, base):
    return cliente.get(f"/productos/{base['producto_id']}/stock").json()["stock_actual"]


def test_deja_las_existencias_en_lo_contado(admin, base):
    anteriores = admin.get("/movimientos/").json()["data"]
    ajuste = ajustar(admin, base).json()
    assert (ajuste["tipo"], ajuste["cantidad"], ajuste["ajuste"], ajuste["contado"]) == ("salida", 5.5, "dano", 64.5)
    assert ajuste["usuario_nombre"]
    assert stock(admin, base) == 64.5
    sobrante = ajustar(admin, base, contado=80, esperado=64.5, motivo="conteo").json()
    assert (sobrante["tipo"], sobrante["cantidad"], stock(admin, base)) == ("entrada", 15.5, 80)
    assert ajustar(admin, base, contado=0, esperado=80).status_code == 200
    assert stock(admin, base) == 0
    # Lo registrado antes queda como estaba
    assert admin.get("/movimientos/", params={"ajuste": False}).json()["data"] == anteriores
    assert admin.get("/movimientos/", params={"ajuste": True, "producto_id": base["producto_id"]}).json()["total"] == 3


def test_corrige_un_saldo_negativo(admin, datos, base):
    datos.salida(base["producto_id"], base["periodo_id"], 100)
    assert ajustar(admin, base, contado=12, esperado=-30, motivo="conteo").json()["cantidad"] == 42
    assert stock(admin, base) == 12


@pytest.mark.parametrize("cambios, codigo", [
    ({"contado": -1}, 422), ({"motivo": "otro"}, 422), ({"esperado": 69}, 409), ({"contado": 70}, 400),
    ({"contado": 71}, 400), ({"producto_id": 999}, 404), ({"periodo_id": 999}, 404),
])
def test_rechaza_ajustes_incorrectos(admin, base, cambios, codigo):
    assert ajustar(admin, base, **cambios).status_code == codigo
    assert stock(admin, base) == 70


def test_repetir_el_envio_no_ajusta_dos_veces(admin, base):
    primero, segundo = (ajustar(admin, base, envio_id="a" * 32) for _ in range(2))
    assert primero.status_code == segundo.status_code == 200
    assert primero.json()["id"] == segundo.json()["id"]
    assert ajustar(admin, base, contado=60, envio_id="a" * 32).status_code == 409
    assert stock(admin, base) == 64.5


def test_solo_la_administracion_ajusta_y_no_se_edita(admin, operador, base):
    assert ajustar(operador, base).status_code == 403
    ajuste = ajustar(admin, base).json()["id"]
    assert admin.patch(f"/movimientos/{ajuste}", json={"cantidad": 1}).status_code == 400
    assert admin.post(f"/movimientos/{ajuste}/anular", json={"motivo": "Mal contado"}).status_code == 200
    assert stock(admin, base) == 70
    antes = admin.get("/historial/").json()["data"][0]["antes"]
    assert (antes["ajuste"], antes["contado"]) == ("dano", 64.5)


def test_los_reportes_lo_muestran_aparte(admin, datos, base, monkeypatch):
    datos.periodo("Marzo")
    ajustar(admin, base)
    esperado = {"entradas": 100, "salidas": 30, "ajustes": -5.5, "balance": 64.5}

    fila = admin.get("/reportes/dashboard/matrix/global").json()["data"][0]
    assert fila["global"] == fila["periodos"][str(base["periodo_id"])] == esperado
    periodo = admin.get(f"/reportes/dashboard/matrix/{base['periodo_id']}").json()
    assert periodo["data"][0]["resumen"] == {**esperado, "inicial": 0, "final": 64.5}
    assert list(periodo["rutas_completas"]) == ["Ruta Norte"] and periodo["terceros_completos"] == {}
    assert admin.get("/reportes/inventario-paginado").json()["data"][0]["stock_actual"] == 64.5

    libro = load_workbook(BytesIO(admin.get("/reportes/exportar-excel").content))
    titulos, arroz = list(libro["Inventario"].values)[3:]
    assert titulos[4:8] == ("Entradas", "Salidas", "Ajustes", "Existencias")
    assert arroz[4:] == (100, 30, -5.5, 64.5, None, "Con existencias")
    assert list(libro["Por periodo"].values)[5][2:] == (100, 30, -5.5, 64.5, 0, 0, 0, 0, 100, 30, -5.5, 64.5)

    recibido = {}
    monkeypatch.setattr("app.routers.reportes.generar_pdf_entrega", lambda d: recibido.update(d) or b"%PDF")
    acta = {c: "x" for c in ("folio_id", "project_name", "responsable_entrega_nombre", "responsable_entrega_cargo", "responsable_recibe_nombre", "responsable_recibe_cargo")}
    assert admin.post("/reportes/descargar-acta-pdf", json=acta).status_code == 200
    html = pdf_service.env.get_template("formato_entrega.html").render(**recibido)
    assert "Ajustes" in html and "−5,5" in html
