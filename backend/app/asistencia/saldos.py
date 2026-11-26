"""Saldo de vacaciones de cada empleado (parche 18.28).

El archivo de Recursos Humanos («VACACIONES_INO.xlsx», hoja INOVITZ) trae, por número de empleado, los días de vacaciones que tiene disponibles a la fecha en que se
cargó («corte»). El dash lo guarda tal cual y, desde ese corte, va descontando los días que quedan marcados como vacaciones (V o VU) en Asistencia:

    disponibles = total del archivo − días V/VU con fecha posterior al corte

  - Un día de vacaciones es un día hábil (lunes a viernes, VACACIONES_DIAS_CUENTAN="0,1,2,3,4"): los sábados y domingos de un rango no se descuentan.
  - El agente no puede solicitar más días de los que le quedan libres: disponibles menos lo que ya tiene pidiendo en solicitudes pendientes. Al autorizar se vuelve a
    revisar. Quien no aparece en el archivo no se bloquea (no hay con qué compararlo) y se avisa a Dirección al cargar.
  - Las vacaciones que el supervisor captura directo en Asistencia también descuentan; solo la solicitud del agente y su autorización se bloquean.
  - El saldo NO crece solo con los aniversarios: cuando Recursos Humanos mande el archivo actualizado, Dirección lo carga de nuevo (Headcount → «Saldos de vacaciones»).

Dónde se guarda: data/asistencia/saldos/saldos.json (candado y escritura atómica). Sin tablas ni SQL. Si ese archivo aún no existe se usa la semilla que viaja con el parche
(app/asistencia/saldos_semilla.json: el archivo del 24-nov-2026).
"""
from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import io
import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from app.asistencia import parser, store
from app.checadas import mapping

TZ = ZoneInfo("America/Mexico_City")
SEMILLA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "saldos_semilla.json")      # VACACIONES_SALDOS_SEMILLA la cambia (las pruebas la apuntan a un archivo que no existe)
DIAS_CUENTAN = tuple(int(x) for x in os.environ.get("VACACIONES_DIAS_CUENTAN", "0,1,2,3,4").split(",") if x.strip() != "")
MAX_FILAS = 2000


def _dir() -> str:
    d = os.path.join(store.data_dir(), "saldos")
    os.makedirs(d, exist_ok=True)
    return d


def _ruta() -> str:
    return os.path.join(_dir(), "saldos.json")


@contextlib.contextmanager
def _candado():
    with open(os.path.join(_dir(), "saldos.lock"), "a+") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


def hoy_local() -> dt.date:
    return dt.datetime.now(TZ).date()


