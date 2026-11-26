"""
Campañas como dato (parche 18.5).

Conekta es la campaña de siempre: su personal viene de la bitácora de Excel y de las altas del dashboard. Las campañas que se crean desde el
dashboard (Getnet, Global Payments, Ingersoll Rand… las que den de alta Jeremy o Ramsés) se guardan en la base `bitacora` con el mismo mecanismo de
lotes que las cargas, así que se pueden revisar en el Historial y deshacer:

    módulo 'campana'   una fila por campaña        clave = slug     datos = definición (nombre, tipo, plantilla contratada…)
    módulo 'personal'  una fila por persona        clave = No. emp  datos = la persona (nombre, rol, posición, correo, horario…)  (campana = slug)
    módulo 'baja'      una fila por baja           clave = No. emp  datos = {fecha, motivo, alcance}                           (campana = slug)  deshacer = reactivar

Todo es opcional: sin BITACORA_DB_URL no hay campañas nuevas y el sistema se comporta exactamente como antes (solo Conekta).
"""
from __future__ import annotations

import datetime as dt
import os
import re
import threading
import time
import unicodedata
from typing import Any, Dict, List, Optional

from sqlalchemy import and_, insert, select, update
from sqlalchemy import func

from app.bitacora import db
from app.bitacora.models import dash_fila, dash_lote

BASE = "conekta"
RESERVADOS = {"conekta", "all", "todo", "inovitz", "general", "api", "nueva", "lider", "lideres", "liderazgo"}
LIDER = "lider"          # la vista «Liderazgo y administración» se comporta como una campaña más para Asistencia y Checadas
ROLES = ("agente", "team_leader", "supervisor")
ROL_TEXTO = {"agente": "Agente", "team_leader": "Team Leader", "supervisor": "Supervisor", "administrativo": "Administrativo"}
TIPOS = ("CC", "GESTDOC", "LEADGEN", "OTRO")
MODULOS = ("campana", "personal", "baja", "permiso")

_ADMINS_POR_OMISION = "jeremy.resendiz@grupocsi.com,ramses.sanchez@grupocsi.com"


def creadores() -> set:
    """Quién puede crear campañas y cargar su personal: Jeremy y Ramsés (CAMPANAS_ADMINS lo cambia, separado por comas)."""
    raw = os.environ.get("CAMPANAS_ADMINS") or _ADMINS_POR_OMISION
    return {c.strip().lower() for c in raw.split(",") if c.strip()}


def puede_crear(correo: Any) -> bool:
    return str(correo or "").strip().lower() in creadores()


def campana_base() -> str:
    return os.environ.get("GUARDIA_CAMPANA", BASE)


def slug_de(nombre: str) -> str:
    t = "".join(ch for ch in unicodedata.normalize("NFD", str(nombre or "")) if not unicodedata.combining(ch)).lower()
    return re.sub(r"[^a-z0-9]+", "", t)[:30]


def activo() -> bool:
    return db.activo()


# ------------------------------------------------------------------ lectura (con un caché de pocos segundos: Auxiliares la consulta en cada pantalla)
_TTL = 5.0
_lock = threading.Lock()
_cache: Dict[str, Any] = {"clave": None, "t": 0.0, "def": {}, "pers": {}, "baj": {}, "perm": {}}


def invalidar() -> None:
    with _lock:
        _cache["clave"], _cache["t"] = None, 0.0


def _consulta(modulo: str) -> List[Dict[str, Any]]:
    with db.tx() as c:
        rs = c.execute(
            select(dash_lote.c.campana, dash_fila.c.clave, dash_fila.c.datos, dash_fila.c.lote_id)
            .select_from(dash_fila.join(dash_lote, dash_lote.c.id == dash_fila.c.lote_id))
            .where(and_(dash_lote.c.estado == "aplicado", dash_fila.c.modulo == modulo))
            .order_by(dash_fila.c.lote_id, dash_fila.c.id)).mappings().all()
    return [{"campana": r["campana"], "clave": r["clave"], "datos": r["datos"], "lote_id": r["lote_id"]} for r in rs]


