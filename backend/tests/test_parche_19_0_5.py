"""Parche 19.0.5: una guardia en casa programada cuenta como Home office programado, y el supervisor pide la corrección de SUS incidencias."""
import datetime as dt

from tests.test_campanas import base  # noqa: F401
from tests.test_guardia import entorno  # noqa: F401
from tests.test_parche_18_28 import NOMBRE, NUM, activa, agente_http, client, regla, reloj  # noqa: F401


def _guardia(cod, fecha):
    """Marca la guardia directo en el dataset (el reloj de las pruebas cae en martes y la API solo la acepta en fin de semana)."""
    import json
    from app.asistencia import store as astore
    astore.apply_incidencia("conekta", "sup@example.com", [NOMBRE], fecha, fecha, "D", {})
    ds = astore.load("conekta")
    ag = [a for a in ds["agents"] if a["name"] == NOMBRE][0]
    ag["days"][fecha] = cod
    astore._atomic_write(astore._path("conekta", "json"), json.dumps(ds, ensure_ascii=False))


def test_guardia_en_casa_programada_deja_entrar_en_home(regla, reloj):
    activa(); c = agente_http()
    assert c.post("/api/auxiliares/iniciar", json={"modo": "home"}).status_code == 409                       # sin Home ni guardia: sigue el candado
    _guardia("G", "2026-11-03")
    y = c.get("/api/auxiliares/yo").json()
    assert y["home_prog"]["hoy"] is True
    r = c.post("/api/auxiliares/iniciar", json={"modo": "home"})
    assert r.status_code == 200 and r.json()["mod"] == "home"


def test_guardia_presencial_no_cuenta_como_home(regla, reloj):
    activa(); c = agente_http()
    _guardia("GP", "2026-11-03")
    assert c.get("/api/auxiliares/yo").json()["home_prog"]["hoy"] is False
    assert c.post("/api/auxiliares/iniciar", json={"modo": "home"}).status_code == 409


def test_guardia_de_otro_dia_aparece_en_proximos(regla, reloj):
    activa(); c = agente_http()
    _guardia("G", "2026-11-07")
    hp = c.get("/api/auxiliares/yo").json()["home_prog"]
    assert hp["hoy"] is False and hp["proximos"] == ["2026-11-07"]


def test_supervisor_pide_correccion_y_direccion_la_resuelve(base):
    from app.asistencia import correcciones, store as astore
    from tests import test_campanas as tcam
    tcam.crear()                                                           # Daniel Rivera (supervisor) y Laura Salas (TL) entran a Liderazgo
    daniel = tcam.cl("daniel.rivera@grupocsi.com", "Supervisor")
    hoy = correcciones.hoy_local()
    d = (hoy - dt.timedelta(days=2)).isoformat()
    assert daniel.post("/api/supervisor/correcciones", json={"fecha": d, "pedido": "AM", "motivo": "x"}).status_code == 400
    r = daniel.post("/api/supervisor/correcciones", json={"fecha": d, "pedido": "AM", "motivo": "sí llegué a tiempo, falló el checador"})
    assert r.status_code == 200, r.text
    assert r.json()["items"][0]["estado"] == "pendiente"
    assert daniel.post("/api/supervisor/correcciones", json={"fecha": d, "pedido": "AM", "motivo": "otra vez lo mismo"}).status_code == 400
    # otro supervisor, o un agente, no pide por él
    otro = tcam.cl("otro.sup@example.com", "Supervisor")
    assert otro.post("/api/supervisor/correcciones", json={"fecha": d, "pedido": "AM", "motivo": "sí llegué a tiempo"}).status_code == 403
    # el supervisor no se la aprueba a sí mismo; Dirección la ve y la resuelve
    cid = r.json()["items"][0]["id"]
    assert daniel.post(f"/api/correcciones/lider/{cid}/resolver", json={}).status_code == 403
    dire = tcam.cl()
    av = dire.get("/api/vacaciones/avisos").json()
    lid = [x for x in av["campanas"] if x["campana"] == "lider"][0]
    assert lid["nombre"] == "Liderazgo y administración" and lid["correcciones"]["pendientes"][0]["id"] == cid
    assert dire.post(f"/api/correcciones/lider/{cid}/resolver", json={}).status_code == 200
    ag = [a for a in astore.load("lider")["agents"] if "Daniel" in a["name"]][0]
    assert ag["days"][d] == "AM"
    est = {x["id"]: x for x in daniel.get("/api/supervisor/correcciones").json()["items"]}
    assert est[cid]["estado"] == "aprobada"


