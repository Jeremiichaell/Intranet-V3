"""Trazabilidad de facturas (Mesa de Facturación, prototipo 18.30)."""
import datetime as dt
import io

import openpyxl
import pytest

from app.facturas import motor

D = dt.datetime(2026, 11, 27, 9, 0)          # viernes 9:00


@pytest.fixture(autouse=True)
def datos(tmp_path, monkeypatch):
    monkeypatch.setattr(motor.astore, "data_dir", lambda: str(tmp_path))


CSV = "Document,Cust_Name,Folio Iscala,currency,PO,Categoria,Vendedor,Zona\nDF-1,FASTENAL,300,USD,45,Sin Acción,HECTOR,DF\nDF-2,GM,301,MXP,46,,ANA,df\nMY-1,MAQUILA,302,USD,47,,LUIS,MY\n,vacía,,,,,,\n"


def reg(slug, doc, est, ag, nombre, ahora, comentarios="Se revisó con el cliente", **kw):
    return motor.registrar(slug, doc, est, ag, nombre, ahora, comentarios, **kw)


def _lote(zona=""):
    filas, av = motor.leer_lote(CSV.encode(), "lote.csv")
    return motor.cargar_lote("ir", filas, "lote.csv", "sup@x.com", zona, D)


def test_lee_csv_con_encabezados_flexibles_y_salta_filas_sin_factura():
    filas, av = motor.leer_lote(CSV.encode(), "lote.csv")
    assert [f["doc"] for f in filas] == ["DF-1", "DF-2", "MY-1"]
    assert filas[1]["zona"] == "DF" and filas[0]["cliente"] == "FASTENAL"
    with pytest.raises(ValueError):
        motor.leer_lote(b"a,b\n1,2\n", "x.csv")


def test_lee_excel_y_busca_la_fila_de_encabezados():
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["Reporte EDX"]); ws.append([]); ws.append(["Documento", "Cliente", "Zona"]); ws.append(["DF-9", "ACME", "DF"])
    b = io.BytesIO(); wb.save(b)
    filas, _ = motor.leer_lote(b.getvalue(), "edx.xlsx")
    assert filas == [{"doc": "DF-9", "cliente": "ACME", "folio": "", "moneda": "", "po": "", "categoria": "", "vendedor": "", "zona": "DF", "estatus": "", "nota": "", "quien": ""}]


def test_el_tracker_de_mesa_de_control_se_lee_completo():
    """Layout de Janet: varias hojas (la primera es un resumen), «Customer» es el número y «Custumer» el nombre, «Comentarios» es el último estatus."""
    wb = openpyxl.Workbook(); r = wb.active; r.title = "Tracker"
    r.append(["Observac", "DUEÑO", "CONCEPTO", 1]); r.append([None, "Mesa control", "Sin Acción", 19])
    ws = wb.create_sheet("OCTUBRE 2026 ")
    ws.append(["Customer", "Custumer", "Document", "currency", "PO", "Folio Iscala ", "Comentarios", "COMENTARIOS MESA DE CONTROL"])
    ws.append(["12115500", "EMBOTELLADORA", "RC 0004589", "USD", "55009", "3000009895", "Sin Acuse de entrega (Logistica)", "llamar al cliente"])
    ws.append(["12113479", "MOSTRADOR", "RC 0004730", "MXP", "70100", "3000010076", "Inmereciedos", None])
    ws.append(["12110030", "GM", "RC 0004822", "USD", "43014", "3000010313", "Pemex raro inventado", None])
    b = io.BytesIO(); wb.save(b)
    filas, avisos = motor.leer_lote(b.getvalue(), "tracker.xlsx")
    assert [f["doc"] for f in filas] == ["RC 0004589", "RC 0004730", "RC 0004822"]
    assert filas[0]["cliente"] == "EMBOTELLADORA" and filas[0]["nota"] == "llamar al cliente"
    assert [f["estatus"] for f in filas] == ["Sin acuse de entrega (Logística)", "Inmerecidos", ""]
    assert any("Pemex raro inventado" in a for a in avisos)
    motor.cargar_lote("ir", filas, "tracker.xlsx", "s", "DF", D, modo="tracker")
    assert motor.estado("ir", "RC 0004589", D)["actual"] == "Sin acuse de entrega (Logística)"
    assert motor.estado("ir", "RC 0004822", D)["actual"] == "Sin acción"


