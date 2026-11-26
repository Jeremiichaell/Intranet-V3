"""Una evaluación de Calidad Interna con el «Puntaje Ponderado (%)» vacío no debe tumbar la actualización de la bitácora."""
import datetime as dt

from app.data import pipeline as P


def _idx(pesos):
    cols = ["Fecha", "Nombre del Agente", "Puntaje Ponderado (%)"] + list(pesos)
    return {c: i for i, c in enumerate(cols)}, len(cols)


def _fila(idx, n, fecha, nombre, punt, pesos):
    f = [None] * n
    f[idx["Fecha"]], f[idx["Nombre del Agente"]], f[idx["Puntaje Ponderado (%)"]] = fecha, nombre, punt
    for c in pesos:
        f[idx[c]] = "Sí"
    return f


def test_puntaje_vacio_no_rompe_el_ranking():
    itc, ntc = _idx(P.WEIGHTS_TC)
    iex, nex = _idx(P.WEIGHTS_EXP)
    d = dt.datetime(2026, 11, 5)
    exp = [_fila(iex, nex, d, "Ana", None, P.WEIGHTS_EXP), _fila(iex, nex, d, "Ana", 80, P.WEIGHTS_EXP), _fila(iex, nex, d, "Luis", None, P.WEIGHTS_EXP),
           _fila(iex, nex, d, "Eva", "  ", P.WEIGHTS_EXP), _fila(iex, nex, d, "Sol", "#N/A", P.WEIGHTS_EXP), _fila(iex, nex, d, "Rod", "90%", P.WEIGHTS_EXP)]
    tc = [_fila(itc, ntc, d, "Tec", 70, P.WEIGHTS_TC)]
    r = P.build_calidad_period(tc, itc, exp, iex, lambda x: True)
    nombres = [x["nombre"] for x in r["ranking"]]
    assert nombres == ["Tec", "Ana", "Rod"]                                  # sin puntaje: no se rankean; el orden sigue siendo de menor a mayor
    assert r["ranking"][1]["score"] == 80 and r["ranking"][1]["evals"] == 1
    assert r["ranking"][2]["score"] == 90
    assert r["customer_operations"] == 85


def test_todo_vacio_no_rompe():
    itc, ntc = _idx(P.WEIGHTS_TC)
    iex, nex = _idx(P.WEIGHTS_EXP)
    d = dt.datetime(2026, 11, 5)
    r = P.build_calidad_period([], itc, [_fila(iex, nex, d, "Ana", None, P.WEIGHTS_EXP)], iex, lambda x: True)
    assert r["ranking"] == [] and r["customer_operations"] is None
