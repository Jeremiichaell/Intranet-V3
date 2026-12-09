"""Parche 19.0.6 · modo operativo de supervisores: conexión, actividades con inicio y fin, permisos y el interruptor del dash."""
import datetime as dt
import os

import pytest
from fastapi.testclient import TestClient

from app.auxiliares import store as ax
from app.main import app
from app.operativo import store
from tests.test_asistencia import session_cookie
from tests.test_campanas import base  # noqa: F401  (fixture del parche)
from tests.test_guardia import entorno  # noqa: F401  (la usa `base`)

SUP = "janet.lara@grupocsi.com"
OTRA = "rodrigo.contreras@grupocsi.com"


def cl(correo=SUP, perfil="Supervisor"):
    c = TestClient(app, base_url="https://testserver")
    c.cookies.set("session", session_cookie(correo=correo, perfil=perfil))
    return c


@pytest.fixture(autouse=True)
def reloj(tmp_path, monkeypatch):
    monkeypatch.setenv("ASISTENCIA_DATA_DIR", str(tmp_path))
    t = {"v": dt.datetime(2026, 12, 8, 15, 30)}                    # 09:30 en Ciudad de México
    monkeypatch.setattr(ax, "ahora", lambda: t["v"])
    return t


def act(**o):
    d = {"tipo": "Operativa", "ref": "DF-0020053", "desc": "", "ini": "09:00", "fin": "09:30", "comentario": "Revisé la factura y la mandé al cliente"}
    d.update(o)
    return d


def test_conectar_registrar_y_salir(reloj):
    c = cl()
    j = c.get("/api/operativo/estado").json()
    assert j["conectado"] is False and j["fecha"] == "2026-12-08" and j["tipos"] == ["Operativa", "Administrativa"]
    j = c.post("/api/operativo/conectar").json()
    assert j["conectado"] and j["desde"] == "09:30"
    reloj["v"] = dt.datetime(2026, 12, 8, 17, 0)                   # 11:00
    assert c.post("/api/operativo/conectar").json()["sesiones"] == [{"a": "09:30", "b": None}]      # ya conectado: no abre otra
    j = c.post("/api/operativo/actividad", json=act(ini="09:30", fin="10:15")).json()
    assert j["min_actividades"] == 45 and j["actividades"][0]["ref"] == "DF-0020053" and j["min_conectado"] == 90
    j = c.post("/api/operativo/salir").json()
    assert j["conectado"] is False and j["sesiones"] == [{"a": "09:30", "b": "11:00"}] and j["min_conectado"] == 90


def test_la_actividad_pide_comentario_horas_validas_y_no_empieza_en_el_futuro():
    c = cl()
    assert c.post("/api/operativo/actividad", json=act(comentario="  ")).status_code == 422
    assert c.post("/api/operativo/actividad", json=act(ini="10:00", fin="09:30")).status_code == 422
    assert c.post("/api/operativo/actividad", json=act(ini="9:0")).status_code == 422
    assert c.post("/api/operativo/actividad", json=act(tipo="Cualquiera")).status_code == 422
    assert c.post("/api/operativo/actividad", json=act(ini="12:00", fin="13:00")).status_code == 422   # son las 09:30
    assert c.get("/api/operativo/estado").json()["actividades"] == []


def test_el_supervisor_no_puede_quitar_una_actividad_registrada():
    c = cl()
    i = c.post("/api/operativo/actividad", json=act()).json()["actividades"][0]["id"]
    assert c.delete("/api/operativo/actividad/" + i).status_code == 403
    assert len(c.get("/api/operativo/estado").json()["actividades"]) == 1



def test_cada_quien_ve_solo_lo_suyo_y_solo_supervisores_entran():
    cl().post("/api/operativo/actividad", json=act())
    assert cl(OTRA).get("/api/operativo/estado").json()["actividades"] == []
    assert cl(perfil="Dirección", correo="jeremy.resendiz@grupocsi.com").get("/api/operativo/estado").status_code == 200
    assert cl(perfil="Agente").get("/api/operativo/estado").status_code == 403
    sin = TestClient(app, base_url="https://testserver")
    assert sin.get("/api/operativo/estado").status_code == 401
    assert sin.get("/operativo", follow_redirects=False).status_code in (302, 307)


