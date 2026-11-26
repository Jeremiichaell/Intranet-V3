"""
Ruta "/" — sirve el dashboard real (el archivo de trabajo HTML) con los datos
y la sesión ya inyectados en el servidor.

Cómo funciona (Ronda 25-sep-2026): el archivo `app/frontend/dashboard.html` es
una copia sincronizada a mano del archivo de trabajo
(`prototipo-v1-demo-bitacora-conekta.html`) que vive fuera de `backend/`. Ese
archivo, tal cual, sigue siendo un HTML autocontenido con dos bloques que se
sustituyen aquí antes de mandarlo al navegador:

  - `window.__periodData = { ... };`            -> el payload real y ya
    filtrado por perfil (mismo que usa GET /api/period-data -- ver
    `get_period_payload_for_profile()` en app/routers/dashboard.py, para no
    duplicar el criterio de qué le llega a un Supervisor).
  - `window.__currentSession = {"correo": null, "nombre": null, "perfil": null};`
    -> el correo/nombre/perfil real de quien inició sesión.

Con esto, el resto del HTML/JS del archivo de trabajo NO SE TOCA: sigue
leyendo `window.__periodData` de forma síncrona, exactamente como cuando los
datos venían horneados a mano -- solo cambia de dónde sale ese JSON. Honestidad:
si algún día se reemplaza este mecanismo de sustitución de texto por algo más
robusto (una plantilla real, ej. Jinja2), esta nota debe actualizarse.
"""
import json
import re

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.access.profiles import Perfil
from app.bitacora import retro_avisos
from app.config import config
from app.routers.dashboard import data_version, get_period_payload_for_profile

router = APIRouter(tags=["frontend"])

_PERIOD_DATA_MARKER_RE = re.compile(r"window\.__periodData = \{.*?\n\};\n", re.DOTALL)
_SESSION_MARKER = 'window.__currentSession = {"correo": null, "nombre": null, "perfil": null};'
_BITACORA_MARKER = 'window.__bitacora = {"activo": false};'
_CAMPANAS_MARKER = 'window.__campanas = {"activo": false, "campanas": [], "puede_crear": false};'


def _json_for_inline_script(value, indent=None) -> str:
    """
    Serializa a JSON para insertarlo dentro de un bloque <script>...</script>.

    Hallazgo de Ángel (TI), 25-sep-2026: si algún texto de la bitácora (una nota,
    una justificación, un nombre) trae literalmente la secuencia "</script>", el
    navegador la interpreta como el cierre del <script> sin importar que esté
    dentro de un string JSON -- rompe la página a la mitad y, peor, abre una vía
    de inyección de HTML/XSS (todo lo que venga después de ese cierre prematuro
    se parsea como HTML normal del documento, no como texto inerte dentro del
    script). Se corrige escapando toda barra de cierre "</" como "<\\/" -- un
    escape válido dentro de un string JSON (equivale exactamente a "/" al
    interpretarse), así que el valor que lee window.__periodData/__currentSession
    no cambia, solo cómo queda escrito el HTML.
    """
    return json.dumps(value, ensure_ascii=False, indent=indent).replace("</", "<\\/")


def _supervisores_conekta() -> list:
    """Nombres de quien es supervisor de Conekta hoy (la misma lista de «Liderazgo y administración»), para la ficha de KPIs: solo nombres, nada de contacto."""
    try:
        from app.campanas import store as _store
        out = []
        for p in _store.lideres():
            if any(c.get("slug") == _store.campana_base() and c.get("rol") == "supervisor" for c in (p.get("campanas") or [])):
                n = str(p.get("dn") or p.get("cn") or "").strip()
                if n and n not in out:
                    out.append(n)
        return out
    except Exception:                                      # noqa: BLE001
        return []


def _render_dashboard_html(correo: str, nombre: str, perfil: Perfil, bitacora: dict | None = None, campanas: dict | None = None) -> str:
    with open(config.frontend_html_path, "r", encoding="utf-8") as f:
        html = f.read()

    datos_v = data_version()      # se lee ANTES que los datos: si el archivo cambia entre una cosa y otra, la página avisa que hay datos nuevos
    payload = get_period_payload_for_profile(perfil)
    new_period_block = "window.__periodData = " + _json_for_inline_script(payload, indent=1) + ";\n"
    html, n_period = _PERIOD_DATA_MARKER_RE.subn(new_period_block, html, count=1)
    if n_period != 1:
        raise RuntimeError(
            "No se encontró (o se encontró más de una vez) el bloque 'window.__periodData = {...};' "
            f"en {config.frontend_html_path} -- revisa que el archivo no se haya movido/editado de forma "
            "que rompa este marcador."
        )

    session_json = _json_for_inline_script({"correo": correo, "nombre": nombre, "perfil": perfil.value, "datos_v": datos_v, "retro_desde": retro_avisos.desde(),
                                            "supervisores_conekta": _supervisores_conekta()})
    new_session_line = f"window.__currentSession = {session_json};"
    if _SESSION_MARKER not in html:
        raise RuntimeError(
            f"No se encontró el marcador de sesión ('{_SESSION_MARKER}') en {config.frontend_html_path}."
        )
    html = html.replace(_SESSION_MARKER, new_session_line, 1)
    # Cargas por plantilla, altas, historial y retros (base `bitacora`): si el marcador no está o no hay base, el dashboard queda como siempre.
    if _BITACORA_MARKER in html:
        html = html.replace(_BITACORA_MARKER, "window.__bitacora = " + _json_for_inline_script(bitacora or {"activo": False}) + ";", 1)
    # Campañas dadas de alta desde el dashboard (selector, pestañas Equipo y Auxiliares, asistente): sin marcador o sin base, solo queda Conekta.
    if _CAMPANAS_MARKER in html:
        html = html.replace(_CAMPANAS_MARKER, "window.__campanas = " + _json_for_inline_script(campanas or {"activo": False, "campanas": [], "puede_crear": False}) + ";", 1)

    return html


@router.get("/", response_class=HTMLResponse)
def index(request: Request):
    if "correo" not in request.session:
        # Ronda (28-sep-2026, pedido de Jeremy): antes esto redirigía directo a Microsoft sin
        # ninguna pantalla propia primero ("no tenemos pantalla de login... quiero que tal cual
        # tenga una pantalla que solo permita el login por Outlook"). app/frontend/login.html es
        # una página estática aparte (no el dashboard) con un solo botón "Iniciar sesión con
        # Microsoft" que manda a /auth/login -- ese sigue siendo el único mecanismo real de
        # entrada, esto solo agrega la pantalla intermedia con la marca de la app.
        with open(config.login_html_path, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())

    correo = request.session["correo"]
    nombre = request.session.get("nombre")
    perfil = Perfil(request.session["perfil"])
    if perfil == Perfil.AGENTE:                                # el agente (cuenta local) solo ve su pantalla de auxiliares (y la de guardia en fin de semana)
        return RedirectResponse("/auxiliares")

    from app.routers import bitacora as _bit
    from app.routers import campanas as _camp
    html = _render_dashboard_html(correo, nombre, perfil, _bit.para_pagina(request.session), _camp.para_pagina(request.session))
    return HTMLResponse(content=html)