def test_los_tickets_son_los_de_la_bitacora_y_la_capa_se_puede_regresar(monkeypatch):
    from app.bitacora import overlay, store
    monkeypatch.setattr(overlay.db, "activo", lambda: True)
    fila = {"clave": "1", "datos": {"folio": "1", "est": "Resuelto"}}
    monkeypatch.setattr(store, "vigentes_por_clave", lambda m, *a, **k: {"1": fila} if m == "tickets" else {})
    monkeypatch.delenv("BITACORA_TICKETS_DE_LA_BITACORA", raising=False)
    assert overlay.capa()["tickets"] == {}                                  # por omisión: lo cargado al dash ya no pisa a la bitácora
    monkeypatch.setenv("BITACORA_TICKETS_DE_LA_BITACORA", "0")
    assert overlay.capa()["tickets"] == {"1": fila["datos"]}                # =0 regresa la capa tal como estaba


def test_cargar_tickets_al_dash_se_rechaza_salvo_que_se_regrese_la_capa(monkeypatch):
    from fastapi import HTTPException
    from app.routers import bitacora as rb
    import pytest
    c = type("C", (), {"modulo": "tickets", "filas": []})()
    monkeypatch.delenv("BITACORA_TICKETS_DE_LA_BITACORA", raising=False)
    with pytest.raises(HTTPException) as e:
        rb._validar(c, None)
    assert e.value.status_code == 410


# ---------------------------------------------------------------- día con tramo presencial y tramo remoto
def test_mezcla_presencial_y_remoto_suma_los_dos_bloques():
    from app.routers import checadas as ch
    rec = {"e": 20 * 60, "s": 22 * 60, "j": 120, "gd": 1}                     # Home 20:00–22:00
    cache = {"days": {"88514": {"2026-12-02": {"e": 9 * 60, "s": 18 * 60}}}}   # checador 09:00–18:00 (un miércoles)
    ch._mezcla_presencial_remoto(rec, ch._bio_del_dia(cache, "88514", "2026-12-02"))
    assert rec["pres"] == {"e": 540, "s": 1080, "m": 540} and rec["rem"] == {"e": 1200, "s": 1320, "m": 120}
    assert rec["e"] == 540 and rec["s"] == 1320 and rec["j"] == 660            # 9 h + 2 h; las 2 h entre uno y otro no cuentan


def test_sin_checador_el_dia_home_queda_como_siempre():
    from app.routers import checadas as ch
    rec = {"e": 540, "s": 1080, "j": 540, "gd": 1}
    ch._mezcla_presencial_remoto(rec, ch._bio_del_dia({"days": {}}, "88514", "2026-12-02"))
    assert "pres" not in rec and rec["j"] == 540


def test_fin_de_semana_toma_el_bloque_presencial_de_las_checadas_crudas():
    from app.routers import checadas as ch
    cache = {"finde": {"2026-12-05": {"p": {"88514": [600, 605, 840]}}}}
    assert ch._bio_del_dia(cache, "88514", "2026-12-05") == (600, 840)
    assert ch._bio_del_dia({"finde": {"2026-12-05": {"p": {"88514": [600]}}}}, "88514", "2026-12-05") == (600, None)


