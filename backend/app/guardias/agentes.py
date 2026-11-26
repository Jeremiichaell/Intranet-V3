"""
Quién es agente: se valida contra la hoja Agentes de la bitácora (No. de Empleado + nombre), no contra correos.

El agente se da de alta con su No. de Empleado, su nombre y una contraseña (ver cuentas.py); aquí solo se decide si el No. de Empleado
existe, está activo en la campaña y si el nombre escrito coincide con el de la hoja. El nombre se compara sin acentos ni mayúsculas
y sin importar el orden: basta con que cada palabra escrita (mínimo dos) aparezca en el nombre de la hoja.
Fuente de la lista: period_data.json -> 'agentes_numeros' [{'num','nombre','activo'}] (mismo dato que usa el módulo de checadas).
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import unicodedata
from typing import Any, Dict, Optional


def _tokens(s: Any) -> list:
    t = "".join(ch for ch in unicodedata.normalize("NFD", str(s or "")) if not unicodedata.combining(ch)).lower()
    return re.sub(r"[^a-z0-9 ]", " ", t).split()


def limpia_num(v: Any) -> str:
    return re.sub(r"\.0+$", "", str(v or "").strip())


_RUTA_DATOS = lambda: os.environ.get("PERIOD_DATA_PATH") or "/opt/dashboard-inovitz/backend/data/period_data.json"          # noqa: E731
REFRESCO_MIN_SEG = 60                                  # a lo más una lectura en vivo por minuto (aunque pidan muchas altas seguidas)
_VIVA: Dict[str, Any] = {"ts": 0.0, "intento": 0.0, "datos": None, "error": None, "resultado": None}
_LOCK = threading.Lock()


def _hoja_periodos() -> Dict[str, Dict[str, Any]]:
    """La hoja Agentes tal como la dejó la última corrida del proceso programado (L-V de 7 a 21 h) en period_data.json."""
    try:
        from app.campanas import conekta                    # con las ediciones y bajas hechas desde Equipo encima
        data = conekta.cargar_json(_RUTA_DATOS())
    except (FileNotFoundError, ValueError, OSError):
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for a in data.get("agentes_numeros") or []:
        n = limpia_num(a.get("num"))
        if n and n not in out:
            out[n] = {"nombre": str(a.get("nombre") or "").strip(), "activo": bool(a.get("activo", True))}
    return out


def _altas() -> Dict[str, Dict[str, Any]]:
    """Personas dadas de alta desde el dashboard (carga individual o masiva, ya confirmadas por Jeremy): existen para el sistema desde ese momento,
    sin esperar a que la actualización cada hora las ponga en period_data.json. Sin BITACORA_DB_URL no hay altas del dashboard."""
    try:
        from app.bitacora import db, overlay
        if not db.activo():
            return {}
        return {limpia_num(a.get("emp")): {"nombre": str(a.get("cn") or a.get("dn") or "").strip(), "activo": True} for a in overlay.altas_vigentes() if a.get("emp")}
    except Exception:                                                         # noqa: BLE001  (sin base o con error: se usa solo la hoja)
        logging.getLogger(__name__).warning("No se pudieron leer las altas del dashboard.", exc_info=True)
        return {}


def _campanas() -> Dict[str, Dict[str, Any]]:
    """Agentes de las campañas dadas de alta desde el dashboard (asistente «Nueva campaña»): existen para el sistema desde que se confirma el layout.
    Solo el rol Agente: el Team Leader y el Supervisor entran al dashboard con su cuenta de Microsoft, no marcan auxiliares."""
    try:
        from app.campanas import store as cstore
        if not cstore.activo():
            return {}
        return {limpia_num(p.get("emp")): {"nombre": str(p.get("cn") or p.get("dn") or "").strip(), "activo": True}
                for slug in cstore.definidas() for p in cstore.agentes_de(slug) if p.get("emp")}
    except Exception:                                                         # noqa: BLE001
        logging.getLogger(__name__).warning("No se pudo leer el personal de las campañas nuevas.", exc_info=True)
        return {}


def de_conekta() -> Dict[str, Dict[str, Any]]:
    """Todo el personal de la campaña de siempre (hoja Agentes + altas del dashboard), sin el de las campañas nuevas; lo usa el alta de campañas para no repetir a nadie."""
    return dict(_altas(), **_hoja_periodos())


def _hoja() -> Dict[str, Dict[str, Any]]:
    """Hoja Agentes vigente: la de period_data.json, con la lectura en vivo encima mientras sea más nueva que ese archivo, y las altas del dashboard
    para quien todavía no aparece en la hoja (si la hoja ya la trae, manda la hoja: ahí se ve una baja)."""
    base = dict(_altas(), **_campanas(), **_hoja_periodos())
    viva = _VIVA["datos"]
    if viva:
        try:
            nueva = _VIVA["ts"] > os.path.getmtime(_RUTA_DATOS())
        except OSError:
            nueva = True
        if nueva:
            base = dict(base, **_con_capa(viva))
    return base


def _con_capa(viva: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """La lectura en vivo trae el nombre y el número de la hoja; si alguien se corrigió desde Equipo (parche 18.12), se le pone encima lo del dashboard para que el número viejo no reaparezca."""
    try:
        from app.campanas import conekta
        filas = [{"num": n, "nombre": a.get("nombre"), "activo": a.get("activo", True)} for n, a in viva.items()]
        out = conekta.aplicar_periodo({"agentes_numeros": filas}).get("agentes_numeros") or filas
        return {limpia_num(f["num"]): {"nombre": str(f.get("nombre") or "").strip(), "activo": bool(f.get("activo", True))} for f in out}
    except Exception:                                                         # noqa: BLE001
        return viva


def vigentes() -> Dict[str, Dict[str, Any]]:
    """{num: {'nombre','activo'}}: la hoja Agentes vigente (period_data.json con la lectura en vivo encima si es más nueva)."""
    return _hoja()


def nums_vivos() -> Dict[str, str]:
    """{num: nombre} de las personas que solo aparecen en la lectura en vivo (aún no en period_data.json); lo usa el módulo de checadas."""
    base = _hoja_periodos()
    return {n: a["nombre"] for n, a in _hoja().items() if n not in base}


def _descarga_hoja() -> Dict[str, Dict[str, Any]]:
    """Lee la hoja Agentes directo de la bitácora en SharePoint (Graph), sin esperar al proceso programado."""
    import tempfile
    import openpyxl
    from app.data.pipeline import load_agentes_numeros
    from app.graph.sharepoint import download_excel
    with tempfile.TemporaryDirectory() as tmp:
        ruta = os.path.join(tmp, "bitacora.xlsx")
        download_excel(ruta)
        wb = openpyxl.load_workbook(ruta, data_only=True)
        filas = load_agentes_numeros(wb)
    out: Dict[str, Dict[str, Any]] = {}
    for a in filas:
        n = limpia_num(a.get("num"))
        if n:
            out[n] = {"nombre": str(a.get("nombre") or "").strip(), "activo": bool(a.get("activo", True))}
    return out


def refrescar(forzar: bool = False) -> bool:
    """Vuelve a leer la hoja Agentes en vivo. Devuelve True si hubo lectura nueva. Límite: una por minuto. Si falla (sin red, sin permiso), se
    conserva lo que había y se avisa en el log: el alta sigue funcionando con la hoja del proceso programado.
    `_VIVA["resultado"]` deja el motivo: "ok", "espera" (ya se leyó hace menos de un minuto) o "error" (con `_VIVA["error"]`)."""
    with _LOCK:
        ahora = time.time()
        if not forzar and ahora - _VIVA["intento"] < REFRESCO_MIN_SEG:
            _VIVA["resultado"] = "espera"
            return False
        _VIVA["intento"] = ahora
        try:
            datos = _descarga_hoja()
        except Exception as e:                             # noqa: BLE001
            logging.getLogger(__name__).warning("No se pudo leer la hoja Agentes en vivo; se usa la del proceso programado.", exc_info=True)
            _VIVA["resultado"], _VIVA["error"] = "error", f"{type(e).__name__}: {str(e)[:160]}"
            return False
        _VIVA["datos"], _VIVA["ts"], _VIVA["resultado"], _VIVA["error"] = datos, time.time(), "ok", None
        return True


def estado_lectura() -> Dict[str, Any]:
    """Resumen para Dirección: cuándo fue la última lectura en vivo de la bitácora y si falló (sin secretos)."""
    ts = _VIVA["ts"]
    return {"ok_hace_seg": int(time.time() - ts) if ts else None, "filas": len(_VIVA["datos"] or {}), "ultimo": _VIVA["resultado"], "error": _VIVA["error"]}


def vigente(num: Any) -> Optional[str]:
    """Regla de plantilla: solo opera quien existe y está activo en la hoja Agentes (o fue dado de alta desde el dashboard) y es del equipo operativo.
    Devuelve None si puede, o el mensaje para la persona. Si no hay ningún dato de plantilla todavía (servidor recién instalado), no bloquea a nadie."""
    h = _hoja()
    if not h:
        return None
    a = h.get(limpia_num(num))
    if not a:
        return "Tu No. de Empleado no está en la plantilla. Pide a tu supervisor que te dé de alta (carga individual o masiva) y vuelve a intentar."
    if not a["activo"]:
        return "Tu No. de Empleado ya no está activo en la plantilla. Avisa a tu supervisor."
    if not es_elegible(a["nombre"]):
        return "Tu puesto no registra auxiliares. Avisa a tu supervisor."
    return None


def buscar(num: Any) -> Optional[Dict[str, Any]]:
    """{'num','nombre','activo'} de la hoja Agentes o None."""
    n = limpia_num(num)
    a = _hoja().get(n)
    return dict(a, num=n) if a else None


def nombre_coincide(escrito: Any, nombre_hoja: Any) -> bool:
    t, h = _tokens(escrito), set(_tokens(nombre_hoja))
    return len(t) >= 2 and all(x in h for x in t)


# Personal administrativo (líder de proyecto y supervisor): están en la hoja Agentes pero no hacen guardias de agente (misma regla que NO_OPERATIVOS del dashboard).
# Jorge Armando García Méndez es de Buzzword y solo apoya de forma ocasional: no es parte del equipo operativo de Conekta (29-oct-2026, pedido de Jeremy).
NO_ELEGIBLES = [("ramses", "rangel"), ("rodrigo", "contreras"), ("jorge", "armando", "garcia")]


def es_elegible(nombre: Any) -> bool:
    t = set(_tokens(nombre))
    return not any(all(w in t for w in par) for par in NO_ELEGIBLES)


def validar_alta(num: Any, nombre: Any) -> Dict[str, Any]:
    """Devuelve la ficha de la hoja si el alta es válida; ValueError con mensaje para la persona si no."""
    def _revisa():
        a = buscar(num)
        if not a or not es_elegible(a["nombre"]) or not nombre_coincide(nombre, a["nombre"]):
            raise ValueError("No encontramos ese No. de Empleado con ese nombre. Revisa los datos o avisa a tu supervisor.")   # mismo mensaje: no revela cuál falló
        if not a["activo"]:
            raise ValueError("Ese No. de Empleado no está activo. Avisa a tu supervisor.")
        return a
    try:
        return _revisa()
    except ValueError:
        # Puede que la persona se acabe de agregar a la bitácora (el proceso programado corre L-V de 7 a 21 h, no fines de semana): se lee la hoja en vivo y se reintenta.
        if refrescar():
            return _revisa()
        if _VIVA["resultado"] == "error":                   # no es que los datos estén mal: no se pudo consultar la bitácora (se distingue para que no se repita el intento en vano)
            raise ValueError("No se pudo consultar la bitácora en este momento. Intenta de nuevo en un minuto; si sigue igual, avisa a TI.")
        if _VIVA["resultado"] == "espera":
            raise ValueError("No encontramos ese No. de Empleado con ese nombre. Si acaban de corregir la bitácora, espera un minuto e inténtalo de nuevo.")
        raise
