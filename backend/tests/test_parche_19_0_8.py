"""Parche 19.0.8: «Regresar» en el panel de facturas (agente IR y Janet): sin tipificar, el tiempo queda como consulta."""
import datetime as dt
import io

import openpyxl

from tests.test_campanas import base, crear  # noqa: F401
from tests.test_guardia import entorno  # noqa: F401
from tests.test_parche_19_0_6 import cl, reloj  # noqa: F401


def _prepara(tmp_path, monkeypatch):
    from app.auxiliares import store as ax
    from app.facturas import motor
    from app.operativo import store as ostore
    monkeypatch.setattr(motor.astore, "data_dir", lambda: str(tmp_path))
    t = {"v": dt.datetime(2026, 12, 8, 9, 30)}
    monkeypatch.setattr(ax, "ahora", lambda: t["v"])
    monkeypatch.setattr(ostore, "ahora_local", lambda: t["v"])
    monkeypatch.setattr("app.routers.facturas._ahora", lambda: t["v"])
    monkeypatch.setattr(motor, "es_mesa_ir", lambda n: True)
    assert crear().status_code == 200
    motor.fijar_config("getnetonboarding", True, None)
    f, _ = motor.leer_lote(b"Document,Cust_Name,Zona,Estatus\nF-100,ACME,DF,Legal\nF-200,FORD,MY,Legal\n", "x.csv")
    motor.cargar_lote("getnetonboarding", f, "x.csv", "janet@x.com", "", t["v"], "2026-12-08", {}, "tracker")
    return motor, t


def test_janet_solo_consulta_y_regresa_sin_tipificar(base, tmp_path, monkeypatch):
    motor, t = _prepara(tmp_path, monkeypatch)
    j = cl()
    assert j.post("/api/operativo/facturas/buscar", json={"doc": "F-100"}).json()["encontrada"] is True
    t["v"] = dt.datetime(2026, 12, 8, 9, 42)
    r = j.post("/api/operativo/facturas/regresar")
    assert r.status_code == 200
    a = r.json()["actividades"][0]
    assert (a["tipo"], a["ref"], a["ini"], a["fin"], a["est"]) == ("Operativa", "F-100", "09:30", "09:42", "Consulta")
    assert j.get("/api/operativo/estado").json()["facturas"]["trabajando"] is None
    e = motor.estado("getnetonboarding", "F-100", t["v"])
    assert len(e["movs"]) == 1 and len(e["consultas"]) == 1 and e["consultas"][0]["seg"] == 720      # la factura no recibió una tipificación nueva
    assert j.post("/api/operativo/facturas/regresar").status_code == 200                              # sin nada abierto no pasa nada
    assert len(j.get("/api/operativo/estado").json()["actividades"]) == 1


def test_buscar_otra_factura_deja_la_anterior_como_consulta_y_misma_factura_no_reinicia_el_reloj(base, tmp_path, monkeypatch):
    motor, t = _prepara(tmp_path, monkeypatch)
    j = cl()
    j.post("/api/operativo/facturas/buscar", json={"doc": "F-100"})
    t["v"] = dt.datetime(2026, 12, 8, 9, 35)
    j.post("/api/operativo/facturas/buscar", json={"doc": "F-100"})                                   # volver a buscar la misma: el reloj sigue
    t["v"] = dt.datetime(2026, 12, 8, 9, 40)
    j.post("/api/operativo/facturas/buscar", json={"doc": "F-200"})                                   # cambia de factura: la anterior queda como consulta
    e = motor.estado("getnetonboarding", "F-100", t["v"])
    assert len(e["consultas"]) == 1 and e["consultas"][0]["seg"] == 600


def test_el_agente_regresa_a_en_linea_sin_tipificar_y_la_bitacora_trae_consultas(base, tmp_path, monkeypatch):
    from app.facturas import motor
    motor_, t = _prepara(tmp_path, monkeypatch)
    motor_.abrir_trabajo("getnetonboarding", "300011", "F-100", t["v"], "Mario Pérez Díaz")
    t["v"] = dt.datetime(2026, 12, 8, 9, 38)
    c = motor_.regresar_trabajo("getnetonboarding", "300011", "Mario Pérez Díaz", t["v"])
    assert c["seg"] == 480 and motor_.trabajo_de("getnetonboarding", "300011") is None
    b, _n = motor_.bitacora_xlsx("getnetonboarding", "Getnet", t["v"], None, "", {})
    ws = openpyxl.load_workbook(io.BytesIO(b))["Consultas"]
    fila = [x.value for x in ws[2]]
    assert fila[2:5] == ["Mario Pérez Díaz", "F-100", 8.0]


