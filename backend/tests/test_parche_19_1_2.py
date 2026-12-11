"""Parche 19.1.2: las incidencias «a todo el equipo» (descanso, etc.) no tocan a quien ya está dada de baja."""
from app.asistencia import store


def test_de_baja_desde_el_dia_de_su_baja_en_adelante():
    a = {"days": {"2026-11-10": "BAJA", "2026-11-05": "A"}}
    assert store._de_baja(a, "2026-11-09") is False and store._de_baja(a, "2026-11-10") is True and store._de_baja(a, "2026-12-01") is True
    assert store._de_baja({"days": {"2026-11-10": "D"}}, "2026-11-10") is False and store._de_baja(None, "2026-11-10") is False


def test_descanso_a_todo_el_equipo_salta_a_los_dados_de_baja(tmp_path, monkeypatch):
    import os
    monkeypatch.setattr(store, "_path", lambda camp, ext="json": os.path.join(str(tmp_path), f"{camp}.{ext}"))
    ds = {"agents": [{"name": "Ana Activa", "turno": "", "num": "1", "days": {}}, {"name": "Rodrigo Baja", "turno": "", "num": "2", "days": {"2026-12-01": "BAJA"}}],
          "dates": ["2026-12-01"], "first": "2026-12-01", "last": "2026-12-01", "lastFilled": "2026-12-01", "file": "x", "files": ["x"], "sheet": "", "issues": []}
    monkeypatch.setattr(store, "load", lambda camp: ds)
    guardado = {}
    monkeypatch.setattr(store, "_commit", lambda camp, d, who, ev, info: guardado.update(d))
    store.apply_incidencia("lider", "Dirección", ["Ana Activa", "Rodrigo Baja"], "2026-12-12", "2026-12-14", "D", None)
    por = {a["name"]: a["days"] for a in guardado["agents"]}
    assert por["Ana Activa"] == {"2026-12-12": "D", "2026-12-13": "D", "2026-12-14": "D"}
    assert "2026-12-12" not in por["Rodrigo Baja"]                                       # el dado de baja no recibe el descanso
