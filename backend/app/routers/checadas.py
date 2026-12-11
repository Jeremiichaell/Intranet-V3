"""
Checadas y horas extra (datos del sistema de asistencia, sincronizados por el backend).

  GET  /api/checadas/{campana}            días (retardos/faltas de RH; extras de RH o, si RH las tiene apagadas, calculadas aquí), checadas de hoy, semanas y estado
  GET  /api/checadas/{campana}/estado     {version, estado}: ligero, para que el navegador sepa si hay algo nuevo
  POST /api/checadas/{campana}/autorizar  el supervisor autoriza/rechaza/revierte horas extra {"items":[{num,fecha,estado}]}
                                          (num = identificador opaco que mandó el GET; el No. de Empleado nunca viaja al navegador)

El navegador NUNCA habla con la API del sistema de asistencia (el token solo sirve desde el servidor y no debe salir de
él): solo con estas rutas, con las mismas sesiones y perfiles que el resto del dashboard.
La API de asistencia es de solo lectura: las autorizaciones viven aquí (en el servidor del dashboard).
"""
from __future__ import annotations

import copy
import datetime as dt
import logging
import re
from typing import Optional, Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.access.profiles import Perfil
from app.checadas import mapping, store, sync
from app.asistencia import store as astore
from app.auxiliares import store as axstore
from app.guardias import agentes, modalidad
from app.guardias import store as gstore
from app.routers.dashboard import _require_session

from app.asistencia import permisos

log = logging.getLogger("checadas")


def _solo_direccion_en_lider(request: Request) -> None:
    """«Liderazgo y administración»: Dirección lo maneja todo. El Supervisor (parche 19.0.3) solo la VE (lecturas) y pide sus propias vacaciones (POST /incidencia, que
    revisa que sea el código V y su propio nombre). Cualquier otra escritura es solo de Dirección."""
    if request.path_params.get("campana") != "lider":
        return
    perfil = request.session.get("perfil")
    if perfil == Perfil.DIRECCION.value:
        return
    if perfil == Perfil.SUPERVISOR.value and (request.method == "GET" or request.url.path.endswith("/incidencia")):
        return
    raise HTTPException(status_code=403, detail="Liderazgo y administración solo lo maneja Dirección.")


router = APIRouter(prefix="/api/checadas", tags=["checadas"], dependencies=[Depends(_solo_direccion_en_lider)])


def _check(campana: str) -> None:
    if campana not in sync.campanas():
        raise HTTPException(status_code=404, detail="Campaña sin asistencia habilitada.")


def _perfil(session: dict) -> Perfil:
    try:
        return Perfil(session["perfil"])
    except Exception:
        raise HTTPException(status_code=403, detail="Perfil de sesión inválido.")


def _estado(camp: str) -> Dict[str, Any]:
    st = store.load_status(camp)
    return {k: st.get(k) for k in ("estado", "mensaje", "ok_at", "try_at") if st.get(k) is not None}


def _efectivos(cache: Dict[str, Any], nums: Dict[str, str]) -> Dict[str, Dict[str, tuple]]:
    """{num: {fecha: (minutos extra efectivos, fuente)}} solo de la gente de la campaña."""
    rh_on = mapping.rh_extra_activo(cache)
    return {num: {f: mapping.extra_efectiva(f, d, rh_on) for f, d in dias.items()}
            for num, dias in cache.get("days", {}).items() if num in nums}


def _con_guardias(camp: str, cache: Dict[str, Any], nums: Dict[str, str]) -> Dict[str, Any]:
    return _noches(camp, _con_guardias_base(camp, cache, nums), nums)


