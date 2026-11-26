"""Correos del flujo de vacaciones (parche 18.24): a Ramsés y a Jeremy (mailer.notify_recipients) cuando un agente solicita, cuando se autoriza y cuando se rechaza."""
from __future__ import annotations

import datetime as dt
import html
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

from app.notify import asistencia as nasis
from app.notify import mailer

TITULOS = {"solicitada": "Vacaciones solicitadas", "autorizada": "Vacaciones autorizadas", "rechazada": "Vacaciones rechazadas"}
INTRO = {"solicitada": "Un agente solicitó vacaciones desde su pantalla. El supervisor todavía no las ha autorizado.",
         "autorizada": "El supervisor autorizó las vacaciones. Los días ya quedaron marcados como vacaciones (V) en Asistencia.",
         "rechazada": "El supervisor rechazó la solicitud de vacaciones. El agente ve el motivo en su pantalla."}
ESTADO = {"solicitada": "Pendiente de autorización del supervisor", "autorizada": "Autorizada", "rechazada": "Rechazada"}


def _rango(it: Dict[str, Any]) -> str:
    return nasis._rango(it["desde"], it["hasta"])


def build(tipo: str, it: Dict[str, Any], supervisores: List[str] | None = None, quien: str = "", now: dt.datetime | None = None) -> Dict[str, str]:
    """Asunto y cuerpo (texto y HTML) del correo. `it` es la solicitud; `quien` = quién autorizó o rechazó."""
    now = now or dt.datetime.now(ZoneInfo("America/Mexico_City"))
    camp = nasis._camp_nombre(it["camp"])
    n = it["dias"]
    subject = f"[Inovitz] {TITULOS[tipo]} · {it['nombre']} · {_rango(it)}"
    filas = [("Agente", it["nombre"]), ("Campaña", camp), ("Fechas", f"{_rango(it)} ({n} {'día' if n == 1 else 'días'} naturales)"), ("Estado", ESTADO[tipo])]
    if tipo == "solicitada" and supervisores:
        filas.append(("Supervisor(es) de la campaña", ", ".join(supervisores[:4])))
    if tipo in ("autorizada", "rechazada") and quien:
        filas.append(("Autorizó" if tipo == "autorizada" else "Rechazó", quien))
    if tipo == "rechazada" and it.get("motivo_rechazo"):
        filas.append(("Motivo", it["motivo_rechazo"]))
    solicitud = it.get("creada") or ""
    if solicitud:
        try:
            filas.append(("Solicitada el", dt.datetime.fromisoformat(solicitud).astimezone(ZoneInfo("America/Mexico_City")).strftime("%d/%m/%Y %H:%M") + " (hora de México)"))
        except ValueError:
            pass
    filas.append(("Aviso enviado", now.strftime("%d/%m/%Y %H:%M") + " (hora de México)"))
    url = nasis._dashboard_url()
    text = INTRO[tipo] + "\n\n" + "\n".join(f"{k}: {v}" for k, v in filas) + (f"\n\nVer en el dashboard: {url}" if url else "") + "\n\nAviso automático del dashboard de Inovitz."
    rows = "".join(f'<tr><td style="padding:4px 14px 4px 0;color:#6b6b6b;vertical-align:top">{html.escape(k)}</td><td style="padding:4px 0"><b>{html.escape(str(v))}</b></td></tr>' for k, v in filas)
    body = (f'<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;color:#222"><p style="margin:0 0 12px">{html.escape(INTRO[tipo])}</p><table style="border-collapse:collapse">{rows}</table>'
            + (f'<p style="margin:14px 0 0"><a href="{html.escape(url)}">Ver en el dashboard</a></p>' if url else "")
            + '<p style="margin:14px 0 0;color:#8a8a8a;font-size:12px">Aviso automático del dashboard de Inovitz.</p></div>')
    return {"subject": subject, "text": text, "html": body}


def notify(tipo: str, it: Dict[str, Any], quien: str = "") -> None:
    """Envía el correo y deja constancia en la bitácora de la campaña. Nunca lanza (un correo que no sale no debe tumbar la solicitud)."""
    from app.asistencia import permisos, store
    try:
        to = mailer.notify_recipients()
        sup = permisos.supervisores(it["camp"]) if tipo == "solicitada" else None
        sup = [s for s in (sup or []) if "@" not in s] or sup
        m = build(tipo, it, sup, quien)
        ok, detail = mailer.send(to, m["subject"], m["text"], m["html"])
        store.log_event(it["camp"], quien or it["nombre"], "correo", {"ok": ok, "detalle": detail, "para": len(to), "asunto": m["subject"]})
    except Exception as e:                                      # noqa: BLE001
        try:
            store.log_event(it["camp"], quien or it["nombre"], "correo", {"ok": False, "detalle": f"error: {str(e)[:200]}"})
        except Exception:                                       # noqa: BLE001
            pass
