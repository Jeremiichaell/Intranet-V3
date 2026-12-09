"""Supervisores de campañas con trazabilidad de facturas (Janet, Mesa de Facturación): su parte operativa es la misma que la de un ejecutivo IR (parche 19.0.8).

Busca la factura (empieza a correr su tiempo, sin capturar hora de inicio ni de fin), la tipifica con estatus, comentario y tipo de contacto, y al guardar queda
registrada como actividad Operativa con el tiempo calculado automáticamente. Todo viaja también a la bitácora de facturas con su nombre.
"""
from __future__ import annotations

import datetime as dt
import io
from typing import Any, Dict, List, Optional, Tuple

from app.asistencia import permisos
from app.facturas import motor
from app.operativo import store


def contexto(s: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """{slug, campana, emp, nombre} si este supervisor lo es de una campaña con facturas; None si no."""
    from app.access.profiles import Perfil
    if s.get("perfil") != Perfil.SUPERVISOR.value:
        return None
    try:
        from app.campanas import store as cstore
        for slug, d in cstore.definidas().items():
            if not motor.activo(slug, d.get("nombre", "")) or not motor.es_mesa_ir(d.get("nombre", "")) or not permisos.puede_modificar(slug, s):
                continue
            nombre = str(s.get("nombre") or "")
            emp = ""
            for p in cstore.personal(slug):
                if p.get("rol") == "supervisor" and (permisos._mismo_nombre(nombre, str(p.get("dn") or "")) or permisos._mismo_nombre(nombre, " ".join(str(p.get(k) or "") for k in ("nom", "pat", "mat")))):
                    emp = str(p.get("emp") or "")
                    nombre = " ".join(str(p.get(k) or "") for k in ("nom", "pat", "mat")).strip() or nombre
                    break
            return {"slug": slug, "campana": d.get("nombre", slug), "emp": emp or str(s.get("correo") or ""), "nombre": nombre}
    except Exception:                                                                       # noqa: BLE001
        return None
    return None


def _ahora(ahora: dt.datetime) -> dt.datetime:
    return ahora.replace(tzinfo=None, microsecond=0)


def estado(ctx: Dict[str, Any], ahora: dt.datetime) -> Dict[str, Any]:
    return {"activa": True, "campana": ctx["campana"], "trabajando": motor.trabajo_de(ctx["slug"], ctx["emp"]), "catalogo": motor.catalogo(para_elegir=True), "medios": motor.MEDIOS}


def buscar(ctx: Dict[str, Any], doc: str, ahora: dt.datetime) -> Dict[str, Any]:
    motor.abrir_trabajo(ctx["slug"], ctx["emp"], doc, _ahora(ahora), ctx["nombre"])                        # aquí empieza a correr el tiempo
    r = motor.estado(ctx["slug"], doc, _ahora(ahora))
    return {"encontrada": bool(r), "factura": r}


def nueva(ctx: Dict[str, Any], doc: str, ahora: dt.datetime) -> Dict[str, Any]:
    motor.abrir_trabajo(ctx["slug"], ctx["emp"], doc, _ahora(ahora), ctx["nombre"])
    zonas = motor.zonas_de(ctx["slug"], ctx["emp"])
    return {"ok": True, "factura": motor.crear_nueva(ctx["slug"], doc, ctx["emp"], ctx["nombre"], zonas[0] if zonas else "", _ahora(ahora))}


def _tramo(desde: Optional[str], ahora: dt.datetime) -> Tuple[str, str]:
    """Inicio y fin (HH:MM) del tiempo corrido; mínimo un minuto."""
    fin = store.hhmm(ahora)
    ini = store.hhmm(dt.datetime.fromisoformat(desde)) if desde and desde[:10] == ahora.date().isoformat() else fin
    if store.a_min(fin) <= store.a_min(ini):
        ini = store.hhmm(ahora - dt.timedelta(minutes=1)) if store.a_min(fin) > 0 else "00:00"
        if store.a_min(fin) <= store.a_min(ini):
            fin = "00:01"
    return ini, fin


def regresar(ctx: Dict[str, Any], correo: str, ahora: dt.datetime) -> None:
    """«Regresar»: no tipifica; el tiempo con la factura queda como actividad Operativa de consulta."""
    ahora = _ahora(ahora)
    desde = motor.trabajo_desde(ctx["slug"], ctx["emp"])
    c = motor.regresar_trabajo(ctx["slug"], ctx["emp"], ctx["nombre"], ahora)
    if not c:
        return
    ini, fin = _tramo(desde, ahora)
    store.actividad(correo, ahora.date().isoformat(), "Operativa", c["doc"], "", ini, fin, "Consulta: no se registró una nueva tipificación.", store.hhmm(ahora), {"est": "Consulta", "medio": ""})


def guardar(ctx: Dict[str, Any], correo: str, doc: str, est: str, comentarios: str, medio: str, ahora: dt.datetime) -> Dict[str, Any]:
    """Tipifica la factura y deja la actividad Operativa con inicio = cuando la abrió y fin = ahora (calculado, no capturado)."""
    ahora = _ahora(ahora)
    desde = motor.trabajo_desde(ctx["slug"], ctx["emp"])
    r = motor.registrar(ctx["slug"], doc, est, ctx["emp"], ctx["nombre"], ahora, comentarios, medio)      # ValueError si algo no cuadra: no se pierde el tiempo corrido
    motor.cerrar_trabajo(ctx["slug"], ctx["emp"])
    ini, fin = _tramo(desde, ahora)
    store.actividad(correo, ahora.date().isoformat(), "Operativa", doc.strip(), "", ini, fin, comentarios.strip(), store.hhmm(ahora), {"est": est, "medio": medio if medio in motor.MEDIOS else ""})
    return r


def bitacora_xlsx(correo: str, nombre: str, ahora: dt.datetime) -> Tuple[bytes, str]:
    """Todas las actividades registradas por esta persona, día por día."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from app.xlsx_seguro import proteger_libro

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Bitácora de actividades"
    ws.append(["Fecha", "Tipo", "Factura / actividad", "Estatus", "Tipo de contacto", "Inicio", "Fin", "Minutos", "Comentario"])
    todo = store._leer().get(correo.strip().lower()) or {}
    n = 0
    for fecha in sorted(todo):
        for a in sorted(todo[fecha].get("acts") or [], key=lambda x: x.get("ini", "")):
            mins = max(0, store.a_min(a["fin"]) - store.a_min(a["ini"]))
            ws.append([fecha, a.get("tipo", ""), a.get("ref") if a.get("tipo") == "Operativa" else a.get("desc", ""), a.get("est", ""), a.get("medio", ""), a["ini"], a["fin"], mins, a.get("com", "")])
            n += 1
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F3A5F")
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for col, w in zip("ABCDEFGHI", (12, 15, 28, 30, 16, 8, 8, 9, 60)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"
    try:
        proteger_libro(wb)
    except Exception:                                                                       # noqa: BLE001
        pass
    buf = io.BytesIO()
    wb.save(buf)
    limpio = "".join(ch for ch in nombre if ch.isalnum() or ch in " _-").strip().replace(" ", "_") or "supervisor"
    return buf.getvalue(), f"Bitacora_actividades_{limpio}_{ahora.date().isoformat()}.xlsx"
