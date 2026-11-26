"""Captura administrativa dentro del dash (parche 18.21): Facturación y prefactura, Licencias y Equipo, Otros Costos y Rentabilidad y Contrato.

Rutas bajo /api/bitacora/admin (este router se monta dentro del de bitácora; ver el final de app/routers/bitacora.py).

Quién puede qué (lo exige el servidor, no solo la pantalla):
  - Ver el estado de la captura: Dirección.
  - Capturar, corregir y quitar: solo Ramsés y Jeremy (ADMIN_CAPTURA_QUIENES, correos separados por coma, lo cambia). Luis y Arturo solo ven.
  - Un Supervisor nunca recibe estas fichas ni puede llamar a estas rutas.
Cada guardado es una carga (queda en el Historial de cargas y se puede deshacer) y recalcula los números al momento. No se bloquea por mes cerrado:
la facturación de un mes se captura cuando el mes ya cerró.
"""
import datetime as dt
import logging
import os
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from app.access.profiles import Perfil
from app.bitacora import admin, prefactura, recalculo, store

router = APIRouter(prefix="/admin", tags=["admin-captura"])
log = logging.getLogger("bitacora.admin.router")

_MES = r"^\d{4}-(0[1-9]|1[0-2])$"


# ------------------------------------------------------------------ permisos
def _B():
    from app.routers import bitacora as B                                          # import tardío: bitacora monta este router al final de su archivo
    return B


def quienes_capturan() -> set:
    env = os.environ.get("ADMIN_CAPTURA_QUIENES", "")
    lista = {x.strip().lower() for x in env.split(",") if x.strip()}
    return lista or set(_B()._quienes_retros_lider())


def puede_capturar(s: dict) -> bool:
    return s.get("perfil") == Perfil.DIRECCION.value and str(s.get("correo", "")).lower() in quienes_capturan()


def _ver(request: Request) -> dict:
    s = _B()._sesion(request)
    if s.get("perfil") != Perfil.DIRECCION.value:
        raise HTTPException(403, "Esta información es solo para Dirección.")
    return s


def _editar(request: Request) -> dict:
    s = _ver(request)
    if not puede_capturar(s):
        raise HTTPException(403, "Solo Ramsés y Jeremy pueden capturar aquí. Tú puedes ver los datos.")
    return s


# ------------------------------------------------------------------ lectura de la bitácora (Excel) para las listas que se editan
def _hojas():
    """((idx, filas) de Licencias por Agente, id. de Inventario de Equipo, gastos de Otros Costos) de la copia de la bitácora; vacíos si aún no hay copia."""
    from app.data import pipeline as P
    vacio = ({}, [])
    try:
        wb = _B()._wb()
    except HTTPException:
        return vacio, vacio, []

    def hoja(n):
        if n in wb.sheetnames:
            _h, idx, rows = P.load_sheet(wb, n)
            return idx, rows
        return vacio
    return hoja("Licencias por Agente"), hoja("Inventario de Equipo"), P.load_otros_costos_all(wb)


def _nombres_agentes() -> List[str]:
    try:
        from app.bitacora import fuente, overlay
        ag = fuente.catalogos_base()[0] if fuente.es_base() else overlay.catalogos(_B()._wb())[0]
        return sorted({a["n"] for a in ag.values() if a.get("n") and not a.get("baja") and a.get("t") in ("Experts/SMB", "Tech Champs")})
    except Exception:                                                              # noqa: BLE001
        return []


@router.get("/estado")
def estado(request: Request):
    s = _ver(request)
    la, inv, otros = _hojas()
    e = admin.estado(la, inv, otros)
    e["puede_editar"] = puede_capturar(s)
    e["agentes"] = sorted(set(_nombres_agentes()) | {a["nombre"] for a in e["asignaciones"] if a.get("nombre")})
    return e


# ------------------------------------------------------------------ guardar
def _guardar(s: dict, modulo: str, mes: str, filas: List[Dict[str, Any]], detalle: str, resumen: Dict[str, Any], archivo: Optional[str] = None) -> Dict[str, Any]:
    B = _B()
    lote = store.crear_lote(modulo, (archivo or admin.ARCHIVO)[:200], mes, B._quien(s), str(s.get("nombre") or ""), filas, resumen, detalle=detalle[:300])
    aviso = None
    try:
        recalculo.recalcular()
    except Exception:                                                              # noqa: BLE001
        log.exception("recalcular tras la captura administrativa %s", lote)
        aviso = "Se guardó, pero no se pudieron recalcular los números ahora; se verán en la próxima actualización."
    return {"ok": True, "lote": lote, "aviso": aviso}


def _hoy() -> dt.date:
    return admin.hoy()


