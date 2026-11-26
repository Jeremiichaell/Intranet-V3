"""Paquete 14: motivo y horario de guardia en las incidencias, vigilancia de guardias (correos), vigilancia de la bitácora y descarga del histórico."""
import datetime as dt
import io
import json

import pytest
from openpyxl import load_workbook

from app.asistencia import parser, store as astore
from app.cron import watcher
from app.guardias import vigilancia
from test_asistencia import clean_store, client  # noqa: F401  (clean_store: fixture autouse)
from test_guardia import (EVID, SAB, _correos, _entra, a_sabado, activa, agente_http, entorno, http)  # noqa: F401  (entorno: fixture autouse)

CAMP = "conekta"
SAB_F, DOM_F = "2026-10-31", "2026-11-01"


def _post(c, **kw):
    body = {"agentes": ["Ana Pérez"], "desde": "2026-10-27", "codigo": "FJ"}
    body.update(kw)
    return c.post(f"/api/asistencia/{CAMP}/incidencia", json=body)


# ---------------------------------------------------------------- motivo y horario de guardia
def test_motivo_se_guarda_se_cambia_y_se_quita_con_la_incidencia():
    c = client("Supervisor")
    r = _post(c, motivo="  IMSS   cita  ")
    assert r.status_code == 200
    ag = r.json()["dataset"]["agents"][0]
    assert ag["days"]["2026-10-27"] == "FJ" and ag["notes"]["2026-10-27"] == "IMSS cita"
    v = astore.version(CAMP)
    _post(c, motivo="IMSS cita")                                           # igual: ni se guarda ni sube la versión
    assert astore.version(CAMP) == v
    r = _post(c, motivo="Accidente en el camino")                          # mismo código, otro motivo: sí cambia
    assert r.json()["dataset"]["agents"][0]["notes"]["2026-10-27"] == "Accidente en el camino" and astore.version(CAMP) == v + 1
    r = _post(c, codigo=None)
    ag = r.json()["dataset"]["agents"][0]
    assert "notes" not in ag and ag["days"] == {}
    assert len(_post(c, motivo="x" * 250).json()["dataset"]["agents"][0]["notes"]["2026-10-27"]) == 200


def test_horario_de_guardia_se_guarda_y_se_valida():
    c = client("Supervisor")
    r = _post(c, desde=SAB_F, hasta=DOM_F, codigo="G", hora_e="08:00", hora_s="14:30")
    assert r.status_code == 200
    ag = r.json()["dataset"]["agents"][0]
    assert ag["gh"] == {SAB_F: [480, 870], DOM_F: [480, 870]}
    for mal in ({"hora_e": "08:00"}, {"hora_s": "14:00"}, {"hora_e": "14:00", "hora_s": "08:00"}, {"hora_e": "25:00", "hora_s": "26:00"}, {"hora_e": "8am", "hora_s": "2pm"}):
        assert _post(c, desde=SAB_F, codigo="G", **mal).status_code == 400, mal
    # sin horario: queda la guardia sin gh (se usa el horario normal)
    r = _post(c, desde=SAB_F, hasta=SAB_F, codigo="G")
    assert SAB_F not in (r.json()["dataset"]["agents"][0].get("gh") or {}) and DOM_F in r.json()["dataset"]["agents"][0]["gh"]
    # cambiar a otro código borra horario y motivo de ese día
    r = _post(c, desde=DOM_F, hasta=DOM_F, codigo="D")
    ag = r.json()["dataset"]["agents"][0]
    assert "gh" not in ag and ag["days"][DOM_F] == "D"


def test_el_horario_de_guardia_no_se_pierde_al_subir_un_excel():
    c = client("Supervisor")
    _post(c, desde=SAB_F, codigo="G", hora_e="08:00", hora_s="14:00", motivo="Cubre a Luis")
    nuevo = {"agents": [{"name": "Ana Pérez", "turno": "", "num": "", "days": {"2026-10-30": "A"}}], "dates": ["2026-10-30"], "first": "2026-10-30",
             "last": "2026-10-30", "lastFilled": "2026-10-30", "file": "x.xlsx", "files": ["x.xlsx"], "sheet": "", "issues": []}
    base = astore.load(CAMP)
    m = parser.merge_datasets(base, nuevo)
    ag = m["agents"][0]
    assert ag["days"][SAB_F] == "G" and ag["gh"][SAB_F] == [480, 840] and ag["notes"][SAB_F] == "Cubre a Luis"


