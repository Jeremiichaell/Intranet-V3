"""Producción y Pendientes de campañas nuevas (prototipo 18.30, Sprint 1)."""
import datetime as dt
import io

import pytest

from app.produccion import motor

HOY = dt.date(2026, 11, 27)


@pytest.fixture(autouse=True)
def datos(tmp_path, monkeypatch):
    monkeypatch.setattr(motor.astore, "data_dir", lambda: str(tmp_path))


def _cfg(**kw):
    er, c = motor.validar_config({"unidad": "facturas", "zonas_modo": "varias", "zonas": "MTY, CDMX", **kw})
    assert not er
    return c


def test_cuestionario_valida_y_deriva_la_unidad():
    c = _cfg()
    assert (c["unidad_p"], c["unidad_s"], c["zonas"]) == ("Facturas", "factura", ["MTY", "CDMX"])
    assert motor.validar_config({"unidad": ""})[0]
    assert motor.validar_config({"unidad": "tarjetas", "zonas_modo": "varias", "zonas": ""})[0]


def test_layout_cambia_con_las_respuestas():
    assert "Hora de llegada" in motor.columnas(_cfg(horas=True))
    sin = motor.columnas(_cfg(horas=False, pendientes=True))
    assert "Hora de llegada" not in sin and "Pendientes al cierre" in sin and "Zona" in sin
    assert motor.columnas(_cfg(horas=True))[:3] == ["No. de Empleado", "Nombre del agente", "Folio de factura"]
    assert "Zona" not in motor.columnas(_cfg(zonas_modo="no", zonas=""))


def test_el_layout_descargado_se_puede_volver_a_subir():
    c = _cfg()
    equipo = {"300002": "Esteban Ibarra"}
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(motor.plantilla_xlsx("Ingersoll Rand", c, equipo)))
    assert wb.sheetnames == ["Instrucciones", "Layout", "Equipo"] and wb["Layout"]["A1"].value == "No. de Empleado" and wb["Layout"]["B1"].value == "Nombre del agente"
    r = motor.leer_xlsx(motor.plantilla_xlsx("Ingersoll Rand", c, equipo), c, equipo)
    assert not r["errores"] and len(r["filas"]) == 2


def test_carga_valida_zona_y_orden_de_fechas():
    from openpyxl import Workbook
    c = _cfg()
    wb = Workbook(); ws = wb.active
    ws.append(motor.columnas(c))
    ws.append(["A1", "2026-11-02", "09:00", "2026-11-02", "08:00", "Resuelto", "MTY", "1"])
    ws.append(["A2", "2026-11-02", "09:00", "", "", "En proceso", "GDL", "1"])
    b = io.BytesIO(); wb.save(b)
    r = motor.leer_xlsx(b.getvalue(), c)
    assert len(r["errores"]) == 2 and not r["filas"]


def test_resumen_pendientes_antiguedad_y_lote_deshacible():
    c = _cfg()
    filas = [{"id": "F1", "ll": "2026-11-20T09:00", "ci": "2026-11-20T11:30", "est": "Resuelto", "zona": "MTY", "ag": "1"},
             {"id": "F2", "ll": "2026-11-10T09:00", "ci": None, "est": "En espera", "zona": "CDMX", "ag": "2"},
             {"id": "F3", "ll": "2026-10-28T09:00", "ci": "2026-10-29T09:00", "est": "Resuelto", "zona": "MTY", "ag": "1"}]
    lote = motor.cargar("ir", filas, "x.xlsx", "j")["lote"]
    r = motor.resumen("ir", c, "2026-11", None, HOY)
    assert r["nivel"] == "piezas" and r["tiles"]["recibidos"] == 2 and r["tiles"]["resueltos"] == 1
    assert r["tiempos"]["promedio_h"] == 2.5
    assert r["pendientes"]["total"] == 1 and r["pendientes"]["fuera_sla"] == 1 and r["pendientes"]["antiguedad"][4]["n"] == 1
    assert motor.resumen("ir", c, "2026-11", "MTY", HOY)["pendientes"]["total"] == 0
    assert motor.deshacer_lote("ir", lote) and not motor.resumen("ir", c, None, None, HOY)["hay_datos"]