def test_todo_nace_sin_accion_y_el_reloj_corre_desde_la_carga():
    r = _lote()
    assert (r["nuevas"], r["repetidas"], r["sin_zona"]) == (3, 0, 0)
    e = motor.estado("ir", "DF-1", D + dt.timedelta(days=1, hours=5))
    assert e["actual"] == "Sin acción" and not e["cerrada"] and e["lleva"] == "1 d 5 h"
    assert motor.cargar_lote("ir", motor.leer_lote(CSV.encode(), "x.csv")[0], "x.csv", "s", "", D)["repetidas"] == 3     # no duplica ni reinicia el reloj


def test_ciclo_completo_con_reapertura_y_tiempo_corrido_de_fin_de_semana():
    _lote()
    reg("ir", "DF-1", "Sin entrada / por ingresar a portal", "400002", "Mario", dt.datetime(2026, 11, 27, 17, 0), "me contacta", medio="Teams")
    e = reg("ir", "DF-1", "Factura enviada", "400002", "Mario", dt.datetime(2026, 11, 30, 9, 0))        # lunes 9:00: el fin de semana cuenta
    assert e["cerrada"] and e["lleva"] == ""
    h = e["movs"]
    assert [m["est"] for m in h] == ["Sin acción", "Sin entrada / por ingresar a portal", "Factura enviada"]
    assert h[0]["dur"] == "8 h" and h[1]["dur"] == "2 d 16 h"
    e = reg("ir", "DF-1", "Soportes pendientes (evidencia fotográfica, formatos adic)", "400002", "Mario", dt.datetime(2026, 11, 30, 12, 0))
    assert not e["cerrada"] and e["movs"][-1]["reabre"] and e["movs"][2]["dur"] == "3 h"
    e = reg("ir", "DF-1", "Pagado", "400002", "Mario", dt.datetime(2026, 12, 1, 12, 0))
    assert e["cerrada"] and e["total"] == "4 d 3 h"


def test_pendientes_son_las_que_no_estan_cerradas_y_siguen_vivas_dias_despues():
    _lote()
    reg("ir", "DF-2", "Factura enviada Portal", "400002", "Mario", D + dt.timedelta(hours=1))
    p = motor.pendientes("ir", D + dt.timedelta(days=3))
    assert sorted(x["doc"] for x in p) == ["DF-1", "MY-1"] and p[0]["lleva"] == "3 d" and p[0]["sin_tocar"]
    assert [x["doc"] for x in motor.pendientes("ir", D, ["MY"])] == ["MY-1"]
    r = motor.resumen("ir", D)
    assert (r["total"], r["abiertas"], r["cerradas"]) == (3, 2, 1) and r["por_zona"]["DF"]["cerradas"] == 1


def test_factura_que_no_venia_en_el_lote_se_marca_nueva_y_desde_ahi_se_rastrea():
    with pytest.raises(ValueError):
        reg("ir", "ZZ-9", "No envía vendedor", "400002", "Mario", D)                  # no se crea sola: hay que marcarla como nueva
    n = motor.crear_nueva("ir", "ZZ-9", "400002", "Mario", "df", D)
    assert n["fuera_de_lote"] and n["actual"] == "Sin acción" and n["zona"] == "DF" and n["movs"][0]["nueva"]
    with pytest.raises(ValueError):
        motor.crear_nueva("ir", "zz-9", "400002", "Mario", "DF", D)                                  # ya existe (sin importar mayúsculas)
    e = reg("ir", "ZZ-9", "No envía vendedor", "400002", "Mario", D + dt.timedelta(hours=1))
    assert e["actual"] == "No envía vendedor" and e["dueno"] == "Vendedor" and [m["est"] for m in e["movs"]] == ["Sin acción", "No envía vendedor"]
    b, _ = motor.bitacora_xlsx("ir", "IR", D + dt.timedelta(hours=2))
    filas = list(openpyxl.load_workbook(io.BytesIO(b))["Concentrado"].iter_rows(values_only=True))
    assert [dict(zip(filas[0], f))["Estatus actual"] for f in filas[1:]] == ["Sin acción", "No envía vendedor"]     # el alta manual también queda en la bitácora
    with pytest.raises(ValueError):
        reg("ir", "ZZ-9", "Inventada", "1", "x", D)


