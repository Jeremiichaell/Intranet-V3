"""Paquete 16 (31-oct-2026): la F desaparece (toda falta es FI) y la guardia presencial (GP) toma la asistencia del checador del fin de semana."""
import datetime as dt
import json

import pytest

import fake_asistencia_api as fake
from app.asistencia import parser, store as astore
from app.checadas import mapping, store, sync
from app.routers import checadas as rc
from test_asistencia import clean_store  # noqa: F401  (fixture autouse)
from test_checadas import cli, limpio, server  # noqa: F401  (limpio: autouse; server: API simulada)

TZ = sync.TZ
CAMP = "conekta"
SAB, DOM, LUN = "2026-10-31", "2026-11-01", "2026-11-02"
PID = lambda n: mapping.public_id(CAMP, n)           # noqa: E731


_SERVER = [None]


@pytest.fixture(autouse=True)
def _url(server):
    _SERVER[0] = server


def fake_url():
    return _SERVER[0]


def _gp(nombre="Ana Pérez", fecha=SAB, e="09:00", s="15:00", cod="GP"):
    astore.apply_incidencia(CAMP, "sup@x.com", [nombre], fecha, fecha, cod, None, None, e, s)


def _dia(h, m=0, dia=SAB):
    return dt.datetime.fromisoformat(dia).replace(hour=h, minute=m, tzinfo=TZ)


# ---------------------------------------------------------------- códigos
def test_la_f_ya_no_existe_se_lee_como_fi_y_gp_es_un_codigo_valido():
    assert parser.norm_code("F") == ("code", "FI", None) and parser.norm_code("Falta") == ("code", "FI", None)
    assert parser.norm_code("GP") == ("code", "GP", None) and parser.norm_code("guardia presencial") == ("code", "GP", None)
    assert "GP" in astore.CODIGOS_INCIDENCIA


def test_gp_solo_se_marca_en_sabado_o_domingo_y_guarda_el_horario():
    with pytest.raises(ValueError):
        _gp(fecha="2026-10-27")                                            # martes
    _gp()
    ag = astore.load(CAMP)["agents"][0]
    assert ag["days"][SAB] == "GP" and ag["gh"][SAB] == [540, 900]


# ---------------------------------------------------------------- sincronización de fin de semana
def test_sabado_con_gp_trae_solo_las_checadas_de_ese_dia():
    _gp()
    fake.S.punches = [(1, "88514", f"{SAB}T09:05:00"), (2, "88514", f"{SAB}T15:10:00"), (3, "44591", f"{SAB}T10:00:00"), (4, "70001", f"{SAB}T10:00:00")]
    st = sync.run_cycle(CAMP, _dia(12), cli(fake_url()))
    assert st["estado"] == "ok"
    assert [c[0] for c in fake.S.calls] == ["checadas"] and fake.S.calls[0][1]["desde"] == SAB      # no consulta /asistencia en fin de semana
    reg = store.load_cache(CAMP)["finde"][SAB]
    assert reg["p"]["88514"] == [545, 910] and "70001" not in reg["p"] and reg["cerrado"] is False




def test_sabado_sin_gp_no_llama_a_la_api():
    st = sync.run_cycle(CAMP, _dia(12), cli(fake_url()))
    assert st["estado"] == "fuera_de_horario" and not fake.S.calls


def test_fuera_de_la_ventana_del_fin_de_semana_y_con_el_interruptor_apagado(monkeypatch):
    _gp()
    assert sync.run_cycle(CAMP, _dia(23, 30), cli(fake_url()))["estado"] == "fuera_de_horario" and not fake.S.calls
    monkeypatch.setenv("ASISTENCIA_API_FINDE", "0")
    assert sync.run_cycle(CAMP, _dia(12), cli(fake_url()))["estado"] == "fuera_de_horario" and not fake.S.calls


def test_el_lunes_cierra_el_dia_una_sola_vez():
    _gp()
    fake.S.punches = [(1, "88514", f"{SAB}T09:05:00")]
    sync.run_cycle(CAMP, _dia(12), cli(fake_url()))
    fake.S.punches.append((2, "88514", f"{SAB}T15:10:00"))
    sync.run_cycle(CAMP, _dia(12, dia=LUN), cli(fake_url()))
    reg = store.load_cache(CAMP)["finde"][SAB]
    assert reg["p"]["88514"] == [545, 910] and reg["cerrado"] is True
    n = len([c for c in fake.S.calls if c[0] == "checadas" and c[1]["desde"] == SAB])
    sync.run_cycle(CAMP, _dia(13, dia=LUN), cli(fake_url()))
    assert len([c for c in fake.S.calls if c[0] == "checadas" and c[1]["desde"] == SAB]) == n         # ya cerrado: no se vuelve a pedir


# ---------------------------------------------------------------- registro de la guardia presencial en lo que ve el supervisor
def _cache_finde(p, cerrado=True):
    c = store.load_cache(CAMP)
    c["finde"] = {SAB: {"last_id": 9, "p": p, "cerrado": cerrado}}
    store.save_cache(CAMP, c)


def _dia_de(nombre_num, fecha=SAB):
    ag = [a for a in rc._public(CAMP)["agentes"] if a["num"] == PID(nombre_num)]
    return ag[0]["dias"].get(fecha) if ag else None


def test_gp_con_checadas_es_guardia_con_horas_y_sin_foto(monkeypatch):
    _gp()
    _cache_finde({"88514": [545, 910]})
    d = _dia_de("88514")
    assert d["e"] == 545 and d["s"] == 910 and d["g"] == 1 and d["gp"] == 1 and "gev" not in d
    assert d["gj"] == 1 and d["x"] == 0                                    # Conekta: la guardia es parte de la jornada
    monkeypatch.setenv("GUARDIA_REGLAS", "conekta:extra")
    d = _dia_de("88514")
    assert d["x"] == 910 - 545 - 60 and "gj" not in d                     # otra regla: salida − entrada − 1 h de comida, pasa por autorización


def test_gp_una_checada_o_dos_casi_iguales_es_entrada_sin_salida():
    _gp()
    _cache_finde({"88514": [545, 548]})                                    # tres minutos de diferencia = la misma checada
    d = _dia_de("88514")
    assert d["e"] == 545 and d["s"] is None and d["x"] == 0


def test_solo_la_persona_marcada_con_gp_tiene_registro_aunque_otra_checara():
    _gp()
    _cache_finde({"88514": [545, 910], "44591": [600, 800]})               # Luis checó en sábado pero no tiene GP
    assert _dia_de("44591") is None


def test_una_g_en_casa_no_toma_las_checadas():
    _gp(cod="G")
    _cache_finde({"88514": [545, 910]})
    assert _dia_de("88514") is None


def test_con_la_regla_nueva_el_sabado_sin_gp_si_trae_las_checadas(monkeypatch):
    """Fin de semana = jornada normal: Site sale del checador y Home de Auxiliares. Por eso se consultan todos los sábados y domingos, hayan marcado GP o no."""
    monkeypatch.setenv("ASISTENCIA_API_FINDE_SIEMPRE", "1")
    fake.S.punches = [(1, "88514", f"{SAB}T09:05:00"), (2, "88514", f"{SAB}T15:10:00")]
    st = sync.run_cycle(CAMP, _dia(12), cli(fake_url()))
    assert st["estado"] == "ok" and fake.S.calls
    fd = store.load_cache(CAMP)["finde"][SAB]
    assert fd["p"]["88514"] == [545, 910]
    assert sync.run_cycle(CAMP, _dia(23, 30), cli(fake_url()))["estado"] == "fuera_de_horario"      # la ventana 7–23 h sigue valiendo
