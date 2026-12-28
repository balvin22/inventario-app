"""Los mismos casos que src/pruebas/unidades.test.jsx: la web y los reportes deben decir lo mismo."""
from types import SimpleNamespace

import pytest

from app.core.unidades import equivalencia, numero, presentacion


def producto(**datos):
    return SimpleNamespace(**{"unidad": None, "contenido": None, "contenido_medida": None, "empaques": None, **datos})


LECHE = producto(unidad="bolsa", contenido=500, contenido_medida="g", empaques=[{"nombre": "caja", "unidades": 24}, {"nombre": "caja", "unidades": 12}])


@pytest.mark.parametrize("saldo, de, esperado", [
    (53, LECHE, "2 cajas × 24 + 5 bolsas · 26,5 kg"),
    (-53, LECHE, "2 cajas × 24 + 5 bolsas · 26,5 kg"),
    (24, LECHE, "1 caja × 24 · 12 kg"),
    (7, LECHE, "3,5 kg"),
    (-7, LECHE, "7 bolsas · 3,5 kg"),
    (0.00001, LECHE, ""),
    (-7198, producto(empaques=[{"nombre": "paquete", "unidades": 100}]), "71 paquetes × 100 + 98"),
    (-1500, producto(contenido=400, contenido_medida="g"), "600 kg"),
    (3, producto(contenido=1, contenido_medida="lb"), "1,5 kg"),
    (-9, producto(), ""),
])
def test_equivalencia(saldo, de, esperado):
    assert equivalencia(saldo, de) == esperado


def test_textos():
    assert [numero(n) for n in (8951, 1234567.5, -2099.01, 0.1 + 0.2, -0.001)] == ["8.951", "1.234.567,5", "−2.099,01", "0,3", "0"]
    assert presentacion(LECHE) == "bolsa de 500 g · caja × 24 · caja × 12"
    assert presentacion(producto()) == ""
