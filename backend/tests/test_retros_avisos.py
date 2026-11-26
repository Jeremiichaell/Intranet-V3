"""Retros de asistencia: arranque el 2-nov, «x» (quitar y restaurar), resumen diario por correo (a partir de las 48 h) y lista de agentes sin base."""
import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from app.bitacora import retro_avisos, store
from app.notify import mailer
from app.notify import retros as nr
from app.routers import bitacora as rb
from tests.test_bitacora import amb, cliente  # noqa: F401  (fixture y ayudante)

TZ = ZoneInfo("America/Mexico_City")
FALTA = {"key": "F|88624|2026-11-03", "no_empleado": 88624, "nombre": "Jose Alberto Flores Dueñas", "tipo": "faltas", "fecha": "2026-11-03", "texto": "martes 03 de noviembre · 1 falta en el mes"}
RETARDO = {"key": "R|89127|2026-11|2", "no_empleado": 89127, "nombre": "Veronica Marlene Gomez Islas", "tipo": "retardos", "fecha": "2026-11-04", "texto": "2 retardos en noviembre"}


def d(y, m, dia, h=0, mi=0):
    return dt.datetime(y, m, dia, h, mi, tzinfo=TZ)


@pytest.fixture()
def correos(monkeypatch):
    enviados = []
    monkeypatch.setattr(mailer, "notify_recipients", lambda: ["ramses@example.com", "jeremy@example.com"])
    monkeypatch.setattr(mailer, "send", lambda to, subject, text, html=None: (enviados.append({"to": to, "subject": subject, "text": text}) or (True, "prueba")))
    return enviados


# ------------------------------------------------------------------ reglas de fechas
def test_desde_y_plazo(monkeypatch):
    monkeypatch.delenv("RETRO_DESDE", raising=False)
    assert retro_avisos.desde() == "2026-11-02"
    monkeypatch.setenv("RETRO_DESDE", "basura")
    assert retro_avisos.desde() == "2026-11-02"
    assert retro_avisos.nace("faltas", dt.date(2026, 11, 3)) == dt.date(2026, 11, 4)        # la falta nace al día siguiente
    assert retro_avisos.nace("retardos", dt.date(2026, 11, 4)) == dt.date(2026, 11, 4)      # el retardo, el mismo día
    assert retro_avisos.vence("faltas", dt.date(2026, 11, 3)) == d(2026, 11, 6)             # 48 h después de nacer


def test_reportar_ignora_lo_anterior_al_arranque(amb):  # noqa: F811
    viejo = dict(FALTA, key="F|88624|2026-10-20", fecha="2026-10-20")
    items = [dict(viejo, fecha=dt.date(2026, 10, 20)), dict(FALTA, fecha=dt.date(2026, 11, 3))]
    r = retro_avisos.reportar(items, True, ahora=d(2026, 11, 4, 9))
    assert r["vigilados"] == 1 and r["nuevos"] == 1


# ------------------------------------------------------------------ aviso de 48 horas
def _p(item):
    return dict(item, fecha=dt.date.fromisoformat(item["fecha"]))


def test_aviso_pasadas_las_48_horas_y_un_correo_por_dia(amb, correos):  # noqa: F811
    retro_avisos.reportar([_p(FALTA)], True, ahora=d(2026, 11, 4, 9))
    assert retro_avisos.revisar(d(2026, 11, 5, 23, 59), enviar=nr.notificar_resumen) == 0 and not correos      # faltan minutos para las 48 h
    assert retro_avisos.revisar(d(2026, 11, 6, 7), enviar=nr.notificar_resumen) == 1
    assert len(correos) == 1 and correos[0]["to"] == ["ramses@example.com", "jeremy@example.com"]
    assert "pendiente de minuta" in correos[0]["subject"] and "Jose Alberto Flores Dueñas" in correos[0]["text"] and "2 d 7 h sin minuta" in correos[0]["text"]
    for h in (8, 12, 20):                                                                                      # el mismo día no sale otro, por muchas revisiones que haya
        assert retro_avisos.revisar(d(2026, 11, 6, h), enviar=nr.notificar_resumen) == 0
    assert len(correos) == 1
    assert retro_avisos.revisar(d(2026, 11, 7, 7), enviar=nr.notificar_resumen) == 1 and len(correos) == 2      # al día siguiente, si sigue pendiente, otro resumen
    assert retro_avisos.revisar(d(2026, 11, 7, 15), enviar=nr.notificar_resumen) == 0 and len(correos) == 2


def test_un_solo_correo_con_todas_las_retros(amb, correos):  # noqa: F811
    retro_avisos.reportar([_p(FALTA), _p(RETARDO)], True, ahora=d(2026, 11, 4, 9))
    assert retro_avisos.revisar(d(2026, 11, 9, 7), enviar=nr.notificar_resumen) == 2
    assert len(correos) == 1 and "2 retros de asistencia pendientes" in correos[0]["subject"]
    assert "Jose Alberto Flores Dueñas" in correos[0]["text"] and "Veronica Marlene Gomez Islas" in correos[0]["text"]


