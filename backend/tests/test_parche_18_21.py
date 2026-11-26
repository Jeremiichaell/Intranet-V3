"""Parche 18.21: captura administrativa dentro del dash (Facturación con prefactura en Excel, Licencias y Equipo, Otros Costos, Rentabilidad y Contrato)."""
import datetime as dt
import io
import json
import os

import openpyxl
import pytest

from app.bitacora import admin, db, models, overlay, prefactura, recalculo, store
from app.data import pipeline as P
from app.routers import dashboard as dash
from tests.test_bitacora import JEREMY, _libro, cliente, periodo

RAMSES = "ramses.sanchez@grupocsi.com"
LUIS = "luis.perez@grupocsi.com"
D = dt.datetime
TAR = {"Experts Bilingüe": 155, "Experts": 140, "Tech Champs": 140, "Crédito": 115}


# ------------------------------------------------------------------ libro con datos administrativos del Excel
def _con_admin(ruta):
    wb = openpyxl.load_workbook(ruta)
    F = wb["Facturación y Cobranza"]
    F.append([D(2026, 7, 31), "70-11-30", D(2026, 7, 31), "04-48-00", D(2026, 8, 1), "1670", "Hora", "Sí", "Al Corriente", 46262, D(2026, 8, 28), None])
    H = wb["Facturación — Detalle por Hora"]
    for p, t, h in zip(("Experts Bilingüe", "Experts", "Tech Champs", "Crédito"), (155, 140, 140, 0), (184, 1016, 184, 0)):
        H.append([D(2026, 7, 31), "70-11-30", p, t, h, t * h, None])
    wb["Rentabilidad y Contrato"].append([D(2026, 7, 1), 8, 7, 25665.12, 179655.84, 196520, None, "Sí", D(2026, 3, 10), D(2026, 3, 10), 0.18, None])
    L = wb["Licencias y Equipo"]
    for r in (("Licencia Evolution", 6, 6, 0, 804, 0, None), ("Equipos Asignados", 8, 2, -6, 4000, 0, None), ("Equipos Telefónicos", 1, 1, 0, 50, 0, None)):
        L.append([D(2026, 2, 1), r[0], r[1], r[2], r[3], r[4], r[5], r[6], None])
    LA = wb["Licencias por Agente"]
    for i, nm in enumerate(("Jose Alberto Flores Dueñas", "Veronica Marlene Gomez Islas", "Jorge Armando Garcia Mendez")):
        LA.append([D(2026, 2, 3), "Licencia Evolution", nm, "EVO-22%02d" % (31 + i), "Activo", None])
    I = wb["Inventario de Equipo"]
    I.append(["EQ-010", "Laptop", "Lenovo ThinkPad E14", "Jose Alberto Flores Dueñas", D(2025, 8, 14), None, "Activo", None])
    I.append(["EQ-011", "Laptop", "Dell Latitude 3420", "Veronica Marlene Gomez Islas", D(2024, 11, 2), None, "Activo", None])
    I.append(["TEL-001", "Teléfono Celular", "Samsung Galaxy A14", "Jorge Armando Garcia Mendez", D(2026, 4, 12), None, "Activo", None])
    O = wb["Otros Costos"]
    O.append([D(2026, 10, 21), "Software", 1990, "Licencia de grabación"])
    O.append([D(2026, 10, 25), "Uber", 312.5, "Traslado"])
    wb.save(ruta)


@pytest.fixture()
def amb_adm(tmp_path, monkeypatch):
    ruta = tmp_path / "bitacora_actual.xlsx"
    _libro(ruta)
    _con_admin(ruta)
    monkeypatch.setenv("BITACORA_COPY_PATH", str(ruta))
    monkeypatch.setenv("BITACORA_DB_URL", "sqlite:///" + str(tmp_path / "bitacora.db"))
    monkeypatch.setattr(dash, "PERIOD_DATA_PATH", str(tmp_path / "period_data.json"))
    db.reset()
    models.metadata.create_all(db.engine())
    from app.routers import bitacora as rb
    rb._cache.update({"mtime": None, "wb": None})
    P.build_period_data(str(ruta), out_path=str(tmp_path / "period_data.json"))
    yield tmp_path
    db.reset()


