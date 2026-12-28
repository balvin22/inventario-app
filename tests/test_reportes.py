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
