"""
Registro de guardia de fin de semana (sábado y domingo) por el propio agente, con cuenta local (sin Microsoft).

  GET  /guardia                              pantalla de registro del agente (sin sesión de agente manda a "/", la pantalla de entrada única)
  POST /api/guardia/alta                     {num, nombre, password}  -> alta pendiente de aprobación
  POST /api/guardia/entrar                   {num, password}          -> sesión con perfil "Agente"
  POST /api/guardia/salir-sesion             cierra la sesión (no es "terminar jornada")
  POST /api/guardia/cambiar                  {actual, nueva}
  GET  /api/guardia/estado                   estado de hoy (hora del SERVIDOR, CDMX)
  POST /api/guardia/entrada | /salida        {foto (data URL JPEG), lat, lon, precision}  -> evidencia en la base de datos
  POST /api/guardia/latido                   cada minuto mientras la pantalla está abierta
  POST /api/guardia/pausa/{iniciar|terminar} {tipo: comida|personal}  tiempo de comida / personal (pausas.py)
  --- solo Dirección (Entra ID) ---
  GET  /accesos-agentes                      (enlace viejo) abre el cuadro «Control de acceso de agentes» del dashboard
  GET  /api/guardia/admin/cuentas            lista
  POST /api/guardia/admin/{aprobar|rechazar|restablecer|desbloquear|baja}   {num}
El agente solo llega a estas rutas: _require_session (dashboard.py) le niega todo lo demás del dashboard.
La foto y las coordenadas se guardan en la base (store.py) y NUNCA se devuelven por ninguna ruta.
"""
from __future__ import annotations

import logging
import os
import time
from collections import defaultdict, deque
from typing import Any, Deque, Dict

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from app.access.profiles import Perfil
from app.campanas import store as campanas_store
from app.checadas import store as cstore
from app.config import config
from app.guardias import agentes, cuentas, evidencia, modalidad, pausas, push, retos, store
from app.guardias.cuentas import CuentaError

log = logging.getLogger("guardia")
router = APIRouter(tags=["guardia"])

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
DIAS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]

# Freno por No. de Empleado a los intentos de alta / entrada / cambio de contraseña (además del bloqueo por cuenta, que es exacto y vive en la
# base). NO se usa la IP: el sitio está publicado detrás de un proxy y todas las peticiones llegan con la misma IP interna, así que un freno por
# IP sería global y un atacante podría dejar fuera a todos los agentes. Aquí un intento fallido de un número no afecta a los demás.
# En memoria: con varios workers es por proceso. Responde igual exista o no la cuenta (no revela cuáles números existen).
_INTENTOS: Dict[str, Deque[float]] = defaultdict(deque)
LIMITES = {"alta": 6, "entrar": 10, "cambiar": 8, "olvide": 6}        # intentos por No. de Empleado en la ventana
VENTANA = 600                                             # segundos
_MAX_CLAVES = 5000                                        # tope de memoria si alguien recorre números al azar


def _frena(accion: str, num: Any) -> None:
    now = time.monotonic()
    if len(_INTENTOS) > _MAX_CLAVES:                      # limpia lo vencido
        for k in [k for k, q in _INTENTOS.items() if not q or now - q[-1] > VENTANA]:
            _INTENTOS.pop(k, None)
    clave = f"{accion}:{agentes.limpia_num(num)[:40]}"
    q = _INTENTOS[clave]
    while q and now - q[0] > VENTANA:
        q.popleft()
    if len(q) >= LIMITES[accion]:
        raise HTTPException(status_code=429, detail="Demasiados intentos con ese No. de Empleado. Espera unos minutos e inténtalo de nuevo.")
    q.append(now)


def _campana() -> str:
    import os
    return os.environ.get("GUARDIA_CAMPANA", "conekta")


def _agente(request: Request) -> Dict[str, Any]:
    ses = request.session
    num = ses.get("num")
    if ses.get("perfil") != Perfil.AGENTE.value or not num:
        raise HTTPException(status_code=401, detail="Inicia sesión para registrar tu guardia.")
    c = cuentas.estado_de(num)
    if not c or c["estado"] != "activa":                       # una baja o un bloqueo cortan la sesión de inmediato
        request.session.clear()
        raise HTTPException(status_code=401, detail="Tu acceso ya no está activo. Pide ayuda a Dirección.")
    return c


def _error(e: CuentaError):
    return HTTPException(status_code=e.status, detail=str(e))