def test_una_retro_que_desaparece_y_reaparece_no_dispara_otro_correo_el_mismo_dia(amb, correos):  # noqa: F811
    retro_avisos.reportar([_p(FALTA)], True, ahora=d(2026, 11, 4, 9))
    assert retro_avisos.revisar(d(2026, 11, 6, 7), enviar=nr.notificar_resumen) == 1
    retro_avisos.reportar([], True, ahora=d(2026, 11, 6, 9))                                           # otra vista de la cuadrícula no la trae
    retro_avisos.reportar([_p(FALTA)], True, ahora=d(2026, 11, 6, 10))                                 # y vuelve a aparecer
    assert retro_avisos.revisar(d(2026, 11, 6, 11), enviar=nr.notificar_resumen) == 0 and len(correos) == 1


def test_sin_pendientes_vencidos_no_sale_nada(amb, correos):  # noqa: F811
    assert retro_avisos.revisar(d(2026, 11, 9, 7), enviar=nr.notificar_resumen) == 0 and not correos
    retro_avisos.reportar([_p(FALTA)], True, ahora=d(2026, 11, 4, 9))
    retro_avisos.reportar([], True, ahora=d(2026, 11, 5, 9))                                           # ya se atendió
    assert retro_avisos.revisar(d(2026, 11, 9, 7), enviar=nr.notificar_resumen) == 0 and not correos


def test_si_el_correo_falla_se_reintenta(amb, monkeypatch):  # noqa: F811
    monkeypatch.setattr(mailer, "send", lambda *a, **k: (False, "sin conexión"))
    retro_avisos.reportar([_p(FALTA)], True, ahora=d(2026, 11, 4, 9))
    assert retro_avisos.revisar(d(2026, 11, 6, 7), enviar=nr.notificar_resumen) == 0                       # falló: no cuenta como el correo del día
    enviados = []
    monkeypatch.setattr(mailer, "send", lambda to, s, t, h=None: (enviados.append(s) or (True, "ok")))
    assert retro_avisos.revisar(d(2026, 11, 6, 8), enviar=nr.notificar_resumen) == 1 and len(enviados) == 1


def test_no_avisa_si_ya_se_guardo_la_minuta_o_se_corrigio(amb, correos):  # noqa: F811
    retro_avisos.reportar([_p(FALTA), _p(RETARDO)], True, ahora=d(2026, 11, 4, 9))
    store.crear_retro("asistencia", 88624, dt.date(2026, 11, 5), {"clave": FALTA["key"], "cubre": []}, "sup@example.com")    # minuta guardada (el navegador aún no reportó)
    retro_avisos.reportar([_p(RETARDO)], True, ahora=d(2026, 11, 5, 10))                                                       # el retardo sigue; la falta ya no aparece
    assert retro_avisos.revisar(d(2026, 11, 9, 7), enviar=nr.notificar_resumen) == 1
    assert "Retardos" in correos[0]["text"] and "Jose Alberto" not in correos[0]["text"]


def test_reporte_incompleto_no_cierra_nada(amb, correos):  # noqa: F811
    retro_avisos.reportar([_p(FALTA)], True, ahora=d(2026, 11, 4, 9))
    retro_avisos.reportar([], False, ahora=d(2026, 11, 5, 9))                                          # la cuadrícula todavía no cargaba
    assert retro_avisos.revisar(d(2026, 11, 6, 7), enviar=nr.notificar_resumen) == 1
    retro_avisos.reportar([_p(RETARDO)], True, ahora=d(2026, 11, 6, 9))                                  # ahora sí: la falta ya no está
    assert retro_avisos.vencidas(d(2026, 11, 20)) == [v for v in retro_avisos.vencidas(d(2026, 11, 20)) if v["key"] == RETARDO["key"]]


def test_aviso_apagado_o_sin_base(amb, correos, monkeypatch):  # noqa: F811
    retro_avisos.reportar([_p(FALTA)], True, ahora=d(2026, 11, 4, 9))
    monkeypatch.setenv("RETRO_AVISO", "off")
    assert retro_avisos.revisar(d(2026, 11, 9), enviar=nr.notificar_resumen) == 0 and not correos
    monkeypatch.delenv("RETRO_AVISO")
    monkeypatch.delenv("BITACORA_DB_URL")
    assert retro_avisos.revisar(d(2026, 11, 9), enviar=nr.notificar_resumen) == 0


# ------------------------------------------------------------------ endpoints
def test_reporte_desde_el_navegador_y_validaciones(amb):  # noqa: F811
    c = cliente("Supervisor")
    r = c.post("/api/bitacora/retros/pendientes", json={"completo": True, "items": [FALTA, RETARDO]})
    assert r.status_code == 200 and r.json()["vigilados"] == 2
    assert c.post("/api/bitacora/retros/pendientes", json={"completo": True, "items": [dict(FALTA, key="X|1|2")]}).status_code == 422
    assert cliente("Agente").post("/api/bitacora/retros/pendientes", json={"items": []}).status_code in (401, 403)


