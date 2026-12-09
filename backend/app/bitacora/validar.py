"""
Validación en el servidor de las cargas por plantilla (KPIs Diarios, Tickets Diarios, Calidad Interna y Altas de personal).
Es la que manda: el navegador valida primero para mostrar la vista previa, pero al confirmar el servidor vuelve a revisar todo.
Las reglas y los mensajes son los mismos que ve el usuario en el cuadro de carga.
"""
import datetime as dt
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

MESES = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre']
TIPOS_AGENTE = ('Experts/SMB', 'Tech Champs')
PESOS_EXPERTS = [5, 5, 20, 10, 5, 20, 10, 10, 10, 5]
PESOS_TECH = [45, 15, 10, 10, 15, 5]
ESTATUS = ('Resuelto', 'En Espera', 'Escalado')


def norm(s: Any) -> str:
    s = unicodedata.normalize("NFD", str(s if s is not None else ""))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", s).strip().lower()


def tokens(s: Any) -> str:
    return " ".join(sorted(norm(s).split(" ")))


def tc(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s if s is not None else "")).strip()


def _fecha(x: str) -> Optional[dt.date]:
    try:
        return dt.date.fromisoformat(x)
    except ValueError:
        return None


def _hora(x: str) -> Optional[Tuple[int, int]]:
    m = re.match(r"^(\d{1,2}):(\d{2})$", x)
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return None
    return int(m.group(1)), int(m.group(2))


def _hhmm(x: str) -> str:
    h = _hora(x)
    return f"{h[0]:02d}:{h[1]:02d}" if h else ""


def _num(x: str) -> Optional[float]:
    return float(x) if re.match(r"^-?\d+(\.\d+)?$", x.strip()) else None


def _sino(x: str) -> Optional[bool]:
    k = norm(x)
    return True if k == "si" else (False if k == "no" else None)


def fmt(d: dt.date) -> str:
    return f"{d.day} {MESES[d.month - 1][:3]} {d.year}"


class Contexto:
    """Lo que la validación necesita saber del sistema.
    agentes: {no_empleado(str): {"n": nombre, "t": tipo, "baja": date|None}}
    tipificaciones: {norm(subcategoria): {"sub","catg","sla"}}
    cerrados: {"AAAA-MM"}; hoy: date
    kpis_existentes: {(fecha_iso, emp)}; tickets_existentes: {folio: "pend"|"sin"|"res"}; cal_existentes: {(part, fecha_iso, emp, tk)}
    """
    def __init__(self, hoy, agentes, tipificaciones, cerrados, kpis_existentes=None, tickets_existentes=None, cal_existentes=None):
        self.hoy, self.agentes, self.tipificaciones, self.cerrados = hoy, agentes, tipificaciones, set(cerrados)
        self.kpis_existentes = kpis_existentes or set()
        self.tickets_existentes = tickets_existentes or {}
        self.tickets_detalle: Dict[str, Dict[str, Any]] = {}  # parche 18.19: {folio: {est, fcie, hcie, sub, emp}} de lo ya cargado, para distinguir una reapertura o un cambio de una repetida idéntica
        self.cal_existentes = cal_existentes or set()
        self.reingresables: set = set()                      # No. de empleado de Conekta dados de baja desde Equipo: se pueden volver a dar de alta con el mismo número

    def mes_cerrado(self, f: dt.date) -> bool:
        return f"{f.year}-{f.month:02d}" in self.cerrados


def _buscar_por_nombre(ctx: Contexto, nombre: str):
    n, t = norm(nombre), tokens(nombre)
    ex = [k for k, a in ctx.agentes.items() if norm(a["n"]) == n]
    if len(ex) == 1:
        return ex[0], False
    if len(ex) > 1:
        return None, True
    orden = [k for k, a in ctx.agentes.items() if tokens(a["n"]) == t]
    if len(orden) == 1:
        return orden[0], False
    return None, len(orden) > 1


