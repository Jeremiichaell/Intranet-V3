"""Correos del flujo de corrección de incidencias (parche 19.0.3): a Ramsés y a Jeremy (mailer.notify_recipients) cuando el agente pide la revisión y cuando el supervisor la
aprueba, la corrige o la rechaza."""
from __future__ import annotations

import datetime as dt
import html
from typing import Any, Dict
from zoneinfo import ZoneInfo

from app.asistencia import correcciones as cor
from app.asistencia import registro
from app.notify import asistencia as nasis
from app.notify import mailer

TITULOS = {"solicitada": "Corrección de incidencia solicitada", "aprobada": "Corrección de incidencia aprobada", "corregida": "Incidencia corregida por el supervisor",
           "rechazada": "Corrección de incidencia rechazada"}
INTRO = {"solicitada": "Un agente pidió desde su pantalla que se revise una incidencia de su récord. El supervisor todavía no responde.",
         "aprobada": "El supervisor aprobó la corrección: Asistencia ya quedó con lo que pidió el agente.",
         "corregida": "El supervisor corrigió la incidencia con otra distinta a la que pidió el agente. Asistencia ya quedó actualizada.",
         "rechazada": "El supervisor rechazó la solicitud: Asistencia no cambió. El agente ve el motivo en su pantalla."}
ESTADO = {"solicitada": "Pendiente de respuesta del supervisor", "aprobada": "Aprobada", "corregida": "Corregida", "rechazada": "Rechazada"}


def _fecha(f: str) -> str:
    d = dt.date.fromisoformat(f)
    return f"{registro.DIAS[d.weekday()]} {d.day:02d}/{d.month:02d}/{d.year}"


def build(tipo: str, it: Dict[str, Any], quien: str = "", now: dt.datetime | None = None) -> Dict[str, str]:
    now = now or dt.datetime.now(ZoneInfo("America/Mexico_City"))
    pub = cor._publico(it)
    subject = f"[Inovitz] {TITULOS[tipo]} · {it['nombre']} · {_fecha(it['fecha'])}"
    filas = [("Agente", it["nombre"]), ("Campaña", nasis._camp_nombre(it["camp"])), ("Día", _fecha(it["fecha"])), ("Decía", pub["actual_texto"]),
             ("Pidió", pub["pedido_texto"]), ("Motivo del agente", it["motivo"]), ("Estado", ESTADO[tipo])]
    if tipo in ("aprobada", "corregida") and pub.get("final_texto"):
        filas.append(("Quedó como", pub["final_texto"]))
    if tipo in ("aprobada", "corregida", "rechazada") and quien:
        filas.append(("Resolvió", quien))
    if tipo in ("aprobada", "corregida", "rechazada") and it.get("nota"):
        filas.append(("Motivo del supervisor" if tipo == "rechazada" else "Nota del supervisor", it["nota"]))
    filas.append(("Aviso enviado", now.strftime("%d/%m/%Y %H:%M") + " (hora de México)"))
    url = nasis._dashboard_url()
    text = INTRO[tipo] + "\n\n" + "\n".join(f"{k}: {v}" for k, v in filas) + (f"\n\nVer en el dashboard: {url}" if url else "") + "\n\nAviso automático del dashboard de Inovitz."
    rows = "".join(f'<tr><td style="padding:4px 14px 4px 0;color:#6b6b6b;vertical-align:top">{html.escape(k)}</td><td style="padding:4px 0"><b>{html.escape(str(v))}</b></td></tr>' for k, v in filas)
    body = (f'<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;color:#222"><p style="margin:0 0 12px">{html.escape(INTRO[tipo])}</p><table style="border-collapse:collapse">{rows}</table>'
            + (f'<p style="margin:14px 0 0"><a href="{html.escape(url)}">Ver en el dashboard</a></p>' if url else "")
            + '<p style="margin:14px 0 0;color:#8a8a8a;font-size:12px">Aviso automático del dashboard de Inovitz.</p></div>')
    return {"subject": subject, "text": text, "html": body}


def notify(tipo: str, it: Dict[str, Any], quien: str = "") -> None:
    """Nunca lanza: un correo que no sale no debe tumbar la solicitud."""
    from app.asistencia import store
    try:
        to = mailer.notify_recipients()
        m = build(tipo, it, quien)
        ok, detail = mailer.send(to, m["subject"], m["text"], m["html"])
        store.log_event(it["camp"], quien or it["nombre"], "correo", {"ok": ok, "detalle": detail, "para": len(to), "asunto": m["subject"]})
    except Exception as e:                                      # noqa: BLE001
        try:
            store.log_event(it["camp"], quien or it["nombre"], "correo", {"ok": False, "detalle": f"error: {str(e)[:200]}"})
        except Exception:                                       # noqa: BLE001
            pass