def _cargar() -> None:
    clave = db.url()
    with _lock:
        if _cache["clave"] == clave and time.time() - _cache["t"] < _TTL:
            return
    defs: Dict[str, Dict[str, Any]] = {}
    for f in _consulta("campana"):                                           # la carga más reciente de la misma campaña gana
        defs[f["clave"]] = dict(f["datos"], slug=f["clave"], lote=f["lote_id"])
    pers: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for f in _consulta("personal"):
        if f["campana"] in defs or f["campana"] == LIDER:                    # personal de una campaña deshecha no cuenta (el de «Liderazgo y administración» no es de una campaña: se guarda con campana='lider')
            if f["datos"].get("movida_a"):                                   # edición que cambió el No. de empleado: el número anterior deja de existir (la persona sigue con el nuevo)
                pers.get(f["campana"], {}).pop(f["clave"], None)
                continue
            pers.setdefault(f["campana"], {})[f["clave"]] = dict(f["datos"], lote=f["lote_id"])
    baj: Dict[tuple, Dict[str, Any]] = {}
    for f in _consulta("baja"):                                              # la baja más reciente aplicada (no revertida) de esa persona en esa campaña gana
        if f["campana"] in defs or f["campana"] == LIDER:
            baj[(f["campana"], f["clave"])] = dict(f["datos"], lote=f["lote_id"])
    perm: Dict[tuple, Dict[str, Any]] = {}
    for f in _consulta("permiso"):                                           # permisos que da Dirección (parche 18.12): el más reciente de esa persona en esa campaña gana
        if f["campana"] in defs or f["campana"] == campana_base():
            perm[(f["campana"], f["clave"])] = dict(f["datos"], lote=f["lote_id"])
    with _lock:
        _cache.update(clave=clave, t=time.time(), **{"def": defs, "pers": pers, "baj": baj, "perm": perm})


def definidas() -> Dict[str, Dict[str, Any]]:
    """{slug: definición} de las campañas creadas desde el dashboard (sin Conekta). Vacío sin base o con error."""
    if not activo():
        return {}
    try:
        _cargar()
        return dict(_cache["def"])
    except Exception:                                                        # noqa: BLE001
        import logging
        logging.getLogger("campanas").warning("No se pudieron leer las campañas.", exc_info=True)
        return {}


def existe(slug: str) -> bool:
    return slug == campana_base() or slug in definidas()


def slugs_con_auxiliares() -> List[str]:
    """Las campañas que tienen plantilla propia para Auxiliares y Asistencia: la de siempre y las dadas de alta aquí."""
    return [campana_base()] + sorted(definidas())


def hoy() -> dt.date:
    return dt.date.today()


def _baja_efectiva(slug: str, emp: str, dia: Optional[dt.date] = None) -> Optional[Dict[str, Any]]:
    """La baja que ya rige para esa persona en esa campaña (la de la campaña o la de la empresa, con fecha de hoy o anterior), o None."""
    dia = dia or hoy()
    baj = _cache.get("baj") or {}
    cand = []
    b = baj.get((slug, emp))
    if b:
        cand.append(b)
    for (s2, e2), x in baj.items():
        if e2 == emp and s2 != slug and x.get("alcance") == "empresa":
            cand.append(x)
    cand = [x for x in cand if str(x.get("fecha") or "9999") <= dia.isoformat()]
    return max(cand, key=lambda x: (str(x.get("fecha")), x.get("lote") or 0)) if cand else None


def personal(slug: str, con_bajas: bool = False) -> List[Dict[str, Any]]:
    """Personal vigente de una campaña dada de alta aquí, ordenado: supervisores, team leaders, agentes (por nombre). Con con_bajas=True también
    quienes ya tienen baja (con su campo «baja»); sin ellas, quien tiene baja deja de aparecer en todo (plantilla, Auxiliares, checador, Asistencia)."""
    if not activo() or (slug not in definidas() and slug != LIDER):
        return []
    try:
        _cargar()
        orden = {"supervisor": 0, "team_leader": 1, "agente": 2}
        out = []
        for emp, p in _cache["pers"].get(slug, {}).items():
            b = _baja_efectiva(slug, str(emp))
            if b and not con_bajas:
                continue
            out.append(dict(p, baja=b) if con_bajas else p)
        return sorted(out, key=lambda p: (orden.get(p.get("rol"), 3), p.get("dn", "")))
    except Exception:                                                        # noqa: BLE001
        return []