def test_horario_extemporaneo_de_madrugada_se_programa_y_cuenta_las_horas_nocturnas():
    """Daniel entra de 22:00 a 06:00 del día siguiente: se permite programarlo; solo igual hora de inicio y fin es error."""
    from app.asistencia import extemporaneo
    from app.routers import checadas as ch
    from tests.test_parche_19_0_6 import SUP
    assert extemporaneo.minutos_nocturnos(22 * 60, 6 * 60) == 480 and ch._minutos_nocturnos(22 * 60, 6 * 60) == 480
    assert extemporaneo.minutos_nocturnos(19 * 60, 22 * 60) == 120 and ch._minutos_nocturnos(9 * 60, 18 * 60) == 0
    assert ch._minutos_nocturnos(0, 360) == 360 and ch._minutos_nocturnos(23 * 60, 2 * 60) == 180
    d = cl("jeremy.resendiz@grupocsi.com", "Dirección")
    r = d.post("/api/operativo/programar", json={"correos": [SUP], "desde": "2026-12-09", "tipo": "ext", "ini": "22:00", "fin": "06:00"})
    assert r.status_code == 200 and r.json()["cambios"] == 1
    assert d.post("/api/operativo/programar", json={"correos": [SUP], "desde": "2026-12-09", "tipo": "ext", "ini": "22:00", "fin": "22:00"}).status_code == 422
    assert d.post("/api/operativo/programar", json={"correos": [SUP], "desde": "2026-12-09", "tipo": "horas", "ini": "22:00", "fin": "06:00"}).status_code == 422      # el home por horas sigue dentro del día
    from app.operativo import store
    res = store.resultado({"tipo": "ext", "ini": "22:00", "fin": "06:00"}, [], "2026-12-09", "2026-12-08", "10:00")
    assert res["estado"] == "pendiente" and res["programado"] == 0                                   # no se mide como jornada normal (cruza la medianoche)


def test_quien_acaba_de_checar_hoy_no_pide_foto_aunque_rh_no_haya_evaluado_el_dia():
    """Daniel programa jornada extraordinaria presencial: su checada de hoy está en `hoy` (RH aún no evalúa el día) y cuenta como biométrico."""
    from app.routers import checadas as ch
    cache = {"days": {}, "hoy": {"fecha": "2026-12-09", "p": {"300012": [1311]}}}
    assert ch._bio_del_dia(cache, "300012", "2026-12-09") == (1311, None)
    assert ch._bio_del_dia(cache, "300012", "2026-12-08") is None and ch._bio_del_dia(cache, "300099", "2026-12-09") is None
    cache["hoy"]["p"]["300012"] = [1311, 1320]
    assert ch._bio_del_dia(cache, "300012", "2026-12-09") == (1311, 1320)


def test_jornada_extemporanea_presencial_o_home_se_guarda_y_mide_contra_su_horario():
    """El modo (presencial/home) se guarda; ese día el retardo/asistencia se mide contra el horario programado, no el de plantilla."""
    from app.asistencia import registro
    from app.operativo import store
    from tests.test_parche_19_0_6 import SUP
    d = cl("jeremy.resendiz@grupocsi.com", "Dirección")
    assert d.post("/api/operativo/programar", json={"correos": [SUP], "desde": "2026-12-09", "tipo": "ext", "ini": "22:00", "fin": "06:00", "modo": "home"}).status_code == 200
    assert store.prog_de(SUP, "2026-12-09")["modo"] == "home"
    assert d.post("/api/operativo/programar", json={"correos": [SUP], "desde": "2026-12-09", "tipo": "ext", "ini": "22:00", "fin": "06:00", "modo": "raro"}).status_code == 422
    assert d.post("/api/operativo/programar", json={"correos": [SUP], "desde": "2026-12-09", "tipo": "ext", "ini": "22:00", "fin": "06:00"}).status_code == 200      # sin modo: presencial
    assert store.prog_de(SUP, "2026-12-09")["modo"] == "presencial"
    sc = {"ent": 22 * 60, "cruza": True}
    assert registro.tarde(21 * 60 + 51, sc) is False and registro.tarde(22 * 60 + 11, sc) is False and registro.tarde(22 * 60 + 12, sc) is True
    assert registro.tarde(30, sc) is True                                                      # llegó a las 00:30: es tarde, no 21 h antes
    assert registro.tarde(21 * 60 + 51, {"ent": 9 * 60}) is True                               # con el horario de plantilla (9:00) saldría tarde: por eso el extemporáneo manda


