"""
Equipo de Conekta con el mismo panel que las demás campañas (parche 18.11): alta, baja y lápiz para editar.

El equipo de Conekta sigue naciendo de la hoja «Agentes» de la bitácora de Excel (period_data.json) más las altas hechas desde el dashboard. Para poder
editar desde el dash sin tocar el Excel ni romper Calidad y Producción (que cruzan por nombre y por No. de empleado), lo que se cambia aquí vive en una capa
encima, con el mismo mecanismo de lotes (se ve en el Historial y se deshace):

    módulo 'cedit'   una fila por persona (clave = su No. de empleado de origen)   datos = lo editado (horario con historia y, en las altas del dashboard, también nombre, número y posición)
    módulo 'cbaja'   una fila por persona                                         datos = {fecha, motivo}

Reglas:
  · Quien viene de la hoja Agentes (origen «hoja»): aquí se edita su horario, su nombre y su No. de empleado (parche 18.12). La capa se aplica al LEER: el proceso que
    lee el Excel sigue viendo el nombre y el número de la hoja (así KPIs, tickets y calidad de Excel siguen cruzando), y lo que ve el dashboard lleva el nombre nuevo
    (`alias` guarda el nombre de la hoja para poder empatar). La posición y el ingreso de quien viene de la hoja se cambian en la hoja.
  · Quien se dio de alta desde el dash (origen «dash»): se edita todo (nombre, número, posición, ingreso y horario).
  · La capa se aplica al leer period_data.json (`cargar_json`), así que Asistencia, Auxiliares, checador y permisos ven el cambio al momento, sin esperar al
    proceso programado, y se vuelve a aplicar cuando el proceso reescribe el archivo.
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import logging
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from app.bitacora import db, store as bstore, validar as V
from app.campanas import edicion, store, validar

log = logging.getLogger("campanas.conekta")

CAMPANA = "conekta"
MOD_EDIT, MOD_BAJA = "cedit", "cbaja"
POSICIONES = ["Experts/SMB", "Tech Champs"]
_TTL = 5.0
_lock = threading.Lock()
_cache: Dict[str, Any] = {"url": None, "t": 0.0, "ed": {}, "ba": {}}


def _num(v: Any) -> str:
    return re.sub(r"\.0+$", "", str(v or "").strip())


def _ruta() -> str:
    return os.environ.get("PERIOD_DATA_PATH") or "/opt/dashboard-inovitz/backend/data/period_data.json"


def invalidar() -> None:
    with _lock:
        _cache["url"], _cache["t"] = None, 0.0


def _leer() -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """({emp: edición}, {emp: baja}) vigentes, con un caché de pocos segundos (Auxiliares y las checadas leen esto a cada rato). Sin base: vacío."""
    if not db.activo():
        return {}, {}
    url = db.url()
    with _lock:
        if _cache["url"] == url and time.time() - _cache["t"] < _TTL:
            return _cache["ed"], _cache["ba"]
    try:
        ed = {k: dict(v["datos"], lote=v["lote_id"]) for k, v in bstore.vigentes_por_clave(MOD_EDIT, CAMPANA).items()}
        ba = {k: dict(v["datos"], lote=v["lote_id"]) for k, v in bstore.vigentes_por_clave(MOD_BAJA, CAMPANA).items()}
    except Exception:                                                        # noqa: BLE001
        log.warning("No se pudo leer la capa de edición de Conekta.", exc_info=True)
        return {}, {}
    rein: Dict[str, Dict[str, Any]] = {}
    try:                                                                     # parche 18.15: una alta capturada DESPUÉS de la baja (o de una edición) es un reingreso: lo último que se capturó manda
        altas = bstore.vigentes_por_clave("altas", CAMPANA)
        for k, b in list(ba.items()):
            al = altas.get(k)
            if al and int(al["lote_id"]) > int(b.get("lote") or 0):
                rein[k] = dict(al["datos"], lote=al["lote_id"])
                del ba[k]
        for k, e in list(ed.items()):
            al = altas.get(k)
            if al and int(al["lote_id"]) > int(e.get("lote") or 0):
                del ed[k]
    except Exception:                                                        # noqa: BLE001
        log.warning("No se pudieron cruzar las altas con las bajas de Conekta.", exc_info=True)
    with _lock:
        _cache.update(url=url, t=time.time(), ed=ed, ba=ba, re=rein)
    return ed, ba


def reingresos() -> Dict[str, Dict[str, Any]]:
    """{No. de empleado: alta nueva} de quienes se dieron de baja en Equipo y se volvieron a dar de alta (la alta es posterior a la baja)."""
    _leer()
    return dict(_cache.get("re") or {})


def bajas_vigentes(hoy: Optional[dt.date] = None) -> set:
    """No. de empleado de quienes hoy están dados de baja desde Equipo (se pueden volver a dar de alta con el mismo número)."""
    return {k for k, b in bajas().items() if _baja_rige(b, hoy)}


def ediciones() -> Dict[str, Dict[str, Any]]:
    return _leer()[0]


def bajas() -> Dict[str, Dict[str, Any]]:
    return _leer()[1]


def _baja_rige(b: Optional[Dict[str, Any]], hoy: Optional[dt.date] = None) -> bool:
    return bool(b) and str(b.get("fecha") or "0000") <= (hoy or dt.date.today()).isoformat()


# ------------------------------------------------------------------ hh → como lo lee el navegador
def hist_navegador(hh: Optional[List[Dict[str, Any]]]) -> Optional[List[Dict[str, Any]]]:
    if not hh:
        return None
    return [{"desde": x.get("desde") or "", "entrada": x.get("ent"), "salida": x.get("sal"), "comida_ini": x.get("ci"), "comida_fin": x.get("cf")} for x in hh]


# ------------------------------------------------------------------ las altas del dashboard con la capa encima
def _fusiona_alta(a: Dict[str, Any], ed: Dict[str, Any]) -> Dict[str, Any]:
    b = dict(a)
    for k in ("pat", "mat", "nom", "ing", "ent", "sal", "ci", "cf", "hh"):
        if k in ed:
            b[k] = ed[k]
    if ed.get("pos"):
        b["pos"] = ed["pos"] if isinstance(ed["pos"], str) else (ed["pos"][0] if ed["pos"] else b.get("pos"))
    if ed.get("emp"):
        b["emp"] = str(ed["emp"])
    b["cn"], b["dn"] = V.nombre_catalogo(b), V.nombre_dashboard(b)
    return b


def aplicar_altas(altas: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """{clave: alta} de overlay.capa() con las ediciones y las bajas encima. La clave pasa a ser el No. de empleado vigente."""
    ed, ba = _leer()
    if not ed and not ba:
        return altas
    out: Dict[str, Dict[str, Any]] = {}
    hoy = dt.date.today()
    for k, a in altas.items():
        if _baja_rige(ba.get(k), hoy):
            continue
        b = _fusiona_alta(a, ed[k]) if k in ed else a
        out[str(b["emp"])] = b
    return out


# ------------------------------------------------------------------ period_data.json con la capa encima
def aplicar_periodo(data: Dict[str, Any]) -> Dict[str, Any]:
    """Aplica ediciones y bajas a los horarios y números de period_data (y, en las altas del dashboard, a su nombre en Calidad y Producción)."""
    ed, ba = _leer()
    rein = reingresos()
    if not ed and not ba and not rein or not isinstance(data, dict):
        return data
    hoy = dt.date.today()
    por_num: Dict[str, Tuple[str, Dict[str, Any]]] = {}
    for k, e in ed.items():
        por_num[k] = (k, e)
        if e.get("emp"):
            por_num[_num(e["emp"])] = (k, e)
    baja_num: Dict[str, Dict[str, Any]] = {}
    for k, b in ba.items():
        if _baja_rige(b, hoy):
            baja_num[k] = b
            if k in ed and ed[k].get("emp"):
                baja_num[_num(ed[k]["emp"])] = b
    out = dict(data)
    H = []
    for h in out.get("agentes_horarios") or []:
        n = _num(h.get("num"))
        if n in baja_num:
            continue
        h = dict(h)
        if n in rein:                                                        # reingreso: lo que se capturó de nuevo manda sobre lo que traiga la hoja
            r_ = rein[n]
            h.update(nombre=V.nombre_catalogo(r_), entrada=r_.get("ent"), salida=r_.get("sal"), comida_ini=r_.get("ci"), comida_fin=r_.get("cf"))
            if r_.get("ing"):
                h["ingreso"] = r_["ing"]
        if n in por_num:
            _, e = por_num[n]
            for dst, src in (("entrada", "ent"), ("salida", "sal"), ("comida_ini", "ci"), ("comida_fin", "cf")):
                if src in e:
                    h[dst] = e[src]
            hist = hist_navegador(e.get("hh"))
            if hist:
                h["hist"] = hist
            if _se_renombra(e):
                h["nombre"], h["num"] = V.nombre_catalogo(e), str(e.get("emp") or n)
        H.append(h)
    if "agentes_horarios" in out:
        out["agentes_horarios"] = H
    N = []
    for a in out.get("agentes_numeros") or []:
        n = _num(a.get("num"))
        a = dict(a)
        if n in rein:
            a["activo"] = True
            a["nombre"] = V.nombre_catalogo(rein[n])
        if n in baja_num:
            a["activo"] = False
        if n in por_num and _se_renombra(por_num[n][1]):
            e = por_num[n][1]
            a["nombre"], a["num"] = V.nombre_catalogo(e), str(e.get("emp") or n)
        N.append(a)
    if "agentes_numeros" in out:
        out["agentes_numeros"] = N
    # Calidad y Producción: solo quienes se dieron de alta desde el dash cambian de nombre / número; las bajas marcan baja_desde en Producción
    dash = {k: e for k, e in ed.items() if _se_renombra(e)}
    if dash or baja_num:
        periods = {}
        for pk, P in (out.get("periods") or {}).items():
            P = dict(P)
            C = P.get("calidad")
            if isinstance(C, dict) and isinstance(C.get("ranking"), list) and dash:
                C = dict(C); C["ranking"] = [_renombra(r, dash, "nombre") for r in C["ranking"]]; P["calidad"] = C
            Q = P.get("produccion")
            if isinstance(Q, dict) and isinstance(Q.get("agentes"), list):
                Q = dict(Q)
                Q["agentes"] = [_baja_prod(_renombra(r, dash, "nombre"), baja_num) for r in Q["agentes"]]
                P["produccion"] = Q
            periods[pk] = P
        out["periods"] = periods
    return out


def _se_renombra(e: Dict[str, Any]) -> bool:
    """¿Esta edición cambia el nombre o el número que ve el dashboard? (alta del dash, o persona de la hoja con nombre/número corregidos)"""
    return e.get("origen") == "dash" or bool(e.get("alias"))


def _renombra(r: Dict[str, Any], dash: Dict[str, Dict[str, Any]], campo: str) -> Dict[str, Any]:
    n = _num(r.get("num"))
    tk = V.tokens(r.get(campo)) if r.get(campo) else None
    for k, e in dash.items():
        if (n and n in (k, _num(e.get("emp")))) or (e.get("alias") and tk and tk == V.tokens(e["alias"])):
            r = dict(r)
            r[campo], r["num"] = _nombre_vista(e), str(e.get("emp") or n)
            break
    return r


def _baja_prod(r: Dict[str, Any], baja_num: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    b = baja_num.get(_num(r.get("num")))
    if b and not r.get("baja_desde"):
        r = dict(r)
        r["baja_desde"] = b.get("fecha")
    return r


def cargar_json(path: Optional[str] = None) -> Dict[str, Any]:
    """period_data.json con la capa de Conekta encima. Lanza lo mismo que `json.load` si el archivo no existe o no se puede leer."""
    with open(path or _ruta(), "r", encoding="utf-8") as f:
        data = json.load(f)
    try:
        return aplicar_periodo(data)
    except Exception:                                                        # noqa: BLE001  (la capa nunca debe tumbar la lectura)
        log.warning("No se pudo aplicar la capa de Conekta a period_data.", exc_info=True)
        return data


# ------------------------------------------------------------------ el equipo, como lo pinta el panel
def _crudo() -> Dict[str, Any]:
    try:
        with open(_ruta(), "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError, OSError):
        return {}


def _elegible(nombre: Any) -> bool:
    try:
        from app.guardias import agentes
        return agentes.es_elegible(nombre)
    except Exception:                                                        # noqa: BLE001
        return True


def personal() -> List[Dict[str, Any]]:
    """Todo el equipo operativo de Conekta (hoja Agentes + altas del dashboard), con bajas, en la misma forma que el de una campaña dada de alta aquí."""
    from app.bitacora import overlay
    data = _crudo()
    ed, ba = _leer()
    hoy = dt.date.today()
    gente: Dict[str, Dict[str, Any]] = {}
    tipos = _tipos(data)
    for a in data.get("agentes_numeros") or []:
        n = _num(a.get("num"))
        if n and n not in gente and _elegible(a.get("nombre")):
            nom = str(a.get("nombre") or "").strip()
            gente[n] = {"emp": n, "emp0": n, "dn": nom, "cn": nom, "rol": "agente", "pos": [tipos[n]] if n in tipos else [], "ing": "", "origen": "hoja", "activo": bool(a.get("activo", True))}
            gente[n].update(_partes(nom))
    for h in data.get("agentes_horarios") or []:
        n = _num(h.get("num"))
        g = gente.get(n)
        if g is None and n and _elegible(h.get("nombre")):
            nom = str(h.get("nombre") or "").strip()
            g = gente[n] = {"emp": n, "emp0": n, "dn": nom, "cn": nom, "rol": "agente", "pos": [tipos[n]] if n in tipos else [], "ing": "", "origen": "hoja", "activo": True}
            g.update(_partes(nom))
        if g is not None:
            g.update(ent=h.get("entrada"), sal=h.get("salida"), ci=h.get("comida_ini"), cf=h.get("comida_fin"))
            if h.get("ingreso"):
                g["ing"] = h["ingreso"]
    altas = {}
    try:
        altas = overlay.capa().get("altas", {}) if db.activo() else {}
    except Exception:                                                        # noqa: BLE001
        pass
    crudas = {}
    try:
        crudas = {k: v["datos"] for k, v in bstore.vigentes_por_clave("altas", CAMPANA).items()} if db.activo() else {}
    except Exception:                                                        # noqa: BLE001
        pass
    for k, a in crudas.items():                                              # el catálogo ya puede traerla con el número viejo: manda la del dashboard
        for viejo in [x for x, g in gente.items() if x == k or x == _num(ed.get(k, {}).get("emp"))]:
            gente.pop(viejo, None)
        b = _fusiona_alta(a, ed[k]) if k in ed else a
        gente[str(b["emp"])] = {"emp": str(b["emp"]), "emp0": k, "pat": b.get("pat"), "mat": b.get("mat"), "nom": b.get("nom"), "dn": b["dn"], "cn": b["cn"], "rol": "agente",
                                "pos": [b["pos"]] if b.get("pos") else [], "ing": b.get("ing") or "", "ent": b.get("ent"), "sal": b.get("sal"), "ci": b.get("ci"), "cf": b.get("cf"),
                                "origen": "dash", "lote_alta": (bstore.vigentes_por_clave("altas", CAMPANA).get(k) or {}).get("lote_id"), "activo": True}
        if b.get("hh"):
            gente[str(b["emp"])]["hh"] = b["hh"]
    for k, e in ed.items():                                                  # horario, nombre y número de quienes vienen de la hoja
        g = gente.get(k)
        if g is not None and g["origen"] == "hoja":
            for c in edicion.HORARIO:
                if c in e:
                    g[c] = e[c]
            if e.get("hh"):
                g["hh"] = e["hh"]
            if e.get("alias"):                                               # nombre / número corregidos desde el dash: la hoja sigue con los suyos
                g["alias"], g["alias_emp"] = e["alias"], k
                for c in ("pat", "mat", "nom"):
                    g[c] = e.get(c) or ""
                g["dn"], g["cn"] = V.nombre_catalogo(e), V.nombre_catalogo(e)
                nuevo = _num(e.get("emp")) or k
                if nuevo != k:
                    gente.pop(k, None)
                    g["emp"] = nuevo
                    gente[nuevo] = g
    out = []
    for n, g in gente.items():
        b = ba.get(g["emp0"])
        if b:
            g["baja"] = {"fecha": b.get("fecha"), "motivo": b.get("motivo"), "lote": b.get("lote")}
            if not _baja_rige(b, hoy):
                g["baja"] = dict(g["baja"], futura=True)
        elif not g.pop("activo", True):
            g["baja"] = {"fecha": "", "motivo": "Baja en la hoja Agentes de la bitácora", "hoja": True}
        g.pop("activo", None)
        if g.get("origen") == "hoja" and not g.get("ent") and "baja" not in g:
            pass
        out.append(g)
    return sorted(out, key=lambda p: str(p.get("dn") or "").lower())


def _tipos(data: Dict[str, Any]) -> Dict[str, str]:
    """{No. de empleado: Experts/SMB | Tech Champs} de quienes ya aparecen en Producción (el tipo vive en la hoja Agentes y de ahí llega a esas filas)."""
    out: Dict[str, str] = {}
    for P in (data.get("periods") or {}).values():
        for r in ((P or {}).get("produccion") or {}).get("agentes") or []:
            n = _num(r.get("num"))
            if n and r.get("tipo") in POSICIONES:
                out[n] = r["tipo"]
    return out


def _partes(nombre: str) -> Dict[str, str]:
    """Separa un nombre de la hoja Agentes (apellido paterno, materno y nombres, como quedó la bitácora el 4-nov-2026) para llenar el lápiz: «Contreras Bazán Rodrigo Israel» →
    pat Contreras, mat Bazán, nom Rodrigo Israel. Es una sugerencia (un apellido compuesto como «Santa Rosa» sale mal y se corrige en el lápiz); no cambia a nadie mientras no se edite el nombre."""
    t = str(nombre or "").split()
    if len(t) >= 3:
        return {"pat": t[0], "mat": t[1], "nom": " ".join(t[2:])}
    if len(t) == 2:
        return {"pat": t[0], "mat": "", "nom": t[1]}
    return {"pat": "", "mat": "", "nom": " ".join(t)}


def _nombre_vista(e: Dict[str, Any]) -> str:
    """Cómo se llama la persona en el dashboard después de editarla: las altas del dash, como siempre (nombres primero); quien viene de la hoja, como el resto de la hoja (apellidos primero)."""
    return V.nombre_dashboard(e) if e.get("origen") == "dash" else V.nombre_catalogo(e)


def persona(emp: str) -> Optional[Dict[str, Any]]:
    emp = _num(emp)
    return next((p for p in personal() if p["emp"] == emp), None)


# ------------------------------------------------------------------ escritura
def _mes() -> str:
    return dt.date.today().isoformat()[:7]


def _recalcular() -> Optional[str]:
    try:
        from app.bitacora import recalculo
        recalculo.recalcular()
        return None
    except Exception:                                                        # noqa: BLE001
        log.warning("No se pudo recalcular period_data tras el cambio en Conekta.", exc_info=True)
        return "El cambio se guardó y ya se ve en Equipo, Asistencia y Auxiliares. Calidad y Producción lo tomarán en la próxima actualización."


def contexto(p: Dict[str, Any]) -> validar.Contexto:
    emp = str(p["emp"])
    conekta = {x["emp"]: x["dn"] for x in personal() if x["emp"] != emp}
    otros = {n: v for n, v in store.entradas().items() if v}
    return validar.Contexto(dt.date.today(), conekta, otros, {}, campana={"posiciones": POSICIONES, "multi": False}, correos={})


def editar(p: Dict[str, Any], cambios: Dict[str, Any], nuevo_emp: str, desde: str, autor: str, autor_nombre: str) -> Dict[str, Any]:
    """Valida y guarda una edición. Devuelve {ok, lote, persona, avisos, cambio, aviso} o {er: [...]} si no procede."""
    hoy = dt.date.today()
    if p["origen"] == "hoja":
        if any(cambios.get(k) not in (None, "") for k in ("ing",)) or (cambios.get("pos") is not None and list(cambios["pos"]) != list(p.get("pos") or [])):
            return {"er": ["La posición y el ingreso de quien viene de la hoja Agentes se cambian en la bitácora (de ahí salen Calidad y Producción). Aquí puedes cambiar su nombre, su No. de empleado y su horario."]}
        cambios = {k: v for k, v in cambios.items() if k not in ("pos", "ing", "mail", "puesto")}
        base = dict(p, rol="agente", puesto="", pos=list(p.get("pos") or []) or [POSICIONES[0]], ing=p.get("ing") or "2020-01-01")
    else:
        base = dict(p, pos=p.get("pos") or [], rol="agente", puesto="")
    r = edicion.preparar(base, cambios, nuevo_emp if nuevo_emp != p["emp"] else "", desde, contexto(p), hoy)
    if r["er"] or r["datos"] is None:
        return {"er": r["er"] or ["No se pudo validar la edición."]}
    d = r["datos"]
    cambio, avisos = r["cambio"], r["av"]
    if p["origen"] == "hoja":                                                # la posición y el ingreso que se inventaron para validar no cuentan como cambio
        cambio = [c for c in cambio if c not in ("ing", "pos")]
        if not any(c in cambio for c in ("nom", "pat", "mat")):              # «dn» difiere solo porque la hoja escribe apellidos primero
            cambio = [c for c in cambio if c != "dn"]
    if not cambio:
        hor = f" Su horario actual es {d.get('ent')} a {d.get('sal')}." if d.get("ent") and d.get("sal") else ""
        return {"er": ["No cambiaste nada." + hor]}
    if p["origen"] == "hoja":
        datos = {"origen": "hoja", "ent": d["ent"], "sal": d["sal"], "ci": d["ci"], "cf": d["cf"]}
        if d.get("hh"):
            datos["hh"] = d["hh"]
        renombra = bool(p.get("alias")) or any(c in cambio for c in ("nom", "pat", "mat", "dn", "emp"))
        if renombra:                                                         # el nombre y el número se repiten en cada edición: gana la más reciente de la persona
            datos.update(alias=p.get("alias") or p["dn"], emp=str(d["emp"]), pat=d["pat"], mat=d["mat"], nom=d["nom"])
    else:
        datos = {"origen": "dash", "emp": str(d["emp"]), "pat": d["pat"], "mat": d["mat"], "nom": d["nom"], "pos": (d.get("pos") or [POSICIONES[0]])[0], "ing": d["ing"],
                 "ent": d["ent"], "sal": d["sal"], "ci": d["ci"], "cf": d["cf"]}
        if d.get("hh"):
            datos["hh"] = d["hh"]
    lid = bstore.crear_lote(MOD_EDIT, "edición", _mes(), autor, autor_nombre, [{"clave": p["emp0"], "datos": datos}],
                            {"cargadas": 1, "omitidas": 0, "errores": 0}, detalle=edicion.detalle(p, cambio), campana=CAMPANA)
    invalidar()
    return {"ok": True, "lote": lid, "persona": datos, "avisos": avisos, "cambio": cambio, "aviso": _recalcular()}


def horario_de_datos(d: Dict[str, Any]) -> Dict[str, Any]:
    return {k: (d.get(k) or None) for k in edicion.HORARIO}


def dar_baja(p: Dict[str, Any], fecha: str, motivo: str, autor: str, autor_nombre: str) -> Dict[str, Any]:
    hoy = dt.date.today()
    er, datos = validar.validar_baja(dict(p, rol="agente"), {"fecha": fecha, "motivo": motivo, "alcance": "empresa"}, hoy, {"agente": 1, "supervisor": 1})
    if er:
        return {"er": er}
    lid = bstore.crear_lote(MOD_BAJA, "baja", _mes(), autor, autor_nombre, [{"clave": p["emp0"], "datos": {"fecha": datos["fecha"], "motivo": datos["motivo"], "emp": p["emp"]}}],
                            {"cargadas": 1, "omitidas": 0, "errores": 0}, detalle=f"Baja de {p.get('dn')} ({datos['motivo']})", campana=CAMPANA)
    invalidar()
    return {"ok": True, "lote": lid, "baja": datos, "aviso": _recalcular()}


def reactivar(p: Dict[str, Any], quien: str) -> int:
    b = (p.get("baja") or {})
    if not b.get("lote"):
        return 0
    ok = bstore.revertir(int(b["lote"]), quien, nota="Reactivada desde Equipo")
    invalidar()
    if ok:
        _recalcular()
    return 1 if ok else 0


# ------------------------------------------------------------------ líderes de Conekta (parche 18.16): baja y reactivación desde «Liderazgo y administración»
def dar_baja_lider(emp: str, nombre: str, datos: Dict[str, Any], autor: str, autor_nombre: str) -> Dict[str, Any]:
    """Baja de un Team Leader o Supervisor de Conekta (quien viene de la hoja Agentes y no está en el panel de agentes). Mismo mecanismo que la baja de un agente: una fila
    de la capa 'cbaja' con su No. de empleado; se aplica al leer la hoja (deja de aparecer en Liderazgo, Asistencia y Auxiliares) y se deshace desde el Historial."""
    emp = _num(emp)
    lid = bstore.crear_lote(MOD_BAJA, "baja", _mes(), autor, autor_nombre, [{"clave": emp, "datos": {"fecha": datos["fecha"], "motivo": datos["motivo"], "emp": emp}}],
                            {"cargadas": 1, "omitidas": 0, "errores": 0}, detalle=f"Baja de {nombre} ({datos['motivo']})", campana=CAMPANA)
    invalidar()
    return {"lote": lid, "aviso": _recalcular()}


def reactivar_lider(emp: str, quien: str) -> int:
    b = bajas().get(_num(emp)) or {}
    if not b.get("lote"):
        return 0
    ok = bstore.revertir(int(b["lote"]), quien, nota="Reactivada desde Liderazgo y administración")
    invalidar()
    if ok:
        _recalcular()
    return 1 if ok else 0