def todo_personal() -> Dict[str, Dict[str, Any]]:
    """{No. de empleado: persona + campaña} de todas las campañas dadas de alta aquí (con bajas: el número sigue reservado). Si un líder está en varias
    campañas devuelve una sola entrada (la de agente si existe, si no la primera); entradas() trae todas."""
    out: Dict[str, Dict[str, Any]] = {}
    for slug in sorted(definidas()) + [LIDER]:
        for p in personal(slug, con_bajas=True):
            k = str(p["emp"])
            if k not in out or (p.get("rol") == "agente" and out[k].get("rol") != "agente") or (out[k].get("baja") and not p.get("baja")):
                out[k] = dict(p, campana=slug)
    return out


def entradas() -> Dict[str, List[Dict[str, Any]]]:
    """{No. de empleado: [{slug, rol, dn, mail, baja_empresa}]}: todas las campañas en las que aparece cada número (también con baja: reservan el número)."""
    out: Dict[str, List[Dict[str, Any]]] = {}
    for slug in sorted(definidas()) + [LIDER]:
        for p in personal(slug, con_bajas=True):
            b = p.get("baja")
            out.setdefault(str(p["emp"]), []).append({"slug": slug, "rol": p.get("rol"), "dn": p.get("dn"), "mail": p.get("mail"),
                                                      "baja_empresa": bool(b and b.get("alcance") == "empresa")})
    return out


def correos() -> Dict[str, str]:
    """{correo: No. de empleado} de todo el personal con correo (líderes) de las campañas dadas de alta aquí."""
    return {str(p["mail"]).lower(): str(p["emp"]) for p in todo_personal().values() if p.get("mail")}


def campana_de(num: Any) -> Optional[str]:
    """Campaña (dada de alta aquí) de un No. de empleado, o None (entonces es de la campaña de siempre). Para un agente es la suya; un líder puede estar en varias."""
    p = todo_personal().get(re.sub(r"\.0+$", "", str(num or "").strip()))
    return p["campana"] if p else None


def _cn_de(nombre: str) -> str:
    """Nombre en el orden del catálogo (paterno, materno, nombres) a partir de uno escrito como en la hoja Agentes (nombres primero): «Rodrigo Israel Contreras Bazán» → «Contreras Bazán Rodrigo Israel»."""
    t = str(nombre or "").split()
    if len(t) >= 4:
        return " ".join(t[-2:] + t[:-2])
    if len(t) == 3:
        return " ".join(t[1:] + t[:1])
    if len(t) == 2:
        return " ".join(t[1:] + t[:1])
    return " ".join(t)


