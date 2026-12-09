"""Parche 19.0.7: horario extemporáneo de agentes (también el mismo día, quita la FI) y modo operativo de Dirección."""
from app.asistencia import extemporaneo, home, store  # noqa: F401
from test_asistencia import client  # noqa: F401
from test_auxiliares import activa, agente_http, avanza, pasa, reloj, _inicia, _sup, D0, NUM  # noqa: F401
from test_guardia import entorno, http  # noqa: F401  (entorno: fixture autouse)
from test_parche_18_28 import NOMBRE, regla  # noqa: F401
from tests.test_campanas import base  # noqa: F401


def _ext(c, desde="2026-11-03", hasta=None, ini="22:00", fin="23:59", quitar=False, nombres=(NOMBRE,)):
    return c.post("/api/asistencia/conekta/extemporaneo", json={"agentes": list(nombres), "desde": desde, "hasta": hasta or desde, "ini": ini, "fin": fin, "quitar": quitar})


def test_el_supervisor_programa_horario_extemporaneo_el_mismo_dia_y_se_quita_la_fi(regla):
    sup = client("Supervisor")
    assert sup.post("/api/asistencia/conekta/incidencia", json={"agentes": [NOMBRE], "desde": "2026-11-03", "codigo": "FI"}).status_code == 200
    r = _ext(sup)                                                            # son las 4 pm y se le programa a las 10 pm
    assert r.status_code == 200 and r.json()["cambios"] == 1 and r.json()["fi_quitadas"] == 1
    a = [x for x in store.load("conekta")["agents"] if x["name"] == NOMBRE][0]
    assert a["days"].get("2026-11-03") != "FI"
    assert _ext(sup).json()["cambios"] == 0                                  # ya estaba así
    d = extemporaneo.dias_de("conekta", "2026-11-01", {NUM: NOMBRE})
    assert d[(NUM, "2026-11-03")] == {"ini": "22:00", "fin": "23:59", "modo": "presencial", "noct": 119}
    assert _ext(sup, ini="22:00", fin="22:00").status_code == 400            # misma hora de inicio y fin: error (fin menor = madrugada, día siguiente)
    q = _ext(sup, quitar=True)
    assert q.json()["cambios"] == 1 and extemporaneo.dias_de("conekta", "2026-11-01", {NUM: NOMBRE}) == {}


def test_horas_nocturnas_entre_las_20_y_las_6():
    assert extemporaneo.minutos_nocturnos(19 * 60, 22 * 60) == 120
    assert extemporaneo.minutos_nocturnos(9 * 60, 18 * 60) == 0
    assert extemporaneo.minutos_nocturnos(5 * 60, 7 * 60) == 60


def test_janet_trabaja_facturas_como_un_ejecutivo_el_tiempo_se_calcula_y_descarga_su_bitacora(base, tmp_path, monkeypatch):
    """Su parte operativa: busca la factura, la tipifica (estatus + comentario + contacto) y queda una actividad Operativa con inicio y fin calculados; no captura horas."""
    import datetime as dt
    import io
    import openpyxl
    from app.auxiliares import store as ax
    from app.facturas import motor
    from app.operativo import store as ostore
    from tests.test_campanas import crear
    from tests.test_parche_19_0_6 import cl
    monkeypatch.setattr(motor.astore, "data_dir", lambda: str(tmp_path))
    t = {"v": dt.datetime(2026, 12, 8, 9, 30)}
    monkeypatch.setattr(ax, "ahora", lambda: t["v"])
    monkeypatch.setattr(ostore, "ahora_local", lambda: t["v"])
    monkeypatch.setattr("app.routers.facturas._ahora", lambda: t["v"])
    monkeypatch.setattr(motor, "es_mesa_ir", lambda n: True)                           # la campaña de la fixture hace de «Mesa de Facturación IR»
    assert crear().status_code == 200
    slug = "getnetonboarding"
    motor.fijar_config(slug, True, None)
    f, _ = motor.leer_lote(b"Document,Cust_Name,Zona,Estatus\nF-100,ACME,DF,Legal\n", "x.csv")
    motor.cargar_lote(slug, f, "x.csv", "janet@x.com", "", t["v"], "2026-12-08", {}, "tracker")
    j = cl()
    e = j.get("/api/operativo/estado").json()
    assert e["facturas"] and e["facturas"]["catalogo"] and e["facturas"]["medios"]
    assert j.post("/api/operativo/actividad", json={"tipo": "Operativa", "ref": "F-100", "ini": "09:00", "fin": "09:10", "comentario": "x"}).status_code == 422     # ya no se captura a mano
    assert j.post("/api/operativo/facturas/buscar", json={"doc": "F-100"}).json()["encontrada"] is True
    t["v"] = dt.datetime(2026, 12, 8, 9, 47)                                              # estuvo 17 minutos
    est = [c["nombre"] for c in e["facturas"]["catalogo"]][0]
    assert j.post("/api/operativo/facturas/mov", json={"doc": "F-100", "est": est, "comentarios": "ok"}).status_code == 422       # comentario sin palabras
    r = j.post("/api/operativo/facturas/mov", json={"doc": "F-100", "est": est, "comentarios": "Se envió la factura al cliente", "medio": "Correo"})
    assert r.status_code == 200
    a = r.json()["estado"]["actividades"][0]
    assert (a["tipo"], a["ref"], a["ini"], a["fin"], a["est"], a["medio"]) == ("Operativa", "F-100", "09:30", "09:47", est, "Correo")
    assert j.get("/api/operativo/estado").json()["facturas"]["trabajando"] is None
    x = j.get("/api/operativo/bitacora.xlsx")
    assert x.status_code == 200
    ws = openpyxl.load_workbook(io.BytesIO(x.content)).active
    fila = [c.value for c in ws[2]]
    assert fila[:3] == ["2026-12-08", "Operativa", "F-100"] and fila[7] == 17
    assert cl("jeremy.resendiz@grupocsi.com", "Dirección").post("/api/operativo/facturas/buscar", json={"doc": "F-100"}).status_code == 404