def test_la_pantalla_lleva_el_diseno_del_agente_y_el_dash_trae_el_interruptor():
    r = cl().get("/operativo")
    assert r.status_code == 200 and "/*__AUX_CSS__*/" not in r.text and ".ring" in r.text and "Registrar actividad" in r.text
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    html = open(os.path.join(base, "app", "frontend", "dashboard.html"), encoding="utf-8").read()
    assert 'id="opSw"' in html and 'href="/operativo?auto=1"' in html and "Modo operativo" in html
    assert store.a_min("09:30") == 570


DIR = "jeremy.resendiz@grupocsi.com"


def test_resultado_programado_contra_real():
    R = store.resultado
    prog = {"tipo": "horas", "ini": "20:00", "fin": "22:00"}
    cerrada = lambda a, b: [{"a": a, "b": b}]
    assert R(prog, [], "2026-12-09", "2026-12-08", "10:00")["estado"] == "pendiente"
    assert R(prog, [], "2026-12-08", "2026-12-08", "19:00")["estado"] == "pendiente"
    assert R(prog, cerrada("20:00", "22:00"), "2026-12-08", "2026-12-08", "23:00") == {"estado": "cumplio", "programado": 120, "real": 120, "extra": 0}
    assert R(prog, cerrada("20:05", "22:20"), "2026-12-08", "2026-12-08", "23:00")["estado"] == "mas"             # 1:55 dentro y 0:20 fuera: cumplió y se pasó
    assert R(prog, cerrada("20:10", "21:00"), "2026-12-08", "2026-12-08", "23:00") == {"estado": "menos", "programado": 120, "real": 50, "extra": 0}
    assert R(prog, [], "2026-12-08", "2026-12-08", "22:30")["estado"] == "no_se_conecto"
    assert R(prog, [{"a": "20:30", "b": None}], "2026-12-08", "2026-12-08", "21:00")["estado"] == "en_curso"
    assert R(prog, [], "2026-12-07", "2026-12-08", "10:00")["estado"] == "no_se_conecto"
    assert R({"tipo": "dia", "ini": "", "fin": ""}, cerrada("07:00", "09:00"), "2026-12-08", "2026-12-08", "12:00")["estado"] == "cumplio"
    assert R(None, cerrada("07:00", "09:00"), "2026-12-08", "2026-12-08", "12:00")["estado"] == "sin_programar"


def test_direccion_programa_home_y_el_supervisor_lo_ve(reloj):
    d, s = cl(DIR, "Dirección"), cl()
    p = {"correos": [SUP, OTRA], "desde": "2026-12-08", "hasta": "2026-12-09", "tipo": "horas", "ini": "20:00", "fin": "22:00"}
    assert s.post("/api/operativo/programar", json=p).status_code == 403                               # el supervisor no programa
    j = d.post("/api/operativo/programar", json=p).json()
    assert j == {"cambios": 4, "dias": 2, "supervisores": 2}
    assert d.post("/api/operativo/programar", json=p).json()["cambios"] == 0                          # repetir no duplica
    e = s.get("/api/operativo/estado").json()
    assert e["programado"]["ini"] == "20:00" and [x["fecha"] for x in e["proximos"]] == ["2026-12-08", "2026-12-09"] and e["resultado"]["estado"] == "pendiente"
    reloj["v"] = dt.datetime(2026, 12, 9, 2, 30)                                                       # 20:30 del 8-dic en CDMX
    s.post("/api/operativo/conectar")
    reloj["v"] = dt.datetime(2026, 12, 9, 4, 5)                                                        # 22:05
    s.post("/api/operativo/salir")
    eq = d.get("/api/operativo/equipo").json()
    fila = [x for x in eq["supervisores"] if x["correo"] == SUP][0]
    assert fila["resultado"] == {"estado": "menos", "programado": 120, "real": 90, "extra": 5}         # 20:30–22:05: 90 min dentro del rango y 5 fuera
    assert fila["sesiones"] == [{"a": "20:30", "b": "22:05"}]
    assert d.delete("/api/operativo/programar", params={"correo": SUP, "fecha": "2026-12-09"}).status_code == 200
    assert d.delete("/api/operativo/programar", params={"correo": SUP, "fecha": "2026-12-09"}).status_code == 404


