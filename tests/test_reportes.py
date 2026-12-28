import re
import zlib
from io import BytesIO

import pytest
from openpyxl import load_workbook
from sqlalchemy import event

from app.services import pdf_service

ACTA = {
    "folio_id": "T-1", "project_name": "Prueba",
    "responsable_entrega_nombre": "A", "responsable_entrega_cargo": "B",
    "responsable_recibe_nombre": "C", "responsable_recibe_cargo": "D",
}


@pytest.fixture
def inventario(datos):
    """Arroz: enero +10 -3, febrero -2. Jabón: enero +5 (semana 2)."""
    datos.ruta()
    enero, febrero = datos.periodo("Enero"), datos.periodo("Febrero")
    datos.semana(enero, 1)
    semana2 = datos.semana(enero, 2)
    arroz, jabon = datos.producto("Arroz"), datos.producto("Jabón", "aseo")
    datos.entrada(arroz, enero, 10)
    datos.salida(arroz, enero, 3)
    datos.salida(arroz, febrero, 2)
    datos.entrada(jabon, enero, 5, semana_id=semana2)
    return {"enero": enero, "febrero": febrero, "arroz": arroz, "jabon": jabon}


def fila(respuesta, producto_id):
    return next(f for f in respuesta.json()["data"] if f["producto_id"] == producto_id)


def test_matriz_global(admin, inventario):
    arroz = fila(admin.get("/reportes/dashboard/matrix/global"), inventario["arroz"])
    assert arroz["global"] == {"entradas": 10, "salidas": 5, "balance": 5}
    assert arroz["periodos"][str(inventario["enero"])] == {"entradas": 10, "salidas": 3, "balance": 7}

    filtrada = admin.get("/reportes/dashboard/matrix/global", params={"periodo_id": inventario["febrero"]})
    assert fila(filtrada, inventario["arroz"])["global"]["balance"] == -2


def test_detalle_del_periodo(admin, inventario):
    respuesta = admin.get(f"/reportes/dashboard/matrix/{inventario['enero']}")
    jabon = fila(respuesta, inventario["jabon"])
    assert (jabon["semanas"]["1"]["entradas"], jabon["semanas"]["2"]["entradas"]) == (0, 5)
    assert respuesta.json()["rutas_completas"]["Ruta Norte"]["1"][0]["cantidad"] == 3


def test_el_saldo_pasa_de_un_periodo_al_siguiente(admin, datos):
    def periodo(nombre, inicio):
        return admin.post("/periodos/", json={"nombre": nombre, "fecha_inicio": inicio, "fecha_fin": inicio}).json()["id"]

    # Se crean desordenados: cuenta la fecha de inicio, no el orden de creación
    marzo, enero, febrero = periodo("Marzo", "2026-03-01"), periodo("Enero", "2026-01-01"), periodo("Febrero", "2026-02-01")
    arroz, sal = datos.producto("Arroz"), datos.producto("Sal")
    datos.entrada(arroz, enero, 10)
    datos.salida(arroz, enero, 3)
    datos.salida(arroz, febrero, 2)
    datos.entrada(arroz, marzo, 1)

    def saldos(periodo_id, producto):
        r = fila(admin.get(f"/reportes/dashboard/matrix/{periodo_id}"), producto)["resumen"]
        return r["inicial"], r["entradas"], r["salidas"], r["final"]

    assert saldos(enero, arroz) == (0, 10, 3, 7)
    assert saldos(febrero, arroz) == (7, 0, 2, 5)
    assert saldos(marzo, arroz) == (5, 1, 0, 6)
    assert saldos(marzo, sal) == (0, 0, 0, 0)


def test_excel(admin, inventario):
    respuesta = admin.get("/reportes/exportar-excel")
    titulos, *filas = load_workbook(BytesIO(respuesta.content)).active.values
    arroz = dict(zip(titulos, next(f for f in filas if f[1] == "Arroz")))
    assert (arroz["Total Entradas"], arroz["Total Salidas"], arroz["Balance Total"]) == (10, 5, 5)


def test_los_reportes_no_consultan_por_cada_producto(admin, datos, inventario, base_vacia):
    for i in range(15):
        datos.producto(f"Producto {i}")
    consultas = []
    contar = lambda *args: consultas.append(args[2])
    event.listen(base_vacia, "before_cursor_execute", contar)
    try:
        for url in ("/reportes/dashboard/matrix/global", f"/reportes/dashboard/matrix/{inventario['enero']}", "/reportes/exportar-excel"):
            consultas.clear()
            assert admin.get(url).status_code == 200
            assert len(consultas) <= 12, f"{url} hizo {len(consultas)} consultas"
    finally:
        event.remove(base_vacia, "before_cursor_execute", contar)