def _noches(camp: str, cache: Dict[str, Any], nums: Dict[str, str]) -> Dict[str, Any]:
    """Turno de madrugada (ej. 22:00–06:00): las checadas de después de la medianoche son la SALIDA del turno del día anterior, no una entrada del día nuevo.
    Sin esto, quien entró el 8 a las 22:00 «vuelve a checar» a las 00:00 del 9 y se le cuenta una asistencia que todavía no le toca (hoy entra a las 22:00).
    La salida queda como minutos del día siguiente (> 1440). No toca el caché de disco: se arma al leer."""
    try:
        days, ext, hoy = cache.get("days") or {}, cache.get("ext") or {}, cache.get("hoy") or {}
        cand = {n for n, dd in days.items() if n in nums and any(x.get("e") is not None and x["e"] < 600 for x in dd.values())}
        cand |= {n for n, v in (hoy.get("p") or {}).items() if n in nums and v and min(v) < 600}
        if not cand:
            return cache
        from app.asistencia import registro
        cache = copy.deepcopy(cache)
        days, hoy = cache.setdefault("days", {}), cache.get("hoy") or {}
        previo = lambda f: (dt.date.fromisoformat(f) - dt.timedelta(days=1)).isoformat()      # noqa: E731
        for n in cand:
            hor = registro.horario(camp, n)

            def fin_noche(f0: str) -> Optional[int]:                # hora de fin (min) del turno que EMPEZÓ ese día, si cruza la medianoche
                ex = (ext.get(n) or {}).get(f0)
                if ex:
                    a, b = registro._hhmm_min(ex["ini"]), registro._hhmm_min(ex["fin"])
                else:
                    sc = registro._al_dia(hor, f0)
                    a, b = (sc["ent"], sc["sal"]) if sc else (None, None)
                return b if (a is not None and b is not None and b < a) else None

            def entra_de_noche(f: str) -> bool:                      # parche 19.1.0: ese día su turno también empieza de noche (no es un turno de la mañana)
                ex = (ext.get(n) or {}).get(f)
                if ex:
                    a = registro._hhmm_min(ex["ini"])
                else:
                    sc = registro._al_dia(hor, f)
                    a = sc["ent"] if sc else None
                return a is not None and a >= 720

            dd = days.setdefault(n, {})
            for f1 in sorted(dd):
                x, f0 = dd[f1], previo(f1)
                d0, fin = dd.get(f0), fin_noche(f0)
                if fin is not None and x.get("e") is not None and x["e"] < fin + 180 and (not d0 or d0.get("e") is None or d0["e"] < 720) and entra_de_noche(f1):
                    # parche 19.1.0: la checada de la madrugada es la SALIDA del turno de anoche aunque la entrada de anoche todavía no esté en el caché: no abre asistencia del día nuevo
                    corte = fin + 180
                    if x.get("s") is not None and x["s"] >= corte:
                        x["e"], x["s"] = x["s"], None
                    else:
                        x.update(e=None, s=None, j=0, r=0, sa=0)
                    x["i"] = [t for t in (x.get("i") or []) if t not in ("Retardo", "Checada incompleta", "Jornada incompleta", "Salida anticipada")]
                    if x.get("e") is None and not x["i"] and not x.get("g"):
                        del dd[f1]
                    continue
                if fin is None or not d0 or d0.get("e") is None or d0["e"] < 720 or x.get("e") is None or x["e"] >= fin + 180:
                    continue
                corte = fin + 180
                s_ = x["s"] if (x.get("s") is not None and x["s"] < corte) else x["e"]
                d0["s"], d0["j"] = max(s_, x["e"]) + 1440, max(s_, x["e"]) + 1440 - d0["e"]
                d0["i"] = [t for t in (d0.get("i") or []) if t != "Checada incompleta"]
                if x.get("s") is not None and x["s"] >= corte:       # lo que sigue es su propio turno de ese día: su entrada
                    x["e"], x["s"] = x["s"], None
                else:
                    x.update(e=None, s=None, j=0, r=0, sa=0)
                x["i"] = [t for t in (x.get("i") or []) if t not in ("Retardo", "Checada incompleta", "Jornada incompleta", "Salida anticipada")]
                if x.get("e") is None and not x["i"] and not x.get("g"):
                    del dd[f1]
            p = (hoy.get("p") or {}).get(n)
            f0 = previo(hoy["fecha"]) if hoy.get("fecha") else None
            if p and f0 and fin_noche(f0) is not None and dd.get(f0) and dd[f0].get("e") is not None and dd[f0]["e"] >= 720:
                corte = fin_noche(f0) + 180
                tempranas = [m for m in p if m < corte]
                if tempranas:
                    dd[f0]["s"] = max(tempranas) + 1440
                    dd[f0]["j"] = dd[f0]["s"] - dd[f0]["e"]
                    dd[f0]["i"] = [t for t in (dd[f0].get("i") or []) if t != "Checada incompleta"]
                    hoy["p"][n] = [m for m in p if m >= corte]
            elif p and f0 and fin_noche(f0) is not None and entra_de_noche(hoy["fecha"]) and (dd.get(f0) or {}).get("e") is None:
                corte = fin_noche(f0) + 180                      # parche 19.1.0: la entrada de anoche todavía no está en el caché: la checada de la madrugada es su salida, no la entrada de hoy
                hoy["p"][n] = [m for m in p if m >= corte]
        return cache
    except Exception:                                           # noqa: BLE001  (si algo falla, el dash sigue con los datos tal cual)
        log.exception("checadas %s: no se pudieron acomodar los turnos de madrugada", camp)
        return cache