def test_nivel_minimo_por_conteo_calcula_el_saldo():
    c = _cfg(horas=False)
    motor.cargar("ir", [{"dia": "2026-11-02", "rec": 40, "res": 36, "pend": None, "zona": "MTY"}, {"dia": "2026-11-03", "rec": 30, "res": 30, "pend": None, "zona": "MTY"}], "x", "j")
    r = motor.resumen("ir", c, "2026-11", None, HOY)
    assert r["nivel"] == "conteo" and r["tiles"]["recibidos"] == 70 and r["pendientes"]["total"] == 4


def test_demo_tiene_estacionalidad_y_horas():
    c = _cfg()
    motor.generar_demo("ir", c, ["1", "2"], HOY, "j")
    r = motor.resumen("ir", c, None, None, HOY)
    assert len(r["meses"]) >= 5 and r["horas_pico"] and r["pendientes"]["total"] > 0


def test_nombre_de_lo_que_manejan_se_limpia_y_corrige():
    for escrito, bueno in [("facturas", "Facturas"), ("  TARJETAS ", "Tarjetas"), ("targetas", "Tarjetas"), ("contra cargos", "Contracargos"), ("voucher", "Vouchers")]:
        assert motor.corregir_unidad(escrito) == bueno or motor.corregir_unidad(escrito) == bueno[:-1], escrito
    assert motor.corregir_unidad("expedientes") == "Expedientes"
    assert motor.corregir_unidad("") == ""


def test_sla_no_es_solo_dias_habiles():
    c = _cfg(sla_unidad="horas", sla_valor=2)
    ll = dt.datetime(2026, 11, 2, 9, 0)
    assert motor.excede_sla(ll, dt.datetime(2026, 11, 2, 11, 30), c) and not motor.excede_sla(ll, dt.datetime(2026, 11, 2, 10, 30), c)
    assert not motor.excede_sla(ll, dt.datetime(2026, 11, 20), _cfg(sla_unidad="semanas", sla_valor=3))
    assert not motor.excede_sla(ll, dt.datetime(2026, 12, 31), _cfg(sla_unidad="ninguno"))
    assert motor.sla_texto(_cfg(sla_unidad="horas", sla_valor=1)) == "1 hora" and motor.validar_config({"unidad": "x", "sla_unidad": "horas", "sla_valor": 999})[0]


def test_capacidad_se_calcula_sola_con_30_dias():
    c = _cfg()
    motor.generar_demo("ir", c, ["1", "2", "3"], HOY, "j")
    r = motor.resumen("ir", c, "2026-11", None, HOY)
    assert r["capacidad"]["listo"] and r["capacidad"]["valor"] > 0 and r["por_agente"][0]["util"] is not None
    pocos = [{"id": "F1", "ll": "2026-11-20T09:00", "ci": "2026-11-20T11:30", "est": "Resuelto", "zona": "MTY", "ag": "1"}]
    motor.cargar("otra", pocos, "x", "j")
    assert motor.resumen("otra", c, None, None, HOY)["capacidad"] == {"listo": False, "dias": 1}


def test_sla_en_minutos():
    c = _cfg(sla_unidad="minutos", sla_valor=30)
    ll = dt.datetime(2026, 11, 2, 9, 0)
    assert motor.excede_sla(ll, dt.datetime(2026, 11, 2, 9, 45), c) and not motor.excede_sla(ll, dt.datetime(2026, 11, 2, 9, 20), c)
    assert motor.sla_texto(c) == "30 minutos" and motor.sla_texto(_cfg(sla_unidad="minutos", sla_valor=1)) == "1 minuto"
    assert motor.validar_config({"unidad": "x", "sla_unidad": "minutos", "sla_valor": 9999})[0]


def test_zonas_se_acomodan():
    assert _cfg(zonas="cdmx, Mty, puebla, Veracruz Sur")["zonas"] == ["CDMX", "MTY", "PUEBLA", "VERACRUZ SUR"]


