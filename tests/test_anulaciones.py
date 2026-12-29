from io import BytesIO

import pytest
from openpyxl import load_workbook

from tests.test_reportes import ACTA

MOTIVO = {"motivo": " Se registró dos veces "}


@pytest.fixture
def base(datos):
    periodo, ruta = datos.periodo(), datos.ruta()
    datos.semana(periodo)
    producto = datos.producto()
    datos.entrada(producto, periodo, 100)
    datos.salida(producto, periodo, 30)
    return {"producto": producto, "periodo": periodo, "ruta": ruta}


def todo_lo_calculado(cliente, base, monkeypatch):
    """Cada sitio donde se suman movimientos."""
    leer = lambda url, **params: cliente.get(url, params=params).json()
    acta = {}
    monkeypatch.setattr("app.routers.reportes.generar_pdf_entrega", lambda d: acta.update(d) or b"%PDF")
    assert cliente.post("/reportes/descargar-acta-pdf", json=ACTA).status_code == 200
    excel = load_workbook(BytesIO(cliente.get("/reportes/exportar-excel").content))
    return {
        "stock": leer("/productos/stock"), "stock de uno": leer(f"/productos/{base['producto']}/stock"),
        "global": leer("/reportes/dashboard/matrix/global"), "global del periodo": leer("/reportes/dashboard/matrix/global", periodo_id=base["periodo"]),
        "semanal": leer(f"/reportes/dashboard/matrix/{base['periodo']}"), "periodo": leer(f"/reportes/dashboard/{base['periodo']}"),
        "paginado": leer("/reportes/inventario-paginado"), "ruta": leer("/reportes/consumo-ruta", ruta_nombre="Ruta Norte", periodo_id=base["periodo"]),
        "excel": {h.title: list(h.values) for h in excel}, "acta": acta["filas"],
    }


def test_un_anulado_no_cuenta_en_ningun_calculo_y_se_puede_restaurar(admin, datos, base, monkeypatch):
    antes = todo_lo_calculado(admin, base, monkeypatch)
    nuevos = [
        datos.entrada(base["producto"], base["periodo"], 7)["id"],
        datos.salida(base["producto"], base["periodo"], 3)["id"],
        datos.salida(base["producto"], base["periodo"], 2, ruta="Ruta Nueva")["id"],
        admin.post("/movimientos/", json={"producto_id": base["producto"], "periodo_id": base["periodo"], "cantidad": 4,
                                          "tipo": "salida", "destino_tipo": "tercero", "nota_terceros": "Colegio"}).json()["id"],
        admin.post("/movimientos/ajuste", json={"producto_id": base["producto"], "periodo_id": base["periodo"], "contado": 60, "esperado": 68}).json()["id"],
    ]
    despues = todo_lo_calculado(admin, base, monkeypatch)
    assert all(despues[clave] != antes[clave] for clave in antes)

    for movimiento in nuevos:
        assert admin.post(f"/movimientos/{movimiento}/anular", json=MOTIVO).status_code == 200
    assert todo_lo_calculado(admin, base, monkeypatch) == antes
    for movimiento in nuevos:
        assert admin.post(f"/movimientos/{movimiento}/restaurar").status_code == 200
    assert todo_lo_calculado(admin, base, monkeypatch) == despues


def test_el_anulado_conserva_sus_datos_con_motivo_y_autor(admin, jefe, datos, base):
    original = datos.entrada(base["producto"], base["periodo"], 7)
    url = f"/movimientos/{original['id']}"
    assert jefe.post(f"{url}/anular", json={"motivo": "  "}).status_code == 422
    assert jefe.post(f"{url}/restaurar").status_code == 409
    anulado = jefe.post(f"{url}/anular", json=MOTIVO).json()
    assert (anulado["motivo_anulacion"], anulado["anulado_por_nombre"]) == ("Se registró dos veces", "Persona jefe")
    assert anulado["anulado_en"].endswith("Z")
    cambiados = {"anulado_en", "anulado_por_nombre", "motivo_anulacion"}
    assert {c: v for c, v in anulado.items() if c not in cambiados} == {c: v for c, v in original.items() if c not in cambiados}

    assert jefe.post(f"{url}/anular", json=MOTIVO).status_code == 409
    assert admin.patch(url, json={"cantidad": 8}).status_code == 400
    contar = lambda **filtros: admin.get("/movimientos/", params=filtros).json()["total"]
    assert (contar(), contar(anulado=True), contar(anulado=False)) == (3, 1, 2)

    assert jefe.post(f"{url}/restaurar").json() == original
    acciones = [c["accion"] for c in admin.get("/historial/").json()["data"]]
    assert acciones == ["restaurar", "anular"]
    assert admin.get("/historial/", params={"accion": "anular"}).json()["data"][0]["despues"]["motivo_anulacion"] == "Se registró dos veces"


