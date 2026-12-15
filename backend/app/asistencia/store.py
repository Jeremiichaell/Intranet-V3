"""
Almacén en disco del dataset de asistencia (una carpeta, un JSON por campaña).

Por qué archivos y no memoria: uvicorn puede correr con varios workers (procesos) y todos deben
ver lo mismo — y los datos deben sobrevivir a un reinicio del servicio.

Garantías:
  - Escritura atómica (archivo temporal + os.replace): nunca queda un JSON a medias.
  - Candado de archivo (fcntl.flock) alrededor de leer-mezclar-escribir: dos supervisores
    subiendo a la vez no se pisan.
  - Cada cambio incrementa `version` (archivo {campana}.version, minúsculo): el stream en
    tiempo real solo lee ese número para saber si hay algo nuevo.
  - Bitácora de cambios {campana}.log.jsonl (quién, cuándo, qué archivo) y copia del archivo
    original subido en uploads/ (se conservan las últimas 30) para poder recuperar/auditar.

Carpeta: variable de entorno ASISTENCIA_DATA_DIR (default: backend/data/asistencia).
*** Contiene datos de personal: la carpeta debe tener permisos solo para el usuario del servicio. ***
"""
from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import json
import os
import re
import tempfile
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

from app.asistencia import parser

DEFAULT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "data", "asistencia")
KEEP_UPLOADS = 30


def data_dir() -> str:
    d = os.environ.get("ASISTENCIA_DATA_DIR") or DEFAULT_DIR
    os.makedirs(d, exist_ok=True)
    return d


def _safe_camp(camp: str) -> str:
    if not re.fullmatch(r"[a-z0-9_]{1,40}", camp or ""):
        raise ValueError("campaña inválida")
    return camp


