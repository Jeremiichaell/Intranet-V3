import os
import sys
import tempfile

# Variables mínimas para poder importar app.main en pruebas (valores de prueba, no secretos reales)
os.environ.setdefault("ASISTENCIA_RESTRINGIR_SUPERVISOR", "off")      # las pruebas viejas usan cualquier supervisor; las de permisos la encienden
os.environ.setdefault("ASISTENCIA_VAC_DIAS", "0")      # las pruebas viejas marcan V en fechas cercanas; las del lineamiento de 14 días lo ponen a 14
os.environ.setdefault("AUXILIARES_HOME_PROGRAMADO", "0")      # las pruebas viejas inician Home office libremente; las del parche 18.28 encienden la regla
os.environ.setdefault("VACACIONES_SALDOS_SEMILLA", "/nonexistent/saldos_semilla.json")      # sin saldos de Recursos Humanos salvo que la prueba los cargue
os.environ.setdefault("BITACORA_TICKETS_DE_LA_BITACORA", "0")      # las pruebas de la capa de cargas la usan; la regla de producción (tickets de la bitácora) la prueba el parche 19.0.5
os.environ.setdefault("OPERATIVO_HOME_PROGRAMADO", "0")      # las pruebas del modo operativo conectan sin programar; la regla (home programado para conectarse) la enciende su prueba
os.environ.setdefault("OPERATIVO_EVIDENCIA", "0")      # las pruebas del modo operativo conectan sin foto ni ubicación; la regla la enciende su prueba
os.environ.setdefault("SESSION_SECRET", "test-secret-solo-para-pruebas")
os.environ.setdefault("ASISTENCIA_DATA_DIR", tempfile.mkdtemp(prefix="asist_test_"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("EVIDENCIA_DB_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(prefix="guardia_test_"), "guardias.db"))


# ---------------------------------------------------------------------------------------------------------------------------------------------
# Piezas que solo existen en el servidor (en esta copia de desarrollo son un stub o no están): la suite las avisa y las omite en vez de fallar.
# En el servidor todo existe y no se omite nada.
_AQUI = os.path.dirname(os.path.abspath(__file__))
_SOLO_SERVIDOR = {                                   # archivo de prueba -> módulo de prueba que debe existir junto a él
    "test_campanas_asistencia.py": "fake_asistencia_api",
    "test_checadas.py": "fake_asistencia_api",
    "test_modalidad.py": "fake_asistencia_api",
    "test_paquete16.py": "fake_asistencia_api",
    "test_pendientes_export.py": "test_seguimiento",
}
collect_ignore = [f for f, mod in _SOLO_SERVIDOR.items() if not os.path.exists(os.path.join(_AQUI, mod + ".py"))]

# Pruebas que mandan correo de verdad por SMTP/Graph: en esta copia app/notify/mailer.py es un STUB LOCAL que no envía nada.
_PRUEBAS_DE_CORREO = {
    "test_correo_registro_cambio_y_quitar", "test_correo_todo_el_equipo_un_solo_aviso", "test_correo_falla_o_no_esta_configurado_no_impide_guardar",
    "test_correo_destinatarios_por_entorno_y_graph", "test_correo_con_etiquetas_nuevas", "test_salida_anticipada_se_guarda_sin_cambiar_el_dia_y_avisa",
}


def _mailer_es_stub():
    try:
        with open(os.path.join(os.path.dirname(_AQUI), "app", "notify", "mailer.py"), encoding="utf-8") as f:
            return "STUB LOCAL" in f.read(400)
    except OSError:
        return False


def pytest_report_header(config):
    avisos = []
    if collect_ignore:
        avisos.append("sin cargar (faltan archivos que solo existen en el servidor): " + ", ".join(collect_ignore))
    if _mailer_es_stub():
        avisos.append("%d pruebas de correo omitidas (mailer.py es un stub local)" % len(_PRUEBAS_DE_CORREO))
    return avisos or None


def pytest_collection_modifyitems(config, items):
    if not _mailer_es_stub():
        return
    import pytest
    marca = pytest.mark.skip(reason="app/notify/mailer.py es un stub local: el envío real de correo solo se prueba en el servidor")
    for it in items:
        if it.name in _PRUEBAS_DE_CORREO:
            it.add_marker(marca)