def jeremy():
    return cliente("Dirección", JEREMY)


def ramses():
    return cliente("Dirección", RAMSES)


def luis():
    return cliente("Dirección", LUIS)


def ponerla(c, **kw):
    r = c.post("/api/bitacora/admin/facturacion", json=kw)
    assert r.status_code == 200, r.text
    return r.json()


FACT = {"mes": "2026-10", "cc": "70-11-30", "horas": {"Experts Bilingüe": 168, "Experts": 980, "Tech Champs": 176, "Crédito": 0}, "tarifas": TAR,
        "pre": {"fecha": "2026-11-03", "id": "04-48-00", "archivo": "Pre-Factura Octubre 2026.xlsx"}}


# ------------------------------------------------------------------ lector de la prefactura
def _prefactura_xlsx(mes="Octubre 2026", credito_horas=0, tarifa_bil=155):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Pre_Factura Conekta"
    ws["H7"] = f"Factura Correspondiente a {mes}"
    ws["H9"] = "04-48-00"
    for c, t in zip("BCDEFGH", ("Concepto", "Descripción", "Dias Laborables", "Unidad de Medida", "Precio Unitario", "Horas Mensuales/SMS", "Importe Total")):
        ws[f"{c}11"] = t
    filas = [("Customer Support (Conekta Experts)", "OPERADOR TELEFONICO BILINGÜE SITIO.", tarifa_bil, dt.timedelta(hours=168)),
             ("Customer Support (Conekta Experts)", "OPERADOR TELEFONICO ESPAÑOL SITIO.", 140, dt.timedelta(hours=980)),
             ("Conekta / Atención", "CAMPAÑA TECH CHAMPS. SERVICIO DE OPERACIONES", 140, dt.timedelta(hours=176)),
             ("Conekta / Atención", "CAMPAÑA CRÉDITO. SERVICIO DE OPERACIONES", 115, dt.timedelta(hours=credito_horas))]
    for i, (a, b, t, h) in enumerate(filas):
        r = 12 + i
        ws[f"B{r}"], ws[f"C{r}"], ws[f"F{r}"] = a, b, t
        ws[f"G{r}"] = h
        ws[f"G{r}"].number_format = "[h]:mm:ss"
        ws[f"H{r}"] = t * h.total_seconds() / 3600
    sub3 = sum(f[2] * f[3].total_seconds() / 3600 for f in filas[:3])                   # como el archivo real: la suma no incluye Crédito
    ws["H25"], ws["H26"], ws["H27"] = sub3, round(sub3 * 0.16, 2), round(sub3 * 1.16, 2)
    d = wb.create_sheet("Detalle hrs Customer")
    d["A3"], d["B3"] = "Centro de Costos", "04-48-00"
    d["A4"], d["B4"] = "Inicio", D(2026, 10, 1)
    d["A5"], d["B5"] = "Fin", D(2026, 10, 31)
    for fila, h in ((13, 168), (35, 980), (47, 176)):
        d[f"A{fila}"] = "HORAS TOTALES"
        d[f"C{fila}"] = dt.timedelta(hours=h)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def test_lector_lee_mes_id_horas_y_cruza_con_el_detalle():
    r = prefactura.leer(_prefactura_xlsx(), "pre.xlsx")
    assert r["ok"] and r["mes"] == "2026-10" and r["id"] == "04-48-00" and r["cruce"] is True
    assert [(f["perfil"], f["tarifa"], f["horas"]) for f in r["filas"]] == [("Experts Bilingüe", 155, 168), ("Experts", 140, 980), ("Tech Champs", 140, 176), ("Crédito", 115, 0)]
    assert r["subtotal"] == 187880 and r["iva"] == 30060.8 and r["total"] == 217940.8 and r["avisos"] == []
    assert r["inicio"] == "2026-10-01" and r["fin"] == "2026-10-31" and r["centro_detalle"] == "04-48-00"


