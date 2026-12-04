"""
Mezcla de lo cargado desde el dashboard (base `bitacora`) con la bitácora de Excel.

Principio: el Excel sigue siendo la base. Lo que se carga por plantilla vive en PostgreSQL como una capa encima y se
mezcla por llave natural; ante la misma llave **gana lo cargado desde el dashboard**:

    KPIs        fecha|No. de Empleado
    Tickets     folio  (se reemplazan todos los renglones de ese folio)
    Calidad     parte|fecha|No. de Empleado|ticket
    Altas       No. de Empleado

Deshacer una carga = marcar el lote como 'revertido' (no se borra nada). Después de cada confirmación o deshacer se
recalcula period_data con la copia de la bitácora que guarda el cron (ver cron/daily_refresh.py).

Todo es opcional: sin BITACORA_DB_URL no hay capa y el pipeline se comporta exactamente como antes.
"""
import os
import copy
import datetime as dt
import re
from typing import Any, Dict, List, Optional, Tuple

from app.bitacora import db, store, validar

TIPOS = ("Experts/SMB", "Tech Champs", "Líder de Proyecto")
CAL_EXPERTS_HEAD = ["Bienvenida", "Comprensión Lectora", "Investigación", "Ortografía y Redacción", "Tiempo de respuesta",
                    "Tipificación correcta del Ticket", "Documentación", "Escalaciones y Seguimiento", "Conducta Profesional", "Ofrece ayuda adicional"]
CAL_TECH_HEAD = ["Solución", "Proceso / Cumplimiento", "Personalización", "Ortografía y Redacción", "Tipificación del Ticket", "Cierre y Experiencia del Cliente"]


# ------------------------------------------------------------------ catálogos desde el libro
def _d(v):
    return v.date() if isinstance(v, dt.datetime) else v


def _t(hhmm: Optional[str]):
    if not hhmm:
        return None
    h, m = hhmm.split(":")
    return dt.time(int(h), int(m))


def _num(v) -> str:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip() if v not in (None, "") else ""


def catalogos(wb) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """(agentes{num:{n,t,baja}}, tipificaciones{norm(sub):{sub,catg,sla}}) a partir de las pestañas Agentes y Tipificaciones."""
    agentes: Dict[str, Dict[str, Any]] = {}
    if "Agentes" in wb.sheetnames:
        ws = wb["Agentes"]
        head = [c.value for c in ws[1]]
        ix = {h: i for i, h in enumerate(head)}
        tipo_por_nombre = _tipo_por_nombre(wb)
        for r in ws.iter_rows(min_row=2, values_only=True):
            if "No. de Empleado" not in ix or "Nombre del Agente" not in ix:
                break
            num, nom = _num(r[ix["No. de Empleado"]]), r[ix["Nombre del Agente"]]
            if not num or not nom or num in agentes:
                continue
            nom = str(nom).strip()
            tipo = r[ix["Tipo de Agente"]] if "Tipo de Agente" in ix else None
            tipo = str(tipo).strip() if tipo else tipo_por_nombre.get(nom)
            baja = _d(r[ix["Fecha de Baja"]]) if "Fecha de Baja" in ix and r[ix["Fecha de Baja"]] is not None else None
            agentes[num] = {"n": nom, "t": tipo or "", "baja": baja}
    tipifs: Dict[str, Dict[str, Any]] = {}
    if "Tipificaciones" in wb.sheetnames:
        ws = wb["Tipificaciones"]
        for r in ws.iter_rows(min_row=2, values_only=True):
            if r[1]:
                tipifs.setdefault(validar.norm(r[1]), {"sub": str(r[1]).strip(), "catg": r[0], "sla": r[2]})
    return agentes, tipifs


def _tipo_por_nombre(wb) -> Dict[str, str]:
    """Algunos libros dejan vacío 'Tipo de Agente' en Agentes; el tipo ya viene calculado en KPIs/Tickets."""
    out: Dict[str, str] = {}
    for hoja, col_n, col_t in (("KPIs Diarios", "Nombre del Agente", "Tipo de Agente (auto)"), ("Tickets Diarios", "Nombre del Agente", "Tipo de Agente (auto)")):
        if hoja not in wb.sheetnames:
            continue
        ws = wb[hoja]
        head = [c.value for c in ws[1]]
        if col_n not in head or col_t not in head:
            continue
        i, j = head.index(col_n), head.index(col_t)
        for r in ws.iter_rows(min_row=2, values_only=True):
            if r[i] and r[j] and str(r[i]).strip() not in out:
                out[str(r[i]).strip()] = str(r[j]).strip()
    return out


