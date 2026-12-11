"""Parche 19.1.3: en «Mi récord» la guardia de fin de semana dice si es home office o presencial y trae el horario que programó el supervisor."""
import datetime as dt

from app.asistencia import registro
from test_parche_18_24 import NOMBRE, NUM, _rec


def test_la_guardia_muestra_tipo_y_horario_programado():
    ds = {"agents": [{"name": NOMBRE, "days": {"2026-11-14": "G", "2026-11-15": "GP", "2026-11-21": "G"}, "gh": {"2026-11-14": [540, 900], "2026-11-15": [600, 840]}}]}
    r = registro.mes("conekta", NUM, NOMBRE, "2026-11", hoy=dt.date(2026, 11, 10), cache=_rec(**{"2026-11-02": {"e": 540, "s": 1085, "i": []}}), ds=ds,
                     hor={"ent": 540, "sal": 1080, "hist": []}, ahora_min=9 * 60)
    d = {x["fecha"]: x for x in r["dias"]}
    assert d["2026-11-14"]["texto"] == "Guardia home office" and d["2026-11-14"]["horario"] == "09:00 a 15:00"
    assert d["2026-11-15"]["texto"] == "Guardia presencial" and d["2026-11-15"]["horario"] == "10:00 a 14:00"
    assert d["2026-11-21"]["horario"] is None                                          # sin horario programado no se inventa
