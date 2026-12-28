"""Cómo se escriben las cantidades en los reportes. Sigue las mismas reglas que src/lib/unidades.js en la web."""
from typing import Optional

PLURALES = {
    "unidad": "unidades", "bolsa": "bolsas", "libra": "libras", "kilo": "kilos", "paquete": "paquetes",
    "botella": "botellas", "frasco": "frascos", "tarro": "tarros", "lata": "latas", "taco": "tacos",
    "barra": "barras", "sobre": "sobres", "rollo": "rollos", "litro": "litros", "galón": "galones",
    "garrafa": "garrafas", "caja": "cajas", "paca": "pacas", "arroba": "arrobas", "bulto": "bultos",
    "canasta": "canastas", "docena": "docenas",
}

def redondear(n: float) -> float:
    """Los decimales no son exactos (0,1 + 0,2): se conservan como mucho cuatro."""
    return round(n, 4) + 0.0 # Sumar cero evita el «-0»

def numero(n: float) -> str:
    """1234.5 → «1.234,5»"""
    n = round(n, 2) + 0.0
    texto = f"{abs(n):,.2f}".rstrip("0").rstrip(".")
    return ("−" if n < 0 else "") + texto.translate(str.maketrans(",.", ".,"))

def contar(n: float, nombre: Optional[str]) -> str:
    nombre = nombre or "unidad"
    return f"{numero(n)} {nombre if n == 1 else PLURALES.get(nombre, nombre)}"

def en_empaques(total: float, empaques: Optional[list], unidad: Optional[str]) -> str:
    """En el empaque habitual, que es el primero: 245 → «10 cajas × 24 + 5 bolsas». Vacío si no llega a uno."""
    if not empaques or total < empaques[0]["unidades"]:
        return ""
    nombre, unidades = empaques[0]["nombre"], empaques[0]["unidades"]
    completos = int(redondear(total / unidades))
    sueltas = redondear(total - completos * unidades)
    texto = f"{contar(completos, nombre)} × {numero(unidades)}"
    return f"{texto} + {contar(sueltas, unidad) if unidad else numero(sueltas)}" if sueltas > 0 else texto

def medida_total(total: float, contenido: Optional[float], medida: Optional[str]) -> str:
    """Peso, volumen o largo: 24 unidades de 500 g → «12 kg»."""
    if not contenido:
        return ""
    cantidad = total * contenido
    if medida == "lb": # La libra comercial es de 500 g
        return f"{numero(cantidad / 2)} kg"
    if cantidad >= 1000 and medida in ("g", "ml"):
        return f"{numero(cantidad / 1000)} {'kg' if medida == 'g' else 'L'}"
    return f"{numero(cantidad)} {medida}"

def equivalencia(saldo: float, producto) -> str:
    """El saldo en empaques y en peso o volumen; en negativo se refiere a lo que falta."""
    total = redondear(abs(saldo))
    if total <= 0.0001:
        return ""
    en_unidades = contar(total, producto.unidad) if saldo < 0 and (producto.unidad or producto.empaques) else ""
    partes = [
        en_empaques(total, producto.empaques, producto.unidad) or en_unidades,
        medida_total(total, producto.contenido, producto.contenido_medida),
    ]
    return " · ".join(p for p in partes if p)

def presentacion(producto) -> str:
    """«bolsa de 500 g · caja × 24»"""
    partes = []
    if producto.unidad or producto.contenido:
        contenido = f" de {numero(producto.contenido)} {producto.contenido_medida}" if producto.contenido else ""
        partes.append((producto.unidad or "unidad") + contenido)
    partes += [f"{e['nombre']} × {numero(e['unidades'])}" for e in producto.empaques or []]
    return " · ".join(partes)
