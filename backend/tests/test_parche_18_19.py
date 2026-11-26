"""Parche 18.19: la última carga de un folio manda (se puede reabrir un ticket Resuelto) y la migración de la bitácora a la base."""
import datetime as dt

from app.bitacora import validar

HOY = dt.date(2026, 11, 20)
AG = {"84356": {"n": "Ramses Prueba", "t": "Experts/SMB", "baja": None}}
TIP = {validar.norm("Dudas de Facturación"): {"sub": "Dudas de Facturación", "catg": "Facturación", "sla": "72 hrs"},
       validar.norm("Otra"): {"sub": "Otra", "catg": "X", "sla": "72 hrs"}}


def _fila(**kw):
    base = {"_fila": 2, "flle": "2026-11-01", "hlle": "09:00", "fecha": "2026-11-01", "hora": "09:10", "folio": "482001", "emp": "84356", "sub": "Dudas de Facturación",
            "est": "Resuelto", "fcie": "2026-11-02", "hcie": "10:00"}
    base.update(kw)
    return base


def _ctx(previo=None, detalle=None):
    c = validar.Contexto(HOY, AG, TIP, ["2026-09"])
    if previo:
        c.tickets_existentes["482001"] = previo
        c.tickets_detalle["482001"] = detalle
    return c


RES = {"est": "Resuelto", "fcie": "2026-11-02", "hcie": "10:00", "sub": validar.norm("Dudas de Facturación"), "emp": "84356"}


def test_la_misma_carga_de_un_folio_resuelto_sigue_siendo_ya_cargada():
    r = validar.validar_tickets([_fila()], _ctx("res", RES))[0]
    assert r["st"] == "existe"


def test_reabrir_un_resuelto_se_acepta_con_aviso():
    r = validar.validar_tickets([_fila(est="En Espera", fcie="", hcie="")], _ctx("res", RES))[0]
    assert r["st"] == "aviso" and "Reabre" in r["av"][0] and r["datos"]["est"] == "En Espera"


def test_un_cambio_en_un_resuelto_se_acepta_y_dice_que_cambia():
    r = validar.validar_tickets([_fila(fcie="2026-11-03", sub="Otra")], _ctx("res", RES))[0]
    assert r["st"] == "aviso" and "fecha de cierre" in r["av"][0] and "subcategoría" in r["av"][0]


def test_el_ciclo_completo_escalado_cerrado_reabierto():
    esc = {"est": "Escalado", "fcie": None, "hcie": None, "sub": validar.norm("Dudas de Facturación"), "emp": "84356"}
    cierre = validar.validar_tickets([_fila()], _ctx("pend", esc))[0]
    assert cierre["st"] == "ok"                                              # Escalado -> Resuelto
    reabre = validar.validar_tickets([_fila(est="Escalado", fcie="", hcie="")], _ctx("res", RES))[0]
    assert reabre["st"] == "aviso" and reabre["datos"]["est"] == "Escalado"  # Resuelto -> Escalado


def test_un_mes_cerrado_sigue_bloqueando_reabrir():
    r = validar.validar_tickets([_fila(flle="2026-09-05", fecha="2026-09-05", est="En Espera", fcie="", hcie="")], _ctx("res", RES))[0]
    assert r["st"] == "error" and "cerrado" in r["er"][0]


# ================================================================== migración de la bitácora a la base
import json  # noqa: E402
import time  # noqa: E402

import openpyxl  # noqa: E402

from app.bitacora import fuente, migrar, overlay, recalculo, store  # noqa: E402
from app.data import pipeline as P  # noqa: E402
from tests.test_bitacora import JEREMY, amb, cliente, periodo  # noqa: E402,F401


def _jer():
    return cliente("Dirección", JEREMY)


def _periodos(tmp):
    return json.load(open(tmp / "period_data.json", encoding="utf-8"))["periods"]


def _wb(tmp):
    return openpyxl.load_workbook(tmp / "bitacora_actual.xlsx", data_only=True)


