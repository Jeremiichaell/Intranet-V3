"""Parche 18.20: la retroalimentación individual de calidad (formulario Sí/No + minuta) cuenta en el % de calidad igual que la carga masiva."""
import datetime as dt
import json

from app.bitacora import overlay, recalculo, store
from tests.test_bitacora import JEREMY, amb, cliente, periodo  # noqa: F401

EX = ["Bienvenida", "Comprensión Lectora", "Investigación", "Ortografía y Redacción", "Tiempo de respuesta", "Tipificación correcta del Ticket",
      "Documentación", "Escalaciones y Seguimiento", "Conducta Profesional", "Ofrece ayuda adicional"]
MARIA = "Jose Alberto Flores Dueñas"        # 88624, Experts/SMB
JORGE = "Jorge Armando Garcia Mendez"      # 99917, Tech Champs


def _retro(c, emp, fecha, tk, crit, **extra):
    datos = {"tipo": "calidad", "fecha": fecha, "ticket": tk, "crit": crit, "punt": None, "ev": "Jeremy Michel", "origen": "Manual", "coment": "Se habló con el agente", **extra}
    r = c.post("/api/bitacora/retros", json={"tipo": "calidad", "no_empleado": emp, "fecha": fecha, "datos": datos})
    assert r.status_code == 200, r.text
    recalculo.esperar_segundo_plano()
    return r.json()["id"]


def _score(tmp, nombre, clave="2026-10"):
    r = [x for x in periodo(tmp, clave)["calidad"]["ranking"] if x["nombre"] == nombre]
    return (r[0]["score"], r[0].get("evals")) if r else None


def _masivo(c, emp, fecha, tk, fallas=()):
    fila = {"fecha": fecha, "emp": str(emp), "tk": str(tk), "ev": "84356", **{f"c{i}": ("No" if i in fallas else "Sí") for i in range(1, 11)}}
    r = c.post("/api/bitacora/cargas/confirmar", json={"modulo": "calex", "filas": [fila]})
    assert r.status_code == 200, r.text


def test_una_retro_individual_mueve_el_porcentaje_de_calidad(amb):
    c = cliente("Dirección", JEREMY)
    antes = _score(amb, MARIA)                                                          # la bitácora trae 1 evaluación de este agente
    crit = [False] + [True] * 9                                                         # falla Bienvenida (5) -> 95
    _retro(c, 88624, "2026-10-05", 500777, crit)
    despues = _score(amb, MARIA)
    assert despues != antes and despues[1] == antes[1] + 1
    cap = overlay.calidad_de_retros({"88624": {"n": MARIA, "t": "Experts/SMB", "baja": None}}, {})
    assert list(cap.values())[0]["punt"] == 95.0 and list(cap.values())[0]["origen"] == "retro"


def test_retro_individual_y_masivo_pesan_igual(amb):
    c = cliente("Dirección", JEREMY)
    _retro(c, 88624, "2026-10-05", 500801, [False] + [True] * 9)
    individual = _score(amb, MARIA)
    # misma evaluación (mismo agente, día y ticket) cargada después en masivo con el mismo resultado: sigue contando una sola vez
    _masivo(c, 88624, "2026-10-05", 500801, fallas=(1,))
    assert _score(amb, MARIA) == individual


def test_la_captura_mas_reciente_gana_entre_masivo_e_individual(amb):
    c = cliente("Dirección", JEREMY)
    _masivo(c, 88624, "2026-10-05", 500900, fallas=(3,))                               # 80
    base = _score(amb, MARIA)
    _retro(c, 88624, "2026-10-05", 500900, [True] * 10)                                 # después, individual 100: reemplaza al masivo
    assert _score(amb, MARIA)[1] == base[1] and _score(amb, MARIA)[0] > base[0]
    _masivo(c, 88624, "2026-10-05", 500900, fallas=(3,)) if False else None
    claves = overlay.calidad_de_retros({"88624": {"n": MARIA, "t": "Experts/SMB", "baja": None}}, overlay.capa()["calidad"])
    assert len(claves) == 1


