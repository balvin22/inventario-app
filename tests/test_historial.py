import pytest


def historial(admin, **filtros):
    return admin.get("/historial/", params=filtros).json()["data"]


@pytest.fixture
def salida(datos):
    datos.ruta()
    return datos.salida(datos.producto(), datos.periodo(), 5)


def test_registra_quien_edita_y_solo_lo_que_cambia(admin, jefe, salida):
    assert historial(admin) == []  # crear no genera cambios: el movimiento ya guarda su autor
    url = f"/movimientos/{salida['id']}"
    assert jefe.patch(url, json={"cantidad": 7, "ruta_nombre": "Ruta Norte"}).status_code == 200
    [cambio] = historial(admin)
    assert (cambio["accion"], cambio["entidad"], cambio["titulo"], cambio["usuario_nombre"]) == ("editar", "movimiento", "Arroz", "Persona jefe")
    assert cambio["antes"]["cantidad"] == 5
    assert cambio["despues"] == {"cantidad": 7}
    assert cambio["fecha"].endswith("Z")

    # Guardar sin cambios no ensucia el historial
    assert jefe.patch(url, json={"cantidad": 7}).status_code == 200
    assert len(historial(admin)) == 1


def test_un_borrado_conserva_el_registro_completo(admin, datos):
    periodo = datos.periodo()
    semana = datos.semana(periodo)
    assert admin.delete(f"/periodos/semanas/{semana}").status_code == 200
    [cambio] = historial(admin, accion="eliminar")
    assert cambio["despues"] is None
    assert (cambio["antes"]["id"], cambio["antes"]["periodo_id"]) == (semana, periodo)
    assert historial(admin, accion="editar") == []


def test_si_el_cambio_se_rechaza_no_se_anota(admin, salida):
    assert admin.patch(f"/movimientos/{salida['id']}", json={"cantidad": 9, "ruta_nombre": None}).status_code == 400
    assert historial(admin) == []


def test_anota_tambien_el_catalogo(admin, datos):
    producto, periodo, ruta = datos.producto(), datos.periodo(), datos.ruta()
    semana = datos.semana(periodo)
    admin.put(f"/productos/{producto}", json={"nombre": "Arroz fino", "categoria": "grano"})
    admin.put(f"/rutas/{ruta}", json={"nombre": "Ruta Sur"})
    assert admin.post(f"/periodos/{periodo}/desactivar").status_code == 200
    assert admin.delete(f"/periodos/semanas/{semana}").status_code == 200
    assert {(c["accion"], c["entidad"], c["titulo"]) for c in historial(admin)} == {
        ("editar", "producto", "Arroz"), ("editar", "ruta", "Ruta Norte"),
        ("desactivar", "periodo", "Enero"), ("eliminar", "semana", "Semana 1"),
    }


def test_solo_el_administrador_lo_consulta_y_nadie_lo_modifica(admin, operador, anonimo, salida):
    admin.post(f"/movimientos/{salida['id']}/anular", json={"motivo": "Repetido"})
    assert operador.get("/historial/").status_code == 403
    assert anonimo.get("/historial/").status_code == 401
    assert admin.delete("/historial/1").status_code == 404


def test_cambiar_la_password_propia(operador, anonimo):
    from tests.conftest import iniciar_sesion

    otra_sesion = iniciar_sesion("ana", "clave-ana-1")
    cambiar = lambda actual, nueva: operador.post("/auth/cambiar-password", json={"actual": actual, "nueva": nueva}).status_code
    assert cambiar("incorrecta", "clave-nueva-1") == 400
    assert cambiar("clave-ana-1", "corta") == 422
    assert cambiar("clave-ana-1", "clave-nueva-1") == 200
    assert operador.get("/auth/me").status_code == 200  # la sesión que hace el cambio sigue abierta
    assert otra_sesion.get("/auth/me").status_code == 401
    assert anonimo.post("/auth/login", json={"usuario": "ana", "password": "clave-ana-1"}).status_code == 401
    iniciar_sesion("ana", "clave-nueva-1")
    assert anonimo.post("/auth/cambiar-password", json={"actual": "x", "nueva": "clave-nueva-1"}).status_code == 401


def test_cambiar_password_limita_los_intentos(operador):
    estados = [operador.post("/auth/cambiar-password", json={"actual": "mala", "nueva": "clave-nueva-1"}).status_code for _ in range(11)]
    assert estados == [400] * 10 + [429]


def test_aviso_de_stock_minimo(admin, datos):
    periodo = datos.periodo()
    ids = {}
    for nombre, minimo, cantidad in (("Justo", 10, 10), ("Sobra", 10, 11), ("Sin mínimo", None, 1), ("En cero", 10, 0)):
        ids[nombre] = admin.post("/productos/", json={"nombre": nombre, "categoria": "grano", "unidad": " kg ", "stock_minimo": minimo}).json()["id"]
        if cantidad:
            datos.entrada(ids[nombre], periodo, cantidad)

    respuesta = admin.get("/reportes/dashboard/matrix/global", params={"estado": "bajo"}).json()
    assert [(f["nombre"], f["unidad"], f["stock_minimo"]) for f in respuesta["data"]] == [("Justo", "kg", 10)]
    assert respuesta["resumen"] == {"total": 4, "disponible": 3, "bajo": 1, "agotado": 1, "negativo": 0}
    # Con un periodo elegido el saldo no son las existencias: no se compara
    assert admin.get("/reportes/dashboard/matrix/global", params={"periodo_id": periodo}).json()["resumen"]["bajo"] == 0
    assert admin.get("/reportes/exportar-excel", params={"estado": "bajo"}).status_code == 200


def test_la_web_anterior_no_borra_la_unidad_ni_el_minimo(admin):
    nuevo = {"nombre": "Sal", "categoria": "grano", "unidad": "kg", "stock_minimo": 5}
    url = f"/productos/{admin.post('/productos/', json=nuevo).json()['id']}"
    editado = admin.put(url, json={"nombre": "Sal marina", "categoria": "grano"}).json()
    assert (editado["unidad"], editado["stock_minimo"]) == ("kg", 5)
    assert admin.put(url, json={**nuevo, "unidad": "", "stock_minimo": None}).json()["unidad"] is None
    assert admin.put(url, json={**nuevo, "stock_minimo": 0}).status_code == 422
