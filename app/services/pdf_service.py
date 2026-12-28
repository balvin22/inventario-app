from jinja2 import Environment, FileSystemLoader
import os
from pathlib import Path
from app.core.unidades import numero
from weasyprint import CSS, HTML
from weasyprint.text.fonts import FontConfiguration

# Configuración de Jinja2 para buscar en la carpeta 'templates'
# Usamos os.path para evitar errores de rutas en diferentes sistemas operativos
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE_DIR = os.path.join(BASE_DIR, "templates")

# autoescape: los datos del usuario se imprimen como texto, nunca como HTML
env = Environment(loader=FileSystemLoader(TEMPLATE_DIR), autoescape=True)
env.filters["numero"] = numero

# La tipografía va con la app para que el acta se vea igual en cualquier servidor
ESTATICOS = Path(BASE_DIR, "static")
TIPOGRAFIA = "".join(
    f"@font-face {{ font-family: Inter; font-weight: {peso}; src: url(inter-latin-{peso}-normal.woff2) }}" for peso in (400, 600, 700)
)

def bloquear_recursos_externos(url, *args, **kwargs):
    """La plantilla no usa recursos externos: se impide leer archivos o URLs al generar el PDF."""
    raise ValueError("Recurso externo no permitido en el PDF")

def generar_pdf_entrega(datos_entrega: dict) -> bytes:
    """
    Toma un diccionario de datos, llena la plantilla y devuelve los bytes del PDF.
    """
    html = env.get_template("formato_entrega.html").render(datos_entrega)
    fuentes = FontConfiguration()
    # Solo esta hoja, que es nuestra, puede leer archivos; el HTML con datos del usuario, no
    tipografia = CSS(string=TIPOGRAFIA, base_url=f"{ESTATICOS}/", font_config=fuentes)
    return HTML(string=html, url_fetcher=bloquear_recursos_externos).write_pdf(stylesheets=[tipografia], font_config=fuentes)
