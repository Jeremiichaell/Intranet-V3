"""
Pruebas del módulo de asistencia. Correr desde backend/:   python -m pytest tests -q
(requiere: pip install pytest httpx)
"""
import asyncio
import base64
import datetime as dt
import io
import json
import os
import shutil

import pytest
from itsdangerous import TimestampSigner
from openpyxl import Workbook
from starlette.testclient import TestClient

from app.asistencia import parser, store
from app.main import app
from app.routers import asistencia as router_mod

TODAY = dt.date.today()


def make_xlsx(rows, start, ndays, extra_sheet=True, headers=("No. de Empleado", "Agente", "Turno / horario (opcional)")):
    """rows: [(num, nombre, turno, [códigos por día...])]"""
    wb = Workbook()
    if extra_sheet:
        wb.active.title = "Instrucciones"
        ws = wb.create_sheet("Asistencia")
    else:
        ws = wb.active
        ws.title = "Asistencia"
    for j, h in enumerate(headers, 1):
        ws.cell(1, j, h)
    for i in range(ndays):
        ws.cell(1, 4 + i, start + dt.timedelta(days=i))
    for r, (num, nm, tn, codes) in enumerate(rows, 2):
        ws.cell(r, 1, num); ws.cell(r, 2, nm); ws.cell(r, 3, tn)
        for k, c in enumerate(codes):
            if c is not None:
                ws.cell(r, 4 + k, c)
    bio = io.BytesIO(); wb.save(bio)
    return bio.getvalue()


def session_cookie(correo="sup@example.com", perfil="Supervisor", nombre="Prueba"):
    data = base64.b64encode(json.dumps({"correo": correo, "nombre": nombre, "perfil": perfil}).encode("utf-8"))
    return TimestampSigner(os.environ["SESSION_SECRET"]).sign(data).decode("utf-8")


@pytest.fixture(autouse=True)
def clean_store():
    d = store.data_dir()
    for n in os.listdir(d):
        p = os.path.join(d, n)
        shutil.rmtree(p) if os.path.isdir(p) else os.unlink(p)
    yield


def client(perfil=None, correo="sup@example.com"):
    c = TestClient(app, base_url="https://testserver")
    if perfil:
        c.cookies.set("session", session_cookie(correo, perfil))
    return c


START = dt.date(2026, 10, 1)
ROWS = [
    ("1001", "Ana Pérez", "Mat.", ["A", "A", "A", "A", "A", "A", "D", "A", "A", "A"]),
    ("1002", "Luis Gómez", "Vesp.", ["D", "A", "A", "A", "V", "V", "A", "A", "FJ", None]),
    (None, "Agente Ejemplo 01 (borrar)", "x", ["A"] * 10),
]


# ------------------------------------------------------------------ parser
def test_parser_lee_plantilla_y_recorta_fechas():
    ds = parser.parse_upload("t.xlsx", make_xlsx(ROWS, START, 400), today="2026-10-05")
    assert [a["name"] for a in ds["agents"]] == ["Ana Pérez", "Luis Gómez"]      # la fila (borrar) se ignora
    assert ds["agents"][0]["num"] == "1001" and ds["agents"][1]["turno"] == "Vesp."
    assert ds["first"] == "2026-10-01" and ds["lastFilled"] == "2026-10-10"
    assert ds["last"] == "2026-10-12"            # hoy(5-oct)+7 = 12-oct > último capturado (10-oct)
    assert len(ds["dates"]) == 12                # no arrastra las 400 columnas
    assert ds["agents"][1]["days"]["2026-10-05"] == "V"
    assert ds["sheet"] == "Asistencia"


def test_parser_codigos_invalidos_y_vacios():
    rows = [("1", "Ana", "", ["A", "xx", None, "A"]), ("2", "Beto", "", ["A", "A", "A", "A"])]
    ds = parser.parse_upload("t.xlsx", make_xlsx(rows, START, 4), today="2026-10-01")
    assert ds["agents"][0]["days"]["2026-10-02"] == "?"
    assert any("código no válido" in t for t in ds["issues"])
    assert any("sin captura" in t for t in ds["issues"])
    assert "2026-10-03" not in ds["agents"][0]["days"]


