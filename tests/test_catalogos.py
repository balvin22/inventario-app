import pytest
from sqlalchemy import text


@pytest.fixture
def en_uso(datos):
    """Producto, periodo, semana y ruta con un movimiento asociado."""
    datos.ruta()
    producto, periodo = datos.producto(categoria="aseo"), datos.periodo()
    semana = datos.semana(periodo)
    datos.salida(producto, periodo, semana_id=semana)
    return {"productos": producto, "periodos": periodo, "periodos/semanas": semana}


@pytest.mark.parametrize("recurso", ["productos", "periodos", "periodos/semanas"])
def test_no_se_borra_lo_que_tiene_movimientos(admin, en_uso, recurso):
    respuesta = admin.delete(f"/{recurso}/{en_uso[recurso]}")
    assert respuesta.status_code == 409
    assert "movimientos" in respuesta.json()["detail"]


def test_borrar_un_periodo_sin_movimientos_borra_sus_semanas(admin, datos):
    periodo = datos.periodo()
    datos.semana(periodo, 1)
    datos.semana(periodo, 2)
    assert admin.delete(f"/periodos/{periodo}").status_code == 200
    assert admin.get(f"/periodos/{periodo}/semanas").json() == []


def test_borrar_producto_y_semana_sin_movimientos(admin, datos):
    assert admin.delete(f"/productos/{datos.producto()}").status_code == 200
    assert admin.delete(f"/periodos/semanas/{datos.semana(datos.periodo())}").status_code == 200


@pytest.mark.parametrize("nombre", ["", "   "])
def test_el_producto_necesita_nombre(admin, datos, nombre):
    cuerpo = {"nombre": nombre, "categoria": "aseo"}
    assert admin.post("/productos/", json=cuerpo).status_code == 422
    assert admin.put(f"/productos/{datos.producto()}", json=cuerpo).status_code == 422


def test_renombrar_una_ruta_conserva_su_historial(admin, datos):
    norte = datos.ruta("Ruta Norte")
    datos.ruta("Ruta Sur")
    producto, periodo = datos.producto(), datos.periodo()
    datos.salida(producto, periodo, ruta="Ruta Norte")
    datos.salida(producto, periodo, ruta="Ruta Sur")
    total = lambda ruta: admin.get("/movimientos/", params={"ruta_nombre": ruta}).json()["total"]

    assert admin.put(f"/rutas/{norte}", json={"nombre": "Ruta Ñ"}).status_code == 200
    assert (total("Ruta Ñ"), total("Ruta Norte"), total("Ruta Sur")) == (1, 0, 1)
    assert admin.put(f"/rutas/{norte}", json={"nombre": "Ruta Sur"}).status_code == 409
    assert total("Ruta Ñ") == 1


def test_recrear_una_ruta_eliminada_la_reactiva(admin, datos):
    ruta = datos.ruta()
    assert admin.post("/rutas/", json={"nombre": "Ruta Norte"}).status_code == 409
    assert admin.delete(f"/rutas/{ruta}").status_code == 200
    assert admin.get("/rutas/").json() == []
    assert datos.ruta() == ruta
    assert len(admin.get("/rutas/").json()) == 1


@pytest.mark.parametrize("url", [
    "/productos/", "/movimientos/", "/reportes/inventario-paginado", "/reportes/dashboard/matrix/global",
])
def test_paginacion_rechaza_limites_invalidos(admin, url):
    assert admin.get(url, params={"limit": 0}).status_code == 422
    assert admin.get(url, params={"page": 0}).status_code == 422
    assert admin.get(url).status_code == 200


def test_un_producto_antiguo_sin_nombre_no_rompe_el_listado(admin, datos, base_vacia):
    datos.producto()
    with base_vacia.begin() as conexion:
        conexion.execute(text("UPDATE producto SET nombre = ''"))
    assert admin.get("/productos/").status_code == 200


def test_estadisticas_por_categoria(admin, datos):
    assert admin.get("/productos/stats").json() == {"all": 0, "grano": 0, "galeria": 0, "aseo": 0}
    datos.producto("Arroz")
    datos.producto("Lenteja")
    datos.producto("Jabón", "aseo")
    assert admin.get("/productos/stats").json() == {"all": 3, "grano": 2, "galeria": 0, "aseo": 1}


def test_las_paginas_no_repiten_ni_omiten_filas(admin, datos):
    periodo = datos.periodo()
    for i in range(12):
        producto = datos.producto("Mismo nombre", "aseo")
        datos.entrada(producto, periodo, fecha="2026-01-05T10:00:00Z")
    for url in ("/productos/", "/movimientos/"):
        ids = [f["id"] for p in range(1, 5) for f in admin.get(url, params={"page": p, "limit": 3}).json()["data"]]
        assert len(ids) == len(set(ids)) == 12


def test_los_productos_se_listan_por_nombre(admin, datos):
    for nombre in ("papa", "Arroz", "Lenteja"):
        datos.producto(nombre)
    assert [p["nombre"] for p in admin.get("/productos/").json()["data"]] == ["Arroz", "Lenteja", "papa"]
