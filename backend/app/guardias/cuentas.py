"""
Cuentas locales de los agentes (sin cuenta de Microsoft): solo sirven para registrar la guardia de fin de semana.

Flujo: alta (No. de Empleado + nombre + contraseña, validados contra la hoja Agentes) -> queda 'pendiente' -> Dirección la aprueba ->
el agente entra. Si olvida la contraseña o se bloquea, SOLO Dirección la restablece (genera una temporal que se muestra una vez y el
agente debe cambiar al entrar).
Seguridad: contraseña con hash scrypt (sal propia, nunca se guarda ni se registra en claro); mínimo 10 caracteres con mayúscula, minúscula
y número; 5 intentos fallidos seguidos bloquean 15 min, 10 la bloquean hasta que Dirección la restablezca; mensajes de error genéricos (no
revelan si el No. de Empleado existe); comparación en tiempo constante.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import re
import secrets
from typing import Any, Dict, List, Optional

from sqlalchemy import select

from app.guardias import agentes
from app.guardias.store import Cuenta, ResetSolicitud, ahora, sesion

N, R, P = 2 ** 14, 8, 1
MIN_LARGO = 10
AVISO_RESET_TRAS = 5          # desde este número de fallos seguidos se le ofrece restablecer su contraseña (ya no hay bloqueo por intentos)
ERR_LOGIN = "No. de Empleado o contraseña incorrectos."
ERR_LOGIN_RESET = ERR_LOGIN + " ¿No recuerdas tu contraseña? Pide aquí una nueva: Dirección la aprueba y entras de inmediato."
ERR_RESET = "No pudimos validar esos datos. Revisa tu No. de Empleado y tu nombre completo, o pide ayuda a Dirección."


class CuentaError(Exception):
    """Mensaje pensado para mostrarse tal cual a la persona. `status` = código HTTP sugerido."""

    def __init__(self, msg: str, status: int = 400, restablecer: bool = False):
        super().__init__(msg)
        self.status = status
        self.restablecer = restablecer                  # la pantalla le muestra «Restablecer mi contraseña»


# ---------------------------------------------------------------- contraseñas
def _hash(pw: str, sal: Optional[bytes] = None) -> str:
    sal = sal or secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode("utf-8"), salt=sal, n=N, r=R, p=P, dklen=32, maxmem=64 * 1024 * 1024)
    return "scrypt$%d$%d$%d$%s$%s" % (N, R, P, base64.b64encode(sal).decode(), base64.b64encode(h).decode())


def _verifica(pw: str, guardado: str) -> bool:
    try:
        _, n, r, p, sal, h = guardado.split("$")
        calc = hashlib.scrypt(pw.encode("utf-8"), salt=base64.b64decode(sal), n=int(n), r=int(r), p=int(p), dklen=32, maxmem=64 * 1024 * 1024)
        return hmac.compare_digest(calc, base64.b64decode(h))
    except Exception:                                           # noqa: BLE001
        return False


_DUMMY = _hash("no-existe-esta-cuenta")                          # para gastar el mismo tiempo aunque el No. de Empleado no exista


def valida_politica(pw: Any, num: str = "", nombre: str = "") -> str:
    pw = str(pw or "")
    if len(pw) < MIN_LARGO:
        raise CuentaError(f"La contraseña debe tener al menos {MIN_LARGO} caracteres.")
    if len(pw) > 128:
        raise CuentaError("La contraseña es demasiado larga (máximo 128 caracteres).")
    if not (re.search(r"[a-z]", pw) and re.search(r"[A-Z]", pw) and re.search(r"\d", pw)):
        raise CuentaError("La contraseña debe llevar mayúscula, minúscula y número.")
    bajo = pw.lower()
    if (num and num in bajo) or any(len(t) >= 4 and t in bajo for t in agentes._tokens(nombre)):
        raise CuentaError("La contraseña no debe contener tu No. de Empleado ni tu nombre.")
    if re.fullmatch(r"(.)\1+", pw) or bajo in ("contraseña123", "password123", "inovitz2026", "conekta2026"):
        raise CuentaError("Elige una contraseña menos predecible.")
    return pw


def temporal() -> str:
    """Contraseña temporal legible (sin 0/O/1/l/I) que cumple la política."""
    a = "ABCDEFGHJKMNPQRSTUVWXYZ"; b = "abcdefghjkmnpqrstuvwxyz"; c = "23456789"
    cs = [secrets.choice(a), secrets.choice(b), secrets.choice(c)] + [secrets.choice(a + b + c) for _ in range(9)]
    secrets.SystemRandom().shuffle(cs)
    return "".join(cs)


# ---------------------------------------------------------------- alta / entrada
def alta(num: Any, nombre: Any, pw: Any) -> Dict[str, Any]:
    try:
        a = agentes.validar_alta(num, nombre)
    except ValueError as e:
        raise CuentaError(str(e), 400)
    valida_politica(pw, a["num"], a["nombre"])
    with sesion() as s:
        if s.get(Cuenta, a["num"]) is not None:
            raise CuentaError("Ese No. de Empleado ya tiene una cuenta. Si no recuerdas tu contraseña, pide a Dirección que la restablezca.", 409)
        s.add(Cuenta(num=a["num"], nombre=a["nombre"], pass_hash=_hash(pw), estado="pendiente", creada=ahora()))
        s.commit()
    return {"num": a["num"], "nombre": a["nombre"], "estado": "pendiente"}


def entrar(num: Any, pw: Any, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Ya no hay bloqueo por intentos fallidos (nadie se queda fuera unos minutos por olvidar su contraseña): desde el 5.º fallo seguido la pantalla le ofrece
    pedir una contraseña nueva, que Dirección aprueba. El freno por No. de Empleado del router sigue limitando los intentos por minuto."""
    now = now or ahora()
    n = agentes.limpia_num(num)
    with sesion() as s:
        c = s.get(Cuenta, n)
        if c is None:
            _verifica(str(pw or ""), _DUMMY)
            raise CuentaError(ERR_LOGIN, 401)
        if c.estado == "baja":
            raise CuentaError(ERR_LOGIN, 401)
        if not _verifica(str(pw or ""), c.pass_hash):
            c.intentos = (c.intentos or 0) + 1
            s.commit()
            raise CuentaError(ERR_LOGIN_RESET if c.intentos >= AVISO_RESET_TRAS else ERR_LOGIN, 401, restablecer=c.intentos >= AVISO_RESET_TRAS)
        if c.estado == "bloqueada":                     # cuentas bloqueadas por la regla anterior (10 fallos): la contraseña es buena, pero Dirección decide
            raise CuentaError("Tu cuenta estaba bloqueada. Pide aquí una contraseña nueva: Dirección la aprueba y entras de inmediato.", 423, restablecer=True)
        if c.estado == "pendiente":
            raise CuentaError("Tu alta está pendiente de aprobación por Dirección.", 403)
        c.intentos, c.bloqueo_hasta, c.ultimo_acceso = 0, None, now
        s.commit()
        return {"num": c.num, "nombre": c.nombre, "debe_cambiar": bool(c.debe_cambiar)}