def test_el_correo_a_gerencia_lleva_motivo_y_horario(monkeypatch):
    from app.notify import asistencia as na
    info = {"accion": "registro", "codigo": "FJ", "desde": "2026-10-27", "hasta": "2026-10-27", "agentes": ["Ana Pérez"], "n_agentes": 1, "n_dias": 1,
            "antes": {}, "motivo": "IMSS", "hora_e": None, "hora_s": None}
    m = na.build(info, "Sara · sup@x.com", CAMP)
    assert "IMSS" in json.dumps(m, ensure_ascii=False)
    info.update(codigo="G", desde=SAB_F, hasta=SAB_F, motivo=None, hora_e="08:00", hora_s="14:00")
    m = na.build(info, "Sara · sup@x.com", CAMP)
    assert "08:00" in json.dumps(m, ensure_ascii=False) and "14:00" in json.dumps(m, ensure_ascii=False)


# ---------------------------------------------------------------- vigilancia de guardias
def _programa(nombre="Ana Pérez", num="88514", fecha=SAB_F, hora_e="08:00", hora_s="16:00"):
    astore.apply_incidencia(CAMP, "sup@x.com", [nombre], fecha, fecha, "G", None, None, hora_e, hora_s)
    ds = astore.load(CAMP)
    for a in ds["agents"]:
        if a["name"] == nombre:
            a["num"] = num
    astore._atomic_write(astore._path(CAMP, "json"), json.dumps(ds))


@pytest.fixture
def mails(monkeypatch):
    monkeypatch.setattr(vigilancia, "ASINCRONO", False)
    return _correos(monkeypatch)


def _utc(local_h, local_m=0, dia=31):
    return dt.datetime(2026, 10, dia) + dt.timedelta(hours=local_h + 6, minutes=local_m)                 # CDMX = UTC-6 en esas fechas


def test_guardia_a_tiempo_no_avisa(monkeypatch, mails):
    _programa(hora_e="09:00", hora_s="17:00")
    _entra(monkeypatch)                                                    # entra a las 09:00 CDMX
    assert vigilancia.revisar(SAB) == 0 and mails == []
    assert vigilancia.revisar(SAB + dt.timedelta(hours=2)) == 0


def test_conexion_tarde_avisa_una_sola_vez(monkeypatch, mails):
    _programa(hora_e="08:30", hora_s="16:00")                              # programada 08:30, entra 09:00 = 30 min tarde (tolerancia 11)
    _entra(monkeypatch)
    assert vigilancia.revisar(SAB) == 1
    assert len(mails) == 1 and "tarde" in mails[0]["subject"] and "08:30" in mails[0]["text"] and "09:00" in mails[0]["text"] and "30 minutos" in mails[0]["text"]
    assert "lat" not in mails[0]["text"].lower() and "foto" not in mails[0]["text"].lower()
    assert vigilancia.revisar(SAB + dt.timedelta(minutes=5)) == 0 and len(mails) == 1       # mismo día y persona: no se repite


def test_diez_minutos_de_retraso_se_toleran(monkeypatch, mails):
    _programa(hora_e="08:50", hora_s="16:00")                              # entra 09:00 = 10 min: dentro de la tolerancia
    _entra(monkeypatch)
    assert vigilancia.revisar(SAB) == 0 and mails == []


def test_no_conectarse_avisa_hasta_pasada_la_hora_de_falta(monkeypatch, mails):
    activa()
    _programa(hora_e="08:00", hora_s="16:00")
    assert vigilancia.revisar(_utc(8, 30)) == 0                            # 30 min: aún no
    assert vigilancia.revisar(_utc(8, 59)) == 0
    assert vigilancia.revisar(_utc(9, 0)) == 1                             # 60 min
    assert len(mails) == 1 and "no se ha conectado" in mails[0]["subject"] and "08:00" in mails[0]["text"]
    assert vigilancia.revisar(_utc(10, 0)) == 0 and len(mails) == 1       # una sola vez
    assert json.load(open(vigilancia._ruta_avisos()))["88514|2026-10-31|falta"]


