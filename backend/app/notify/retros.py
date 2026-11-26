"""Correos de las retros de asistencia: (1) resumen diario de las retros pendientes por más de 48 h sin minuta y (2) retro quitada por un Supervisor."""
from __future__ import annotations

import datetime as dt
import html
import logging
import os
from typing import Any, Dict, List, Tuple
from zoneinfo import ZoneInfo

from app.notify import mailer

log = logging.getLogger("notify.retros")
TZ = ZoneInfo("America/Mexico_City")
TIPOS = {"faltas": "Falta injustificada", "retardos": "Retardos"}
MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def _dia(v: Any) -> str:
    d = v if isinstance(v, dt.date) else dt.date.fromisoformat(str(v)[:10])
    return f"{d.day:02d} {MESES[d.month - 1]} {d.year}"


def _url() -> str:
    u = os.environ.get("DASHBOARD_URL")
    if u:
        return u
    try:
        from app.config import config
        return config.entra.redirect_uri.rsplit("/auth/", 1)[0] + "/"
    except Exception:                                           # noqa: BLE001
        return ""


def _armar(titulo: str, filas: List[Tuple[str, str]], cierre: str = "") -> Tuple[str, str]:
    url = _url()
    text = titulo + "\n\n" + "\n".join(f"{k}: {v}" for k, v in filas) + (f"\n\n{cierre}" if cierre else "") + (f"\n\nVer en el dashboard: {url}" if url else "") + \
        "\n\nAviso automático del dashboard de Inovitz."
    rows = "".join(f'<tr><td style="padding:4px 14px 4px 0;color:#6b6b6b;vertical-align:top">{html.escape(k)}</td><td style="padding:4px 0"><b>{html.escape(str(v))}</b></td></tr>' for k, v in filas)
    body = (f'<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;color:#222"><p style="margin:0 0 12px">{html.escape(titulo)}</p>'
            f'<table style="border-collapse:collapse">{rows}</table>' + (f'<p style="margin:12px 0 0">{html.escape(cierre)}</p>' if cierre else "") +
            (f'<p style="margin:14px 0 0"><a href="{html.escape(url)}">Ver en el dashboard</a></p>' if url else "") +
            '<p style="margin:14px 0 0;color:#8a8a8a;font-size:12px">Aviso automático del dashboard de Inovitz.</p></div>')
    return text, body


MAX_FILAS = 40


def _camp_nombre(slug: str) -> str:
    """Nombre de una campaña dada de alta desde el dashboard (Conekta no lleva etiqueta: es la de siempre)."""
    if not slug or slug == "conekta":
        return ""
    if slug == "lider":
        return "Liderazgo y administración"
    try:
        from app.campanas import store as cstore
        return str((cstore.definidas().get(slug) or {}).get("nombre") or slug)
    except Exception:                                           # noqa: BLE001
        return slug


def build_resumen(lista: List[Dict[str, Any]], ahora: dt.datetime | None = None, plazo_h: int = 48) -> Dict[str, str]:
    """Un solo correo con todas las retros que siguen vencidas (cada una trae nombre, tipo, fecha del evento, nace y texto). Sale una vez al día."""
    ahora = ahora or dt.datetime.now(TZ)
    n = len(lista)

    def _h(v: Dict[str, Any]) -> int:
        nace = dt.date.fromisoformat(str(v.get("nace") or v["fecha"])[:10])
        return int((ahora - dt.datetime.combine(nace, dt.time(0, 0), tzinfo=TZ)).total_seconds() // 3600)

    orden = sorted(lista, key=lambda v: (-_h(v), str(v.get("nombre", ""))))
    filas = []
    for v in orden[:MAX_FILAS]:
        tipo = TIPOS.get(v.get("tipo", ""), "Retro de asistencia")
        cn = _camp_nombre(str(v.get("campana") or ""))
        filas.append((v["nombre"], f"{tipo}{' · ' + cn if cn else ''} · {v.get('texto') or _dia(v['fecha'])} · {_h(v) // 24} d {_h(v) % 24} h sin minuta"))
    if n > MAX_FILAS:
        filas.append(("…", f"y {n - MAX_FILAS} más en el dashboard"))
    filas.append(("Revisión", ahora.strftime("%d/%m/%Y %H:%M") + " (hora de México)"))
    subject = f"[Inovitz] {n} retro{'s' if n != 1 else ''} de asistencia pendiente{'s' if n != 1 else ''} de minuta (más de {plazo_h} h)"
    titulo = f"{'Siguen' if n != 1 else 'Sigue'} {n} retro{'s' if n != 1 else ''} de asistencia sin minuta pasadas las {plazo_h} horas."
    text, body = _armar(titulo, filas,
                        "Este resumen sale una vez al día mientras haya retros sin atender. Si alguna ya se atendió por otro medio, el supervisor puede quitarla con la «x» de la lista de pendientes.")
    return {"subject": subject, "text": text, "html": body}


def build_quitada(d: Dict[str, Any], quien: str, nombre_quien: str, perfil: str, ahora: dt.datetime | None = None) -> Dict[str, str]:
    ahora = ahora or dt.datetime.now(TZ)
    tipo = TIPOS.get(d.get("tipo", ""), "Retro de asistencia")
    cn = _camp_nombre(str(d.get("campana") or ""))
    subject = f"[Inovitz] Retro de asistencia quitada por un supervisor · {d['nombre']} · {tipo} · {_dia(d['fecha'])}" + (f" · {cn}" if cn else "")
    quien_txt = f"{nombre_quien} · {quien} · {perfil}" if nombre_quien else f"{quien} · {perfil}"
    filas = [("Quitó", quien_txt), ("Agente", d["nombre"]), ("Tipo", tipo), ("Evento", d.get("texto") or _dia(d["fecha"])),
             ("Cuándo", ahora.strftime("%d/%m/%Y %H:%M") + " (hora de México)")]
    if cn:
        filas.insert(1, ("Campaña", cn))
    text, body = _armar("Un supervisor quitó una retro de asistencia de la lista de pendientes.", filas,
                        "Queda registrada como «descartada»; Dirección puede restaurarla desde la pestaña Quitadas.")
    return {"subject": subject, "text": text, "html": body}


def _enviar(m: Dict[str, str], etiqueta: str) -> bool:
    to = mailer.notify_recipients()
    ok, detalle = mailer.send(to, m["subject"], m["text"], m["html"])
    log.info("correo %s: ok=%s (%s) para %d: %s", etiqueta, ok, detalle, len(to), m["subject"])
    return ok


def notificar_resumen(lista: List[Dict[str, Any]], ahora: dt.datetime | None = None) -> bool:
    from app.bitacora import retro_avisos
    return _enviar(build_resumen(lista, ahora, retro_avisos.horas()), "resumen diario de retros vencidas")


def notificar_quitada(d: Dict[str, Any], quien: str, nombre_quien: str, perfil: str) -> bool:
    try:
        return _enviar(build_quitada(d, quien, nombre_quien, perfil), "retro quitada")
    except Exception:                                           # noqa: BLE001
        log.exception("no se pudo avisar de la retro quitada")
        return False