def _path(camp: str, ext: str) -> str:
    return os.path.join(data_dir(), f"{_safe_camp(camp)}.{ext}")


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _atomic_write(path: str, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


@contextlib.contextmanager
def _lock(camp: str):
    with open(_path(camp, "lock"), "a+") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


def version(camp: str) -> int:
    """Número de versión actual (0 si nunca se ha subido nada). Lectura barata: sirve para el stream."""
    try:
        with open(_path(camp, "version"), "r", encoding="utf-8") as f:
            return int(f.read().strip() or 0)
    except (FileNotFoundError, ValueError):
        return 0


def load(camp: str) -> Optional[Dict[str, Any]]:
    """Dataset guardado + metadatos (version, updated_at, updated_by), o None si no hay nada."""
    try:
        with open(_path(camp, "json"), "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def _log(camp: str, entry: Dict[str, Any]) -> None:
    with open(_path(camp, "log.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def log_event(camp: str, who: str, action: str, detail: Dict[str, Any]) -> None:
    """Renglón en la bitácora de la campaña (p. ej. si salió o no el correo de aviso)."""
    with _lock(camp):
        _log(camp, {"at": _now_iso(), "who": who, "action": action, **detail})


def _keep_original(camp: str, filename: str, raw: bytes, ver: int) -> None:
    up = os.path.join(data_dir(), "uploads", _safe_camp(camp))
    os.makedirs(up, exist_ok=True)
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(filename or "archivo"))[:80]
    with open(os.path.join(up, f"v{ver:06d}_{base}"), "wb") as f:
        f.write(raw)
    old = sorted(os.listdir(up))
    for n in old[:-KEEP_UPLOADS]:
        with contextlib.suppress(OSError):
            os.unlink(os.path.join(up, n))


def _commit(camp: str, ds: Optional[Dict[str, Any]], who: str, action: str, detail: Dict[str, Any]) -> int:
    ver = version(camp) + 1
    if ds is None:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(_path(camp, "json"))
    else:
        ds = dict(ds, version=ver, updated_at=_now_iso(), updated_by=who)
        _atomic_write(_path(camp, "json"), json.dumps(ds, ensure_ascii=False))
    _atomic_write(_path(camp, "version"), str(ver))      # al final: el stream avisa cuando el dato ya está escrito
    _log(camp, {"at": _now_iso(), "who": who, "action": action, "version": ver, **detail})
    return ver


def apply_upload(camp: str, filename: str, raw: bytes, who: str, mode: str = "merge") -> Dict[str, Any]:
    """
    Lee el archivo (ParseError si no sirve; en ese caso NO se toca nada de lo ya guardado),
    lo suma (mode='merge') o reemplaza (mode='replace') lo guardado, y devuelve el dataset nuevo.
    """
    new_ds = parser.parse_upload(filename, raw)       # falla antes de tomar el candado
    with _lock(camp):
        cur = load(camp)
        ds = parser.merge_datasets(cur, new_ds) if (cur and mode == "merge") else new_ds
        ver = _commit(camp, ds, who, f"upload-{mode}", {"file": filename, "bytes": len(raw), "agents": len(new_ds["agents"]),
                                                          "from": new_ds["first"], "to": new_ds["lastFilled"]})
        _keep_original(camp, filename, raw, ver)
        return load(camp)


def clear(camp: str, who: str) -> None:
    with _lock(camp):
        if load(camp) is not None:
            _commit(camp, None, who, "clear", {})


# ---------------------------------------------------------------- incidencias capturadas en el dash
INCIDENCIA_FILE = "Incidencias (dash)"
def _de_baja(a: Optional[Dict[str, Any]], d: str) -> bool:
    """¿Esa persona ya estaba dada de baja ese día? (tiene BAJA ese día o uno anterior; la baja sigue hasta que alguien la quite)."""
    return bool(a) and any(c == "BAJA" and f <= d for f, c in (a.get("days") or {}).items())


CODIGOS_INCIDENCIA = ("D", "V", "VU", "INCG", "FJ", "FI", "G", "GP", "AM", "RM", "BAJA")  # G = guardia de fin de semana en casa (la cumple registrándose en /guardia); GP = guardia presencial (se cumple checando en el biométrico)
VAC_ANTICIPACION_DIAS = int(os.environ.get("ASISTENCIA_VAC_DIAS", "14"))      # lineamiento: las vacaciones se piden con 14 días naturales de anticipación (Jeremy, 5-nov-2026)
MAX_RANGO_DIAS = 62
MAX_AGENTES_INCIDENCIA = 300


def _rango(desde: str, hasta: str) -> list:
    try:
        a, b = dt.date.fromisoformat(desde), dt.date.fromisoformat(hasta)
    except (TypeError, ValueError):
        raise ValueError("Fecha inválida (usa AAAA-MM-DD).")
    if b < a:
        raise ValueError("La fecha final no puede ser anterior a la inicial.")
    n = (b - a).days + 1
    if n > MAX_RANGO_DIAS:
        raise ValueError(f"El rango no puede pasar de {MAX_RANGO_DIAS} días.")
    if not (dt.date(2020, 1, 1) <= a and b <= dt.date(2100, 1, 1)):
        raise ValueError("Fecha fuera de rango.")
    return [(a + dt.timedelta(days=i)).isoformat() for i in range(n)]


def _hm(v: Optional[str]) -> Optional[int]:
    """'HH:MM' -> minutos desde medianoche; None si viene vacío; ValueError si no es una hora."""
    if v in (None, ""):
        return None
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(v).strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ValueError("Hora inválida (usa HH:MM).")
    return int(m.group(1)) * 60 + int(m.group(2))


def apply_incidencia(camp: str, who: str, agentes: list, desde: str, hasta: str, codigo: Optional[str], info: Optional[Dict[str, Any]] = None,
                     motivo: Optional[str] = None, hora_e: Optional[str] = None, hora_s: Optional[str] = None,
                     hoy: Optional[dt.date] = None, quien_nombre: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """
    El supervisor registra (codigo ∈ D, V, INCG, FJ, FI) o quita (codigo None) una incidencia de uno o varios agentes en un rango de
    días. Se guarda en el mismo dataset que el Excel (mismo agente + mismo día: gana lo último), así que lo ven todos al instante.
    Asistencia / retardo / falta NO se capturan: las calcula el dash con las checadas. ValueError si algo no es válido (no toca nada).
    `motivo` (opcional, hasta 200 caracteres: «IMSS», «accidente en el camino»…) se guarda con la incidencia y va en el correo a gerencia.
    Para la guardia (G, o GP si es presencial con el checador) `hora_e`/`hora_s` son el horario en que debe conectarse ese día (HH:MM): quien hace guardia en fin de semana puede ser de la
    tarde y entrar en la mañana; con ese horario se decide si cumplió, llegó tarde o faltó. Sin horario se usa el normal de la bitácora.
    """
    if codigo is not None and codigo not in CODIGOS_INCIDENCIA:
        raise ValueError("Tipo de incidencia no válido.")
    names = []
    for n in agentes or []:
        n = re.sub(r"\s+", " ", str(n or "")).strip()
        if n and n not in names:
            names.append(n)
    if not names:
        raise ValueError("Falta el agente.")
    if len(names) > MAX_AGENTES_INCIDENCIA:
        raise ValueError("Demasiados agentes en una sola captura.")
    if any(len(n) > 120 for n in names):
        raise ValueError("Nombre de agente demasiado largo.")
    days = _rango(desde, hasta or desde)
    hoy = hoy or dt.datetime.now(ZoneInfo("America/Mexico_City")).date()
    if codigo in ("AM", "RM") and any(dt.date.fromisoformat(d) > hoy for d in days):
        raise ValueError("La asistencia o el retardo puestos a mano solo se marcan para hoy o días pasados.")
    if codigo == "VU" and len(names) != 1:
        raise ValueError("La vacación urgente es individual: se registra una persona a la vez.")
    if codigo == "BAJA" and len(names) != 1:
        raise ValueError("La baja es individual: se registra una persona a la vez.")
    if codigo == "VU" and not re.sub(r"\s+", " ", str(motivo or "")).strip():
        raise ValueError("El motivo es obligatorio en la vacación urgente.")
    if codigo in ("G", "GP") and any(dt.date.fromisoformat(d).weekday() < 5 for d in days):
        raise ValueError("La guardia solo se marca en sábado o domingo.")
    motivo = re.sub(r"\s+", " ", str(motivo or "")).strip()[:200] or None
    if codigo == "V":
        motivo = None                                           # en vacaciones convencionales no se pide ni se guarda motivo (es un derecho); solo la vacación urgente lo lleva
    he, hs = _hm(hora_e), _hm(hora_s)
    if (he is None) != (hs is None):
        raise ValueError("Indica la hora de entrada y la de salida de la guardia.")
    if he is not None and hs <= he:
        raise ValueError("La salida de la guardia debe ser posterior a la entrada.")
    gh = [he, hs] if (codigo in ("G", "GP") and he is not None) else None
    if codigo is None:
        motivo = None
    with _lock(camp):
        cur = load(camp)
        if cur is None and codigo is None:
            return None                                         # nada que quitar
        ds = json.loads(json.dumps(cur)) if cur else {"agents": [], "dates": [], "first": days[0], "last": days[-1], "lastFilled": days[0],
                                                       "file": INCIDENCIA_FILE, "files": [INCIDENCIA_FILE], "sheet": "", "issues": []}
        amap = {parser.norm_name(a["name"]): a for a in ds["agents"]}
        if codigo == "V" and VAC_ANTICIPACION_DIAS > 0:         # 14 días de anticipación; lo ya registrado como V no se vuelve a juzgar al reabrirlo
            primera = hoy + dt.timedelta(days=VAC_ANTICIPACION_DIAS)
            for n in names:
                a0 = amap.get(parser.norm_name(n))
                if any(dt.date.fromisoformat(d) < primera and (a0["days"].get(d) if a0 else None) != "V" for d in days):
                    raise ValueError(f"Las vacaciones se solicitan con {VAC_ANTICIPACION_DIAS} días naturales de anticipación: la primera fecha posible es el {primera.day:02d}/{primera.month:02d}/{primera.year}. "
                                     "Si es algo urgente, regístralo como vacación urgente (VU).")
        antes: Dict[str, int] = {}
        cambia = False
        masivo = len(names) > 1 and codigo not in (None, "BAJA")      # parche 19.1.2: «a todo el equipo» no toca a quien ya está dada de baja (desde su baja en adelante)
        for n in names:
            a0 = amap.get(parser.norm_name(n))
            for d in days:
                if masivo and _de_baja(a0, d):
                    continue
                prev = a0["days"].get(d) if a0 else None
                if prev:
                    antes[prev] = antes.get(prev, 0) + 1
                if prev != codigo or (codigo and ((a0.get("notes") or {}).get(d) != motivo or ((a0.get("gh") or {}).get(d) or None) != gh)):
                    cambia = True
        if not cambia:
            return cur                                           # ya estaba así: no se guarda ni se avisa
        if info is not None:
            info.update({"accion": "quitar" if codigo is None else ("cambio" if antes else "registro"), "codigo": codigo, "desde": days[0], "hasta": days[-1],
                         "agentes": names[:15], "n_agentes": len(names), "n_dias": len(days), "antes": antes, "motivo": motivo,
                         "hora_e": hora_e if gh else None, "hora_s": hora_s if gh else None})
        for n in names:
            a = amap.get(parser.norm_name(n))
            if a is None:
                a = amap[parser.norm_name(n)] = {"name": n, "turno": "", "num": "", "days": {}}
                ds["agents"].append(a)
            for d in days:
                if masivo and _de_baja(a, d):
                    continue
                if codigo in ("AM", "RM"):                       # parche 19.1.4: quién y cuándo puso a mano la asistencia o el retardo (la ficha lo muestra)
                    a.setdefault("chg", {})[d] = {"p": (quien_nombre or "").strip() or who, "e": dt.datetime.now(ZoneInfo("America/Mexico_City")).isoformat(timespec="minutes")}
                elif (a.get("chg") or {}).get(d):
                    a["chg"].pop(d, None)
                if codigo:
                    a["days"][d] = codigo
                    (a.setdefault("notes", {}).__setitem__(d, motivo) if motivo else (a.get("notes") or {}).pop(d, None))
                    (a.setdefault("gh", {}).__setitem__(d, gh) if gh else (a.get("gh") or {}).pop(d, None))
                else:
                    a["days"].pop(d, None)
                    (a.get("notes") or {}).pop(d, None)
                    (a.get("gh") or {}).pop(d, None)
            for k in ("notes", "gh", "chg"):
                if k in a and not a[k]:
                    del a[k]
        filled = [d for a in ds["agents"] for d in a["days"]]
        lo = min([ds["first"], days[0]] + filled)
        hi = max([ds["last"], days[-1]] + filled)
        d0, d1 = dt.date.fromisoformat(lo), dt.date.fromisoformat(hi)
        ds["dates"] = [(d0 + dt.timedelta(days=i)).isoformat() for i in range((d1 - d0).days + 1)]      # fechas seguidas: sin huecos
        ds["first"], ds["last"] = ds["dates"][0], ds["dates"][-1]
        ds["lastFilled"] = max(filled) if filled else ds["last"]
        files = list(ds.get("files") or [ds.get("file")])
        if INCIDENCIA_FILE not in files:
            files.append(INCIDENCIA_FILE)
        ds["files"] = files[-50:]
        ds["file"] = ds.get("file") or INCIDENCIA_FILE
        _commit(camp, ds, who, "incidencia" if codigo else "incidencia-quitar",
                {"codigo": codigo, "desde": days[0], "hasta": days[-1], "agentes": names[:10], "n_agentes": len(names)})
        return load(camp)


# ---------------------------------------------------------------- renombre de una persona (parche 18.28)
def fusionar_nombres(camp: str, pares: list, who: str = "sistema") -> int:
    """Lo capturado en Asistencia vive en un renglón por NOMBRE. Cuando alguien cambia de nombre en Equipo (María Fernanda → Kenia) lo capturado antes se queda en el renglón viejo y
    el nombre nuevo sale con otro renglón vacío. Esto pasa lo del nombre viejo al nuevo: `pares` = [(nombre viejo, nombre nuevo, No. de empleado)]. Por fecha gana lo del nombre nuevo
    (lo más reciente); el renglón viejo desaparece. Devuelve cuántos renglones se juntaron (0 = nada que hacer, no se guarda nada)."""
    from app.guardias import agentes as _ag

    def clave(n: Any) -> tuple:
        return tuple(sorted(_ag._tokens(n)))
    n_ok = 0
    with _lock(camp):
        cur = load(camp)
        if not cur:
            return 0
        ds = json.loads(json.dumps(cur))
        for viejo, nuevo, num in pares:
            kv, kn = clave(viejo), clave(nuevo)
            if not kv or not kn or kv == kn:
                continue
            filas = [a for a in ds["agents"] if clave(a.get("name")) == kv]
            if not filas:
                continue
            dest = next((a for a in ds["agents"] if clave(a.get("name")) == kn), None)
            if dest is None:
                dest = {"name": str(nuevo).strip(), "turno": "", "num": "", "days": {}}
                ds["agents"].append(dest)
            for v in filas:
                for k, val in v.items():
                    if k == "name":
                        continue
                    if isinstance(val, dict) and k in ("days", "notes", "gh", "sa", "rev"):
                        d = dest.setdefault(k, {})
                        for f, x in val.items():
                            d.setdefault(f, x)
                    elif k not in dest or dest[k] in ("", None):
                        dest[k] = val
                ds["agents"].remove(v)
                n_ok += 1
            if num and not dest.get("num"):
                dest["num"] = str(num)
        if not n_ok:
            return 0
        _commit(camp, ds, who, "renombre", {"pares": [[a, b] for a, b, _ in pares][:10], "juntados": n_ok})
    return n_ok


# ---------------------------------------------------------------- salida anticipada (nota sobre un día de asistencia o retardo)
MAX_MOTIVO_SALIDA = 300


def apply_salida_anticipada(camp: str, who: str, agente: str, fecha: str, hora_s: Optional[str], motivo: Optional[str], horario: Optional[str] = None,
                            quitar: bool = False, info: Optional[Dict[str, Any]] = None, hoy: Optional[dt.date] = None) -> Optional[Dict[str, Any]]:
    """Registra (o quita) la nota de salida anticipada de un agente en un día. NO cambia el código del día (sigue como asistencia o retardo): se
    guarda en `agents[i].sa[fecha] = {hs, motivo, horario, por, ts}` dentro del mismo dataset. Hasta hoy; hora de salida y motivo obligatorios.
    `info` (si se da y hubo registro) se llena para el correo a gerencia; quitar la nota no avisa. ValueError si algo no es válido."""
    agente = re.sub(r"\s+", " ", str(agente or "")).strip()
    if not agente or len(agente) > 120:
        raise ValueError("Falta el agente.")
    try:
        d = dt.date.fromisoformat(fecha)
    except (TypeError, ValueError):
        raise ValueError("Fecha inválida (usa AAAA-MM-DD).")
    hoy = hoy or dt.datetime.now(ZoneInfo("America/Mexico_City")).date()
    if d > hoy:
        raise ValueError("La salida anticipada solo se registra para hoy o días pasados.")
    motivo = re.sub(r"\s+", " ", str(motivo or "")).strip()[:MAX_MOTIVO_SALIDA]
    hs = None
    if not quitar:
        if hora_s in (None, ""):
            raise ValueError("Indica la hora real de salida.")
        _hm(hora_s)
        hs = f"{int(str(hora_s).split(':')[0]):02d}:{str(hora_s).split(':')[1]}"
        if not motivo:
            raise ValueError("El motivo de la salida anticipada es obligatorio.")
    with _lock(camp):
        cur = load(camp)
        if cur is None:
            raise ValueError("Todavía no hay asistencia cargada.")
        ds = json.loads(json.dumps(cur))
        a = next((x for x in ds["agents"] if parser.norm_name(x["name"]) == parser.norm_name(agente)), None)
        if a is None:
            raise ValueError("Ese agente no está en la asistencia.")
        if quitar:
            if not (a.get("sa") or {}).pop(fecha, None):
                return cur
            if not a["sa"]:
                del a["sa"]
            _commit(camp, ds, who, "salida-anticipada-quitar", {"agente": a["name"], "fecha": fecha})
            return load(camp)
        previa = (a.get("sa") or {}).get(fecha)
        if previa and previa.get("hs") == hs and previa.get("motivo") == motivo:
            return cur
        a.setdefault("sa", {})[fecha] = {"hs": hs, "motivo": motivo, "horario": (horario or "")[:40], "por": who, "ts": _now_iso()}
        if info is not None:
            info.update({"agente": a["name"], "fecha": fecha, "hs": hs, "motivo": motivo, "horario": (horario or "")[:40]})
        _commit(camp, ds, who, "salida-anticipada", {"agente": a["name"], "fecha": fecha, "hs": hs})
        return load(camp)
