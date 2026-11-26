"""Captura administrativa dentro del dash (parche 18.21): Facturación, Licencias y Equipo, Otros Costos y Rentabilidad y Contrato.

Sin Excel y sin tablas nuevas. Cada guardado es una carga (`dash_lote` / `dash_fila`) con una llave natural y la última carga de cada
llave gana, igual que las demás capturas del dash. Lo guardado se mezcla ENCIMA de lo que ya trae el Excel de la bitácora:

  adm_fact    una por mes de facturación (llave «2026-10»): perfil → horas, tarifas, prefactura, factura al cliente y pago.
  adm_otros   un gasto (llave = su id); un gasto que viene del Excel se corrige o se quita con la misma llave que se le calcula aquí.
  adm_asig    una asignación de licencia o equipo (llave = su id; las del Excel se corrigen con la llave derivada de su renglón).
  adm_lic     contratado y costo unitario de un renglón de «Licencias y Equipo», con la fecha desde la que rigen.
  adm_ctr     datos del contrato de «Rentabilidad y Contrato», con la fecha desde la que rigen.

El pipeline (app/data/pipeline.py) llama a `otros_costos()` al cargar el libro y a `sobre_periodos()` al terminar de armar los periodos; las
funciones de lectura de Excel no cambian. Si la base no está activa o falla la lectura, el dash se calcula como antes (solo con el Excel).
"""
from __future__ import annotations

import copy
import datetime as dt
import logging
import calendar
from typing import Any, Dict, List, Optional, Tuple

from app.bitacora import db, store

log = logging.getLogger("bitacora.admin")

MOD_FACT, MOD_OTROS, MOD_LIC, MOD_ASIG, MOD_CTR = "adm_fact", "adm_otros", "adm_lic", "adm_asig", "adm_ctr"
MODULOS = (MOD_FACT, MOD_OTROS, MOD_LIC, MOD_ASIG, MOD_CTR)
NOMBRE_MODULO = {MOD_FACT: "Facturación", MOD_OTROS: "Otros costos", MOD_LIC: "Contrato de licencias y equipo", MOD_ASIG: "Licencias y equipo (asignaciones)",
                 MOD_CTR: "Contrato (Rentabilidad)"}
ARCHIVO = "Captura en el dash"

CLAVE_CFG = "admin_tarifas"
PERFILES = ["Experts Bilingüe", "Experts", "Tech Champs", "Crédito"]                       # orden en que salen en la ficha
TARIFAS_DEF = {"Experts Bilingüe": 155.0, "Experts": 140.0, "Tech Champs": 140.0, "Crédito": 115.0}
CENTRO_COSTOS_DEF = "70-11-30"
TIPOS_EQUIPO = ("Laptop", "Desktop/PC", "Teléfono Celular")
RENGLON_DE_TIPO = {"Desktop/PC": "Equipos Asignados", "Laptop": "Equipos Asignados", "Teléfono Celular": "Equipos Telefónicos"}
EQUIPO_COMPUTO = ("Desktop/PC", "Laptop")
MARCA_EJEMPLO = "EJEMPLO con datos ficticios"


# ------------------------------------------------------------------ utilidades
def hoy() -> dt.date:
    from zoneinfo import ZoneInfo
    from app.config import config
    return dt.datetime.now(ZoneInfo(config.timezone)).date()


def _fecha(v: Any) -> Optional[dt.date]:
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    if isinstance(v, str) and len(v) >= 10:
        try:
            return dt.date.fromisoformat(v[:10])
        except ValueError:
            return None
    return None


def _iso(v: Any) -> Optional[str]:
    f = _fecha(v)
    return f.isoformat() if f else None


def _celda(row, idx: Dict[str, int], col: str) -> Any:
    i = idx.get(col)
    return row[i] if i is not None and i < len(row) else None


def _ejemplo(notas: Any) -> bool:
    return bool(notas and MARCA_EJEMPLO in str(notas))


def _txt(v: Any) -> str:
    return "" if v is None else str(v).strip()


def fin_de_mes(mes: str) -> dt.date:
    y, m = int(mes[:4]), int(mes[5:7])
    return dt.date(y, m, calendar.monthrange(y, m)[1])


def es_equipo(renglon: str) -> bool:
    return "equipo" in (renglon or "").lower()


