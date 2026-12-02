"""
Lector de la plantilla de asistencia (.xlsx / .csv) -> dataset.

Es la misma lógica que el lector del navegador del prototipo (función buildDataset del
dashboard), reescrita en Python para que la carga pase por el servidor. Si se cambia una
regla aquí hay que cambiarla también en el JS del dashboard (y al revés) — están
pensadas como espejo.

Formato del dataset (JSON) que devuelve build_dataset():
    {
      "agents": [{"name", "turno", "num", "days": {"2026-10-01": "A", ...}}, ...],
      "dates":  ["2026-10-01", ...],        # días del encabezado (recortados, ver abajo)
      "first", "last", "lastFilled",        # primer/último día del rango y último con captura
      "file", "sheet", "issues": [str, ...]
    }

Códigos válidos (reglas de asistencia de Jeremy, 26-oct-2026): A asistencia (entrada hasta el minuto 11) · R retardo (después
del minuto 11) · D descanso · V vacaciones · VU vacación urgente (permiso especial) · AM asistencia puesta a mano · RM retardo puesto a mano · INCG incapacidad · F falta (se lee como FI) ·
FJ falta justificada · FI falta injustificada · GP guardia presencial (checador). Cualquier otra cosa se guarda como "?" y se reporta en `issues`.
Las filas cuyo nombre trae "(borrar)" o "(ejemplo)" se ignoran (son las filas de ejemplo de la
plantilla).

Recorte de fechas: la plantilla trae años de columnas por adelantado. Solo se conserva desde
el primer día con captura hasta el último día con captura (o hoy + 7 días, lo que sea mayor),
para que las columnas vacías del futuro no pesen ni generen avisos.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

MAX_UPLOAD_BYTES = 8 * 1024 * 1024          # 8 MB: la plantilla de 44 años pesa ~0.1 MB
MAX_UNCOMPRESSED_BYTES = 150 * 1024 * 1024   # tope de lo que puede ocupar el .xlsx ya descomprimido
HEADER_SCAN_ROWS = 15                        # el encabezado con fechas debe estar en las primeras 15 filas
MAX_AGENT_ROWS = 5000

_MES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]

RE_NUM = re.compile(
    r"^(n(u|um|umero)?\.?|no\.?|n[°º]|id|clave|gafete|nomina)(\s|$)"
    r"|empleado\s*(n(u|um|umero)|no\b|id\b)"
    r"|(n(u|um|umero)\.?|no\.?|id|clave)\s*(de\s*)?(empleado|colaborador|nomina|trabajador)"
    r"|^empleado$"
)
RE_NAME = re.compile(r"agente|nombre|analista|ejecutivo")
RE_TURNO = re.compile(r"turno|horario")
RE_EXAMPLE = re.compile(r"\((borrar|ejemplo)\)", re.I)

_CODE_MAP = {
    "A": "A", "ASIST": "A", "ASISTENCIA": "A", "ASISTIO": "A",
    "D": "D", "DESC": "D", "DESCANSO": "D",
    "V": "V", "VAC": "V", "VACACIONES": "V",
    "VU": "VU", "VACACION URGENTE": "VU", "VACACIONES URGENTES": "VU",
    "RM": "RM", "RETARDO MANUAL": "RM", "RETARDO A MANO": "RM", "AM": "AM", "ASISTENCIA MANUAL": "AM",
    "R": "R", "RET": "R", "RETARDO": "R",
    "INCG": "INCG", "INC": "INCG", "INCAPACIDAD": "INCG", "BAJA": "BAJA",
    "F": "FI", "FALTA": "FI",                    # desde el 31-oct-2026 la F ya no existe: toda falta es injustificada (FI) mientras el supervisor no la justifique (FJ)
    "FJ": "FJ", "F J": "FJ", "FALTA JUSTIFICADA": "FJ", "F JUSTIFICADA": "FJ", "JUSTIFICADA": "FJ",
    "G": "G", "GUARDIA": "G", "GP": "GP", "GUARDIA PRESENCIAL": "GP",
    "FI": "FI", "F I": "FI", "FALTA INJUSTIFICADA": "FI", "F INJUSTIFICADA": "FI", "INJUSTIFICADA": "FI",
}


class ParseError(ValueError):
    """Error de formato del archivo: el mensaje está pensado para mostrarse tal cual al supervisor."""


# ---------------------------------------------------------------- utilidades
def _strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c))


def hdr(h: Any) -> str:
    return re.sub(r"\s+", " ", _strip_accents("" if h is None else str(h)).lower()).strip()


def norm_name(s: Any) -> str:
    """Clave de comparación de nombres (sin acentos/signos, tokens ordenados): 'Pérez Ana' == 'ana perez'."""
    t = re.sub(r"[^a-z0-9 ]", " ", _strip_accents(str(s or "")).lower())
    return " ".join(sorted(x for x in t.split() if x))


def clean_num(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return re.sub(r"\.0+$", "", str(v).strip())


def fmt_day(iso: str) -> str:
    return f"{int(iso[8:10])} {_MES[int(iso[5:7]) - 1]}"


def add_days(iso: str, n: int) -> str:
    return (dt.date.fromisoformat(iso) + dt.timedelta(days=n)).isoformat()


def parse_date_cell(v: Any) -> Optional[str]:
    if v is None or v == "":
        return None
    if isinstance(v, dt.datetime):
        return v.date().isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        if 40000 < v < 70000:
            return (dt.date(1899, 12, 30) + dt.timedelta(days=int(round(v)))).isoformat()
        return None
    s = str(v).strip()
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    try:
        if m:
            return dt.date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        m = re.match(r"^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})$", s)
        if m:
            y = int(m[3])
            if y < 100:
                y += 2000
            return dt.date(y, int(m[2]), int(m[1])).isoformat()
    except ValueError:
        return None
    return None


def norm_code(v: Any) -> Tuple[str, Optional[str], Optional[str]]:
    """-> ('blank'|'code'|'unk', código, motivo)"""
    if v is None:
        return "blank", None, None
    s = str(v).strip()
    if s == "":
        return "blank", None, None
    k = _strip_accents(s.upper())
    k = re.sub(r"[.\s_\-]+", " ", k).strip()
    if k in _CODE_MAP:
        return "code", _CODE_MAP[k], None
    return "unk", None, "código no reconocido"


# ---------------------------------------------------------------- lectura de archivos
def read_xlsx(data: bytes) -> Tuple[List[List[Any]], str]:
    """Devuelve (filas, nombre de hoja). Elige la hoja que se llame '...asistencia...' o, si no hay, la primera."""
    import zipfile
    from openpyxl import load_workbook  # import perezoso: solo hace falta al subir un .xlsx

    # Un .xlsx es un zip: se rechaza antes de abrirlo si descomprimido pesaría una barbaridad (zip bomb)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNCOMPRESSED_BYTES:
                raise ParseError("El archivo es demasiado grande una vez descomprimido; usa la plantilla sin imágenes ni hojas extra.")
    except zipfile.BadZipFile as e:
        raise ParseError("El archivo no parece un libro de Excel (.xlsx) válido.") from e
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as e:  # zip corrupto, no es xlsx, etc.
        raise ParseError("El archivo no parece un libro de Excel (.xlsx) válido.") from e
    try:
        names = wb.sheetnames
        if not names:
            raise ParseError("El libro no tiene hojas.")
        pick = next((n for n in names if re.search("asistencia", n, re.I)), names[0])
        rows: List[List[Any]] = []
        for r in wb[pick].iter_rows(values_only=True):
            row = list(r)
            while row and (row[-1] is None or row[-1] == ""):
                row.pop()                      # la plantilla trae miles de columnas vacías a la derecha
            rows.append(row)
        while rows and not rows[-1]:
            rows.pop()
        return rows, pick
    finally:
        wb.close()


def read_csv(data: bytes) -> Tuple[List[List[Any]], str]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    delim = ";" if text.count(";") > text.count(",") else ","
    rows = [[(c if c != "" else None) for c in r] for r in csv.reader(io.StringIO(text), delimiter=delim)]
    return rows, "CSV"


def parse_upload(filename: str, data: bytes, today: Optional[str] = None) -> Dict[str, Any]:
    if len(data) > MAX_UPLOAD_BYTES:
        raise ParseError(f"El archivo pesa más de {MAX_UPLOAD_BYTES // (1024 * 1024)} MB; usa la plantilla sin imágenes ni hojas extra.")
    low = (filename or "").lower()
    if low.endswith(".xls"):
        raise ParseError("El formato .xls antiguo no se puede leer. Guárdalo como .xlsx y vuelve a cargarlo.")
    if low.endswith(".csv"):
        rows, sheet = read_csv(data)
    elif low.endswith((".xlsx", ".xlsm")):
        rows, sheet = read_xlsx(data)
    else:
        raise ParseError("Formato no soportado: sube un archivo .xlsx (o .csv).")
    return build_dataset(rows, sheet, filename, today)


# ---------------------------------------------------------------- interpretar la hoja
def build_dataset(rows: List[List[Any]], sheet: str, file_name: str, today: Optional[str] = None) -> Dict[str, Any]:
    today = today or dt.date.today().isoformat()
    hi, date_cols = -1, []
    for i in range(min(len(rows), HEADER_SCAN_ROWS)):
        cols = []
        for j, v in enumerate(rows[i]):
            d = parse_date_cell(v)
            if d:
                cols.append((j, d))
        if len(cols) >= 3:
            hi, date_cols = i, cols
            break
    if hi < 0:
        raise ParseError("No encontré una fila de encabezado con fechas (al menos 3 días). Usa la plantilla.")

    issues: List[str] = []
    seen_dates, dc = set(), []
    for col, iso in date_cols:
        if iso in seen_dates:
            issues.append(f"La fecha {fmt_day(iso)} aparece en más de una columna; se usó la primera.")
        else:
            seen_dates.add(iso)
            dc.append((col, iso))
    is_date_col = {c for c, _ in date_cols}

    name_col = turno_col = num_col = -1
    for j, v in enumerate(rows[hi]):
        if j in is_date_col:
            continue
        h = ("" if v is None else str(v)).lower()
        if name_col < 0 and RE_NAME.search(h):
            name_col = j
        elif turno_col < 0 and RE_TURNO.search(h):
            turno_col = j
        elif num_col < 0 and RE_NUM.search(hdr(v)):
            num_col = j
    if name_col < 0:
        name_col = 0

    dates = sorted(iso for _, iso in dc)
    agents: List[Dict[str, Any]] = []
    seen_names = set()
    unk_count, unk_ex = 0, []

    def cell(r, c):
        return r[c] if c < len(r) else None

    for i in range(hi + 1, len(rows)):
        r = rows[i] or []
        nm_raw = cell(r, name_col)
        nm = "" if nm_raw is None else str(nm_raw).strip()
        if not nm or RE_EXAMPLE.search(nm):
            continue
        if len(agents) >= MAX_AGENT_ROWS:
            raise ParseError(f"El archivo trae más de {MAX_AGENT_ROWS} agentes; revisa que no haya filas de más.")
        tv = cell(r, turno_col) if turno_col >= 0 else None
        ag = {"name": nm, "turno": str(tv).strip() if tv is not None else "",
              "num": clean_num(cell(r, num_col)) if num_col >= 0 else "", "days": {}}
        key = nm.lower()
        if key in seen_names:
            issues.append(f"El agente «{nm}» aparece en más de una fila (fila {i + 1}); se muestran las dos.")
        seen_names.add(key)
        for col, iso in dc:
            kind, code, why = norm_code(cell(r, col))
            if kind == "blank":
                continue
            if kind == "unk":
                ag["days"][iso] = "?"
                unk_count += 1
                if len(unk_ex) < 6:
                    unk_ex.append(f"fila {i + 1}, {fmt_day(iso)}: «{cell(r, col)}» ({why})")
            else:
                ag["days"][iso] = code
        agents.append(ag)
    if not agents:
        raise ParseError("No encontré agentes debajo del encabezado.")

    filled = [d for a in agents for d in a["days"]]
    if not filled:
        raise ParseError("La hoja no trae ningún código de asistencia.")
    first_filled, last_filled = min(filled), max(filled)
    horizon = max(add_days(today, 7), last_filled)
    dates = [d for d in dates if first_filled <= d <= horizon]

    blank_total, blank_agents = 0, []
    for a in agents:
        b = [d for d in dates if d <= last_filled and d not in a["days"]]
        blank_total += len(b)
        if b:
            blank_agents.append(f"{a['name']} ({len(b)})")
    if unk_count:
        issues.insert(0, f"{unk_count} celda(s) con código no válido, mostradas como «?»: " + "; ".join(unk_ex) + ("…" if unk_count > len(unk_ex) else "") + ".")
    if blank_total:
        issues.append(f"{blank_total} día(s) sin captura hasta el {fmt_day(last_filled)} (último día con datos): " + ", ".join(blank_agents[:6]) +
                      ("…" if len(blank_agents) > 6 else "") + ". No se toman como descanso ni como asistencia, y cortan la racha.")
    gaps = sum(1 for k in range(1, len(dates)) if dates[k] != add_days(dates[k - 1], 1))
    if gaps:
        issues.append(f"Las fechas del encabezado tienen {gaps} hueco(s) (días que faltan entre columnas); un hueco corta la racha.")
    return {"agents": agents, "dates": dates, "first": dates[0], "last": dates[-1], "lastFilled": last_filled,
            "file": file_name, "files": [file_name], "sheet": sheet, "issues": issues}


# ---------------------------------------------------------------- mezcla (acumular archivos)
def merge_datasets(old: Dict[str, Any], new: Dict[str, Any]) -> Dict[str, Any]:
    """
    Un archivo nuevo se SUMA al historial ya guardado (mismo agente + mismo día: gana el archivo
    nuevo) para poder ver meses anteriores. Mismo criterio que mergeData() del dashboard.
    """
    amap: Dict[str, Dict[str, Any]] = {}
    agents: List[Dict[str, Any]] = []

    def put(a):
        k = norm_name(a["name"])
        t = amap.get(k)
        if t is None:
            t = amap[k] = {"name": a["name"], "turno": a.get("turno", ""), "num": a.get("num", ""), "days": {}}
            agents.append(t)
        if a.get("turno"):
            t["turno"] = a["turno"]
        if a.get("num"):
            t["num"] = a["num"]
        for d, c in a["days"].items():                      # un código nuevo distinto del anterior descarta el motivo y el horario de guardia de ese día
            if t["days"].get(d) != c:
                (t.get("notes") or {}).pop(d, None)
                (t.get("gh") or {}).pop(d, None)
            t["days"][d] = c
        for k in ("notes", "gh", "sa"):                     # motivo de la incidencia, horario de guardia y notas de salida anticipada (los captura el supervisor en el dash)
            if a.get(k):
                t.setdefault(k, {}).update(a[k])
            if k in t and not t[k]:
                del t[k]

    for a in old["agents"]:
        put(a)
    for a in new["agents"]:
        put(a)
    dates = sorted(set(old["dates"]) | set(new["dates"]))
    last_filled = max(old["lastFilled"], new["lastFilled"])
    issues = list(new.get("issues", []))
    gaps = sum(1 for k in range(1, len(dates)) if dates[k] != add_days(dates[k - 1], 1))
    if gaps and not any("hueco" in t for t in issues):
        issues.append(f"Entre los archivos cargados hay {gaps} hueco(s) de fechas (días que ningún archivo cubre); un hueco corta la racha.")
    files = list(old.get("files") or [old.get("file")]) + [new["file"]]
    return {"agents": agents, "dates": dates, "first": dates[0], "last": dates[-1], "lastFilled": last_filled,
            "file": new["file"], "files": files[-50:], "sheet": new.get("sheet"), "issues": issues}
