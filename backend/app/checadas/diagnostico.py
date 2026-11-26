"""
Diagnóstico de conexión con el biométrico (parche 18.12): ¿por qué la asistencia de alguien no llega al dashboard?

El dashboard solo guarda la asistencia de quien trae, en su Equipo, el MISMO No. de empleado que tiene en el sistema de asistencia (el biométrico). Si el número
del Equipo es otro (un dígito distinto, un cero a la izquierda, el número de otra persona) la persona checa y el biométrico la fotografía, pero su asistencia se
descarta porque «no es de la campaña». Esta revisión lo detecta: para cada persona de la campaña SIN asistencia en el caché, pregunta al sistema de asistencia
(solo lectura, últimos días) y responde una de estas cosas:

    conectada      ya hay checadas o días suyos en el dashboard
    sin_registros  el sistema de asistencia conoce su No. pero no hay registros en la ventana (no ha checado, o RH no le asignó horario)
    otro_numero    el sistema de asistencia tiene a una persona con su nombre pero con OTRO No. → candidatos (se corrige el número en Equipo o en el biométrico)
    desconocida    ni el número ni el nombre aparecen en la ventana consultada

Solo Dirección la usa. Por privacidad devuelve únicamente candidatos cuyo nombre se parece al de alguien de la campaña sin conexión (no la lista de la empresa).
"""
from __future__ import annotations

import datetime as dt
import os
import threading
import time
from typing import Any, Dict, List, Optional

from app.checadas import client as api
from app.checadas import mapping, store
from app.guardias.agentes import _tokens

VENTANA_DIAS = 21
MEMO_SEG = 60
_memo: Dict[str, Any] = {}
_lock = threading.Lock()


def _parecidos(nombre: str, otro: str) -> bool:
    """Mismo nombre sin importar el orden ni los acentos: las palabras del más corto (mínimo dos) están en el otro, o comparten tres o más."""
    a, b = set(_tokens(nombre)), set(_tokens(otro))
    if not a or not b:
        return False
    corto, largo = (a, b) if len(a) <= len(b) else (b, a)
    return (len(corto) >= 2 and corto <= largo) or len(a & b) >= 3


def _conectada(cache: Dict[str, Any], num: str) -> Optional[str]:
    """Última fecha con datos suyos en el caché (o «hoy»), o None si no hay nada."""
    dias = (cache.get("days") or {}).get(num) or {}
    ult = max(dias) if dias else None
    if (((cache.get("hoy") or {}).get("p")) or {}).get(num):
        ult = max(ult or "", (cache.get("hoy") or {}).get("fecha") or "") or ult
    for f, reg in (cache.get("finde") or {}).items():
        if num in ((reg or {}).get("p") or {}):
            ult = max(ult or "", f)
    return ult


def _api_personas(cli: Any, hoy: dt.date, empresa: Optional[str]) -> Dict[str, str]:
    """{num: nombre} de todo lo que trae el sistema de asistencia en la ventana (solo vive en memoria, nunca se guarda)."""
    out: Dict[str, str] = {}
    for a, b in api.chunks(hoy - dt.timedelta(days=VENTANA_DIAS), hoy):
        for raw in (cli.asistencia(a, b, empresa) or {}).get("dias") or []:
            r = mapping.norm_dia(raw)
            if r:
                out[r[0]] = r[2] or out.get(r[0], "")
    return out


def revisar(camp: str, cli: Any = None, hoy: Optional[dt.date] = None, empresa: Optional[str] = None, forzar: bool = False) -> Dict[str, Any]:
    """Revisa la campaña. `cli` es el cliente de la API (por omisión el real). Se recuerda 60 s para no repetir consultas si varias personas abren la pantalla."""
    with _lock:
        m = _memo.get(camp)
        if m and not forzar and time.time() - m["t"] < MEMO_SEG:
            return m["r"]
    hoy = hoy or dt.date.today()
    empresa = empresa or os.environ.get("ASISTENCIA_API_EMPRESA") or None                   # la misma que usa la sincronización
    nums = mapping.nums_de(camp)
    cache = store.load_cache(camp) or {}
    pend = {n: nm for n, nm in nums.items() if not _conectada(cache, n)}
    res: Dict[str, Any] = {"campana": camp, "revisadas": len(nums), "conectadas": len(nums) - len(pend), "sin_conexion": [], "ventana_dias": VENTANA_DIAS,
                           "generado": dt.datetime.now().isoformat(timespec="seconds")}
    if not pend:
        return _guarda(camp, res)
    if cli is None:
        if not api.token():
            res["error"] = "Falta configurar ASISTENCIA_API_TOKEN en el servidor."
            return res
        cli = api.Client()
    try:
        gente = _api_personas(cli, hoy, empresa)
    except api.ApiError as e:
        res["error"] = "No se pudo consultar el sistema de asistencia: " + str(e)
        return res
    for num, nombre in sorted(pend.items(), key=lambda x: x[1]):
        cand = [{"num": n, "nombre": nm} for n, nm in gente.items() if n != num and nm and _parecidos(nombre, nm)]
        if num in gente and _parecidos(nombre, gente[num]):
            estado, nota = "sin_registros", "El sistema de asistencia conoce este número con este nombre, pero no hay registros suyos en los últimos %d días." % VENTANA_DIAS
        elif num in gente:
            estado = "otro_numero" if cand else "numero_de_otra_persona"
            nota = ("Ese número en el sistema de asistencia es de «%s», no de esta persona." % gente[num]) + (" Hay alguien con su nombre con otro número." if cand else "")
        elif cand:
            estado, nota = "otro_numero", "El sistema de asistencia tiene a alguien con su nombre pero con otro No. de empleado."
        else:
            estado, nota = "desconocida", "Ni el número ni el nombre aparecen en el sistema de asistencia en los últimos %d días." % VENTANA_DIAS
        res["sin_conexion"].append({"num": num, "nombre": nombre, "estado": estado, "nota": nota, "candidatos": cand[:3]})
    return _guarda(camp, res)


def _guarda(camp: str, res: Dict[str, Any]) -> Dict[str, Any]:
    with _lock:
        _memo[camp] = {"t": time.time(), "r": res}
    return res