def test_extraer_lee_todo_lo_operativo_del_excel(amb):
    e = migrar.extraer(_wb(amb))
    assert len(e["kpis"]) == 7 and len(e["tickets"]) == 2 and len(e["calidad"]) == 1 and len(e["agentes"]) == 4 and len(e["tipifs"]) == 2
    t = e["tickets"]["500002"]
    assert t["est"] == "En Espera" and t["fcie"] is None and t["hora"] == "08:20" and t["emp"] == "89127"
    assert e["calidad"]["calex|2026-10-05|88624|500001"]["c"] == [True] * 10 and e["incidencias_total"] == 0


def test_la_migracion_solo_agrega_y_se_puede_repetir(amb):
    r = migrar.ejecutar(_wb(amb), JEREMY, "Jeremy")
    assert r["conteos"]["kpis"]["a_migrar"] == 7 and r["conteos"]["tickets"]["a_migrar"] == 2 and len(r["lotes"]) == 5
    cap = overlay.capa()
    assert len(cap["kpis"]) == 7 and len(cap["tickets"]) == 2 and len(cap["calidad"]) == 1
    r2 = migrar.ejecutar(_wb(amb), JEREMY, "Jeremy")
    assert r2["lotes"] == [] and r2["conteos"]["kpis"]["a_migrar"] == 0


def test_lo_cargado_desde_el_dash_no_lo_pisa_la_migracion(amb):
    c = _jer()
    fila = {"fecha": "2026-10-05", "emp": "88624", "cal": "50", "cs": "50", "r1": "30", "rf": "15"}
    assert c.post("/api/bitacora/cargas/confirmar", json={"modulo": "kpis", "filas": [fila], "dup": "actualizar"}).status_code == 200
    migrar.ejecutar(_wb(amb), JEREMY, "Jeremy")
    assert overlay.capa()["kpis"]["2026-10-05|88624"]["cal"] == "50" or overlay.capa()["kpis"]["2026-10-05|88624"]["cal"] == 50


def test_con_la_base_como_fuente_salen_los_mismos_numeros_y_el_excel_ya_no_cuenta(amb):
    antes = _periodos(amb)
    migrar.ejecutar(_wb(amb), JEREMY, "Jeremy")
    recalculo.recalcular()
    assert _periodos(amb) == antes                                            # migrar no cambia nada: el Excel sigue siendo la fuente
    fuente.poner_fuente("base", JEREMY)
    recalculo.recalcular()
    assert _periodos(amb) == antes                                            # con la base como fuente, tampoco
    # alguien agrega un ticket en el Excel: con la base como fuente no se ve
    wb = openpyxl.load_workbook(amb / "bitacora_actual.xlsx")
    ws = wb["Tickets Diarios"]
    ws.append([None, dt.datetime(2026, 10, 5), dt.time(8, 0), dt.datetime(2026, 10, 5), dt.time(8, 30), 500003, "Jose Alberto Flores Dueñas", "Experts/SMB",
               "Estatus de cuenta - Seguimiento", "CUENTA", 0, "Resuelto", dt.datetime(2026, 10, 5), dt.time(9, 30), None])
    wb.save(amb / "bitacora_actual.xlsx")
    recalculo.recalcular()
    assert _periodos(amb) == antes
    fuente.poner_fuente("excel", JEREMY)
    recalculo.recalcular()
    assert _periodos(amb) != antes                                            # regresar al Excel lo vuelve a ver


def test_comparar_dice_si_salen_iguales(amb):
    r = migrar.comparar(str(amb / "bitacora_actual.xlsx"))
    assert r["diferentes"] == 0 and r["iguales"] == r["secciones"] > 0