def test_cumplimiento_del_sla_viaja_a_kpis_con_su_meta():
    c = _cfg(sla_unidad="horas", sla_valor=4, sla_meta=80)
    assert c["sla_meta"] == 80 and motor.validar_config({"unidad": "x", "sla_meta": 150})[0]
    filas = [{"id": f"F{i}", "ll": "2026-11-10T09:00", "ci": "2026-11-10T11:00" if i < 9 else "2026-11-10T18:00", "est": "Resuelto", "zona": "MTY", "ag": "1"} for i in range(10)]
    motor.cargar("ir", filas, "x", "j")
    k = motor.resumen("ir", c, "2026-11", None, HOY)["kpi_sla"]
    assert (k["valor"], k["meta"], k["cumple"], k["dentro"], k["total"]) == (90, 80, True, 9, 10)
    assert motor.resumen("ir", _cfg(sla_unidad="ninguno"), "2026-11", None, HOY)["kpi_sla"] is None
    assert "no tiene SLA" in motor.resumen("ir", _cfg(sla_unidad="ninguno"), "2026-11", None, HOY)["kpi_sla_motivo"]


def test_el_anillo_del_sla_es_el_conjunto_de_las_zonas():
    c = _cfg(sla_unidad="horas", sla_valor=4, sla_meta=80)
    filas = [{"id": f"M{i}", "ll": "2026-11-10T09:00", "ci": "2026-11-10T10:00", "est": "Resuelto", "zona": "MTY", "ag": "1"} for i in range(8)]
    filas += [{"id": f"C{i}", "ll": "2026-11-10T09:00", "ci": "2026-11-10T10:00" if i < 2 else "2026-11-10T17:00", "est": "Resuelto", "zona": "CDMX", "ag": "2"} for i in range(8)]
    motor.cargar("ir", filas, "x", "j")
    k = motor.resumen("ir", c, "2026-11", None, HOY)["kpi_sla"]
    assert k["valor"] == round(100 * 10 / 16) and k["total"] == 16
    assert {z["zona"]: (z["valor"], z["cumple"]) for z in k["por_zona"]} == {"CDMX": (25, False), "MTY": (100, True)}


def test_kpis_y_pendientes_aparecen_solo_con_datos_cargados():
    from app.routers.campanas import _tiene_kpis, _tiene_pendientes
    assert _tiene_kpis("ir") is False and _tiene_pendientes("ir") is False
    motor.guardar_config("ir", _cfg(sla_unidad="horas", sla_valor=4), "j")
    assert _tiene_kpis("ir") is False and _tiene_pendientes("ir") is False          # configurada, pero sin datos todavía: solo Producción
    lote = motor.cargar("ir", [{"id": "F1", "ll": "2026-11-20T09:00", "ci": None, "est": "En proceso", "zona": "MTY", "ag": "1"}], "x", "j")["lote"]
    assert _tiene_kpis("ir") is True and _tiene_pendientes("ir") is True
    motor.deshacer_lote("ir", lote)
    assert _tiene_kpis("ir") is False and _tiene_pendientes("ir") is False
    motor.guardar_config("ir", _cfg(sla_unidad="ninguno", pendientes=False), "j")
    motor.cargar("ir", [{"id": "F1", "ll": "2026-11-20T09:00", "ci": None, "est": "En proceso", "zona": "MTY", "ag": "1"}], "x", "j")
    assert _tiene_kpis("ir") is False and _tiene_pendientes("ir") is False


def test_layout_con_datos_se_puede_volver_a_subir():
    c = _cfg(sla_unidad="horas", sla_valor=4)
    equipo = {"1": "Ana Soto", "2": "Luis Perez"}
    filas = motor.demo_filas("ir", c, ["1", "2"], HOY)
    r = motor.leer_xlsx(motor.plantilla_con_datos("Ingersoll Rand", c, equipo, filas, tope=50), c, equipo)
    assert not r["errores"] and len(r["filas"]) == 50