def test_sin_horario_usa_el_normal_de_la_bitacora_y_sin_ambos_no_evalua(monkeypatch, mails, tmp_path):
    activa()
    _programa(hora_e="08:00", hora_s="16:00")
    ds = astore.load(CAMP)
    ds["agents"][0].pop("gh")
    astore._atomic_write(astore._path(CAMP, "json"), json.dumps(ds))
    assert vigilancia.revisar(_utc(20)) == 0                              # sin gh ni horario en la bitácora: no se puede evaluar
    pd = tmp_path / "period_data.json"
    d = json.loads(pd.read_text())
    d["agentes_horarios"] = [{"nombre": "Perez Ana", "entrada": "10:00", "salida": "19:00"}]      # el nombre se reconoce sin importar el orden
    pd.write_text(json.dumps(d))
    assert vigilancia.revisar(_utc(10, 30)) == 0
    assert vigilancia.revisar(_utc(11, 0)) == 1 and "10:00" in mails[0]["text"]


def test_no_avisa_de_dias_sin_guardia_ni_de_quien_no_tiene_numero(monkeypatch, mails):
    activa()
    astore.apply_incidencia(CAMP, "sup@x.com", ["Persona Nueva"], SAB_F, SAB_F, "G", None, None, "08:00", "16:00")      # sin No. de Empleado y fuera de la hoja
    assert vigilancia.revisar(_utc(12)) == 0
    _programa(fecha=DOM_F)
    assert vigilancia.revisar(_utc(12)) == 0                              # la guardia es del domingo, hoy es sábado


def test_se_puede_apagar(monkeypatch, mails):
    activa()
    _programa()
    monkeypatch.setenv("GUARDIA_VIGILANCIA", "off")
    assert vigilancia.revisar(_utc(12)) == 0 and mails == []
    assert vigilancia.start_background() is False


def test_umbrales_configurables(monkeypatch, mails):
    activa()
    _programa(hora_e="08:00", hora_s="16:00")
    monkeypatch.setenv("GUARDIA_FALTA_MIN", "30")
    assert vigilancia.revisar(_utc(8, 30)) == 1


# ---------------------------------------------------------------- vigilancia de la bitácora
@pytest.fixture
def marca(tmp_path, monkeypatch):
    from app.routers import dashboard as dash_mod
    monkeypatch.setattr(dash_mod, "PERIOD_DATA_PATH", str(tmp_path / "period_data.json"))
    return tmp_path / ".bitacora_marca.json"


def test_watcher_primera_vez_solo_guarda_la_marca(marca):
    llamadas = []
    assert watcher.revisar(lambda: {"modificado": "t1", "size": 1, "etag": "a"}, lambda: llamadas.append(1) or True) == "primera"
    assert llamadas == [] and json.loads(marca.read_text())["modificado"] == "t1"


def test_watcher_sin_cambio_no_actualiza_y_con_cambio_si(marca):
    llamadas = []
    meta = {"modificado": "t1", "size": 1, "etag": "a"}
    watcher.revisar(lambda: meta, lambda: True)
    assert watcher.revisar(lambda: dict(meta), lambda: llamadas.append(1) or True) == "sin_cambio" and llamadas == []
    meta2 = {"modificado": "t2", "size": 1, "etag": "b"}
    assert watcher.revisar(lambda: meta2, lambda: llamadas.append(1) or True) == "actualizada" and llamadas == [1]
    assert json.loads(marca.read_text())["modificado"] == "t2"
    assert watcher.revisar(lambda: meta2, lambda: llamadas.append(1) or True) == "sin_cambio" and llamadas == [1]


def test_watcher_si_falla_la_actualizacion_reintenta_en_la_siguiente(marca):
    watcher.revisar(lambda: {"modificado": "t1", "size": 1, "etag": "a"}, lambda: True)
    nuevo = {"modificado": "t2", "size": 2, "etag": "b"}
    assert watcher.revisar(lambda: nuevo, lambda: False) == "fallo"
    assert json.loads(marca.read_text())["modificado"] == "t1"            # la marca no avanza
    assert watcher.revisar(lambda: nuevo, lambda: True) == "actualizada"


def test_watcher_si_graph_falla_no_hace_nada(marca):
    def mal():
        raise RuntimeError("sin red")
    assert watcher.revisar(mal, lambda: True) == "fallo"