def test_lector_avisa_si_el_subtotal_del_archivo_deja_fuera_credito():
    r = prefactura.leer(_prefactura_xlsx(credito_horas=10), "pre.xlsx")
    assert r["ok"] and any("no es la suma de todos los renglones" in a["txt"] for a in r["avisos"])


def test_lector_solo_acepta_excel():
    for basura in (b"%PDF-1.4 algo", b"\x89PNG\r\n", b"", b"PK pero no es un excel"):
        r = prefactura.leer(basura, "x")
        assert r["ok"] is False and r["avisos"][0]["nivel"] == "err"


def test_lector_con_la_prefactura_real_si_esta_a_la_mano():
    real = os.environ.get("PREFACTURA_REAL")
    if not real or not os.path.exists(real):
        pytest.skip("sin el archivo real")
    r = prefactura.leer(open(real, "rb").read(), "real.xlsx")
    assert r["ok"] and r["mes"] == "2026-10" and r["id"] == "04-48-00" and [f["horas"] for f in r["filas"]] == [168, 980, 176, 0] and r["cruce"]


def test_la_ruta_lee_la_prefactura_y_avisa_si_la_tarifa_difiere(amb_adm):
    r = jeremy().post("/api/bitacora/admin/prefactura/leer", files={"archivo": ("pre.xlsx", _prefactura_xlsx(tarifa_bil=160), "application/octet-stream")})
    j = r.json()
    assert r.status_code == 200 and j["mes"] == "2026-10"
    assert any("Experts Bilingüe" in a["txt"] and "$160.00" in a["txt"] for a in j["avisos"])
    pdf = jeremy().post("/api/bitacora/admin/prefactura/leer", files={"archivo": ("pre.pdf", b"%PDF-1.4 xx", "application/pdf")}).json()
    assert pdf["ok"] is False


# ------------------------------------------------------------------ permisos
def test_solo_jeremy_y_ramses_capturan_y_luis_solo_ve(amb_adm):
    assert cliente("Supervisor", "sup@example.com").get("/api/bitacora/admin/estado").status_code == 403
    assert luis().get("/api/bitacora/admin/estado").json()["puede_editar"] is False
    assert jeremy().get("/api/bitacora/admin/estado").json()["puede_editar"] is True
    assert ramses().get("/api/bitacora/admin/estado").json()["puede_editar"] is True
    cuerpos = {"/facturacion": FACT, "/otros-costos": {"fecha": "2026-10-02", "concepto": "Uber", "monto": 10}, "/asignaciones": {"renglon": "Licencia Evolution", "nombre": "X", "identificador": "1", "fecha": "2026-10-01"},
               "/licencia": {"renglon": "Licencia Evolution", "contratado": 1, "costo_unitario": 1, "desde": "2026-10-01"},
               "/contrato": {"desde": "2026-10-01", "plantilla": 8, "costo_posicion": 1, "renta_pct": 18, "firmado": False}}
    for quien in (luis(), cliente("Supervisor", "sup@example.com")):
        for ruta, cuerpo in cuerpos.items():
            assert quien.post("/api/bitacora/admin" + ruta, json=cuerpo).status_code == 403, ruta
        assert quien.post("/api/bitacora/admin/prefactura/leer", files={"archivo": ("a.xlsx", b"x")}).status_code == 403
    assert store.lotes(todas=True) == []


def test_quienes_capturan_se_cambia_con_la_variable(amb_adm, monkeypatch):
    monkeypatch.setenv("ADMIN_CAPTURA_QUIENES", LUIS)
    assert luis().get("/api/bitacora/admin/estado").json()["puede_editar"] is True
    assert jeremy().get("/api/bitacora/admin/estado").json()["puede_editar"] is False


def test_un_supervisor_nunca_recibe_las_fichas_administrativas(amb_adm):
    ponerla(jeremy(), **FACT)
    r = cliente("Supervisor", "sup@example.com").get("/api/period-data").json()
    for p in r["periods"].values():
        assert not ({"facturacion", "rentabilidad", "licencias", "otros_costos"} & set(p))