def _con_guardias_base(camp: str, cache: Dict[str, Any], nums: Dict[str, str]) -> Dict[str, Any]:
    """Copia del caché con los registros de guardia de fin de semana (base de datos del dash) puestos como días normales con g=1.
    No se guarda en el caché de disco: se arma al leer, así una corrección del supervisor se ve al instante."""
    try:
        desde = cache.get("desde") or (dt.date.today() - dt.timedelta(days=62)).isoformat()
        filas = gstore.desde(desde)
    except Exception:                                           # noqa: BLE001  (si la base no responde, el resto del dashboard sigue)
        log.exception("checadas %s: no se pudieron leer las guardias", camp)
        return cache
    gp = _gp_registros(camp, cache, nums)
    app_home = _dias_home_app(camp, desde)
    ck = _finde_checador(camp, cache, nums, gp, {(r["num"], r["fecha"]) for r in filas})
    op = _dias_operativo(desde, nums)
    ext_dias = _dias_extemporaneos(desde, nums) if camp == "lider" else _ext_agentes(camp, desde, nums)
    if not filas and not gp and not ck and not op and not ext_dias:
        return cache
    cache = copy.deepcopy(cache)
    days = cache.setdefault("days", {})
    for r in filas:
        num = r["num"]
        if num not in nums:
            continue
        e, s_ = r["e"], r["s"]
        rec = {"e": e, "s": s_, "j": (s_ - e) if (s_ is not None and s_ > e) else 0, "r": 0, "sa": 0, "x": r["min"], "i": [], "g": 1,
               "gev": {"e": int(all(r["ev_e"])), "s": int(all(r["ev_s"]))}}
        if mapping.guardia_como_jornada(camp):
            rec["x"], rec["gj"] = 0, 1                              # parte de su jornada (bolsa de horas): no es extra, no se autoriza
        if dt.date.fromisoformat(r["fecha"]).weekday() < 5 or (num, r["fecha"]) in app_home:
            rec["x"], rec["gj"], rec["gd"] = 0, 1, 1               # jornada Home office de Auxiliares (entre semana o en fin de semana) o la cuenta de demostración: su registro SUSTITUYE la entrada/salida del biométrico (no es guardia ni extra)
        if r.get("retos"):
            rec["gret"] = r["retos"]                                # verificaciones aleatorias: {n, ok, lejos, sr, pend}
        if r.get("pausas"):
            rec["gpa"] = r["pausas"]                                # comida y personal: {c, cm, pn, pm, en, sc, al}
        if r.get("disp") == "cel":
            rec["gdv"] = 1                                          # entró desde celular o tableta (su conexión se corta si bloquea el equipo o se mueve)
        if r["en_turno"] and not r.get("avisos"):
            rec["gsa"] = 1                                          # en turno y sin avisos activos: la verificación solo le llega con la pestaña abierta
        if r["estimada"]:
            rec["gest"] = 1
        if r["en_turno"]:
            rec["gen"] = 1
        if r["corregida"]:
            rec["gcor"] = 1
        if rec.get("gd"):                                           # parche 19.0.5: si ese día también hay checadas del biométrico, se conservan los dos bloques (presencial y remoto)
            _mezcla_presencial_remoto(rec, _bio_del_dia(cache, num, r["fecha"]))
            if rec.get("pres") and rec.get("rem"):                  # parche 19.0.6: igual que el supervisor, site + home el mismo día: lo que pasa de 8 h laboradas (1 h de comida) es extra por autorizar
                rec["x"] = max(0, rec["pres"]["m"] + rec["rem"]["m"] - 60 - 480)
        days.setdefault(num, {})[r["fecha"]] = rec
    for (num, fecha), rec in op.items():                            # parche 19.0.6: el modo operativo del supervisor es su bloque Home; se suma al del checador si no se traslapan
        bio = _bio_del_dia(cache, num, fecha)
        if not rec.pop("hp", True):
            continue                                                # parche 19.1.0: sin home programado es presencial: la conexión solo marca conexión y no pisa al checador; ese día (y los pasados) se lee del biométrico y no es «Entrada Home»
        _mezcla_presencial_remoto(rec, bio)
        if rec.get("pres") and rec.get("rem"):                      # jornada presencial + home adicional: lo que pasa de 8 h laboradas (1 h de comida) es hora extra y pasa por autorización
            rec["x"] = max(0, rec["pres"]["m"] + rec["rem"]["m"] - 60 - 480)
        days.setdefault(num, {})[fecha] = rec
    for (num, fecha), ext in ext_dias.items():    # parche 19.0.7: horario extemporáneo programado (fuera de su jornada habitual); se menciona el pago de horas nocturnas
        if fecha in days.get(num, {}):
            days[num][fecha] = dict(days[num][fecha], ext=ext)
        cache.setdefault("ext", {}).setdefault(num, {})[fecha] = ext      # 19.0.8: ese día el horario es el extemporáneo (no el de su plantilla) para medir asistencia/retardo/falta
    for (num, fecha), rec in gp.items():
        days.setdefault(num, {})[fecha] = rec                   # guardia presencial: sale del checador (la marca el supervisor con GP)
    for (num, fecha), rec in ck.items():
        days.setdefault(num, {})[fecha] = rec                   # fin de semana en Site: sale del checador, sin que nadie tenga que marcarlo
    return cache