def test_parser_errores_claros():
    with pytest.raises(parser.ParseError, match="no parece un libro"):
        parser.parse_upload("x.xlsx", b"esto no es un excel")
    with pytest.raises(parser.ParseError, match=r"\.xls antiguo"):
        parser.parse_upload("x.xls", b"abc")
    with pytest.raises(parser.ParseError, match="encabezado con fechas"):
        parser.parse_upload("x.csv", b"Agente,Turno\nAna,Mat\n")
    with pytest.raises(parser.ParseError, match="Formato no soportado"):
        parser.parse_upload("x.pdf", b"abc")
    with pytest.raises(parser.ParseError, match="ningún código"):
        parser.parse_upload("x.xlsx", make_xlsx([("1", "Ana", "", [None] * 5)], START, 5))


def test_parser_rechaza_zip_bomb(monkeypatch):
    monkeypatch.setattr(parser, "MAX_UNCOMPRESSED_BYTES", 1000)
    with pytest.raises(parser.ParseError, match="demasiado grande"):
        parser.parse_upload("x.xlsx", make_xlsx(ROWS[:2], START, 10))


def test_parser_csv():
    csv = "Nombre;Turno;2026-10-01;2026-10-02;2026-10-03\nAna;Mat;A;D;A\nBeto;Mat;V;V;A\n".encode()
    ds = parser.parse_upload("a.csv", csv, today="2026-10-03")
    assert ds["agents"][1]["days"] == {"2026-10-01": "V", "2026-10-02": "V", "2026-10-03": "A"}


def test_merge_gana_el_archivo_nuevo_y_suma_meses():
    a = parser.parse_upload("a.xlsx", make_xlsx(ROWS[:2], START, 10), today="2026-10-01")
    b_rows = [("1001", "PEREZ ANA", "Noche", ["D", "D", "D"]), ("1003", "Nuevo", "", ["A", "A", "A"])]
    b = parser.parse_upload("b.xlsx", make_xlsx(b_rows, dt.date(2026, 10, 9), 3), today="2026-10-01")
    m = parser.merge_datasets(a, b)
    ana = [x for x in m["agents"] if x["num"] == "1001"]
    assert len(ana) == 1 and ana[0]["name"] == "Ana Pérez"                   # mismo agente aunque cambie el orden/acentos
    assert ana[0]["days"]["2026-10-09"] == "D" and ana[0]["turno"] == "Noche"  # gana el nuevo
    assert ana[0]["days"]["2026-10-01"] == "A"                                # lo anterior se conserva
    assert len(m["agents"]) == 3 and m["files"] == ["a.xlsx", "b.xlsx"]


# ------------------------------------------------------------------ API
def test_sin_sesion_401():
    c = client()
    assert c.get("/api/asistencia/conekta").status_code == 401
    assert c.post("/api/asistencia/conekta/upload", files={"archivo": ("a.xlsx", b"x")}).status_code == 401
    assert c.get("/api/asistencia/conekta/stream").status_code == 401


def test_campana_no_habilitada_404():
    assert client("Supervisor").get("/api/asistencia/getnet").status_code == 404


def test_flujo_supervisor_subir_leer_sumar():
    c = client("Supervisor")
    r = c.get("/api/asistencia/conekta"); assert r.status_code == 200 and r.json() == {"version": 0, "dataset": None}
    r = c.post("/api/asistencia/conekta/upload", files={"archivo": ("a.xlsx", make_xlsx(ROWS[:2], START, 10))})
    assert r.status_code == 200, r.text
    j = r.json(); assert j["version"] == 1 and len(j["dataset"]["agents"]) == 2 and "updated_by" not in j["dataset"]
    nuevo = make_xlsx([("1001", "Ana Pérez", "", ["D", "D", "D"])], dt.date(2026, 10, 3), 3)
    r = c.post("/api/asistencia/conekta/upload", files={"archivo": ("b.xlsx", nuevo)})
    assert r.json()["version"] == 2
    got = c.get("/api/asistencia/conekta").json()["dataset"]
    assert got["agents"][0]["days"]["2026-10-03"] == "D" and got["files"] == ["a.xlsx", "b.xlsx"]
    assert c.get("/api/asistencia/conekta/version").json() == {"version": 2}
    log = open(os.path.join(store.data_dir(), "conekta.log.jsonl"), encoding="utf-8").read().splitlines()
    assert len(log) == 2 and json.loads(log[0])["who"] == "sup@example.com"
    assert len(os.listdir(os.path.join(store.data_dir(), "uploads", "conekta"))) == 2