def _lideres_conekta(con_bajas: bool = False) -> List[Dict[str, Any]]:
    """Los líderes y el supervisor de Conekta (la campaña de siempre). Salen de la hoja Agentes: quien tenga puesto de líder o supervisor, más quienes
    nombra permisos (variable ASISTENCIA_SUPERVISORES_CONEKTA o la lista de respaldo), buscados por nombre en la hoja para tomar su No. de empleado.
    Sin No. de empleado no se puede checar, así que a quien no se encuentre en la hoja no se le muestra aquí."""
    try:
        from app.asistencia import permisos
        from app.guardias import agentes
        from app.guardias.agentes import _tokens
        hoja = agentes.vigentes()
    except Exception:                                                        # noqa: BLE001
        return []
    out: Dict[str, Dict[str, Any]] = {}
    try:                                                                     # bajas hechas desde Liderazgo (parche 18.16): capa 'cbaja' de Conekta, por No. de empleado
        from app.campanas import conekta as _cnk
        bajas_cap = {k: b for k, b in _cnk.bajas().items() if _cnk._baja_rige(b)}
    except Exception:                                                        # noqa: BLE001
        bajas_cap = {}

    def suma(num: str, nombre: str, rol: str) -> None:
        a = hoja.get(num) or {}
        if not num or not nombre:
            return
        bj = bajas_cap.get(num)
        if bj is None and a.get("activo") is False:
            return
        if bj is not None and not con_bajas:
            return
        e = out.setdefault(num, {"emp": num, "dn": nombre, "cn": _cn_de(nombre), "mail": None, "ent": None, "sal": None, "rol": rol, "origen": "conekta"})
        if bj is not None:
            e["baja"] = {"fecha": bj.get("fecha"), "motivo": bj.get("motivo"), "lote": bj.get("lote"), "alcance": "empresa"}
        if rol == "supervisor":
            e["rol"] = "supervisor"
    data: Dict[str, Any] = {}
    try:
        import json
        path = os.environ.get("PERIOD_DATA_PATH") or "/opt/dashboard-inovitz/backend/data/period_data.json"
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f) or {}
    except Exception:                                                        # noqa: BLE001
        data = {}
    try:                                                                     # 1. la hoja marca el puesto (period_data.json → agentes_numeros[].rol)
        for a in data.get("agentes_numeros") or []:
            rol = " ".join(_tokens(a.get("rol")))
            if a.get("activo", True) and a.get("nombre") and any(x in rol for x in permisos.PALABRAS_ROL):
                suma(str(a.get("num") or "").strip(), str(a["nombre"]).strip(), "supervisor" if "supervisor" in rol else "team_leader")
    except Exception:                                                        # noqa: BLE001
        pass
    nombres = list(os.environ.get("ASISTENCIA_SUPERVISORES_" + campana_base().upper().replace("-", "_"), "").split(",")) + list(permisos.respaldo(campana_base(), False))        # los inactivos o de baja los resuelve suma(); aquí solo se quita a quien la hoja ya puso con otro puesto: el respaldo no vuelve a poner a quien la hoja ya retiró
    nombres = [x.strip() for x in nombres if x.strip()]
    correos = [x for x in nombres if "@" in x]
    for n in nombres:                                                        # 2 y 3. los nombrados en permisos (los correos no sirven para buscar en la hoja)
        if "@" in n:
            continue
        for num, a in hoja.items():
            if permisos._mismo_nombre(n, a.get("nombre")):
                suma(str(num), str(a["nombre"]), "supervisor")
                break
    for e in out.values():                                                   # su horario, el de la hoja Agentes (agentes_horarios), por No. de empleado o por nombre
        for h in data.get("agentes_horarios") or []:
            if (h.get("num") and str(h["num"]).strip() == e["emp"]) or permisos._mismo_nombre(e["dn"], h.get("nombre")):
                if h.get("entrada") and h.get("salida"):
                    e["ent"], e["sal"] = str(h["entrada"]), str(h["salida"])
                    break
    for e in out.values():                                                   # el correo, si permisos lo trae junto al nombre (rodrigo.contreras@… ↔ Rodrigo … Contreras …)
        toks = set(_tokens(e["dn"]))
        for c in correos:
            partes = [x for x in re.split(r"[^a-z0-9]+", c.split("@")[0].lower()) if x]
            if len(partes) >= 2 and all(x in toks for x in partes):
                e["mail"] = c.lower()
                break
    for e in out.values():                                                   # para el lápiz: apellidos y nombres sugeridos (se revisan al editar)
        t = e["cn"].split()
        e.update(pat=t[0] if t else "", mat=t[1] if len(t) >= 3 else "", nom=" ".join(t[2:] if len(t) >= 3 else t[1:]))
    return list(out.values())