def _home_programado(correo: str, fecha: str) -> bool:
    """Dirección le programó home ese día (día completo, por horas o jornada extemporánea en home). Sin eso, la persona es presencial."""
    try:
        from app.operativo import store as ostore
        p = ostore.prog_de(correo, fecha)
    except Exception:                                           # noqa: BLE001
        log.exception("checadas: no se pudo leer el home programado")
        return True
    return bool(p) and (p.get("tipo") in ("dia", "horas") or (p.get("tipo") == "ext" and p.get("modo") == "home"))


def _dias_operativo(desde: str, nums: Dict[str, str]) -> Dict[tuple, Dict[str, Any]]:
    """{(num, fecha): registro Home} de los supervisores que se conectaron en el modo operativo. Entrada = primera conexión, salida = última (sin salida si sigue
    conectado), horas = suma de sus conexiones; sus actividades (tipo, referencia o descripción, horas y comentario) viajan en `act`."""
    try:
        from app.campanas import store as cstore
        from app.operativo import store as ostore
        por_correo = cstore.correos()
        todo = ostore.registros()
    except Exception:                                           # noqa: BLE001
        log.exception("checadas: no se pudo leer el modo operativo")
        return {}
    hoy = dt.datetime.now(sync.TZ).date().isoformat()
    out: Dict[tuple, Dict[str, Any]] = {}
    for correo, dias in todo.items():
        num = mapping.clean_num(por_correo.get(correo.lower()))
        if not num or num not in nums:
            continue
        for fecha, d in dias.items():
            ses = d.get("ses") or []
            if fecha < desde or not ses:
                continue
            abierta = ses[-1].get("b") is None
            m = sum(max(0, ostore.a_min(x["b"]) - ostore.a_min(x["a"])) for x in ses if x.get("b"))
            rec = {"e": ostore.a_min(ses[0]["a"]), "s": None if abierta else ostore.a_min(ses[-1]["b"]), "j": m, "r": 0, "sa": 0, "x": 0, "i": [],
                   "g": 1, "gj": 1, "gd": 1, "gop": 1, "hp": _home_programado(correo, fecha)}
            if abierta and fecha >= hoy:
                rec["gen"] = 1
            if d.get("acts"):
                rec["act"] = [{"i": a["ini"], "f": a["fin"], "t": a.get("tipo") or "", "d": (a.get("desc") if a.get("tipo") == "Administrativa" else a.get("ref")) or "", "c": a.get("com") or ""}
                              for a in sorted(d["acts"], key=lambda a: a["ini"])]
            out[(num, fecha)] = rec
    return out


def _minutos_nocturnos(ini: int, fin: int) -> int:
    """Minutos entre las 20:00 y las 06:00 (jornada nocturna) dentro de [ini, fin); si fin <= ini, el horario termina al día siguiente."""
    if fin <= ini:                                                  # horario de madrugada (ej. 22:00–06:00): termina al día siguiente
        fin += 1440
    ov = lambda a, b: max(0, min(fin, b) - max(ini, a))
    return ov(0, 360) + ov(1200, 1800)