def test_reparto_por_zona_entre_ejecutivos_y_modulo_por_nombre():
    motor.fijar_config("ir", None, {"df": ["400002", "400003"], "MY": ["400004"]})
    _lote()
    d = motor._cargar("ir")["facturas"]
    assert d["DF-1"]["ag"] == "400002" and d["DF-2"]["ag"] == "400003" and d["MY-1"]["ag"] == "400004"
    assert motor.zonas_de("ir", "400004") == ["MY"]
    assert motor.activo("x", "Ingersoll Rand Mesa de Facturación") and not motor.activo("x", "Conekta")
    assert {c["nombre"] for c in motor.catalogo() if c["cierra"]} == {"Factura enviada", "Factura enviada Portal", "Fac aceptada en proceso de pago", "Fac aceptada en proceso de pago (portal)", "Pagado", "OK", "OK refacturado", "Factura de venta"}


def test_bitacora_excel_trae_concentrado_y_tiempo_por_fase():
    _lote()
    reg("ir", "DF-1", "Sin acuse de entrega (Logística)", "400002", "Mario", D + dt.timedelta(hours=2), "pidió acuse", medio="Correo")
    reg("ir", "DF-1", "Factura enviada", "400002", "Mario", D + dt.timedelta(hours=5))
    b, nombre = motor.bitacora_xlsx("ir", "Ingersoll Rand Mesa", D + dt.timedelta(days=1), ["DF"])
    wb = openpyxl.load_workbook(io.BytesIO(b))
    assert nombre.startswith("Bitacora_Ingersoll_Rand_Mesa_DF")
    c = list(wb["Concentrado"].iter_rows(values_only=True))
    h = list(c[0])
    assert h[0] == "Zona" and "Document" in h and "Fecha Solicitud Revisión" not in h and len(c) == 3
    r1, r2 = dict(zip(h, c[1])), dict(zip(h, c[2]))
    assert r1["Estatus actual"] == "Sin acuse de entrega (Logística)" and r1["Estatus anterior"] == "Sin acción" and r1["Tiempo desde el último movimiento"] == "2 h"
    assert r1["Fecha de ingreso (carga del lote)"] == "27/11/2026 09:00" and r1["Fecha del último movimiento"] == "27/11/2026 09:00" and r2["Fecha del último movimiento"] == "27/11/2026 11:00" and not r2["Reabierta"]
    t = list(wb["Tiempo por fase"].iter_rows(values_only=True))
    h = list(t[0])
    fila = next(r for r in t[1:] if r[1] == "DF-1")
    assert fila[h.index("Sin acción")] == "2 h" and fila[h.index("Sin acuse de entrega (Logística)")] == "3 h" and fila[4] == "Sí"


def test_numeros_de_excel_no_se_vuelven_12345_punto_0():
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["Documento", "Cliente", "Folio Iscala"]); ws.append([6509.0, "ACME", 300.0]); ws.append(["RC6510", "ACME", None])
    b = io.BytesIO(); wb.save(b)
    filas, _ = motor.leer_lote(b.getvalue(), "edx.xlsx")
    assert [f["doc"] for f in filas] == ["6509", "RC6510"] and filas[0]["folio"] == "300"


def test_sin_accion_es_solo_de_nacimiento_y_el_catalogo_del_ejecutivo_va_en_orden_alfabetico():
    _lote()
    with pytest.raises(ValueError):
        reg("ir", "DF-1", "Sin acción", "400002", "Mario", D + dt.timedelta(hours=1))
    nombres = [c["nombre"] for c in motor.catalogo(para_elegir=True)]
    assert "Sin acción" not in nombres and set(nombres[:8]) == {"Factura enviada", "Factura enviada Portal", "Fac aceptada en proceso de pago", "Fac aceptada en proceso de pago (portal)", "Pagado", "OK", "OK refacturado", "Factura de venta"} and nombres[:8] == sorted(nombres[:8], key=motor._sin_acentos) and nombres[8:] == sorted(nombres[8:], key=motor._sin_acentos) and nombres[8] == "Asociado"
    assert "Sin acción" in [c["nombre"] for c in motor.catalogo()]


