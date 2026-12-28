from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

VERDE, CLARO, GRIS, ROJO, NARANJA = "14564F", "EEF7F5", "78716C", "B91C1C", "9A3412"
LINEA = Side(style="thin", color="E7E5E4")
SEPARADOR = Side(style="thin", color="7DBCB3")
COLOR_ESTADO = {"En negativo": ROJO, "Por agotarse": NARANJA, "En cero": GRIS, "Con existencias": "047857"}

def _texto(hoja, fila, columna, valor, **estilo):
    celda = hoja.cell(fila, columna)
    celda.value = valor
    if isinstance(valor, str):
        celda.data_type = "s" # Un nombre que empiece por «=» es texto, no una fórmula
    for atributo, v in estilo.items():
        setattr(celda, atributo, v)
    return celda

def _numero(hoja, fila, columna, valor, *, negrita=False, color="1C1917"):
    return _texto(
        hoja, fila, columna, valor,
        number_format="#,##0" if valor == int(valor) else "#,##0.00",
        font=Font(name="Calibri", size=11, bold=negrita, color=ROJO if valor < 0 else color),
        alignment=Alignment(horizontal="right", vertical="center", indent=1),
    )

def _portada(hoja, titulo, alcance, columnas):
    """Título y filtros aplicados. Devuelve la fila donde empieza la tabla."""
    hoja.sheet_view.showGridLines = False
    for fila in (1, 2):
        for columna in range(1, columnas + 1):
            hoja.cell(fila, columna).fill = PatternFill("solid", fgColor=VERDE)
    _texto(hoja, 1, 1, titulo, font=Font(name="Calibri", size=18, bold=True, color="FFFFFF"), alignment=Alignment(horizontal="left", vertical="center", indent=1))
    _texto(hoja, 2, 1, "   ·   ".join(f"{k}: {v}" for k, v in alcance), font=Font(name="Calibri", size=10, color="D5EBE7"), alignment=Alignment(horizontal="left", vertical="center", indent=1))
    hoja.row_dimensions[1].height, hoja.row_dimensions[2].height, hoja.row_dimensions[3].height = 34, 20, 8
    return 4

def _encabezado(hoja, fila, columna, valor, *, derecha=False):
    return _texto(
        hoja, fila, columna, valor,
        font=Font(name="Calibri", size=11, bold=True, color=VERDE), fill=PatternFill("solid", fgColor="D5EBE7"),
        alignment=Alignment(horizontal="right" if derecha else "left", vertical="center", indent=1),
        border=Border(bottom=Side(style="medium", color=VERDE)),
    )

def _imprimir(hoja, encabezado, titulo):
    hoja.page_setup.orientation, hoja.page_setup.paperSize = "landscape", hoja.PAPERSIZE_LETTER
    hoja.page_setup.fitToWidth, hoja.page_setup.fitToHeight = 1, 0
    hoja.sheet_properties.pageSetUpPr.fitToPage = True
    hoja.print_title_rows = encabezado
    hoja.page_margins.left = hoja.page_margins.right = 0.4
    hoja.page_margins.top, hoja.page_margins.header = 0.5, 0.2
    hoja.oddFooter.left.text, hoja.oddFooter.right.text = titulo, "Página &P de &N"

def _anchos(hoja, anchos):
    for i, ancho in enumerate(anchos, 1):
        hoja.column_dimensions[get_column_letter(i)].width = ancho

def _ancho(textos, minimo, maximo):
    return min(max([len(t) * 1.1 + 5 for t in textos] + [minimo]), maximo)

def _hoja_inventario(hoja, filas, alcance, etiqueta_saldo, con_ajustes):
    ajustes = ["Ajustes"] if con_ajustes else []
    columnas = ["Ref.", "Producto", "Categoría", "Presentación", "Entradas", "Salidas", *ajustes, etiqueta_saldo, "Equivale a", "Estado"]
    c_saldo = 7 + len(ajustes)
    inicio = _portada(hoja, "Inventario", alcance, len(columnas))
    for i, nombre in enumerate(columnas, 1):
        _encabezado(hoja, inicio, i, nombre, derecha=nombre in ("Entradas", "Salidas", "Ajustes", etiqueta_saldo))
    hoja.row_dimensions[inicio].height = 24

    for n, f in enumerate(filas, inicio + 1):
        base = Font(name="Calibri", size=11)
        medio = Alignment(horizontal="left", vertical="center", wrap_text=True, indent=1)
        _texto(hoja, n, 1, f["ref"], font=Font(name="Calibri", size=10, color=GRIS), alignment=Alignment(horizontal="left", vertical="center", indent=1))
        _texto(hoja, n, 2, f["producto"], font=Font(name="Calibri", size=11, bold=True), alignment=medio)
        _texto(hoja, n, 3, f["categoria"], font=base, alignment=medio)
        _texto(hoja, n, 4, f["presentacion"], font=Font(name="Calibri", size=10, color=GRIS), alignment=medio)
        _numero(hoja, n, 5, f["entradas"])
        _numero(hoja, n, 6, f["salidas"])
        if con_ajustes:
            _numero(hoja, n, 7, f["ajustes"])
        _numero(hoja, n, c_saldo, f["saldo"], negrita=True)
        _texto(hoja, n, c_saldo + 1, f["equivale"], font=Font(name="Calibri", size=10, color=ROJO if f["saldo"] < 0 else "44403C"), alignment=medio)
        _texto(hoja, n, c_saldo + 2, f["estado"], font=Font(name="Calibri", size=11, bold=True, color=COLOR_ESTADO[f["estado"]]), alignment=medio)
        for columna in range(1, len(columnas) + 1):
            celda = hoja.cell(n, columna)
            celda.border = Border(bottom=LINEA)
            if (n - inicio) % 2 == 0:
                celda.fill = PatternFill("solid", fgColor="FAFAF9")
        hoja.row_dimensions[n].height = 21

    _anchos(hoja, [
        8, _ancho([f["producto"] for f in filas], 24, 48), 12, _ancho([f["presentacion"] for f in filas], 16, 40),
        13, 13, *[13 for _ in ajustes], max(15, len(etiqueta_saldo) + 3), _ancho([f["equivale"] for f in filas], 18, 52), 17,
    ])
    hoja.freeze_panes = hoja.cell(inicio + 1, 3)
    if filas:
        hoja.auto_filter.ref = f"A{inicio}:{get_column_letter(len(columnas))}{inicio + len(filas)}"
    else:
        _texto(hoja, inicio + 1, 2, "Ningún producto coincide con los filtros", font=Font(name="Calibri", italic=True, color=GRIS))
    _imprimir(hoja, f"{inicio}:{inicio}", "Inventario")