# ---------------------------------------------------------------- «olvidé mi contraseña»: la pide el agente, la aprueba Dirección
def solicitar_reset(num: Any, nombre: Any, pw: Any, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """El agente teclea su No. de Empleado, su nombre completo (el de la hoja Agentes) y la contraseña nueva que quiere. Queda en espera: la contraseña
    anterior sigue valiendo hasta que Dirección apruebe (así nadie le quita el acceso a otra persona solo con saber su nombre)."""
    now = now or ahora()
    n = agentes.limpia_num(num)
    with sesion() as s:
        c = s.get(Cuenta, n)
        if c is None or c.estado == "baja" or not agentes.nombre_coincide(nombre, c.nombre):
            raise CuentaError(ERR_RESET, 400)
        if c.estado == "pendiente":
            raise CuentaError("Tu alta está pendiente de aprobación por Dirección: cuando la apruebe entrarás con la contraseña que elegiste.", 403)
        valida_politica(pw, c.num, c.nombre)
        r = s.get(ResetSolicitud, n)
        if r is None:
            s.add(ResetSolicitud(num=n, pass_hash=_hash(pw), creada=now))
        else:
            r.pass_hash, r.creada = _hash(pw), now
        s.commit()
        return {"num": c.num, "nombre": c.nombre}


def aprobar_reset(num: str, quien: str) -> None:
    with sesion() as s:
        c = _cuenta(s, num)
        r = s.get(ResetSolicitud, c.num)
        if r is None:
            raise CuentaError("Esa cuenta no tiene una solicitud de contraseña nueva.", 409)
        c.pass_hash, c.debe_cambiar, c.intentos, c.bloqueo_hasta = r.pass_hash, False, 0, None
        if c.estado == "bloqueada":
            c.estado = "activa"
        s.delete(r)
        s.commit()


def rechazar_reset(num: str) -> None:
    with sesion() as s:
        c = _cuenta(s, num)
        r = s.get(ResetSolicitud, c.num)
        if r is not None:
            s.delete(r)
            s.commit()


def _quita_reset(s, num: str) -> None:
    r = s.get(ResetSolicitud, num)
    if r is not None:
        s.delete(r)


def cambiar(num: str, actual: Any, nueva: Any) -> None:
    with sesion() as s:
        c = s.get(Cuenta, num)
        if c is None or c.estado != "activa" or not _verifica(str(actual or ""), c.pass_hash):
            raise CuentaError("La contraseña actual no es correcta.", 401)
        valida_politica(nueva, c.num, c.nombre)
        if _verifica(str(nueva), c.pass_hash):
            raise CuentaError("La contraseña nueva debe ser distinta de la actual.")
        c.pass_hash, c.debe_cambiar = _hash(str(nueva)), False
        s.commit()


def estado_de(num: str) -> Optional[Dict[str, Any]]:
    with sesion() as s:
        c = s.get(Cuenta, num)
        return {"num": c.num, "nombre": c.nombre, "estado": c.estado, "debe_cambiar": bool(c.debe_cambiar)} if c else None


def estados() -> Dict[str, str]:
    """{No. de empleado: 'aprobado' | 'pendiente' | otro estado} de las cuentas del checador (para la columna «Conexión» del Equipo de cada campaña)."""
    with sesion() as s:
        return {c.num: ("aprobado" if c.estado == "activa" else c.estado) for c in s.execute(select(Cuenta)).scalars().all()}


# ---------------------------------------------------------------- administración (solo Dirección; lo exige el router)
def lista() -> List[Dict[str, Any]]:
    with sesion() as s:
        rows = s.execute(select(Cuenta).order_by(Cuenta.estado.desc(), Cuenta.nombre)).scalars().all()
        iso = lambda t: t.replace(microsecond=0).isoformat() + "Z" if t else None          # noqa: E731
        pide = {r.num: iso(r.creada) for r in s.execute(select(ResetSolicitud)).scalars().all()}
        return [{"num": c.num, "nombre": c.nombre, "estado": c.estado, "intentos": c.intentos or 0, "debe_cambiar": bool(c.debe_cambiar),
                 "creada": iso(c.creada), "aprobada_por": c.aprobada_por, "ultimo_acceso": iso(c.ultimo_acceso), "reset_solicitado": pide.get(c.num)} for c in rows]


def _cuenta(s, num: str) -> Cuenta:
    c = s.get(Cuenta, agentes.limpia_num(num))
    if c is None:
        raise CuentaError("No existe esa cuenta.", 404)
    return c


def aprobar(num: str, quien: str, now: Optional[dt.datetime] = None) -> None:
    with sesion() as s:
        c = _cuenta(s, num)
        if c.estado != "pendiente":
            raise CuentaError("Esa cuenta no está pendiente.", 409)
        c.estado, c.aprobada_por, c.aprobada_at = "activa", quien[:200], now or ahora()
        s.commit()


def restablecer(num: str, quien: str) -> str:
    """Pone una contraseña temporal (se devuelve UNA vez), desbloquea y obliga a cambiarla al entrar."""
    tmp = temporal()
    with sesion() as s:
        c = _cuenta(s, num)
        if c.estado == "baja":
            raise CuentaError("Esa cuenta está dada de baja.", 409)
        c.pass_hash, c.debe_cambiar, c.intentos, c.bloqueo_hasta = _hash(tmp), True, 0, None
        _quita_reset(s, c.num)                          # la temporal de Dirección sustituye cualquier solicitud en espera
        if c.estado in ("bloqueada", "pendiente"):
            c.estado = "activa" if c.estado == "bloqueada" else c.estado
        s.commit()
    return tmp


def dar_de_baja(num: str) -> None:
    with sesion() as s:
        c = _cuenta(s, num)
        c.estado = "baja"
        _quita_reset(s, c.num)
        s.commit()


def eliminar(num: str) -> Dict[str, int]:
    """Borra la cuenta (sea cual sea su estado) y todos sus registros de guardia con su evidencia. Pensado para limpiar cuentas de prueba o
    creadas por error: no se puede deshacer. Devuelve {'registros': n}. Solo Dirección (lo exige el router)."""
    from app.guardias import store as gstore
    n = agentes.limpia_num(num)
    with sesion() as s:
        c = _cuenta(s, n)
        _quita_reset(s, n)
        s.delete(c)
        s.commit()
    return {"registros": gstore.eliminar_de_agente(n)}


def rechazar_o_borrar_pendiente(num: str) -> None:
    with sesion() as s:
        c = _cuenta(s, num)
        if c.estado != "pendiente":
            raise CuentaError("Solo se puede rechazar una alta pendiente.", 409)
        s.delete(c)
        s.commit()