def test_el_agente_cambia_de_site_a_home_en_el_mismo_dia_y_no_al_reves_con_la_sesion_viva(reloj, monkeypatch):
    import datetime as dt
    import pytest
    from app.auxiliares import store
    monkeypatch.setenv("AUXILIARES_SITE_EXIGE_CHECADA", "0")
    t0 = store.ahora()
    store.iniciar("conekta", "70001", "Ana", "ofi", t0)
    store.latido("70001", t0 + dt.timedelta(minutes=1))
    t1 = t0 + dt.timedelta(minutes=2)
    store.iniciar("conekta", "70001", "Ana", "home", t1)                         # sale de la oficina y se conecta en casa: se permite
    d = store.dia_de("70001", store.hoy(t1), t1)
    assert d["mod"] == "home" and d["estado"] == "on"
    assert [x["s"] for x in d["segs"]] == ["on", "on"]                             # el tramo de Site quedó cerrado y empezó el de Home
    with pytest.raises(store.Conflicto):                                           # con Home vivo no entra a Site sin finalizarlo
        store.iniciar("conekta", "70001", "Ana", "ofi", t1 + dt.timedelta(seconds=30))
    store.iniciar("conekta", "70002", "Luis", "home", t0)                          # Home que se corta (sin latidos) y después va a la oficina
    store.iniciar("conekta", "70002", "Luis", "ofi", t0 + dt.timedelta(hours=3))
    assert store.dia_de("70002", store.hoy(t0), t0 + dt.timedelta(hours=3))["mod"] == "ofi"


def test_si_los_horarios_se_traslapan_el_home_sustituye_al_checador():
    from app.routers import checadas as ch
    rec = {"e": 540, "s": 1080, "j": 540, "gd": 1}
    ch._mezcla_presencial_remoto(rec, (605, 1140))
    assert "pres" not in rec and rec["j"] == 540
    rec2 = {"e": 540, "s": 700, "j": 160, "gd": 1}                              # Home 09:00–11:40 y después checa en la oficina 13:00 (aún sin salida)
    ch._mezcla_presencial_remoto(rec2, (780, None))
    assert rec2["pres"] == {"e": 780, "s": None, "m": 0} and rec2["rem"]["m"] == 160 and rec2["s"] is None


# ---------------------------------------------------------------- Mesa de Facturación: zona Complementos y trackers en Historial de cargas
def test_el_tracker_ya_no_vive_en_produccion_sino_en_historial_de_cargas():
    import os
    html = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "frontend", "dashboard.html"), encoding="utf-8").read()
    assert "data-fxt" not in html and "pintarTrk" not in html                      # fuera de Producción
    assert "data-t=\"' + esc(z) + '\">Cargar tracker" in html


# ---------------------------------------------------------------- facturas: nombre completo, arrastre de meses anteriores y bajas
def test_la_plantilla_y_las_cargas_usan_el_nombre_completo(tmp_path, monkeypatch):
    import io
    import openpyxl
    from app.facturas import motor
    monkeypatch.setattr(motor.astore, "data_dir", lambda: str(tmp_path))
    b, _ = motor.plantilla_xlsx("DF", ["Mario Pérez Díaz", "Janet"])
    ws = openpyxl.load_workbook(io.BytesIO(b))["Equipo"]
    assert [r[0].value for r in ws.iter_rows(min_row=2)] == ["Janet Lara Cora", "Mario Pérez Díaz"]
    assert motor._quien("Janet", {"1": "Mario Pérez Díaz"}) == ("", "Janet Lara Cora")
    assert motor._quien("Mario", {"1": "Mario Pérez Díaz"}) == ("1", "Mario Pérez Díaz")


def test_facturas_pendientes_de_meses_anteriores_se_cargan_y_se_marcan_como_arrastre(tmp_path, monkeypatch):
    from app.facturas import motor
    monkeypatch.setattr(motor.astore, "data_dir", lambda: str(tmp_path))
    filas, _ = motor.leer_lote(b"Document,Cust_Name,Zona\nF-1,ACME,DF\nF-2,GM,DF\n", "l.csv")
    motor.cargar_lote("ir", filas, "l.csv", "janet@x.com", "", dt.datetime(2026, 12, 10, 9, 0), "2026-12-10", {}, "tracker")
    enero = dt.datetime(2027, 1, 12, 9, 0)
    p = {x["doc"]: x for x in motor.pendientes("ir", enero)}
    assert p["F-1"]["mes_origen"] == "2026-12"
    assert motor.resumen("ir", enero)["arrastre"] == {"total": 2, "por_mes": [["2026-12", 2]]}
    assert motor.resumen("ir", dt.datetime(2026, 12, 20, 9, 0))["arrastre"]["total"] == 0


