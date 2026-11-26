"""Parche 18.29: layout nuevo de «Tickets Diarios» (Estatus, ID, Fecha Asignacion, Agente, Fecha inicio, Fecha Primer contacto, Fecha Fin, ...),
tiempos de respuesta de los KPIs tomados de los tickets, cierre futuro que ya no cuenta como pendiente, y el convertidor del Excel."""
import datetime as dt
import os
import sys

import openpyxl
import pytest

from app.bitacora import overlay
from app.data import pipeline as P

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import convertir_tickets_layout as conv  # noqa: E402

D = lambda d, h=0, m=0: dt.datetime(2026, 11, d, h, m)
HEAD_NUEVO = ["Estatus", "ID", "Fecha Asignacion", "Agente", "Fecha inicio", "Fecha Primer contacto", "Fecha Fin", "Hora de asignacion", "Fecha de cierre",
              "Hora de cierre", "Tipificacion", "1er contacto en segundos", "Respuesta final minutos", "Tipo de Agente (auto)", "Categoría (auto)", "SLA Esperado (auto)", "Notas"]


def _fila(est, folio, ag, ini, pc, fin, tip="Activar método de pago", tipo="Experts/SMB"):
    return (est, folio, D(22), ag, ini, pc, fin, None, None, None, tip, None, None, tipo, "CUENTA", 0, None)


def _nuevo(filas):
    return P.normaliza_tickets(HEAD_NUEVO, {h: i for i, h in enumerate(HEAD_NUEVO)}, filas)


def test_layout_nuevo_se_traduce_a_los_nombres_de_siempre():
    h, ix, rows = _nuevo([_fila("Resuelto", 486324, "Gonzalez Lopez Gabriela", D(23, 8, 0), D(23, 8, 15), D(23, 9, 34))])
    r = rows[0]
    assert r[ix["Estatus del Ticket"]] == "Resuelto" and r[ix["Folio de Ticket (Conekta)"]] == 486324
    assert r[ix["Nombre del Agente"]] == "Gonzalez Lopez Gabriela" and r[ix["Subcategoría de Cierre"]] == "Activar método de pago"
    assert r[ix["Fecha de Recepción"]] == D(23) and r[ix["Hora de Recepción"]] == dt.time(8, 0)       # hora de asignación = de «Fecha inicio»
    assert r[ix["Fecha de Cierre"]] == D(23) and r[ix["Hora de Cierre"]] == dt.time(9, 34)             # cierre = de «Fecha Fin»
    assert r[ix["1er contacto en segundos"]] == 900                                                    # el ejemplo del layout: 08:00 -> 08:15
    assert r[ix["Respuesta final minutos"]] == 79                                                      # 08:15 -> 09:34


def test_layout_viejo_pasa_igual():
    head = ["Fecha de Recepción", "Folio de Ticket (Conekta)"]
    h, ix, rows = P.normaliza_tickets(head, {x: i for i, x in enumerate(head)}, [(D(1), 5)])
    assert h == head and rows == [(D(1), 5)]


def test_sin_primer_contacto_los_tiempos_quedan_vacios():
    h, ix, rows = _nuevo([_fila("En Espera", 1, "A B", D(23, 14), None, None)])
    assert rows[0][ix["1er contacto en segundos"]] is None and rows[0][ix["Respuesta final minutos"]] is None
    assert rows[0][ix["Fecha de Cierre"]] is None


def test_fechas_como_texto_se_entienden():
    h, ix, rows = _nuevo([_fila("Resuelto", 1, "A B", "23/11/2026 08:00", "23/11/2026 08:15", "23/11/2026 09:34")])
    assert rows[0][ix["1er contacto en segundos"]] == 900 and rows[0][ix["Respuesta final minutos"]] == 79


def test_cierre_futuro_se_ignora_y_no_cuenta_como_pendiente():
    h, ix, rows = _nuevo([_fila("Resuelto", 2, "A B", D(24, 13, 16), D(24, 13, 17), dt.datetime(2062, 11, 24, 13, 18))])
    assert rows[0][ix["Fecha de Cierre"]] is None and rows[0][ix["Respuesta final minutos"]] is None
    # ticket «Resuelto» sin fecha de cierre = hueco de captura, no pendiente (el «uno de más» de Pendientes)
    assert not P.es_abierto_al_corte(rows[0], ix, dt.date(2026, 11, 25))