# ------------------------------------------------------------------ KPIs Diarios
def validar_kpis(filas: List[Dict[str, Any]], ctx: Contexto) -> List[Dict[str, Any]]:
    out, seen = [], {}
    for i, raw in enumerate(filas):
        v = {k: tc(raw.get(k)) for k in ("fecha", "emp", "nom", "cal", "cs", "r1", "rf", "notas")}
        for k in ("cal", "cs", "r1", "rf"):
            v[k] = re.sub(r"\s*%$", "", v[k])
        o = {"n": raw.get("_fila") or i + 2, "v": v, "er": [], "av": [], "st": "ok", "datos": None}
        er, av = o["er"], o["av"]
        ag = ctx.agentes.get(v["emp"]) if v["emp"] else None
        f = None
        if not v["fecha"]:
            er.append("Falta Fecha")
        else:
            f = _fecha(v["fecha"])
            if f is None or not re.match(r"^\d{4}-\d{2}-\d{2}$", v["fecha"]):
                er.append(f'Fecha debe ir como AAAA-MM-DD (llegó "{v["fecha"]}")'); f = None
            elif f > ctx.hoy:
                er.append("Fecha es futura")
            elif ctx.mes_cerrado(f):
                er.append(f"El mes de {MESES[f.month - 1]} está cerrado; pide a Q.A. que lo reabra")
        if not v["emp"]:
            er.append("Falta No. de Empleado")
        elif not ag:
            er.append(f'El No. de Empleado {v["emp"]} no está en el catálogo de Agentes')
        else:
            if ag["t"] not in TIPOS_AGENTE:
                er.append(f'{ag["n"]} es {ag["t"]}: no aplica a KPIs Diarios')
            elif ag.get("baja") and f and f > ag["baja"]:
                er.append(f'{ag["n"]} está dado de baja desde el {fmt(ag["baja"])}')
            if v["nom"] and norm(v["nom"]) != norm(ag["n"]) and tokens(v["nom"]) != tokens(ag["n"]):
                av.append(f'El nombre del archivo ("{v["nom"]}") no coincide; se usa el del catálogo')
        for k, nombre, mx, aviso, txt in (("cal", "Calidad (%)", 100, None, None), ("cs", "CSAT (%)", 100, None, None),
                                          ("r1", "1ª Respuesta (seg)", None, 600, "muy por arriba de lo habitual"),
                                          ("rf", "Respuesta Final (min)", None, 120, "muy por arriba de lo habitual")):
            if v[k] == "":
                if k in ("r1", "rf"):                                    # parche 18.29: salen de «Tickets Diarios» (Primer contacto y Fin); capturarlos aquí es opcional
                    continue
                er.append(f"Falta {nombre}"); continue
            n = _num(v[k])
            if n is None:
                er.append(f'{nombre} debe ser un número (llegó "{v[k]}")')
            elif n < 0 or (mx is not None and n > mx):
                er.append(f"{nombre} fuera de rango: {n:g}")
            elif aviso and n > aviso:
                av.append(f"{nombre} de {n:g}: {txt}. Revisa que sea correcto")
        if f and ag and v["emp"]:
            k = (f.isoformat(), v["emp"])
            if k in seen:
                er.append(f"Repetida en el archivo: ya viene en la fila {seen[k]}")
            else:
                seen[k] = o["n"]
        o["st"] = "error" if er else ("aviso" if av else "ok")
        if not er and f and (f.isoformat(), v["emp"]) in ctx.kpis_existentes:
            o["st"] = "existe"; o["er"] = ["Ya está cargada en KPIs Diarios"]
        if not er:
            o["datos"] = {"fecha": f.isoformat(), "emp": v["emp"], "nom": ag["n"], "tipo": ag["t"], "cal": _num(v["cal"]), "cs": _num(v["cs"]),
                          "r1": _num(v["r1"]), "rf": _num(v["rf"]), "notas": v["notas"] or None}
            o["clave"] = f'{f.isoformat()}|{v["emp"]}'
        out.append(o)
    return out