def lideres(con_bajas: bool = False) -> List[Dict[str, Any]]:
    """Todo el personal de «Liderazgo y administración», UNA vez por No. de empleado: los Team Leaders y Supervisores de las campañas dadas de alta aquí (si cubre
    varias campañas, todas van en `campanas`), los de Conekta (hoja Agentes) y las personas dadas de alta a mano en esa misma vista (administrativos, o líderes que
    no están fijos en ninguna campaña). Cada uno trae `rol`, `origen` (campana | conekta | manual) y, si es de alta manual, `puesto`. Sin las bajas (con_bajas=True las trae
    en la lista, marcadas con `baja`; desde el parche 18.16 también las de quienes venían de una campaña o de Conekta). Su horario (entrada y salida, sin comida) es el del layout o el que se capturó."""
    por: Dict[str, Dict[str, Any]] = {}
    nombres = {k: (v.get("nombre") or k) for k, v in definidas().items()}
    for slug in sorted(definidas()):
        for p in lideres_de(slug):
            k = str(p["emp"])
            e = por.setdefault(k, {"emp": k, "dn": p.get("dn"), "cn": p.get("cn"), "mail": p.get("mail"), "ent": p.get("ent"), "sal": p.get("sal"), "hh": p.get("hh"), "campanas": [], "rol": p.get("rol"), "origen": "campana"})
            e["campanas"].append({"slug": slug, "nombre": nombres.get(slug, slug), "rol": p.get("rol")})
            if p.get("rol") == "supervisor":
                e["rol"] = "supervisor"
            for c in ("dn", "cn", "mail", "ent", "sal", "ing", "pat", "mat", "nom"):
                if not e.get(c) and p.get(c):
                    e[c] = p[c]
    for p in _lideres_conekta(con_bajas):
        k = str(p["emp"])
        e = por.get(k)
        if p.get("baja"):                                                    # baja desde Liderazgo: solo cuenta si la persona no sigue en otro lado
            if e is None:
                por[k] = dict(p, campanas=[])
            continue
        if e is None:
            e = por[k] = dict(p, campanas=[])
        e["campanas"].append({"slug": campana_base(), "nombre": "Conekta", "rol": p["rol"]})
        if p["rol"] == "supervisor":
            e["rol"] = "supervisor"
    for p in personal(LIDER, con_bajas=con_bajas):                           # las de alta manual mandan sobre lo demás (su rol y su horario son los que se capturaron)
        k = str(p["emp"])
        e = por.setdefault(k, {"emp": k, "campanas": []})
        e.update({c: p.get(c) for c in ("dn", "cn", "mail", "ent", "sal", "rol", "puesto", "ing", "pat", "mat", "nom", "hh") if p.get(c) is not None}, origen="manual")
        if p.get("baja"):
            e["baja"] = p["baja"]
        else:
            e.pop("baja", None)
    for (slug, emp), d in sorted(permisos_retros().items()):                   # asignados a Conekta desde Liderazgo (parche 18.16): permiso de Dirección con rol
        if slug == campana_base() and d.get("retros") and d.get("rol") in ("team_leader", "supervisor") and emp in por and \
                not any(c["slug"] == slug for c in por[emp]["campanas"]):
            por[emp]["campanas"].append({"slug": slug, "nombre": "Conekta", "rol": d["rol"], "asignada": True})
    if con_bajas:                                                            # quien salió de una campaña (alcance empresa) y no sigue en ningún lado
        for slug in sorted(definidas()):
            for p in personal(slug, con_bajas=True):
                k = str(p["emp"])
                if p.get("rol") not in ("supervisor", "team_leader") or not p.get("baja") or k in por:
                    continue
                por[k] = {"emp": k, "dn": p.get("dn"), "cn": p.get("cn"), "mail": p.get("mail"), "ent": p.get("ent"), "sal": p.get("sal"), "ing": p.get("ing"), "rol": p.get("rol"),
                          "campanas": [], "origen": "campana", "baja": p["baja"]}
    return sorted(por.values(), key=lambda x: str(x.get("cn") or x.get("dn") or "").lower())        # alfabético por apellidos (orden del catálogo)


def lideres_de(slug: str) -> List[Dict[str, Any]]:
    return [p for p in personal(slug) if p.get("rol") in ("supervisor", "team_leader")]


def sin_responsable(slug: str, sin_lote: Optional[int] = None, sin_emp: Optional[str] = None) -> bool:
    """True si la campaña se quedaría sin ningún Agente ni Supervisor vigente (regla de Jeremy) al quitar un lote de personal o a una persona."""
    if not activo() or slug not in definidas():
        return False
    _cargar()
    for emp, p in _cache["pers"].get(slug, {}).items():
        if sin_lote is not None and p.get("lote") == sin_lote:
            continue
        if sin_emp is not None and str(emp) == str(sin_emp):
            continue
        if p.get("rol") in ("agente", "supervisor") and not _baja_efectiva(slug, str(emp)):
            return False
    return True


def agentes_de(slug: str) -> List[Dict[str, Any]]:
    return [p for p in personal(slug) if p.get("rol") == "agente"]


def persona(slug: str, emp: str, con_bajas: bool = False) -> Optional[Dict[str, Any]]:
    for p in personal(slug, con_bajas=con_bajas):
        if str(p["emp"]) == str(emp):
            return p
    return None


