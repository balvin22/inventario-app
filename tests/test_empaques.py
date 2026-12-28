import pytest

LECHE = {
    "nombre": "Leche", "categoria": "grano", "unidad": "bolsa", "contenido": 380, "contenido_medida": "g",
    "empaques": [{"nombre": "caja", "unidades": 30}, {"nombre": "caja", "unidades": 12}],
}
CAJA = {"empaque_nombre": "caja", "empaque_unidades": 30, "empaque_cantidad": 10}


@pytest.fixture
def leche(admin):
    return admin.post("/productos/", json=LECHE).json()["id"]


def empaque(m):
    return {campo: m[campo] for campo in CAJA}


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


def test_se_registra_el_total_en_unidades_y_como_se_conto(admin, datos, leche):
    periodo = datos.periodo()
    datos.ruta()
    movimiento = datos.entrada(leche, periodo, 305, **CAJA)  # 10 cajas de 30 y 5 sueltas
    assert movimiento["cantidad"] == 305 and empaque(movimiento) == CAJA
    cuerpo = {"periodo_id": periodo, "destino_tipo": "ruta", "ruta_nombre": "Ruta Norte"}
    item = {"producto_id": leche, "cantidad": 24, "empaque_nombre": "caja", "empaque_unidades": 12, "empaque_cantidad": 2}
    assert admin.post("/movimientos/despacho", json={**cuerpo, "items": [item]}).status_code == 200
    assert admin.get(f"/productos/{leche}/stock").json()["stock_actual"] == 281

    # Cambiar los empaques del producto no altera lo registrado
    admin.put(f"/productos/{leche}", json={**LECHE, "empaques": None})
    guardados = {m["tipo"]: m for m in admin.get("/movimientos/").json()["data"]}
    assert empaque(guardados["entrada"]) == CAJA
    assert guardados["salida"]["empaque_unidades"] == 12


@pytest.mark.parametrize("cambio", [
    {"empaque_cantidad": 11}, {"empaque_cantidad": 0}, {"empaque_cantidad": -1}, {"empaque_nombre": None}, {"empaque_unidades": -30},
])
def test_rechaza_empaques_que_no_cuadran(admin, datos, leche, cambio):
    periodo = datos.periodo()
    cuerpo = {"producto_id": leche, "periodo_id": periodo, "tipo": "entrada", "cantidad": 305, **CAJA, **cambio}
    assert admin.post("/movimientos/", json=cuerpo).status_code == 400
    salida = {"periodo_id": periodo, "destino_tipo": "ruta", "ruta_nombre": "Ruta Norte"}
    item = {"producto_id": leche, "cantidad": 305, **CAJA, **cambio}
    assert admin.post("/movimientos/despacho", json={**salida, "items": [item]}).status_code == 400
    assert admin.get("/movimientos/").json()["total"] == 0


def test_editar_solo_la_cantidad_descarta_el_empaque(admin, datos, leche):
    url = f"/movimientos/{datos.entrada(leche, datos.periodo(), 300, **CAJA)['id']}"
    assert empaque(admin.patch(url, json={"cantidad": 300, "nota_terceros": None}).json()) == CAJA
    assert admin.patch(url, json={"cantidad": 60, "empaque_cantidad": 3}).status_code == 400
    assert empaque(admin.patch(url, json={"cantidad": 7}).json()) == dict.fromkeys(CAJA)