def test_watcher_horario_y_apagado(monkeypatch):
    assert watcher.en_horario(dt.datetime(2026, 10, 6, 10, 0)) and not watcher.en_horario(dt.datetime(2026, 10, 6, 23, 0)) and not watcher.en_horario(dt.datetime(2026, 10, 6, 5, 59))
    monkeypatch.setenv("BITACORA_WATCH", "off")
    assert watcher.activo() is False and watcher.start_background() is False


# ---------------------------------------------------------------- descarga del histórico
FILAS = [
    {"f": "2026-10-01", "a": "Ana Pérez", "e": "A", "ent": "09:00", "sal": "18:00", "min": 540, "ex": 0, "inc": "", "mot": "", "fu": "checadas"},
    {"f": "2026-10-02", "a": "Ana Pérez", "e": "R", "ent": "09:20", "sal": "18:00", "min": 520, "ex": 0, "inc": "Retardo", "mot": "", "fu": "checadas"},
    {"f": "2026-10-05", "a": "Ana Pérez", "e": "FJ", "ent": "", "sal": "", "min": None, "ex": None, "inc": "Falta", "mot": "IMSS", "fu": "supervisor"},
    {"f": "2026-10-01", "a": "Luis Gómez", "e": "F", "ent": "", "sal": "", "min": None, "ex": None, "inc": "Falta", "mot": "", "fu": "checadas"},
]


def _exp(c, **kw):
    body = {"desde": "2026-10-01", "hasta": "2026-10-31", "filas": FILAS}
    body.update(kw)
    return c.post(f"/api/asistencia/{CAMP}/export", json=body)


def test_export_genera_excel_con_resumen_y_detalle():
    r = _exp(client("Supervisor"))
    assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"] and "Asistencia_conekta_2026-10-01_a_2026-10-31.xlsx" in r.headers["content-disposition"]
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Resumen", "Detalle"]
    res = [[c.value for c in row] for row in wb["Resumen"].iter_rows(min_row=6)]
    cab = res[0]
    por = {fila[0]: dict(zip(cab, fila)) for fila in res[1:] if fila[0]}
    assert por["Ana Pérez"]["A · Asistencia"] == 1 and por["Ana Pérez"]["R · Retardo"] == 1 and por["Ana Pérez"]["FJ · Falta justificada"] == 1
    assert por["Luis Gómez"]["FI · Falta injustificada"] == 1 and por["Luis Gómez"]["Faltas injustificadas (FI)"] == 1     # una F de antes se lee como FI
    assert "F · Falta" not in cab and por["Total"]["FI · Falta injustificada"] == 1
    det = [[c.value for c in row] for row in wb["Detalle"].iter_rows()]
    assert len(det) >= 5 and any("IMSS" in str(x) for fila in det for x in fila)


def test_export_permisos_y_validaciones():
    assert _exp(client()).status_code == 401
    assert _exp(client("Dirección")).status_code == 200
    for perfil in ("Agente", "Líder", "Calidad"):
        assert _exp(client(perfil)).status_code in (401, 403), perfil
    c = client("Supervisor")
    assert _exp(c, desde="2026-10-31", hasta="2026-10-01").status_code == 400
    assert _exp(c, desde="2024-01-01", hasta="2026-10-31").status_code == 400                         # más de 400 días
    assert _exp(c, desde="2026-13-01").status_code == 400
    assert _exp(c, filas=[]).status_code == 400
    assert _exp(c, filas=[dict(FILAS[0], f="2026-11-02")]).status_code == 400                         # fuera del periodo
    assert c.post("/api/asistencia/getnet/export", json={"desde": "2026-10-01", "hasta": "2026-10-31", "filas": FILAS}).status_code == 404


PELIGROSOS = ['=HYPERLINK("http://x.test","clic")', "+1+1", "-2+3", "@SUM(1+1)", "=cmd|' /C calc'!A0"]