# ------------------------------------------------------------------ Tickets Diarios
_RE_ISO = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:[ T](\d{1,2}:\d{2})(?::\d{2})?)?$")
_RE_LAT = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})(?:\s+(\d{1,2}:\d{2})(?::\d{2})?)?$")
# Cómo se llamaban las columnas de siempre vs. las del reporte de Conekta (parche 18.29): solo para que los mensajes hablen el idioma de la plantilla
_NOMBRES_NUEVOS = (("Fecha de Llegada del Ticket", "Fecha Asignacion"), ("Hora de Recepción", "la hora de Fecha inicio"), ("Fecha de Recepción", "Fecha inicio"),
                   ("Hora de Cierre", "la hora de Fecha Fin"), ("Fecha de Cierre", "Fecha Fin"), ("Folio de Ticket (Conekta)", "ID"),
                   ("Subcategoría de Cierre", "Tipificacion"), ("Estatus del Ticket", "Estatus"), ("la recepción", "el inicio"), ("el cierre", "el cierre"))


def _fh(x: Any) -> Tuple[str, str]:
    """'2026-11-23 08:15' / '23/11/2026 08:15' / '2026-11-23' -> ('2026-11-23', '08:15'). Lo que no se entiende vuelve tal cual para que la validación lo marque."""
    t = tc(x)
    m = _RE_ISO.match(t)
    if m:
        return m.group(1), m.group(2) or ""
    m = _RE_LAT.match(t)
    if m:
        return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}", m.group(4) or ""
    return t, ""


def tickets_a_claves_de_siempre(raw: Dict[str, Any], ctx: "Contexto") -> Tuple[Dict[str, Any], bool, Optional[str]]:
    """El reporte de Conekta trae Estatus, ID, Fecha Asignacion, Agente (nombre), Fecha inicio, Fecha Primer contacto, Fecha Fin y Tipificacion (fecha y hora juntas).
    Lo traduce a las claves con las que trabaja el resto (fecha/hora, fcie/hcie, folio, emp, sub, est) y agrega fpc/hpc. Devuelve (fila, es_layout_nuevo, error_de_agente)."""
    if not any(k in raw for k in ("ini", "fin", "fpc")):
        return raw, False, None
    r = dict(raw)
    r["fecha"], r["hora"] = _fh(raw.get("ini"))
    r["fcie"], r["hcie"] = _fh(raw.get("fin"))
    r["fpc"], r["hpc"] = _fh(raw.get("fpc"))
    r["flle"], r["hlle"] = _fh(raw.get("flle"))[0], ""
    err = None
    if not tc(raw.get("emp")) and tc(raw.get("nom")):
        emp, amb = _buscar_por_nombre(ctx, tc(raw.get("nom")))
        if emp:
            r["emp"] = emp
        else:
            err = (f'El nombre "{tc(raw.get("nom"))}" coincide con más de un agente; usa el nombre completo del catálogo' if amb
                   else f'El agente "{tc(raw.get("nom"))}" no está en el catálogo de Agentes')
    return r, True, err