def test_sanear_fechas_ignora_cierre_futuro_en_el_layout_viejo():
    head = ["Fecha de Recepción", "Fecha de Cierre", "Estatus del Ticket"]
    ix = {x: i for i, x in enumerate(head)}
    rows = [(D(24), dt.datetime(2062, 11, 24), "Resuelto")]
    P.sanear_fechas(rows, ix, ["Fecha de Recepción", "Fecha de Cierre"], "Tickets Diarios", no_futuras=("Fecha de Cierre",))
    assert rows[0][1] is None and not P.es_abierto_al_corte(rows[0], ix, dt.date(2026, 11, 25))


def _kpis(filas):
    head = ["Fecha", "Nombre del Agente", "Tipo de Agente (auto)", "Calidad (%)", "CSAT (%)", "1ª Respuesta (seg)", "Respuesta Final (min)", "Notas"]
    return head, {h: i for i, h in enumerate(head)}, list(filas)


def test_kpis_toman_los_tiempos_de_los_tickets():
    th, tix, trows = _nuevo([
        _fila("Resuelto", 1, "Ana Uno", D(23, 8, 0), D(23, 8, 15), D(23, 9, 34)),            # 900 s / 79 min
        _fila("Resuelto", 2, "Ana Uno", D(23, 9, 40), D(23, 9, 52), D(23, 10, 5)),           # 720 s / 13 min
        _fila("Resuelto", 3, "Ana Uno", D(23, 11, 0), None, None),                           # sin primer contacto: no cuenta
        _fila("Resuelto", 4, "Beto Dos", D(24, 9, 0), D(24, 9, 1), D(24, 9, 31)),            # 60 s / 30 min: agente-día sin renglón de KPIs
    ])
    kh, kix, krows = _kpis([(D(23), "Ana Uno", "Experts/SMB", 99.0, 98.0, 500, 40, None),
                            (D(25), "Ana Uno", "Experts/SMB", 97.0, 96.0, 300, 20, None)])    # este día no tiene tickets con tiempos: se respeta lo manual
    act, cre = P.integra_tiempos_kpi(kh, kix, krows, tix, trows)
    assert (act, cre) == (1, 1)
    a = krows[0]
    assert a[kix["1ª Respuesta (seg)"]] == 810.0 and a[kix["Respuesta Final (min)"]] == 46.0          # promedios (900+720)/2 y (79+13)/2
    assert a[kix["Calidad (%)"]] == 99.0 and a[kix["CSAT (%)"]] == 98.0                              # Calidad y CSAT no se tocan
    assert krows[1][kix["1ª Respuesta (seg)"]] == 300 and krows[1][kix["Respuesta Final (min)"]] == 20
    nuevo = krows[2]
    assert nuevo[kix["Nombre del Agente"]] == "Beto Dos" and nuevo[kix["Tipo de Agente (auto)"]] == "Experts/SMB"
    assert nuevo[kix["1ª Respuesta (seg)"]] == 60.0 and nuevo[kix["Respuesta Final (min)"]] == 30.0 and nuevo[kix["Calidad (%)"]] is None


def test_kpis_sin_layout_nuevo_no_cambian():
    head = ["Fecha de Recepción", "Nombre del Agente"]
    kh, kix, krows = _kpis([(D(23), "Ana Uno", "Experts/SMB", 99, 98, 500, 40, None)])
    assert P.integra_tiempos_kpi(kh, kix, krows, {x: i for i, x in enumerate(head)}, []) == (0, 0)


def test_overlay_escribe_los_dos_layouts():
    d = {"fecha": "2026-11-23", "hora": "08:00", "folio": 7, "nom": "Ana Uno", "tipo": "Experts/SMB", "sub": "X", "est": "Resuelto",
         "fcie": "2026-11-23", "hcie": "09:34", "fpc": "2026-11-23", "hpc": "08:15", "flle": "2026-11-22"}
    ix = {h: i for i, h in enumerate(HEAD_NUEVO)}
    r = overlay.fila_ticket(HEAD_NUEVO, ix, d)
    assert r[ix["Estatus"]] == "Resuelto" and r[ix["ID"]] == 7 and r[ix["Agente"]] == "Ana Uno" and r[ix["Tipo de Agente (auto)"]] == "Experts/SMB"
    assert r[ix["Fecha inicio"]] == D(23, 8, 0) and r[ix["Fecha Primer contacto"]] == D(23, 8, 15) and r[ix["Fecha Fin"]] == D(23, 9, 34)
    assert r[ix["1er contacto en segundos"]] == 900 and r[ix["Respuesta final minutos"]] == 79.0
    viejo = ["Fecha de Recepción", "Hora de Recepción", "Folio de Ticket (Conekta)", "Nombre del Agente", "Estatus del Ticket"]
    r2 = overlay.fila_ticket(viejo, {h: i for i, h in enumerate(viejo)}, d)
    assert r2 == (D(23), dt.time(8, 0), 7, "Ana Uno", "Resuelto")