def _html(path: str) -> HTMLResponse:
    with open(path, "r", encoding="utf-8") as f:
        return HTMLResponse(f.read(), headers={"Cache-Control": "no-store"})


@router.get("/guardia", response_class=HTMLResponse)
def pantalla(request: Request):
    if request.session.get("perfil") != Perfil.AGENTE.value or not request.session.get("num"):
        return RedirectResponse("/")                           # la entrada (Microsoft, usuario y contraseña, alta) es la pantalla principal
    return _html(config.guardia_html_path)


# ---------------------------------------------------------------- cuenta
class AltaIn(BaseModel):
    num: str = Field(min_length=1, max_length=20)
    nombre: str = Field(min_length=3, max_length=120)
    password: str = Field(min_length=1, max_length=128)


class EntrarIn(BaseModel):
    num: str = Field(min_length=1, max_length=20)
    password: str = Field(min_length=1, max_length=128)


class CambiarIn(BaseModel):
    actual: str = Field(min_length=1, max_length=128)
    nueva: str = Field(min_length=1, max_length=128)


@router.post("/api/guardia/alta")
def alta(body: AltaIn, request: Request):
    _frena("alta", body.num)
    try:
        r = cuentas.alta(body.num, body.nombre, body.password)
    except CuentaError as e:
        raise _error(e)
    log.info("guardia: alta pendiente de %s", r["num"])
    return {"ok": True, "estado": "pendiente"}


@router.post("/api/guardia/entrar")
def entrar(body: EntrarIn, request: Request):
    _frena("entrar", body.num)
    try:
        r = cuentas.entrar(body.num, body.password)
    except CuentaError as e:
        if e.restablecer:                                      # desde el 5.º fallo la pantalla ofrece «Restablecer mi contraseña»
            return JSONResponse(status_code=e.status, content={"detail": str(e), "restablecer": True})
        raise _error(e)
    request.session.clear()                                    # sesión nueva (sin heredar nada de una anterior)
    request.session["correo"] = f"agente.{r['num']}"
    request.session["nombre"] = r["nombre"]
    request.session["perfil"] = Perfil.AGENTE.value
    request.session["num"] = r["num"]
    return {"ok": True, "nombre": r["nombre"], "debe_cambiar": r["debe_cambiar"]}


class OlvideIn(BaseModel):
    num: str = Field(min_length=1, max_length=20)
    nombre: str = Field(min_length=3, max_length=120)
    password: str = Field(min_length=1, max_length=128)


@router.post("/api/guardia/olvide")
def olvide(body: OlvideIn, request: Request):
    """«Olvidé mi contraseña»: el agente pide una nueva (No. de Empleado + nombre completo); queda en espera hasta que Dirección la apruebe en Accesos."""
    _frena("olvide", body.num)
    try:
        r = cuentas.solicitar_reset(body.num, body.nombre, body.password)
    except CuentaError as e:
        raise _error(e)
    log.info("guardia: %s pidió una contraseña nueva (en espera de Dirección)", r["num"])
    return {"ok": True, "estado": "en_revision"}


@router.post("/api/guardia/salir-sesion")
def salir_sesion(request: Request):
    request.session.clear()
    return {"ok": True}


@router.post("/api/guardia/cambiar")
def cambiar(body: CambiarIn, request: Request):
    c = _agente(request)
    _frena("cambiar", c["num"])
    try:
        cuentas.cambiar(c["num"], body.actual, body.nueva)
    except CuentaError as e:
        raise _error(e)
    return {"ok": True}


# ---------------------------------------------------------------- registro
def _hhmm(m) -> Any:
    return None if m is None else f"{m // 60:02d}:{m % 60:02d}"