# ------------------------------------------------------------------ escritura
def _mes() -> str:
    return dt.date.today().isoformat()[:7]


def crear(definicion: Dict[str, Any], filas: List[Dict[str, Any]], autor: str, autor_nombre: str, archivo: str, resumen: Dict[str, Any]) -> Dict[str, int]:
    """Guarda la campaña y su personal en una sola transacción: un lote 'campana' y un lote 'personal'. Devuelve {'campana': id, 'personal': id}."""
    slug = definicion["slug"]
    with db.tx() as c:
        r = c.execute(insert(dash_lote).values(campana=slug, modulo="campana", archivo=archivo[:200], detalle=f"Alta de campaña {definicion['nombre']}", mes=_mes(),
                                              autor=autor, autor_nombre=autor_nombre, estado="aplicado", resumen={"cargadas": 1, "omitidas": 0, "errores": 0}))
        id_c = int(r.inserted_primary_key[0])
        c.execute(insert(dash_fila), [{"lote_id": id_c, "modulo": "campana", "clave": slug, "datos": definicion}])
        id_p = _insert_personal(c, slug, filas, archivo, autor, autor_nombre, resumen, f"Personal de {definicion['nombre']} (alta de campaña)")
    invalidar()
    return {"campana": id_c, "personal": id_p}


def agregar_personal(slug: str, nombre: str, filas: List[Dict[str, Any]], autor: str, autor_nombre: str, archivo: str, resumen: Dict[str, Any]) -> int:
    with db.tx() as c:
        id_p = _insert_personal(c, slug, filas, archivo, autor, autor_nombre, resumen, f"Personal de {nombre}")
    invalidar()
    return id_p


def editar_personal(slug: str, nombre: str, filas: List[Dict[str, Any]], autor: str, autor_nombre: str, detalle: str) -> int:
    """Guarda la edición de una persona como un lote 'personal' nuevo (el más reciente gana; se ve en el Historial y se deshace). Si cambió el No. de empleado,
    `filas` trae además la fila del número anterior con datos {emp, movida_a}. Devuelve el id del lote."""
    resumen = {"cargadas": 1, "omitidas": 0, "errores": 0, "edicion": True}
    with db.tx() as c:
        id_p = _insert_personal(c, slug, filas, "edición", autor, autor_nombre, resumen, detalle)
    invalidar()
    return id_p


def mover_personal(origen: str, nombre_origen: str, destino: str, nombre_destino: str, fila_origen: List[Dict[str, Any]], filas_destino: List[Dict[str, Any]],
                   autor: str, autor_nombre: str, detalle: str) -> Dict[str, int]:
    """Cambio de campaña de una persona (parche 18.12): dos lotes 'personal' en una sola transacción. El de la campaña de origen trae la fila de la persona marcada con
    `movida_a` (deja de existir ahí) y el de la campaña de destino trae a la persona completa. Cada lote guarda en su resumen `par` (el id del otro): al deshacer uno se
    deshace el otro, para que la persona nunca quede en dos campañas ni en ninguna."""
    base = {"cargadas": 1, "omitidas": 0, "errores": 0, "edicion": True, "movida": True}
    with db.tx() as c:
        id_o = _insert_personal(c, origen, fila_origen, "cambio de campaña", autor, autor_nombre, dict(base, lado="origen", hacia=destino), detalle)
        id_d = _insert_personal(c, destino, filas_destino, "cambio de campaña", autor, autor_nombre, dict(base, lado="destino", desde=origen, par=id_o), detalle)
        c.execute(update(dash_lote).where(dash_lote.c.id == id_o).values(resumen=dict(base, lado="origen", hacia=destino, par=id_d)))
    invalidar()
    return {"origen": id_o, "destino": id_d}


def _insert_personal(c, slug, filas, archivo, autor, autor_nombre, resumen, detalle) -> int:
    r = c.execute(insert(dash_lote).values(campana=slug, modulo="personal", archivo=archivo[:200], detalle=detalle, mes=_mes(),
                                          autor=autor, autor_nombre=autor_nombre, estado="aplicado", resumen=resumen))
    lid = int(r.inserted_primary_key[0])
    if filas:
        c.execute(insert(dash_fila), [{"lote_id": lid, "modulo": "personal", "clave": f["clave"], "datos": f["datos"]} for f in filas])
    return lid


