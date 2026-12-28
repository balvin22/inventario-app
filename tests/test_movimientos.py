import pytest
from sqlalchemy import text


@pytest.fixture
def base(datos):
    """Producto de grano y periodo sin semanas."""
    return {"producto_id": datos.producto(), "periodo_id": datos.periodo(), "cantidad": 10, "tipo": "entrada"}


# --- FECHAS Y AUTOR ---

def test_la_fecha_se_guarda_en_utc_y_no_se_mueve_al_editar(admin, base):
    mov = admin.post("/movimientos/", json={**base, "fecha": "2026-01-05T10:00:00-05:00"}).json()
    assert mov["fecha"] == "2026-01-05T15:00:00Z"
    for _ in range(3):
        mov = admin.patch(f"/movimientos/{mov['id']}", json={"fecha": mov["fecha"]}).json()
    assert mov["fecha"] == "2026-01-05T15:00:00Z"
    assert admin.get("/movimientos/").json()["data"][0]["fecha"] == "2026-01-05T15:00:00Z"


def test_sin_fecha_usa_la_actual(admin, base):
    respuesta = admin.post("/movimientos/", json=base)
    assert respuesta.status_code == 200
    assert respuesta.json()["fecha"].endswith("Z")


def test_el_autor_es_quien_tiene_la_sesion_y_no_cambia_al_editar(admin, operador, base):
    mov = operador.post("/movimientos/", json={**base, "usuario_id": 1}).json()
    assert mov["usuario_nombre"] == "Ana Díaz"
    editado = admin.patch(f"/movimientos/{mov['id']}", json={"cantidad": 3, "usuario_id": 1}).json()
    assert editado["usuario_nombre"] == "Ana Díaz"
    assert admin.get("/movimientos/").json()["data"][0]["usuario_nombre"] == "Ana Díaz"


# --- VALIDACIONES ---

@pytest.mark.parametrize("cantidad", [0, -5, None])
def test_la_cantidad_debe_ser_mayor_que_cero(admin, base, cantidad):
    assert admin.post("/movimientos/", json={**base, "cantidad": cantidad}).status_code == 422
    mov = admin.post("/movimientos/", json=base).json()
    assert admin.patch(f"/movimientos/{mov['id']}", json={"cantidad": cantidad}).status_code == 422


def test_los_movimientos_antiguos_con_cantidad_cero_se_siguen_viendo(admin, base, base_vacia):
    admin.post("/movimientos/", json=base)
    with base_vacia.begin() as conexion:
        conexion.execute(text("UPDATE movimiento SET cantidad = 0"))
    respuesta = admin.get("/movimientos/")
    assert respuesta.status_code == 200
    assert respuesta.json()["data"][0]["cantidad"] == 0


def test_producto_y_periodo_deben_existir(admin, base):
    assert admin.post("/movimientos/", json={**base, "producto_id": 9999}).status_code == 404
    assert admin.post("/movimientos/", json={**base, "periodo_id": 9999}).status_code == 404
    mov = admin.post("/movimientos/", json=base).json()
    assert admin.patch(f"/movimientos/{mov['id']}", json={"producto_id": 9999}).status_code == 404
    assert admin.patch(f"/movimientos/{mov['id']}", json={"periodo_id": 9999}).status_code == 404


def test_la_semana_debe_ser_del_periodo(admin, datos):
    producto, enero, febrero = datos.producto(categoria="aseo"), datos.periodo("Enero"), datos.periodo("Febrero")
    semana = datos.semana(enero)
    mov = datos.entrada(producto, enero, semana_id=semana)
    base = {"producto_id": producto, "cantidad": 1, "tipo": "entrada", "semana_id": semana}
    assert admin.post("/movimientos/", json={**base, "periodo_id": febrero}).status_code == 400
    assert admin.patch(f"/movimientos/{mov['id']}", json={"periodo_id": febrero}).status_code == 400


def test_salida_requiere_destino(admin, base):
    salida = {**base, "tipo": "salida"}
    assert admin.post("/movimientos/", json=salida).status_code == 400
    assert admin.post("/movimientos/", json={**salida, "destino_tipo": "ruta"}).status_code == 400
    assert admin.post("/movimientos/", json={**salida, "destino_tipo": "tercero"}).status_code == 400


# --- REGLAS POR CATEGORÍA ---

def test_grano_admite_varias_entradas_por_periodo(admin, base):
    for _ in range(2):
        respuesta = admin.post("/movimientos/", json=base)
        assert respuesta.status_code == 200 and respuesta.json()["semana_id"] is None
    assert admin.get(f"/productos/{base['producto_id']}/stock").json()["stock_actual"] == 2 * base["cantidad"]


def test_aseo_exige_semana_solo_si_el_periodo_tiene_semanas(admin, datos):
    # En producción no hay semanas creadas: exigirlas siempre impediría registrar entradas de aseo
    producto, periodo = datos.producto(categoria="aseo"), datos.periodo()
    base = {"producto_id": producto, "periodo_id": periodo, "cantidad": 1, "tipo": "entrada"}
    mov = admin.post("/movimientos/", json=base)
    assert mov.status_code == 200

    semana = datos.semana(periodo)
    assert admin.post("/movimientos/", json=base).status_code == 400
    assert admin.patch(f"/movimientos/{mov.json()['id']}", json={"cantidad": 2}).status_code == 400
    assert admin.post("/movimientos/", json={**base, "semana_id": semana}).status_code == 200


def test_galeria_siempre_exige_semana_en_las_entradas(admin, datos):
    base = {"producto_id": datos.producto(categoria="galeria"), "periodo_id": datos.periodo(), "cantidad": 1, "tipo": "entrada"}
    assert admin.post("/movimientos/", json=base).status_code == 400


# --- STOCK ---

def test_stock_excluye_el_movimiento_que_se_edita_y_permite_quedar_en_negativo(admin, datos):
    producto, periodo = datos.producto(categoria="aseo"), datos.periodo()
    stock = lambda **p: admin.get(f"/productos/{producto}/stock", params=p).json()["stock_actual"]
    assert stock() == 0
    datos.entrada(producto, periodo, 0.1)
    datos.entrada(producto, periodo, 0.2)
    assert stock() == 0.3  # sin arrastrar imprecisiones de los decimales
    salida = datos.salida(producto, periodo, 5)
    assert stock() == -4.7
    assert stock(excluir_movimiento_id=salida["id"]) == 0.3