def test_validaciones_de_la_programacion():
    d = cl(DIR, "Dirección")
    base = {"correos": [SUP], "desde": "2026-12-08", "tipo": "horas", "ini": "20:00", "fin": "22:00"}
    assert d.post("/api/operativo/programar", json={**base, "desde": "2026-12-01"}).status_code == 422       # pasado
    assert d.post("/api/operativo/programar", json={**base, "fin": "19:00"}).status_code == 422
    assert d.post("/api/operativo/programar", json={**base, "correos": ["agente@x.com"]}).status_code == 422
    assert d.post("/api/operativo/programar", json={**base, "hasta": "2027-03-01"}).status_code == 422
    assert d.post("/api/operativo/programar", json={**base, "tipo": "dia"}).status_code == 200
    assert cl().get("/api/operativo/equipo").status_code == 403


def test_actividad_operativa_pide_numeros_unicos_y_administrativa_pide_descripcion():
    c = cl()
    assert c.post("/api/operativo/actividad", json=act(ref="  ")).status_code == 422                      # operativa sin número
    assert c.post("/api/operativo/actividad", json=act(tipo="Administrativa", ref="", desc=" ")).status_code == 422
    j = c.post("/api/operativo/actividad", json=act(ref="DF-1, df-1  DF-2;DF-3,DF-2")).json()
    assert j["actividades"][0]["ref"] == "DF-1, DF-2, DF-3"                                                 # cada número una sola vez
    j = c.post("/api/operativo/actividad", json=act(tipo="Administrativa", ref="", desc="  Gestión   de equipo ", ini="09:10", fin="09:20")).json()
    a = [x for x in j["actividades"] if x["tipo"] == "Administrativa"][0]
    assert a["desc"] == "Gestión de equipo" and a["ref"] == ""
    assert "Presentación" in j["sugerencias"]
    assert c.post("/api/operativo/actividad", json=act(ref=",".join("N%d" % i for i in range(25)))).status_code == 422


def test_pantalla_con_record_dos_tipos_e_interruptor_con_iconos():
    import os
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    op = open(os.path.join(base, "app", "frontend", "operativo.html"), encoding="utf-8").read()
    assert "Récord de actividades" in op and 'id="t-ad"' in op and "Administrativa" in op and "<option" not in op.split('id="f"')[1].split("</form>")[0]
    dash = open(os.path.join(base, "app", "frontend", "dashboard.html"), encoding="utf-8").read()
    assert dash.index('id="opSw"') < dash.index('id="ncWrap"')                                              # el interruptor va a la izquierda de la campanita
    assert "Supervisión</button>" not in dash.split('id="opSw"')[1].split("</div>")[0]                       # solo iconos


