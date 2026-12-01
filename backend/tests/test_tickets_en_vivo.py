"""Parche 18.30 (prototipo): varios tickets a la vez en Auxiliares («Con ticket») y panel de tickets en vivo del supervisor."""
import datetime as dt

import pytest

from app.auxiliares import store, tickets

CAMP = "conekta"


@pytest.fixture(autouse=True)
def _params(monkeypatch, tmp_path):
    monkeypatch.setattr(tickets, "_ruta", lambda: str(tmp_path / "t.json"))
    monkeypatch.delenv("AUXILIARES_TICKETS_CAMPANAS", raising=False)
    yield


def base():
    """Un instante de hoy (UTC) a media mañana local, para que todo caiga en el mismo día."""
    n = store.ahora()
    return n.replace(hour=17, minute=0, second=0, microsecond=0) if n.hour >= 17 else n.replace(hour=15, minute=0, second=0, microsecond=0)


def agente(num, now, camp=CAMP):
    store.iniciar(camp, num, "Agente " + num, "home", now)
    return num


def latir(num, desde, hasta):
    """Latidos cada 2 min (la pantalla abierta): sin ellos el sistema corta el tramo a los 3 min."""
    t = desde
    while t <= hasta:
        store.latido(num, t)
        t += dt.timedelta(minutes=2)
    store.latido(num, hasta)


def estado(num, now):
    return store.dia_de(num, store.hoy(now), now)["estado"]


def lista(num, now, camp=CAMP):
    return {t["tk"]: t for t in tickets.para_pantalla(camp, num, now)["lista"]}


def m(base_, minutos, seg=0):
    return base_ + dt.timedelta(minutes=minutos, seconds=seg)


def test_validar_el_numero_del_ticket():
    assert tickets.validar_ticket(" #490412 ") == "490412"
    for malo in ("", "abc", "12", "49 04 12", "4904a12"):
        with pytest.raises(store.Conflicto):
            tickets.validar_ticket(malo)


def test_tomar_un_ticket_pone_al_agente_con_ticket_y_al_terminar_el_ultimo_regresa_a_en_linea():
    t0 = base()
    n = agente("77001", t0)
    tickets.tomar(n, "490412", m(t0, 1))
    assert estado(n, m(t0, 2)) == "tkt"
    with pytest.raises(store.Conflicto):                                        # el mismo ticket dos veces
        tickets.tomar(n, "490412", m(t0, 3))
    latir(n, m(t0, 1), m(t0, 8))
    tickets.accion(n, "490412", "respondi", m(t0, 8))
    tickets.accion(n, "490412", "cerrado", m(t0, 14))
    assert estado(n, m(t0, 15)) == "on"
    t = lista(n, m(t0, 15))["490412"]
    assert t["estado"] == "cerrado" and t["pc"] is True and t["pc_min"] == 7.0 and t["trab"] == 13.0


def test_se_pueden_llevar_varios_tickets_a_la_vez_y_cada_uno_tiene_su_estado():
    t0 = base()
    n = agente("77002", t0)
    for i, tk in enumerate(("490101", "490102", "490103")):
        latir(n, m(t0, i * 2), m(t0, i * 2 + 1))
        tickets.tomar(n, tk, m(t0, i * 2 + 1))
    latir(n, m(t0, 6), m(t0, 20))
    tickets.accion(n, "490101", "espera", m(t0, 20))                            # uno en espera
    tickets.accion(n, "490102", "escalado", m(t0, 20))                          # otro escalado a otra área
    p = tickets.para_pantalla(CAMP, n, m(t0, 21))
    assert (p["trabajando"], p["espera"]) == (1, 1) and estado(n, m(t0, 21)) == "tkt"        # sigue «Con ticket» mientras le quede uno trabajando
    por = {t["tk"]: t["estado"] for t in p["lista"]}
    assert por == {"490101": "espera", "490102": "escalado", "490103": "trabajando"}
    tickets.accion(n, "490103", "cerrado", m(t0, 22))
    assert estado(n, m(t0, 23)) == "on"                                          # el que quedaba en espera no lo mantiene «Con ticket»
    tickets.accion(n, "490101", "retomar", m(t0, 25))                           # lo retoma y vuelve a «Con ticket»
    assert estado(n, m(t0, 26)) == "tkt" and lista(n, m(t0, 26))["490101"]["estado"] == "trabajando"