def _fecha_ok(f: Optional[dt.date], que: str, hasta_hoy: bool = True) -> None:
    if f is None:
        raise HTTPException(422, f"Falta {que}.")
    if f.year < 2020 or f.year > 2100:
        raise HTTPException(422, f"{que[0].upper() + que[1:]} no es válida.")
    if hasta_hoy and f > _hoy():
        raise HTTPException(422, f"{que[0].upper() + que[1:]} no puede ser futura.")


def _t(v: Optional[str], que: str, n: int = 120, req: bool = True) -> str:
    v = (v or "").strip()
    if req and not v:
        raise HTTPException(422, f"Falta {que}.")
    if len(v) > n:
        raise HTTPException(422, f"{que[0].upper() + que[1:]} es demasiado largo.")
    return v


# ------------------------------------------------------------------ prefactura (Excel)
@router.post("/prefactura/leer")
async def leer_prefactura(request: Request, archivo: UploadFile = File(...)):
    """Lee la prefactura (.xlsx) y regresa lo que entendió. No guarda nada: la captura la confirma quien la sube."""
    _editar(request)
    contenido = await archivo.read(prefactura.MAX_BYTES + 1)
    r = prefactura.leer(contenido, (archivo.filename or "")[:200])
    tar = admin.tarifas()
    r["tarifas"] = tar
    for f in r.get("filas", []):
        t = tar.get(f.get("perfil") or "")
        if t is not None and abs(t - f["tarifa"]) > 0.001:
            r["avisos"].append({"nivel": "warn", "txt": f"{f['perfil']}: el archivo usa ${f['tarifa']:,.2f} por hora y la campaña tiene configurado ${t:,.2f}. Confirma cuál es la correcta."})
    return r


class PreIn(BaseModel):
    fecha: dt.date
    id: str
    archivo: Optional[str] = None


class FacIn(BaseModel):
    fecha: dt.date
    id: str


class PagoIn(BaseModel):
    fecha: dt.date
    ref: Optional[str] = None
    monto: Optional[float] = Field(default=None, gt=0, lt=1e9)


class FactIn(BaseModel):
    mes: str = Field(pattern=_MES)
    cc: str = ""
    horas: Dict[str, float]
    tarifas: Dict[str, float] = {}
    pre: PreIn
    fac: Optional[FacIn] = None
    pago: Optional[PagoIn] = None
    guardar_tarifas: bool = False
    accion: str = "Prefactura"


@router.post("/facturacion")
def guardar_facturacion(b: FactIn, request: Request):
    s = _editar(request)
    horas = {}
    for p, h in b.horas.items():
        if p not in admin.PERFILES:
            raise HTTPException(422, f"Perfil desconocido: {p}.")
        if not (0 <= h <= 100000):
            raise HTTPException(422, f"Las horas de {p} no son válidas.")
        horas[p] = round(float(h), 2)
    if not sum(horas.values()):
        raise HTTPException(422, "Captura al menos las horas de un perfil.")
    tar = admin.tarifas()
    for p, t in (b.tarifas or {}).items():
        if p not in admin.PERFILES or not (0 <= t <= 100000):
            raise HTTPException(422, f"La tarifa de {p} no es válida.")
        tar[p] = round(float(t), 2)
    tar = {p: tar[p] for p in admin.PERFILES if p in tar}                              # todas las tarifas vigentes de la campaña (las de los perfiles con horas incluidas)
    _fecha_ok(b.pre.fecha, "la fecha de envío a Finanzas")
    pid = _t(b.pre.id, "el ID de la prefactura", 40)
    pre = {"fecha": b.pre.fecha.isoformat(), "id": pid, "archivo": _t(b.pre.archivo, "el archivo", 200, False) or None}
    fac = pago = None
    if b.fac:
        _fecha_ok(b.fac.fecha, "la fecha de envío de la factura")
        if b.fac.fecha < b.pre.fecha:
            raise HTTPException(422, "La factura no puede ser anterior a la prefactura.")
        fac = {"fecha": b.fac.fecha.isoformat(), "id": _t(b.fac.id, "el ID de la factura", 40)}
    if b.pago:
        if not b.fac:
            raise HTTPException(422, "El pago se registra después de enviar la factura al cliente.")
        _fecha_ok(b.pago.fecha, "la fecha de pago")
        if b.pago.fecha < b.fac.fecha:
            raise HTTPException(422, "El pago no puede ser anterior al envío de la factura.")
        pago = {"fecha": b.pago.fecha.isoformat(), "ref": _t(b.pago.ref, "la referencia", 40, False) or None, "monto": round(b.pago.monto, 2) if b.pago.monto else None}
    datos = {"mes": b.mes, "cc": _t(b.cc, "el centro de costos", 40, False) or admin.CENTRO_COSTOS_DEF, "horas": horas, "tarifas": tar, "pre": pre, "fac": fac, "pago": pago, "tipo_pago": "Hora"}
    imp = admin.importes(datos)
    if b.guardar_tarifas:
        store.poner_config(admin.CLAVE_CFG, {p: tar[p] for p in tar}, _B()._quien(s))
    res = {"accion": _t(b.accion, "la acción", 60, False) or "Facturación", "mes": b.mes, "subtotal": imp["subtotal"], "total": imp["total"], "pasos": 1 + bool(fac) + bool(pago)}
    return _guardar(s, admin.MOD_FACT, b.mes, [{"clave": b.mes, "datos": datos}], f"{res['accion']} de {b.mes}", res, pre.get("archivo"))


