"""Parche 19.0.8: el agente de Conekta contesta las preguntas del ticket (SMB/Enterprise, subcategoría, hora en que llegó), deja comentarios, el ticket guarda su historial de
movimientos y supervisor/Dirección descarga el concentrado."""
import datetime as dt

import pytest

from app.auxiliares import store, tickets

CATALOGO_PRUEBA = [
    {"catg": "CUENTA", "sub": "Cambio de MCC", "sla": "72 hrs hábiles", "est": "En espera"},
    {"catg": "Buyer", "sub": "Cargos no reconocidos", "sla": "", "est": "Resuelto"},
]


@pytest.fixture(autouse=True)
def _cat(monkeypatch, tmp_path):
    monkeypatch.setattr(tickets, "_ruta", lambda: str(tmp_path / "t.json"))
    monkeypatch.setattr(tickets, "catalogo", lambda: CATALOGO_PRUEBA)
    yield


def _en_linea(num):
    t0 = store.ahora().replace(hour=17, minute=0, second=0, microsecond=0)
    store.iniciar("conekta", num, "Agente " + num, "home", t0)
    return num, t0


def m(t0, minutos):
    return t0 + dt.timedelta(minutes=minutos)


def hhmm(t):
    return store.local(t).strftime("%H:%M")


def ficha(num, tk, now):
    return {x["tk"]: x for x in tickets.para_pantalla("conekta", num, now)["lista"]}[tk]


def test_sin_contestar_las_preguntas_no_se_puede_espera_escalar_ni_cerrar_y_despues_si():
    num, t0 = _en_linea("E77")
    tickets.tomar(num, "500001", m(t0, 1))                                          # tomarlo no pide nada
    assert ficha(num, "500001", m(t0, 2))["completo"] is False
    for que in ("espera", "escalado", "cerrado"):
        with pytest.raises(store.Conflicto):
            tickets.accion(num, "500001", que, m(t0, 3))
    with pytest.raises(store.Conflicto):
        tickets.accion(num, "500001", "tipo", m(t0, 3), "Algo inventado", "SMB", hhmm(m(t0, -5)))     # fuera del catálogo
    with pytest.raises(store.Conflicto):
        tickets.accion(num, "500001", "tipo", m(t0, 3), "Cambio de MCC", "Mediano", hhmm(m(t0, -5)))  # el segmento es SMB o Enterprise
    with pytest.raises(store.Conflicto):
        tickets.accion(num, "500001", "tipo", m(t0, 3), "Cambio de MCC", "SMB", "25:99")             # hora inválida
    tickets.accion(num, "500001", "tipo", m(t0, 3), "cambio de mcc", "smb", hhmm(m(t0, -5)))          # sin importar mayúsculas
    f = ficha(num, "500001", m(t0, 4))
    assert (f["sub"], f["catg"], f["seg"], f["completo"]) == ("Cambio de MCC", "CUENTA", "SMB", True)
    assert f["llego"] == hhmm(m(t0, -5))
    tickets.accion(num, "500001", "tipo", m(t0, 5), "Cargos no reconocidos", "Enterprise")           # se puede corregir (la hora se queda)
    f = ficha(num, "500001", m(t0, 6))
    assert (f["sub"], f["catg"], f["seg"], f["llego"]) == ("Cargos no reconocidos", "Buyer", "Enterprise", hhmm(m(t0, -5)))
    tickets.accion(num, "500001", "cerrado", m(t0, 7))


def test_una_hora_que_todavia_no_llega_se_toma_como_de_ayer():
    ahora = store.ahora()
    futura = tickets._hora_llego(hhmm(ahora + dt.timedelta(hours=3)), ahora)
    assert futura < ahora and ahora - futura > dt.timedelta(hours=20)


def test_comentarios_y_historial_de_movimientos_visibles_para_la_campana():
    a, t0 = _en_linea("E80")
    tickets.tomar(a, "500010", m(t0, 1))
    tickets.accion(a, "500010", "tipo", m(t0, 2), "Cambio de MCC", "SMB", hhmm(m(t0, -3)))
    with pytest.raises(store.Conflicto):
        tickets.accion(a, "500010", "comentario", m(t0, 3), texto="12 34")                           # un comentario necesita palabras
    tickets.accion(a, "500010", "comentario", m(t0, 3), texto="Pedí los documentos al comercio y espero respuesta")
    tickets.accion(a, "500010", "espera", m(t0, 4))
    tickets.accion(a, "500010", "retomar", m(t0, 5))
    tickets.accion(a, "500010", "cerrado", m(t0, 6))
    h = tickets.historial("conekta", "500010")
    assert [x["accion"] for x in h["movs"]] == ["tomo", "tipo", "comentario", "espera", "retomo", "cerrado"]
    assert h["movs"][2]["detalle"].startswith("Pedí los documentos") and h["movs"][1]["detalle"].startswith("SMB · CUENTA · Cambio de MCC")
    assert (h["existe"], h["estado"], h["seg"], h["sub"]) == (True, "cerrado", "SMB", "Cambio de MCC")
    assert tickets.historial("conekta", "599999")["movs"] == []                                      # un ticket que nadie ha tomado