def test_el_home_del_modo_operativo_llega_a_asistencia_y_se_suma_al_checador(monkeypatch, reloj):
    from app.campanas import store as cs
    from app.routers import checadas as ch
    monkeypatch.setattr(cs, "correos", lambda: {SUP: "9001"})
    c = cl()
    c.post("/api/operativo/conectar")                                                      # 09:30
    reloj["v"] = dt.datetime(2026, 12, 8, 17, 0)                                           # 11:00
    c.post("/api/operativo/actividad", json=act(ini="09:30", fin="10:30", ref="DF-1, DF-2"))
    c.post("/api/operativo/actividad", json=act(tipo="Administrativa", ref="", desc="Presentación", ini="10:30", fin="11:00"))
    c.post("/api/operativo/salir")
    op = ch._dias_operativo("2026-12-01", {"9001": "Janet Lara"})
    assert list(op) == [("9001", "2026-12-08")]
    rec = op[("9001", "2026-12-08")]
    assert (rec["e"], rec["s"], rec["j"], rec["x"]) == (570, 660, 90, 0) and rec["gd"] == 1 and rec["gop"] == 1
    assert rec["act"][0] == {"i": "09:30", "f": "10:30", "t": "Operativa", "d": "DF-1, DF-2", "c": "Revisé la factura y la mandé al cliente"}
    assert rec["act"][1]["d"] == "Presentación"
    assert ch._dias_operativo("2026-12-09", {"9001": "x"}) == {}                           # fuera del rango leído
    assert ch._dias_operativo("2026-12-01", {"7777": "otro"}) == {}                        # quien no está en la lista de esa campaña no entra
    ch._mezcla_presencial_remoto(rec, (1200, 1320))                                        # además checó en la oficina de 20:00 a 22:00
    assert rec["pres"] == {"e": 1200, "s": 1320, "m": 120} and rec["rem"] == {"e": 570, "s": 660, "m": 90}
    assert (rec["e"], rec["s"], rec["j"]) == (570, 1320, 210)


def test_el_detalle_del_dia_muestra_las_actividades_del_home():
    import os
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    dash = open(os.path.join(base, "app", "frontend", "dashboard.html"), encoding="utf-8").read()
    assert "gop: !!x.gop, act: x.act || null" in dash and "Actividades en home" not in dash and "Entrada Home" in dash and "row('Registrada por'" not in dash


def test_sin_home_programado_el_supervisor_no_se_conecta_y_direccion_si(monkeypatch):
    monkeypatch.setenv("OPERATIVO_HOME_PROGRAMADO", "1")
    s, d = cl(), cl(DIR, "Dirección")
    e = s.get("/api/operativo/estado").json()
    assert e["regla"] is True and e["puede_conectar"] is False
    r = s.post("/api/operativo/conectar")
    assert r.status_code == 403 and "home programado" in r.json()["detail"]
    assert d.get("/api/operativo/estado").json()["puede_conectar"] is True                       # Dirección no necesita programación
    assert d.post("/api/operativo/conectar").status_code == 200
    d.post("/api/operativo/programar", json={"correos": [SUP], "desde": "2026-12-08", "tipo": "dia"})
    assert s.get("/api/operativo/estado").json()["puede_conectar"] is True
    assert s.post("/api/operativo/conectar").json()["conectado"] is True
    monkeypatch.setenv("OPERATIVO_HOME_PROGRAMADO", "0")                                        # apagada: cualquiera se conecta
    assert cl(OTRA).post("/api/operativo/conectar").status_code == 200


def test_programados_y_supervisores_para_el_panel_de_asistencia():
    d, s = cl(DIR, "Dirección"), cl()
    d.post("/api/operativo/programar", json={"correos": [SUP], "desde": "2026-12-08", "hasta": "2026-12-09", "tipo": "horas", "ini": "20:00", "fin": "22:00"})
    j = s.get("/api/operativo/programados").json()
    assert list(j["dias"]) == ["2026-12-08", "2026-12-09"] and j["dias"]["2026-12-08"][0]["nombre"] == "Lara Cora Janet" and j["dias"]["2026-12-08"][0]["ini"] == "20:00"
    assert any(x["correo"] == SUP for x in d.get("/api/operativo/supervisores").json()["supervisores"])
    assert s.get("/api/operativo/supervisores").status_code == 403
    import os
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    dash = open(os.path.join(base, "app", "frontend", "dashboard.html"), encoding="utf-8").read()
    assert "function hoLider(" in dash and "/api/operativo/programados" in dash and "data-ho-t=\"horas\"" in dash


FOTO = "data:image/jpeg;base64," + __import__("base64").b64encode(b"\xff\xd8\xff" + b"x" * 6000).decode()
EVID = {"foto": FOTO, "lat": 19.4326, "lon": -99.1332, "precision": 25}