def validar_tickets(filas: List[Dict[str, Any]], ctx: Contexto) -> List[Dict[str, Any]]:
    out, seen = [], {}
    for i, raw in enumerate(filas):
        raw, nuevo, err_agente = tickets_a_claves_de_siempre(raw, ctx)
        v = {k: tc(raw.get(k)) for k in ("flle", "hlle", "fecha", "hora", "folio", "emp", "nom", "sub", "est", "fcie", "hcie", "fpc", "hpc")}
        o = {"n": raw.get("_fila") or i + 2, "v": v, "er": [], "av": [], "st": "ok", "datos": None}
        er, av = o["er"], o["av"]
        previo = ctx.tickets_existentes.get(v["folio"]) if v["folio"] else None
        ag = ctx.agentes.get(v["emp"]) if v["emp"] else None
        fechas = {}
        for k, nombre, req, cerr in (("flle", "Fecha de Llegada del Ticket", True, False), ("fecha", "Fecha de Recepción", True, True), ("fcie", "Fecha de Cierre", False, True)):
            x = v[k]
            if x == "":
                if req and not (k == "flle" and (nuevo or previo in ("pend", "sin"))):
                    er.append(f"Falta {nombre}")
                continue
            f = _fecha(x) if re.match(r"^\d{4}-\d{2}-\d{2}$", x) else None
            if f is None:
                er.append(f'{nombre} debe ir como AAAA-MM-DD (llegó "{x}")'); continue
            fechas[k] = f
            if f > ctx.hoy:
                er.append(f"{nombre} es futura")
            elif k == "fecha" and ctx.mes_cerrado(f) and previo not in ("pend",):
                er.append(f"El mes de {MESES[f.month - 1]} está cerrado; pide a Q.A. que lo reabra")
        for k, nombre, req in (("hlle", "Hora de Llegada del Ticket", True), ("hora", "Hora de Recepción", True), ("hcie", "Hora de Cierre", False)):
            x = v[k]
            if x == "":
                if req and not (k == "hlle" and (nuevo or previo in ("pend", "sin"))):
                    er.append(f"Falta {nombre}")
            elif _hora(x) is None:
                er.append(f'{nombre} debe ir como HH:MM en 24 horas (llegó "{x}")')
        if v["folio"] == "":
            er.append("Falta Folio de Ticket (Conekta)")
        elif not re.match(r"^\d+$", v["folio"]):
            er.append(f'Folio de Ticket (Conekta) debe ser un número entero (llegó "{v["folio"]}")')
        if not v["emp"]:
            er.append(err_agente or ("Falta Agente" if nuevo else "Falta No. de Empleado"))
        elif not ag:
            er.append(f'El No. de Empleado {v["emp"]} no está en el catálogo de Agentes')
        elif ag["t"] not in TIPOS_AGENTE:
            er.append(f'{ag["n"]} es {ag["t"]}: no aplica a Tickets Diarios')
        elif ag.get("baja") and "fecha" in fechas and fechas["fecha"] > ag["baja"]:
            er.append(f'Dado de baja el {fmt(ag["baja"])}')
        tip = None
        if v["sub"] == "":
            er.append("Falta Subcategoría de Cierre")
        else:
            tip = ctx.tipificaciones.get(norm(v["sub"]))
            if not tip:
                av.append(f'La subcategoría "{v["sub"]}" no está en el catálogo de Tipificaciones; se carga sin categoría ni SLA')
        if v["est"] == "":
            er.append("Falta Estatus del Ticket")
        elif v["est"] not in ESTATUS:
            er.append("Estatus del Ticket: usa uno de " + ", ".join(ESTATUS))
        def _dt(f, h):
            hh = _hora(h)
            return (f, hh) if f and hh else None
        ll, rc, ci = _dt(fechas.get("flle"), v["hlle"]), _dt(fechas.get("fecha"), v["hora"]), _dt(fechas.get("fcie"), v["hcie"])
        if ll and rc and ll > rc:
            er.append("La recepción es anterior a la llegada del ticket")
        if rc and ci and ci < rc:
            er.append("El cierre es anterior a la recepción")
        pcf = _fecha(v["fpc"]) if re.match(r"^\d{4}-\d{2}-\d{2}$", v["fpc"]) else None
        if v["fpc"] and pcf is None:
            er.append(f'Fecha Primer contacto debe ir como AAAA-MM-DD HH:MM (llegó "{v["fpc"]}")')
        elif pcf is not None:
            if not _hora(v["hpc"]):
                er.append("Fecha Primer contacto debe traer fecha y hora")
            elif pcf > ctx.hoy:
                er.append("Fecha Primer contacto es futura")
            else:
                pc = (pcf, _hora(v["hpc"]))
                if rc and pc < rc:
                    er.append("El primer contacto es anterior al inicio del ticket")
                if ci and ci < pc:
                    er.append("El cierre es anterior al primer contacto")
        elif nuevo and ci and v["est"] == "Resuelto":
            av.append("Sin Fecha Primer contacto: este ticket no cuenta para 1ª Respuesta ni Respuesta Final")
        if v["est"] == "Resuelto" and (not v["fcie"] or not v["hcie"]):
            er.append("Un ticket Resuelto necesita fecha y hora de cierre")
        elif v["est"] in ("En Espera", "Escalado") and v["fcie"]:
            av.append(f'Trae fecha de cierre pero su estatus es {v["est"]}; se tomaría como cerrado. Revisa el estatus')
        if ag and v["nom"] and norm(v["nom"]) != norm(ag["n"]) and tokens(v["nom"]) != tokens(ag["n"]):
            av.append(f'El nombre del archivo ("{v["nom"]}") no coincide; se usa el del catálogo')
        kk = (v["folio"], norm(v["sub"]))
        if v["folio"] and v["sub"]:
            if kk in seen:
                av.append(f"Parece repetida: ya viene en la fila {seen[kk]}")
            else:
                seen[kk] = o["n"]
        existe = False
        if not er and previo == "res":                   # parche 18.19: la última carga de un folio manda; solo es «ya cargada» si no cambia nada
            nuevo_d = {"est": v["est"], "fcie": fechas["fcie"].isoformat() if "fcie" in fechas else None, "hcie": _hhmm(v["hcie"]) or None,
                       "sub": norm(tip["sub"] if tip else v["sub"]), "emp": v["emp"], "fpc": (v["fpc"] + " " + _hhmm(v["hpc"])).strip() or None}
            det = ctx.tickets_detalle.get(v["folio"])
            if v["est"] in ("En Espera", "Escalado") and not v["fcie"]:
                av.append(f'Reabre un ticket que estaba Resuelto: pasa a {v["est"]} y vuelve a contarse como pendiente')
            elif det is not None:
                dif = [n for k, n in (("est", "estatus"), ("fcie", "fecha de cierre"), ("hcie", "hora de cierre"), ("sub", "subcategoría"), ("emp", "agente"),
                                      ("fpc", "primer contacto")) if (det.get(k) or None) != (nuevo_d[k] or None)]
                if dif:
                    av.append("Actualiza un ticket ya cargado (cambia: " + ", ".join(dif) + ")")
                else:
                    existe = True
            else:
                existe = True
        if nuevo:
            def _n(m):
                for a_, b_ in _NOMBRES_NUEVOS:
                    m = m.replace(a_, b_)
                return m
            o["er"], o["av"] = [_n(m) for m in er], [_n(m) for m in av]
            er, av = o["er"], o["av"]
        o["st"] = "error" if er else ("aviso" if av else "ok")
        o["previo"] = previo
        if existe:
            o["st"] = "existe"; o["er"] = ["Ya está cargada en Tickets Diarios"]
        if not er:
            o["datos"] = {"flle": fechas["flle"].isoformat() if "flle" in fechas else None, "hlle": _hhmm(v["hlle"]) or None,
                          "fecha": fechas["fecha"].isoformat(), "hora": _hhmm(v["hora"]), "folio": int(v["folio"]), "emp": v["emp"],
                          "nom": ag["n"], "tipo": ag["t"], "sub": (tip["sub"] if tip else v["sub"]), "catg": tip["catg"] if tip else None,
                          "sla": tip["sla"] if tip else None, "est": v["est"],
                          "fcie": fechas["fcie"].isoformat() if "fcie" in fechas else None, "hcie": _hhmm(v["hcie"]) or None,
                          "fpc": pcf.isoformat() if pcf else None, "hpc": _hhmm(v["hpc"]) or None}
            o["clave"] = v["folio"]
        out.append(o)
    return out