def test_archivo_malo_400_y_no_toca_lo_guardado():
    c = client("Supervisor")
    c.post("/api/asistencia/conekta/upload", files={"archivo": ("a.xlsx", make_xlsx(ROWS[:2], START, 10))})
    r = c.post("/api/asistencia/conekta/upload", files={"archivo": ("malo.xlsx", b"basura")})
    assert r.status_code == 400 and "libro de Excel" in r.json()["detail"]
    assert c.get("/api/asistencia/conekta").json()["version"] == 1


def test_permisos_reemplazar_y_borrar():
    sup, dire = client("Supervisor"), client("Dirección", "dir@example.com")
    f = {"archivo": ("a.xlsx", make_xlsx(ROWS[:2], START, 10))}
    sup.post("/api/asistencia/conekta/upload", files=f)
    assert sup.post("/api/asistencia/conekta/upload?modo=reemplazar", files={"archivo": ("a.xlsx", make_xlsx(ROWS[:1], START, 10))}).status_code == 403
    assert sup.delete("/api/asistencia/conekta").status_code == 403
    r = dire.post("/api/asistencia/conekta/upload?modo=reemplazar", files={"archivo": ("c.xlsx", make_xlsx(ROWS[:1], START, 10))})
    assert r.status_code == 200 and len(r.json()["dataset"]["agents"]) == 1
    assert dire.delete("/api/asistencia/conekta").json()["dataset"] is None
    assert sup.get("/api/asistencia/conekta").json() == {"version": 3, "dataset": None}   # la versión no vuelve a 0
    assert sup.post("/api/asistencia/conekta/upload?modo=xx", files=f).status_code == 400


def test_perfil_invalido_403():
    c = TestClient(app, base_url="https://testserver")
    c.cookies.set("session", session_cookie(perfil="Otro"))
    assert c.post("/api/asistencia/conekta/upload", files={"archivo": ("a.xlsx", b"x")}).status_code == 403


# ------------------------------------------------------------------ tiempo real
def test_sse_avisa_cuando_cambia_la_version():
    async def run():
        async def never():
            return False
        got = []

        async def reader():
            async for chunk in router_mod.sse_events("conekta", never, poll=0.05, ping=0.1, max_events=2):
                got.append(chunk)

        t = asyncio.create_task(reader())
        await asyncio.sleep(0.3)                                   # versión 0 + varios pings
        await asyncio.to_thread(store.apply_upload, "conekta", "a.xlsx", make_xlsx(ROWS[:2], START, 10), "x@y.z")
        await asyncio.wait_for(t, 3)
        return got

    got = asyncio.run(run())
    versions = [json.loads(c.split("data: ")[1]) ["version"] for c in got if c.startswith("event: version")]
    assert versions == [0, 1] and any(c.startswith(": ping") for c in got)


def test_sse_termina_si_el_cliente_se_desconecta():
    async def run():
        async def gone():
            return True
        return [c async for c in router_mod.sse_events("conekta", gone, poll=0.01)]
    assert asyncio.run(run()) == ["retry: 3000\n\n"]


def test_codigos_de_las_reglas_de_asistencia():
    """26-oct-2026: A, R (retardo), F (falta), INCG (incapacidad) además de D, V, FJ y FI. 31-oct-2026: la F ya no existe, una F o «falta» se lee como FI; GP = guardia presencial."""
    from app.asistencia.parser import norm_code
    esperado = {"A": "A", "R": "R", "r": "R", "Retardo": "R", "F": "FI", "falta": "FI", "GP": "GP", "Guardia presencial": "GP", "INCG": "INCG", "Incapacidad": "INCG",
                "D": "D", "V": "V", "FJ": "FJ", "FI": "FI", "F I": "FI", "Falta injustificada": "FI"}
    for crudo, codigo in esperado.items():
        assert norm_code(crudo) == ("code", codigo, None), crudo
    assert norm_code("XYZ")[0] == "unk" and norm_code(" ")[0] == "blank"


