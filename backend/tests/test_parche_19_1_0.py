"""Parche 19.1.0: quien no tiene home programado es presencial: conectarse en el modo operativo no lo vuelve «Entrada Home»; su asistencia sale del checador."""
from app.routers import checadas as ch


def test_home_programado_solo_si_direccion_lo_programo(monkeypatch):
    from app.operativo import store as ostore
    prog = {("a@x.com", "d1"): {"tipo": "dia"}, ("b@x.com", "d1"): {"tipo": "horas"}, ("c@x.com", "d1"): {"tipo": "ext", "modo": "home"}, ("d@x.com", "d1"): {"tipo": "ext", "modo": "presencial"}}
    monkeypatch.setattr(ostore, "prog_de", lambda correo, fecha: prog.get((correo, fecha)))
    assert [ch._home_programado(c, "d1") for c in ("a@x.com", "b@x.com", "c@x.com", "d@x.com", "e@x.com")] == [True, True, True, False, False]


def test_sin_home_programado_el_dia_se_lee_del_biometrico_aunque_se_haya_conectado(monkeypatch):
    """Dia pasado: German se conecto en el modo operativo sin home programado; su dia debe quedar como lo dice el checador, no como «Entrada Home»."""
    from app.operativo import store as ostore
    from app.campanas import store as cstore
    monkeypatch.setattr(cstore, "correos", lambda: {"german@x.com": "9001"})
    monkeypatch.setattr(ostore, "registros", lambda: {"german@x.com": {"2026-12-10": {"ses": [{"a": "08:07", "b": None}]}}})
    monkeypatch.setattr(ostore, "prog_de", lambda correo, fecha: None)
    op = ch._dias_operativo("2026-12-01", {"9001": "German"})
    assert op[("9001", "2026-12-10")]["hp"] is False                                   # el ciclo de _con_guardias descarta este registro y deja el del checador
    monkeypatch.setattr(ostore, "prog_de", lambda correo, fecha: {"tipo": "dia"})
    assert ch._dias_operativo("2026-12-01", {"9001": "German"})[("9001", "2026-12-10")]["hp"] is True


def test_retardo_desde_el_minuto_11():
    from app.asistencia import registro
    sc = {"ent": 540}
    assert registro.RET_MIN == 10
    assert registro.tarde(549, sc) is False and registro.tarde(550, sc) is False and registro.tarde(551, sc) is True       # 09:09 y 09:10 asistencia, 09:11 retardo


def test_el_estatus_elegido_de_intercos_y_complementos_se_queda_en_el_boton():
    """El estatus vive en un <select> oculto con el catálogo general: los nombres de Intercos/Complementos no estaban y el botón volvía a «Elige el estatus…»."""
    import os
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for f in ("auxiliares.html", "operativo.html"):
        h = open(os.path.join(base, "app", "frontend", f), encoding="utf-8").read()
        assert "function estPon(" in h and "$('fx-est').value = o.getAttribute" not in h and "$('fx-est').value=o.getAttribute" not in h and "estPon(f.actual)" in h