def test_el_comentario_es_obligatorio_y_no_basta_con_numeros_ni_signos():
    _lote()
    for malo in ["", "   ", "123", "...", "12.5 - 7", "x1"]:
        with pytest.raises(ValueError):
            motor.registrar("ir", "DF-1", "Factura enviada", "400002", "Mario", D, malo)
    assert motor.registrar("ir", "DF-1", "Factura enviada", "400002", "Mario", D, "ok, se envía por correo")["cerrada"]
    assert motor.comentario_valido("Se envió") and not motor.comentario_valido("2026-11-30")


def test_produccion_y_pendientes_se_derivan_de_las_facturas():
    from app.produccion import motor as P
    _lote()
    reg("ir", "DF-1", "Factura enviada", "400002", "Mario", D + dt.timedelta(hours=2))            # resuelta
    reg("ir", "DF-2", "Ventas", "400002", "Mario", D + dt.timedelta(hours=3))                       # en otra área: escalada
    st = {p["id"]: p for p in P._estado_datos("ir")["piezas"]}
    assert (st["DF-1"]["est"], st["DF-2"]["est"], st["MY-1"]["est"]) == ("Resuelto", "Escalado", "Pendiente")
    assert st["DF-1"]["ci"] and st["MY-1"]["ci"] is None and P.config("ir")["unidad_s"] == "factura" and P.tiene_datos("ir")
    reg("ir", "DF-1", "Dispute", "400002", "Mario", D + dt.timedelta(hours=4))                      # reabrir la regresa a pendiente
    assert {p["id"]: p["est"] for p in P._estado_datos("ir")["piezas"]}["DF-1"] == "Escalado"
    per = P.periodo("ir", P.config("ir"), None, D.date())
    assert per and per["period"]["produccion"]["recibidos"] == 3


def test_la_zona_que_elige_el_supervisor_al_cargar_manda_sobre_la_del_archivo():
    filas, _ = motor.leer_lote(CSV.encode(), "x.csv")
    motor.cargar_lote("ir", filas, "x.csv", "s", "MI", D)
    assert {f["zona"] for f in motor._cargar("ir")["facturas"].values()} == {"MI"}


def test_la_factura_abierta_se_recuerda_y_se_cierra():
    assert motor.trabajo_de("ir", "400002") is None
    motor.abrir_trabajo("ir", "400002", "DF-1", D)
    assert motor.trabajo_de("ir", "400002") == "DF-1" and motor.trabajo_de("ir", "400003") is None
    motor.cerrar_trabajo("ir", "400002")
    assert motor.trabajo_de("ir", "400002") is None


def test_bitacora_por_mes_el_cierre_de_diciembre_sale_en_diciembre_y_el_tiempo_se_reparte():
    _lote()                                                                                                       # nace el 27-nov 09:00
    reg("ir", "DF-1", "Sin acuse de entrega (Logística)", "400002", "Mario", dt.datetime(2026, 11, 28, 9, 0))
    reg("ir", "DF-1", "Factura enviada", "400002", "Mario", dt.datetime(2026, 12, 2, 9, 0))                  # se cierra en diciembre
    nov, _ = motor.bitacora_xlsx("ir", "IR", dt.datetime(2026, 12, 5), mes="2026-11")
    dic, nombre = motor.bitacora_xlsx("ir", "IR", dt.datetime(2026, 12, 5), mes="2026-12")
    cn = list(openpyxl.load_workbook(io.BytesIO(nov))["Concentrado"].iter_rows(values_only=True))
    cd = list(openpyxl.load_workbook(io.BytesIO(dic))["Concentrado"].iter_rows(values_only=True))
    assert [dict(zip(cn[0], r))["Estatus actual"] for r in cn[1:]] == ["Sin acuse de entrega (Logística)"]
    assert [dict(zip(cd[0], r))["Estatus actual"] for r in cd[1:]] == ["Factura enviada"] and nombre.endswith("2026-12.xlsx")
    tf = list(openpyxl.load_workbook(io.BytesIO(dic))["Tiempo por fase"].iter_rows(values_only=True))
    fila = dict(zip(tf[0], next(r for r in tf[1:] if r[1] == "DF-1")))
    assert fila["Sin acuse de entrega (Logística)"] == "1 d 9 h"                 # 1-dic 00:00 a 2-dic 09:00: solo lo que cayó en diciembre
    assert motor.meses_con_movimientos("ir") == ["2026-12", "2026-11"]