# ------------------------------------------------------------------ otros costos
class OtroIn(BaseModel):
    id: Optional[str] = None
    fecha: Optional[dt.date] = None
    concepto: str = ""
    monto: Optional[float] = Field(default=None, gt=0, lt=1e9)
    notas: str = ""
    quitar: bool = False


@router.post("/otros-costos")
def guardar_otro(b: OtroIn, request: Request):
    s = _editar(request)
    la, inv, items = _hojas()
    actual = {o["id"]: o for o in admin.otros_fusion(items, (admin.cargar() or {}).get(admin.MOD_OTROS, {}))}
    if b.id and b.id not in actual:
        raise HTTPException(404, "Ese gasto ya no existe.")
    if b.quitar:
        if not b.id:
            raise HTTPException(422, "Falta el gasto que se quita.")
        o = actual[b.id]
        return _guardar(s, admin.MOD_OTROS, o["fecha"].isoformat()[:7], [{"clave": b.id, "datos": {"eliminado": True, "fecha": o["fecha"].isoformat(), "concepto": o["concepto"], "monto": o["monto"]}}],
                        f"Gasto quitado: {o['concepto']}", {"accion": "quitar", "concepto": o["concepto"], "monto": o["monto"]})
    _fecha_ok(b.fecha, "la fecha del gasto")
    concepto = _t(b.concepto, "el tipo de gasto", 80)
    if b.monto is None:
        raise HTTPException(422, "El monto debe ser mayor a cero.")
    clave = b.id or ("o-" + uuid.uuid4().hex[:10])
    datos = {"fecha": b.fecha.isoformat(), "concepto": concepto, "monto": round(b.monto, 2), "notas": _t(b.notas, "la nota", 300, False)}
    accion = "editar" if b.id else "alta"
    return _guardar(s, admin.MOD_OTROS, datos["fecha"][:7], [{"clave": clave, "datos": datos}], f"Gasto {'corregido' if b.id else 'añadido'}: {concepto}",
                    {"accion": accion, "concepto": concepto, "monto": datos["monto"]})


# ------------------------------------------------------------------ licencias y equipo
class AsigIn(BaseModel):
    id: Optional[str] = None
    renglon: str
    nombre: str = ""
    identificador: str = ""
    modelo: str = ""
    tipo_equipo: str = ""
    fecha: Optional[dt.date] = None
    baja_fecha: Optional[dt.date] = None
    baja_motivo: str = ""
    quitar: bool = False