def _dias_extemporaneos(desde: str, nums: Dict[str, str]) -> Dict[tuple, Dict[str, Any]]:
    """{(num, fecha): {ini, fin, noct}} del horario extemporáneo que Dirección programó a los supervisores (el pago de horas nocturnas va en `noct`, en minutos)."""
    try:
        from app.campanas import store as cstore
        from app.operativo import store as ostore
        por_correo = cstore.correos()
        prog = ostore.prog_desde(desde)
    except Exception:                                           # noqa: BLE001
        log.exception("checadas: no se pudo leer el horario extemporáneo")
        return {}
    out: Dict[tuple, Dict[str, Any]] = {}
    for fecha, por in prog.items():
        for correo, p in por.items():
            num = mapping.clean_num(por_correo.get(correo.lower()))
            if num and num in nums and p.get("tipo") == "ext":
                a, b = ostore.a_min(p["ini"]), ostore.a_min(p["fin"])
                out[(num, fecha)] = {"ini": p["ini"], "fin": p["fin"], "modo": p.get("modo") or "presencial", "noct": _minutos_nocturnos(a, b)}
    return out


def _ext_agentes(camp: str, desde: str, nums: Dict[str, str]) -> Dict[tuple, Dict[str, Any]]:
    try:
        from app.asistencia import extemporaneo
        return extemporaneo.dias_de(camp, desde, nums)
    except Exception:                                           # noqa: BLE001
        log.exception("checadas %s: no se pudo leer el horario extemporáneo", camp)
        return {}


def _bio_del_dia(cache: Dict[str, Any], num: str, fecha: str) -> Optional[tuple]:
    """(entrada, salida) en minutos de la parte PRESENCIAL de ese día según el biométrico, o None si no checó. La salida es None si solo hay una checada."""
    try:
        if dt.date.fromisoformat(fecha).weekday() >= 5:
            p = (((cache.get("finde") or {}).get(fecha) or {}).get("p") or {}).get(num) or []
            if not p:
                return None
            return p[0], (p[-1] if len(p) > 1 and p[-1] - p[0] >= 5 else None)
    except ValueError:
        return None
    x = ((cache.get("days") or {}).get(num) or {}).get(fecha) or {}
    if x.get("e") is None or x.get("g"):
        hoy = cache.get("hoy") or {}                                # el día en curso aún no lo evalúa RH: sus checadas están en `hoy` (si no, quien acaba de checar entraría pidiendo foto)
        p = ((hoy.get("p") or {}).get(num) or []) if hoy.get("fecha") == fecha else []
        if not p:
            return None
        return p[0], (p[-1] if len(p) > 1 and p[-1] - p[0] >= 5 else None)
    return x["e"], x.get("s")


def biometrico_del_dia(correo: str, fecha: str) -> bool:
    """True si el supervisor (por su correo) ya checó en el biométrico ese día: en ese caso el modo operativo no le pide foto ni ubicación."""
    try:
        from app.campanas import store as cstore
        num = mapping.clean_num(cstore.correos().get((correo or "").lower()))
        if not num or num not in mapping.nums_de("lider"):
            return False
        return _bio_del_dia(store.load_cache("lider"), num, fecha) is not None
    except Exception:                                           # noqa: BLE001
        log.exception("checadas: no se pudo consultar el biométrico del supervisor")
        return False


def _mezcla_presencial_remoto(rec: Dict[str, Any], bio: Optional[tuple]) -> None:
    """Día con dos tramos: presencial (checador) y remoto (registro de Auxiliares). Guarda cada bloque en `pres` y `rem` ({e, s, m} en minutos); el día va de la
    primera entrada a la última salida, y sus minutos son la suma de los dos bloques (el hueco entre uno y otro no cuenta)."""
    if not bio or rec.get("e") is None:
        return
    be, bs = bio
    if rec.get("s") is None and be > rec["e"]:                      # el home sigue abierto y después llegó al site: el home termina cuando checó (el checador cuenta aparte y se suman)
        rec["s"] = be
    if not ((bs is not None and bs <= rec["e"]) or (rec.get("s") is not None and rec["s"] <= be)):
        return                                                      # los horarios se traslapan: es el mismo turno (el registro Home sustituye al checador, como siempre)
    pm = (bs - be) if (bs is not None and bs > be) else 0
    hm = (rec["s"] - rec["e"]) if (rec.get("s") is not None and rec["s"] > rec["e"]) else 0
    rec["pres"] = {"e": be, "s": bs, "m": pm}
    rec["rem"] = {"e": rec["e"], "s": rec.get("s"), "m": hm}
    rec["e"] = min(be, rec["e"])
    rec["s"] = None if (rec.get("s") is None or bs is None) else max(rec["s"], bs)          # la última checada sin salida: el día sigue abierto
    rec["j"] = pm + hm


