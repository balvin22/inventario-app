import pytest

LECHE = {
    "nombre": "Leche", "categoria": "grano", "unidad": "bolsa", "contenido": 380, "contenido_medida": "g",
    "empaques": [{"nombre": "caja", "unidades": 30}, {"nombre": "caja", "unidades": 12}],
}
CAJAS = [{"nombre": "caja", "unidades": 30, "cantidad": 10}, {"nombre": "caja", "unidades": 12, "cantidad": 2}]


@pytest.fixture
def leche(admin):
    return admin.post("/productos/", json=LECHE).json()["id"]


def test_un_producto_guarda_varias_presentaciones(admin, leche, datos):
    [guardado] = admin.get("/productos/").json()["data"]
    assert {k: guardado[k] for k in LECHE} == LECHE
    datos.periodo()
    [fila] = admin.get("/reportes/dashboard/matrix/global").json()["data"]
    assert (fila["contenido"], fila["contenido_medida"], fila["empaques"]) == (380, "g", LECHE["empaques"])
    # La web anterior no envía estos campos: se conservan
    editado = admin.put(f"/productos/{leche}", json={"nombre": "Leche entera", "categoria": "grano"}).json()
    assert editado["empaques"] == LECHE["empaques"]
    [cambio] = admin.get("/historial/").json()["data"]
    assert cambio["despues"] == {"nombre": "Leche entera"}
    assert admin.put(f"/productos/{leche}", json={**LECHE, "empaques": []}).json()["empaques"] is None


@pytest.mark.parametrize("cambio", [
    {"contenido": 0}, {"contenido": None}, {"contenido_medida": None}, {"contenido_medida": "arrobas"},
    {"empaques": [{"nombre": "caja", "unidades": 0}]}, {"empaques": [{"nombre": " ", "unidades": 5}]},
    {"empaques": [{"nombre": "caja", "unidades": 24}, {"nombre": "Caja", "unidades": 24}]},
])
def test_rechaza_presentaciones_incoherentes(admin, cambio):
    assert admin.post("/productos/", json={**LECHE, **cambio}).status_code == 422


def test_combina_empaques_y_sueltas(admin, datos, leche):
    periodo = datos.periodo()
    datos.ruta()
    # 10 cajas de 30, 2 de 12 y 5 bolsas sueltas. En grano solo cabe una entrada por periodo: debe ir todo junto
    movimiento = datos.entrada(leche, periodo, 329, empaques=CAJAS)
    assert (movimiento["cantidad"], movimiento["empaques"]) == (329, CAJAS)
    item = {"producto_id": leche, "cantidad": 65, "empaques": [{"nombre": "caja", "unidades": 30, "cantidad": 2}]}
    cuerpo = {"periodo_id": periodo, "destino_tipo": "ruta", "ruta_nombre": "Ruta Norte", "items": [item]}
    assert admin.post("/movimientos/despacho", json=cuerpo).status_code == 200
    assert admin.get(f"/productos/{leche}/stock").json()["stock_actual"] == 264

    # Cambiar los empaques del producto no altera lo registrado
    admin.put(f"/productos/{leche}", json={**LECHE, "empaques": None})
    guardados = {m["tipo"]: m for m in admin.get("/movimientos/").json()["data"]}
    assert guardados["entrada"]["empaques"] == CAJAS
    assert guardados["salida"]["empaques"] == item["empaques"]


@pytest.mark.parametrize("empaques, estado", [
    ([{"nombre": "caja", "unidades": 30, "cantidad": 11}], 400),
    ([*CAJAS, {"nombre": "caja", "unidades": 6, "cantidad": 1}], 400),
    ([{"nombre": "caja", "unidades": 30, "cantidad": 0}], 422),
    ([{"nombre": "caja", "unidades": 30, "cantidad": 1.5}], 422),
    ([{"nombre": "caja", "unidades": -30, "cantidad": 1}], 422),
    ([{"unidades": 30, "cantidad": 1}], 422),
    ([CAJAS[0], CAJAS[0]], 422),
])
def test_rechaza_empaques_que_no_cuadran(admin, datos, leche, empaques, estado):
    periodo = datos.periodo()
    linea = {"producto_id": leche, "cantidad": 329, "empaques": empaques}
    assert admin.post("/movimientos/", json={**linea, "periodo_id": periodo, "tipo": "entrada"}).status_code == estado
    salida = {"periodo_id": periodo, "destino_tipo": "ruta", "ruta_nombre": "Ruta Norte", "items": [linea]}
    assert admin.post("/movimientos/despacho", json=salida).status_code == estado
    assert admin.get("/movimientos/").json()["total"] == 0


def test_editar_solo_la_cantidad_descarta_los_empaques(admin, datos, leche):
    url = f"/movimientos/{datos.entrada(leche, datos.periodo(), 324, empaques=CAJAS)['id']}"
    assert admin.patch(url, json={"cantidad": 324, "nota_terceros": None}).json()["empaques"] == CAJAS
    assert admin.patch(url, json={"cantidad": 60, "empaques": CAJAS}).status_code == 400
    assert admin.patch(url, json={"cantidad": 7}).json()["empaques"] is None
    assert admin.patch(url, json={"cantidad": 31, "empaques": [{**CAJAS[0], "cantidad": 1}]}).json()["cantidad"] == 31
    assert [c["despues"] for c in admin.get("/historial/").json()["data"]][1] == {"cantidad": 7, "empaques": None}