def contenido_pdf(pdf: bytes) -> bytes:
    partes = []
    for bloque in re.findall(rb"stream\r?\n(.*?)\r?\nendstream", pdf, re.S):
        try:
            partes.append(zlib.decompress(bloque))
        except zlib.error:
            partes.append(bloque)
    return b"".join(partes)


def test_el_acta_pdf_no_incluye_archivos_del_servidor(admin, inventario, tmp_path):
    archivo = tmp_path / "privado.txt"
    archivo.write_text("contenido-privado-del-servidor")
    html = f'<link rel="attachment" href="{archivo.as_uri()}">'
    respuesta = admin.post("/reportes/descargar-acta-pdf", json={**ACTA, "project_name": html})
    assert respuesta.status_code == 200
    assert respuesta.content.startswith(b"%PDF")
    assert b"contenido-privado-del-servidor" not in contenido_pdf(respuesta.content)


# El resultado anterior depende de dos defensas: se comprueba cada una por separado

def test_la_plantilla_del_acta_escapa_el_html():
    html = pdf_service.env.get_template("formato_entrega.html").render(project_name="<b>Prueba</b>")
    assert "&lt;b&gt;Prueba&lt;/b&gt;" in html


def test_el_pdf_se_genera_sin_acceso_a_recursos_externos(monkeypatch):
    opciones = {}

    class HTMLFalso:
        def __init__(self, **kwargs):
            opciones.update(kwargs)

        def write_pdf(self):
            return b""

    monkeypatch.setattr(pdf_service, "HTML", HTMLFalso)
    pdf_service.generar_pdf_entrega({})
    with pytest.raises(ValueError):
        opciones["url_fetcher"]("file:///etc/hostname")


@pytest.fixture
def por_estado(datos):
    """Arroz con existencias, Jabón en cero (0,1 + 0,2 − 0,3), Papa en negativo y Sal sin movimientos."""
    periodo = datos.periodo()
    arroz, jabon, papa = datos.producto("Arroz"), datos.producto("Jabón", "aseo"), datos.producto("Papa", "galeria")
    datos.producto("Sal")
    datos.entrada(arroz, periodo, 10)
    datos.entrada(jabon, periodo, 0.1)
    datos.entrada(jabon, periodo, 0.2)
    datos.salida(jabon, periodo, 0.3)
    datos.salida(papa, periodo, 4)
    return periodo


def test_resumen_y_filtro_por_estado(admin, por_estado):
    def consultar(**filtros):
        cuerpo = admin.get("/reportes/dashboard/matrix/global", params=filtros).json()
        return cuerpo["resumen"], [f["nombre"] for f in cuerpo["data"]], cuerpo["pagination"]["total"]

    resumen = {"total": 4, "disponible": 1, "bajo": 0, "agotado": 2, "negativo": 1}
    assert consultar()[0] == resumen
    # El resumen no cambia al elegir un estado: sirve para pasar de uno a otro
    assert consultar(estado="negativo") == (resumen, ["Papa"], 1)
    assert consultar(estado="agotado") == (resumen, ["Jabón", "Sal"], 2)
    assert consultar(estado="disponible", periodo_id=por_estado) == (resumen, ["Arroz"], 1)
    assert consultar(categoria="grano")[0] == {"total": 2, "disponible": 1, "bajo": 0, "agotado": 1, "negativo": 0}
    assert admin.get("/reportes/dashboard/matrix/global", params={"estado": "otro"}).status_code == 422


def test_el_excel_y_el_acta_respetan_el_estado(admin, por_estado, monkeypatch):
    respuesta = admin.get("/reportes/exportar-excel", params={"estado": "negativo"})
    assert [f[1] for f in load_workbook(BytesIO(respuesta.content)).active.values][1:] == ["Papa"]

    recibido = {}
    monkeypatch.setattr("app.routers.reportes.generar_pdf_entrega", lambda d: recibido.update(d) or b"%PDF")
    assert admin.post("/reportes/descargar-acta-pdf", json={**ACTA, "estado": "negativo"}).status_code == 200
    assert [i["description"] for i in recibido["items"]] == ["Papa"]