def _dias_home_app(camp: str, desde: str) -> set:
    """(num, fecha) de los días en que el agente trabajó en Home office desde Auxiliares: si cayó en sábado o domingo, su registro es su jornada y no una guardia."""
    try:
        hasta = (dt.date.fromisoformat(axstore.hoy()) + dt.timedelta(days=1)).isoformat()
        return {(num, f) for f, por in axstore.dias(camp, desde, hasta).items() for num, d in por.items() if d.get("mod") == "home"}
    except Exception:                                           # noqa: BLE001
        log.exception("checadas %s: no se pudieron leer los días Home de Auxiliares", camp)
        return set()


def _finde_checador(camp: str, cache: Dict[str, Any], nums: Dict[str, str], gp: Dict[tuple, Any], con_registro: set) -> Dict[tuple, Dict[str, Any]]:
    """Sábado y domingo en Site: la asistencia sale del checador. Primera y última checada de cada persona ese día (dos checadas con menos de 5 minutos
    cuentan como una); horas = salida − entrada − 1 h de comida. Es su jornada (gj), no una extra. Si la persona ya tiene registro de Auxiliares
    (Home) o una guardia presencial marcada ese día, manda ese."""
    fd = cache.get("finde") or {}
    if not sync.finde_siempre():
        return {}
    hoy = dt.datetime.now(sync.TZ).date().isoformat()
    out: Dict[tuple, Dict[str, Any]] = {}
    for fecha, reg in fd.items():
        try:
            if dt.date.fromisoformat(fecha).weekday() < 5:
                continue
        except ValueError:
            continue
        for num, p in (reg.get("p") or {}).items():
            if num not in nums or not p or (num, fecha) in gp or (num, fecha) in con_registro:
                continue
            e = p[0]
            s_ = p[-1] if (len(p) > 1 and p[-1] - p[0] >= 5) else None
            rec = {"e": e, "s": s_, "j": (s_ - e) if s_ is not None else 0, "r": 0, "sa": 0, "x": 0, "i": [], "g": 1, "gp": 1, "gj": 1}
            if s_ is None and fecha >= hoy:
                rec["gen"] = 1                                  # sigue en turno: todavía no checa la salida
            out[(num, fecha)] = rec
    return out


def _gp_registros(camp: str, cache: Dict[str, Any], nums: Dict[str, str]) -> Dict[tuple, Dict[str, Any]]:
    """Guardias presenciales (GP) del supervisor cruzadas con las checadas crudas de ese sábado/domingo (cache['finde']): primera y última checada = entrada y
    salida (dos checadas con menos de 5 minutos de diferencia cuentan como una). Horas = salida − entrada − 1 h de comida; con la regla 'jornada' de la
    campaña (Conekta) son parte de su bolsa de horas y no se autorizan como extra. Sin foto ni ubicación: la evidencia es el biométrico."""
    fd = cache.get("finde") or {}
    if not fd:
        return {}
    try:
        ds = astore.load(camp)
    except Exception:                                           # noqa: BLE001
        return {}
    clave = {tuple(sorted(agentes._tokens(n))): num for num, n in nums.items()}
    hoy = dt.datetime.now(sync.TZ).date().isoformat()
    out: Dict[tuple, Dict[str, Any]] = {}
    ofi: Dict[str, set] = {}
    for a in (ds or {}).get("agents", []):
        num = clave.get(tuple(sorted(agentes._tokens(a.get("name")))))
        if not num:
            n = mapping.clean_num(a.get("num"))
            num = n if n in nums else None
        if not num:
            continue
        for fecha, code in (a.get("days") or {}).items():
            dec = code == "G" and num in ofi.setdefault(fecha, modalidad.oficina_de(fecha))      # marcada G, pero el agente confirmó oficina con su checada: cuenta como presencial
            if code != "GP" and not dec:
                continue
            p = ((fd.get(fecha) or {}).get("p") or {}).get(num)
            if not p:
                continue
            e = p[0]
            s_ = p[-1] if (len(p) > 1 and p[-1] - p[0] >= 5) else None
            rec = {"e": e, "s": s_, "j": (s_ - e) if s_ is not None else 0, "r": 0, "sa": 0, "x": gstore.horas_min(e, s_), "i": [], "g": 1, "gp": 1}
            if dec:
                rec["dec"] = 1
            if mapping.guardia_como_jornada(camp):
                rec["x"], rec["gj"] = 0, 1
            if s_ is None and fecha >= hoy:
                rec["gen"] = 1                                  # sigue en la guardia: todavía no checa la salida
            out[(num, fecha)] = rec
    return out