def actualizar(slug: str, definicion: Dict[str, Any], autor: str, autor_nombre: str) -> int:
    """Cambia la definición de la campaña (contrato, posiciones…) con un lote 'campana' nuevo; el más reciente gana y se puede deshacer desde el Historial."""
    with db.tx() as c:
        r = c.execute(insert(dash_lote).values(campana=slug, modulo="campana", archivo="configuración", detalle=f"Cambio en la configuración de {definicion['nombre']}", mes=_mes(),
                                              autor=autor, autor_nombre=autor_nombre, estado="aplicado", resumen={"cargadas": 1, "omitidas": 0, "errores": 0}))
        lid = int(r.inserted_primary_key[0])
        c.execute(insert(dash_fila), [{"lote_id": lid, "modulo": "campana", "clave": slug, "datos": definicion}])
    invalidar()
    return lid


def permisos_retros() -> Dict[tuple, Dict[str, Any]]:
    """{(campaña, No. de empleado): {retros: bool, nombre, mail}} de los permisos que Dirección dio o quitó para brindar y descargar retroalimentaciones."""
    if not activo():
        return {}
    try:
        _cargar()
        return dict(_cache.get("perm") or {})
    except Exception:                                                        # noqa: BLE001
        return {}


def fijar_permiso_retros(slug: str, emp: str, nombre: str, mail: str, valor: bool, autor: str, autor_nombre: str, rol: Optional[str] = None) -> int:
    """Guarda el permiso como un lote 'permiso' (se ve en el Historial y se deshace). Devuelve el id del lote. `rol` (parche 18.16): al asignar a alguien a Conekta desde Liderazgo,
    el rol con el que queda (team_leader | supervisor)."""
    with db.tx() as c:
        r = c.execute(insert(dash_lote).values(campana=slug, modulo="permiso", archivo="permiso", mes=_mes(), autor=autor, autor_nombre=autor_nombre, estado="aplicado",
                                              detalle=("Puede brindar retroalimentaciones: " if valor else "Ya no puede brindar retroalimentaciones: ") + nombre,
                                              resumen={"cargadas": 1, "omitidas": 0, "errores": 0, "permiso": "retros", "valor": bool(valor)}))
        lid = int(r.inserted_primary_key[0])
        c.execute(insert(dash_fila), [{"lote_id": lid, "modulo": "permiso", "clave": str(emp), "datos": {"emp": str(emp), "retros": bool(valor), "nombre": nombre, "mail": (mail or "").lower() or None, **({"rol": rol} if rol else {})}}])
    invalidar()
    return lid


def lote_alta(slug: str) -> Optional[int]:
    """Id del lote con el que se creó la campaña (el primero de módulo 'campana'); los demás lotes 'campana' son cambios de configuración."""
    with db.tx() as c:
        r = c.execute(select(func.min(dash_lote.c.id)).where(and_(dash_lote.c.campana == slug, dash_lote.c.modulo == "campana"))).scalar()
    return int(r) if r else None


def dar_baja(slug: str, p: Dict[str, Any], datos: Dict[str, Any], autor: str, autor_nombre: str) -> int:
    """Registra una baja como un lote 'baja' (se ve en el Historial y se deshace = reactivar). Devuelve el id del lote."""
    with db.tx() as c:
        r = c.execute(insert(dash_lote).values(campana=slug, modulo="baja", archivo="baja", detalle=f"Baja de {p.get('dn')} ({datos['motivo']})", mes=_mes(),
                                              autor=autor, autor_nombre=autor_nombre, estado="aplicado", resumen={"cargadas": 1, "omitidas": 0, "errores": 0}))
        lid = int(r.inserted_primary_key[0])
        c.execute(insert(dash_fila), [{"lote_id": lid, "modulo": "baja", "clave": str(p["emp"]), "datos": datos}])
    invalidar()
    return lid