def test_un_folio_repetido_en_el_excel_entra_una_vez_y_se_avisa(amb):
    wb = openpyxl.load_workbook(amb / "bitacora_actual.xlsx")
    ws = wb["Tickets Diarios"]
    ws.append([None, dt.datetime(2026, 10, 5), dt.time(8, 0), dt.datetime(2026, 10, 5), dt.time(8, 20), 500002, "Veronica Marlene Gomez Islas", "Experts/SMB",
               "Panel - Agregar Usuario", "INTEGRACIONES", 0, "Resuelto", dt.datetime(2026, 10, 6), dt.time(9, 0), None])
    ws.append([None, None, None, dt.datetime(2026, 10, 5), None, "abc", "Veronica Marlene Gomez Islas", "Experts/SMB", "x", None, 0, "Resuelto", None, None, None])
    wb.save(amb / "bitacora_actual.xlsx")
    e = migrar.extraer(_wb(amb))
    assert e["repetidos"]["tickets"] == [{"folio": 500002, "filas": [3, 4]}] and e["tickets"]["500002"]["est"] == "Resuelto"
    assert e["incidencias_total"] == 1 and e["incidencias"][0]["motivo"].startswith("Folio")


def test_la_api_de_la_migracion_es_solo_de_jeremy_y_pide_revisar_primero(amb):
    assert cliente("Dirección", "luis.luna@grupocsi.com").get("/api/bitacora/migracion").status_code == 403
    assert cliente().post("/api/bitacora/migracion/ejecutar").status_code == 403
    c = _jer()
    e = c.get("/api/bitacora/migracion").json()
    assert e["fuente"] == "excel" and e["copia"] is True and e["en_base"]["tickets"] == 0
    assert c.post("/api/bitacora/migracion/ejecutar").status_code == 409                 # primero se revisa
    assert c.post("/api/bitacora/migracion/fuente", json={"fuente": "base"}).status_code == 409   # la base está vacía
    assert c.post("/api/bitacora/migracion/revisar").status_code == 202
    for _ in range(200):                                                                  # corre en segundo plano
        if c.get("/api/bitacora/migracion").json()["vista"].get("estado") in ("listo", "fallo"):
            break
        time.sleep(0.1)
    v = c.get("/api/bitacora/migracion").json()["vista"]
    assert v["estado"] == "listo" and v["comparacion"]["diferentes"] == 0 and v["conteos"]["tickets"]["a_migrar"] == 2
    r = c.post("/api/bitacora/migracion/ejecutar")
    assert r.status_code == 200 and r.json()["conteos"]["kpis"]["a_migrar"] == 7
    assert c.post("/api/bitacora/migracion/fuente", json={"fuente": "base"}).json()["fuente"] == "base"
    assert c.get("/api/bitacora/migracion").json()["fuente"] == "base"
    assert c.post("/api/bitacora/migracion/fuente", json={"fuente": "otra"}).status_code == 400
    assert c.post("/api/bitacora/migracion/fuente", json={"fuente": "excel"}).json()["fuente"] == "excel"


def test_la_ultima_carga_de_un_folio_manda_de_punta_a_punta(amb):
    """Escalado -> Resuelto -> Reabierto (En Espera): cada carga toma la última, y deshacer regresa a la anterior."""
    c = _jer()
    fila = {"flle": "2026-10-05", "hlle": "08:00", "fecha": "2026-10-05", "hora": "08:20", "folio": "500002", "emp": "89127", "sub": "Panel - Agregar Usuario"}
    esc = c.post("/api/bitacora/cargas/confirmar", json={"modulo": "tickets", "filas": [dict(fila, est="Escalado")], "dup": "omitir"})
    assert esc.status_code == 200, esc.text
    cerr = c.post("/api/bitacora/cargas/confirmar", json={"modulo": "tickets", "filas": [dict(fila, est="Resuelto", fcie="2026-10-06", hcie="10:00")], "dup": "omitir"})
    assert cerr.status_code == 200, cerr.text
    assert overlay.capa()["tickets"]["500002"]["est"] == "Resuelto"
    mismo = c.post("/api/bitacora/cargas/revisar", json={"modulo": "tickets", "filas": [dict(fila, est="Resuelto", fcie="2026-10-06", hcie="10:00")]}).json()
    assert mismo["filas"][0]["st"] == "existe"                                            # idéntica: ya cargada
    re = c.post("/api/bitacora/cargas/confirmar", json={"modulo": "tickets", "filas": [dict(fila, est="En Espera")], "dup": "omitir"})
    assert re.status_code == 200, re.text
    assert overlay.capa()["tickets"]["500002"]["est"] == "En Espera"                      # reabierto
    assert c.post(f"/api/bitacora/lotes/{re.json()['lote']}/deshacer").status_code == 200
    assert overlay.capa()["tickets"]["500002"]["est"] == "Resuelto"                       # deshacer regresa a la carga anterior