# ------------------------------------------------------------------ facturación y el ciclo con palomitas
def test_prefactura_alimenta_la_ficha_y_calcula_subtotal_iva_total(amb_adm):
    antes = periodo(amb_adm, "2026-10")["facturacion"]
    assert antes["tiene_datos"] is False
    r = ponerla(jeremy(), **FACT)
    assert r["lote"] and r["aviso"] is None
    f = periodo(amb_adm, "2026-10")["facturacion"]
    assert f["tiene_datos"] and f["prefactura_id"] == "04-48-00" and f["prefactura_fecha"] == "2026-11-03" and f["factura_fecha"] is None
    assert [(x["perfil"], x["horas"], x["importe"]) for x in f["detalle_hora"]] == [("Experts Bilingüe", 168, 26040), ("Experts", 980, 137200), ("Tech Champs", 176, 24640), ("Crédito", 0, 0)]
    assert (f["subtotal"], f["iva"], f["total_con_iva"]) == (187880, 30060.8, 217940.8)
    assert f["factura_pagada"] == "No" and f["estado_pago_cliente"] in ("Pendiente de Pago (<2 Meses)", "+2 Meses sin Pagar")


def test_factura_y_pago_completan_el_ciclo_y_alimentan_rentabilidad(amb_adm):
    c = jeremy()
    ponerla(c, **FACT)
    ponerla(c, **FACT, fac={"fecha": "2026-11-05", "id": "1701"})
    f = periodo(amb_adm, "2026-10")["facturacion"]
    assert f["factura_id"] == "1701" and f["factura_pagada"] == "No"
    assert periodo(amb_adm, "2026-10")["rentabilidad"]["pago_cliente"] is None               # sin pago registrado, el pago del cliente queda pendiente
    ponerla(c, **FACT, fac={"fecha": "2026-11-05", "id": "1701"}, pago={"fecha": "2026-11-18", "ref": "46999"})
    p = periodo(amb_adm, "2026-10")
    assert p["facturacion"]["estado_pago_cliente"] == "Al Corriente" and p["facturacion"]["factura_pagada"] == "Sí"
    assert p["facturacion"]["ultima_factura_folio"] == 46999 and p["facturacion"]["ultima_factura_fecha"] == "2026-11-18"
    assert p["rentabilidad"]["pago_cliente"] == 187880                                      # subtotal sin IVA
    ponerla(c, **FACT, fac={"fecha": "2026-11-05", "id": "1701"}, pago={"fecha": "2026-11-18", "monto": 150000.5})
    assert periodo(amb_adm, "2026-10")["rentabilidad"]["pago_cliente"] == 150000.5
    assert periodo(amb_adm, "2026-07")["facturacion"]["factura_id"] == "1670"                # los meses del Excel no se tocan


def test_mas_de_dos_meses_sin_pagar(amb_adm):
    viejo = (admin.hoy() - dt.timedelta(days=75)).isoformat()
    ponerla(jeremy(), **{**FACT, "pre": {"fecha": viejo, "id": "04-48-00"}})
    assert periodo(amb_adm, "2026-10")["facturacion"]["estado_pago_cliente"] == "+2 Meses sin Pagar"


def test_validaciones_de_facturacion(amb_adm):
    c = jeremy()
    def mal(cuerpo, texto=None, codigo=422):
        r = c.post("/api/bitacora/admin/facturacion", json=cuerpo)
        assert r.status_code == codigo, (r.status_code, r.text)
        if texto:
            assert texto in r.text
    mal({**FACT, "horas": {"Experts": 0}}, "al menos las horas")
    mal({**FACT, "horas": {"Otro perfil": 10}}, "Perfil desconocido")
    mal({**FACT, "horas": {"Experts": -5}})
    mal({**FACT, "pre": {"fecha": "2099-01-01", "id": "x"}}, "futura")
    mal({**FACT, "pre": {"fecha": "2026-11-03", "id": "  "}}, "ID de la prefactura")
    mal({**FACT, "fac": {"fecha": "2026-11-01", "id": "1"}}, "anterior a la prefactura")
    mal({**FACT, "pago": {"fecha": "2026-11-18"}}, "después de enviar la factura")
    mal({**FACT, "fac": {"fecha": "2026-11-05", "id": "1"}, "pago": {"fecha": "2026-11-04"}}, "anterior al envío")
    mal({**FACT, "mes": "2026-13"})
    assert store.lotes(todas=True) == []