def test_quitar_como_supervisor_avisa_por_correo(amb, correos):  # noqa: F811
    c = cliente("Supervisor", "rodrigo.contreras@grupocsi.com")
    r = c.post("/api/bitacora/retros/descartar", json={"no_empleado": 88624, "fecha": "2026-11-03", "clave": FALTA["key"], "tipo": "faltas", "nombre": FALTA["nombre"], "texto": FALTA["texto"]})
    assert r.status_code == 200 and r.json()["aviso"] is True
    assert len(correos) == 1 and "quitada por un supervisor" in correos[0]["subject"] and "rodrigo.contreras@grupocsi.com" in correos[0]["text"]
    assert c.post("/api/bitacora/retros/descartar", json={"no_empleado": 88624, "fecha": "2026-11-03", "clave": FALTA["key"], "tipo": "faltas", "nombre": "x"}).status_code == 409


def test_quitar_como_direccion_no_manda_correo(amb, correos):  # noqa: F811
    c = cliente("Dirección", "jeremy.resendiz@grupocsi.com")
    r = c.post("/api/bitacora/retros/descartar", json={"no_empleado": 89127, "fecha": "2026-11-04", "clave": RETARDO["key"], "tipo": "retardos", "nombre": RETARDO["nombre"]})
    assert r.status_code == 200 and r.json()["aviso"] is False and not correos


def test_quitada_no_se_avisa_a_las_48_h_y_se_puede_restaurar(amb, correos, monkeypatch):  # noqa: F811
    monkeypatch.setattr(retro_avisos, "_ahora", lambda a: a or d(2026, 11, 4, 10))          # la revisión que dispara el reporte corre «el 4-nov»
    sup, dire = cliente("Supervisor", "sup@example.com"), cliente("Dirección", "jeremy.resendiz@grupocsi.com")
    sup.post("/api/bitacora/retros/pendientes", json={"completo": True, "items": [FALTA]})
    rid = sup.post("/api/bitacora/retros/descartar", json={"no_empleado": 88624, "fecha": "2026-11-03", "clave": FALTA["key"], "tipo": "faltas", "nombre": FALTA["nombre"]}).json()["id"]
    correos.clear()
    assert retro_avisos.revisar(d(2026, 11, 9, 7), enviar=nr.notificar_resumen) == 0 and not correos       # quitada: no hay aviso de 48 h
    est = dire.get("/api/bitacora/estado").json()
    assert [x["id"] for x in est["retros"]["descartadas"]] == [rid] and est["retro_desde"] == "2026-11-02"
    assert est["retros"]["asistencia"] == []                                                                  # no cuenta como retro guardada
    assert sup.post(f"/api/bitacora/retros/{rid}/restaurar").status_code == 403                               # solo Dirección restaura
    assert dire.post(f"/api/bitacora/retros/{rid}/restaurar").status_code == 200
    assert dire.post(f"/api/bitacora/retros/{rid}/restaurar").status_code == 404
    assert dire.get("/api/bitacora/estado").json()["retros"]["descartadas"] == []
    correos.clear()
    dire.post("/api/bitacora/retros/pendientes", json={"completo": True, "items": [FALTA]})                  # vuelve a la lista y a vigilarse
    assert retro_avisos.revisar(d(2026, 11, 9, 7), enviar=nr.notificar_resumen) == 1 and len(correos) == 1


def test_guardar_una_minuta_de_asistencia_tras_quitar_otra_no_choca(amb):  # noqa: F811
    c = cliente("Supervisor")
    c.post("/api/bitacora/retros/descartar", json={"no_empleado": 88624, "fecha": "2026-11-03", "clave": FALTA["key"], "tipo": "faltas", "nombre": FALTA["nombre"]})
    r = c.post("/api/bitacora/retros", json={"tipo": "asistencia", "no_empleado": 89127, "fecha": "2026-11-05", "datos": {"clave": RETARDO["key"], "cubre": [RETARDO["key"]]}})
    assert r.status_code == 200


# ------------------------------------------------------------------ sin base: Calidad sí encuentra a la gente
def test_sin_base_la_pagina_trae_los_agentes_del_excel(amb, monkeypatch):  # noqa: F811
    monkeypatch.delenv("BITACORA_DB_URL")
    rb._cache_ag.update(mtime=None, lista=[])
    out = rb.para_pagina({"perfil": "Supervisor", "correo": "sup@example.com"})
    assert out["activo"] is False
    nums = {a["emp"]: a for a in out["agentes"]}
    assert nums["88624"]["t"] == "Experts/SMB" and nums["99917"]["t"] == "Tech Champs" and "n" in nums["88624"]
    assert rb.para_pagina({"perfil": "Agente"}) == {"activo": False}


def test_sin_copia_del_excel_no_rompe(tmp_path, monkeypatch):
    monkeypatch.delenv("BITACORA_DB_URL", raising=False)
    monkeypatch.setenv("BITACORA_COPY_PATH", str(tmp_path / "no_existe.xlsx"))
    rb._cache_ag.update(mtime=None, lista=[])
    p = rb.para_pagina({"perfil": "Supervisor"})
    assert p["activo"] is False and p["agentes"] == [] and p["retros_ok"] is True       # sin base ni copia: la página abre, las retros usan su propio almacén