def _hhmm_celda(v) -> Optional[str]:
    """'HH:MM' de lo que traiga una celda de hora (time, datetime, fracción del día o texto); None si está vacía o no se entiende."""
    if v is None or v == "":
        return None
    if isinstance(v, (dt.datetime, dt.time)):
        return f"{v.hour:02d}:{v.minute:02d}"
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if 0 <= v < 1:
            m = int(round(v * 1440)) % 1440
            return f"{m // 60:02d}:{m % 60:02d}"
        return None
    m = re.match(r"^\s*(\d{1,2}):(\d{2})", str(v))
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m and int(m.group(1)) < 24 and int(m.group(2)) < 60 else None


def _estado_ticket(est, cierre) -> str:
    if cierre is not None or est == "Resuelto":
        return "res"
    if est in ("En Espera", "Escalado"):
        return "pend"
    return "sin"


# ------------------------------------------------------------------ capa guardada
def capa() -> Dict[str, Dict[str, Dict[str, Any]]]:
    """{modulo: {clave: fila}} con lo vigente (lotes aplicados, la carga más reciente gana). Vacía si no hay base."""
    if not db.activo():
        return {}
    out = {}
    for m in ("kpis", "tickets", "calidad", "altas"):
        out[m] = {k: v["datos"] for k, v in store.vigentes_por_clave(m).items()}
    if os.environ.get("BITACORA_TICKETS_DE_LA_BITACORA", "1") != "0":
        out["tickets"] = {}                                                   # parche 19.0.5: los tickets (y por tanto los pendientes) son los de la bitácora; lo cargado al dash ya no los pisa. Nada se borra: =0 lo regresa
    try:                                                                      # las altas del dashboard con lo editado y las bajas de Equipo encima (parche 18.11)
        from app.campanas import conekta
        out["altas"] = conekta.aplicar_altas(out["altas"])
    except Exception:                                                         # noqa: BLE001
        pass
    return out


# ------------------------------------------------------------------ calidad que viene de la retroalimentación individual (parche 18.20)
CLAVE_RETROS_DESDE = "calidad_retros_desde"


def _utc(v) -> Optional[dt.datetime]:
    """datetime (con o sin zona) o texto ISO -> datetime ingenuo en UTC, para comparar capturas de orígenes distintos."""
    if v is None or v == "":
        return None
    if isinstance(v, str):
        try:
            v = dt.datetime.fromisoformat(v)
        except ValueError:
            return None
    if v.tzinfo is not None:
        v = v.astimezone(dt.timezone.utc).replace(tzinfo=None)
    return v


def _retros_desde() -> dt.date:
    """Día en que la retroalimentación individual empezó a contar en el % de calidad. Se fija la primera vez que se usa."""
    v = store.config_vigente(CLAVE_RETROS_DESDE, al=dt.date.max)
    if v:
        try:
            return dt.date.fromisoformat(str(v))
        except ValueError:
            pass
    hoy = dt.date.today()
    store.poner_config(CLAVE_RETROS_DESDE, hoy.isoformat(), "sistema")
    return hoy