def test_la_carga_revisa_estado_y_empleado():
    from openpyxl import Workbook
    c = _cfg()
    wb = Workbook(); ws = wb.active; ws.title = "Layout"
    ws.append(motor.columnas(c))
    ws.append(["999", "", "A1", "2026-11-02", "09:00", "2026-11-02", "10:00", "Resuelto", "MTY"])
    ws.append(["300002", "", "A2", "2026-11-02", "09:00", "", "", "Inventado", "MTY"])
    ws.append(["300002", "", "A3", "2026-11-02", "09:00", "", "", "resuelto", "MTY"])
    ws.append(["300002", "", "A4", "2026-11-02", "09:00", "", "", "en espera", "mty"])
    b = io.BytesIO(); wb.save(b)
    r = motor.leer_xlsx(b.getvalue(), c, {"300002": "Esteban Ibarra"})
    assert len(r["errores"]) == 3 and [x["id"] for x in r["filas"]] == ["A4"] and r["filas"][0]["est"] == "Pendiente" and r["filas"][0]["zona"] == "MTY"


def test_la_coma_separa_zonas_y_la_y_no():
    assert _cfg(zonas="Guadalajara, Tequila")["zonas"] == ["GUADALAJARA", "TEQUILA"]
    assert _cfg(zonas="Guadalajara y Tequila")["zonas"] == ["GUADALAJARA Y TEQUILA"]
    assert _cfg(zonas="MTY / CDMX, puebla; mty")["zonas"] == ["MTY", "CDMX", "PUEBLA"]
    assert _cfg(zonas="Yucatán, Estado de México")["zonas"] == ["YUCATÁN", "ESTADO DE MÉXICO"]


def test_periodo_tiene_la_forma_de_conekta_para_mes_y_dia():
    c = _cfg(sla_unidad="horas", sla_valor=4)
    motor.generar_demo("ir", c, ["1", "2", "3"], HOY, "j")
    out = motor.periodo("ir", c, None, HOY, {"1": "Ana Soto"})
    per = out["period"]
    assert set(per) >= {"produccion", "pendientes", "seguimiento", "tickets_por_dia", "corte", "label"} and per["label"] == "Noviembre de 2026" and per["tipo"] == "mes"
    prod = per["produccion"]
    assert prod["recibidos"] > 0 and prod["agentes"][0]["cap_teorica"] == out["capacidad"]["valor"] and all(t in ("MTY", "CDMX") for t in prod["split"])
    assert any(a["nombre"] == "Ana Soto" for a in prod["agentes"])
    seg = per["seguimiento"]
    assert seg["total"] == per["pendientes"]["total"] and seg["fuera_sla"] <= seg["total"] and seg["por_agente"]
    assert len(per["tickets_por_dia"]) == HOY.day and "2026-10" in out["daily"]["periods"] and out["meses"][-1] == "2026-11"
    dia = out["dias"][-1]
    d = motor.periodo("ir", c, None, HOY, None, "2026-11", dia)
    assert d["period"]["tipo"] == "dia" and d["period"]["produccion"]["recibidos"] < prod["recibidos"] and d["period"]["corte"] == f"2026-11-{dia:02d}"
    assert motor.periodo("vacia", c, None, HOY) is None
    assert motor.periodo("ir", c, None, HOY, None, "2026-10")["period"]["label"] == "Octubre de 2026"


def test_tres_estados_todo_lo_no_resuelto_es_pendiente():
    from openpyxl import Workbook
    c = _cfg()
    wb = Workbook(); ws = wb.active; ws.title = "Layout"
    ws.append(motor.columnas(c))
    for i, est in enumerate(["Abierto", "En proceso", "En espera", "Escalado", "Pendiente"]):
        ws.append(["", "", f"F{i}", "2026-11-02", "09:00", "", "", est, "MTY"])
    ws.append(["", "", "F9", "2026-11-02", "09:00", "2026-11-02", "10:00", "Pendiente", "MTY"])
    b = io.BytesIO(); wb.save(b)
    r = motor.leer_xlsx(b.getvalue(), c)
    assert [x["est"] for x in r["filas"]] == ["Pendiente", "Pendiente", "Pendiente", "Escalado", "Pendiente"] and len(r["errores"]) == 1
    assert motor.ESTADOS == ["Pendiente", "Escalado", "Resuelto"]