def _public(camp: str) -> Dict[str, Any]:
    nums = mapping.nums_de(camp)
    cache, auth = _con_guardias(camp, store.load_cache(camp), nums), store.load_auth(camp)
    ef = _efectivos(cache, nums)
    pid = lambda n: mapping.public_id(camp, n)                     # noqa: E731  (el No. de Empleado no viaja al navegador)
    nombre = lambda n: nums.get(n) or cache.get("names", {}).get(n) or "Sin nombre"   # noqa: E731  (mismo nombre que la bitácora: cruza con los horarios)
    agentes: List[Dict[str, Any]] = []
    for num, dias in sorted(cache.get("days", {}).items(), key=lambda kv: nombre(kv[0]).lower()):
        if num not in nums:
            continue                                   # salió de la bitácora: no se muestra
        out = {}
        for fecha, d in dias.items():
            d = dict(d)
            x, fuente = ef[num][fecha]
            d["x"], d["xs"] = x, fuente
            a = auth.get(f"{num}|{fecha}")
            if a:
                if a.get("min") == x:
                    d["aut"] = a["estado"]
                else:
                    d["aut_old"] = True                # los minutos cambiaron después de autorizar: vuelve a quedar pendiente
            out[fecha] = d
        agentes.append({"num": pid(num), "nombre": nombre(num), "dias": out, **({"ext": cache["ext"][num]} if (cache.get("ext") or {}).get(num) else {})})
    hoy = cache.get("hoy")
    if hoy:
        hoy = {"fecha": hoy.get("fecha"), "p": {pid(n): v for n, v in (hoy.get("p") or {}).items() if n in nums}}
        for n in (cache.get("hoy") or {}).get("p", {}):         # alguien que solo tiene checadas de hoy (aún sin días evaluados)
            if n in nums and not any(a["num"] == pid(n) for a in agentes):
                agentes.append({"num": pid(n), "nombre": nombre(n), "dias": {}, **({"ext": cache["ext"][n]} if (cache.get("ext") or {}).get(n) else {})})
    sem = [dict(w, num=pid(w["num"])) for w in mapping.semanales_efectivos(cache, ef_min(ef)) if w["num"] in nums]
    return {"version": store.version(camp), "estado": _estado(camp), "disponible": bool(agentes),
            "desde": cache.get("desde"), "hasta": cache.get("hasta"), "agentes": agentes, "hoy": hoy, "semanales": sem}


def ef_min(ef: Dict[str, Dict[str, tuple]]) -> Dict[str, Dict[str, int]]:
    return {n: {f: v[0] for f, v in dias.items() if v[1] != "guardia"} for n, dias in ef.items()}


@router.get("/{campana}")
def get_checadas(campana: str, request: Request):
    _require_session(request)
    _check(campana)
    return _public(campana)


@router.get("/{campana}/estado")
def get_estado(campana: str, request: Request):
    _require_session(request)
    _check(campana)
    return {"version": store.version(campana), "estado": _estado(campana)}


@router.get("/{campana}/diagnostico")
def get_diagnostico(campana: str, request: Request, forzar: int = 0):
    """Parche 18.12 (solo Dirección): quién de la campaña no tiene asistencia en el dash y por qué (número distinto al del biométrico, sin registros…).
    Consulta el sistema de asistencia en solo lectura y recuerda el resultado 60 s."""
    s = _require_session(request)
    if s.get("perfil") != Perfil.DIRECCION.value:
        raise HTTPException(status_code=403, detail="La revisión de conexión con el biométrico es solo para Dirección.")
    _check(campana)
    from app.checadas import diagnostico
    return diagnostico.revisar(campana, forzar=bool(forzar))


class Item(BaseModel):
    num: str = Field(min_length=1, max_length=40)       # identificador opaco (ver mapping.public_id)
    fecha: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    estado: str = Field(pattern=r"^(ok|no|)$")


class Autorizar(BaseModel):
    items: List[Item] = Field(min_length=1, max_length=300)