def calidad_de_retros(agentes: Dict[str, Dict[str, Any]], cal_capa: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Las evaluaciones de calidad hechas con el formulario individual (retro con Sí/No por criterio) como filas de Calidad Interna, con la misma
    ponderación que la carga masiva. {clave: fila}. Reglas:
      - misma evaluación (agente + ticket + fecha) por las dos vías: cuenta la captura más reciente (la edición de una retro cuenta como captura nueva);
      - una retro anulada no cuenta;
      - mes abierto: cuenta; mes cerrado: solo si se cerró después de que esto empezó y la retro es anterior al cierre (no mueve cifras ya cerradas)."""
    if not db.activo():
        return {}
    from app.bitacora import validar
    retros = store.retros("calidad")
    if not retros:
        return {}
    cerrados, cierres, desde = set(store.meses_cerrados()), store.cierres(), _retros_desde()
    ts_masivo = {k: _utc(v.get("creado_en")) for k, v in store.vigentes_por_clave("calidad").items()}
    out: Dict[str, Dict[str, Any]] = {}
    ts_out: Dict[str, Any] = {}
    for r in sorted(retros, key=lambda x: (x["fecha"], x["id"])):
        d = r["datos"] or {}
        crit, tk = d.get("crit"), d.get("ticket")
        if not isinstance(crit, list) or not tk:
            continue
        emp = str(r["no_empleado"])
        ag = agentes.get(emp)
        if not ag:
            continue
        part = "calex" if ag["t"] == "Experts/SMB" else ("caltc" if ag["t"] == "Tech Champs" else None)
        pesos = validar.PESOS_EXPERTS if part == "calex" else validar.PESOS_TECH
        if part is None or len(crit) != len(pesos):
            continue
        creada, ts = _utc(r.get("creado_en")), None
        ts = _utc(d.get("editado_en")) or creada
        mes = r["fecha"][:7]
        if mes in cerrados:
            ce = _utc(cierres.get(mes))
            if not (ce and ce.date() >= desde and creada and creada <= ce):
                continue
        vals = [None if x is None else bool(x) for x in crit]
        punt = None if any(x is None for x in vals) else round(sum(w for w, x in zip(pesos, vals) if x), 2)
        clave = f"{part}|{r['fecha']}|{emp}|{int(tk)}"
        if clave in ts_out and ts and ts_out[clave] and ts < ts_out[clave]:
            continue                                                                  # dos retros de lo mismo: la más reciente
        m = ts_masivo.get(clave)
        if clave in cal_capa and m and ts and m > ts:
            continue                                                                  # la carga masiva es más nueva que esta retro
        out[clave] = {"part": part, "fecha": r["fecha"], "emp": emp, "nom": ag["n"], "tipo": ag["t"], "tk": int(tk), "c": vals, "punt": punt, "ev": None,
                      "evn": d.get("ev") or d.get("firmante_nombre") or None, "notas": (d.get("coment") or None), "origen": "retro", "retro": r["id"]}
        ts_out[clave] = ts
    return out


def altas_vigentes() -> List[Dict[str, Any]]:
    return sorted(capa().get("altas", {}).values(), key=lambda a: (a["ing"], a["emp"]))


def agentes_con_altas(agentes: Dict[str, Dict[str, Any]], altas: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    out = dict(agentes)
    for a in altas:
        out[a["emp"]] = {"n": a["dn"], "t": a["pos"], "baja": None, "nuevo": a["ing"]}
    return out


# ------------------------------------------------------------------ contexto de validación
def contexto(wb, kpi_rows=None, tk_rows=None, cal_rows=None, hoy: Optional[dt.date] = None, cap=None) -> validar.Contexto:
    """Contexto para validar una carga: catálogos del libro + altas + lo ya cargado (Excel y capa)."""
    hoy = hoy or dt.date.today()
    cap = capa() if cap is None else cap
    from app.bitacora import fuente as _fuente
    base = _fuente.es_base()                                                  # parche 18.19: con la base como fuente el Excel ya no cuenta para lo operativo
    agentes, tipifs = _fuente.catalogos_base() if base else catalogos(wb)
    altas = list(cap.get("altas", {}).values())
    agentes = agentes_con_altas(agentes, altas)
    por_nombre = {a["n"]: k for k, a in agentes.items()}
    ctx = validar.Contexto(hoy, agentes, tipifs, store.meses_cerrados() if db.activo() else [])
    try:                                                                      # parche 18.15: quien se dio de baja desde Equipo se puede volver a dar de alta con su mismo número
        from app.campanas import conekta
        ctx.reingresables = conekta.bajas_vigentes(hoy)
    except Exception:                                                         # noqa: BLE001
        pass
    # existentes en el Excel
    if not base and "KPIs Diarios" in wb.sheetnames:
        _, ix, rows = _hoja(wb, "KPIs Diarios")
        for r in rows:
            if r[ix["Fecha"]] is not None and por_nombre.get(str(r[ix["Nombre del Agente"]]).strip()):
                ctx.kpis_existentes.add((_d(r[ix["Fecha"]]).isoformat(), por_nombre[str(r[ix["Nombre del Agente"]]).strip()]))
    if not base and "Tickets Diarios" in wb.sheetnames:
        _, ix, rows = _hoja(wb, "Tickets Diarios")
        orden = {"res": 0, "sin": 1, "pend": 2}
        for r in rows:
            f = r[ix["Folio de Ticket (Conekta)"]]
            if f in (None, ""):
                continue
            k = _num(f)
            e = _estado_ticket(r[ix["Estatus del Ticket"]], r[ix["Fecha de Cierre"]])
            if orden[e] >= orden.get(ctx.tickets_existentes.get(k, "res"), 0) or k not in ctx.tickets_existentes:
                ctx.tickets_existentes[k] = e
                fc, hc = r[ix["Fecha de Cierre"]], r[ix["Hora de Cierre"]] if "Hora de Cierre" in ix else None
                ctx.tickets_detalle[k] = {"est": r[ix["Estatus del Ticket"]], "fcie": _d(fc).isoformat() if fc is not None else None,
                                          "hcie": _hhmm_celda(hc), "sub": validar.norm(r[ix["Subcategoría de Cierre"]] or ""),
                                          "emp": por_nombre.get(str(r[ix["Nombre del Agente"]]).strip()),
                                          "fpc": _fpc_celda(r[ix["Fecha Primer contacto"]]) if "Fecha Primer contacto" in ix else None}
    for part, hoja in (("calex", "Calidad Interna - Experts"), ("caltc", "Calidad Interna - Tech Champs")):
        if not base and hoja in wb.sheetnames:
            _, ix, rows = _hoja(wb, hoja)
            for r in rows:
                nom = por_nombre.get(str(r[ix["Nombre del Agente"]]).strip())
                if nom and r[ix["Fecha"]] is not None and r[ix["ID de Ticket"]] is not None:
                    ctx.cal_existentes.add((part, _d(r[ix["Fecha"]]).isoformat(), nom, _num(r[ix["ID de Ticket"]])))
    # existentes en la capa
    for d in cap.get("kpis", {}).values():
        ctx.kpis_existentes.add((d["fecha"], d["emp"]))
    for d in cap.get("tickets", {}).values():
        ctx.tickets_existentes[str(d["folio"])] = _estado_ticket(d["est"], d["fcie"])
        ctx.tickets_detalle[str(d["folio"])] = {"est": d["est"], "fcie": d.get("fcie"), "hcie": d.get("hcie"), "sub": validar.norm(d.get("sub") or ""), "emp": d.get("emp"),
                                                "fpc": ((d.get("fpc") or "") + " " + (d.get("hpc") or "")).strip() or None}
    for d in cap.get("calidad", {}).values():
        ctx.cal_existentes.add((d["part"], d["fecha"], d["emp"], str(d["tk"])))
    return ctx


def _fpc_celda(v) -> Optional[str]:
    """'AAAA-MM-DD HH:MM' de una celda de fecha con hora, o None (vacía o texto que no se entiende)."""
    return f"{v.date().isoformat()} {v.hour:02d}:{v.minute:02d}" if isinstance(v, dt.datetime) else None


def _hoja(wb, nombre):
    ws = wb[nombre]
    head = [c.value for c in ws[1]]
    ix, rows = {h: i for i, h in enumerate(head)}, [r for r in ws.iter_rows(min_row=2, values_only=True)]
    if nombre == "Tickets Diarios":                                    # parche 18.29: layout nuevo -> nombres de siempre
        from app.data import pipeline as _p
        return _p.normaliza_tickets(head, ix, rows)
    return head, ix, rows


# ------------------------------------------------------------------ mezcla con las filas del libro
def _fila(head, ix, **vals):
    r = [None] * len(head)
    for k, v in vals.items():
        if k in ix:
            r[ix[k]] = v
    return tuple(r)


def fila_kpi(head, ix, d):
    return _fila(head, ix, **{"Fecha": _dtm(d["fecha"]), "Nombre del Agente": d["nom"], "Tipo de Agente (auto)": d["tipo"], "Calidad (%)": d["cal"],
                              "CSAT (%)": d["cs"], "1ª Respuesta (seg)": d["r1"], "Respuesta Final (min)": d["rf"], "Notas": d.get("notas")})


def _dt_hm(f: Optional[str], h: Optional[str]):
    return dt.datetime.combine(dt.date.fromisoformat(f), _t(h) or dt.time(0, 0)) if f else None


def fila_ticket(head, ix, d):
    """Una fila de «Tickets Diarios». Lleva los valores con los nombres de columna de siempre Y con los del layout nuevo (parche 18.29):
    `_fila` solo llena las columnas que la hoja trae, así sirve para cualquiera de los dos layouts."""
    ini, pc, fin = _dt_hm(d.get("fecha"), d.get("hora")), _dt_hm(d.get("fpc"), d.get("hpc")), _dt_hm(d.get("fcie"), d.get("hcie"))
    # parche 19.0.3: igual que `normaliza_tickets`, la fecha de cierre solo existe si el ticket está Resuelto. En «En Espera» / «Escalado» la fecha que trae la carga es la
    # última actualización (Fecha Fin): sirve para «Respuesta final minutos», pero el ticket sigue pendiente.
    resuelto = str(d.get("est") or "").strip() == "Resuelto"
    fcie_c, hcie_c = (d.get("fcie"), d.get("hcie")) if resuelto else (None, None)
    vals = {"ID de Ticket": d.get("idt"), "Fecha de Llegada del Ticket": _dtm(d.get("flle")), "Hora de Llegada del Ticket": _t(d.get("hlle")),
            "Fecha de Recepción": _dtm(d["fecha"]), "Hora de Recepción": _t(d.get("hora")), "Folio de Ticket (Conekta)": d["folio"],
            "Nombre del Agente": d["nom"], "Tipo de Agente (auto)": d["tipo"], "Subcategoría de Cierre": d["sub"],
            "Categoría (auto)": d.get("catg"), "SLA Esperado (auto)": d.get("sla") or 0, "Estatus del Ticket": d["est"],
            "Fecha de Cierre": _dtm(fcie_c), "Hora de Cierre": _t(hcie_c), "Notas": d.get("notas")}
    vals.update({"Estatus": d["est"], "ID": d["folio"], "Fecha Asignacion": _dtm(d.get("flle") or d.get("fecha")), "Agente": d["nom"], "Fecha inicio": ini,
                 "Fecha Primer contacto": pc, "Fecha Fin": fin, "Hora de asignacion": _t(d.get("hora")), "Fecha de cierre": _dtm(fcie_c),
                 "Hora de cierre": _t(hcie_c), "Tipificacion": d["sub"],
                 "1er contacto en segundos": round((pc - ini).total_seconds()) if ini and pc and pc >= ini else None,
                 "Respuesta final minutos": round((fin - pc).total_seconds() / 60.0, 1) if pc and fin and fin >= pc else None})
    return _fila(head, ix, **vals)


def fila_calidad(head, ix, d, crit):
    vals = {"Fecha": _dtm(d["fecha"]), "Nombre del Agente": d["nom"], "Tipo de Agente (auto)": d["tipo"], "ID de Ticket": d["tk"],
            "Puntaje Ponderado (%)": d["punt"], "Nombre del Evaluador": d.get("evn"), "Notas": d.get("notas")}
    for h, c in zip(crit, d["c"]):
        vals[h] = None if c is None else ("Sí" if c else "No")
    return _fila(head, ix, **vals)


def fusionar(cap: Dict[str, Dict[str, Any]], agentes: Dict[str, Dict[str, Any]],
             kpi: Tuple[list, dict, list], tk: Tuple[list, dict, list], tc: Tuple[list, dict, list], exp: Tuple[list, dict, list]) -> None:
    """Aplica la capa sobre las filas (listas) que ya cargó el pipeline. Modifica las listas en su lugar."""
    por_nombre = {a["n"]: k for k, a in agentes.items()}
    try:                                                                      # parche 18.20: la retro individual de calidad cuenta igual que la carga masiva
        extra = calidad_de_retros(agentes, cap.get("calidad", {}))
    except Exception:                                                         # noqa: BLE001  (un fallo aquí no debe tumbar el cálculo de todo el dash)
        import logging
        logging.getLogger(__name__).exception("No se pudieron leer las retros de calidad; se calcula solo con lo cargado")
        extra = {}
    if extra:
        cap = {**cap, "calidad": {**cap.get("calidad", {}), **extra}}

    # --- KPIs: se quita lo del Excel con la misma fecha+empleado y se agrega lo cargado
    if cap.get("kpis"):
        head, ix, rows = kpi
        claves = {(d["fecha"], d["emp"]) for d in cap["kpis"].values()}
        rows[:] = [r for r in rows if not (r[ix["Fecha"]] is not None and (_d(r[ix["Fecha"]]).isoformat(), por_nombre.get(str(r[ix["Nombre del Agente"]]).strip())) in claves)]
        for d in cap["kpis"].values():
            rows.append(fila_kpi(head, ix, d))
    # --- Tickets: se reemplazan todos los renglones del folio
    if cap.get("tickets"):
        head, ix, rows = tk
        folios = {str(d["folio"]) for d in cap["tickets"].values()}
        rows[:] = [r for r in rows if _num(r[ix["Folio de Ticket (Conekta)"]]) not in folios]
        for d in cap["tickets"].values():
            rows.append(fila_ticket(head, ix, d))
    # --- Calidad
    for part, (head, ix, rows), crit in (("calex", exp, CAL_EXPERTS_HEAD), ("caltc", tc, CAL_TECH_HEAD)):
        sel = [d for d in cap.get("calidad", {}).values() if d["part"] == part]
        if not sel:
            continue
        claves = {(d["fecha"], d["emp"], str(d["tk"])) for d in sel}
        rows[:] = [r for r in rows if not (r[ix["Fecha"]] is not None and (_d(r[ix["Fecha"]]).isoformat(), por_nombre.get(str(r[ix["Nombre del Agente"]]).strip()), _num(r[ix["ID de Ticket"]])) in claves)]
        for d in sel:
            rows.append(fila_calidad(head, ix, d, crit))


def _dtm(iso: Optional[str]):
    return dt.datetime.strptime(iso, "%Y-%m-%d") if iso else None


# ------------------------------------------------------------------ altas: inyección en period_data
def inyectar_altas(result: Dict[str, Any], altas: List[Dict[str, Any]]) -> None:
    """Misma regla que el demo (darAlta): la persona aparece, sin evaluaciones ni tickets, en los periodos desde su ingreso
    (y siempre en el mes / día más reciente). Si ya tiene movimiento en el Excel o en lo cargado, no se duplica."""
    if not altas:
        return
    periods = result.get("periods", {})
    ks = list(periods)
    meses = sorted(k for k in ks if re.match(r"^\d{4}-\d{2}$", k) and periods[k].get("kpis", {}).get("tiene_datos", True) is not False)
    dias = sorted(k for k in ks if re.match(r"^\d{4}-\d{2}-\d{2}$", k))
    lm, ld = (meses[-1] if meses else None), (dias[-1] if dias else None)
    for a in altas:
        im = a["ing"][:7]
        tipo_cal = "Customer Operations" if a["pos"] == "Experts/SMB" else "Tech Champs"
        for k in ks:
            P = periods[k]
            es_mes = bool(re.match(r"^\d{4}-\d{2}$", k))
            if not ((k >= im or k == lm) if es_mes else (k >= a["ing"] or k == ld)):
                continue
            C = P.get("calidad")
            if isinstance(C, dict) and isinstance(C.get("ranking"), list) and not any(r.get("num") == a["emp"] or r.get("nombre") == a["dn"] for r in C["ranking"]):
                C["ranking"].append({"nombre": a["dn"], "tipo": tipo_cal, "score": None, "evals": 0, "sin_eval": 1, "nuevo": a["ing"], "num": a["emp"]})
            Q = P.get("produccion")
            if isinstance(Q, dict) and isinstance(Q.get("agentes"), list) and not any(r.get("num") == a["emp"] or r.get("nombre") == a["dn"] for r in Q["agentes"]):
                Q["agentes"].append({"nombre": a["dn"], "tipo": a["pos"], "tickets": 0, "tickets_dia": None, "dias_activos": 0, "cap_teorica": 32, "util": None,
                                     "baja_desde": None, "nuevo": a["ing"], "num": a["emp"]})
        H = result.setdefault("agentes_horarios", [])
        if not any(h.get("num") == a["emp"] for h in H):
            H.append({"nombre": a["cn"], "num": a["emp"], "entrada": a["ent"], "salida": a["sal"], "comida_ini": a["ci"], "comida_fin": a["cf"], "ingreso": a["ing"], "nuevo": 1})
        N = result.setdefault("agentes_numeros", [])
        if not any(n.get("num") == a["emp"] for n in N):
            N.append({"num": a["emp"], "nombre": a["cn"], "activo": True})


# ------------------------------------------------------------------ PROD (pendientes y cierre) para el cuadro de carga
def prod(tk: Tuple[list, dict, list], agentes: Dict[str, Dict[str, Any]], cerrado_hasta: str) -> Dict[str, Any]:
    """Estado de los folios para que el cuadro de carga reconozca pendientes, 'sin cierre' y ya resueltos:
    pend {folio:[emp,'E'|'W',fecha,hora,sub]}, sin {folio:[emp,fecha,hora,sub]}, res {folio:[emp,fecha,hora,sub]}."""
    head, ix, rows = tk
    por_nombre = {a["n"]: k for k, a in agentes.items()}
    out = {"cerradoHasta": cerrado_hasta, "pend": {}, "sin": {}, "res": {}}
    orden = {"res": 0, "sin": 1, "pend": 2}
    estado: Dict[str, str] = {}
    mixto = set()                                    # con fecha de cierre pero estatus En Espera / Escalado (se avisa, no bloquea)
    for r in rows:
        f = r[ix["Folio de Ticket (Conekta)"]]
        if f in (None, "") or r[ix["Fecha de Recepción"]] is None:
            continue
        k = _num(f)
        e = _estado_ticket(r[ix["Estatus del Ticket"]], r[ix["Fecha de Cierre"]])
        if k in estado and orden[e] < orden[estado[k]]:
            continue
        estado[k] = e
        if e == "res" and r[ix["Fecha de Cierre"]] is not None and r[ix["Estatus del Ticket"]] in ("En Espera", "Escalado"):
            mixto.add(k)
        else:
            mixto.discard(k)
        emp = por_nombre.get(str(r[ix["Nombre del Agente"]]).strip())
        try:
            emp = int(emp) if emp is not None else None
        except ValueError:
            pass
        fecha, hora = _d(r[ix["Fecha de Recepción"]]).isoformat(), r[ix["Hora de Recepción"]]
        hora = f"{hora.hour}:{hora.minute:02d}" if hasattr(hora, "hour") else (str(hora) if hora else "")
        sub = r[ix["Subcategoría de Cierre"]]
        for g in ("pend", "sin", "res"):
            out[g].pop(k, None)
        if e == "pend":
            out["pend"][k] = [emp, "E" if r[ix["Estatus del Ticket"]] == "Escalado" else "W", fecha, hora, sub]
        else:
            out[e][k] = [emp, fecha, hora, sub]
    # en el cuadro solo importan los folios recientes: pend/sin completos; res solo los del último mes capturado
    if out["res"]:
        ult = max(v[1] for v in out["res"].values())
        corte = (dt.date.fromisoformat(ult) - dt.timedelta(days=45)).isoformat()
        out["res"] = {k: v for k, v in out["res"].items() if v[1] >= corte}
    out["mixto"] = len(mixto)
    out["pendTotal"] = len(out["pend"])
    out["pendEsc"] = sum(1 for v in out["pend"].values() if v[1] == "E")
    return out


# ------------------------------------------------------------------ estado para el navegador (se escribe junto a period_data.json)
def escribir_estado(path: str, wb, tk, agentes: Dict[str, Dict[str, Any]], tipifs: Dict[str, Dict[str, Any]]) -> None:
    """Catálogos y estado de folios que usa el cuadro de carga. Se guarda aparte de period_data.json (que sí viaja al navegador)
    porque trae No. de Empleado y folios; solo lo sirve el endpoint /api/bitacora/estado a Q.A. y Supervisor."""
    import json
    import os
    ult = None
    for r in tk[2]:
        f = r[tk[1]["Fecha de Recepción"]]
        if f is not None:
            f = _d(f)
            ult = f if ult is None or f > ult else ult
    est = {
        "agentes": [{"emp": k, "n": a["n"], "t": a["t"], "baja": a["baja"].isoformat() if a.get("baja") else None, "nuevo": a.get("nuevo")}
                    for k, a in sorted(agentes.items(), key=lambda kv: kv[1]["n"])],
        "tipificaciones": [[v["sub"], v["catg"], v["sla"]] for v in tipifs.values()],
        "ultimo_dia": ult.isoformat() if ult else None,
        "prod": prod(tk, agentes, cerrado_hasta()),
    }
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(est, f, ensure_ascii=False, default=str)
    os.replace(tmp, path)


def leer_estado(period_path: str) -> Dict[str, Any]:
    import json
    import os
    p = os.path.join(os.path.dirname(period_path) or ".", "bitacora_estado.json")
    if not os.path.exists(p):
        return {}
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def cerrado_hasta() -> str:
    """Último día del mes cerrado más reciente ('' si no hay)."""
    import calendar
    c = store.meses_cerrados()
    if not c:
        return ""
    y, m = int(c[-1][:4]), int(c[-1][5:7])
    return f"{y}-{m:02d}-{calendar.monthrange(y, m)[1]:02d}"