def test_fecha_del_lote_decide_el_mes_pero_el_reloj_cuenta_desde_la_carga_real():
    from app.produccion import motor as P
    filas, _ = motor.leer_lote(CSV.encode(), "x.csv")
    motor.cargar_lote("ir", filas, "x.csv", "s", "", dt.datetime(2026, 12, 1, 9, 0), "2026-11-30")             # se carga el 1-dic un lote del 30-nov
    f = motor._cargar("ir")["facturas"]["DF-1"]
    assert f["carga"].startswith("2026-12-01T09:00") and f["fecha_lote"] == "2026-11-30"
    assert motor.estado("ir", "DF-1", dt.datetime(2026, 12, 1, 11, 0))["lleva"] == "2 h"
    assert {p["id"]: p["ll"] for p in P._estado_datos("ir")["piezas"]}["DF-1"].startswith("2026-11-30")


def test_embudo_por_estatus_con_tiempo_promedio():
    _lote()
    reg("ir", "DF-1", "Ventas", "400002", "Mario", D + dt.timedelta(hours=1))
    e = motor.resumen("ir", D + dt.timedelta(hours=3))["embudo"]
    assert e[0]["est"] == "Sin acción" and e[0]["n"] == 2 and e[0]["prom"] == "3 h"
    assert {x["est"]: (x["n"], x["dueno"], x["prom"]) for x in e}["Ventas"] == (1, "Vendedor", "2 h")


def test_un_ejecutivo_puede_atender_varias_zonas_y_todas_las_bitacoras_salen_en_un_excel_por_zona():
    import zipfile
    motor.fijar_config("ir", None, {"DF": ["400003"], "MI": ["400003"], "MY": ["400004"]})        # Edith atiende DF y MI
    filas, _ = motor.leer_lote(CSV.encode() + b"MI-9,ALFA,,,,,,MI\n", "x.csv")
    motor.cargar_lote("ir", filas, "x.csv", "s", "", D)
    assert motor.zonas_de("ir", "400003") == ["DF", "MI"]
    mias = motor.pendientes("ir", D, motor.zonas_de("ir", "400003"))
    assert sorted(p["zona"] for p in mias) == ["DF", "DF", "MI"] and all(p["ag"] == "400003" for p in mias)
    b, nombre = motor.bitacoras_zip("ir", "IR Mesa", D, mes="2026-11")
    z = zipfile.ZipFile(io.BytesIO(b))
    assert nombre.endswith("2026-11.zip") and sorted(n.split("_")[-2] for n in z.namelist()) == ["DF", "MI", "MY"]


def test_cada_excel_dice_de_que_zona_es():
    _lote()
    reg("ir", "DF-1", "Factura enviada", "400002", "Mario", D + dt.timedelta(hours=1))
    b, nombre = motor.bitacora_xlsx("ir", "Ingersoll Rand Mesa de Facturación", D + dt.timedelta(hours=2), ["DF"], mes="2026-11")
    wb = openpyxl.load_workbook(io.BytesIO(b))
    assert wb.sheetnames == ["Resumen", "Concentrado", "Tiempo por fase", "Consultas"] and "_DF_" in nombre and "Facturacion" in nombre
    r = {}
    for fila in wb["Resumen"].iter_rows(values_only=True):
        if fila and fila[0] and fila[0] not in r:
            r[fila[0]] = fila[1]
    assert r["Zona"] == "DF" and r["Mes"] == "noviembre 2026" and r["Cierres (enviada, enviada portal o pagada)"] == 1
    con = list(wb["Concentrado"].iter_rows(values_only=True))
    assert con[0][0] == "Zona" and {fila[0] for fila in con[1:]} == {"DF"}
    todas, _ = motor.bitacora_xlsx("ir", "IR", D + dt.timedelta(hours=2))
    assert openpyxl.load_workbook(io.BytesIO(todas))["Resumen"]["B2"].value == "DF, MY"


