"""STUB LOCAL (no se instala): el real no está en esta copia."""
import os
class ApiError(Exception): pass
class ApiAuthError(ApiError): pass
class ApiParamError(ApiError): pass
class ApiUnavailable(ApiError): pass
def token():
    return os.environ.get("ASISTENCIA_API_TOKEN", "")
def chunks(desde, hasta, n=31):
    yield desde, hasta
class Client:
    def __init__(self, *a, **k): self.calls = 0
    def asistencia(self, desde, hasta, empresa=None): return {}
    def checadas(self, dia, despues_de=0, empresa=None): return iter([])