def _hoja_periodos(hoja, filas, periodos, alcance, con_ajustes):
    grupos = [(p["nombre"], p["id"]) for p in periodos] + [("Total", None)]
    titulos = ("Entradas", "Salidas", *(["Ajustes"] if con_ajustes else []), "Balance")
    ancho = len(titulos)
    inicio = _portada(hoja, "Movimiento por periodo", alcance, 2 + ancho * len(grupos))
    for i, nombre in enumerate(("Ref.", "Producto"), 1):
        _encabezado(hoja, inicio, i, nombre)
        _encabezado(hoja, inicio + 1, i, None)
        hoja.merge_cells(start_row=inicio, end_row=inicio + 1, start_column=i, end_column=i)
    for g, (nombre, _) in enumerate(grupos):
        columna = 3 + ancho * g
        for i, titulo in enumerate(titulos):
            _encabezado(hoja, inicio, columna + i, nombre if i == 0 else None).alignment = Alignment(horizontal="center", vertical="center")
            _encabezado(hoja, inicio + 1, columna + i, titulo, derecha=True)
            hoja.cell(inicio, columna + i).border = Border(left=SEPARADOR if i == 0 else None)
        hoja.cell(inicio + 1, columna).border = Border(left=SEPARADOR, bottom=Side(style="medium", color=VERDE))
        hoja.merge_cells(start_row=inicio, end_row=inicio, start_column=columna, end_column=columna + ancho - 1)

    for n, f in enumerate(filas, inicio + 2):
        _texto(hoja, n, 1, f["ref"], font=Font(name="Calibri", size=10, color=GRIS), alignment=Alignment(horizontal="left", vertical="center", indent=1))
        _texto(hoja, n, 2, f["producto"], font=Font(name="Calibri", size=11, bold=True), alignment=Alignment(horizontal="left", vertical="center", wrap_text=True, indent=1))
        for celda in (hoja.cell(n, 1), hoja.cell(n, 2)):
            celda.border = Border(bottom=LINEA)
        for g, (_, periodo_id) in enumerate(grupos):
            columna = 3 + ancho * g
            entradas, salidas, ajustes = f["periodos"][periodo_id] if periodo_id else (f["entradas"], f["salidas"], f["ajustes"])
            saldo = f["balances"][periodo_id] if periodo_id else f["saldo"]
            for i, valor in enumerate((entradas, salidas, *([ajustes] if con_ajustes else []), saldo)):
                # Un cero sin movimientos distrae: se deja en gris
                celda = _numero(hoja, n, columna + i, valor, negrita=i == ancho - 1, color="1C1917" if valor else "A8A29E")
                celda.border = Border(bottom=LINEA, left=SEPARADOR if i == 0 else None)
                if periodo_id is None:
                    celda.fill = PatternFill("solid", fgColor=CLARO)
        hoja.row_dimensions[n].height = 21

    _anchos(hoja, [8, _ancho([f["producto"] for f in filas], 24, 48)] + [13.5] * (ancho * len(grupos)))
    hoja.row_dimensions[inicio].height = hoja.row_dimensions[inicio + 1].height = 21
    hoja.freeze_panes = hoja.cell(inicio + 2, 3)
    _imprimir(hoja, f"{inicio}:{inicio + 1}", "Movimiento por periodo")

def generar_excel_inventario(filas: list, periodos: list, alcance: list, etiqueta_saldo: str, con_ajustes: bool = False) -> BytesIO:
    libro = Workbook()
    libro.properties.creator, libro.properties.title = "InventarioApp", "Inventario"
    libro.active.title = "Inventario"
    _hoja_inventario(libro.active, filas, alcance, etiqueta_saldo, con_ajustes)
    if len(periodos) > 1 and filas: # Con uno solo repetiría la primera hoja
        _hoja_periodos(libro.create_sheet("Por periodo"), filas, periodos, alcance, con_ajustes)
    salida = BytesIO()
    libro.save(salida)
    salida.seek(0)
    return salida
