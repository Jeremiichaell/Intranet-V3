"""
Validación en el servidor del alta de una campaña (definición + layout de personal) y de las bajas. Mismo estilo y mismos mensajes que las altas de personal
de Conekta (app/bitacora/validar.py): el navegador solo muestra lo que el servidor devuelve, y al confirmar el servidor vuelve a revisar todo.

Rol y posición son cosas distintas (parche 18.6):
    Rol        Agente | Team Leader | Supervisor. Define permisos (quién marca en Auxiliares, quién ve y modifica la campaña). «Administrativo» no se da de
               alta aquí: es del grupo Liderazgo y administración.
    Posición   solo para Agentes y propia de cada campaña (por ejemplo «Cobranza», «Atención»). Si la campaña no define posiciones, el layout no la pide.

Columnas del layout (la plantilla Excel las trae en este orden):
    emp  No. de Empleado   pat  Apellido paterno   mat  Apellido materno   nom  Nombre(s)   ing  Fecha de ingreso   rol  Rol
    pos  Posición (agentes)   mail  Correo (Team Leader y Supervisor)   ent  Hora de entrada   sal  Hora de salida   ci  Inicio de comida   cf  Fin de comida
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Dict, List, Optional, Tuple

from app.bitacora import validar as V
from app.campanas import store
from app.guardias import agentes as agentes_mod

COLUMNAS = ("emp", "pat", "mat", "nom", "ing", "rol", "pos", "pos2", "pos3", "mail", "ent", "sal", "ci", "cf")
ENCABEZADOS = {
    "emp": ["no. de empleado", "no de empleado", "numero de empleado", "num empleado", "empleado"],
    "pat": ["apellido paterno", "paterno"],
    "mat": ["apellido materno", "materno"],
    "nom": ["nombre(s)", "nombres", "nombre"],
    "ing": ["fecha de ingreso", "ingreso"],
    "rol": ["rol", "tipo de usuario"],
    "pos": ["posicion", "posición", "puesto", "cargo", "posicion (principal)", "posición (principal)"],
    "pos2": ["posicion 2", "posición 2"],
    "pos3": ["posicion 3", "posición 3"],
    "mail": ["correo", "correo electronico", "correo electrónico", "email", "e-mail"],
    "ent": ["hora de entrada", "entrada"],
    "sal": ["hora de salida", "salida"],
    "ci": ["inicio de comida", "comida inicio", "inicio comida"],
    "cf": ["fin de comida", "comida fin", "fin comida"],
    "rep": ["reporta a", "reporta a (no. de empleado)", "jefe", "jefe directo"],        # ya no se usa: se lee y se ignora para no romper plantillas viejas
    "camp": ["campana", "campaña"],                                                      # la plantilla nueva la trae llena; se ignora
}
RESERVADAS_POS = {"agente", "team leader", "supervisor", "administrativo", "teamleader", "lider"}
_MAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")


def clave_columna(encabezado: Any) -> Optional[str]:
    h = V.norm(encabezado)
    for k, alias in ENCABEZADOS.items():
        if h in [V.norm(a) for a in alias]:
            return k
    return None


_HORA_FLEX = re.compile(r"^(\d{1,2}):(\d{2})(?::\d{2}(?:\.\d+)?)?\s*([ap])?\.?\s*(m)?\.?$", re.I)


def hhmm_flex(x: Any) -> str:
    """Lleva una hora capturada a HH:MM: acepta «9:00», «09:00:00» (Excel suele agregar los segundos) y «9:00 a. m.» / «3:00 PM».
    Si no se entiende la deja como viene para que la validación avise el formato."""
    s = V.tc(x)
    m = _HORA_FLEX.match(s)
    if not m:
        return s
    h, mi = int(m.group(1)), int(m.group(2))
    if m.group(3):                                                       # 12 horas con a. m. / p. m.
        if not 1 <= h <= 12:
            return s
        h = (h % 12) + (12 if m.group(3).lower() == "p" else 0)
    if h > 23 or mi > 59:
        return s
    return f"{h:02d}:{mi:02d}"


def _rol(s: str) -> Optional[str]:
    k = V.norm(s)
    if k in ("", "agente", "agent", "asesor", "ejecutivo"):
        return "agente"
    if k in ("team leader", "teamleader", "tl", "lider de equipo", "lider", "team lead"):
        return "team_leader"
    if k in ("supervisor", "sup", "supervisora"):
        return "supervisor"
    if k in ("administrativo", "administrativa", "admin"):
        return "administrativo"
    return None


def posiciones_de(raw: Any) -> List[str]:
    """Lista de posiciones desde una lista o un texto separado por comas o punto y coma."""
    if raw is None:
        return []
    items = raw if isinstance(raw, (list, tuple)) else re.split(r"[;,]", str(raw))
    out: List[str] = []
    for x in items:
        t = V.tc(x)
        if t and t.lower() not in [o.lower() for o in out]:
            out.append(t)
    return out


# ------------------------------------------------------------------ definición de la campaña
def _bool(x: Any) -> bool:
    return x is True or str(x).strip().lower() in ("1", "true", "si", "sí", "on")


def validar_campana(raw: Dict[str, Any], hoy: dt.date, existentes: Optional[set] = None) -> Tuple[List[str], List[str], Optional[Dict[str, Any]]]:
    """(errores, avisos, datos normalizados o None)."""
    er: List[str] = []
    av: List[str] = []
    nombre = V.tc(raw.get("nombre"))
    cliente = V.tc(raw.get("cliente"))
    tipo = V.tc(raw.get("tipo")).upper() or "CC"
    desc = V.tc(raw.get("descripcion"))
    if not nombre:
        er.append("Falta el nombre de la campaña")
    elif len(nombre) < 3 or len(nombre) > 60:
        er.append("El nombre debe tener de 3 a 60 caracteres")
    slug = V.tc(raw.get("slug")).lower() or store.slug_de(nombre)
    if nombre and (not re.match(r"^[a-z0-9]{3,30}$", slug)):
        er.append("No pude armar un identificador con ese nombre: usa letras o números (mínimo 3)")
    elif slug in store.RESERVADOS:
        er.append(f"«{slug}» es un nombre reservado: usa otro")
    elif existentes is not None and slug in existentes:
        er.append(f"Ya existe una campaña con ese identificador ({slug})")
    if tipo not in store.TIPOS:
        er.append("Tipo de proyecto: " + ", ".join(store.TIPOS))
    if len(desc) > 300:
        er.append("La descripción pasa de 300 caracteres")
    if len(cliente) > 80:
        er.append("El cliente pasa de 80 caracteres")
    # inicio de operación (el campo se llama «inicio» por compatibilidad con 18.5)
    ini = V._fecha_alta(V.tc(raw.get("inicio_operacion") or raw.get("inicio")))
    if ini is None:
        ini = hoy
    elif ini is False:
        er.append("Inicio de operación: usa AAAA-MM-DD o DD/MM/AAAA")
        ini = None
    elif ini < dt.date(2020, 1, 1) or ini > hoy + dt.timedelta(days=365):
        er.append("Inicio de operación fuera de rango")
    # contrato: opcional. Con contrato, vigencia (fin o indefinida) y plantilla contratada tienen sentido; sin contrato queda el aviso permanente
    c_raw = raw.get("contrato") if isinstance(raw.get("contrato"), dict) else None
    contrato = None
    ic = fc = None
    indef = _bool(raw.get("indefinido"))
    if c_raw and V.tc(c_raw.get("archivo")):
        contrato = {"archivo": V.tc(c_raw.get("archivo"))[:200], "subido": V.tc(c_raw.get("subido")) or hoy.isoformat()}
        ic = V._fecha_alta(V.tc(raw.get("inicio_contrato")))
        fc = V._fecha_alta(V.tc(raw.get("fin_contrato")))
        if ic is None:
            er.append("Pon el inicio de vigencia del contrato")
        elif ic is False:
            er.append("Inicio de vigencia: usa AAAA-MM-DD o DD/MM/AAAA")
            ic = None
        if indef:
            fc = None
        elif fc is None:
            er.append("Pon el fin de vigencia del contrato o marca «Indefinido»")
        elif fc is False:
            er.append("Fin de vigencia: usa AAAA-MM-DD o DD/MM/AAAA")
            fc = None
        elif ic and fc < ic:
            er.append("El fin de vigencia debe ser posterior al inicio")
    else:
        indef = False
        av.append("Sin contrato: la campaña se crea y el aviso queda hasta que se suba")
    pc_raw = V.tc(raw.get("plantilla_contratada"))
    pc: Optional[int] = None
    if pc_raw != "":
        if not re.match(r"^\d{1,4}$", pc_raw):
            er.append("Plantilla contratada: un número entero (0 a 9999)")
        else:
            pc = int(pc_raw)
    # posiciones de agentes (catálogo propio de la campaña)
    pos = posiciones_de(raw.get("posiciones"))
    for p in pos:
        if len(p) > 40:
            er.append(f"Posición «{p[:20]}…»: máximo 40 caracteres")
        elif p.lower() in RESERVADAS_POS:
            er.append(f"«{p}» es un rol, no una posición")
    multi = _bool(raw.get("multi")) and len(pos) > 1
    if er:
        return er, av, None
    return er, av, {"nombre": nombre, "slug": slug, "cliente": cliente, "tipo": tipo, "descripcion": desc,
                    "inicio": ini.isoformat(), "inicio_operacion": ini.isoformat(), "plantilla_contratada": pc,
                    "contrato": contrato, "indefinido": indef, "inicio_contrato": ic.isoformat() if ic else None, "fin_contrato": fc.isoformat() if fc else None,
                    "posiciones": pos, "multi": multi}


# ------------------------------------------------------------------ layout de personal
class Contexto:
    """conekta: {num: nombre} de la campaña de siempre · otros: {num: [{slug, rol, dn, mail}]} del personal de otras campañas (también bajas, que reservan el número) ·
    propios: {num: persona} de esta campaña (ya guardados) · campana: definición de esta campaña (posiciones, multi) · correos: {correo: num} de todo el personal."""
    def __init__(self, hoy: dt.date, conekta: Dict[str, str], otros: Dict[str, List[Dict[str, Any]]], propios: Optional[Dict[str, Dict[str, Any]]] = None,
                 campana: Optional[Dict[str, Any]] = None, correos: Optional[Dict[str, str]] = None, lider: bool = False, lideres: Optional[Dict[str, str]] = None):
        self.hoy, self.conekta, self.otros, self.propios = hoy, conekta, otros, propios or {}
        self.campana, self.correos = campana or {}, correos or {}
        self.lider = lider                                  # alta en «Liderazgo y administración»: sin campaña; acepta Administrativo y no acepta Agente
        self.lideres = lideres or {}                        # {No. de empleado: nombre} de quien YA aparece en Liderazgo por su campaña o por Conekta


def validar_personal(filas: List[Dict[str, Any]], ctx: Contexto) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    vistos: Dict[str, int] = {}
    correos: Dict[str, str] = {}
    catalogo = list(ctx.campana.get("posiciones") or [])
    multi = bool(ctx.campana.get("multi"))
    for i, raw in enumerate(filas):
        v = {k: V.tc(raw.get(k)) for k in COLUMNAS}
        for k in ("ent", "sal", "ci", "cf"):
            v[k] = hhmm_flex(v[k])
        o: Dict[str, Any] = {"n": raw.get("_fila") or i + 2, "v": v, "er": [], "av": [], "st": "ok", "datos": None}
        er, av = o["er"], o["av"]
        existe = False
        rol = _rol(v["rol"])
        if rol is None:
            er.append("Rol: usa Team Leader, Supervisor o Administrativo" if ctx.lider else "Rol: usa Agente, Team Leader o Supervisor")
        elif rol == "administrativo" and not ctx.lider:
            er.append("El rol Administrativo no va en una campaña: se da de alta en Liderazgo y administración")
            rol = None
        elif rol == "agente" and ctx.lider:
            er.append("Los agentes se dan de alta en su campaña, no en Liderazgo y administración")
            rol = None
        if not v["emp"]:
            er.append("Falta el No. de empleado")
        elif not re.match(r"^\d{3,12}$", v["emp"]):
            er.append("No. de empleado: solo dígitos (de 3 a 12)")
        elif ctx.lider and v["emp"] in ctx.lideres:
            er.append("Ese No. de empleado ya aparece en Liderazgo y administración: " + ctx.lideres[v["emp"]])
        elif v["emp"] in ctx.conekta and not (ctx.lider and not agentes_mod.es_elegible(ctx.conekta[v["emp"]])):         # en Liderazgo sí pueden estar el líder de proyecto y el supervisor de Conekta (no son agentes)
            er.append("No. de empleado ya es de Conekta: " + ctx.conekta[v["emp"]])
        elif v["emp"] in vistos:
            er.append(f"No. de empleado repetido en el archivo (fila {vistos[v['emp']]})")
        else:
            vistos[v["emp"]] = o["n"]
            ya = ctx.otros.get(v["emp"]) or []
            if ya:
                lider_nuevo = rol in ("team_leader", "supervisor")
                if not lider_nuevo or any(x.get("rol") == "agente" for x in ya) or any(x.get("baja_empresa") for x in ya):
                    er.append(f"No. de empleado ya está en otra campaña ({ya[0]['slug']})" if not any(x.get("baja_empresa") for x in ya) else
                              "No. de empleado reservado por una baja de la empresa")
                else:
                    av.append("Ya está en " + ", ".join(sorted({x["slug"] for x in ya})) + " como líder: se suma también a esta campaña")
            existe = v["emp"] in ctx.propios
            if existe and not ctx.lider and (ctx.propios.get(v["emp"]) or {}).get("baja"):
                er.append("Esa persona está dada de baja en esta campaña: reactívala en Equipo (pestaña Bajas, botón Reactivar)")
        if ctx.lider and existe:
            er.append("Esa persona ya está dada de alta en Liderazgo y administración")
        if not v["pat"]:
            er.append("Falta el apellido paterno")
        elif not V._nombre_ok(v["pat"]):
            er.append("Apellido paterno: solo letras")
        if v["mat"] and not V._nombre_ok(v["mat"]):
            er.append("Apellido materno: solo letras")
        if not v["nom"]:
            er.append("Faltan los nombres")
        elif not V._nombre_ok(v["nom"]):
            er.append("Nombres: solo letras")
        ing = V._fecha_alta(v["ing"])
        if ing is False:
            er.append("Fecha de ingreso: usa AAAA-MM-DD o DD/MM/AAAA")
        elif ing is not None and (ing < dt.date(2000, 1, 1) or ing > ctx.hoy + dt.timedelta(days=60)):
            er.append("Fecha de ingreso fuera de rango")
        # posición: solo agentes; obligatoria si la campaña definió posiciones
        pos: List[str] = []
        if rol == "agente" and catalogo:
            elegidas = posiciones_de(";".join(x for x in (v["pos"], v["pos2"], v["pos3"]) if x))
            if not elegidas:
                er.append("Falta la posición (" + ", ".join(catalogo) + ")")
            else:
                low = {c.lower(): c for c in catalogo}
                for e in elegidas:
                    if e.lower() not in low:
                        er.append(f"La posición «{e}» no existe en esta campaña. Posiciones válidas: " + ", ".join(catalogo))
                        break
                    pos.append(low[e.lower()])
                if len(pos) > 1 and not multi:
                    er.append("En esta campaña cada agente tiene una sola posición")
        elif rol == "agente" and (v["pos"] or v["pos2"] or v["pos3"]) and not catalogo:
            av.append("Esta campaña no tiene posiciones: se ignora la posición del layout")
        elif rol in ("team_leader", "supervisor") and (v["pos"] or v["pos2"] or v["pos3"]):
            av.append("La posición solo aplica a los agentes: se ignora")
        # correo: obligatorio para Team Leader y Supervisor
        mail = v["mail"].lower()
        if rol in ("team_leader", "supervisor"):
            if not mail:
                er.append("Falta el correo (con él entra al dash)")
            elif not _MAIL.match(mail):
                er.append("Correo: revisa el formato (nombre@dominio.com)")
            elif mail in correos and correos[mail] != v["emp"]:
                er.append("Ese correo ya está en otra fila del archivo")
            elif ctx.correos.get(mail) not in (None, v["emp"]):
                er.append(f"Ese correo ya es del No. {ctx.correos[mail]}")
            else:
                correos[mail] = v["emp"]
        elif rol == "administrativo" and mail:
            if not _MAIL.match(mail):
                er.append("Correo: revisa el formato (nombre@dominio.com)")
            elif ctx.correos.get(mail) not in (None, v["emp"]):
                er.append(f"Ese correo ya es del No. {ctx.correos[mail]}")
        # horario: entrada y salida obligatorias para todos; la comida (ambas o ninguna) solo la capturan los agentes
        ent, sal, ci, cf = V._min(v["ent"]), V._min(v["sal"]), V._min(v["ci"]), V._min(v["cf"])
        if ent is False:
            er.append("Hora de entrada: formato HH:MM (24 h)")
        elif ent is None:
            er.append("Falta la hora de entrada")
        if sal is False:
            er.append("Hora de salida: formato HH:MM (24 h)")
        elif sal is None:
            er.append("Falta la hora de salida")
        if ent not in (None, False) and sal not in (None, False):
            if sal <= ent and (sal == ent or sal + 1440 - ent > 720):       # solo se acepta como turno de madrugada si dura 12 h o menos (22:00–06:00); si no, es un error de captura
                er.append("La salida debe ser después de la entrada")
            else:
                j = sal - ent if sal > ent else sal + 1440 - ent                 # turno de madrugada (ej. 22:00–06:00): la salida es al día siguiente
                if j < 360 or j > 720:
                    av.append(f"Jornada de {j // 60}:{j % 60:02d} horas: revisa el horario")
        if rol == "agente":
            if ci is False:
                er.append("Inicio de comida: formato HH:MM (24 h)")
            if cf is False:
                er.append("Fin de comida: formato HH:MM (24 h)")
            if (ci is None) != (cf is None) and ci is not False and cf is not False:
                er.append("La comida lleva inicio y fin (o ninguno de los dos)")
            elif ci not in (None, False) and cf not in (None, False):
                noche = ent not in (None, False) and sal not in (None, False) and sal < ent
                ci2, cf2 = (ci + 1440 if noche and ci < ent else ci), (cf + 1440 if noche and cf < ent else cf)       # en turno de madrugada lo que cae después de la medianoche es del día siguiente
                if cf2 <= ci2:
                    er.append("El fin de comida debe ser después del inicio")
                elif ent not in (None, False) and sal not in (None, False) and (ci2 < ent or cf2 > (sal + 1440 if noche else sal)):
                    er.append("La comida debe caer dentro del turno")
        elif rol in ("team_leader", "supervisor", "administrativo"):
            if v["ci"] or v["cf"]:
                av.append("Los líderes no marcan comida: se ignora")
            ci = cf = None
        if not er and not ctx.lider:
            a = {"pat": v["pat"], "mat": v["mat"], "nom": v["nom"]}
            tk, tk2 = V.tokens(V.nombre_catalogo(a)), V.tokens(V.nombre_dashboard(a))
            dup = [k for k, n in ctx.conekta.items() if V.tokens(n) in (tk, tk2)]
            if dup:
                av.append(f"Ya hay alguien con ese nombre en Conekta (No. {dup[0]}). Revisa que no sea un duplicado")
        o["st"] = "error" if er else ("existe" if existe else ("aviso" if av else "ok"))
        if not er:
            a = {"emp": v["emp"], "pat": v["pat"], "mat": v["mat"], "nom": v["nom"], "rol": rol, "pos": pos, "puesto": pos[0] if pos else store.ROL_TEXTO[rol],
                 "mail": mail if rol in ("team_leader", "supervisor") or (rol == "administrativo" and mail) else None, "ing": ing.isoformat() if ing else (ctx.campana.get("inicio_operacion") or ctx.hoy.isoformat()),
                 "ent": V._clk(ent), "sal": V._clk(sal),
                 "ci": V._clk(ci) if ci not in (None, False) else None, "cf": V._clk(cf) if cf not in (None, False) else None}
            if ctx.lider and rol == "administrativo" and v["pos"]:
                a["puesto"] = v["pos"][:60]                      # el puesto (por ejemplo «Analista de RH») lo escribe quien da de alta; solo se muestra
            a["cn"], a["dn"] = V.nombre_catalogo(a), V.nombre_dashboard(a)
            o["datos"], o["clave"] = a, v["emp"]
        out.append(o)
    return out


def resumen_roles(res: List[Dict[str, Any]], ctx: Contexto, plantilla_contratada: Optional[int]) -> Dict[str, Any]:
    """Conteo por rol de lo que se cargaría (más lo que ya hay), avisos de conjunto y el bloqueo de la regla de Jeremy: una campaña necesita al menos un
    Agente o un Supervisor (un Team Leader solo no basta)."""
    gente: Dict[str, str] = {p["emp"]: p.get("rol") for p in ctx.propios.values()}
    for r in res:
        if r["datos"] and r["st"] in ("ok", "aviso", "existe"):
            gente[r["datos"]["emp"]] = r["datos"]["rol"]
    n = {"agente": 0, "team_leader": 0, "supervisor": 0}
    for rol in gente.values():
        n[rol] = n.get(rol, 0) + 1
    avisos: List[str] = []
    if gente and n["supervisor"] == 0:
        avisos.append("La campaña no tiene Supervisor en el layout")
    if plantilla_contratada is not None and n["agente"] != plantilla_contratada:
        d = n["agente"] - plantilla_contratada
        avisos.append(f"Agentes en el layout: {n['agente']} y la plantilla contratada es {plantilla_contratada} ({'+' if d > 0 else ''}{d})")
    bloq = "" if (n["agente"] or n["supervisor"]) else "Una campaña necesita al menos un Agente o un Supervisor: un Team Leader solo no basta."
    return {"agentes": n["agente"], "team_leaders": n["team_leader"], "supervisores": n["supervisor"], "avisos": avisos, "bloq": bloq}


# ------------------------------------------------------------------ bajas
MOTIVOS_BAJA = ("Renuncia voluntaria", "Abandono de empleo", "Término de contrato", "Cambio de campaña", "Otro")


def validar_baja(p: Dict[str, Any], datos: Dict[str, Any], hoy: dt.date, resto: Dict[str, int]) -> Tuple[List[str], Optional[Dict[str, Any]]]:
    """p: la persona vigente; datos: lo que manda el navegador (fecha, motivo, alcance); resto: conteo por rol de lo que quedaría en la campaña."""
    er: List[str] = []
    fecha = V._fecha_alta(V.tc(datos.get("fecha")))
    if fecha is None:
        er.append("Pon la fecha de la baja")
    elif fecha is False:
        er.append("Fecha de baja: usa AAAA-MM-DD o DD/MM/AAAA")
    else:
        ing = V._fecha(p["ing"]) if p.get("ing") else None
        if ing and fecha < ing:
            er.append("La baja no puede ser anterior al ingreso (" + p["ing"] + ")")
        elif fecha > hoy + dt.timedelta(days=30):
            er.append("La fecha de baja está muy adelante")
    motivo = V.tc(datos.get("motivo"))
    if not motivo:
        er.append("Pon el motivo de la baja")
    elif len(motivo) > 120:
        er.append("El motivo pasa de 120 caracteres")
    alcance = V.tc(datos.get("alcance")) or ("empresa" if p.get("rol") == "agente" else "campana")
    if alcance not in ("campana", "empresa"):
        er.append("Alcance de la baja: campana o empresa")
    if p.get("rol") == "agente":
        alcance = "empresa"
    if not er and not (resto.get("agente") or resto.get("supervisor")):
        er.append("No se puede: la campaña se quedaría sin Agentes ni Supervisor. Primero da de alta a alguien más.")
    if er:
        return er, None
    return [], {"fecha": fecha.isoformat(), "motivo": motivo, "alcance": alcance}