def test_turno_de_madrugada_las_checadas_de_despues_de_medianoche_son_la_salida_del_dia_anterior(monkeypatch):
    """Entra el 8 a las 21:51 y checa a las 00:00 del 9: no es una asistencia del 9 (hoy entra a las 22:00), es la salida del turno del 8."""
    from app.asistencia import registro
    from app.routers import checadas as ch
    monkeypatch.setattr(registro, "horario", lambda camp, num: {"ent": 22 * 60, "sal": 6 * 60, "hist": []})
    cache = {"days": {"900": {"2026-12-08": {"e": 21 * 60 + 51, "s": None, "j": 0, "r": 771, "sa": 0, "x": 0, "i": ["Retardo", "Checada incompleta"]},
                              "2026-12-09": {"e": 0, "s": 6 * 60 + 2, "j": 0, "r": 0, "sa": 0, "x": 0, "i": []}}}}
    r = ch._noches("conekta", cache, {"900": "Agente"})
    assert "2026-12-09" not in r["days"]["900"]                                   # el 9 no cuenta hasta que entre a las 22:00
    d8 = r["days"]["900"]["2026-12-08"]
    assert d8["s"] == 6 * 60 + 2 + 1440 and d8["j"] == 6 * 60 + 2 + 1440 - (21 * 60 + 51) and "Checada incompleta" not in d8["i"]
    assert cache["days"]["900"]["2026-12-09"]["e"] == 0                           # el caché original no se toca
    cache2 = {"days": {"900": {"2026-12-08": {"e": 21 * 60 + 51, "s": None, "j": 0, "r": 0, "sa": 0, "x": 0, "i": []}}}, "hoy": {"fecha": "2026-12-09", "p": {"900": [0, 360]}}}
    r2 = ch._noches("conekta", cache2, {"900": "Agente"})
    assert r2["hoy"]["p"]["900"] == [] and r2["days"]["900"]["2026-12-08"]["s"] == 360 + 1440
    monkeypatch.setattr(registro, "horario", lambda camp, num: {"ent": 9 * 60, "sal": 18 * 60, "hist": []})
    assert ch._noches("conekta", cache, {"900": "Agente"}) == cache               # horario normal: no se mueve nada


def test_folios_de_intercos_solo_llevan_las_tipificaciones_de_jan(base, tmp_path, monkeypatch):
    """Intercos: Factura enviada y No envía mesa de control cierran; Pendiente emisión de re-fac/cancelación (Diana/OM) sigue abierta; cualquier otra se rechaza. Las demás facturas no cambian."""
    motor, t = _prepara(tmp_path, monkeypatch)
    d = motor._cargar("getnetonboarding")
    d["facturas"]["F-100"]["proc"] = "Intercos"
    motor._guardar("getnetonboarding", d)
    e = motor.estado("getnetonboarding", "F-100", t["v"])
    assert [o["nombre"] for o in e["opciones"]] == ["Factura enviada", "No envía mesa de control", "Pendiente emisión de re-fac y/o cancelación (Diana/OM)"]
    assert [o["cierra"] for o in e["opciones"]] == [True, True, False]
    assert motor.estado("getnetonboarding", "F-200", t["v"])["opciones"] is None                    # Facturas: catálogo completo
    try:
        motor.registrar("getnetonboarding", "F-100", "Legal", "1", "Mario", t["v"], "no aplica para intercos")
        assert False, "debió rechazar"
    except ValueError as ex:
        assert "Intercos" in str(ex)
    r = motor.registrar("getnetonboarding", "F-100", "Pendiente emisión de re-fac y/o cancelación (Diana/OM)", "1", "Mario", t["v"], "Se canceló la factura")
    assert r["cerrada"] is False
    r = motor.registrar("getnetonboarding", "F-100", "No envía mesa de control", "1", "Mario", t["v"], "Tiene folio Iscala, no se envía")
    assert r["cerrada"] is True and r["movs"][-1]["cierra"] is True
    r = motor.registrar("getnetonboarding", "F-200", "Legal", "1", "Mario", t["v"], "va a legal, sin cambios")
    assert r["cerrada"] is False
    assert motor.registrar("getnetonboarding", "F-100", "Factura enviada", "1", "Mario", t["v"], "ya se envió")["cerrada"] is True