def test_procesos_del_cuestionario_layout_y_carga():
    er, c = motor.validar_config({"unidad": "contracargos", "procesos_modo": "si", "procesos": "contracargos, Complementos ,contracargos"})
    assert not er and c["procesos"] == ["Contracargos", "Complementos"]
    assert motor.validar_config({"unidad": "x", "procesos_modo": "si", "procesos": "uno"})[0]
    assert motor.validar_config({"unidad": "x"})[1]["procesos_modo"] == "no"
    c = _cfg(procesos_modo="si", procesos="Entrega express, Entrega VIP")
    cols = motor.columnas(c)
    assert cols[cols.index("Estado") + 1] == "Proceso" and cols[-1] == "Zona"
    from openpyxl import Workbook, load_workbook
    wl = load_workbook(io.BytesIO(motor.plantilla_xlsx("IR", c, {"1": "Ana"})))["Layout"]
    assert any(v.sqref and "Entrega express,Entrega VIP" in (v.formula1 or "") for v in wl.data_validations.dataValidation)
    wb = Workbook(); ws = wb.active; ws.title = "Layout"
    ws.append(cols)
    ws.append(["1", "", "A1", "2026-11-02", "09:00", "", "", "Pendiente", "entrega vip", "MTY"])
    ws.append(["1", "", "A2", "2026-11-02", "09:00", "", "", "Pendiente", "", "MTY"])
    ws.append(["1", "", "A3", "2026-11-02", "09:00", "", "", "Pendiente", "Otro", "MTY"])
    b = io.BytesIO(); wb.save(b)
    r = motor.leer_xlsx(b.getvalue(), c, {"1": "Ana"})
    assert [x["proc"] for x in r["filas"]] == ["Entrega VIP"] and len(r["errores"]) == 2


def test_produccion_por_proceso_un_agente_hace_de_todo():
    c = _cfg(procesos_modo="si", procesos="Contracargos, Complementos", zonas_modo="no", zonas="")
    filas = [{"id": f"C{i}", "ll": "2026-11-10T09:00", "ci": "2026-11-10T11:00", "est": "Resuelto", "zona": "", "ag": "1", "proc": "Contracargos"} for i in range(15)]
    filas += [{"id": f"P{i}", "ll": "2026-11-10T12:00", "ci": None if i < 5 else "2026-11-10T14:00", "est": "Pendiente" if i < 5 else "Resuelto", "zona": "", "ag": "1", "proc": "Complementos"} for i in range(25)]
    motor.cargar("ir", filas, "x", "j")
    out = motor.periodo("ir", c, None, HOY, {"1": "Ana Soto"})
    per = out["period"]
    assert {x["proceso"]: (x["recibidos"], x["resueltos"], x["pendientes"]) for x in per["por_proceso"]} == {"Contracargos": (15, 15, 0), "Complementos": (25, 20, 5)}
    assert per["agente_proceso"]["agentes"][0]["n"] == {"Contracargos": 15, "Complementos": 25}
    assert set(per["produccion"]["split"]) <= {"Complementos", "Contracargos"}
    solo = motor.periodo("ir", c, None, HOY, {"1": "Ana Soto"}, None, None, "Complementos")
    assert solo["period"]["produccion"]["recibidos"] == 25