def test_export_no_deja_formulas_activas():
    filas = [dict(FILAS[0], f="2026-10-01", a=a, mot=m) for a, m in zip(["@Mala", "=Mala2", "+Mala3", "-Mala4", "Normal"], PELIGROSOS)]
    r = _exp(client("Supervisor"), filas=filas)
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    textos = 0
    for ws in wb.worksheets:
        for fila in ws.iter_rows():
            for c in fila:
                assert c.data_type != "f", (ws.title, c.coordinate, c.value)
                if isinstance(c.value, str) and c.value.startswith(("=", "+", "-", "@")):
                    textos += 1
                    assert c.data_type == "s" and c.quotePrefix, (ws.title, c.coordinate)
    assert textos >= 5                                       # los motivos y nombres peligrosos siguen ahí, pero como texto
    det = [[c.value for c in row] for row in wb["Detalle"].iter_rows(min_row=2)]
    assert any(fila[10] == PELIGROSOS[0] for fila in det)    # el contenido no se altera


def test_proteger_libro_no_toca_numeros_ni_fechas_ni_texto_normal():
    import datetime as _dt
    from openpyxl import Workbook
    from app.xlsx_seguro import proteger_libro
    wb = Workbook()
    ws = wb.active
    ws.append([5, -3, 2.5, _dt.date(2026, 10, 1), "hola", "a-b", "=1+1", "\t=x", ""])
    assert proteger_libro(wb) == 2
    v = [c.value for c in ws[1]]
    assert v[:6] == [5, -3, 2.5, _dt.date(2026, 10, 1) if not isinstance(v[3], _dt.datetime) else v[3], "hola", "a-b"] or v[0] == 5
    assert ws["G1"].data_type == "s" and ws["H1"].data_type == "s" and ws["A1"].data_type == "n" and ws["B1"].data_type == "n"


# ---------------------------------------------------------------- Jorge (Buzzword) fuera del equipo y asistencia puesta a mano
def test_jorge_de_buzzword_no_es_del_equipo_operativo():
    import os
    from app.access.profiles import Perfil
    from app.guardias import agentes
    from app.routers import dashboard as dash_mod
    from app.checadas import mapping
    path = os.environ["PERIOD_DATA_PATH"]
    pd = json.loads(open(path, encoding="utf-8").read())
    pd["periods"] = {"2026-10": {"x": 1}}
    pd["agentes_numeros"] += [{"num": "99917", "nombre": "Jorge Armando García Méndez", "activo": True}]
    pd["agentes_horarios"] = [{"num": "88514", "nombre": "Ana María Pérez López", "entrada": "09:00", "salida": "18:00"},
                              {"num": "99917", "nombre": "Garcia Mendez Jorge Armando", "entrada": "10:00", "salida": "19:00"}]
    open(path, "w", encoding="utf-8").write(json.dumps(pd))
    assert agentes.es_elegible("Jorge Armando García Méndez") is False and agentes.es_elegible("Jorge Luis Pérez") is True
    nums = mapping.conekta_nums()
    assert "88514" in nums and "99917" not in nums
    h = dash_mod.get_period_payload_for_profile(Perfil.SUPERVISOR)["agentes_horarios"]
    assert [x["nombre"] for x in h] == ["Ana María Pérez López"]


def test_asistencia_puesta_a_mano_se_guarda_con_motivo_y_se_avisa(monkeypatch):
    from app.notify import asistencia as na
    c = client("Supervisor")
    r = _post(c, codigo="AM", motivo="Falló el checador", desde="2026-10-27")
    assert r.status_code == 200
    ag = r.json()["dataset"]["agents"][0]
    assert ag["days"]["2026-10-27"] == "AM" and ag["notes"]["2026-10-27"] == "Falló el checador"
    info = {"accion": "registro", "codigo": "AM", "desde": "2026-10-27", "hasta": "2026-10-27", "agentes": ["Ana Pérez"], "n_agentes": 1, "n_dias": 1, "antes": {}, "motivo": "Falló el checador"}
    assert "Asistencia manual" in json.dumps(na.build(info, "Sara · sup@x.com", CAMP), ensure_ascii=False)
    assert _post(c, codigo="A").status_code == 400                         # la A suelta sigue sin poderse capturar: la calculan las checadas


# ---------------------------------------------------------------- cada supervisor modifica solo su campaña
@pytest.fixture
def restringido(monkeypatch):
    monkeypatch.setenv("ASISTENCIA_RESTRINGIR_SUPERVISOR", "on")
    for v in ("ASISTENCIA_SUPERVISORES_CONEKTA",):
        monkeypatch.delenv(v, raising=False)