def test_el_repintado_cada_30s_no_pisa_el_estatus_elegido():
    """El panel de facturas se repinta cada 30 s: si el agente ya eligió un estatus, no se le regresa al último guardado."""
    import pathlib
    base = pathlib.Path(__file__).resolve().parents[1] / "app" / "frontend"
    for nombre in ("operativo.html", "auxiliares.html"):
        t = (base / nombre).read_text(encoding="utf-8")
        assert "FAC._tocada=true" in t.replace(" ", "")
        assert "!f._tocada" in t


def test_un_folio_que_ya_estaba_cargado_pasa_a_intercos_al_subir_el_layout_de_intercos(base, tmp_path, monkeypatch):
    """El folio ya existía (cargado antes como Facturas); al subir el Excel de Intercos con ese folio, solo le salen las 3 tipificaciones de Jan."""
    motor, t = _prepara(tmp_path, monkeypatch)
    assert motor.estado("getnetonboarding", "F-100", t["v"])["opciones"] is None
    f, _ = motor.leer_lote(b"Document,Cust_Name,Zona,Estatus\nF-100,ACME,DF,\nF-300,NUEVA,DF,\n", "intercos.csv")
    motor.cargar_lote("getnetonboarding", f, "intercos.csv", "janet@x.com", "", t["v"], "2026-12-09", {}, "tracker", "Intercos")
    for doc in ("F-100", "F-300"):
        e = motor.estado("getnetonboarding", doc, t["v"])
        assert [o["nombre"] for o in e["opciones"]] == ["Factura enviada", "No envía mesa de control", "Pendiente emisión de re-fac y/o cancelación (Diana/OM)"]
        assert e["actual"] in ("Sin acción", "Legal")
    assert motor.estado("getnetonboarding", "F-300", t["v"])["actual"] == "Sin acción"                 # lo que se carga sin estatus nace «Sin acción»
    assert motor.estado("getnetonboarding", "F-200", t["v"])["opciones"] is None                      # un folio que no viene en ese Excel no cambia


def test_complementos_solo_ofrece_sus_cuatro_estatus(base, tmp_path, monkeypatch):
    """19.0.9: Complemento enviado (cierra), Complemento sin ID / entrada, Error en complemento y Error en portal. Todo lo demás se rechaza; sin estatus = Sin acción."""
    motor, t = _prepara(tmp_path, monkeypatch)
    f, _ = motor.leer_lote(b"Numero,Nombre Receptor,Status\nC-1,ACME,\nC-2,ACME,ERROR EN PORTAL\nC-3,ACME,COMPLEMENTO SIN ID / ENTRADA\n", "c.csv", "Complementos")
    motor.cargar_lote("getnetonboarding", f, "c.csv", "janet@x.com", "", t["v"], "2026-12-09", {}, "tracker", "Complementos")
    e = motor.estado("getnetonboarding", "C-1", t["v"])
    assert [o["nombre"] for o in e["opciones"]] == ["Complemento enviado", "Complemento sin ID / entrada", "Error en complemento", "Error en portal"]
    assert [o["cierra"] for o in e["opciones"]] == [True, False, False, False]
    assert e["actual"] == "Sin acción"
    assert motor.estado("getnetonboarding", "C-2", t["v"])["actual"] == "Error en portal" and motor.estado("getnetonboarding", "C-3", t["v"])["actual"] == "Complemento sin ID / entrada"
    for malo in ("Legal", "Factura enviada"):
        try:
            motor.registrar("getnetonboarding", "C-1", malo, "1", "Mario", t["v"], "no es de complementos")
            assert False, "debió rechazar"
        except ValueError as ex:
            assert "Complementos" in str(ex)
    assert motor.registrar("getnetonboarding", "C-1", "Error en complemento", "1", "Mario", t["v"], "Salió con error")["cerrada"] is False
    assert motor.registrar("getnetonboarding", "C-1", "Complemento enviado", "1", "Mario", t["v"], "Ya se envió el complemento")["cerrada"] is True
    assert all(n not in [c["nombre"] for c in motor.catalogo()] for n in motor.COMPLEMENTOS_OPCIONES)      # el catálogo de Facturas no los ofrece
