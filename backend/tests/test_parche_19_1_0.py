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


def test_la_checada_de_las_6_am_es_la_salida_de_anoche_aunque_falte_la_entrada_en_el_cache(monkeypatch):
    """Turno 22:00–06:00: entra el jueves 10 a las 22:00 y sale el 11 a las 06:00. La de las 06:00 no abre asistencia del 11; la del 11 es su entrada de las 22:00."""
    from app.asistencia import registro
    monkeypatch.setattr(registro, "horario", lambda camp, num: {"ent": 22 * 60, "sal": 6 * 60, "hist": []})
    nums = {"900": "Daniel"}
    # el día 10 todavía no está en los días cerrados y el 11 solo trae la de las 06:00
    c = ch._noches("conekta", {"days": {"900": {"2026-12-11": {"e": 360, "s": None, "j": 0, "r": 0, "sa": 0, "x": 0, "i": ["Checada incompleta"]}}}}, nums)
    assert "2026-12-11" not in c["days"]["900"]
    # el día 11 ya trae la de las 06:00 y la de las 22:00: la primera es salida de anoche y la entrada del 11 es la de las 22:00
    c = ch._noches("conekta", {"days": {"900": {"2026-12-11": {"e": 360, "s": 22 * 60, "j": 0, "r": 0, "sa": 0, "x": 0, "i": []}}}}, nums)
    assert c["days"]["900"]["2026-12-11"]["e"] == 22 * 60 and c["days"]["900"]["2026-12-11"]["s"] is None
    # hoy (11) a las 06:00: todavía no hay entrada de hoy
    c = ch._noches("conekta", {"days": {}, "hoy": {"fecha": "2026-12-11", "p": {"900": [360]}}}, nums)
    assert c["hoy"]["p"]["900"] == []
    # con horario de mañana (09:00) la checada de las 06:00 sigue siendo una entrada
    monkeypatch.setattr(registro, "horario", lambda camp, num: {"ent": 9 * 60, "sal": 18 * 60, "hist": []})
    c = ch._noches("conekta", {"days": {"900": {"2026-12-11": {"e": 360, "s": None, "j": 0, "r": 0, "sa": 0, "x": 0, "i": []}}}}, nums)
    assert c["days"]["900"]["2026-12-11"]["e"] == 360


def test_la_jornada_extemporanea_se_puede_registrar_dias_atras_para_corregir_la_asistencia_de_madrugada():
    """Parche 19.1.1: Dirección/supervisor registra la jornada 22:00–06:00 de los días ya pasados (ej. 9 y 10 de diciembre) para que la checada de las 6 am sea la salida."""
    import datetime as dt
    import pytest
    from app.asistencia import home
    hoy = dt.date(2026, 12, 11)
    assert home._rango("2026-12-09", "2026-12-11", hoy, home.MAX_ATRAS_EXT) == ["2026-12-09", "2026-12-10", "2026-12-11"]
    with pytest.raises(ValueError):
        home._rango("2026-12-09", "2026-12-09", hoy)                                       # Home office sigue siendo solo de hoy en adelante
    with pytest.raises(ValueError):
        home._rango("2026-11-20", "2026-11-20", hoy, home.MAX_ATRAS_EXT)                   # más de 14 días atrás no