@router.post("/asignaciones")
def guardar_asignacion(b: AsigIn, request: Request):
    s = _editar(request)
    renglon = _t(b.renglon, "el renglón", 80)
    if renglon.lower() == "otros costos":
        raise HTTPException(422, "Otros Costos no tiene asignaciones.")
    la, inv, items = _hojas()
    adm_all = admin.cargar() or {}
    actual = {a["id"]: a for a in admin.asignaciones_fusion(admin.asignaciones_excel(la, inv), adm_all.get(admin.MOD_ASIG, {}))}
    prev = actual.get(b.id) if b.id else None
    if b.id and not prev:
        raise HTTPException(404, "Esa asignación ya no existe.")
    if b.quitar:
        if not prev:
            raise HTTPException(422, "Falta la asignación que se quita.")
        return _guardar(s, admin.MOD_ASIG, (prev.get("fecha") or _hoy().isoformat())[:7], [{"clave": b.id, "datos": {"eliminado": True, "renglon": prev["renglon"], "nombre": prev["nombre"]}}],
                        f"Asignación quitada: {prev['nombre']} · {prev['renglon']}", {"accion": "quitar", "renglon": prev["renglon"], "nombre": prev["nombre"]})
    eq = admin.es_equipo(renglon)
    nombre = _t(b.nombre, "el nombre del agente", 120)
    _fecha_ok(b.fecha, "la fecha de compra" if eq else "la fecha de asignación")
    ident = _t(b.identificador, "el identificador", 120, False)
    modelo = _t(b.modelo, "la marca y modelo", 120, eq)
    tipo = None
    if eq:
        tipo = b.tipo_equipo or (prev or {}).get("tipo_equipo") or ("Teléfono Celular" if "tel" in renglon.lower() else "Laptop")
        if tipo not in admin.TIPOS_EQUIPO:
            raise HTTPException(422, "El tipo de equipo no es válido.")
        if admin.RENGLON_DE_TIPO[tipo] != renglon:
            raise HTTPException(422, f"Un equipo tipo {tipo} va en «{admin.RENGLON_DE_TIPO[tipo]}».")
        if not ident:
            ident = (prev or {}).get("identificador") or ("EQ-" + uuid.uuid4().hex[:5].upper())
    elif not ident:
        raise HTTPException(422, "Falta el identificador (correo, tag o línea).")
    estado, motivo = "Activo", ""
    if b.baja_fecha:
        _fecha_ok(b.baja_fecha, "la fecha de baja")
        if b.baja_fecha < b.fecha:
            raise HTTPException(422, "La baja no puede ser antes del alta.")
        motivo = _t(b.baja_motivo, "el motivo de la baja", 200)
        estado = "Baja"
    clave = b.id or ("a-" + uuid.uuid4().hex[:10])
    datos = {"renglon": renglon, "nombre": nombre, "identificador": ident or None, "modelo": modelo or None, "tipo_equipo": tipo, "fecha": b.fecha.isoformat(),
             "estado": estado, "baja_fecha": b.baja_fecha.isoformat() if b.baja_fecha else None, "baja_motivo": motivo or None}
    accion = "baja" if estado == "Baja" else ("editar" if b.id else "alta")
    texto = {"baja": "Baja", "editar": "Cambios", "alta": "Asignación añadida"}[accion]
    return _guardar(s, admin.MOD_ASIG, b.fecha.isoformat()[:7], [{"clave": clave, "datos": datos}], f"{texto}: {nombre} · {renglon}", {"accion": accion, "renglon": renglon, "nombre": nombre})


class LicIn(BaseModel):
    renglon: str
    contratado: int = Field(ge=0, le=100000)
    costo_unitario: float = Field(ge=0, lt=1e9)
    desde: dt.date


@router.post("/licencia")
def guardar_licencia(b: LicIn, request: Request):
    s = _editar(request)
    renglon = _t(b.renglon, "el renglón", 80)
    if renglon.lower() == "otros costos":
        raise HTTPException(422, "Otros Costos no tiene contrato de licencias.")
    _fecha_ok(b.desde, "la fecha desde la que rige", hasta_hoy=False)
    datos = {"renglon": renglon, "contratado": b.contratado, "costo_unitario": round(b.costo_unitario, 2), "desde": b.desde.isoformat()}
    return _guardar(s, admin.MOD_LIC, b.desde.isoformat()[:7], [{"clave": f"{renglon}|{datos['desde']}", "datos": datos}], f"Contrato de {renglon}: {b.contratado} a ${b.costo_unitario:,.2f}",
                    {"accion": "contrato", "renglon": renglon, "contratado": b.contratado})


# ------------------------------------------------------------------ rentabilidad y contrato
class ContratoIn(BaseModel):
    desde: dt.date
    plantilla: int = Field(ge=0, le=999)
    costo_posicion: float = Field(ge=0, lt=1e9)
    renta_pct: float = Field(ge=0, le=100)
    firmado: bool
    fecha_firma: Optional[dt.date] = None


@router.post("/contrato")
def guardar_contrato(b: ContratoIn, request: Request):
    s = _editar(request)
    _fecha_ok(b.desde, "la fecha desde la que rige", hasta_hoy=False)
    if b.fecha_firma:
        _fecha_ok(b.fecha_firma, "la fecha de firma")
    if b.firmado and not b.fecha_firma:
        raise HTTPException(422, "Si el contrato está firmado, pon la fecha de firma.")
    datos = {"desde": b.desde.isoformat(), "plantilla": b.plantilla, "costo_posicion": round(b.costo_posicion, 2), "renta_pct": round(b.renta_pct, 2), "firmado": b.firmado,
             "fecha_firma": b.fecha_firma.isoformat() if b.fecha_firma else None, "actualizado": _hoy().isoformat()}
    return _guardar(s, admin.MOD_CTR, b.desde.isoformat()[:7], [{"clave": f"ctr|{datos['desde']}", "datos": datos}], "Datos del contrato", {"accion": "contrato", "plantilla": b.plantilla})