def test_la_plantilla_se_llena_y_se_vuelve_a_cargar():
    b, nombre = motor.plantilla_xlsx("df")
    assert nombre == "Plantilla_facturas_DF.xlsx"
    wb = openpyxl.load_workbook(io.BytesIO(b))
    assert wb.sheetnames == ["Cómo llenarla", "Facturas", "Catálogo de estatus", "Equipo"]
    assert [c.value for c in wb["Facturas"][1]] == motor.PLANTILLA_COLUMNAS
    assert wb["Catálogo de estatus"].max_row == len(motor.CATALOGO) + 1
    ws = wb["Facturas"]
    assert "Quién lo trabajó" in motor.PLANTILLA_COLUMNAS and motor.PLANTILLA_COLUMNAS.index("Quién lo trabajó") == motor.PLANTILLA_COLUMNAS.index("Comentarios") + 1
    ws["B2"], ws["C2"], ws["N2"] = "ACME", "DF-1", "Dispute"
    ws["B3"], ws["C3"] = "BETA", "DF-2"
    out = io.BytesIO(); wb.save(out)
    filas, _ = motor.leer_lote(out.getvalue(), "plantilla.xlsx")
    assert [(f["doc"], f["cliente"], f["estatus"]) for f in filas] == [("DF-1", "ACME", "Dispute"), ("DF-2", "BETA", "")]


def test_lo_ultimo_que_sube_janet_manda_y_se_atribuye_a_quien_lo_trabajo():
    equipo = {"9001": "Mario Pérez", "9002": "Edith Ruiz"}
    h1 = lambda est, q="": ([{"doc": "DF-1", "cliente": "A", "folio": "", "moneda": "", "po": "", "categoria": "", "vendedor": "", "zona": "DF", "estatus": est, "nota": "", "quien": q}])
    motor.cargar_lote("ir", h1("Soportes pendientes (evidencia fotográfica, formatos adic)", "Mario"), "t.xlsx", "s", "DF", D, equipo=equipo, modo="tracker")
    assert motor.estado("ir", "DF-1", D)["actual"].startswith("Soportes pendientes")
    # Mario la deja pendiente de soportes; al otro día Janet sube el tracker y dice que ya se envió
    d2 = D + dt.timedelta(days=1)
    r = motor.cargar_lote("ir", h1("Factura enviada", "Janet"), "t2.xlsx", "s", "DF", d2, equipo=equipo)
    assert (r["nuevas"], r["actualizadas"], r["repetidas"]) == (0, 1, 0)
    e = motor.estado("ir", "DF-1", d2)
    assert e["actual"] == "Factura enviada" and e["cerrada"]
    assert e["movs"][-1]["nombre"] == "Janet Lara Cora" and e["movs"][-1]["auto"] is True
    # Edith la reabre en el tracker siguiente: queda a su nombre, como movimiento suyo
    d3 = d2 + dt.timedelta(days=1)
    motor.cargar_lote("ir", h1("Dispute", "Edith"), "t3.xlsx", "s", "DF", d3, equipo=equipo)
    u = motor.estado("ir", "DF-1", d3)["movs"][-1]
    assert (u["est"], u["ag"], u["nombre"], u["auto"], u["reabre"]) == ("Dispute", "9002", "Edith Ruiz", False, True)
    # el mismo estatus otra vez, o «Sin acción», no mueve nada
    r = motor.cargar_lote("ir", h1("Dispute", "Edith"), "t4.xlsx", "s", "DF", d3, equipo=equipo)
    assert (r["actualizadas"], r["repetidas"]) == (0, 1)
    assert motor.cargar_lote("ir", h1(""), "t5.xlsx", "s", "DF", d3, equipo=equipo)["actualizadas"] == 0


def test_la_carga_diaria_siempre_nace_sin_accion_y_el_tracker_entra_con_su_estatus():
    fila = lambda doc, est: {"doc": doc, "cliente": "A", "folio": "", "moneda": "", "po": "", "categoria": "", "vendedor": "", "zona": "DF", "estatus": est, "nota": "", "quien": ""}
    r = motor.cargar_lote("ir", [fila("DF-1", "Dispute")], "edx.xlsx", "s", "DF", D)                       # diaria (por defecto)
    assert r["modo"] == "diaria" and motor.estado("ir", "DF-1", D)["actual"] == "Sin acción"
    motor.cargar_lote("ir", [fila("DF-2", "Dispute")], "tracker.xlsx", "s", "DF", D, modo="tracker")
    assert motor.estado("ir", "DF-2", D)["actual"] == "Dispute"
    # al día siguiente Janet vuelve a subir la diaria con la factura ya enviada: se toma el último estatus
    d2 = D + dt.timedelta(days=1)
    assert motor.cargar_lote("ir", [fila("DF-1", "Factura enviada")], "edx2.xlsx", "s", "DF", d2)["actualizadas"] == 1
    assert motor.estado("ir", "DF-1", d2)["cerrada"]