def lotes_de(slug: str) -> List[Dict[str, Any]]:
    with db.tx() as c:
        rs = c.execute(select(dash_lote.c.id, dash_lote.c.modulo, dash_lote.c.estado).where(and_(dash_lote.c.campana == slug, dash_lote.c.modulo.in_(MODULOS)))
                       .order_by(dash_lote.c.id)).mappings().all()
    return [dict(r) for r in rs]


def uso(slug: str) -> Optional[str]:
    """Si la campaña ya tiene movimientos que se perderían de vista al deshacerla, devuelve el motivo; si no, None."""
    try:
        from app.auxiliares import store as axstore
        if axstore.eventos_de(slug, "2000-01-01", "2999-12-31"):
            return "ya tiene movimientos de Auxiliares"
    except Exception:                                                        # noqa: BLE001
        pass
    try:
        from app.asistencia import store as astore
        if astore.load(slug):
            return "ya tiene datos de Asistencia"
    except Exception:                                                        # noqa: BLE001
        pass
    return None


def deshacer(slug: str, quien: str, solo_lote: Optional[int] = None) -> int:
    """Deshace la campaña completa (todos sus lotes) o, con solo_lote, únicamente un lote de personal. Devuelve cuántos lotes marcó como revertidos."""
    with db.tx() as c:
        q = update(dash_lote).where(and_(dash_lote.c.campana == slug, dash_lote.c.modulo.in_(MODULOS), dash_lote.c.estado == "aplicado"))
        if solo_lote is not None:
            q = q.where(dash_lote.c.id == solo_lote)
        r = c.execute(q.values(estado="revertido", revertido_por=quien, revertido_en=func.now(), nota="Revertida desde el asistente de campañas"))
        n = r.rowcount
        if solo_lote is not None:                                            # cambio de campaña: el lote gemelo se deshace junto con este
            par = (c.execute(select(dash_lote.c.resumen).where(dash_lote.c.id == solo_lote)).scalar() or {}).get("par")
            if par:
                r2 = c.execute(update(dash_lote).where(and_(dash_lote.c.id == int(par), dash_lote.c.estado == "aplicado"))
                               .values(estado="revertido", revertido_por=quien, revertido_en=func.now(), nota="Revertida junto con su cambio de campaña"))
                n += r2.rowcount
    invalidar()
    return int(n or 0)


def lado_de_lote(lote_id: int) -> Dict[str, Any]:
    """El resumen de un lote (para saber si es una de las dos mitades de un cambio de campaña)."""
    with db.tx() as c:
        r = c.execute(select(dash_lote.c.resumen).where(dash_lote.c.id == lote_id)).scalar()
    return dict(r or {})


def reactivar_lider(emp: str, quien: str) -> int:
    """Quita la baja vigente de una persona de «Liderazgo y administración» (marca como revertido el lote de esa baja). Devuelve cuántos lotes revirtió."""
    _cargar()
    b = (_cache.get("baj") or {}).get((LIDER, str(emp)))
    if not b or not b.get("lote"):
        return 0
    with db.tx() as c:
        r = c.execute(update(dash_lote).where(and_(dash_lote.c.id == b["lote"], dash_lote.c.estado == "aplicado"))
                      .values(estado="revertido", revertido_por=quien, revertido_en=func.now(), nota="Reactivada desde Liderazgo y administración"))
        n = r.rowcount
    invalidar()
    return int(n or 0)


def reactivar_campanas(emp: str, quien: str, slug: Optional[str] = None, nota: str = "Reactivada desde Liderazgo y administración") -> int:
    """Quita las bajas vigentes de una persona en las campañas dadas de alta aquí (y en Liderazgo si no se da `slug`): marca como revertidos los lotes de esas bajas.
    Con `slug` solo esa campaña. Devuelve cuántos lotes revirtió."""
    _cargar()
    ids = set()
    for (s2, e2), b in (_cache.get("baj") or {}).items():
        if e2 == str(emp) and b.get("lote") and (slug is None or s2 == slug):
            ids.add(int(b["lote"]))
    if not ids:
        return 0
    with db.tx() as c:
        r = c.execute(update(dash_lote).where(and_(dash_lote.c.id.in_(sorted(ids)), dash_lote.c.estado == "aplicado"))
                      .values(estado="revertido", revertido_por=quien, revertido_en=func.now(), nota=nota))
        n = r.rowcount
    invalidar()
    return int(n or 0)