def test_el_maximo_de_tickets_simultaneos_se_respeta_y_es_un_parametro():
    t0 = base()
    n = agente("77003", t0)
    for i in range(6):
        latir(n, m(t0, i), m(t0, i + 1))
        tickets.tomar(n, f"4902{i:02d}", m(t0, i + 1))
    latir(n, m(t0, 7), m(t0, 8))
    with pytest.raises(store.Conflicto) as e:
        tickets.tomar(n, "490299", m(t0, 8))
    assert "6 tickets" in str(e.value)
    tickets.accion(n, "490200", "espera", m(t0, 8))                             # liberar uno deja tomar otro
    tickets.tomar(n, "490299", m(t0, 8, 30))
    tickets.guardar_params({"max": 2})
    with pytest.raises(store.Conflicto):
        tickets.accion(n, "490200", "retomar", m(t0, 9))


def test_un_ticket_que_ya_tiene_otro_agente_no_se_puede_tomar():
    t0 = base()
    a, b = agente("77004", t0), agente("77005", t0)
    latir(a, t0, m(t0, 1))
    latir(b, t0, m(t0, 1))
    tickets.tomar(a, "490300", m(t0, 1))
    with pytest.raises(store.Conflicto) as e:
        tickets.tomar(b, "490300", m(t0, 2))
    assert "Agente 77004" in str(e.value)


def test_solo_se_toma_un_ticket_estando_en_linea_o_con_ticket():
    t0 = base()
    n = agente("77006", t0)
    store.cambiar(n, "com", None, m(t0, 1))
    with pytest.raises(store.Conflicto):
        tickets.tomar(n, "490412", m(t0, 2))


def test_cada_ticket_se_vence_a_los_35_mas_2_min_y_pasa_a_sin_cerrar():
    t0 = base()
    n = agente("77007", t0)
    tickets.tomar(n, "490500", t0)
    latir(n, t0, m(t0, 10))
    tickets.tomar(n, "490501", m(t0, 10))                                       # el segundo empieza 10 min después
    latir(n, m(t0, 10), m(t0, 37, 5))                                           # a los 37:05 vence solo el primero
    p = tickets.para_pantalla(CAMP, n, m(t0, 37, 10))
    por = {t["tk"]: t["estado"] for t in p["lista"]}
    assert por == {"490500": "venc", "490501": "trabajando"} and estado(n, m(t0, 37, 10)) == "tkt"
    latir(n, m(t0, 37, 10), m(t0, 48))                                          # el segundo vence a los 47 min de su toma
    assert estado(n, m(t0, 48)) == "on"
    assert {t["tk"]: t["estado"] for t in tickets.para_pantalla(CAMP, n, m(t0, 48))["lista"]} == {"490500": "venc", "490501": "venc"}
    tickets.accion(n, "490500", "retomar", m(t0, 49))                           # un «sin cerrar» se puede retomar
    assert lista(n, m(t0, 49))["490500"]["estado"] == "trabajando"


def test_decir_que_sigue_renueva_la_ventana_de_ese_ticket():
    t0 = base()
    n = agente("77008", t0)
    tickets.tomar(n, "490600", t0)
    latir(n, t0, m(t0, 35))
    tickets.accion(n, "490600", "sigo", m(t0, 35, 30))
    latir(n, m(t0, 35, 30), m(t0, 59))
    assert estado(n, m(t0, 59)) == "tkt"                                         # 24 min después de renovar: sigue
    f = lista(n, m(t0, 59))["490600"]
    assert f["ext"] == 1 and f["estado"] == "trabajando" and f["trab"] > 50      # el acumulado incluye lo de antes de renovar


