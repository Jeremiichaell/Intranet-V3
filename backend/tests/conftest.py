import os
import sys
import tempfile

# Variables mínimas para poder importar app.main en pruebas (valores de prueba, no secretos reales)
os.environ.setdefault("ASISTENCIA_RESTRINGIR_SUPERVISOR", "off")      # las pruebas viejas usan cualquier supervisor; las de permisos la encienden
os.environ.setdefault("ASISTENCIA_VAC_DIAS", "0")      # las pruebas viejas marcan V en fechas cercanas; las del lineamiento de 14 días lo ponen a 14
os.environ.setdefault("AUXILIARES_HOME_PROGRAMADO", "0")      # las pruebas viejas inician Home office libremente; las del parche 18.28 encienden la regla
os.environ.setdefault("VACACIONES_SALDOS_SEMILLA", "/nonexistent/saldos_semilla.json")      # sin saldos de Recursos Humanos salvo que la prueba los cargue
os.environ.setdefault("SESSION_SECRET", "test-secret-solo-para-pruebas")
os.environ.setdefault("ASISTENCIA_DATA_DIR", tempfile.mkdtemp(prefix="asist_test_"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("EVIDENCIA_DB_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(prefix="guardia_test_"), "guardias.db"))