def test_las_bajas_se_ocultan_al_empezar_el_mes_siguiente():
    import os
    html = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "frontend", "dashboard.html"), encoding="utf-8").read()
    assert "function bajaPasada(ag)" in html and "!bajaPasada(ag) && (!ag.fuera" in html


def test_la_lista_de_tickets_del_agente_se_lee_en_modo_oscuro():
    import os
    html = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "frontend", "auxiliares.html"), encoding="utf-8").read()
    assert ":root:not([data-theme=light]) .tki.open{background:rgba(255,255,255,.11)" in html
    assert ":root:not([data-theme=light]) .tkacts .btn.ghost" in html


# ---------------------------------------------------------------- Mesa de Facturación: reparto por zona, estatus que resuelven, sin KPIs, buscador
def test_cada_zona_va_con_su_ejecutivo_aunque_el_supervisor_no_haya_repartido(tmp_path, monkeypatch):
    from app.campanas import store as cstore
    from app.facturas import motor
    monkeypatch.setattr(motor.astore, "data_dir", lambda: str(tmp_path))
    monkeypatch.setattr(cstore, "agentes_de", lambda slug: [{"emp": "1", "nom": "Mario", "dn": "Pérez Mario"}, {"emp": "2", "nom": "Edith", "dn": "Sol Edith"}, {"emp": "3", "nom": "Gabriela", "dn": "Ruiz Gabriela"}])
    motor.fijar_config("ir", None, {"DF": ["1"]})                                   # solo DF repartida; MY y MI sin ejecutivo
    filas, _ = motor.leer_lote(b"Document,Cust_Name,Zona\nA-1,X,DF\nB-1,X,MY\nC-1,X,MI\n", "l.csv")
    motor.cargar_lote("ir", filas, "l.csv", "j@x.com", "", dt.datetime(2026, 12, 1, 9), "2026-12-01", {}, "tracker")
    f = motor._cargar("ir")["facturas"]
    assert (f["A-1"]["ag"], f["B-1"]["ag"], f["C-1"]["ag"]) == ("1", "2", "3")
    f["B-1"]["ag"] = ""                                                           # lo ya cargado sin ejecutivo se corrige al sincronizar
    d = motor._cargar("ir"); d["facturas"]["B-1"]["ag"] = ""; motor._guardar("ir", d)
    assert motor.reasignar("ir") == 1 and motor._cargar("ir")["facturas"]["B-1"]["ag"] == "2"


def test_solo_ocho_estatus_resuelven_y_el_resto_queda_pendiente():
    from app.facturas import motor
    cierran = {c["nombre"] for c in motor.catalogo() if c["cierra"]}
    assert cierran == {"Factura enviada", "Factura enviada Portal", "Fac aceptada en proceso de pago", "Fac aceptada en proceso de pago (portal)", "Pagado", "OK", "OK refacturado", "Factura de venta"}
    assert not motor.cierra("Sin acción") and not motor.cierra("Enviadas sin aceptación")


def test_busqueda_de_factura_por_numero_suelto_o_folio(tmp_path, monkeypatch):
    from app.facturas import motor
    monkeypatch.setattr(motor.astore, "data_dir", lambda: str(tmp_path))
    filas, _ = motor.leer_lote(b"Document,Cust_Name,Folio Iscala,Zona\nDF-0020053,ACME,777,DF\nDF-0020054,GM,778,DF\n", "l.csv")
    motor.cargar_lote("ir", filas, "l.csv", "j@x.com", "", dt.datetime(2026, 12, 1, 9), "2026-12-01", {}, "diaria")
    ahora = dt.datetime(2026, 12, 2, 9)
    assert motor.estado("ir", "df-0020053", ahora)["doc"] == "DF-0020053"
    assert motor.estado("ir", "0020053", ahora)["doc"] == "DF-0020053"
    assert motor.estado("ir", "778", ahora) is None and motor.estado("ir", "7777", ahora) is None      # folio corto o repetido no adivina
    assert motor.estado("ir", "00200", ahora) is None                                                   # coincide con dos: no adivina


