"""Parche 19.0.8: el agente de Conekta elige el tipo del ticket (subcategoría de la bitácora) y Dirección/supervisor descarga el concentrado."""
CATALOGO_PRUEBA = [
    {"catg": "CUENTA", "sub": "Cambio de MCC", "sla": "72 hrs hábiles", "est": "En espera"},
    {"catg": "Buyer", "sub": "Cargos no reconocidos", "sla": "", "est": "Resuelto"},
]


def _agente_en_linea(num="E77"):
    from app.auxiliares import store
    t0 = store.ahora().replace(hour=17, minute=0, second=0, microsecond=0)
    store.iniciar("conekta", num, "Agente " + num, "home", t0)
    return num, t0


def test_el_ticket_pide_tipo_si_hay_catalogo_y_lo_guarda(monkeypatch, tmp_path):
    import datetime as dt
    import pytest
    from app.auxiliares import store, tickets
    monkeypatch.setattr(tickets, "_ruta", lambda: str(tmp_path / "t.json"))
    monkeypatch.setattr(tickets, "catalogo", lambda: CATALOGO_PRUEBA)
    num, t0 = _agente_en_linea()
    with pytest.raises(store.Conflicto):
        tickets.tomar(num, "500001", t0 + dt.timedelta(minutes=1))                    # sin tipo no se toma
    with pytest.raises(store.Conflicto):
        tickets.tomar(num, "500001", t0 + dt.timedelta(minutes=1), "Algo inventado")   # fuera del catálogo tampoco
    with pytest.raises(store.Conflicto):
        tickets.tomar(num, "500001", t0 + dt.timedelta(minutes=1), "Cambio de MCC")     # sin segmento tampoco
    with pytest.raises(store.Conflicto):
        tickets.tomar(num, "500001", t0 + dt.timedelta(minutes=1), "Cambio de MCC", "Mediano")   # el segmento es SMB o Enterprise
    tickets.tomar(num, "500001", t0 + dt.timedelta(minutes=1), "cambio de mcc", "smb")        # sin importar mayúsculas
    f = {x["tk"]: x for x in tickets.para_pantalla("conekta", num, t0 + dt.timedelta(minutes=2))["lista"]}["500001"]
    assert (f["sub"], f["catg"], f["seg"]) == ("Cambio de MCC", "CUENTA", "SMB")
    tickets.accion(num, "500001", "tipo", t0 + dt.timedelta(minutes=3), "Cargos no reconocidos", "Enterprise")   # se puede corregir
    f = {x["tk"]: x for x in tickets.para_pantalla("conekta", num, t0 + dt.timedelta(minutes=4))["lista"]}["500001"]
    assert (f["sub"], f["catg"], f["seg"]) == ("Cargos no reconocidos", "Buyer", "Enterprise")


def test_sin_catalogo_el_ticket_se_toma_sin_tipo(monkeypatch, tmp_path):
    import datetime as dt
    from app.auxiliares import tickets
    monkeypatch.setattr(tickets, "_ruta", lambda: str(tmp_path / "t.json"))
    monkeypatch.setattr(tickets, "catalogo", lambda: [])
    num, t0 = _agente_en_linea("E78")
    tickets.tomar(num, "500002", t0 + dt.timedelta(minutes=1))
    f = {x["tk"]: x for x in tickets.para_pantalla("conekta", num, t0 + dt.timedelta(minutes=2))["lista"]}["500002"]
    assert f["sub"] is None


def test_el_concentrado_trae_categoria_subcategoria_y_estatus(monkeypatch, tmp_path):
    import datetime as dt
    from app.auxiliares import store, tickets
    monkeypatch.setattr(tickets, "_ruta", lambda: str(tmp_path / "t.json"))
    monkeypatch.setattr(tickets, "catalogo", lambda: CATALOGO_PRUEBA)
    num, t0 = _agente_en_linea("E79")
    tickets.tomar(num, "500003", t0 + dt.timedelta(minutes=1), "Cambio de MCC", "SMB")
    tickets.accion(num, "500003", "espera", t0 + dt.timedelta(minutes=5))
    tickets.tomar(num, "500004", t0 + dt.timedelta(minutes=6), "Cargos no reconocidos", "Enterprise")
    tickets.accion(num, "500004", "cerrado", t0 + dt.timedelta(minutes=9))
    h = store.hoy(t0)
    filas = tickets.concentrado("conekta", h, h, t0 + dt.timedelta(minutes=10))
    cab, datos = filas[0], {f[3]: f for f in filas[1:]}
    assert cab[4] == "Segmento" and cab[5] == "Categoría" and cab[6].startswith("Subcategoría") and cab[7] == "Estatus"
    assert datos["500003"][4:10] == ["SMB", "CUENTA", "Cambio de MCC", "En espera de respuesta", "72 hrs hábiles", "En espera"]
    assert datos["500004"][4:10] == ["Enterprise", "Buyer", "Cargos no reconocidos", "Cerrado", "", "Resuelto"]
    assert tickets.concentrado("conekta", "1990-01-01", "1990-01-02", t0)[1:] == []     # fuera del rango no hay filas