def test_cada_proceso_tiene_su_sla():
    c = _cfg(procesos_modo="si", procesos="Contracargos, Complementos", zonas_modo="no", zonas="", sla_unidad="dias_habiles", sla_valor=3, sla_meta=80,
             sla_procesos={"Contracargos": {"unidad": "semanas", "valor": 2}, "Complementos": {"unidad": "horas", "valor": 4}})
    assert c["sla_procesos"]["Contracargos"] == {"unidad": "semanas", "valor": 2} and c["hay_sla"] is True
    assert motor.sla_texto(c, "Contracargos") == "2 semanas" and motor.sla_texto(c, "Complementos") == "4 horas"
    assert motor.sla_resumen_texto(c) == "Contracargos: 2 semanas; Complementos: 4 horas"
    ll = dt.datetime(2026, 11, 2, 9, 0)
    fin = dt.datetime(2026, 11, 6, 9, 0)                                              # 4 días después
    assert motor.excede_sla(ll, fin, c, "Complementos") and not motor.excede_sla(ll, fin, c, "Contracargos")
    filas = [{"id": f"C{i}", "ll": "2026-11-02T09:00", "ci": "2026-11-06T09:00", "est": "Resuelto", "zona": "", "ag": "1", "proc": "Contracargos"} for i in range(4)]
    filas += [{"id": f"P{i}", "ll": "2026-11-02T09:00", "ci": "2026-11-02T10:00" if i < 1 else "2026-11-06T09:00", "est": "Resuelto", "zona": "", "ag": "1", "proc": "Complementos"} for i in range(4)]
    motor.cargar("ir", filas, "x", "j")
    k = motor.resumen("ir", c, "2026-11", None, HOY)["kpi_sla"]
    assert (k["dentro"], k["total"], k["valor"]) == (5, 8, 62) and {x["proceso"]: x["valor"] for x in k["por_proceso"]} == {"Contracargos": 100, "Complementos": 25}
    assert k["texto"] == "Contracargos: 2 semanas; Complementos: 4 horas"
    assert motor.validar_config({"unidad": "x", "procesos_modo": "si", "procesos": "A, B", "sla_procesos": {"A": {"unidad": "horas", "valor": 9999}}})[0]


def test_un_proceso_sin_sla_no_cuenta_ni_a_favor_ni_en_contra():
    c = _cfg(procesos_modo="si", procesos="Con SLA, Sin SLA", zonas_modo="no", zonas="", sla_unidad="horas", sla_valor=2,
             sla_procesos={"Con SLA": {"unidad": "horas", "valor": 2}, "Sin SLA": {"unidad": "ninguno", "valor": 0}})
    filas = [{"id": "A", "ll": "2026-11-02T09:00", "ci": "2026-11-02T10:00", "est": "Resuelto", "zona": "", "ag": "1", "proc": "Con SLA"},
             {"id": "B", "ll": "2026-11-02T09:00", "ci": "2026-11-09T10:00", "est": "Resuelto", "zona": "", "ag": "1", "proc": "Sin SLA"}]
    motor.cargar("ir", filas, "x", "j")
    k = motor.resumen("ir", c, "2026-11", None, HOY)["kpi_sla"]
    assert (k["total"], k["valor"]) == (1, 100)


def test_un_folio_que_regresa_de_escalado_queda_con_su_estado_mas_reciente():
    c = _cfg()
    esc = [{"id": "F1", "ll": "2026-11-10T09:00", "ci": None, "est": "Escalado", "zona": "MTY", "ag": "1"},
           {"id": "F2", "ll": "2026-11-10T09:00", "ci": None, "est": "Pendiente", "zona": "MTY", "ag": "1"}]
    motor.cargar("ir", esc, "uno.xlsx", "j")
    nuevo = [{"id": "F1", "ll": "2026-11-10T09:00", "ci": "2026-11-12T10:00", "est": "Resuelto", "zona": "MTY", "ag": "1"},
             {"id": "F3", "ll": "2026-11-11T09:00", "ci": None, "est": "Pendiente", "zona": "MTY", "ag": "1"}]
    r = motor.resumen_carga(nuevo, c, motor.existentes("ir"))
    assert (r["actualizan"], r["de_escalado"], r["nuevos"]) == (1, 1, 1)
    lote = motor.cargar("ir", nuevo, "dos.xlsx", "j")["lote"]
    est = {p["id"]: p["est"] for p in motor._estado_datos("ir")["piezas"]}
    assert est == {"F1": "Resuelto", "F2": "Pendiente", "F3": "Pendiente"}
    assert motor.lotes("ir")[0]["actualizadas"] == 1 and "previos" not in motor.lotes("ir")[0]
    assert motor.deshacer_lote("ir", lote, "j") and not motor.deshacer_lote("ir", lote)      # al deshacer, F1 vuelve a estar escalado y F3 desaparece
    assert motor.lotes("ir")[0]["revertido"] is True and len(motor.lotes("ir")) == 2         # la carga se queda en el historial, marcada como revertida
    est = {p["id"]: p["est"] for p in motor._estado_datos("ir")["piezas"]}
    assert est == {"F1": "Escalado", "F2": "Pendiente"}