def test_comparar_avisa_cuando_el_excel_trae_renglones_que_la_base_unifica(amb):
    wb = openpyxl.load_workbook(amb / "bitacora_actual.xlsx")
    wb["KPIs Diarios"].append([dt.datetime(2026, 10, 3), "Jose Alberto Flores Dueñas", "Experts/SMB", 10, 10, 10, 10, None])   # mismo agente y día dos veces
    wb.save(amb / "bitacora_actual.xlsx")
    e = migrar.extraer(_wb(amb))
    assert e["repetidos"]["kpis"] == 1
    r = migrar.comparar(str(amb / "bitacora_actual.xlsx"))
    assert r["diferentes"] > 0 and "2026-10" in r["periodos_con_diferencia"] + [d["periodo"] for d in r["diferencias"]]


def test_la_descarga_de_pendientes_usa_lo_cargado_en_el_dash_y_la_base(amb, monkeypatch):
    """Un ticket que se cerró desde el dashboard ya no sale como pendiente aunque la copia del Excel lo traiga abierto."""
    from app.data import pendientes_export as X
    monkeypatch.setenv("BITACORA_COPY_PATH", str(amb / "bitacora_actual.xlsx"))
    corte = dt.date(2026, 10, 5)
    antes = X.pendientes_detalle(None, corte, X.tickets_efectivos(str(amb / "bitacora_actual.xlsx")))
    assert any("500002" in [str(v) for v in f] for f in antes["filas"])
    fila = {"flle": "2026-10-05", "hlle": "08:00", "fecha": "2026-10-05", "hora": "08:20", "folio": "500002", "emp": "89127", "sub": "Panel - Agregar Usuario",
            "est": "Resuelto", "fcie": "2026-10-05", "hcie": "10:00"}
    assert _jer().post("/api/bitacora/cargas/confirmar", json={"modulo": "tickets", "filas": [fila], "dup": "omitir"}).status_code == 200
    despues = X.pendientes_detalle(None, corte, X.tickets_efectivos(str(amb / "bitacora_actual.xlsx")))
    assert not any("500002" in [str(v) for v in f] for f in despues["filas"])
    migrar.ejecutar(_wb(amb), JEREMY, "Jeremy")
    fuente.poner_fuente("base", JEREMY)
    en_base = X.pendientes_detalle(None, corte, X.tickets_efectivos(str(amb / "bitacora_actual.xlsx")))
    assert not any("500002" in [str(v) for v in f] for f in en_base["filas"])


def test_deshacer_la_migracion_se_puede_con_excel_y_no_mientras_la_base_es_la_fuente(amb):
    c = _jer()
    r = migrar.ejecutar(_wb(amb), JEREMY, "Jeremy")
    ids = [l if isinstance(l, int) else l.get("id") for l in r["lotes"]]
    fuente.poner_fuente("base", JEREMY)
    assert all(c.post(f"/api/bitacora/lotes/{i}/deshacer").status_code == 409 for i in ids)
    fuente.poner_fuente("excel", JEREMY)
    assert all(c.post(f"/api/bitacora/lotes/{i}/deshacer").status_code == 200 for i in ids)
    assert overlay.capa()["tickets"] == {} or len(overlay.capa()["tickets"]) == 0