def test_mesa_de_facturacion_va_sin_pestana_de_kpis(monkeypatch):
    from app.routers import campanas as rc
    monkeypatch.setattr(rc, "_tiene_kpis", lambda slug: True)
    monkeypatch.setattr(rc, "_tiene_facturas", lambda d: True)
    monkeypatch.setattr(rc.store, "personal", lambda slug: [])
    assert rc._publica({"slug": "ir", "nombre": "Ingersoll Rand Mesa de Facturación"})["kpis"] is False


def test_la_captura_de_facturas_se_lee_en_modo_oscuro():
    import os
    html = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "frontend", "auxiliares.html"), encoding="utf-8").read()
    assert ":root:not([data-theme=light]) .fx-f select" in html and ":root:not([data-theme=light]) .fx-f textarea" in html


# ---------------------------------------------------------------- Mesa de Facturación: procesos Intercos y Complementos con «Quién lo trabajó»
def _libro(hoja, filas):
    import io
    import openpyxl
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Otra"; ws.append(["Document"]); ws.append(["X-1"])
    w2 = wb.create_sheet(hoja)
    for f in filas:
        w2.append(f)
    b = io.BytesIO(); wb.save(b)
    return b.getvalue()


def test_intercos_y_complementos_leen_su_hoja_y_suman_a_quien_los_trabajo(tmp_path, monkeypatch):
    from app.campanas import store as cstore
    from app.facturas import motor
    from app.produccion import motor as P
    monkeypatch.setattr(motor.astore, "data_dir", lambda: str(tmp_path))
    P_DIR = tmp_path / "prod"; P_DIR.mkdir()
    gente = [{"emp": "1", "nom": "Mario", "dn": "Pérez Mario", "rol": "agente"}, {"emp": "3", "nom": "Gabriela", "dn": "Ruiz Gabriela", "rol": "agente"},
             {"emp": "9", "nom": "Janet", "pat": "Lara", "mat": "Cora", "dn": "Lara Cora Janet", "rol": "supervisor"}]
    monkeypatch.setattr(cstore, "agentes_de", lambda slug: [p for p in gente if p["rol"] == "agente"])
    eq = {p["emp"]: "Janet Lara Cora" if p["emp"] == "9" else p["nom"] + " X" for p in gente}
    intercos = _libro("Intercos", [["Customer", "Cust_Name", "Document", "Status Resguardo / Contabilidad", "COMENTARIOS MESA DE CONTROL", "Quién lo trabajó"],
                                   ["1", "IR", "DF-0016542", "Factura enviada", "se envió", "Gaby"], ["1", "IR", "MY-0024314", "", "", "Mario"], ["1", "IR", "HA-0001511", "", "", ""]])
    filas, av = motor.leer_lote(intercos, "i.xlsx", "Intercos")
    assert [f["doc"] for f in filas] == ["DF-0016542", "MY-0024314", "HA-0001511"] and [f["zona"] for f in filas] == ["DF", "MY", ""]
    assert filas[0]["estatus"] == "Factura enviada" and filas[0]["quien"] == "Gaby"
    r = motor.cargar_lote("ir", filas, "i.xlsx", "j@x.com", "DF", dt.datetime(2026, 12, 7, 9), "2026-12-07", eq, "diaria", "Intercos")
    assert r["proceso"] == "Intercos" and r["nuevas"] == 3 and r["sin_zona"] == 0
    f = motor._cargar("ir")["facturas"]
    assert (f["DF-0016542"]["ag"], f["MY-0024314"]["ag"], f["HA-0001511"]["ag"]) == ("3", "1", "") and f["DF-0016542"]["proc"] == "Intercos"
    assert motor.cierra(motor.estado("ir", "DF-0016542", dt.datetime(2026, 12, 8))["actual"]) and not motor.cierra(motor.estado("ir", "MY-0024314", dt.datetime(2026, 12, 8))["actual"])
    compl = _libro("Base", [["IdDocument", "Serie", "Número", "Nombre Receptor", "Status ", "Comentarios", "MESA DE AYUDA", "Quién lo trabajó"],
                            ["1", "RR", 28847, "GA ENERGY", "Enviado por correo", None, None, "Janet"], ["2", "RR", 28556, "PRAXAIR", "Subido a portal", None, None, "Gaby"],
                            ["3", "MM", 13467, "ELECTRO", None, None, "ok", "Mario"], ["4", "MM", 13468, "OTRO", None, None, None, "Edith"]])
    filas, _ = motor.leer_lote(compl, "c.xlsx", "Complementos")
    assert [f["doc"] for f in filas] == ["RR-28847", "RR-28556", "MM-13467", "MM-13468"]
    assert [f["estatus"] for f in filas] == ["Factura enviada", "Factura enviada Portal", "OK", ""]
    motor.cargar_lote("ir", filas, "c.xlsx", "j@x.com", "", dt.datetime(2026, 12, 7, 9), "2026-12-07", eq, "diaria", "Complementos")
    f = motor._cargar("ir")["facturas"]
    assert f["RR-28847"]["ag"] == "9" and f["RR-28556"]["ag"] == "3" and f["MM-13468"]["ag"] == "" and f["RR-28847"]["proc"] == "Complementos"
    res = motor.resumen("ir", dt.datetime(2026, 12, 8))
    assert res["por_proceso"]["Intercos"] == {"total": 3, "abiertas": 2, "cerradas": 1} and res["por_proceso"]["Complementos"]["total"] == 4
    assert sum(z["total"] for z in res["por_zona"].values()) == 0                      # las zonas son de Facturas: lo de procesos no las infla
    assert motor.reasignar("ir") == 0                                                  # el reparto por zona no pisa a quien el layout marcó