# ------------------------------------------------------------------ incidencias capturadas en el dash
def test_incidencia_registra_y_quita_sin_excel():
    c = client("Supervisor")
    r = c.post("/api/asistencia/conekta/incidencia", json={"agentes": ["Ana Pérez"], "desde": "2026-10-24", "hasta": "2026-10-26", "codigo": "D"})
    assert r.status_code == 200
    ds = r.json()["dataset"]
    assert ds["agents"][0]["name"] == "Ana Pérez"
    assert ds["agents"][0]["days"] == {"2026-10-24": "D", "2026-10-25": "D", "2026-10-26": "D"}
    assert ds["first"] == "2026-10-24" and ds["last"] == "2026-10-26" and len(ds["dates"]) == 3
    # la versión sube y todos los usuarios ven lo mismo
    assert r.json()["version"] == 1
    assert client("Dirección").get("/api/asistencia/conekta").json()["dataset"]["agents"][0]["days"]["2026-10-25"] == "D"
    # cambia un día y quita otro
    c.post("/api/asistencia/conekta/incidencia", json={"agentes": ["ana perez"], "desde": "2026-10-25", "codigo": "V"})
    c.post("/api/asistencia/conekta/incidencia", json={"agentes": ["Ana Pérez"], "desde": "2026-10-24", "codigo": None})
    days = c.get("/api/asistencia/conekta").json()["dataset"]["agents"][0]["days"]
    assert days == {"2026-10-25": "V", "2026-10-26": "D"}                  # el nombre se reconoce sin acentos ni mayúsculas
    assert len(c.get("/api/asistencia/conekta").json()["dataset"]["agents"]) == 1


def test_incidencia_se_suma_a_un_excel_y_varios_agentes():
    c = client("Supervisor")
    c.post("/api/asistencia/conekta/upload", files={"archivo": ("a.xlsx", make_xlsx(ROWS[:2], START, 10), "application/octet-stream")})
    r = c.post("/api/asistencia/conekta/incidencia", json={"agentes": ["Ana Pérez", "Luis Gómez"], "desde": "2026-10-02", "hasta": "2026-10-03", "codigo": "FI"})
    ds = r.json()["dataset"]
    assert {a["name"]: a["days"]["2026-10-03"] for a in ds["agents"]} == {"Ana Pérez": "FI", "Luis Gómez": "FI"}
    assert ds["agents"][0]["days"]["2026-10-01"] == "A"                       # lo demás del Excel queda igual
    assert len(ds["agents"]) == 2


def test_incidencia_validaciones_y_permisos():
    c = client("Supervisor")
    ok = {"agentes": ["Ana"], "desde": "2026-10-24", "codigo": "D"}
    for bad in ({**ok, "codigo": "A"}, {**ok, "codigo": "R"}, {**ok, "codigo": "F"},            # asistencia/retardo/falta NO se capturan
                {**ok, "desde": "24/10/2026"}, {**ok, "hasta": "2026-10-20"}, {**ok, "hasta": "2027-01-30"}, {**ok, "agentes": ["  "]}):
        assert c.post("/api/asistencia/conekta/incidencia", json=bad).status_code in (400, 422), bad
    assert client().post("/api/asistencia/conekta/incidencia", json=ok).status_code == 401
    assert c.post("/api/asistencia/getnet/incidencia", json=ok).status_code == 404
    assert store.load("conekta") is None                                             # nada se guardó por error
    assert c.post("/api/asistencia/conekta/incidencia", json={**ok, "codigo": None}).status_code == 200
    assert store.load("conekta") is None                                             # quitar de la nada no crea datos
    assert client("Dirección").post("/api/asistencia/conekta/incidencia", json=ok).status_code == 200


# ------------------------------------------------------------------ correo de aviso por cada incidencia
class FakeSMTP:
    sent, fail = [], False

    def __init__(self, host, port, timeout=None, **kw):
        self.host, self.port = host, port

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, context=None):
        pass

    def login(self, user, pwd):
        pass

    def send_message(self, msg):
        if FakeSMTP.fail:
            raise OSError("servidor de correo caído")
        FakeSMTP.sent.append(msg)


@pytest.fixture
def correo(monkeypatch):
    import smtplib
    FakeSMTP.sent, FakeSMTP.fail = [], False
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setenv("MAIL_SMTP_HOST", "smtp.prueba")
    monkeypatch.setenv("MAIL_FROM", "dashboard@grupocsi.com")
    monkeypatch.delenv("MAIL_TRANSPORT", raising=False)
    monkeypatch.delenv("ASISTENCIA_NOTIFY_TO", raising=False)
    return FakeSMTP


def _sup():
    c = TestClient(app, base_url="https://testserver")
    c.cookies.set("session", session_cookie("sup@grupocsi.com", "Supervisor", "Sara Supervisora"))
    return c


def _log():
    with open(store._path("conekta", "log.jsonl"), encoding="utf-8") as f:
        return [json.loads(x) for x in f]


