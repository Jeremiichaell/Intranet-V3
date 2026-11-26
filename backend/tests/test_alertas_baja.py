"""Regla de baja por faltas (30-oct-2026): la lógica vive en el navegador (dashboard.html); se prueba ejecutándola con Node si está instalado."""
import shutil
import subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent


@pytest.mark.skipif(shutil.which("node") is None, reason="Node no está instalado")
def test_regla_de_cuatro_faltas_en_treinta_dias():
    r = subprocess.run(["node", str(RAIZ / "tests" / "alertas_baja.js"), str(RAIZ / "app" / "frontend" / "dashboard.html")], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
