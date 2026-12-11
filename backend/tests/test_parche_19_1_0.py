"""Parche 19.1.0: quien no tiene home programado es presencial: conectarse en el modo operativo no lo vuelve «Entrada Home»; su asistencia sale del checador."""
from app.routers import checadas as ch


def test_sin_traslape_distingue_el_mismo_turno_de_un_home_aparte():
    assert ch._sin_traslape({"e": 544, "s": None}, (535, None)) is False        # checó 08:55 sin salida y se conectó 09:04: es el mismo turno
    assert ch._sin_traslape({"e": 544, "s": 1000}, (535, 1080)) is False        # conexión dentro de su turno presencial
    assert ch._sin_traslape({"e": 1140, "s": 1260}, (540, 1080)) is True        # checó de 9 a 18 y trabajó home de 19 a 21: dos tramos
    assert ch._sin_traslape({"e": 540, "s": 600}, (1200, 1320)) is True         # home en la mañana, site en la noche


def test_home_programado_solo_si_direccion_lo_programo(monkeypatch):
    from app.operativo import store as ostore
    prog = {("a@x.com", "d1"): {"tipo": "dia"}, ("b@x.com", "d1"): {"tipo": "horas"}, ("c@x.com", "d1"): {"tipo": "ext", "modo": "home"}, ("d@x.com", "d1"): {"tipo": "ext", "modo": "presencial"}}
    monkeypatch.setattr(ostore, "prog_de", lambda correo, fecha: prog.get((correo, fecha)))
    assert [ch._home_programado(c, "d1") for c in ("a@x.com", "b@x.com", "c@x.com", "d@x.com", "e@x.com")] == [True, True, True, False, False]


def test_la_conexion_dentro_del_turno_presencial_no_sustituye_al_checador(monkeypatch):
    """Sin home programado y con la conexión dentro del turno del checador (o sin checada), el día no se convierte en «Entrada Home»."""
    from app.operativo import store as ostore
    from app.campanas import store as cstore
    monkeypatch.setattr(cstore, "correos", lambda: {"adrian@x.com": "9001", "janet@x.com": "9002"})
    monkeypatch.setattr(ostore, "registros", lambda: {"adrian@x.com": {"2026-12-11": {"ses": [{"a": "09:04", "b": None}]}}, "janet@x.com": {"2026-12-11": {"ses": [{"a": "19:00", "b": "21:00"}]}}})
    monkeypatch.setattr(ostore, "prog_de", lambda correo, fecha: None)
    op = ch._dias_operativo("2026-12-01", {"9001": "Adrian", "9002": "Janet"})
    assert op[("9001", "2026-12-11")]["hp"] is False and op[("9002", "2026-12-11")]["hp"] is False
    assert ch._sin_traslape(op[("9001", "2026-12-11")], (545, None)) is False         # Adrian: checó 09:05 y sigue conectado → mismo turno, el checador manda
    assert ch._sin_traslape(op[("9002", "2026-12-11")], (540, 1080)) is True          # Janet: home extra de 19 a 21 después de su turno → se suma como bloque Home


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
