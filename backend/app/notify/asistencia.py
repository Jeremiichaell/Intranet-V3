"""Aviso por correo de incidencias de asistencia (registro, cambio o baja) a gerencia."""
from __future__ import annotations

import datetime as dt
import html
import os
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

from app.notify import mailer

ETIQUETAS = {"D": "Descanso", "V": "Vacaciones", "VU": "Vacación urgente (permiso especial)", "RM": "Retardo puesto a mano", "INCG": "Incapacidad", "BAJA": "Baja del proyecto", "FJ": "Falta justificada", "FI": "Falta injustificada", "G": "Guardia de fin de semana", "GP": "Guardia presencial (checador)", "AM": "Asistencia manual"}
MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def _dia(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    return f"{d.day} {MESES[d.month - 1]} {d.year}"


def _rango(desde: str, hasta: str) -> str:
    return _dia(desde) if desde == hasta else f"del {_dia(desde)} al {_dia(hasta)}"


def _dashboard_url() -> str:
    u = os.environ.get("DASHBOARD_URL")
    if u:
        return u
    try:
        from app.config import config
        return config.entra.redirect_uri.rsplit("/auth/", 1)[0] + "/"
    except Exception:                                           # noqa: BLE001
        return ""


def _camp_nombre(slug: str) -> str:
    """Nombre de la campaña como se ve en el dash (Conekta, Getnet Onboarding, Ingersoll Rand Leads…); si no se encuentra, el identificador con mayúscula."""
    if slug == "lider":
        return "Liderazgo y administración"
    try:
        from app.campanas import store as cstore
        n = (cstore.definidas().get(slug) or {}).get("nombre")
        if n:
            return str(n)
    except Exception:                                                              # noqa: BLE001
        pass
    return str(slug or "").capitalize()


def build(info: Dict[str, Any], quien: str, campana: str, now: dt.datetime | None = None) -> Dict[str, str]:
    """Arma asunto y cuerpo (texto y HTML). `info` lo llena store.apply_incidencia."""
    now = now or dt.datetime.now(ZoneInfo("America/Mexico_City"))
    accion = {"registro": "Registro", "cambio": "Cambio", "quitar": "Se quitó"}[info["accion"]]
    tipo = ETIQUETAS.get(info.get("codigo") or "", "") if info.get("codigo") else "incidencia registrada"
    ags: List[str] = info["agentes"]
    quienes = ags[0] if len(ags) == 1 else f"{info['n_agentes']} agentes"
    rango = _rango(info["desde"], info["hasta"])
    antes = "; ".join(f"{ETIQUETAS.get(k, k)} ({v} {'día' if v == 1 else 'días'})" for k, v in info.get("antes", {}).items()) or "sin captura"
    camp = _camp_nombre(campana)
    subject = f"[Inovitz] Asistencia {camp}: {accion} {tipo} · {quienes} · {rango}"
    lista = ", ".join(ags) + (f" y {info['n_agentes'] - len(ags)} más" if info["n_agentes"] > len(ags) else "")
    filas = [("Acción", accion + (f": {tipo}" if info.get("codigo") else "")), ("Responsable de la carga", quien), ("Agente(s)", lista),
             ("Fechas", f"{rango} ({info['n_dias']} {'día' if info['n_dias'] == 1 else 'días'})")]
    if info.get("hora_e") and info.get("hora_s"):
        filas.append(("Horario de la guardia", f"{info['hora_e']} a {info['hora_s']}"))
    if info.get("motivo"):
        filas.append(("Motivo", info["motivo"]))
    filas += [("Antes", antes), ("Cuándo", now.strftime("%d/%m/%Y %H:%M") + " (hora de México)")]
    url = _dashboard_url()
    text = f"Asistencia de {camp}: {accion.lower()} de incidencia.\n\n" + "\n".join(f"{k}: {v}" for k, v in filas) + (f"\n\nVer en el dashboard: {url}" if url else "") + \
        "\n\nAviso automático del dashboard de Inovitz."
    rows = "".join(f'<tr><td style="padding:4px 14px 4px 0;color:#6b6b6b;vertical-align:top">{html.escape(k)}</td><td style="padding:4px 0"><b>{html.escape(v)}</b></td></tr>' for k, v in filas)
    body = (f'<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;color:#222"><p style="margin:0 0 12px">Asistencia de {html.escape(camp)}: {html.escape(accion.lower())} de incidencia.</p>'
            f'<table style="border-collapse:collapse">{rows}</table>' + (f'<p style="margin:14px 0 0"><a href="{html.escape(url)}">Ver en el dashboard</a></p>' if url else "") +
            '<p style="margin:14px 0 0;color:#8a8a8a;font-size:12px">Aviso automático del dashboard de Inovitz.</p></div>')
    return {"subject": subject, "text": text, "html": body}


def notify(camp: str, info: Dict[str, Any], quien: str) -> None:
    """Envía el aviso y deja constancia en la bitácora de la campaña. Nunca lanza."""
    from app.asistencia import store
    try:
        to = mailer.notify_recipients()
        m = build(info, quien, camp)
        ok, detail = mailer.send(to, m["subject"], m["text"], m["html"])
        store.log_event(camp, quien, "correo", {"ok": ok, "detalle": detail, "para": len(to), "asunto": m["subject"]})
    except Exception as e:                                      # noqa: BLE001
        try:
            store.log_event(camp, quien, "correo", {"ok": False, "detalle": f"error: {str(e)[:200]}"})
        except Exception:                                       # noqa: BLE001
            pass


def build_salida(info: Dict[str, Any], quien: str, campana: str, now: dt.datetime | None = None) -> Dict[str, str]:
    """Correo de salida anticipada (a Ramsés y a Jeremy, ver mailer.notify_recipients). Asunto: «Salida anticipada · <agente> · dd/mm/aaaa»."""
    now = now or dt.datetime.now(ZoneInfo("America/Mexico_City"))
    d = dt.date.fromisoformat(info["fecha"])
    fecha = f"{d.day:02d}/{d.month:02d}/{d.year}"
    subject = f"Salida anticipada · {info['agente']} · {fecha}"
    filas = [("Agente", info["agente"]), ("Campaña", _camp_nombre(campana)), ("Fecha", fecha), ("Horario", info.get("horario") or "—"), ("Hora de salida", f"{info['hs']} h"),
             ("Motivo", info["motivo"]), ("Registró", quien), ("Cuándo", now.strftime("%d/%m/%Y %H:%M") + " (hora de México)")]
    text = "Se registró una salida anticipada.\n\n" + "\n".join(f"{k}: {v}" for k, v in filas) + "\n\nAviso automático del dashboard de Inovitz."
    rows = "".join(f'<tr><td style="padding:4px 14px 4px 0;color:#6b6b6b;vertical-align:top">{html.escape(k)}</td><td style="padding:4px 0"><b>{html.escape(str(v))}</b></td></tr>' for k, v in filas)
    body = ('<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;color:#222"><p style="margin:0 0 12px">Se registró una salida anticipada.</p>'
            f'<table style="border-collapse:collapse">{rows}</table>'
            '<p style="margin:14px 0 0;color:#8a8a8a;font-size:12px">Aviso automático del dashboard de Inovitz.</p></div>')
    return {"subject": subject, "text": text, "html": body}


def notify_salida(camp: str, info: Dict[str, Any], quien: str) -> None:
    """Envía el aviso de salida anticipada y deja constancia en la bitácora de la campaña. Nunca lanza."""
    from app.asistencia import store
    try:
        to = mailer.notify_recipients()
        m = build_salida(info, quien, camp)
        ok, detail = mailer.send(to, m["subject"], m["text"], m["html"])
        store.log_event(camp, quien, "correo", {"ok": ok, "detalle": detail, "para": len(to), "asunto": m["subject"]})
    except Exception as e:                                      # noqa: BLE001
        try:
            store.log_event(camp, quien, "correo", {"ok": False, "detalle": f"error: {str(e)[:200]}"})
        except Exception:                                       # noqa: BLE001
            pass
