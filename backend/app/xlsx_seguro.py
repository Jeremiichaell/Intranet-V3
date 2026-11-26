"""
Protección contra inyección de fórmulas en los Excel que descarga el equipo.

openpyxl trata como fórmula cualquier texto que empiece con «=»; Excel además interpreta como fórmula lo que empieza con «+», «-» o «@». Un motivo, una
nota o un nombre capturado a mano podría ejecutar una fórmula (HYPERLINK, DDE...) en la computadora de quien descarga el archivo. Antes de guardar, esta
función recorre todas las hojas y deja como TEXTO PLANO (tipo cadena + prefijo de comilla, el equivalente al apóstrofo de Excel) cualquier celda de
texto que empiece con =, +, -, @, tabulador o retorno. Los números y las fechas no se tocan.
"""
from __future__ import annotations

PELIGROSOS = ("=", "+", "-", "@", "\t", "\r")


def es_peligroso(v) -> bool:
    return isinstance(v, str) and v.startswith(PELIGROSOS)


def proteger_libro(wb) -> int:
    """Fuerza a texto las celdas peligrosas de todo el libro. Devuelve cuántas tocó."""
    n = 0
    for ws in wb.worksheets:
        for fila in ws.iter_rows():
            for c in fila:
                if es_peligroso(c.value):
                    c.data_type = "s"
                    c.quotePrefix = True
                    n += 1
    return n