def test_un_producto_desactivado_no_admite_registros_pero_se_puede_dejar_en_cero(admin, datos, base):
    producto, periodo = base["producto"], base["periodo"]
    movimiento = admin.get("/movimientos/", params={"producto_id": producto}).json()["data"][0]["id"]
    otro = datos.entrada(datos.producto("Sal"), periodo, 5)["id"]
    assert admin.post(f"/productos/{producto}/desactivar").json()["activo"] is False
    assert admin.post(f"/productos/{producto}/desactivar").status_code == 409

    salida = {"periodo_id": periodo, "destino_tipo": "ruta", "ruta_nombre": "Ruta Norte"}
    assert admin.post("/movimientos/", json={**salida, "producto_id": producto, "cantidad": 1, "tipo": "salida"}).status_code == 400
    assert admin.post("/movimientos/despacho", json={**salida, "items": [{"producto_id": producto, "cantidad": 1}]}).status_code == 400
    assert admin.patch(f"/movimientos/{otro}", json={"producto_id": producto}).status_code == 400
    assert admin.patch(f"/movimientos/{movimiento}", json={"cantidad": 30, "producto_id": producto}).status_code == 200  # corregir lo suyo sí

    visibles = lambda **filtros: [f["nombre"] for f in admin.get("/reportes/dashboard/matrix/global", params=filtros).json()["data"]]
    excel = lambda: [f[1] for f in list(load_workbook(BytesIO(admin.get("/reportes/exportar-excel").content))["Inventario"].values)[4:]]
    assert visibles() == ["Arroz", "Sal"] and excel() == ["Arroz (inactivo)", "Sal"]
    assert admin.post("/movimientos/ajuste", json={"producto_id": producto, "periodo_id": periodo, "contado": 0, "esperado": 70}).status_code == 200
    # Ya en cero deja de ocupar sitio, pero el periodo donde se movió lo conserva
    assert visibles() == ["Sal"] and excel() == ["Sal"]
    assert visibles(periodo_id=periodo) == ["Arroz", "Sal"]
    marzo = datos.periodo("Marzo")
    semanal = lambda p: [f["nombre"] for f in admin.get(f"/reportes/dashboard/matrix/{p}").json()["data"]]
    assert (semanal(periodo), semanal(marzo)) == (["Arroz", "Sal"], ["Sal"])

    listar = lambda **filtros: [p["nombre"] for p in admin.get("/productos/", params=filtros).json()["data"]]
    assert (listar(), listar(activo=True), listar(activo=False)) == (["Arroz", "Sal"], ["Sal"], ["Arroz"])
    assert admin.get("/productos/stats").json() == {"all": 1, "inactivos": 1, "grano": 1, "galeria": 0, "aseo": 0}
    assert admin.post(f"/productos/{producto}/reactivar").json()["activo"] is True
    assert visibles() == ["Arroz", "Sal"]


def test_un_periodo_desactivado_se_consulta_pero_no_se_usa(admin, datos, base):
    vacio = datos.periodo("Por error")
    movimiento = admin.get("/movimientos/").json()["data"][0]["id"]
    for periodo in (base["periodo"], vacio):
        assert admin.post(f"/periodos/{periodo}/desactivar").json()["activo"] is False
    entrada = {"producto_id": base["producto"], "periodo_id": base["periodo"], "cantidad": 1, "tipo": "entrada"}
    respuesta = admin.post("/movimientos/", json=entrada)
    assert respuesta.status_code == 400 and "desactivado" in respuesta.json()["detail"]
    assert admin.patch(f"/movimientos/{movimiento}", json={"cantidad": 9}).status_code == 200
    assert admin.patch(f"/movimientos/{movimiento}", json={"periodo_id": vacio}).status_code == 400
    # El que tiene movimientos sigue en el tablero; el creado por error, no
    assert [p["nombre"] for p in admin.get("/reportes/dashboard/matrix/global").json()["headers"]] == ["Enero"]
    assert admin.post(f"/periodos/{base['periodo']}/reactivar").status_code == 200
    assert admin.post("/movimientos/", json=entrada).status_code == 200


def test_las_rutas_se_desactivan_y_se_reactivan(admin, base):
    ruta = base["ruta"]
    nombres = lambda **filtros: [r["nombre"] for r in admin.get("/rutas/", params=filtros).json()]
    assert admin.post(f"/rutas/{ruta}/desactivar").json()["activa"] is False
    assert (nombres(), nombres(todas=True)) == ([], ["Ruta Norte"])
    assert admin.post(f"/rutas/{ruta}/reactivar").status_code == 200
    assert nombres() == ["Ruta Norte"]
    assert [c["accion"] for c in admin.get("/historial/").json()["data"]] == ["reactivar", "desactivar"]