# ------------------------------------------------------------------ Calidad Interna
def validar_calidad(filas: List[Dict[str, Any]], part: str, ctx: Contexto) -> List[Dict[str, Any]]:
    """part: 'calex' (Experts/SMB, 10 criterios) o 'caltc' (Tech Champs, 6 criterios). Cada fila trae c1..cN como Sí/No."""
    pesos = PESOS_EXPERTS if part == "calex" else PESOS_TECH
    tipo_ok = "Experts/SMB" if part == "calex" else "Tech Champs"
    hoja = "Experts/SMB" if part == "calex" else "Tech Champs"
    out, seen = [], {}
    for i, raw in enumerate(filas):
        v = {k: tc(raw.get(k)) for k in ("fecha", "emp", "nom", "tk", "ev", "notas")}
        crit = [tc(raw.get(f"c{j + 1}")) for j in range(len(pesos))]
        o = {"n": raw.get("_fila") or i + 2, "v": v, "er": [], "av": [], "st": "ok", "datos": None, "part": part}
        er, av = o["er"], o["av"]
        ag = ctx.agentes.get(v["emp"]) if v["emp"] else None
        f = None
        if not v["fecha"]:
            er.append("Falta Fecha")
        else:
            f = _fecha(v["fecha"]) if re.match(r"^\d{4}-\d{2}-\d{2}$", v["fecha"]) else None
            if f is None:
                er.append(f'Fecha debe ir como AAAA-MM-DD (llegó "{v["fecha"]}")')
            elif f > ctx.hoy:
                er.append("Fecha es futura"); f = None
            elif ctx.mes_cerrado(f):
                er.append(f"El mes de {MESES[f.month - 1]} está cerrado; pide a Q.A. que lo reabra"); f = None
        if not v["emp"]:
            er.append("Falta No. de Empleado")
        elif not ag:
            er.append(f'El No. de Empleado {v["emp"]} no está en el catálogo de Agentes')
        elif ag["t"] != tipo_ok:
            extra = f". Va en la hoja {ag['t']}" if ag["t"] in TIPOS_AGENTE else ""
            er.append(f'{ag["n"]} es {ag["t"]}: no aplica a Calidad Interna · {hoja}{extra}')
        elif ag.get("baja") and f and f > ag["baja"]:
            er.append(f'Dado de baja el {fmt(ag["baja"])}')
        if not v["tk"]:
            er.append("Falta ID de Ticket")
        elif not re.match(r"^\d+$", v["tk"]):
            er.append(f'ID de Ticket debe ser un número entero (llegó "{v["tk"]}")')
        vals: List[Optional[bool]] = []
        for j, x in enumerate(crit):
            if x == "":
                vals.append(None)
            else:
                b = _sino(x)
                if b is None:
                    er.append(f'Criterio {j + 1} debe ser Sí o No (llegó "{x}")')
                vals.append(b)
        if all(x is not None for x in vals) and not er:
            pass
        elif not er and any(x is None for x in vals):
            av.append("Faltan criterios por calificar; el puntaje queda en blanco")
        evn = None
        if not v["ev"]:
            er.append("Falta No. de Empleado del Evaluador")
        elif v["ev"] not in ctx.agentes:
            er.append(f'El No. de Empleado {v["ev"]} no está en el catálogo de Agentes')
        else:
            evn = ctx.agentes[v["ev"]]["n"]
        k = (part, f.isoformat() if f else "", v["emp"], v["tk"])
        if f and v["emp"] and v["tk"]:
            if k in seen:
                av.append(f"Parece repetida: ya viene en la fila {seen[k]}")
            else:
                seen[k] = o["n"]
        o["st"] = "error" if er else ("aviso" if av else "ok")
        if not er and k in ctx.cal_existentes:
            o["st"] = "existe"; o["er"] = ["Ya está cargada en Calidad Interna"]
        if not er:
            punt = None if any(x is None for x in vals) else round(sum(w for w, x in zip(pesos, vals) if x), 2)
            o["datos"] = {"part": part, "fecha": f.isoformat(), "emp": v["emp"], "nom": ag["n"], "tipo": ag["t"], "tk": int(v["tk"]),
                          "c": vals, "punt": punt, "ev": v["ev"], "evn": evn, "notas": v["notas"] or None}
            o["clave"] = f'{part}|{f.isoformat()}|{v["emp"]}|{v["tk"]}'
        out.append(o)
    return out