def _estado(c: Dict[str, Any]) -> Dict[str, Any]:
    now = store.ahora()
    loc = store.local(now)
    hoy = loc.date()
    base = {"nombre": c["nombre"], "debe_cambiar": c["debe_cambiar"], "fin_de_semana": store.es_fin_de_semana(hoy, c["num"]), "modo_prueba": store.modo_prueba(), "demo": store.es_demo(c["num"]),
            "hoy_texto": f"{DIAS[hoy.weekday()]} {hoy.day} de {MESES[hoy.month - 1]}", "hora": loc.strftime("%H:%M"), "estado": "sin_registro"}
    base["reto"] = None
    base["pausas"] = None
    try:
        base["modalidad"] = modalidad.estado(c["num"], now)           # casa / oficina / pendiente / None
    except Exception:                                          # noqa: BLE001  (si falla, el registro de siempre sigue funcionando)
        log.exception("guardia: no se pudo leer la modalidad de %s", c["num"])
        base["modalidad"] = {"valor": None, "hora": None}
    r = store.del_dia(c["num"], now)
    ayer = None if r else store.abierto_de_ayer(c["num"], now)
    r = r or ayer                                              # jornada que cruzó la medianoche y sigue abierta
    if r:
        base.update(entrada=_hhmm(r["e"]), salida=_hhmm(r["s"]), minutos=r["min"], fecha=r["fecha"],
                    estado="en_turno" if r["en_turno"] else ("cerrado" if not r["estimada"] else "vencida"),
                    evidencia={"entrada": list(r["ev_e"]), "salida": list(r["ev_s"])})
        base["reto"] = retos.pendiente_de(c["num"], now) if r["en_turno"] else None
        base["pausas"] = pausas.estado_agente(c["num"], now) if r["en_turno"] else None
    return base


@router.get("/api/guardia/estado")
def estado(request: Request):
    c = _agente(request)
    pausas.reanuda(c["num"])                                   # cerró la pestaña a comer y vuelve: la jornada se retoma
    return _estado(c)


class EvidenciaIn(BaseModel):
    foto: str = Field(min_length=100, max_length=900_000)
    lat: float
    lon: float
    precision: float | None = None


def _datos(body: EvidenciaIn):
    try:
        f, mime = evidencia.foto(body.foto)
        la, lo, pr = evidencia.ubicacion(body.lat, body.lon, body.precision)
    except evidencia.EvidenciaError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return f, mime, la, lo, pr


class ModalidadIn(BaseModel):
    modo: str = Field(min_length=1, max_length=10)


@router.post("/api/guardia/modalidad")
def elegir_modalidad(body: ModalidadIn, request: Request):
    c = _agente(request)
    try:
        modalidad.elegir(c["num"], body.modo)
    except store.Conflicto as e:
        raise HTTPException(status_code=409, detail=str(e))
    log.info("guardia: %s eligió %s", c["num"], body.modo)
    return _estado(c)


@router.post("/api/guardia/entrada")
def entrada(body: EvidenciaIn, request: Request):
    c = _agente(request)
    if modalidad.es_oficina(c["num"], store.local(store.ahora()).date().isoformat()):
        raise HTTPException(status_code=409, detail="Hoy confirmaste que estás en la oficina: tu registro es el checador, sin foto ni ubicación.")
    f, mime, la, lo, pr = _datos(body)
    try:
        store.registrar_entrada(c["num"], c["nombre"], f, mime, la, lo, pr, None, request.headers.get("user-agent", ""))
    except store.Conflicto as e:
        raise HTTPException(status_code=409, detail=str(e))
    cstore.touch(_campana())
    log.info("guardia: entrada de %s", c["num"])
    return _estado(c)


@router.post("/api/guardia/latido")
def latido(request: Request):
    c = _agente(request)
    store.latido(c["num"])
    return _estado(c)


class PausaIn(BaseModel):
    tipo: str = Field(min_length=1, max_length=10)


@router.post("/api/guardia/pausa/{accion}")
def pausa(accion: str, body: PausaIn, request: Request):
    """El agente avisa que sale a comer / a tiempo personal (iniciar) o que regresa (terminar)."""
    c = _agente(request)
    if accion not in ("iniciar", "terminar"):
        raise HTTPException(status_code=404, detail="Acción desconocida.")
    try:
        (pausas.iniciar if accion == "iniciar" else pausas.terminar)(c["num"], body.tipo)
    except store.Conflicto as e:
        raise HTTPException(status_code=409, detail=str(e))
    cstore.touch(_campana())                                   # el dash ve "en comida" / "en personal" en su próxima lectura
    log.info("guardia: %s %s %s", c["num"], accion, body.tipo)
    return _estado(c)


@router.post("/api/guardia/reto")
def reto(body: EvidenciaIn, request: Request):
    """Respuesta a una verificación aleatoria (foto y ubicación) durante la jornada."""
    c = _agente(request)
    f, mime, la, lo, pr = _datos(body)
    try:
        retos.responder(c["num"], f, mime, la, lo, pr, request.headers.get("user-agent", ""))
    except store.Conflicto as e:
        raise HTTPException(status_code=409, detail=str(e))
    return _estado(c)