def test_conectar_y_salir_piden_foto_y_ubicacion_y_direccion_las_ve(monkeypatch, reloj):
    monkeypatch.setenv("OPERATIVO_EVIDENCIA", "1")
    c = cl()
    assert c.get("/api/operativo/estado").json()["evidencia"] is True
    assert c.post("/api/operativo/conectar").status_code == 400                                       # sin foto ni ubicación
    assert c.post("/api/operativo/conectar", json=dict(EVID, foto="data:image/jpeg;base64,AAAA")).status_code == 400
    assert c.post("/api/operativo/conectar", json=dict(EVID, lat=500)).status_code == 400
    j = c.post("/api/operativo/conectar", json=EVID).json()
    assert j["conectado"]
    reloj["v"] = dt.datetime(2026, 12, 8, 17, 0)
    assert c.post("/api/operativo/salir").status_code == 400
    assert c.post("/api/operativo/salir", json=EVID).json()["conectado"] is False
    d = cl("jeremy.resendiz@grupocsi.com", "Dirección")
    s = [x for x in d.get("/api/operativo/equipo").json()["supervisores"] if x["correo"] == SUP][0]["sesiones"][0]
    assert s["ev_a"]["lat"] == 19.4326 and s["ev_b"]["foto"]
    r = d.get("/api/operativo/foto", params={"ruta": s["ev_a"]["foto"]})
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/jpeg")
    assert cl().get("/api/operativo/foto", params={"ruta": s["ev_a"]["foto"]}).status_code == 403    # el supervisor no ve fotos
    assert d.get("/api/operativo/foto", params={"ruta": "../../etc/passwd"}).status_code in (400, 404)


def test_si_ya_paso_por_el_checador_biometrico_no_pide_foto_ni_ubicacion(monkeypatch, reloj):
    monkeypatch.setenv("OPERATIVO_EVIDENCIA", "1")
    import app.routers.checadas as ch
    monkeypatch.setattr(ch, "biometrico_del_dia", lambda correo, fecha: False)
    c = cl()
    j = c.get("/api/operativo/estado").json()
    assert j["evidencia"] is True and j["biometrico"] is False
    assert c.post("/api/operativo/conectar").status_code == 400                   # home sin checador: foto y ubicación
    monkeypatch.setattr(ch, "biometrico_del_dia", lambda correo, fecha: True)
    j = c.get("/api/operativo/estado").json()
    assert j["evidencia"] is False and j["biometrico"] is True
    assert c.post("/api/operativo/conectar").json()["conectado"] is True           # presencial: sin foto
    reloj["v"] = dt.datetime(2026, 12, 8, 17, 0)
    s = c.post("/api/operativo/salir").json()["sesiones"][0]
    assert s["b"] and "ev_a" not in s and "ev_b" not in s


def test_el_boton_de_home_programado_vive_en_la_barra_de_liderazgo():
    html = open(os.path.join(os.path.dirname(__file__), "..", "app", "frontend", "dashboard.html"), encoding="utf-8").read()
    assert "(camp === 'lider' ? HOP.btn : '')" in html and "El supervisor que lo tiene programado puede conectarse en el modo operativo" in html


def test_el_menu_de_la_celda_ofrece_programar_y_quitar_home_en_liderazgo_y_el_desplegable_no_se_cierra_al_hacer_scroll():
    html = open(os.path.join(os.path.dirname(__file__), "..", "app", "frontend", "dashboard.html"), encoding="utf-8").read()
    assert "['HO', 'Home office (programar)']" in html and "['HOQ', 'Quitar home programado']" not in html and 'data-kind="HOQ">Quitar home programado' in html
    assert "camp === 'lider' && d >= todayIso()" in html and "hoLider(camp, hs0, nm" in html
    assert ".lg-menu { overscroll-behavior: contain; }" in html


def test_los_cuadros_de_edicion_se_quedan_fijos_y_bloquean_el_scroll_de_fondo():
    html = open(os.path.join(os.path.dirname(__file__), "..", "app", "frontend", "dashboard.html"), encoding="utf-8").read()
    assert "if (p._fijo) return;" in html and "function __fuera(e)" in html and "document.addEventListener('wheel', __fuera, { passive: false });" in html