def test_guardar_tarifas_de_la_campana_y_corregir_una_prefactura(amb_adm):
    c = jeremy()
    assert admin.tarifas()["Experts Bilingüe"] == 155
    ponerla(c, **{**FACT, "tarifas": {**TAR, "Experts Bilingüe": 160}, "guardar_tarifas": True})
    assert admin.tarifas()["Experts Bilingüe"] == 160
    assert c.get("/api/bitacora/admin/estado").json()["tarifas"]["Experts Bilingüe"] == 160
    assert periodo(amb_adm, "2026-10")["facturacion"]["detalle_hora"][0]["importe"] == 26880
    ponerla(c, **{**FACT, "horas": {**FACT["horas"], "Experts": 1000}})                       # corregir: la última captura del mes gana
    assert periodo(amb_adm, "2026-10")["facturacion"]["detalle_hora"][1]["horas"] == 1000


def test_deshacer_aunque_el_mes_este_cerrado(amb_adm):
    c = jeremy()
    store.cerrar_mes("2026-10", JEREMY)
    lote = ponerla(c, **FACT)["lote"]
    assert periodo(amb_adm, "2026-10")["facturacion"]["tiene_datos"]
    assert c.post(f"/api/bitacora/lotes/{lote}/deshacer").status_code == 200
    assert periodo(amb_adm, "2026-10")["facturacion"]["tiene_datos"] is False
    assert luis().post(f"/api/bitacora/lotes/{ponerla(c, **FACT)['lote']}/deshacer").status_code == 403


def test_un_mes_sin_periodo_se_crea_en_blanco(amb_adm):
    ponerla(jeremy(), **{**FACT, "mes": "2026-09", "pre": {"fecha": "2026-10-02", "id": "04-48-00"}})
    p = periodo(amb_adm, "2026-09")
    assert p["facturacion"]["tiene_datos"] and p["kpis"] == {"tiene_datos": False} and p["label"] == "Septiembre de 2026"


# ------------------------------------------------------------------ otros costos
def test_otros_costos_alta_edicion_y_quitar_incluso_los_del_excel(amb_adm):
    c = jeremy()
    est = c.get("/api/bitacora/admin/estado").json()
    xl = {o["concepto"]: o for o in est["otros"]}
    assert xl["Software"]["id"].startswith("x:") and xl["Software"]["origen"] == "excel"
    assert [o["concepto"] for o in periodo(amb_adm, "2026-10")["otros_costos"]] == ["Uber", "Software"]
    r = c.post("/api/bitacora/admin/otros-costos", json={"fecha": "2026-10-28", "concepto": "Papelería", "monto": 450, "notas": "hojas"})
    assert r.status_code == 200
    assert [o["concepto"] for o in periodo(amb_adm, "2026-10")["otros_costos"]] == ["Papelería", "Uber", "Software"]
    r = c.post("/api/bitacora/admin/otros-costos", json={"id": xl["Software"]["id"], "fecha": "2026-10-21", "concepto": "Software", "monto": 2500})
    assert r.status_code == 200
    assert {o["concepto"]: o["monto"] for o in periodo(amb_adm, "2026-10")["otros_costos"]}["Software"] == 2500
    assert len([o for o in periodo(amb_adm, "2026-10")["otros_costos"] if o["concepto"] == "Software"]) == 1     # corregir no duplica
    assert c.post("/api/bitacora/admin/otros-costos", json={"id": xl["Uber"]["id"], "quitar": True}).status_code == 200
    assert [o["concepto"] for o in periodo(amb_adm, "2026-10")["otros_costos"]] == ["Papelería", "Software"]
    assert c.post("/api/bitacora/admin/otros-costos", json={"id": "o-inexistente", "quitar": True}).status_code == 404