@router.post("/{campana}/autorizar")
def autorizar(campana: str, body: Autorizar, request: Request):
    session = _require_session(request)
    _check(campana)
    if _perfil(session) not in (Perfil.SUPERVISOR, Perfil.DIRECCION):
        raise HTTPException(status_code=403, detail="Tu perfil no puede autorizar horas extra.")
    if not permisos.puede_modificar(campana, session):
        raise HTTPException(status_code=403, detail="Solo el supervisor de esta campaña (o Dirección) puede hacer este cambio.")
    nums = mapping.nums_de(campana)
    cache = _con_guardias(campana, store.load_cache(campana), nums)
    ids = {mapping.public_id(campana, n): n for n in nums}          # el navegador manda el identificador opaco, no el No. de Empleado
    ef = _efectivos(cache, nums)
    todo = []
    for it in body.items:
        num = ids.get(it.num)
        if num is None or it.fecha not in ef.get(num, {}):
            raise HTTPException(status_code=400, detail="No hay datos de esa persona en esa fecha.")
        x = ef[num][it.fecha][0]
        if it.estado and not x:
            raise HTTPException(status_code=400, detail=f"No hay hora extra de esa persona el {it.fecha}.")
        todo.append((f"{num}|{it.fecha}", it.estado, x))
    store.set_auth(campana, todo, session.get("correo") or "desconocido")
    log.info("checadas %s: %s registró %d autorización(es)", campana, session.get("correo"), len(todo))
    return _public(campana)


class EliminarGuardia(BaseModel):
    num: str = Field(min_length=1, max_length=40)                  # identificador opaco
    fecha: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


@router.post("/{campana}/guardia/eliminar")
def eliminar_guardia(campana: str, body: EliminarGuardia, request: Request):
    """Solo Dirección: borra el registro de guardia de una persona en un día (con su foto y ubicación). Sirve para quitar pruebas o registros
    hechos por error; el día vuelve a mostrar lo que diga el biométrico. No se puede deshacer."""
    session = _require_session(request)
    _check(campana)
    if _perfil(session) != Perfil.DIRECCION:
        raise HTTPException(status_code=403, detail="Solo Dirección puede eliminar un registro de guardia.")
    nums = mapping.nums_de(campana)
    num = {mapping.public_id(campana, n): n for n in nums}.get(body.num)
    if num is None:
        raise HTTPException(status_code=400, detail="Persona no encontrada.")
    try:
        n = gstore.eliminar_registro(num, body.fecha)
    except Exception:                                           # noqa: BLE001  (p. ej. el usuario de la base no tiene permiso de borrar)
        log.exception("checadas %s: no se pudo eliminar la guardia", campana)
        raise HTTPException(status_code=500, detail="La base de datos no permitió borrar el registro. Pide a TI que lo borre.")
    if not n:
        raise HTTPException(status_code=404, detail="Esa persona no tiene registro de guardia ese día.")
    store.touch(campana)
    log.info("checadas %s: %s eliminó la guardia de %s del %s", campana, session.get("correo"), body.num, body.fecha)
    return _public(campana)


class Correccion(BaseModel):
    num: str = Field(min_length=1, max_length=40)                  # identificador opaco
    fecha: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    entrada: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    salida: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


@router.post("/{campana}/guardia/corregir")
def corregir_guardia(campana: str, body: Correccion, request: Request):
    """El supervisor corrige la entrada y/o la salida de una guardia (lo original queda en la base). Si ya estaba autorizada, vuelve a pendiente."""
    session = _require_session(request)
    _check(campana)
    if _perfil(session) not in (Perfil.SUPERVISOR, Perfil.DIRECCION):
        raise HTTPException(status_code=403, detail="Tu perfil no puede corregir guardias.")
    if not permisos.puede_modificar(campana, session):
        raise HTTPException(status_code=403, detail="Solo el supervisor de esta campaña (o Dirección) puede hacer este cambio.")
    nums = mapping.nums_de(campana)
    num = {mapping.public_id(campana, n): n for n in nums}.get(body.num)
    if num is None:
        raise HTTPException(status_code=400, detail="Persona no encontrada.")
    if not body.entrada and not body.salida:
        raise HTTPException(status_code=400, detail="Indica la hora de entrada y/o de salida.")
    m = lambda h: None if not h else int(h[:2]) * 60 + int(h[3:])                      # noqa: E731
    e, s_ = m(body.entrada), m(body.salida)
    if e is not None and s_ is not None and s_ <= e:
        raise HTTPException(status_code=400, detail="La salida debe ser posterior a la entrada.")
    try:
        ok = gstore.corregir(num, body.fecha, e, s_, session.get("correo") or "desconocido")
    except gstore.Conflicto as ex:
        raise HTTPException(status_code=400, detail=str(ex))
    if not ok:
        raise HTTPException(status_code=404, detail="Esa persona no tiene registro de guardia ese día.")
    store.touch(campana)
    log.info("checadas %s: %s corrigió la guardia de %s del %s", campana, session.get("correo"), body.num, body.fecha)
    return _public(campana)