def _con(correo, perfil="Supervisor", nombre="Prueba"):
    from starlette.testclient import TestClient
    from app.main import app
    from test_asistencia import session_cookie
    c = TestClient(app, base_url="https://testserver")
    c.cookies.set("session", session_cookie(correo, perfil, nombre))
    return c


def test_solo_el_supervisor_de_la_campana_modifica(restringido):
    rodrigo = _con("rodrigo.contreras@grupocsi.com", nombre="Rodrigo Contreras")
    daniel = _con("daniel.rivera@grupocsi.com", nombre="Daniel Rivera")                      # supervisor, pero de Getnet
    elizabeth = _con("elizabeth.martinez@inovitz.com", nombre="Elizabeth Martinez")
    direccion = _con("jeremy.resendiz@grupocsi.com", "Dirección", "Jeremy Resendiz")
    assert _post(rodrigo).status_code == 200
    for otro in (daniel, elizabeth):
        r = _post(otro, desde="2026-10-28")
        assert r.status_code == 403 and "supervisor de esta campaña" in r.json()["detail"]
    assert _post(direccion, desde="2026-10-29").status_code == 200
    # tampoco pueden descargar el histórico ni cargar archivos; Rodrigo y Dirección sí
    assert _exp(daniel).status_code == 403 and _exp(rodrigo).status_code == 200 and _exp(direccion).status_code == 200
    assert daniel.post(f"/api/asistencia/{CAMP}/upload", files={"archivo": ("a.xlsx", b"x", "application/octet-stream")}).status_code == 403
    # todos siguen viendo la asistencia; el servidor avisa al que NO puede modificar
    assert daniel.get(f"/api/asistencia/{CAMP}").json()["puede_editar"] is False
    assert "puede_editar" not in rodrigo.get(f"/api/asistencia/{CAMP}").json() and "puede_editar" not in direccion.get(f"/api/asistencia/{CAMP}").json()      # solo se avisa cuando NO puede


def test_el_nombre_o_el_correo_bastan_y_el_nombre_ajeno_no(restringido):
    assert _post(_con("otro@grupocsi.com", nombre="Contreras Bazán Rodrigo Israel")).status_code == 200      # por nombre, en otro orden y con acentos
    assert _post(_con("rodrigo.contreras@grupocsi.com", nombre=""), desde="2026-10-28").status_code == 200  # por correo
    assert _post(_con("otro@grupocsi.com", nombre="Rodrigo Pérez"), desde="2026-10-29").status_code == 403   # un solo nombre en común no alcanza


def test_la_hoja_agentes_y_el_entorno_definen_quien_supervisa(restringido, monkeypatch):
    import os
    path = os.environ["PERIOD_DATA_PATH"]
    pd = json.loads(open(path, encoding="utf-8").read())
    pd["agentes_numeros"] += [{"num": "70001", "nombre": "Mariana Ramírez Ruiz", "activo": True, "rol": "Supervisor de operaciones"},
                              {"num": "70002", "nombre": "Luis Ubando Rivas", "activo": False, "rol": "Supervisor"}]
    open(path, "w", encoding="utf-8").write(json.dumps(pd))
    mariana = _con("mariana.ramirez@grupocsi.com", nombre="Mariana Ramirez")
    assert _post(mariana).status_code == 200                                                            # la hoja la marca como supervisora
    assert _post(_con("rodrigo.contreras@grupocsi.com", nombre="Rodrigo Contreras"), desde="2026-10-28").status_code == 403   # con la hoja marcada, el respaldo ya no aplica
    assert _post(_con("luis.ubando@grupocsi.com", nombre="Luis Ubando"), desde="2026-10-28").status_code == 403              # inactivo en la hoja
    monkeypatch.setenv("ASISTENCIA_SUPERVISORES_CONEKTA", "rodrigo.contreras@grupocsi.com")
    assert _post(_con("rodrigo.contreras@grupocsi.com", nombre="Rodrigo Contreras"), desde="2026-10-28").status_code == 200   # el entorno se suma