def test_editar_una_retro_recalcula_y_anularla_la_quita(amb):
    c = cliente("Dirección", JEREMY)
    antes = _score(amb, MARIA)
    rid = _retro(c, 88624, "2026-10-05", 500777, [True] * 10)
    con = _score(amb, MARIA)
    assert con[1] == antes[1] + 1
    nuevos = {"tipo": "calidad", "fecha": "2026-10-05", "ticket": 500777, "crit": [True, True, False] + [True] * 7, "punt": None, "ev": "Jeremy Michel", "coment": "editada"}
    assert c.put(f"/api/bitacora/retros/{rid}", json={"datos": nuevos}).status_code == 200
    recalculo.esperar_segundo_plano()
    editada = _score(amb, MARIA)
    assert editada[0] < con[0] and editada[1] == con[1]                                 # Investigación pesa 20
    assert c.post(f"/api/bitacora/retros/{rid}/anular").status_code == 200
    recalculo.esperar_segundo_plano()
    assert _score(amb, MARIA) == antes


def test_tech_champs_usa_sus_seis_criterios(amb):
    c = cliente("Dirección", JEREMY)
    _retro(c, 99917, "2026-10-05", 500555, [True, True, True, True, False, True])       # falla Tipificación (15)
    cap = overlay.calidad_de_retros({"99917": {"n": JORGE, "t": "Tech Champs", "baja": None}}, {})
    d = list(cap.values())[0]
    assert d["part"] == "caltc" and d["punt"] == 85.0
    # una retro con criterios que no corresponden al puesto (10 criterios a un Tech Champ) se ignora
    _retro(c, 99917, "2026-10-05", 500556, [True] * 10)
    assert len(overlay.calidad_de_retros({"99917": {"n": JORGE, "t": "Tech Champs", "baja": None}}, {})) == 1


def test_una_retro_de_otro_tipo_o_sin_ticket_no_cuenta(amb):
    c = cliente("Dirección", JEREMY)
    antes = _score(amb, MARIA)
    r = c.post("/api/bitacora/retros", json={"tipo": "calidad", "no_empleado": 88624, "fecha": "2026-10-05", "datos": {"tipo": "tiempos", "coment": "x"}})
    assert r.status_code == 200
    recalculo.esperar_segundo_plano()
    assert _score(amb, MARIA) == antes


def test_meses_cerrados_no_se_mueven_pero_lo_que_ya_contaba_sigue(amb):
    c = cliente("Dirección", JEREMY)
    ag = {"88624": {"n": MARIA, "t": "Experts/SMB", "baja": None}}
    rid = _retro(c, 88624, "2026-10-05", 500777, [True] * 10)                           # mes abierto: cuenta
    assert len(overlay.calidad_de_retros(ag, {})) == 1
    store.cerrar_mes("2026-10", JEREMY)                                                 # se cierra DESPUÉS: lo que ya contaba se conserva
    assert len(overlay.calidad_de_retros(ag, {})) == 1
    # una retro vieja (anterior al arranque de esta función) de un mes ya cerrado no entra
    from sqlalchemy import update
    from app.bitacora import db
    from app.bitacora.models import dash_retro, dash_cierre_mes
    with db.retros_tx() as cx:
        cx.execute(update(dash_retro).where(dash_retro.c.id == rid).values(creado_en=store.cierres()["2026-10"].replace(tzinfo=None) + dt.timedelta(days=1)))   # creada después del cierre
    assert overlay.calidad_de_retros(ag, {}) == {}
    store.reabrir_mes("2026-10", JEREMY)
    assert len(overlay.calidad_de_retros(ag, {})) == 1                                  # reabierto: vuelve a contar


def test_un_fallo_leyendo_retros_no_tumba_el_calculo(amb, monkeypatch):
    def mal(*a, **k):
        raise RuntimeError("falla")
    monkeypatch.setattr(overlay, "calidad_de_retros", mal)
    recalculo.recalcular()
    assert _score(amb, MARIA) is not None


def test_con_la_base_como_fuente_la_retro_individual_tambien_cuenta(amb):
    from app.bitacora import fuente, migrar
    import openpyxl
    c = cliente("Dirección", JEREMY)
    migrar.ejecutar(openpyxl.load_workbook(amb / "bitacora_actual.xlsx", data_only=True), JEREMY, "Jeremy")
    fuente.poner_fuente("base", JEREMY)
    recalculo.recalcular()
    antes = _score(amb, MARIA)
    _retro(c, 88624, "2026-10-05", 500777, [False] + [True] * 9)
    despues = _score(amb, MARIA)
    assert despues != antes and despues[1] == antes[1] + 1