def _unico(base: str, vistas: Dict[str, int]) -> str:
    """Llave derivada de una fila del Excel: si hay dos iguales, la segunda lleva #2 (el orden de la hoja las distingue)."""
    vistas[base] = vistas.get(base, 0) + 1
    return base if vistas[base] == 1 else f"{base}#{vistas[base]}"


# ------------------------------------------------------------------ lo guardado en la base
def cargar() -> Optional[Dict[str, Dict[str, Dict[str, Any]]]]:
    """{módulo: {llave: datos}} con lo vigente de cada módulo (la última carga de cada llave). None si la base no está activa o no se pudo leer."""
    if not db.activo():
        return None
    try:
        return {m: {k: v["datos"] for k, v in store.vigentes_por_clave(m).items()} for m in MODULOS}
    except Exception:                                                             # noqa: BLE001
        log.exception("No se pudo leer la captura administrativa; se usa solo el Excel")
        return None


def hay_captura(adm: Optional[Dict[str, Dict[str, Dict[str, Any]]]]) -> bool:
    return bool(adm) and any(adm.get(m) for m in MODULOS)


def tarifas(adm_cfg: Any = None) -> Dict[str, float]:
    """Tarifa por hora de cada perfil: la guardada para la campaña (dash_config) y, si falta, la de siempre."""
    out = dict(TARIFAS_DEF)
    try:
        v = adm_cfg if adm_cfg is not None else (store.config_vigente(CLAVE_CFG) if db.activo() else None)
    except Exception:                                                             # noqa: BLE001
        v = None
    if isinstance(v, dict):
        for k, t in v.items():
            if isinstance(t, (int, float)) and t >= 0:
                out[str(k)] = float(t)
    return out