def test_la_plantilla_de_cada_proceso_trae_quien_lo_trabajo_al_final():
    import io
    import openpyxl
    from app.facturas import motor
    for proc, hoja in (("Intercos", "Intercos"), ("Complementos", "Base")):
        b, nombre = motor.plantilla_xlsx("", ["Mario Pérez", "Gabriela Ruiz"], proc)
        wb = openpyxl.load_workbook(io.BytesIO(b))
        assert nombre == f"Plantilla_{proc}.xlsx" and hoja in wb.sheetnames
        enc = [c.value for c in wb[hoja][1]]
        assert enc[-1] == "Quién lo trabajó"
        assert [r[0].value for r in wb["Equipo"].iter_rows(min_row=2)][0] == "Janet Lara Cora"
    assert motor.proceso_valido("intercos") == "Intercos" and motor.proceso_valido("") == "Facturas"


def test_el_reporte_de_auxiliares_toma_entrada_y_salida_del_checador_si_el_dia_no_tiene_sesion():
    """Un día pasado sin sesión en Auxiliares (p. ej. guardia en sábado) sale con la entrada y salida del dash, y la salida del dash manda como «Última desconexión»."""
    import os
    html = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "frontend", "dashboard.html"), encoding="utf-8").read()
    assert "punch: function (c, ag, d)" in html
    assert "Sin sesión en Auxiliares: entrada y salida tomadas del checador" in html
    assert "Última desconexión tomada del checador (Asistencia)" in html


def test_auxiliares_navega_por_todos_los_dias_y_el_mes_incluye_fines_de_semana_con_sesiones():
    import os
    html = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "frontend", "dashboard.html"), encoding="utf-8").read()
    assert "d.setDate(d.getDate()+dir);var iso=isoOf(d)" in html            # las flechas ya no se saltan sábado y domingo
    assert "function conSesiones(iso)" in html and "||conSesiones(iso))out.push(iso)" in html
    assert "while(d.getDay()===0||d.getDay()===6);var iso=isoOf(d)" not in html