# ------------------------------------------------------------------ Altas de personal
def _posicion(s: str) -> Optional[str]:
    k = norm(s)
    if re.match(r"^(experts?( ?/? ?smb)?|customer operations|customer ops|co)$", k):
        return "Experts/SMB"
    if re.match(r"^(tech ?champs?|tc)$", k):
        return "Tech Champs"
    return None


def _fecha_alta(s: str) -> Any:
    s = tc(s)
    if s == "":
        return None
    if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return _fecha(s) or False
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", s)
    if m:
        try:
            return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return False
    return False


def _min(s: str) -> Any:
    s = tc(s)
    if s == "":
        return None
    h = _hora(s)
    return h[0] * 60 + h[1] if h else False


def _clk(m: int) -> str:
    return f"{m // 60:02d}:{m % 60:02d}"


def _nombre_ok(s: str) -> bool:
    return bool(re.match(r"^[A-Za-zÁÉÍÓÚÜÑáéíóúüñ][A-Za-zÁÉÍÓÚÜÑáéíóúüñ' .-]*$", s))


def nombre_catalogo(a: Dict[str, Any]) -> str:
    """Como queda en la bitácora: apellido paterno, materno y nombres, sin comas."""
    return " ".join(x for x in (a["pat"], a["mat"], a["nom"]) if x)