def test_el_dash_pide_foto_y_ubicacion_al_abrir_en_home_y_al_cerrar_sesion():
    html = open(os.path.join(os.path.dirname(__file__), "..", "app", "frontend", "dashboard.html"), encoding="utf-8").read()
    assert "evid('iniciar tu jornada en home', true)" in html and "evid('cerrar tu jornada en home', false)" in html
    assert "if (soloAuto || !j.programado) return;" in html and "if (j.conectado) return;" in html and "ev.stopImmediatePropagation(); antesDeSalir()" in html


def test_las_incidencias_del_menu_de_la_celda_van_en_orden_alfabetico():
    html = open(os.path.join(os.path.dirname(__file__), "..", "app", "frontend", "dashboard.html"), encoding="utf-8").read()
    assert ".sort(function (a, b) { return a[1].localeCompare(b[1], 'es', { sensitivity: 'base' }); }).map(function (c) { return '<option value=\"'" in html


def test_el_detalle_del_dia_separa_entrada_site_y_home_y_no_lista_actividades():
    html = open(os.path.join(os.path.dirname(__file__), "..", "app", "frontend", "dashboard.html"), encoding="utf-8").read()
    assert "row('Horario programado'" in html and "row('Entrada Site', rg(p.pres))" in html and "row('Entrada Home', rg(p.rem))" in html and "'Salida Home'" in html and "sigue conectado" in html
    assert "'Checador (biométrico) y Plataforma (registro del agente en Auxiliares" in html and "row('Registrada por'" not in html and "h en site + '" in html


def test_jornada_presencial_9_a_18_mas_home_de_19_a_21_son_dos_horas_extra(monkeypatch, reloj):
    from app.campanas import store as cs
    from app.routers import checadas as ch
    monkeypatch.setattr(cs, "correos", lambda: {SUP: "9001"})
    c = cl()
    reloj["v"] = dt.datetime(2026, 12, 8, 1, 0)                                            # 19:00 del lunes 7 en Ciudad de México
    reloj["v"] = dt.datetime(2026, 12, 8, 1, 0)
    c.post("/api/operativo/conectar")
    reloj["v"] = dt.datetime(2026, 12, 8, 3, 0)                                            # 21:00
    c.post("/api/operativo/salir")
    op = ch._dias_operativo("2026-12-01", {"9001": "Janet Lara"})
    rec = op[("9001", "2026-12-07")]
    ch._mezcla_presencial_remoto(rec, (540, 1080))                                         # checador de 9:00 a 18:00 ese mismo día
    assert rec["pres"]["m"] == 540 and rec["rem"]["m"] == 120
    rec["x"] = max(0, rec["pres"]["m"] + rec["rem"]["m"] - 60 - 480)
    assert rec["x"] == 120 and (rec["e"], rec["s"]) == (540, 1260)
    assert "rec[\"x\"] = max(0, rec[\"pres\"][\"m\"] + rec[\"rem\"][\"m\"] - 60 - 480)" in open(ch.__file__, encoding="utf-8").read()


def test_el_agente_con_site_y_home_el_mismo_dia_tambien_genera_extra():
    """Igual que el supervisor: 9–18 en el checador + 19–21 en home de Auxiliares = ~2 h extra por autorizar (sin tocar el home puro)."""
    from app.routers import checadas as ch
    rec = {"e": 1144, "s": 1265, "j": 121, "r": 0, "sa": 0, "x": 0, "i": [], "g": 1, "gj": 1, "gd": 1}
    ch._mezcla_presencial_remoto(rec, (545, 1084))
    assert rec["pres"]["m"] == 539 and rec["rem"]["m"] == 121
    assert max(0, rec["pres"]["m"] + rec["rem"]["m"] - 60 - 480) == 120
    src = open(ch.__file__, encoding="utf-8").read()
    assert src.count('rec["x"] = max(0, rec["pres"]["m"] + rec["rem"]["m"] - 60 - 480)') == 2          # supervisor (modo operativo) y agente (home de Auxiliares)
    html = open(os.path.join(os.path.dirname(ch.__file__), "..", "frontend", "dashboard.html"), encoding="utf-8").read()
    assert "(p.gop || (p.pres && p.rem)) && p.x > 0" in html and "if (p.gj && !(p.pres && p.rem && p.x > 0)) return;" in html


