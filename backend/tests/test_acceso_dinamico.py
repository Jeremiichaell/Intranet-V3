"""Parche 18.13: el personal con correo de Equipo y de Liderazgo entra al dash con perfil Supervisor, sin cambiar la lista fija de accesos."""
from app.access.profiles import Perfil, directory
from tests.test_campanas import FILAS, CAMP, base, cl, crear  # noqa: F401
from tests.test_guardia import entorno  # noqa: F401  (fixture autouse)

GN = "getnetonboarding"


def test_el_lider_de_una_campana_entra_como_supervisor_y_el_agente_no(base):
    assert directory.get_profile("laura.salas@grupocsi.com") is None                                           # todavía no existe
    assert crear(cl()).status_code == 200
    assert directory.get_profile("laura.salas@grupocsi.com") == Perfil.SUPERVISOR                              # Team Leader de Getnet
    assert directory.get_profile("DANIEL.RIVERA@grupocsi.com") == Perfil.SUPERVISOR                            # ya estaba en la lista fija
    assert directory.get_profile("ana.soto@grupocsi.com") is None                                              # un agente no entra por aquí
    assert directory.get_profile("nadie@grupocsi.com") is None and directory.get_profile("") is None


def test_un_administrativo_dado_de_alta_en_liderazgo_entra_y_con_la_baja_ya_no(base):
    c = cl()
    r = c.post("/api/campanas/lideres/alta", json={"emp": "98001", "pat": "Vazquez", "mat": "", "nom": "Adrian", "rol": "administrativo", "puesto": "Analista", "ing": "2026-11-02",
                                                   "ent": "09:00", "sal": "18:00", "mail": "adrian.vazquez@grupocsi.com"})
    assert r.status_code == 200, r.text
    assert directory.get_profile("adrian.vazquez@grupocsi.com") == Perfil.SUPERVISOR
    assert c.post("/api/campanas/lideres/baja", json={"emp": "98001", "fecha": "2026-11-17", "motivo": "Otro"}).status_code == 200
    assert directory.get_profile("adrian.vazquez@grupocsi.com") is None


def test_nunca_da_perfil_direccion_ni_abre_sin_base(base, monkeypatch):
    assert crear(cl()).status_code == 200
    assert not directory.is_direccion("laura.salas@grupocsi.com")
    monkeypatch.delenv("BITACORA_DB_URL", raising=False)
    from app.bitacora import db
    from app.campanas import store as cs
    db.reset(); cs.invalidar()
    assert directory.get_profile("laura.salas@grupocsi.com") is None


# ------------------------------------------------------------------ Parche 18.14: conexión de la guardia (celular o computadora, avisos)
def test_dispositivo_de_la_entrada_y_avisos_en_el_registro(entorno):
    from app.guardias import store as gs
    assert gs.dispositivo_de("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Safari") == "cel"
    assert gs.dispositivo_de("Mozilla/5.0 (Linux; Android 14; Pixel 7) Chrome/120 Mobile Safari") == "cel"
    assert gs.dispositivo_de("Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120 Safari") == "pc"
    assert gs.dispositivo_de("") is None and gs.dispositivo_de(None) is None
    r = gs.registrar_entrada("91111", "Prueba Uno", b"\xff\xd8x", "image/jpeg", 19.4, -99.1, 30.0, "", "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Safari", entre_semana=True)
    assert r["disp"] == "cel" and r["avisos"] is False
    r2 = gs.registrar_entrada("91112", "Prueba Dos", b"\xff\xd8x", "image/jpeg", 19.4, -99.1, 30.0, "", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120", entre_semana=True)
    assert r2["disp"] == "pc"


def test_el_dash_recibe_celular_y_sin_avisos(entorno):
    from app.guardias import store as gs
    from app.routers import checadas as ch
    gs.registrar_entrada("91111", "Prueba Uno", b"\xff\xd8x", "image/jpeg", 19.4, -99.1, 30.0, "", "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Safari", entre_semana=True)
    gs.registrar_entrada("91112", "Prueba Dos", b"\xff\xd8x", "image/jpeg", 19.4, -99.1, 30.0, "", "Mozilla/5.0 (Windows NT 10.0) Chrome/120", entre_semana=True)
    hoy = gs.hoy_local().isoformat()
    cache = ch._con_guardias("conekta", {"desde": hoy, "days": {}}, {"91111": "Prueba Uno", "91112": "Prueba Dos"})
    d1, d2 = cache["days"]["91111"][hoy], cache["days"]["91112"][hoy]
    assert d1.get("gdv") == 1 and d1.get("gsa") == 1                 # celular y sin avisos
    assert "gdv" not in d2 and d2.get("gsa") == 1                    # computadora, también sin avisos