@router.post("/api/guardia/salida")
def salida(body: EvidenciaIn, request: Request):
    c = _agente(request)
    f, mime, la, lo, pr = _datos(body)
    try:
        store.registrar_salida(c["num"], f, mime, la, lo, pr, None, request.headers.get("user-agent", ""))
    except store.Conflicto as e:
        raise HTTPException(status_code=409, detail=str(e))
    cstore.touch(_campana())
    log.info("guardia: salida de %s", c["num"])
    return _estado(c)


# ---------------------------------------------------------------- avisos push (notificaciones al dispositivo del agente)
_FRONT = os.path.dirname(config.guardia_html_path)
_ICONOS = {"192": "guardia-icono-192.png", "512": "guardia-icono-512.png", "180": "guardia-icono-180.png", "badge": "guardia-badge-96.png"}


@router.get("/sw.js")
def service_worker():
    """Service worker de los avisos. Debe servirse desde la raíz para poder abrir /guardia al tocar la notificación; no tiene datos de nadie."""
    return FileResponse(os.path.join(_FRONT, "sw.js"), media_type="text/javascript", headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@router.get("/guardia.webmanifest")
def manifiesto():
    """Permite instalar la pantalla de guardia en la pantalla de inicio (en iPhone es requisito para recibir avisos)."""
    return JSONResponse({
        "name": "Guardia Inovitz", "short_name": "Guardia", "start_url": "/guardia", "scope": "/", "display": "standalone",
        "background_color": "#eef1f7", "theme_color": "#f45b2e", "lang": "es",
        "icons": [{"src": "/guardia-icono-192.png", "sizes": "192x192", "type": "image/png"},
                  {"src": "/guardia-icono-512.png", "sizes": "512x512", "type": "image/png"}]},
        media_type="application/manifest+json", headers={"Cache-Control": "no-cache"})


@router.get("/guardia-icono-{nombre}.png")
def icono(nombre: str):
    f = _ICONOS.get(nombre)
    if not f:
        raise HTTPException(status_code=404, detail="No existe.")
    return FileResponse(os.path.join(_FRONT, f), media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@router.get("/guardia-badge-96.png")
def insignia():
    return FileResponse(os.path.join(_FRONT, _ICONOS["badge"]), media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


class SuscripcionIn(BaseModel):
    endpoint: str = Field(min_length=10, max_length=700)
    keys: Dict[str, str]


class BajaPushIn(BaseModel):
    endpoint: str = Field(min_length=10, max_length=700)


_ULTIMA_PRUEBA: Dict[str, float] = {}


@router.get("/api/guardia/push/clave")
def push_clave(request: Request):
    """Si los avisos están disponibles en el servidor, la clave pública para suscribirse y cuántos dispositivos tiene la persona."""
    c = _agente(request)
    on = push.activo()
    ok = push.clave_valida() if on else True
    if on and not ok:
        log.error("guardia: GUARDIA_PUSH_PUBLICA no es una clave VAPID válida (debe ser un punto P-256 de 65 bytes en base64 URL): los avisos no se pueden activar")
    return {"activo": on, "clave": push.clave_publica() if on else "", "clave_ok": ok, "dispositivos": push.cuantas(c["num"]) if on else 0}


@router.post("/api/guardia/push/suscribir")
def push_suscribir(body: SuscripcionIn, request: Request):
    c = _agente(request)
    if not push.activo():
        raise HTTPException(status_code=503, detail="Los avisos todavía no están disponibles. Avisa a tu supervisor.")
    try:
        n = push.suscribir(c["num"], {"endpoint": body.endpoint, "keys": body.keys}, request.headers.get("user-agent", ""))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:                                                # la tabla de avisos no se pudo usar: mensaje claro (antes salía un 500 sin explicación)
        log.error("guardia: no se pudo guardar la suscripción de %s: %s", c["num"], e)
        raise HTTPException(status_code=503, detail="Los avisos todavía no están disponibles en el servidor. Avisa a tu supervisor.")
    log.info("guardia: %s activó avisos en un dispositivo (%s en total)", c["num"], n)
    return {"ok": True, "dispositivos": n}


@router.post("/api/guardia/push/baja")
def push_baja(body: BajaPushIn, request: Request):
    c = _agente(request)
    push.baja(c["num"], body.endpoint)
    return {"ok": True, "dispositivos": push.cuantas(c["num"])}


@router.post("/api/guardia/push/prueba")
def push_prueba(request: Request):
    """Manda un aviso de prueba a los dispositivos de la persona (máximo uno cada 15 segundos)."""
    c = _agente(request)
    ahora = time.monotonic()
    if ahora - _ULTIMA_PRUEBA.get(c["num"], -999.0) < 15:
        raise HTTPException(status_code=429, detail="Espera unos segundos antes de probar otra vez.")
    _ULTIMA_PRUEBA[c["num"]] = ahora
    if not push.activo():
        raise HTTPException(status_code=503, detail="Los avisos todavía no están disponibles. Avisa a tu supervisor.")
    return {"ok": True, "enviados": push.probar(c["num"])}


# ---------------------------------------------------------------- administración (solo Dirección, con Entra ID)
def _direccion(request: Request) -> str:
    ses = request.session
    if "correo" not in ses:
        raise HTTPException(status_code=401, detail="Sin sesión iniciada.")
    if ses.get("perfil") != Perfil.DIRECCION.value:
        raise HTTPException(status_code=403, detail="Solo Dirección administra los accesos de agentes.")
    return ses["correo"]


class NumIn(BaseModel):
    num: str = Field(min_length=1, max_length=20)


def _cuentas_con_campana():
    """Las cuentas con la campaña de cada persona: la suya (dada de alta aquí) o Conekta si es de la campaña de siempre."""
    cs = cuentas.lista()
    nombres = {k: (v.get("nombre") or k) for k, v in campanas_store.definidas().items()}
    for c in cs:
        slug = campanas_store.campana_de(c["num"])
        c["campana"] = nombres.get(slug, slug) if slug else "Conekta"
        a = agentes.buscar(c["num"])                                       # el nombre como está en la plantilla (apellido paterno, materno, nombres): así la lista queda en orden alfabético parejo
        if a and a.get("nombre"):
            c["nombre"] = a["nombre"]
    return cs


@router.get("/accesos-agentes", response_class=HTMLResponse)
def pantalla_admin(request: Request):
    """Ya no hay pantalla aparte: el control de accesos vive en el dashboard (botón junto a «Cerrar sesión»). Este enlace viejo abre ese cuadro."""
    _direccion(request)
    return RedirectResponse("/#accesos")


@router.get("/api/guardia/admin/cuentas")
def admin_lista(request: Request):
    _direccion(request)
    return {"cuentas": _cuentas_con_campana(), "bitacora": agentes.estado_lectura()}


@router.post("/api/guardia/admin/releer")
def admin_releer(request: Request):
    """Dirección fuerza la lectura de la hoja Agentes de la bitácora (útil tras corregir un nombre o número) y ve si funcionó."""
    quien = _direccion(request)
    agentes.refrescar(forzar=True)
    log.info("guardias: %s forzó la lectura en vivo de la bitácora: %s", quien, agentes.estado_lectura())
    return {"ok": True, "bitacora": agentes.estado_lectura()}


@router.post("/api/guardia/admin/{accion}")
def admin_accion(accion: str, body: NumIn, request: Request):
    quien = _direccion(request)
    try:
        if accion == "aprobar":
            cuentas.aprobar(body.num, quien)
            r: Dict[str, Any] = {"ok": True}
        elif accion in ("restablecer", "desbloquear"):
            r = {"ok": True, "temporal": cuentas.restablecer(body.num, quien)}       # desbloquear = restablecer: no hay forma de volver a entrar sin una nueva
        elif accion == "rechazar":
            cuentas.rechazar_o_borrar_pendiente(body.num)
            r = {"ok": True}
        elif accion == "aprobar_reset":
            cuentas.aprobar_reset(body.num, quien)
            r = {"ok": True}
        elif accion == "rechazar_reset":
            cuentas.rechazar_reset(body.num)
            r = {"ok": True}
        elif accion == "baja":
            cuentas.dar_de_baja(body.num)
            push.baja_de_agente(body.num)                                            # ya no recibe avisos
            r = {"ok": True}
        elif accion == "eliminar":
            r = dict({"ok": True}, **cuentas.eliminar(body.num))
            push.baja_de_agente(body.num)
            cstore.touch(_campana())
        else:
            raise HTTPException(status_code=404, detail="Acción desconocida.")
    except CuentaError as e:
        raise _error(e)
    log.info("guardia: %s hizo '%s' sobre %s", quien, accion, body.num)         # nunca se registra la contraseña
    return dict(r, cuentas=_cuentas_con_campana())