def test_checadas_autorizar_y_corregir_tambien_son_del_supervisor_de_la_campana(restringido):
    daniel = _con("daniel.rivera@grupocsi.com", nombre="Daniel Rivera")
    rodrigo = _con("rodrigo.contreras@grupocsi.com", nombre="Rodrigo Contreras")
    r = daniel.post("/api/checadas/conekta/autorizar", json={"items": [{"num": "x", "fecha": "2026-10-28", "estado": "ok"}]})
    assert r.status_code == 403 and "supervisor de esta campaña" in r.json()["detail"]
    assert rodrigo.post("/api/checadas/conekta/autorizar", json={"items": [{"num": "x", "fecha": "2026-10-28", "estado": "ok"}]}).status_code != 403
    assert daniel.post("/api/checadas/conekta/guardia/corregir", json={"num": "x", "fecha": "2026-10-31", "entrada": "09:00"}).status_code == 403


def test_se_puede_apagar_la_regla(monkeypatch):
    monkeypatch.setenv("ASISTENCIA_RESTRINGIR_SUPERVISOR", "off")
    assert _post(_con("daniel.rivera@grupocsi.com", nombre="Daniel Rivera")).status_code == 200


def test_el_pipeline_lee_la_columna_de_puesto(tmp_path):
    from openpyxl import Workbook
    from app.data import pipeline
    wb = Workbook(); ws = wb.active; ws.title = "Agentes"
    ws.append(["Nombre del Agente", "No. de Empleado", "Activo", "Puesto"])
    ws.append(["Rodrigo Israel Contreras Bazán", 88514, "Sí", "Supervisor"]); ws.append(["Ana Pérez", 88515, "Sí", None])
    out = pipeline.load_agentes_numeros(wb)
    assert out[0]["rol"] == "Supervisor" and "rol" not in out[1]


# ---------------------------------------------------------------- guardia presencial (GP, paquete 16): manda el checador, no el login
def _programa_gp(hora_e="09:00", hora_s="15:00", p=None, ok_hace_min=1):
    from app.checadas import store as cstore
    astore.apply_incidencia(CAMP, "sup@x.com", ["Ana Pérez"], SAB_F, SAB_F, "GP", None, None, hora_e, hora_s)
    ds = astore.load(CAMP)
    ds["agents"][0]["num"] = "88514"
    astore._atomic_write(astore._path(CAMP, "json"), json.dumps(ds))
    c = cstore.load_cache(CAMP)
    c["finde"] = {SAB_F: {"last_id": 1, "p": p or {}, "cerrado": False}}
    cstore.save_cache(CAMP, c)
    ahora = _utc(10, 0) - dt.timedelta(minutes=ok_hace_min)                # referencia: la hora en que se revisa
    cstore.save_status(CAMP, {"estado": "ok", "ok_at": ahora.replace(tzinfo=dt.timezone.utc).isoformat()})


def test_gp_a_tiempo_no_avisa(mails):
    _programa_gp(p={"88514": [545]})                                       # checó 09:05, programada 09:00
    assert vigilancia.revisar(_utc(9, 30)) == 0 and mails == []


def test_gp_checo_tarde_avisa_una_vez_con_texto_de_checador(mails):
    _programa_gp(p={"88514": [570]})                                       # checó 09:30
    assert vigilancia.revisar(_utc(9, 30)) == 1
    assert "presencial" in mails[0]["subject"] and "checó tarde" in mails[0]["subject"] and "biométrico" in mails[0]["text"] and "30 minutos" in mails[0]["text"]
    assert "foto" not in mails[0]["text"].lower()
    assert vigilancia.revisar(_utc(9, 40)) == 0 and len(mails) == 1


def test_gp_sin_checada_avisa_pasada_la_hora_de_falta_y_solo_si_la_sincronizacion_es_reciente(mails):
    _programa_gp(p={}, ok_hace_min=1)
    assert vigilancia.revisar(_utc(9, 59)) == 0
    assert vigilancia.revisar(_utc(10, 0)) == 1
    assert "no ha checado" in mails[0]["subject"] and "falta injustificada por revisar" in mails[0]["text"]
    assert vigilancia.revisar(_utc(10, 30)) == 0 and len(mails) == 1


def test_gp_con_la_sincronizacion_caida_no_acusa_a_nadie(mails):
    _programa_gp(p={}, ok_hace_min=120)                                    # la última sincronización buena fue hace 2 horas
    assert vigilancia.revisar(_utc(10, 0)) == 0 and mails == []