def _libro_viejo(path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Tickets Diarios"
    ws.append(["ID de Ticket", "Fecha de Llegada del Ticket", "Hora de Llegada del Ticket", "Fecha de Recepción", "Hora de Recepción", "Folio de Ticket (Conekta)",
               "Nombre del Agente", "Tipo de Agente (auto)", "Subcategoría de Cierre", "Categoría (auto)", "SLA Esperado (auto)", "Estatus del Ticket",
               "Fecha de Cierre", "Hora de Cierre", "Notas"])
    ws.append([None, None, None, D(23), dt.time(8, 0), 486324, "Ana Uno", "Experts/SMB", "Activar método de pago", "CUENTA", 0, "Resuelto", D(23), dt.time(9, 34), None])
    ws.append(["T-9", D(22), dt.time(20, 5), D(23), dt.time(9, 0), 486325, "Ana Uno", "Experts/SMB", "X", "CUENTA", 0, "En Espera", None, None, "nota"])
    wb.create_sheet("Otra").append(["hola"])
    wb.save(path)


def test_convertidor_pasa_el_libro_al_layout_nuevo(tmp_path):
    origen, destino = str(tmp_path / "viejo.xlsx"), str(tmp_path / "nuevo.xlsx")
    _libro_viejo(origen)
    n, _ = conv.convierte(origen, destino)
    assert n == 2
    wb = openpyxl.load_workbook(destino, data_only=True)
    assert wb.sheetnames == ["Tickets Diarios", "Otra"]
    ws = wb["Tickets Diarios"]
    assert [c.value for c in ws[1]] == HEAD_NUEVO
    f2, f3 = [c.value for c in ws[2]], [c.value for c in ws[3]]
    assert f2[0] == "Resuelto" and f2[1] == 486324 and f2[3] == "Ana Uno" and f2[4] == D(23, 8, 0) and f2[6] == D(23, 9, 34)
    assert f2[5] is None and f2[10] == "Activar método de pago"
    assert f3[0] == "En Espera" and f3[6] is None
    assert "ID de Ticket anterior: T-9" in f3[16] and "nota" in f3[16] and "Llegada anterior: 2026-11-22 20:05" in f3[16]     # nada se pierde
    # las fórmulas quedaron escritas y la hoja se lee con el pipeline como siempre
    wf = openpyxl.load_workbook(destino)["Tickets Diarios"]
    assert wf["L2"].value == '=IF(OR(E2="",F2=""),"",ROUND((F2-E2)*86400,0))' and wf["M2"].value.startswith("=IF(OR(F2")
    h, ix, rows = P.load_sheet(openpyxl.load_workbook(destino, data_only=True), "Tickets Diarios")
    assert rows[0][ix["Folio de Ticket (Conekta)"]] == 486324 and rows[0][ix["Fecha de Recepción"]] == D(23) and rows[1][ix["Estatus del Ticket"]] == "En Espera"


def test_convertidor_no_reconvierte(tmp_path):
    origen, destino, otro = str(tmp_path / "viejo.xlsx"), str(tmp_path / "nuevo.xlsx"), str(tmp_path / "otro.xlsx")
    _libro_viejo(origen)
    conv.convierte(origen, destino)
    with pytest.raises(SystemExit):
        conv.convierte(destino, otro)


# ---------------------------------------------------------------- cargas por plantilla (servidor)
from app.bitacora import validar  # noqa: E402


def _ctx():
    ag = {"88624": {"n": "Flores Dueñas Jose Alberto", "t": "Experts/SMB", "baja": None}, "89127": {"n": "Gómez Islas Verónica Marlene", "t": "Experts/SMB", "baja": None}}
    tip = {validar.norm("Activar método de pago"): {"sub": "Activar método de pago", "catg": "MÉTODOS DE PAGOS", "sla": "72 hrs hábiles"}}
    return validar.Contexto(dt.date(2026, 11, 26), ag, tip, [])


def _tk(**kw):
    base = {"_fila": 2, "est": "Resuelto", "folio": "486324", "flle": "2026-11-22", "nom": "Flores Dueñas Jose Alberto", "ini": "2026-11-23 08:00",
            "fpc": "2026-11-23 08:15", "fin": "2026-11-23 09:34", "sub": "Activar método de pago"}
    base.update(kw)
    return base


def test_carga_layout_conekta_valida_y_guarda_primer_contacto():
    r = validar.validar_tickets([_tk()], _ctx())[0]
    assert r["st"] == "ok", r
    d = r["datos"]
    assert d["emp"] == "88624" and d["nom"] == "Flores Dueñas Jose Alberto" and d["folio"] == 486324        # el agente se resuelve por nombre
    assert (d["fecha"], d["hora"]) == ("2026-11-23", "08:00") and (d["fcie"], d["hcie"]) == ("2026-11-23", "09:34")
    assert (d["fpc"], d["hpc"]) == ("2026-11-23", "08:15") and d["flle"] == "2026-11-22" and d["catg"] == "MÉTODOS DE PAGOS"


def test_carga_acepta_fechas_dd_mm_aaaa_y_nombre_en_otro_orden():
    r = validar.validar_tickets([_tk(ini="23/11/2026 08:00", fpc="23/11/2026 08:15", fin="23/11/2026 09:34", nom="Dueñas Flores Jose Alberto")], _ctx())[0]
    assert r["st"] in ("ok", "aviso") and r["datos"]["hora"] == "08:00" and r["datos"]["emp"] == "88624"


def test_carga_sin_asignacion_ni_llegada_no_es_error():
    r = validar.validar_tickets([_tk(flle="")], _ctx())[0]
    assert r["st"] == "ok" and r["datos"]["flle"] is None


def test_carga_agente_que_no_existe():
    r = validar.validar_tickets([_tk(nom="Nadie Existe Aqui")], _ctx())[0]
    assert r["st"] == "error" and any('no está en el catálogo' in m for m in r["er"])


def test_carga_primer_contacto_incoherente():
    antes = validar.validar_tickets([_tk(fpc="2026-11-23 07:59")], _ctx())[0]
    assert antes["st"] == "error" and any("anterior al inicio" in m for m in antes["er"])
    despues = validar.validar_tickets([_tk(fpc="2026-11-23 10:00")], _ctx())[0]
    assert despues["st"] == "error" and any("cierre es anterior al primer contacto" in m for m in despues["er"])
    sin_hora = validar.validar_tickets([_tk(fpc="2026-11-23")], _ctx())[0]
    assert sin_hora["st"] == "error" and any("fecha y hora" in m for m in sin_hora["er"])


def test_carga_resuelto_sin_primer_contacto_avisa_y_en_espera_no():
    r = validar.validar_tickets([_tk(fpc="")], _ctx())[0]
    assert r["st"] == "aviso" and any("Primer contacto" in m for m in r["av"])
    e = validar.validar_tickets([_tk(est="En Espera", fpc="", fin="")], _ctx())[0]
    assert e["st"] == "ok" and e["datos"]["fcie"] is None


def test_carga_mensajes_usan_los_nombres_de_la_plantilla_nueva():
    r = validar.validar_tickets([_tk(ini="", fin="", est="Resuelto")], _ctx())[0]
    assert r["st"] == "error" and any("Fecha inicio" in m for m in r["er"]) and not any("Recepción" in m for m in r["er"])


def test_carga_layout_de_siempre_sigue_igual():
    raw = {"_fila": 2, "flle": "2026-11-22", "hlle": "08:00", "fecha": "2026-11-23", "hora": "08:00", "folio": "486324", "emp": "88624",
           "nom": "", "sub": "Activar método de pago", "est": "Resuelto", "fcie": "2026-11-23", "hcie": "09:34"}
    r = validar.validar_tickets([raw], _ctx())[0]
    assert r["st"] == "ok" and r["datos"]["fpc"] is None


def test_kpis_cargados_sin_tiempos_son_validos():
    ctx = _ctx()
    raw = {"_fila": 2, "fecha": "2026-11-23", "emp": "88624", "nom": "", "cal": "99.5", "cs": "100", "r1": "", "rf": "", "notas": ""}
    r = validar.validar_kpis([raw], ctx)[0]
    assert r["st"] == "ok" and r["datos"]["r1"] is None and r["datos"]["rf"] is None and r["datos"]["cal"] == 99.5


# ---------------------------------------------------------------- vacaciones: fecha de corte del archivo
def _xlsx_vac(total):
    import io
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "INOVITZ"
    ws.append(["NÚMERO DE EMPLEADO", "NOMBRE", "INGRESO/ANIVERSARIO", "ANTIGÜEDAD REAL", "ANTIGÜEDAD", "DIAS ACUMULADOS POR SU ANIVERSARIO", "TOTAL DE DÍAS DISPONIBLES A LA FECHA DE HOY"])
    ws.append([90298, "RIVERA CARVENTE ARLENY", dt.datetime(2024, 8, 1), "x", "y", 14, total])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def test_el_saldo_toma_la_columna_de_dias_disponibles_y_descuenta_desde_el_corte_indicado():
    from app.asistencia import saldos, store
    hoy = saldos.hoy_local()
    ayer = hoy - dt.timedelta(days=1)
    while ayer.weekday() > 4:                                  # un día hábil reciente
        ayer -= dt.timedelta(days=1)
    r = saldos.leer_xlsx(_xlsx_vac(9))
    assert r["emps"]["90298"]["total"] == 9                    # la columna G (total de días disponibles)
    ds = {"agents": [{"num": "90298", "name": "RIVERA CARVENTE ARLENY", "days": {ayer.isoformat(): "V"}}]}
    # el total del archivo es de antes de ayer: ayer se descuenta -> 8
    saldos.importar(_xlsx_vac(9), "v.xlsx", "x@y.com", corte=ayer - dt.timedelta(days=1))
    assert saldos.saldo("conekta", "90298", "RIVERA CARVENTE ARLENY", pendientes=0, ds=ds)["disponibles"] == 8
    # el total del archivo ya incluye ayer (corte = ayer): no se vuelve a descontar -> 9
    saldos.importar(_xlsx_vac(9), "v.xlsx", "x@y.com", corte=ayer)
    assert saldos.saldo("conekta", "90298", "RIVERA CARVENTE ARLENY", pendientes=0, ds=ds)["disponibles"] == 9


# ---------------------------------------------------------------- récord del agente = panel del supervisor
def test_la_asistencia_puesta_a_mano_llega_al_agente_aunque_el_renglon_tenga_otro_nombre():
    from app.asistencia import registro
    cache = {"days": {"88514": {"2026-11-02": {"e": 540, "i": []}, "2026-11-03": {"e": 600, "i": []}}}}          # el martes entró 10:00 (retardo) y el miércoles no checó
    hor = {"ent": 540, "sal": 1080, "hist": []}
    # el supervisor tiene a la persona con menos apellidos y sin número: puso AM el martes y el miércoles
    ds = {"agents": [{"name": "PEREZ LOPEZ ANA", "num": "", "days": {"2026-11-03": "AM", "2026-11-04": "AM"}}]}
    c = registro.codigos("conekta", "88514", "Ana María Pérez López", "2026-11-02", "2026-11-04", hoy=dt.date(2026, 11, 8), ahora_min=17 * 60, cache=cache, ds=ds, hor=hor)
    assert c["2026-11-03"]["c"] == "A" and c["2026-11-04"]["c"] == "A"          # lo del panel manda (antes: R y FI)


def test_dos_renglones_de_la_misma_persona_se_juntan_y_otro_numero_no_se_mezcla():
    from app.asistencia import registro
    ds = {"agents": [{"name": "Ana Maria Perez Lopez", "num": "88514", "days": {"2026-11-03": "FJ"}},
                     {"name": "PEREZ LOPEZ ANA MARIA", "num": "", "days": {"2026-11-04": "V"}},
                     {"name": "Perez Lopez Ana", "num": "99999", "days": {"2026-11-05": "FI"}}]}              # otro número: otra persona
    a = registro._agente_ds(ds, "88514", "Ana María Pérez López")
    assert a["days"] == {"2026-11-03": "FJ", "2026-11-04": "V"}