def test_los_parametros_se_validan_y_se_guardan():
    assert tickets.params()["rojo"] == 30 and tickets.params()["max"] == 6
    p = tickets.guardar_params({"ambar": 15, "rojo": 25, "tope": 30, "observacion": True, "max": 4})
    assert (p["ambar"], p["rojo"], p["tope"], p["observacion"], p["max"]) == (15, 25, 30, True, 4) and tickets.params()["tope"] == 30
    for malo in ({"ambar": 40}, {"aviso": "siempre"}, {"max": 0}, {"max": 21}):
        with pytest.raises(ValueError):
            tickets.guardar_params(malo)


def test_el_panel_ordena_avisa_y_sugiere_quien_puede_tomar(monkeypatch):
    monkeypatch.setenv("AUXILIARES_TICKETS_CAMPANAS", "pruebaA,pruebaB")
    camp = "pruebaA"
    t0 = base()
    ahora = m(t0, 40)
    rojo, pide, ambar, libre1, libre2 = (agente(x, t0, camp) for x in ("77011", "77012", "77013", "77014", "77015"))
    todos = (rojo, pide, ambar, libre1, libre2)
    for n in todos:
        latir(n, t0, m(ahora, -34))
    tickets.tomar(rojo, "490701", m(ahora, -33))
    for n in todos:
        latir(n, m(ahora, -33), m(ahora, -25))
    tickets.tomar(ambar, "490703", m(ahora, -24))
    for n in todos:
        latir(n, m(ahora, -24), m(ahora, -11))
    tickets.tomar(pide, "490702", m(ahora, -10))
    tickets.tomar(pide, "490704", m(ahora, -9))                                # «pide» lleva dos tickets a la vez
    for n in todos:
        latir(n, m(ahora, -9), ahora)
    tickets.accion(pide, "490702", "ayuda", ahora)
    pl = tickets.panel(camp, ahora)
    por = {a["num"]: a for a in pl["agentes"]}
    assert por[rojo]["nivel"] == "rojo" and por[ambar]["nivel"] == "ambar" and por[pide]["nivel"] == "verde"
    assert por[pide]["n_trab"] == 2 and len(por[pide]["tickets"]) == 2
    assert por[pide]["aviso"] is True                                            # pidió ayuda en uno de sus tickets: aviso inmediato
    assert por[rojo]["aviso"] is False                                           # un solo rojo no avisa con la regla «combinado»
    assert pl["tiles"]["con_ticket"] == 3 and pl["tiles"]["trabajando"] == 4 and pl["tiles"]["libres"] == 2 and pl["tiles"]["apoyo"] == 1
    # puede tomar: primero los libres (0 tickets); con 2 trabajando «pide» queda detrás de los que llevan 1
    assert [a["num"] for a in sorted((a for a in pl["agentes"] if a["puede_tomar"]), key=lambda a: a["puede_tomar"])][:2] == [libre1, libre2] or \
        {a["num"] for a in pl["agentes"] if a["puede_tomar"] in (1, 2)} == {libre1, libre2}
    assert pl["agentes"][0]["num"] == pide                                       # lo que pide apoyo va arriba
    tickets.guardar_params({"aviso": "cada"})
    assert {a["num"]: a for a in tickets.panel(camp, ahora)["agentes"]}[rojo]["aviso"] is True
    tickets.guardar_params({"observacion": True})
    assert not any(a["aviso"] for a in tickets.panel(camp, ahora)["agentes"])    # modo observación: se mide, no se avisa