# ------------------------------------------------------------------ Otros costos
def otros_excel(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Gastos que trae el Excel (salida de load_otros_costos_all) con la llave con la que el dash puede corregirlos o quitarlos."""
    vistas: Dict[str, int] = {}
    out = []
    for it in items:
        f = _fecha(it.get("fecha"))
        if not f:
            continue
        k = _unico(f"x:{f.isoformat()}|{_txt(it.get('concepto'))}|{it.get('monto')}|{_txt(it.get('notas'))}", vistas)
        out.append({"id": k, "fecha": f, "concepto": it.get("concepto"), "monto": it.get("monto"), "notas": it.get("notas"), "origen": "excel"})
    return out


def otros_fusion(items_excel: List[Dict[str, Any]], adm_otros: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Excel + lo capturado en el dash. Una captura con la llave de un gasto del Excel lo sustituye; con `eliminado` lo quita."""
    lista: Dict[str, Dict[str, Any]] = {it["id"]: it for it in otros_excel(items_excel)}
    for k, d in (adm_otros or {}).items():
        if d.get("eliminado"):
            lista.pop(k, None)
            continue
        f = _fecha(d.get("fecha"))
        if not f:
            continue
        lista[k] = {"id": k, "fecha": f, "concepto": d.get("concepto"), "monto": d.get("monto"), "notas": d.get("notas") or None,
                    "origen": "excel" if k.startswith("x:") else "dash"}
    return sorted(lista.values(), key=lambda x: (x["fecha"], str(x["id"])))


def otros_costos(items_excel: List[Dict[str, Any]], adm: Optional[Dict[str, Dict[str, Dict[str, Any]]]]) -> List[Dict[str, Any]]:
    """Lo que usa el pipeline en lugar de load_otros_costos_all(): misma forma de lista (fecha como date)."""
    if not adm or not adm.get(MOD_OTROS):
        return items_excel
    return [{"fecha": x["fecha"], "concepto": x["concepto"], "monto": x["monto"], "notas": x["notas"]} for x in otros_fusion(items_excel, adm[MOD_OTROS])]


# ------------------------------------------------------------------ Licencias y equipo: asignaciones
def _activo(estado: Any) -> bool:
    return _txt(estado).lower() in ("", "activo")


def asignaciones_excel(la: Tuple[Dict[str, int], list], inv: Tuple[Dict[str, int], list]) -> List[Dict[str, Any]]:
    """Asignaciones que trae el Excel: «Licencias por Agente» (licencias de software) e «Inventario de Equipo» (equipo con agente)."""
    out: List[Dict[str, Any]] = []
    idx, rows = la
    vistas: Dict[str, int] = {}
    for r in rows:
        concepto, nombre = _txt(_celda(r, idx, "Concepto")), _txt(_celda(r, idx, "Nombre del Agente"))
        if not concepto or not nombre or _ejemplo(_celda(r, idx, "Notas")):
            continue
        ident = _txt(_celda(r, idx, "Identificador (línea, correo, tag, etc.)"))
        k = _unico(f"la:{concepto}|{nombre}|{ident}", vistas)
        out.append({"id": k, "renglon": concepto, "nombre": nombre, "identificador": ident or None, "modelo": None, "tipo_equipo": None,
                    "fecha": _iso(_celda(r, idx, "Fecha de Asignación")), "estado": "Activo" if _activo(_celda(r, idx, "Estado")) else "Baja",
                    "baja_fecha": None, "baja_motivo": _txt(_celda(r, idx, "Notas")) or None, "origen": "excel"})
    idx, rows = inv
    vistas = {}
    for r in rows:
        eid, tipo = _txt(_celda(r, idx, "ID de Equipo")), _txt(_celda(r, idx, "Tipo de Equipo"))
        renglon, agente = RENGLON_DE_TIPO.get(tipo), _txt(_celda(r, idx, "Agente Asignado"))
        if not eid or not renglon or not agente or _ejemplo(_celda(r, idx, "Notas")):
            continue
        k = _unico(f"inv:{eid}", vistas)
        out.append({"id": k, "renglon": renglon, "nombre": agente, "identificador": eid, "modelo": _txt(_celda(r, idx, "Marca / Modelo")) or None, "tipo_equipo": tipo,
                    "fecha": _iso(_celda(r, idx, "Fecha de Compra")), "estado": "Activo" if _activo(_celda(r, idx, "Estado")) else "Baja",
                    "baja_fecha": None, "baja_motivo": _txt(_celda(r, idx, "Notas")) or None, "origen": "excel"})
    return out


def asignaciones_fusion(base: List[Dict[str, Any]], adm_asig: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    lista: Dict[str, Dict[str, Any]] = {a["id"]: a for a in base}
    for k, d in (adm_asig or {}).items():
        if d.get("eliminado"):
            lista.pop(k, None)
            continue
        lista[k] = {"id": k, "renglon": d.get("renglon"), "nombre": d.get("nombre"), "identificador": d.get("identificador") or None, "modelo": d.get("modelo") or None,
                    "tipo_equipo": d.get("tipo_equipo") or None, "fecha": _iso(d.get("fecha")), "estado": d.get("estado") or "Activo", "baja_fecha": _iso(d.get("baja_fecha")),
                    "baja_motivo": d.get("baja_motivo") or None, "origen": "excel" if k.startswith(("la:", "inv:")) else "dash"}
    return list(lista.values())


def activa_al(a: Dict[str, Any], ref: dt.date) -> bool:
    """¿La asignación estaba vigente en esa fecha? Empieza en su fecha y termina en su baja (o sigue si no hay baja)."""
    f = _fecha(a.get("fecha"))
    if f and f > ref:
        return False
    if _activo(a.get("estado")):
        return True
    b = _fecha(a.get("baja_fecha"))
    return bool(b and b > ref)


# ------------------------------------------------------------------ vigencias (contrato de renglón y contrato de rentabilidad)
def _vigente(registros: List[Dict[str, Any]], al: dt.date) -> Optional[Dict[str, Any]]:
    cand = [r for r in registros if (_fecha(r.get("desde")) or dt.date.min) <= al]
    return max(cand, key=lambda r: (_fecha(r.get("desde")) or dt.date.min, r.get("_k", ""))) if cand else None


def _por_renglon(adm_lic: Dict[str, Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = {}
    for k, d in (adm_lic or {}).items():
        out.setdefault(d.get("renglon") or "", []).append(dict(d, _k=k))
    return out


# ------------------------------------------------------------------ Facturación
def _dias(a: str, b: dt.date) -> int:
    f = _fecha(a)
    return (b - f).days if f else 0


def estado_pago(datos: Dict[str, Any], al: dt.date) -> str:
    if datos.get("pago"):
        return "Al Corriente"
    ref = (datos.get("fac") or {}).get("fecha") or (datos.get("pre") or {}).get("fecha")
    return "+2 Meses sin Pagar" if ref and _dias(ref, al) > 60 else "Pendiente de Pago (<2 Meses)"


def importes(datos: Dict[str, Any]) -> Dict[str, Any]:
    """Filas por perfil con su importe, y subtotal / IVA 16 % / total, con las tarifas y horas guardadas en la captura."""
    tar = datos.get("tarifas") or {}
    horas = datos.get("horas") or {}
    orden = [p for p in PERFILES if p in horas] + [p for p in horas if p not in PERFILES]
    filas = [{"perfil": p, "tarifa": float(tar.get(p, TARIFAS_DEF.get(p, 0))), "horas": float(horas[p]), "importe": round(float(horas[p]) * float(tar.get(p, TARIFAS_DEF.get(p, 0))), 2)} for p in orden]
    sub = round(sum(f["importe"] for f in filas), 2)
    iva = round(sub * 0.16, 2)
    return {"filas": filas, "subtotal": sub, "iva": iva, "total": round(sub + iva, 2)}


def ultimo_pago(adm_fact: Dict[str, Dict[str, Any]], hasta_mes: str) -> Optional[Dict[str, Any]]:
    mejor = None
    for mes, d in adm_fact.items():
        p = d.get("pago")
        if mes <= hasta_mes and p and (mejor is None or str(p.get("fecha")) > str(mejor.get("fecha"))):
            mejor = p
    return mejor


def ficha_facturacion(mes: str, d: Dict[str, Any], adm_fact: Dict[str, Dict[str, Any]], al: dt.date, previa: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """El diccionario `facturacion` de un periodo (mismos campos que build_facturacion_period) a partir de la captura del mes."""
    c = importes(d)
    pre, fac, pago = d.get("pre") or {}, d.get("fac") or {}, d.get("pago") or {}
    up = ultimo_pago(adm_fact, mes)
    folio = None
    if up and up.get("ref"):
        r = _txt(up["ref"])
        folio = int(r) if r.isdigit() else r
    elif not up and previa and previa.get("tiene_datos"):
        folio = previa.get("ultima_factura_folio")
    return {
        "tiene_datos": True, "fecha_registro": pago.get("fecha") or fac.get("fecha") or pre.get("fecha"), "centro_costos": d.get("cc") or CENTRO_COSTOS_DEF,
        "prefactura_fecha": pre.get("fecha"), "prefactura_id": pre.get("id"), "factura_fecha": fac.get("fecha"), "factura_id": fac.get("id"),
        "tipo_pago": d.get("tipo_pago") or "Hora", "factura_pagada": "Sí" if pago else "No", "estado_pago_cliente": estado_pago(d, al),
        "ultima_factura_folio": folio,
        "ultima_factura_fecha": up.get("fecha") if up else (previa.get("ultima_factura_fecha") if previa and previa.get("tiene_datos") else None),
        "detalle_hora": c["filas"], "detalle_hora_fecha": fin_de_mes(mes).isoformat(),  # el desglose es del mes de la prefactura, no de cuando se envió
        "monto_periodo": None,
        "subtotal": c["subtotal"], "iva": c["iva"], "total_con_iva": c["total"], "notas": d.get("notas") or None,
    }


def pago_del_mes(d: Dict[str, Any]) -> Optional[float]:
    """«Pago del Cliente» de Rentabilidad: lo registrado al marcar la factura como pagada (por omisión, el subtotal sin IVA)."""
    p = d.get("pago")
    if not p:
        return None
    m = p.get("monto")
    return float(m) if isinstance(m, (int, float)) and m > 0 else importes(d)["subtotal"]


# ------------------------------------------------------------------ sobre los periodos ya armados
def _corte(p: Dict[str, Any], key: str) -> dt.date:
    if len(key) == 7:
        return _fecha(p.get("corte")) or fin_de_mes(key)
    return _fecha(key) or hoy()


def _ref(p: Dict[str, Any], key: str, h: dt.date) -> dt.date:
    """Fecha contra la que se mide lo vigente en un periodo: su corte, y para el mes en curso hoy (una baja de hoy sale al momento)."""
    c = _corte(p, key)
    return h if key[:7] == h.isoformat()[:7] else c


def _antiguedad(equipos: List[Dict[str, Any]], ref: dt.date) -> Dict[str, Any]:
    edades, por_tipo = [], {}
    for a in equipos:
        t, f = a.get("tipo_equipo"), _fecha(a.get("fecha"))
        if t in EQUIPO_COMPUTO and f and f <= ref:
            edades.append((ref - f).days / 365.25)
            por_tipo[t] = por_tipo.get(t, 0) + 1
    tipo = None
    if por_tipo:
        mx = max(por_tipo.values())
        gan = [t for t, c in por_tipo.items() if c == mx]
        tipo = gan[0] if len(gan) == 1 else None
    return {"antiguedad_promedio_anios": round(sum(edades) / len(edades), 1) if edades else None, "tipo_equipo_principal": tipo, "n_equipos_computo": len(edades)}


def _licencias(p: Dict[str, Any], key: str, asig: List[Dict[str, Any]], contratos: Dict[str, List[Dict[str, Any]]], gestionados: set, h: dt.date,
               agentes_baja: Optional[Dict[str, Any]]) -> None:
    lic = p.get("licencias")
    if not isinstance(lic, dict):
        return
    ref = _ref(p, key, h)
    renglones = lic.setdefault("renglones", [])
    por_nombre = {r["renglon"]: r for r in renglones}
    for n in sorted(gestionados):
        r = por_nombre.get(n)
        if r is None:
            r = {"renglon": n, "fecha_registro": ref.isoformat(), "contratado": 0, "asignado": 0, "diferencia": 0, "costo_unitario": 0, "costo_extra": 0,
                 "justificacion": None, "notas": None, "agentes": []}
            renglones.append(r)
            por_nombre[n] = r
        c = _vigente(contratos.get(n, []), ref)
        if c:
            r["contratado"], r["costo_unitario"] = c.get("contratado"), c.get("costo_unitario")
        act = sorted((a for a in asig if a["renglon"] == n and activa_al(a, ref)), key=lambda a: (str(a.get("fecha") or ""), a["nombre"]))
        eq = es_equipo(n)
        r["agentes"] = [{"nombre": a["nombre"], "identificador": None if eq else a.get("identificador"), "fecha_asignacion": _iso(a.get("fecha")),
                         **({"modelo": a.get("modelo")} if eq else {}),
                         "baja_desde": (lambda b: b.isoformat() if (b and b <= ref) else None)((agentes_baja or {}).get(a["nombre"]))} for a in act]
        r["asignado"] = len(act)
        r["diferencia"] = r["asignado"] - (r["contratado"] or 0)
        r["costo_extra"] = r["diferencia"] * (r["costo_unitario"] or 0) if r["diferencia"] > 0 else 0
    renglones.sort(key=lambda r: r["renglon"])
    lic["costo_extra_total"] = sum((r.get("costo_extra") or 0) for r in renglones)
    lic["tiene_datos"] = bool(renglones)
    lic["con_baja"] = [{"renglon": r["renglon"], "nombre": a["nombre"], "baja_desde": a["baja_desde"]} for r in renglones for a in r.get("agentes", []) if a.get("baja_desde")]
    if gestionados & {"Equipos Asignados", "Equipos Telefónicos"}:
        lic.update(_antiguedad([a for a in asig if a["renglon"] in ("Equipos Asignados", "Equipos Telefónicos") and activa_al(a, ref)], ref))


def _rentabilidad(p: Dict[str, Any], key: str, adm: Dict[str, Dict[str, Dict[str, Any]]]) -> None:
    mes = key[:7]
    rent = p.get("rentabilidad") if isinstance(p.get("rentabilidad"), dict) else {"tiene_datos": False}
    ctr = _vigente([dict(d, _k=k) for k, d in adm.get(MOD_CTR, {}).items()], _corte(p, key))
    if ctr:
        rent = dict(rent)
        rent.update({"tiene_datos": True, "plantilla_contratada": ctr.get("plantilla"), "costo_posicion": ctr.get("costo_posicion"),
                     "renta_asignada_pct": (ctr.get("renta_pct") or 0) / 100.0, "contrato_firmado": ctr.get("firmado"),
                     "fecha_firma_contrato": ctr.get("fecha_firma"), "ultima_actualizacion_contrato": ctr.get("actualizado") or ctr.get("desde")})
        rent.setdefault("personal_operando", None)
    f = adm.get(MOD_FACT, {}).get(mes)
    if f:                                                                         # el mes tiene facturación capturada en el dash: el pago sale de ahí (o queda pendiente)
        rent = dict(rent)
        rent["pago_cliente"] = pago_del_mes(f)
        rent["fuente_pago"] = "finanzas"
        if not rent.get("tiene_datos"):
            rent["tiene_datos"] = True
    if rent is not p.get("rentabilidad"):
        p["rentabilidad"] = rent


def sobre_periodos(periods: Dict[str, Dict[str, Any]], adm: Optional[Dict[str, Dict[str, Dict[str, Any]]]], la: Tuple[Dict[str, int], list],
                   inv: Tuple[Dict[str, int], list], agentes_baja: Optional[Dict[str, Any]] = None, h: Optional[dt.date] = None) -> None:
    """Pone la captura del dash encima de los periodos que armó el pipeline con el Excel (modifica `periods`)."""
    if not hay_captura(adm):
        return
    h = h or hoy()
    fact = adm.get(MOD_FACT, {})
    # meses con facturación capturada que todavía no tienen periodo (p. ej. la prefactura de un mes sin operación capturada): se crea el periodo en blanco
    base_rl = None
    for k in sorted(k for k in periods if len(k) == 7):
        base_rl = periods[k]
    for mes in sorted(fact):
        if mes not in periods and len(mes) == 7:
            y, m = int(mes[:4]), int(mes[5:7])
            nombres = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"]
            periods[mes] = {"label": f"{nombres[m - 1]} de {y}", "tipo": "mes", "kpis": {"tiene_datos": False}, "calidad": {"tiene_datos": False},
                            "produccion": {"tiene_datos": False}, "pendientes": None, "corte": None, "facturacion": {"tiene_datos": False}, "otros_costos": [],
                            "rentabilidad": copy.deepcopy((base_rl or {}).get("rentabilidad") or {"tiene_datos": False}),
                            "licencias": copy.deepcopy((base_rl or {}).get("licencias") or {"tiene_datos": False})}
    asig = asignaciones_fusion(asignaciones_excel(la, inv), adm.get(MOD_ASIG, {}))
    contratos = _por_renglon(adm.get(MOD_LIC, {}))
    gestionados = {a.get("renglon") for a in adm.get(MOD_ASIG, {}).values() if a.get("renglon")} | set(contratos)
    gestionados.discard(None)
    gestionados.discard("")
    for key, p in periods.items():
        if p.get("tipo") == "mes" and key in fact:
            p["facturacion"] = ficha_facturacion(key, fact[key], fact, h, p.get("facturacion"))
        if p.get("tipo") == "mes" or "rentabilidad" in p:                         # los periodos de un día no traen estas fichas: no se las inventamos
            _rentabilidad(p, key, adm)
        if gestionados and p.get("tipo") == "mes":
            _licencias(p, key, asig, contratos, gestionados, h, agentes_baja)


# ------------------------------------------------------------------ lo que ve quien captura (GET /admin/estado)
def estado(la: Tuple[Dict[str, int], list], inv: Tuple[Dict[str, int], list], otros_items: List[Dict[str, Any]]) -> Dict[str, Any]:
    adm = cargar() or {m: {} for m in MODULOS}
    asig = asignaciones_fusion(asignaciones_excel(la, inv), adm.get(MOD_ASIG, {}))
    otros = otros_fusion(otros_items, adm.get(MOD_OTROS, {}))
    return {
        "hoy": hoy().isoformat(), "tarifas": tarifas(), "perfiles": PERFILES, "centro_costos": CENTRO_COSTOS_DEF,
        "facturacion": adm.get(MOD_FACT, {}),
        "otros": [dict(o, fecha=o["fecha"].isoformat()) for o in otros],
        "asignaciones": sorted(asig, key=lambda a: (a["renglon"] or "", str(a.get("fecha") or ""), a["nombre"] or "")),
        "contratos_lic": {n: sorted(({k: v for k, v in r.items() if k != "_k"} for r in rs), key=lambda r: str(r.get("desde"))) for n, rs in _por_renglon(adm.get(MOD_LIC, {})).items()},
        "contrato": sorted(adm.get(MOD_CTR, {}).values(), key=lambda r: str(r.get("desde"))),
    }