def test_correo_registro_cambio_y_quitar(correo):
    c = _sup()
    body = {"agentes": ["Ana Pérez"], "desde": "2026-10-27", "hasta": "2026-10-28", "codigo": "V"}
    assert c.post("/api/asistencia/conekta/incidencia", json=body).status_code == 200
    assert len(correo.sent) == 1
    m = correo.sent[0]
    assert m["To"] == "ramses.sanchez@grupocsi.com, jeremy.resendiz@grupocsi.com"          # gerencia, por omisión
    assert m["From"] == "dashboard@grupocsi.com"
    assert "Registro Vacaciones" in m["Subject"] and "Ana Pérez" in m["Subject"]
    txt = m.get_body(("plain",)).get_content()
    assert "Responsable de la carga: Sara Supervisora · sup@grupocsi.com · perfil Supervisor" in txt and "27 oct 2026" in txt and "sin captura" in txt
    # cambio: de vacaciones a falta justificada en un día
    c.post("/api/asistencia/conekta/incidencia", json={**body, "hasta": "2026-10-27", "codigo": "FJ"})
    assert "Cambio Falta justificada" in correo.sent[1]["Subject"] and "Vacaciones (1 día)" in correo.sent[1].get_body(("plain",)).get_content()
    # lo mismo otra vez: no cambia nada -> ni se guarda ni se avisa
    v = store.version("conekta")
    c.post("/api/asistencia/conekta/incidencia", json={**body, "hasta": "2026-10-27", "codigo": "FJ"})
    assert len(correo.sent) == 2 and store.version("conekta") == v
    # quitar
    c.post("/api/asistencia/conekta/incidencia", json={**body, "hasta": "2026-10-27", "codigo": None})
    assert "Se quitó" in correo.sent[2]["Subject"]
    # quitar de nuevo (ya no hay nada) -> sin aviso
    c.post("/api/asistencia/conekta/incidencia", json={**body, "hasta": "2026-10-27", "codigo": None})
    assert len(correo.sent) == 3
    assert [e["ok"] for e in _log() if e["action"] == "correo"] == [True, True, True]


def test_correo_todo_el_equipo_un_solo_aviso(correo):
    nombres = [f"Agente {i:02d}" for i in range(1, 21)]
    _sup().post("/api/asistencia/conekta/incidencia", json={"agentes": nombres, "desde": "2026-11-02", "codigo": "D"})
    assert len(correo.sent) == 1
    assert "20 agentes" in correo.sent[0]["Subject"] and "y 5 más" in correo.sent[0].get_body(("plain",)).get_content()


def test_correo_falla_o_no_esta_configurado_no_impide_guardar(correo, monkeypatch):
    correo.fail = True
    r = _sup().post("/api/asistencia/conekta/incidencia", json={"agentes": ["Ana"], "desde": "2026-10-27", "codigo": "D"})
    assert r.status_code == 200 and r.json()["dataset"]["agents"][0]["days"] == {"2026-10-27": "D"}
    ev = [e for e in _log() if e["action"] == "correo"][-1]
    assert ev["ok"] is False and "caído" in ev["detalle"]
    monkeypatch.delenv("MAIL_SMTP_HOST")
    r = _sup().post("/api/asistencia/conekta/incidencia", json={"agentes": ["Ana"], "desde": "2026-10-28", "codigo": "D"})
    assert r.status_code == 200
    assert "no configurado" in [e for e in _log() if e["action"] == "correo"][-1]["detalle"]


def test_correo_destinatarios_por_entorno_y_graph(correo, monkeypatch):
    from app.notify import mailer
    assert mailer.parse_recipients(" a@x.com; b@x.com ,mal, A@x.com") == ["a@x.com", "b@x.com"]
    monkeypatch.setenv("ASISTENCIA_NOTIFY_TO", "otro@grupocsi.com")
    monkeypatch.delenv("MAIL_SMTP_HOST")
    monkeypatch.setenv("MAIL_GRAPH_SENDER", "dashboard@grupocsi.com")
    llamadas = []

    class R:
        status_code = 202
        text = ""

    monkeypatch.setattr("app.graph.sharepoint._get_app_token", lambda: "tok")
    monkeypatch.setattr(mailer.requests, "post", lambda url, json=None, headers=None, timeout=None: (llamadas.append((url, json, headers)), R())[1])
    _sup().post("/api/asistencia/conekta/incidencia", json={"agentes": ["Ana"], "desde": "2026-10-27", "codigo": "INCG"})
    url, js, hd = llamadas[0]
    assert url.endswith("/users/dashboard@grupocsi.com/sendMail") and hd["Authorization"] == "Bearer tok"
    assert js["message"]["toRecipients"] == [{"emailAddress": {"address": "otro@grupocsi.com"}}] and "Incapacidad" in js["message"]["subject"]