def test_pendientes_y_kpis_se_encienden_y_apagan_sin_borrar_datos():
    from app.routers.campanas import _tiene_kpis, _tiene_pendientes
    motor.guardar_config("ir", _cfg(sla_unidad="horas", sla_valor=4), "j")
    motor.cargar("ir", [{"id": "F1", "ll": "2026-11-20T09:00", "ci": None, "est": "Pendiente", "zona": "MTY", "ag": "1"}], "x", "j")
    assert _tiene_kpis("ir") and _tiene_pendientes("ir")
    motor.fijar_modulo("ir", "kpis", False)
    assert not _tiene_kpis("ir") and _tiene_pendientes("ir") and motor.tiene_datos("ir")
    motor.fijar_modulo("ir", "pendientes", False)
    assert not _tiene_pendientes("ir") and motor.tiene_datos("ir")
    motor.fijar_modulo("ir", "kpis", True); motor.fijar_modulo("ir", "pendientes", True)
    assert _tiene_kpis("ir") and _tiene_pendientes("ir")
    assert motor.fijar_modulo("ir", "otro", True) is None and motor.fijar_modulo("vacia", "kpis", True) is None


def test_excel_de_pendientes_solo_trae_pendiente_y_escalado_con_su_sla():
    from openpyxl import load_workbook
    c = _cfg(sla_unidad="horas", sla_valor=4, procesos_modo="si", procesos="Contracargos, Complementos",
             sla_procesos={"Contracargos": {"unidad": "semanas", "valor": 2}, "Complementos": {"unidad": "horas", "valor": 4}})
    filas = [{"id": "R1", "ll": "2026-11-02T09:00", "ci": "2026-11-02T10:00", "est": "Resuelto", "zona": "MTY", "ag": "1", "proc": "Contracargos"},
             {"id": "P1", "ll": "2026-11-02T09:00", "ci": None, "est": "Pendiente", "zona": "MTY", "ag": "1", "proc": "Complementos"},
             {"id": "P2", "ll": "2026-11-02T09:00", "ci": None, "est": "Pendiente", "zona": "CDMX", "ag": "2", "proc": "Contracargos"},
             {"id": "E1", "ll": "2026-11-02T09:00", "ci": None, "est": "Escalado", "zona": "MTY", "ag": "1", "proc": "Complementos"}]
    motor.cargar("ir", filas, "x", "j")
    datos, nombre = motor.pendientes_xlsx("ir", "Ingersoll Rand", c, HOY, {"1": "Ana Soto"}, "2026-11")
    ws = load_workbook(io.BytesIO(datos))["Pendientes"]
    filas_x = [[x.value for x in r] for r in ws.iter_rows(min_row=2)]
    assert [f[0] for f in filas_x] == ["P1", "P2", "E1"] or sorted(f[0] for f in filas_x) == ["E1", "P1", "P2"]
    por_id = {f[0]: f for f in filas_x}
    cols = [x.value for x in ws[1]]
    assert por_id["P1"][cols.index("Fuera de SLA")] == "Sí" and por_id["P2"][cols.index("Fuera de SLA")] == "Sí" and por_id["E1"][cols.index("Fuera de SLA")] == "No"
    assert "R1" not in por_id and por_id["P1"][cols.index("Agente")] == "Ana Soto" and nombre.startswith("Pendientes_Ingersoll_Rand_2026-11-")
    solo = load_workbook(io.BytesIO(motor.pendientes_xlsx("ir", "IR", c, HOY, None, "2026-11", None, "CDMX")[0]))["Pendientes"]
    assert solo.max_row == 2