def nombre_dashboard(a: Dict[str, Any]) -> str:
    """Como se ve en las pestañas del dashboard: nombres, paterno y materno."""
    return " ".join(x for x in (a["nom"], a["pat"], a["mat"]) if x)


def validar_altas(filas: List[Dict[str, Any]], ctx: Contexto) -> List[Dict[str, Any]]:
    out, seen = [], {}
    for i, raw in enumerate(filas):
        v = {k: tc(raw.get(k)) for k in ("emp", "pat", "mat", "nom", "pos", "ing", "ent", "sal", "ci", "cf", "camp")}
        o = {"n": raw.get("_fila") or i + 2, "v": v, "er": [], "av": [], "st": "ok", "datos": None}
        er, av = o["er"], o["av"]
        if not v["emp"]:
            er.append("Falta el No. de empleado")
        elif not re.match(r"^\d{3,12}$", v["emp"]):
            er.append("No. de empleado: solo dígitos (de 3 a 12)")
        elif v["emp"] in ctx.agentes and v["emp"] not in ctx.reingresables:
            er.append("No. de empleado ya existe: " + ctx.agentes[v["emp"]]["n"])
        elif v["emp"] in seen:
            er.append(f"No. de empleado repetido en el archivo (fila {seen[v['emp']]})")
        else:
            seen[v["emp"]] = o["n"]
            if v["emp"] in ctx.reingresables:
                av.append("Estaba dado de baja: se vuelve a dar de alta y lo que captures ahora (nombre, horario, comida) sustituye lo anterior")
        if not v["pat"]:
            er.append("Falta el apellido paterno")
        elif not _nombre_ok(v["pat"]):
            er.append("Apellido paterno: solo letras")
        if v["mat"] and not _nombre_ok(v["mat"]):
            er.append("Apellido materno: solo letras")
        if not v["nom"]:
            er.append("Faltan los nombres")
        elif not _nombre_ok(v["nom"]):
            er.append("Nombres: solo letras")
        pos = _posicion(v["pos"])
        if not v["pos"]:
            er.append("Falta la posición")
        elif not pos:
            er.append("Posición: usa Experts/SMB o Tech Champs")
        ing = _fecha_alta(v["ing"])
        if ing is None:
            er.append("Falta la fecha de ingreso")
        elif ing is False:
            er.append("Fecha de ingreso: usa AAAA-MM-DD o DD/MM/AAAA")
        elif ing < dt.date(2020, 1, 1) or ing > ctx.hoy + dt.timedelta(days=60):
            er.append("Fecha de ingreso fuera de rango")
        elif ctx.mes_cerrado(ing):
            er.append(f"El mes de {MESES[ing.month - 1]} está cerrado")
        else:
            if ing.weekday() >= 5:
                av.append(f"El ingreso cae en fin de semana ({fmt(ing)}); revisa la fecha")
            if ing < ctx.hoy - dt.timedelta(days=7):
                av.append("Ingreso hace más de una semana: su historial empieza hoy, no se reconstruyen los días anteriores")
        ent, sal, ci, cf = _min(v["ent"]), _min(v["sal"]), _min(v["ci"]), _min(v["cf"])
        salf = cff = None
        if ent is None:
            er.append("Falta la hora de entrada")
        elif ent is False:
            er.append("Hora de entrada: formato HH:MM (24 h)")
        if sal is False:
            er.append("Hora de salida: formato HH:MM (24 h)")
        elif ent not in (None, False):
            salf = ent + 540 if sal is None else sal
            if sal is not None and sal <= ent:
                er.append("La salida debe ser después de la entrada"); salf = None
            elif salf >= 1440:
                er.append("La salida debe ser el mismo día"); salf = None
            else:
                j = salf - ent
                if j < 360 or j > 720:
                    av.append(f"Jornada de {j // 60}:{j % 60:02d} horas: revisa el horario")
        if ci is False:
            er.append("Inicio de comida: formato HH:MM (24 h)")
        if cf is False:
            er.append("Fin de comida: formato HH:MM (24 h)")
        if ci is None and cf not in (None, False):
            er.append("Pon también el inicio de comida")
        if ci not in (None, False) and cf is not False:
            cff = ci + 60 if cf is None else cf
            if cff <= ci:
                er.append("El fin de comida debe ser después del inicio"); cff = None
            elif ent not in (None, False) and salf is not None and (ci < ent or cff > salf):
                er.append("La comida debe caer dentro del turno")
        if v["camp"] and norm(v["camp"]) != "conekta":
            er.append("Por ahora solo Conekta")
        if not er:
            a = {"emp": v["emp"], "pat": v["pat"], "mat": v["mat"], "nom": v["nom"], "pos": pos}
            tk = tokens(nombre_catalogo(a))
            dup = [k for k, g in ctx.agentes.items() if tokens(g["n"]) == tk or tokens(g["n"]) == tokens(nombre_dashboard(a))]
            if dup:
                av.append(f"Ya hay alguien con ese nombre (No. {dup[0]}). Revisa que no sea un duplicado")
        o["st"] = "error" if er else ("aviso" if av else "ok")
        if not er:
            a = {"emp": v["emp"], "pat": v["pat"], "mat": v["mat"], "nom": v["nom"], "pos": pos, "ing": ing.isoformat(),
                 "ent": _clk(ent), "sal": _clk(salf), "ci": _clk(ci) if ci is not None else None, "cf": _clk(cff) if cff is not None else None, "camp": "Conekta"}
            a["cn"], a["dn"] = nombre_catalogo(a), nombre_dashboard(a)
            o["datos"], o["clave"] = a, v["emp"]
        out.append(o)
    return out


def conteo(res: List[Dict[str, Any]], dup: str = "omitir", err: str = "buenas") -> Dict[str, Any]:
    """Mismo conteo que el cuadro de carga: listas, avisos, ya existen, errores y cuántas se cargarán (o por qué se bloquea)."""
    c = {"all": len(res), "ok": 0, "aviso": 0, "existe": 0, "error": 0}
    for r in res:
        c[r["st"]] += 1
    carg = c["ok"] + c["aviso"] + (c["existe"] if dup == "actualizar" else 0)
    bloq = ""
    if dup == "detener" and c["existe"] > 0:
        bloq = f'La carga se detiene: {c["existe"]} filas ya existen (así lo elegiste en las opciones).'
    if not bloq and err == "nada" and c["error"] > 0:
        bloq = "No se carga nada mientras haya filas con error (así lo elegiste en las opciones)."
    if not bloq and carg == 0:
        bloq = "No hay filas nuevas para cargar."
    c["carg"], c["bloq"] = (0 if bloq else carg), bloq
    return c