def test_el_enlace_de_historial_no_se_esconde_a_quien_no_es_jeremy_y_lo_decide_cada_campana():
    """Causa de que Janet no viera Historial de cargas en Mesa de Facturación: el enlace del menú es uno solo y se ocultaba para todo el que no fuera Jeremy."""
    import os
    html = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "frontend", "dashboard.html"), encoding="utf-8").read()
    assert "if(navH)navH.style.display=ADMIN?'':'none';" not in html
    assert "if(navH)navH.style.display='';" in html
    assert "(sec !== 'historial' || ES_JER) && inMode(sec)" in html               # en Conekta el Historial sigue siendo solo de Jeremy
    assert "(sec !== 'historial' || ES_JER || PDM_CFG[currentScope] || FX[currentScope])" in html   # en las campañas con carga lo ve quien las trabaja


def test_el_supervisor_de_una_campana_nueva_ve_el_historial_de_cargas_de_su_campana(base):
    """Janet (Mesa de Facturación) ve su Historial de cargas: solo los lotes de su campaña, sin lo de Conekta; Dirección que no es Jeremy y los agentes siguen sin verlo."""
    from tests.test_campanas import cl, crear
    assert crear().status_code == 200
    sup = cl("janet.lara@grupocsi.com", "Supervisor")
    r = sup.get("/api/bitacora/historial")
    assert r.status_code == 200
    mods = {(l["modulo"], l["campana"]) for l in r.json()["lotes"]}
    assert ("campana", "getnetonboarding") in mods and all(c == "getnetonboarding" for _, c in mods)
    assert cl("otra@grupocsi.com", "Dirección").get("/api/bitacora/historial").status_code == 403
    assert cl("agente@grupocsi.com", "Agente").get("/api/bitacora/historial").status_code in (401, 403)


def test_el_tracker_es_incremental_lo_guardado_se_queda_y_solo_se_suma_lo_nuevo_y_lo_que_cambio(tmp_path, monkeypatch):
    """Día 1: Janet carga el histórico (F-1 de julio y F-2, ambas con estatus abierto). Día 2: sube SOLO lo nuevo (F-3) y lo que cambió (F-1 ya enviada/OK).
    F-2, que no viene en el archivo, no se toca ni se borra; F-1 recibe un movimiento nuevo con la fecha de esa carga y conserva todo su historial."""
    import datetime as dt
    from app.facturas import motor
    monkeypatch.setattr(motor.astore, "data_dir", lambda: str(tmp_path))
    f1, _ = motor.leer_lote(b"Document,Cust_Name,Zona,Estatus\nF-1,ACME,DF,Legal\nF-2,GM,DF,Legal\n", "historico.csv")
    r1 = motor.cargar_lote("ir", f1, "historico.csv", "janet@x.com", "", dt.datetime(2026, 12, 8, 9, 0), "2026-07-12", {}, "tracker")
    assert r1["nuevas"] == 2
    f2, _ = motor.leer_lote(b"Document,Cust_Name,Zona,Estatus\nF-1,ACME,DF,OK\nF-3,FORD,DF,Legal\n", "nuevo.csv")
    r2 = motor.cargar_lote("ir", f2, "nuevo.csv", "janet@x.com", "", dt.datetime(2026, 12, 9, 9, 0), "2026-12-09", {}, "tracker")
    assert r2["nuevas"] == 1 and r2["actualizadas"] == 1 and r2["repetidas"] == 0
    ahora = dt.datetime(2026, 12, 9, 10, 0)
    e1, e2, e3 = (motor.estado("ir", d, ahora) for d in ("F-1", "F-2", "F-3"))
    assert e1 and e2 and e3                                                      # F-2 sigue ahí aunque no venía en el segundo archivo
    assert e1["cerrada"] and e1["actual"] == "OK" and len(e1["movs"]) == 2        # F-1: el historial de julio se conserva y suma el movimiento del 9 de dic
    assert e1["movs"][-1]["cuando"].startswith("2026-12-09") and not e2["cerrada"] and len(e2["movs"]) == 1