def test_otros_costos_validaciones_y_deshacer(amb_adm):
    c = jeremy()
    for cuerpo in ({"fecha": "2026-10-28", "concepto": "", "monto": 5}, {"fecha": "2026-10-28", "concepto": "X", "monto": 0}, {"fecha": "2026-10-28", "concepto": "X"},
                   {"concepto": "X", "monto": 5}, {"fecha": "2099-01-01", "concepto": "X", "monto": 5}):
        assert c.post("/api/bitacora/admin/otros-costos", json=cuerpo).status_code == 422, cuerpo
    lote = c.post("/api/bitacora/admin/otros-costos", json={"fecha": "2026-10-28", "concepto": "Papelería", "monto": 450}).json()["lote"]
    assert len(periodo(amb_adm, "2026-10")["otros_costos"]) == 3
    assert c.post(f"/api/bitacora/lotes/{lote}/deshacer").status_code == 200
    assert len(periodo(amb_adm, "2026-10")["otros_costos"]) == 2


# ------------------------------------------------------------------ licencias y equipo
def _renglon(clave, nombre):
    return [r for r in periodo(amb_adm_ref[0], clave)["licencias"]["renglones"] if r["renglon"] == nombre][0]


amb_adm_ref = [None]


@pytest.fixture(autouse=True)
def _ref(request):
    if "amb_adm" in request.fixturenames:
        amb_adm_ref[0] = request.getfixturevalue("amb_adm")
    yield


def test_asignar_una_licencia_recalcula_excedente_y_costo(amb_adm):
    c = jeremy()
    r0 = _renglon("2026-10", "Licencia Evolution")
    assert (r0["contratado"], r0["asignado"], r0["costo_extra"]) == (6, 6, 0)
    ya = {a["nombre"] for a in r0["agentes"]}
    assert len(ya) == 3                                                                      # el Excel trae 3 con licencia aunque diga asignado 6
    for i in range(4):
        r = c.post("/api/bitacora/admin/asignaciones", json={"renglon": "Licencia Evolution", "nombre": f"Agente Nuevo {i}", "identificador": f"EVO-90{i}", "fecha": "2026-10-04"})
        assert r.status_code == 200, r.text
    r1 = _renglon("2026-10", "Licencia Evolution")
    assert (r1["asignado"], r1["diferencia"], r1["costo_extra"]) == (7, 1, 804)
    assert periodo(amb_adm, "2026-10")["licencias"]["costo_extra_total"] == 804
    assert _renglon("2026-07", "Licencia Evolution")["asignado"] == 3                         # en julio todavía no existían las nuevas: no se reescribe el pasado


def test_baja_con_fecha_y_motivo_saca_de_la_lista_y_queda_en_el_historial(amb_adm):
    c = jeremy()
    est = c.get("/api/bitacora/admin/estado").json()
    ev = [a for a in est["asignaciones"] if a["renglon"] == "Licencia Evolution"]
    assert len(ev) == 3 and all(a["origen"] == "excel" and a["id"].startswith("la:") for a in ev)
    a = ev[0]
    r = c.post("/api/bitacora/admin/asignaciones", json={"id": a["id"], "renglon": "Licencia Evolution", "nombre": a["nombre"], "identificador": a["identificador"], "fecha": a["fecha"],
                                                         "baja_fecha": "2026-10-04", "baja_motivo": "Salió de la campaña"})
    assert r.status_code == 200, r.text
    assert a["nombre"] not in {x["nombre"] for x in _renglon("2026-10", "Licencia Evolution")["agentes"]}
    est = c.get("/api/bitacora/admin/estado").json()
    baja = [x for x in est["asignaciones"] if x["id"] == a["id"]][0]
    assert baja["estado"] == "Baja" and baja["baja_fecha"] == "2026-10-04" and baja["baja_motivo"] == "Salió de la campaña"
    # una baja con motivo vacío o antes del alta no se acepta
    base = {"id": a["id"], "renglon": "Licencia Evolution", "nombre": a["nombre"], "identificador": "x", "fecha": a["fecha"]}
    assert c.post("/api/bitacora/admin/asignaciones", json={**base, "baja_fecha": "2026-10-15", "baja_motivo": ""}).status_code == 422
    assert c.post("/api/bitacora/admin/asignaciones", json={**base, "baja_fecha": "2026-01-01", "baja_motivo": "x"}).status_code == 422