def test_el_concentrado_trae_segmento_categoria_subcategoria_estatus_hora_de_llegada_y_comentarios():
    num, t0 = _en_linea("E79")
    tickets.tomar(num, "500003", m(t0, 1))
    tickets.accion(num, "500003", "tipo", m(t0, 1), "Cambio de MCC", "SMB", hhmm(m(t0, -9)))
    tickets.accion(num, "500003", "comentario", m(t0, 2), texto="Esperamos los documentos del cliente")
    tickets.accion(num, "500003", "espera", m(t0, 5))
    tickets.tomar(num, "500004", m(t0, 6))
    tickets.accion(num, "500004", "tipo", m(t0, 6), "Cargos no reconocidos", "Enterprise", hhmm(m(t0, 1)))
    tickets.accion(num, "500004", "cerrado", m(t0, 9))
    h = store.hoy(t0)
    filas = tickets.concentrado("conekta", h, h, m(t0, 10))
    cab, datos = filas[0], {f[3]: f for f in filas[1:]}
    assert cab[4] == "Segmento" and cab[5] == "Categoría" and cab[6].startswith("Subcategoría") and cab[7] == "Estatus"
    assert cab[10] == "Hora que llegó el ticket" and cab[12] == "Minutos que tardó en tomarlo" and cab[18] == "Comentarios"
    assert datos["500003"][4:10] == ["SMB", "CUENTA", "Cambio de MCC", "En espera de respuesta", "72 hrs hábiles", "En espera"]
    assert datos["500003"][10] == hhmm(m(t0, -9)) and datos["500003"][12] == 10.0                    # llegó 9 min antes de las 17:00 y lo tomó a las 17:01
    assert "Esperamos los documentos del cliente" in datos["500003"][18]
    assert datos["500004"][4:10] == ["Enterprise", "Buyer", "Cargos no reconocidos", "Resuelto", "", "Resuelto"]
    assert tickets.concentrado("conekta", "1990-01-01", "1990-01-02", t0)[1:] == []                  # fuera del rango no hay filas


def test_el_historial_trae_la_duracion_de_cada_estatus_como_en_la_mesa_de_control():
    num, t0 = _en_linea("E81")
    tickets.tomar(num, "500020", m(t0, 1))                                                           # trabaja 4 min
    tickets.accion(num, "500020", "tipo", m(t0, 2), "Cambio de MCC", "SMB", hhmm(m(t0, -3)))
    tickets.accion(num, "500020", "espera", m(t0, 5))                                                # espera 10 min
    tickets.accion(num, "500020", "retomar", m(t0, 15))                                              # trabaja de nuevo, sigue corriendo
    h = tickets.historial("conekta", "500020", m(t0, 20))
    por = {x["accion"]: x for x in h["movs"]}
    assert por["tomo"]["dur_s"] == 4 * 60 and por["tomo"]["estatus"] == "Trabajando"
    assert por["espera"]["dur_s"] == 10 * 60 and por["espera"]["estatus"] == "En espera de respuesta"
    assert por["retomo"]["corre"] is True and por["retomo"]["dur_s"] == 5 * 60                       # lleva 5 min desde que lo retomó
    assert por["tipo"]["dur_s"] is None                                                              # un dato o un comentario no es un estatus
    assert (h["abierto"], h["total_s"]) == (True, 19 * 60)
    tickets.accion(num, "500020", "cerrado", m(t0, 22))
    h = tickets.historial("conekta", "500020", m(t0, 30))
    assert h["abierto"] is False and h["total_s"] == 21 * 60 and h["movs"][-1]["cierra"] is True and h["movs"][-1]["dur_s"] is None


def test_la_manita_avisa_al_supervisor_mientras_el_ticket_sigue_abierto():
    num, t0 = _en_linea("E82")
    tickets.tomar(num, "500030", m(t0, 1))
    assert tickets.ayudas("conekta", m(t0, 2)) == []
    tickets.accion(num, "500030", "ayuda", m(t0, 3))
    tickets.accion(num, "500030", "ayuda", m(t0, 4))                                                 # pulsarla dos veces no duplica el aviso
    av = [x for x in tickets.ayudas("conekta", m(t0, 8)) if x["tk"] == "500030"]
    assert len(av) == 1 and av[0]["num"] == num and av[0]["min"] == 5
    tickets.accion(num, "500030", "tipo", m(t0, 9), "Cambio de MCC", "SMB", hhmm(m(t0, -3)))
    tickets.accion(num, "500030", "cerrado", m(t0, 10))
    assert [x for x in tickets.ayudas("conekta", m(t0, 11)) if x["tk"] == "500030"] == []            # al resolverse deja de avisar


def test_bajar_la_mano_quita_el_aviso_al_supervisor():
    num, t0 = _en_linea("E83")
    tickets.tomar(num, "500040", m(t0, 1))
    tickets.accion(num, "500040", "ayuda", m(t0, 2))
    assert [x["tk"] for x in tickets.ayudas("conekta", m(t0, 3)) if x["tk"] == "500040"] == ["500040"]
    tickets.accion(num, "500040", "ayuda_baja", m(t0, 4))
    assert [x for x in tickets.ayudas("conekta", m(t0, 5)) if x["tk"] == "500040"] == []
    h = tickets.historial("conekta", "500040", m(t0, 6))
    assert [x["accion"] for x in h["movs"]] == ["tomo", "ayuda", "ayuda_baja"]