def test_solo_la_mesa_de_ir_cambia_las_demas_campanas_con_facturas_siguen_igual(base, tmp_path, monkeypatch):
    from app.facturas import motor
    from tests.test_campanas import crear
    from tests.test_parche_19_0_6 import cl
    monkeypatch.setattr(motor.astore, "data_dir", lambda: str(tmp_path))
    assert crear().status_code == 200                                              # Getnet Onboarding, aunque se active el módulo de facturas
    motor.fijar_config("getnetonboarding", True, None)
    assert cl().get("/api/operativo/estado").json()["facturas"] is None            # su supervisor ve el modo operativo general
    assert motor.es_mesa_ir("Ingersoll Rand Mesa de Facturación") and motor.es_mesa_ir("Mesa de Control IR") and not motor.es_mesa_ir("Getnet Onboarding")


def test_alta_de_personal_acepta_turno_de_madrugada_10pm_a_6am():
    import datetime as dt
    from app.campanas import validar as VC
    def val(**k):
        f = {"_fila": 2, "emp": "5010008", "pat": "Luna", "mat": "", "nom": "Marta", "rol": "Agente", "ing": "2026-12-09", "ent": "22:00", "sal": "06:00", **k}
        return VC.validar_personal([f], VC.Contexto(dt.date(2026, 12, 8), {}, {}, campana={"posiciones": [], "multi": False}))[0]
    r = val()
    assert not r["er"], r["er"]                                                 # antes: «La salida debe ser después de la entrada»
    assert not val(ci="01:00", cf="02:00")["er"]                                     # comida después de la medianoche
    assert not val(ci="23:30", cf="00:30")["er"]
    assert val(ci="07:00", cf="08:00")["er"]                                         # fuera del turno
    assert val(sal="22:00")["er"]                                                    # misma hora: sigue mal
    assert not val(ent="09:00", sal="18:00")["er"]                                   # el turno de día no cambia


def test_el_numero_de_empleado_acepta_hasta_12_digitos():
    import datetime as dt
    from app.campanas import validar as VC
    def val(emp):
        f = {"_fila": 2, "emp": emp, "pat": "Luna", "mat": "", "nom": "Marta", "rol": "Agente", "ing": "2026-12-09", "ent": "09:00", "sal": "18:00"}
        return VC.validar_personal([f], VC.Contexto(dt.date(2026, 12, 8), {}, {}, campana={"posiciones": [], "multi": False}))[0]
    assert not val("50100087")["er"] and not val("501000871234")["er"]      # 8 y 12 dígitos
    assert val("5010008712345")["er"] and val("12")["er"] and val("50A")["er"]


def test_el_supervisor_en_sitio_se_conecta_sin_home_programado_y_el_dash_arranca_el_contador(monkeypatch):
    """Con la regla de home programado, quien ya checó en el biométrico (en sitio) puede conectarse; el dash lo conecta solo al abrir (también Dirección)."""
    import os
    from app.routers import checadas
    from tests.test_parche_19_0_6 import cl
    monkeypatch.setenv("OPERATIVO_HOME_PROGRAMADO", "1")
    s = cl()
    assert s.get("/api/operativo/estado").json()["puede_conectar"] is False and s.post("/api/operativo/conectar").status_code == 403
    monkeypatch.setattr(checadas, "biometrico_del_dia", lambda correo, fecha: True)
    assert s.get("/api/operativo/estado").json()["puede_conectar"] is True
    assert s.post("/api/operativo/conectar").json()["conectado"] is True
    html = open(os.path.join(os.path.dirname(__file__), "..", "app", "frontend", "dashboard.html"), encoding="utf-8").read()
    assert "api('POST', '/api/operativo/conectar').catch" in html and "p === 'Supervisor' || p === 'Dirección'" in html