def test_la_baja_no_reescribe_el_pasado(amb_adm):
    c = jeremy()
    a = [x for x in c.get("/api/bitacora/admin/estado").json()["asignaciones"] if x["renglon"] == "Licencia Evolution"][0]
    c.post("/api/bitacora/admin/asignaciones", json={"id": a["id"], "renglon": "Licencia Evolution", "nombre": a["nombre"], "identificador": a["identificador"], "fecha": a["fecha"],
                                                      "baja_fecha": "2026-10-04", "baja_motivo": "Fin de contrato"})
    assert a["nombre"] in {x["nombre"] for x in _renglon("2026-07", "Licencia Evolution")["agentes"]}    # en julio todavía la tenía
    assert a["nombre"] not in {x["nombre"] for x in _renglon("2026-10", "Licencia Evolution")["agentes"]}


def test_equipo_con_modelo_tipo_y_antiguedad(amb_adm):
    c = jeremy()
    antes = periodo(amb_adm, "2026-10")["licencias"]
    assert antes["n_equipos_computo"] == 2 and antes["tipo_equipo_principal"] == "Laptop"
    r = c.post("/api/bitacora/admin/asignaciones", json={"renglon": "Equipos Asignados", "nombre": "Agente Nuevo", "modelo": "HP ProBook 440", "tipo_equipo": "Desktop/PC", "fecha": "2020-01-10"})
    assert r.status_code == 200, r.text
    lic = periodo(amb_adm, "2026-10")["licencias"]
    eq = [x for x in lic["renglones"] if x["renglon"] == "Equipos Asignados"][0]
    assert eq["asignado"] == 3 and {a["modelo"] for a in eq["agentes"]} >= {"HP ProBook 440", "Lenovo ThinkPad E14"}
    assert lic["n_equipos_computo"] == 3
    tel = c.post("/api/bitacora/admin/asignaciones", json={"renglon": "Equipos Asignados", "nombre": "X", "modelo": "iPhone", "tipo_equipo": "Teléfono Celular", "fecha": "2026-10-01"})
    assert tel.status_code == 422                                                              # un celular va en «Equipos Telefónicos»
    assert c.post("/api/bitacora/admin/asignaciones", json={"renglon": "Equipos Asignados", "nombre": "X", "fecha": "2026-10-01"}).status_code == 422     # falta el modelo
    assert c.post("/api/bitacora/admin/asignaciones", json={"renglon": "Licencia Evolution", "nombre": "X", "fecha": "2026-10-01"}).status_code == 422     # falta el identificador
    assert c.post("/api/bitacora/admin/asignaciones", json={"renglon": "Otros Costos", "nombre": "X", "identificador": "1", "fecha": "2026-10-01"}).status_code == 422


def test_contrato_de_un_renglon_rige_desde_su_fecha(amb_adm):
    c = jeremy()
    assert c.post("/api/bitacora/admin/licencia", json={"renglon": "Licencia Evolution", "contratado": 2, "costo_unitario": 900, "desde": "2026-10-01"}).status_code == 200
    r = _renglon("2026-10", "Licencia Evolution")
    assert (r["contratado"], r["costo_unitario"], r["asignado"], r["diferencia"], r["costo_extra"]) == (2, 900, 3, 1, 900)
    r9 = _renglon("2026-07", "Licencia Evolution")
    assert (r9["contratado"], r9["costo_unitario"]) == (6, 804)                                # antes de esa fecha rige el contrato anterior
    assert c.post("/api/bitacora/admin/licencia", json={"renglon": "Licencia Evolution", "contratado": -1, "costo_unitario": 1, "desde": "2026-10-01"}).status_code == 422