def test_el_agente_al_tope_de_tickets_no_aparece_como_puede_tomar(monkeypatch):
    monkeypatch.setenv("AUXILIARES_TICKETS_CAMPANAS", "pruebaC")
    camp = "pruebaC"
    t0 = base()
    n = agente("77051", t0, camp)
    tickets.guardar_params({"max": 2})
    latir(n, t0, m(t0, 1))
    tickets.tomar(n, "490810", m(t0, 1))
    tickets.tomar(n, "490811", m(t0, 1, 5))
    latir(n, m(t0, 1, 5), m(t0, 3))
    a = {x["num"]: x for x in tickets.panel(camp, m(t0, 3))["agentes"]}[n]
    assert a["n_trab"] == 2 and a["puede_tomar"] is None


def test_la_funcion_solo_esta_en_las_campanas_habilitadas(monkeypatch):
    t0 = base()
    n = agente("77031", t0)
    assert tickets.para_pantalla(CAMP, n, t0)["activo"] is True
    assert tickets.para_pantalla("otra", n, t0) == {"activo": False}
    monkeypatch.setenv("AUXILIARES_TICKETS_CAMPANAS", "otra,conekta")
    assert tickets.activo("otra") and tickets.activo("conekta")


def test_la_lista_del_agente_trae_los_abiertos_de_dias_anteriores():
    t0 = base()
    n = agente("77041", t0)
    tickets.tomar(n, "490901", t0)
    latir(n, t0, m(t0, 3))
    tickets.accion(n, "490901", "espera", m(t0, 3))
    with store.sesion() as s:                                                    # el ticket en espera «es de ayer»
        t = s.query(store.Ticket).filter_by(ticket="490901").one()
        t.fecha = "2000-01-01"
        s.commit()
    assert lista(n, m(t0, 5))["490901"]["estado"] == "espera"                    # sigue listado mientras no se cierre


def test_dejar_en_espera_y_retomar_no_reinicia_el_tiempo_del_ticket():
    t0 = base()
    n = agente("77061", t0)
    tickets.tomar(n, "491001", t0)
    latir(n, t0, m(t0, 20))
    tickets.accion(n, "491001", "espera", m(t0, 20))                            # 20 min trabajados
    f = lista(n, m(t0, 21))["491001"]
    assert f["estado"] == "espera" and f["trab"] == 20.0
    tickets.tomar(n, "491002", m(t0, 21))                                       # se va a otro y luego regresa
    latir(n, m(t0, 21), m(t0, 30))
    tickets.accion(n, "491001", "retomar", m(t0, 30))
    latir(n, m(t0, 30), m(t0, 40))
    f = lista(n, m(t0, 40))["491001"]
    assert f["estado"] == "trabajando" and f["trab"] == 30.0 and f["ventana"] == 10.0   # 20 de antes + 10 de ahora; la ventana de presencia sí empieza de cero
    pl = tickets.panel(CAMP, m(t0, 40))
    a = {x["num"]: x for x in pl["agentes"]}[n]
    fi = {x["tk"]: x for x in a["tickets"]}["491001"]
    assert fi["min"] == 30.0 and fi["nivel"] == "rojo"                           # el semáforo cuenta el total (30 min = rojo), no los 10 de esta vez