def _leer(ruta: str) -> Optional[Dict[str, Any]]:
    try:
        with open(ruta, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and isinstance(d.get("emps"), dict) else None
    except (FileNotFoundError, ValueError, OSError):
        return None


def cargar() -> Optional[Dict[str, Any]]:
    """El registro vigente: el que Dirección cargó o, mientras no haya uno, la semilla del parche. None si no hay ninguno."""
    return _leer(_ruta()) or _leer(os.environ.get("VACACIONES_SALDOS_SEMILLA") or SEMILLA)


# ---------------------------------------------------------------- lectura del Excel
def _entero(v: Any) -> Optional[int]:
    if v is None or v == "":
        return None
    try:
        f = float(str(v).strip().replace(",", "."))
    except ValueError:
        return None
    return int(round(f))


def _fecha(v: Any) -> Optional[str]:
    if isinstance(v, dt.datetime):
        return v.date().isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    return None


def leer_xlsx(raw: bytes) -> Dict[str, Any]:
    """Convierte el archivo de Recursos Humanos en {emps: {num: {...}}, bajas: [...], avisos: [...]}. ValueError con un mensaje claro si no es el archivo esperado.
    Solo se leen las hojas que no se llaman «BAJAS»: quien ya no trabaja no tiene saldo que consultar."""
    try:
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception:                                                        # noqa: BLE001
        raise ValueError("No pude abrir el archivo. Debe ser el Excel (.xlsx) de vacaciones de Recursos Humanos.")
    emps: Dict[str, Dict[str, Any]] = {}
    avisos: List[str] = []
    bajas = 0
    hojas = 0
    for ws in wb.worksheets:
        filas = list(ws.iter_rows(values_only=True))
        if "baja" in parser.hdr(ws.title):
            bajas += sum(1 for r in filas if r and mapping.clean_num(r[0]).isdigit())
            continue
        col: Dict[str, int] = {}
        ini = None
        for i, r in enumerate(filas[:15]):
            hs = [parser.hdr(c) for c in (r or [])]
            if any("empleado" in h for h in hs):
                for j, h in enumerate(hs):
                    if "empleado" in h and "num" in h:
                        col["num"] = j
                    elif h.startswith("nombre"):
                        col["nombre"] = j
                    elif "ingreso" in h:
                        col["ingreso"] = j
                    elif "acumulad" in h:
                        col["anual"] = j
                    elif "disponible" in h:
                        col["total"] = j
                ini = i + 1
                break
        if ini is None or not {"num", "nombre", "total"} <= set(col):
            continue
        hojas += 1
        for r in filas[ini:]:
            if not r or len(r) <= col["total"]:
                continue
            num = mapping.clean_num(r[col["num"]])
            nombre = re.sub(r"\s+", " ", str(r[col["nombre"]] or "")).strip()
            if not num.isdigit() or not nombre:
                continue
            total = _entero(r[col["total"]])
            if total is None:
                avisos.append(f"{nombre} ({num}): sin total de días disponibles; se omitió.")
                continue
            if num in emps:
                avisos.append(f"El número {num} aparece dos veces ({emps[num]['nombre']} y {nombre}); se quedó con el primero.")
                continue
            emps[num] = {"nombre": nombre, "ingreso": _fecha(r[col["ingreso"]]) if "ingreso" in col else None,
                         "anual": (_entero(r[col["anual"]]) if "anual" in col else None) or 0, "total": max(0, total)}
    if not hojas or not emps:
        raise ValueError("No encontré la tabla de vacaciones: busco una hoja con «NÚMERO DE EMPLEADO», «NOMBRE» y «TOTAL DE DÍAS DISPONIBLES».")
    if len(emps) > MAX_FILAS:
        raise ValueError("El archivo trae demasiadas filas.")
    return {"emps": emps, "bajas_omitidas": bajas, "avisos": avisos}


def importar(raw: bytes, archivo: str, who: str, corte: Optional[dt.date] = None) -> Dict[str, Any]:
    """Guarda el archivo como el saldo vigente. `corte` (por omisión hoy) es la fecha a la que corresponde el total del archivo (columna «TOTAL DE DÍAS DISPONIBLES»): los días de vacaciones con fecha
    posterior se descuentan de ese total (parche 18.29: Dirección puede indicarla al cargar, p. ej. el día en que Recursos Humanos cerró el archivo)."""
    r = leer_xlsx(raw)
    corte = corte or hoy_local()
    d = {"corte": corte.isoformat(), "cargado": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "cargado_por": who,
         "archivo": os.path.basename(str(archivo or "vacaciones.xlsx"))[:120], "emps": r["emps"]}
    with _candado():
        store._atomic_write(_ruta(), json.dumps(d, ensure_ascii=False))
    return {"empleados": len(r["emps"]), "bajas_omitidas": r["bajas_omitidas"], "avisos": r["avisos"], "corte": d["corte"], "archivo": d["archivo"]}


# ---------------------------------------------------------------- consulta
def _clave(nombre: str) -> Tuple[str, ...]:
    from app.guardias import agentes
    return tuple(sorted(agentes._tokens(nombre)))


def habiles(desde: str, hasta: str) -> int:
    """Días de vacaciones que consume un rango: los lunes a viernes (los sábados y domingos no cuentan)."""
    a, b = dt.date.fromisoformat(desde), dt.date.fromisoformat(hasta)
    return sum(1 for k in range((b - a).days + 1) if (a + dt.timedelta(days=k)).weekday() in DIAS_CUENTAN)


def _reg(reg: Optional[Dict[str, Any]], num: str, nombre: str = "") -> Optional[Tuple[str, Dict[str, Any]]]:
    """(núm, fila) del empleado: por número; si el dash no trae su número, por nombre (sin importar el orden de apellidos)."""
    if not reg:
        return None
    emps = reg["emps"]
    n = mapping.clean_num(num)
    if n and n in emps:
        return n, emps[n]
    if nombre:
        k = _clave(nombre)
        for kn, e in emps.items():
            if _clave(e["nombre"]) == k:
                return kn, e
    return None


def usados(ds: Optional[Dict[str, Any]], num: str, nombre: str, corte: str) -> int:
    """Días de vacaciones (V o VU, hábiles) con fecha posterior al corte en la cuadrícula de Asistencia de esa persona."""
    if not ds:
        return 0
    k = _clave(nombre)
    a = next((x for x in ds.get("agents", []) if num and mapping.clean_num(x.get("num")) == mapping.clean_num(num)), None) \
        or next((x for x in ds.get("agents", []) if _clave(x.get("name")) == k), None)
    if not a:
        return 0
    n = 0
    for d, c in (a.get("days") or {}).items():
        if c in ("V", "VU") and d > corte and dt.date.fromisoformat(d).weekday() in DIAS_CUENTAN:
            n += 1
    return n


def saldo(camp: str, num: str, nombre: str = "", pendientes: Optional[int] = None, reg: Optional[Dict[str, Any]] = None, ds: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """{disponibles, libres, pendientes, total, usados, corte} de la persona, o None si no está en el archivo de Recursos Humanos.
    `disponibles` ya descuenta lo autorizado/capturado después del corte; `libres` además descuenta lo que tiene pidiendo y aún no se autoriza."""
    reg = reg or cargar()
    hit = _reg(reg, num, nombre)
    if not hit:
        return None
    n, e = hit
    if ds is None:
        ds = store.load(camp)
    u = usados(ds, n, e["nombre"], reg["corte"]) if ds else 0
    if pendientes is None:
        from app.asistencia import vacaciones
        pendientes = sum(habiles(x["desde"], x["hasta"]) for x in vacaciones.listar(camp, mapping.clean_num(num)) if x["estado"] == "pendiente")
    disp = e["total"] - u
    return {"disponibles": disp, "libres": disp - pendientes, "pendientes": pendientes, "total": e["total"], "usados": u, "corte": reg["corte"]}


def revisa_solicitud(camp: str, num: str, nombre: str, desde: str, hasta: str, excluir_id: Optional[str] = None, tercera: bool = False) -> None:
    """ValueError con un mensaje para la persona si lo que pide no le alcanza. No hace nada si no está en el archivo.
    `tercera`: el mensaje es para el supervisor que autoriza («no le alcanzan») y no para el agente que pide («solo te quedan»)."""
    reg = cargar()
    if not _reg(reg, num, nombre):
        return
    from app.asistencia import vacaciones
    pend = sum(habiles(x["desde"], x["hasta"]) for x in vacaciones.listar(camp, mapping.clean_num(num)) if x["estado"] == "pendiente" and x["id"] != excluir_id)
    s = saldo(camp, num, nombre, pendientes=pend, reg=reg)
    n = habiles(desde, hasta)
    if n == 0:
        return
    dias = lambda k: f"{k} {'día' if k == 1 else 'días'}"                    # noqa: E731
    if s["libres"] <= 0:
        if tercera:
            raise ValueError("No se puede autorizar: esta persona ya no tiene días de vacaciones disponibles" + (f" (le quedan {dias(s['disponibles'])}, comprometidos en otras solicitudes)." if s["disponibles"] > 0 else "."))
        raise ValueError("Ya no tienes días de vacaciones disponibles." + (f" Te quedan {dias(s['disponibles'])} y ya los pediste en solicitudes que esperan autorización." if s["disponibles"] > 0 else ""))
    if n > s["libres"]:
        if tercera:
            raise ValueError(f"No se puede autorizar: la solicitud pide {dias(n)} y a esta persona solo le quedan {dias(s['libres'])}. Rechaza la solicitud y pídele que haga otra por los días que sí tiene.")
        extra = f" (tienes {s['disponibles']}, de los que {s['pendientes']} ya están en solicitudes pendientes)" if s["pendientes"] else ""
        raise ValueError(f"Esa solicitud pide {dias(n)} y solo te quedan {s['libres']}{extra}. Los sábados y domingos no cuentan como vacaciones.")


def lista(camp: str, ds: Optional[Dict[str, Any]], plantilla: Dict[str, Dict[str, str]]) -> List[Dict[str, Any]]:
    """Saldos de las personas de una campaña (su plantilla o los nombres que ya salen en su Asistencia), para la tabla del supervisor."""
    reg = cargar()
    if not reg:
        return []
    nombres = {_clave(a.get("name")): a for a in (ds or {}).get("agents", [])}
    out = []
    for n, e in reg["emps"].items():
        if n not in plantilla and _clave(e["nombre"]) not in nombres:
            continue
        s = saldo(camp, n, e["nombre"], pendientes=0, reg=reg, ds=ds)
        out.append({"num": n, "nombre": e["nombre"], "disponibles": s["disponibles"], "total": e["total"]})
    return out


def todos(datasets: Dict[str, Optional[Dict[str, Any]]]) -> Dict[str, Dict[str, int]]:
    """{núm: {disponibles, total}} de todo el archivo, sumando lo descontado en la Asistencia de cualquier campaña (para Headcount, solo Dirección)."""
    reg = cargar()
    out: Dict[str, Dict[str, int]] = {}
    if not reg:
        return out
    for n, e in reg["emps"].items():
        u = sum(usados(ds, n, e["nombre"], reg["corte"]) for ds in datasets.values() if ds)
        out[n] = {"disponibles": e["total"] - u, "total": e["total"]}
    return out


def resumen() -> Dict[str, Any]:
    reg = cargar()
    if not reg:
        return {"cargado": False}
    return {"cargado": True, "corte": reg["corte"], "archivo": reg.get("archivo"), "cargado_el": reg.get("cargado"), "cargado_por": reg.get("cargado_por"), "empleados": len(reg["emps"]),
            "sin_dias": sum(1 for e in reg["emps"].values() if e["total"] <= 0)}
