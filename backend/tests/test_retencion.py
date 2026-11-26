"""Retención de fotos y ubicaciones: a los 90 días (EVIDENCIA_RETENCION_DIAS) se borran la foto y las coordenadas; las horas y las marcas de evidencia quedan."""
import datetime as dt

from sqlalchemy import select

from app.guardias import retos, vigilancia
from app.guardias import store as gstore
from app.guardias.store import Evidencia, Registro
from test_guardia import EVID, SAB, a_sabado, activa, agente_http, entorno  # noqa: F401


def _evidencias():
    with gstore.sesion() as s:
        return [(e.tipo, e.foto, e.lat, e.lon, e.precision_m, e.foto_ok, e.ubic_ok, e.capturado) for e in s.execute(select(Evidencia).order_by(Evidencia.id)).scalars().all()]


def _guardia(monkeypatch):
    a_sabado(monkeypatch); activa(); c = agente_http()
    assert c.post("/api/guardia/entrada", json=EVID).status_code == 200
    return c


def test_no_depura_lo_que_aun_no_cumple_el_plazo(monkeypatch):
    _guardia(monkeypatch)
    r = gstore.depurar_evidencia(now=SAB + dt.timedelta(days=89))
    assert r["filas"] == 0 and r["dias"] == 90
    e = _evidencias()[0]
    assert e[1] is not None and e[2] is not None


def test_a_los_90_dias_borra_foto_y_ubicacion_pero_conserva_horas_y_marcas(monkeypatch):
    c = _guardia(monkeypatch)
    now = SAB + dt.timedelta(days=91)
    antes = gstore.del_dia("88514", SAB)
    assert gstore.depurar_evidencia(now=now, aplicar=False)["filas"] == 1                  # solo cuenta
    assert _evidencias()[0][1] is not None
    assert gstore.depurar_evidencia(now=now)["filas"] == 1
    tipo, foto, lat, lon, prec, foto_ok, ubic_ok, _ = _evidencias()[0]
    assert tipo == "entrada" and foto is None and lat is None and lon is None and prec is None
    assert foto_ok is True and ubic_ok is True                                              # sigue constando que sí hubo evidencia
    despues = gstore.del_dia("88514", SAB)
    assert despues["e"] == antes["e"] and despues["ev_e"] == (True, True)                   # la jornada y su evidencia marcada no cambian
    assert gstore.depurar_evidencia(now=now)["filas"] == 0                                   # idempotente
    with gstore.sesion() as s:
        assert s.execute(select(Registro)).scalars().all()                                   # el registro (horas) sigue ahí


def test_solo_depura_lo_vencido_y_el_plazo_se_cambia_por_variable(monkeypatch):
    _guardia(monkeypatch)
    assert gstore.depurar_evidencia(now=SAB + dt.timedelta(days=40), dias=30)["filas"] == 1
    assert gstore.retencion_dias() == 90
    monkeypatch.setenv("EVIDENCIA_RETENCION_DIAS", "30"); assert gstore.retencion_dias() == 30
    monkeypatch.setenv("EVIDENCIA_RETENCION_DIAS", "basura"); assert gstore.retencion_dias() == 90
    monkeypatch.setenv("EVIDENCIA_RETENCION_DIAS", "0"); assert gstore.retencion_dias() == 0
    assert gstore.depurar_evidencia(now=SAB + dt.timedelta(days=500))["filas"] == 0          # 0 = apagado


def test_las_verificaciones_ya_depuradas_siguen_contando_como_respondidas(monkeypatch):
    c = _guardia(monkeypatch)
    with gstore.sesion() as s:
        r = s.execute(select(Registro)).scalar_one()
        resumen_antes = retos.resumen(s, r, SAB + dt.timedelta(hours=9))
    gstore.depurar_evidencia(now=SAB + dt.timedelta(days=100))
    with gstore.sesion() as s:
        r = s.execute(select(Registro)).scalar_one()
        assert retos.resumen(s, r, SAB + dt.timedelta(hours=9)) == resumen_antes             # leer retos con evidencia depurada no falla ni cambia los conteos


def test_la_vigilancia_depura_una_vez_al_dia_despues_de_las_3(monkeypatch):
    _guardia(monkeypatch)
    vigilancia._DEPURADO.clear()
    dia = SAB + dt.timedelta(days=91)                                                       # 09:00 CDMX
    manana = dia.replace(hour=8)                                                             # 02:00 CDMX: todavía no
    assert vigilancia.depura_si_toca(manana) is None
    assert vigilancia.depura_si_toca(dia) == 1                                               # 03:00 en adelante
    assert vigilancia.depura_si_toca(dia) is None                                            # ya se hizo hoy
    monkeypatch.setenv("EVIDENCIA_RETENCION_DIAS", "0"); vigilancia._DEPURADO.clear()
    assert vigilancia.depura_si_toca(dia) is None


def test_el_comando_cuenta_y_con_aplicar_borra(monkeypatch, capsys):
    from app.guardias import depurar
    _guardia(monkeypatch)
    monkeypatch.setattr(gstore, "ahora", lambda: SAB + dt.timedelta(days=120))
    assert depurar.main([]) == 0 and "Capturas con foto o ubicación vencidas: 1" in capsys.readouterr().out and _evidencias()[0][1] is not None
    assert depurar.main(["--aplicar"]) == 0 and _evidencias()[0][1] is None