def test_sin_captura_de_licencias_la_ficha_queda_como_la_del_excel(amb_adm):
    ponerla(jeremy(), **FACT)                                                                 # solo facturación: licencias intactas
    r = _renglon("2026-10", "Licencia Evolution")
    assert (r["contratado"], r["asignado"]) == (6, 6)


# ------------------------------------------------------------------ rentabilidad y contrato
def test_contrato_rige_desde_su_fecha_y_el_pago_viene_de_finanzas(amb_adm):
    c = jeremy()
    antes = periodo(amb_adm, "2026-10")["rentabilidad"]
    assert antes["costo_posicion"] == 25665.12 and antes["plantilla_contratada"] == 8
    r = c.post("/api/bitacora/admin/contrato", json={"desde": "2026-10-01", "plantilla": 9, "costo_posicion": 26000, "renta_pct": 20, "firmado": True, "fecha_firma": "2026-03-10"})
    assert r.status_code == 200, r.text
    n = periodo(amb_adm, "2026-10")["rentabilidad"]
    assert (n["plantilla_contratada"], n["costo_posicion"], n["renta_asignada_pct"], n["contrato_firmado"]) == (9, 26000, 0.2, True)
    assert periodo(amb_adm, "2026-07")["rentabilidad"]["costo_posicion"] == 25665.12            # los meses anteriores conservan su contrato
    ponerla(c, **FACT, fac={"fecha": "2026-11-05", "id": "1701"}, pago={"fecha": "2026-11-18"})
    assert periodo(amb_adm, "2026-10")["rentabilidad"]["pago_cliente"] == 187880
    assert "pago_cliente" in periodo(amb_adm, "2026-07")["rentabilidad"]
    assert c.post("/api/bitacora/admin/contrato", json={"desde": "2026-10-01", "plantilla": 9, "costo_posicion": 1, "renta_pct": 20, "firmado": True}).status_code == 422   # firmado sin fecha


def test_los_periodos_de_un_dia_no_reciben_fichas_que_no_tenian(amb_adm):
    ponerla(jeremy(), **FACT)
    dia = periodo(amb_adm, "2026-10-05")
    assert "facturacion" not in dia and "licencias" not in dia and "rentabilidad" not in dia


def test_sin_captura_el_pipeline_da_exactamente_lo_mismo(amb_adm):
    a = json.load(open(amb_adm / "period_data.json", encoding="utf-8"))
    P.build_period_data(str(amb_adm / "bitacora_actual.xlsx"), out_path=str(amb_adm / "p2.json"), overlay=False)
    assert a == json.load(open(amb_adm / "p2.json", encoding="utf-8"))


def test_si_falla_la_lectura_de_la_captura_el_dash_se_calcula_solo_con_el_excel(amb_adm, monkeypatch):
    ponerla(jeremy(), **FACT)
    monkeypatch.setattr(admin, "cargar", lambda: (_ for _ in ()).throw(RuntimeError("base caída")))
    r = P.build_period_data(str(amb_adm / "bitacora_actual.xlsx"), out_path=str(amb_adm / "p3.json"))
    assert r["periods"]["2026-10"]["facturacion"]["tiene_datos"] is False


def test_el_historial_y_el_estado_traen_lo_capturado(amb_adm):
    c = jeremy()
    ponerla(c, **FACT)
    c.post("/api/bitacora/admin/otros-costos", json={"fecha": "2026-10-28", "concepto": "Papelería", "monto": 450})
    h = c.get("/api/bitacora/historial").json()["lotes"]
    assert {l["modulo"] for l in h} == {admin.MOD_FACT, admin.MOD_OTROS} and all(l["estado"] == "aplicado" for l in h)
    e = c.get("/api/bitacora/admin/estado").json()
    assert e["facturacion"]["2026-10"]["pre"]["id"] == "04-48-00" and e["perfiles"] == admin.PERFILES and "Jose Alberto Flores Dueñas" in e["agentes"]