def test_los_tickets_atendidos_se_concilian_con_tickets_diarios_por_folio_no_por_gestiones():
    t0 = base()
    h = store.hoy(t0)
    n = agente("77071", t0)
    for tk in ("491101", "491102", "491103"):
        latir(n, t0, m(t0, 2))
        tickets.tomar(n, tk, m(t0, 2))
    latir(n, m(t0, 2), m(t0, 12))
    for i in range(4):                                                          # muchas gestiones sobre el mismo ticket no lo duplican
        tickets.accion(n, "491101", "espera", m(t0, 12 + 2 * i))
        tickets.accion(n, "491101", "retomar", m(t0, 13 + 2 * i))
    with store.sesion() as s:
        decl = tickets._declarados_del_dia(tickets._filas_del_agente(s, n, h), h)
    assert decl == ["491101", "491102", "491103"]
    rep = {"491101": (n, h), "491102": (n, h), "491199": (n, h), "491103": ("99999", h)}      # 491103 está con otro agente; 491199 no la declaró
    c = tickets.conciliar(n, decl, rep, h, h)
    assert (c["declarados"], c["reporte"], c["coinciden"]) == (3, 3, 2)
    assert c["sin_declarar"] == ["491199"] and [(x["tk"], x["tipo"]) for x in c["faltan"]] == [("491103", "otro_agente")] and c["ok"] is False
    ok = tickets.conciliar(n, ["491101"], {"491101": (n, h)}, h, h)
    assert ok["ok"] is True and ok["faltan"] == [] and ok["sin_declarar"] == []
    atras = tickets.conciliar(n, ["491101"], {"490001": ("1", "2000-01-01")}, "2000-01-01", h)      # el reporte todavía no llega a hoy: no es discrepancia
    assert atras["ok"] is None and atras["faltan"][0]["tipo"] == "pendiente" and tickets.conciliar(n, ["491101"], {}, None, h) is None


def test_escalar_o_cerrar_termina_el_ticket_para_el_agente_y_libera_un_cupo_en_el_panel(monkeypatch):
    monkeypatch.setenv("AUXILIARES_TICKETS_CAMPANAS", "pruebaD")
    camp = "pruebaD"
    t0 = base()
    n = agente("77081", t0, camp)
    tickets.guardar_params({"max": 3})
    ids = ("491201", "491202", "491203")
    for i, tk in enumerate(ids):
        latir(n, m(t0, i), m(t0, i + 1))
        tickets.tomar(n, tk, m(t0, i + 1))
    latir(n, m(t0, 4), m(t0, 5))
    a = {x["num"]: x for x in tickets.panel(camp, m(t0, 5))["agentes"]}[n]
    assert (a["n_trab"], a["max"]) == (3, 3) and a["puede_tomar"] is None        # al tope: sin cupo
    tickets.accion(n, "491201", "escalado", m(t0, 5))                            # escalado: se va a otra área y ya no vuelve
    tickets.accion(n, "491202", "cerrado", m(t0, 5))
    for tk in ("491201", "491202"):
        with pytest.raises(store.Conflicto):                                     # ya no se puede retomar ni mover
            tickets.accion(n, tk, "retomar", m(t0, 6))
    latir(n, m(t0, 5), m(t0, 7))
    pl = tickets.panel(camp, m(t0, 7))
    a = {x["num"]: x for x in pl["agentes"]}[n]
    assert a["n_trab"] == 1 and a["puede_tomar"] == 1                            # dos cupos libres: aparece como disponible para el siguiente
    assert a["hoy"]["escalados"] == 1 and a["hoy"]["cerrados"] == 1 and a["n_espera"] == 0
    assert {t["tk"]: t["estado"] for t in tickets.para_pantalla(camp, n, m(t0, 7))["lista"]} == {"491201": "escalado", "491202": "cerrado", "491203": "trabajando"}


def test_el_panel_trae_tambien_los_tickets_en_espera_y_sin_cerrar_de_cada_agente(monkeypatch):
    monkeypatch.setenv("AUXILIARES_TICKETS_CAMPANAS", "pruebaE")
    camp = "pruebaE"
    t0 = base()
    n = agente("77091", t0, camp)
    for i, tk in enumerate(("491301", "491302")):
        latir(n, m(t0, i), m(t0, i + 1))
        tickets.tomar(n, tk, m(t0, i + 1))
    latir(n, m(t0, 2), m(t0, 12))
    tickets.accion(n, "491301", "espera", m(t0, 12))
    latir(n, m(t0, 12), m(t0, 14))
    a = {x["num"]: x for x in tickets.panel(camp, m(t0, 14))["agentes"]}[n]
    assert [(o["tk"], o["estado"]) for o in a["otros"]] == [("491301", "espera")] and a["otros"][0]["min"] == 11.0
    assert [f["tk"] for f in a["tickets"]] == ["491302"]