def test_home_abierto_y_luego_checa_en_site_el_home_termina_ahi_y_se_suman():
    """Home 9:00 sin cerrar (se fue la luz) y checa en la oficina 12:00–18:00: el home cuenta de 9 a 12 y el site de 12 a 18, sumados."""
    from app.routers import checadas as ch
    rec = {"e": 540, "s": None, "j": 0, "gd": 1}
    ch._mezcla_presencial_remoto(rec, (720, 1080))
    assert rec["rem"] == {"e": 540, "s": 720, "m": 180} and rec["pres"] == {"e": 720, "s": 1080, "m": 360}
    assert rec["j"] == 540 and rec["e"] == 540 and rec["s"] == 1080
    sol = {"e": 540, "s": None, "j": 0, "gd": 1}                                # sin checada de site: el home queda abierto como siempre
    ch._mezcla_presencial_remoto(sol, None)
    assert sol["s"] is None and "pres" not in sol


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


def test_direccion_solo_marca_su_conexion_sin_actividades_ni_foto(monkeypatch):
    """Jeremy, Ramsés, Luis, Arturo y Alan (Dirección): el modo operativo solo guarda hora de entrada y de salida; no registran actividades y no se les pide foto ni ubicación."""
    monkeypatch.setenv("OPERATIVO_EVIDENCIA", "1")
    d = cl("jeremy.resendiz@grupocsi.com", "Dirección")
    e = d.get("/api/operativo/estado").json()
    assert e["registra_actividades"] is False and e["evidencia"] is False and e["biometrico"] is False
    assert d.post("/api/operativo/actividad", json=act()).status_code == 403
    assert d.post("/api/operativo/conectar").json()["conectado"] is True                      # sin foto: no la pide
    assert d.post("/api/operativo/salir").json()["conectado"] is False
    ses = d.get("/api/operativo/estado").json()["sesiones"]
    assert len(ses) == 1 and ses[0]["a"] and ses[0]["b"]
    s = cl().get("/api/operativo/estado").json()                                              # el supervisor sigue como siempre
    assert s["registra_actividades"] is True
    html = open(os.path.join(os.path.dirname(__file__), "..", "app", "frontend", "operativo.html"), encoding="utf-8").read()
    assert "j.registra_actividades===false" in html


def test_horario_extemporaneo_se_programa_y_menciona_las_horas_nocturnas():
    """Dirección programa a un supervisor un horario fuera de su jornada (ej. 19:00–22:00): las horas entre 20:00 y 06:00 se mencionan como pago nocturno."""
    from app.routers import checadas as ch
    assert ch._minutos_nocturnos(19 * 60, 22 * 60) == 120                       # 20:00–22:00
    assert ch._minutos_nocturnos(9 * 60, 18 * 60) == 0
    assert ch._minutos_nocturnos(19 * 60, 23 * 60 + 59) == 239
    d = cl("jeremy.resendiz@grupocsi.com", "Dirección")
    r = d.post("/api/operativo/programar", json={"correos": [SUP], "desde": "2026-12-09", "tipo": "ext", "ini": "19:00", "fin": "22:00"})
    assert r.status_code == 200 and r.json()["cambios"] == 1
    assert d.post("/api/operativo/programar", json={"correos": [SUP], "desde": "2026-12-09", "tipo": "ext", "ini": "19:00", "fin": "19:00"}).status_code == 422
    from app.operativo import store as ostore
    assert ostore.prog_de(SUP, "2026-12-09")["tipo"] == "ext"
    assert ch._dias_extemporaneos("2026-12-01", {}) == {}
    html = open(os.path.join(os.path.dirname(ch.__file__), "..", "frontend", "dashboard.html"), encoding="utf-8").read()
    assert "['HE', 'Jornada extemporánea presencial (checador)']" in html and "se pagan como horas nocturnas" in html and "ext: x.ext || null" in html
