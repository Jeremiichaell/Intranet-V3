#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Calcula, a partir de Bitacora_Conekta_2026.xlsx, los datos reales de KPIs / Calidad /
Producción de Conekta para cada MES (2026-08, 2026-09) y cada DÍA (01-ago al 02-sep-2026)
que sí tiene información capturada, y los deja en un solo JSON listo para embeber en el
HTML del tablero.

Fórmulas ya validadas contra el propio Excel (0 discrepancias en 2996 evaluaciones):
  Puntaje Ponderado = 100 - suma(peso_criterio para cada criterio marcado "No")
"""
import calendar
import json
import math
from collections import defaultdict
from datetime import datetime, date, timedelta

import os
import re

import openpyxl


# Ronda #31 (09-sep-2026, pedido de Jeremy): un ticket abierto (sin Fecha de Cierre) NO siempre
# es un atraso imputable al equipo — "Tickets Diarios" tiene la columna "Estatus del Ticket", y
# cuando vale "Escalado" (esperando a un proveedor externo) o "En Espera" (esperando respuesta del
# cliente) el ticket está detenido por una causa fuera del control del equipo. Jeremy confirmó que
# las alertas de Producción (backlog / tickets sin cerrar) deben contar SOLO lo imputable, para no
# generar una falsa alarma sobre algo que no es responsabilidad de Inovitz.
ESTATUS_NO_IMPUTABLE = {'Escalado', 'En Espera'}


def es_pendiente_imputable(row, idx):
    """True si el ticket sigue abierto por una causa que SÍ es responsabilidad del equipo
    (no está en ESTATUS_NO_IMPUTABLE)."""
    return row[idx['Estatus del Ticket']] not in ESTATUS_NO_IMPUTABLE



# Ronda (22-oct-2026, pedido de Jeremy): el cliente quiere SEGUIMIENTO de pendientes por agente
# dentro de Producción. Un ticket está "pendiente" por su ESTATUS (En Espera / Escalado, o sin
# estatus y sin cierre), NO solo por no tener Fecha de Cierre: un "Resuelto" sin Fecha de Cierre
# es un hueco de captura (se reporta aparte como 'resuelto_sin_cierre'), no un pendiente. Un
# ticket con Fecha de Cierre ya pasada se considera cerrado aunque su estatus siga En Espera
# (inconsistencia que también se reporta).
ESTATUS_PENDIENTES = {'En Espera', 'Escalado'}

# Regla de capacidad (22-oct-2026, Jeremy): cada agente puede atender 4 tickets por hora; con
# jornada de 8 h la capacidad teórica es 32 tickets/día (antes: 480 min ÷ tiempo promedio).
TICKETS_POR_HORA = float(os.getenv('PRODUCCION_TICKETS_POR_HORA', '4'))
HORAS_JORNADA = float(os.getenv('PRODUCCION_HORAS_JORNADA', '8'))
CAPACIDAD_DIA = int(round(TICKETS_POR_HORA * HORAS_JORNADA))

RANGOS_ANTIGUEDAD = [('0-2', 0, 2), ('3-5', 3, 5), ('6-10', 6, 10), ('>10', 11, None)]

# Ronda (24-oct-2026, vistas por perfil): columna nueva 'Motivo de espera' (lista desplegable al final
# de Tickets Diarios, solo para tickets En Espera) = de quién depende que el ticket avance.
# Escalado no usa esta columna: ya dice por sí mismo que está en otra área.
MOTIVOS_ESPERA = {
    'Solicitante no contesta': 'solicitante',
    'Esperando a Conekta': 'conekta',
    'Esperando a un tercero': 'tercero',
    'Pendiente de Inovitz': 'inovitz',
}


def dias_habiles(desde, hasta):
    """Días hábiles (lun-vie) transcurridos después de 'desde' hasta 'hasta' inclusive."""
    if hasta <= desde:
        return 0
    n, cur = 0, desde
    while cur < hasta:
        cur += timedelta(days=1)
        if cur.weekday() < 5:
            n += 1
    return n


def _sla_dias(valor):
    """'72 hrs hábiles' -> 3 (días hábiles). 0/None/vacío -> None (sin SLA)."""
    if valor in (None, '', 0):
        return None
    m = re.search(r'(\d+)', str(valor))
    if not m or int(m.group(1)) == 0:
        return None
    return max(1, int(round(int(m.group(1)) / 24.0)))


def load_estatus_esperado(wb):
    """{subcategoría: 'Resuelto'|'En espera'} desde la pestaña Tipificaciones ({} si no existe)."""
    if 'Tipificaciones' not in wb.sheetnames:
        return {}
    try:
        _, idx, rows = load_sheet(wb, 'Tipificaciones')
        k_sub = next(k for k in idx if k.startswith('Subcategor'))
        k_est = next(k for k in idx if k.startswith('Estatus Esperado'))
    except StopIteration:
        return {}
    out = {}
    for r in rows:
        if r[idx[k_sub]]:
            out[str(r[idx[k_sub]]).strip()] = str(r[idx[k_est]] or '').strip()
    return out


def es_abierto_al_corte(row, idx, corte, estado_actual=False):
    """Ticket recibido hasta 'corte' y aún abierto en esa fecha (ver ESTATUS_PENDIENTES).
    estado_actual=True (meses ya cerrados, pedido de Jeremy 2-dic): un ticket recibido en el mes pero que ya se cerró, aunque haya sido después del corte,
    no cuenta como pendiente de ese mes; solo cuenta lo que sigue abierto hoy."""
    fr = row[idx['Fecha de Recepción']]
    if fr is None or d(fr) > corte:
        return False
    fc = row[idx['Fecha de Cierre']]
    if fc is not None:
        return False if estado_actual else d(fc) > corte
    return row[idx['Estatus del Ticket']] != 'Resuelto'


def build_seguimiento_pendientes(tk_rows, tk_idx, corte, estatus_esperado=None, tipos_ref=None, estado_actual=False):
    """Snapshot de seguimiento de pendientes al 'corte': por agente, con el detalle por folio,
    antigüedad en días hábiles y fuera de SLA. Pensado para la sección Producción.
    Solo agregados por agente (sin lista de folios: la vista del dashboard no los muestra y así el
    JSON no crece)."""
    estatus_esperado = estatus_esperado or {}
    por_agente = defaultdict(lambda: {'tipo': None, 'tickets': []})
    k_motivo = tk_idx.get('Motivo de espera')
    resuelto_sin_cierre = 0
    estatus_inconsistente = 0
    for r in tk_rows:
        fr = r[tk_idx['Fecha de Recepción']]
        if fr is None or d(fr) > corte:
            continue
        st, fc = r[tk_idx['Estatus del Ticket']], r[tk_idx['Fecha de Cierre']]
        if fc is None and st == 'Resuelto':
            resuelto_sin_cierre += 1
        if fc is not None and d(fc) <= corte and st in ESTATUS_PENDIENTES:
            estatus_inconsistente += 1
        if not es_abierto_al_corte(r, tk_idx, corte, estado_actual):
            continue
        sub = (r[tk_idx['Subcategoría de Cierre']] or '').strip()
        dias = dias_habiles(d(fr), corte)
        sla = _sla_dias(r[tk_idx['SLA Esperado (auto)']])
        ag = r[tk_idx['Nombre del Agente']] or '(sin agente)'
        por_agente[ag]['tipo'] = r[tk_idx['Tipo de Agente (auto)']] or por_agente[ag]['tipo']
        motivo = (MOTIVOS_ESPERA.get(str(r[k_motivo]).strip()) if (k_motivo is not None and st == 'En Espera' and r[k_motivo]) else None)
        por_agente[ag]['tickets'].append({
            'folio': r[tk_idx['Folio de Ticket (Conekta)']],
            'subcategoria': sub or None,
            'categoria': r[tk_idx['Categoría (auto)']] or None,
            'recibido': d(fr).isoformat(),
            'dias': dias,
            'sla_dias': sla,
            # Fuera de SLA = lo que el equipo está gestionando (sin escalar) y ya rebasó el SLA (72 hrs hábiles).
            # Un escalado ya está en otra área; incluso el "solicitante no contesta" es del equipo (2 gestiones y cierre).
            'fuera_sla': bool(sla is not None and dias > sla and st != 'Escalado'),
            'estatus': st or 'Sin estatus',
            'posible_olvido': bool(st == 'En Espera' and estatus_esperado.get(sub) == 'Resuelto'),
            'motivo': motivo,
        })
    agentes = []
    antig = {k: 0 for k, _, _ in RANGOS_ANTIGUEDAD}
    todos = []
    for ag, info in por_agente.items():
        if not info['tipo']:                                                  # baja borrada de la hoja Agentes: se recupera su tipo (ver tipos_conocidos)
            info['tipo'] = (tipos_ref or {}).get(ag) or SIN_TIPO
        info['tickets'].sort(key=lambda t: (-t['dias'], str(t['folio'])))
        tks = info['tickets']
        todos.extend(tks)
        agentes.append({
            'nombre': ag, 'tipo': info['tipo'], 'total': len(tks),
            'en_espera': sum(1 for t in tks if t['estatus'] == 'En Espera'),
            'escalado': sum(1 for t in tks if t['estatus'] == 'Escalado'),
            'mas_antiguo_dias': max(t['dias'] for t in tks),
            'fuera_sla': sum(1 for t in tks if t['fuera_sla']),
            'posible_olvido': sum(1 for t in tks if t['posible_olvido']),
        })
        for t in tks:
            for k, lo, hi in RANGOS_ANTIGUEDAD:
                if t['dias'] >= lo and (hi is None or t['dias'] <= hi):
                    antig[k] += 1
                    break
    agentes.sort(key=lambda a: (-a['total'], -a['mas_antiguo_dias'], a['nombre']))
    # Vista Dirección/administrativa (24-oct-2026): tendencia 7 días, denominador del SLA, por vencer
    # y de quién depende lo pendiente. 'tendencia' es None si hace 7 días aún no había datos.
    fechas = [d(r[tk_idx['Fecha de Recepción']]) for r in tk_rows if r[tk_idx['Fecha de Recepción']] is not None]
    previo = corte - timedelta(days=7)
    tendencia = None
    if fechas and previo >= min(fechas):
        n_prev = sum(1 for r in tk_rows if es_abierto_al_corte(r, tk_idx, previo, estado_actual))
        tendencia = {'fecha': previo.isoformat(), 'total': n_prev, 'delta': len(todos) - n_prev}
    con_sla = [t for t in todos if t['sla_dias'] is not None and t['estatus'] != 'Escalado']
    espera = [t for t in todos if t['estatus'] == 'En Espera']
    por_motivo = {k: sum(1 for t in espera if t['motivo'] == k) for k in MOTIVOS_ESPERA.values()}
    por_motivo['sin_motivo'] = sum(1 for t in espera if not t['motivo'])
    # Panorama (24-oct-2026): temas que más se acumulan y cuántos En Espera dependen de que el
    # solicitante/comercio conteste (subcategorías "... no contesta"), para que el texto del
    # dashboard diga algo que los cuadros no dicen.
    cuenta_sub = defaultdict(int)
    for t in todos:
        cuenta_sub[t['subcategoria'] or 'Sin subcategoría'] += 1
    por_subcategoria = [{'nombre': k, 'total': v} for k, v in sorted(cuenta_sub.items(), key=lambda kv: (-kv[1], kv[0]))[:5]]
    espera_externa = sum(1 for t in espera if 'no contesta' in (t['subcategoria'] or '').lower())
    return {
        'corte': corte.isoformat(),
        'tendencia': tendencia,
        'con_sla': len(con_sla),
        'por_vencer': sum(1 for t in con_sla if not t['fuera_sla'] and t['sla_dias'] - t['dias'] <= 1),
        'por_motivo': por_motivo,
        'por_subcategoria': por_subcategoria,
        'espera_externa': espera_externa,
        'total': len(todos),
        'en_espera': sum(a['en_espera'] for a in agentes),
        'escalado': sum(a['escalado'] for a in agentes),
        'mas_antiguo_dias': max((t['dias'] for t in todos), default=0),
        'fuera_sla': sum(a['fuera_sla'] for a in agentes),
        'posible_olvido': sum(a['posible_olvido'] for a in agentes),
        'resuelto_sin_cierre': resuelto_sin_cierre,
        'estatus_inconsistente': estatus_inconsistente,
        'antiguedad': antig,
        'por_agente': agentes,
    }


WEIGHTS_TC = {
    'Solución': 45, 'Proceso / Cumplimiento': 15, 'Personalización': 10,
    'Ortografía y Redacción': 10, 'Tipificación del Ticket': 15, 'Cierre y Experiencia del Cliente': 5,
}
WEIGHTS_EXP = {
    'Ofrece ayuda adicional': 5, 'Tipificación correcta del Ticket': 20, 'Investigación': 20,
    'Conducta Profesional': 10, 'Comprensión Lectora': 5, 'Tiempo de respuesta': 5,
    'Escalaciones y Seguimiento': 10, 'Bienvenida': 5, 'Documentación': 10, 'Ortografía y Redacción': 10,
}
# Etiquetas "bonitas" para mostrar en las barras de criterios (mismo texto ya usado en el HTML).
CRIT_LABEL_TC = {
    'Tipificación del Ticket': 'Tipificación del Ticket',
    'Solución': 'Solución',
    'Proceso / Cumplimiento': 'Proceso / Cumplimiento',
    'Ortografía y Redacción': 'Ortografía y Redacción',
    'Cierre y Experiencia del Cliente': 'Cierre y Exp. del Cliente',
    'Personalización': 'Personalización',
}
CRIT_LABEL_EXP = {
    'Ofrece ayuda adicional': 'Ofrece Ayuda Adicional',
    'Tipificación correcta del Ticket': 'Tipificación Correcta del Ticket',
    'Investigación': 'Investigación',
    'Conducta Profesional': 'Conducta Profesional',
    'Comprensión Lectora': 'Comprensión Lectora',
    'Tiempo de respuesta': 'Tiempo de Respuesta',
    'Escalaciones y Seguimiento': 'Escalaciones y Seguimiento',
    'Bienvenida': 'Bienvenida',
    'Documentación': 'Documentación',
    'Ortografía y Redacción': 'Ortografía y Redacción',
}
CRIT_NOTE_TC = {
    'Tipificación del Ticket': 'Hacer uso de la correcta tipificación de los tickets, según su tema — desde la segmentación del cliente hasta la subcategoría.',
    'Solución': 'El agente identifica correctamente la necesidad del cliente y proporciona una solución completa, correcta y alineada a los procesos establecidos. En caso de requerir escalamiento, informa correctamente el siguiente paso.',
    'Proceso / Cumplimiento': 'Se evalúa el apego a políticas, procedimientos internos y validaciones requeridas para la atención del caso.',
    'Ortografía y Redacción': 'Se evalúa que la comunicación escrita sea clara, profesional y comprensible mediante una correcta ortografía, gramática y redacción.',
    'Cierre y Experiencia del Cliente': 'Se evalúa que el agente confirme la resolución de la solicitud, ofrezca ayuda adicional y concluya la conversación de manera cordial.',
    'Personalización': 'Se evalúa la capacidad del agente para brindar una atención cordial, profesional y adaptada al contexto del cliente.',
}
CRIT_NOTE_EXP = {
    'Ofrece ayuda adicional': 'Se evalúa si el agente ofrece ayuda adicional antes de concluir la conversación.',
    'Tipificación correcta del Ticket': 'Hacer uso de la correcta tipificación de los tickets, según su tema.',
    'Investigación': 'Se evalúa la calidad de la investigación realizada por el agente antes de responder al cliente.',
    'Conducta Profesional': 'Se evalúa la capacidad del agente para brindar una atención cordial, profesional y adaptada al contexto del cliente.',
    'Comprensión Lectora': 'Se evalúa si el agente comprendió correctamente la solicitud del cliente antes de responder.',
    'Tiempo de respuesta': 'Se evalúa si el agente respondió dentro del tiempo esperado.',
    'Escalaciones y Seguimiento': 'Se evalúa el correcto seguimiento y escalación de los casos que lo requieren.',
    'Bienvenida': 'Se evalúa la calidad de la bienvenida brindada al cliente al inicio de la conversación.',
    'Documentación': 'Se evalúa si el agente documentó correctamente el caso.',
    'Ortografía y Redacción': 'Se evalúa que la comunicación escrita sea clara, profesional y comprensible mediante una correcta ortografía, gramática y redacción.',
}

MESES = ['Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto','Septiembre','Octubre','Noviembre','Diciembre']


def d(v):
    return v.date() if isinstance(v, datetime) else v


def load_sheet(wb, name):
    ws = wb[name]
    headers = [c.value for c in ws[1]]
    idx = {h: i for i, h in enumerate(headers)}
    rows = []
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row, values_only=True):
        rows.append(row)
    if name == 'Tickets Diarios':
        return normaliza_tickets(headers, idx, rows)
    return headers, idx, rows


# Parche 18.29: «Tickets Diarios» pasa al layout del reporte de Conekta:
#   Estatus | ID | Fecha Asignacion | Agente | Fecha inicio | Fecha Primer contacto | Fecha Fin | Hora de asignacion | Fecha de cierre | Hora de cierre |
#   Tipificacion | 1er contacto en segundos | Respuesta final minutos | (Tipo de Agente (auto) | Categoría (auto) | SLA Esperado (auto) | Notas)
# Todo el cálculo del dash sigue trabajando con los nombres de columna de siempre (Fecha de Recepción, Folio de Ticket (Conekta), ...), así que aquí se
# traduce la hoja nueva a esos nombres. Las columnas calculadas (hora de asignación, cierre, 1er contacto, respuesta final) se vuelven a calcular en
# Python a partir de las fechas capturadas: no se depende de que el Excel haya guardado el resultado de sus fórmulas.
TICKETS_LAYOUT_NUEVO = ('Fecha inicio', 'Fecha Fin', 'Estatus', 'Agente')
TICKETS_LEGACY = ['ID de Ticket', 'Fecha de Llegada del Ticket', 'Hora de Llegada del Ticket', 'Fecha de Recepción', 'Hora de Recepción', 'Folio de Ticket (Conekta)',
                  'Nombre del Agente', 'Tipo de Agente (auto)', 'Subcategoría de Cierre', 'Categoría (auto)', 'SLA Esperado (auto)', 'Estatus del Ticket',
                  'Fecha de Cierre', 'Hora de Cierre', 'Notas']
TICKETS_EXTRA = ['Fecha inicio', 'Fecha Primer contacto', 'Fecha Fin', '1er contacto en segundos', 'Respuesta final minutos']
_TICKETS_CONSUMIDAS = {'Estatus', 'ID', 'Fecha Asignacion', 'Agente', 'Fecha inicio', 'Fecha Primer contacto', 'Fecha Fin', 'Hora de asignacion', 'Fecha de cierre',
                       'Hora de cierre', 'Tipificacion', '1er contacto en segundos', 'Respuesta final minutos'}


def _dt_valor(v):
    """datetime/date/'23/11/2026 08:15'/'2026-11-23 08:15' -> datetime, o None."""
    if isinstance(v, datetime):
        return v
    if isinstance(v, date):
        return datetime(v.year, v.month, v.day)
    if isinstance(v, str):
        t = v.strip()
        for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d-%m-%Y %H:%M", "%d/%m/%Y", "%Y-%m-%d"):
            try:
                return datetime.strptime(t, fmt)
            except ValueError:
                continue
    return None


def normaliza_tickets(headers, idx, rows):
    """Si la hoja trae el layout nuevo, la devuelve con los nombres de siempre (más las columnas de tiempos); si no, igual que venía."""
    if not all(h in idx for h in TICKETS_LAYOUT_NUEVO) or 'Fecha de Recepción' in idx:
        return headers, idx, rows
    nuevos_h = TICKETS_LEGACY + TICKETS_EXTRA + [h for h in headers if h and h not in _TICKETS_CONSUMIDAS and h not in TICKETS_LEGACY and h not in TICKETS_EXTRA]
    pasan = [h for h in nuevos_h[len(TICKETS_LEGACY) + len(TICKETS_EXTRA):]]
    g = lambda r, h: (r[idx[h]] if h in idx and idx[h] < len(r) else None)
    salida, ignoradas = [], []
    for n, r in enumerate(rows):
        if all(c in (None, '') for c in r):
            salida.append(tuple([None] * len(nuevos_h)))
            continue
        ini, pc, fin = _dt_valor(g(r, 'Fecha inicio')), _dt_valor(g(r, 'Fecha Primer contacto')), _dt_valor(g(r, 'Fecha Fin'))
        for h, crudo, val in (('Fecha inicio', g(r, 'Fecha inicio'), ini), ('Fecha Primer contacto', g(r, 'Fecha Primer contacto'), pc), ('Fecha Fin', g(r, 'Fecha Fin'), fin)):
            if crudo not in (None, '') and val is None:
                ignoradas.append((n + 2, h, crudo))
        if fin and fin.date() > date.today() + timedelta(days=1):                  # un cierre futuro (2062 por 2026) es error de captura: se ignora
            ignoradas.append((n + 2, 'Fecha Fin', fin.isoformat()[:10] + ' (fecha futura)'))
            fin = None
        asig = _dt_valor(g(r, 'Fecha Asignacion'))
        if str(g(r, 'Estatus') or '').strip() != 'Resuelto':
            fin_cierre = None                                                        # En Espera/Escalado siguen abiertos aunque traigan «Fecha Fin» (la última vez que se tocó): no hay cierre
        else:
            fin_cierre = fin
        rec = ini or asig
        seg = round((pc - ini).total_seconds()) if ini and pc and pc >= ini else None
        mins = round((fin - pc).total_seconds() / 60.0, 1) if pc and fin and fin >= pc else None
        sla = g(r, 'SLA Esperado (auto)')
        base = {
            'ID de Ticket': None, 'Fecha de Llegada del Ticket': asig, 'Hora de Llegada del Ticket': None,
            # Un ticket asignado que nadie ha empezado (sin «Fecha inicio») también se recibió: cae en el día de su asignación. Sin esto no contaba
            # en ningún mes y los pendientes del dash quedaban por debajo de los «En Espera» del Excel.
            'Fecha de Recepción': datetime(rec.year, rec.month, rec.day) if rec else None, 'Hora de Recepción': rec.time() if rec else None,
            'Folio de Ticket (Conekta)': g(r, 'ID'), 'Nombre del Agente': g(r, 'Agente'), 'Tipo de Agente (auto)': g(r, 'Tipo de Agente (auto)') or None,
            'Subcategoría de Cierre': g(r, 'Tipificacion'), 'Categoría (auto)': g(r, 'Categoría (auto)') or None, 'SLA Esperado (auto)': sla if sla != '' else None,
            'Estatus del Ticket': g(r, 'Estatus'),
            'Fecha de Cierre': datetime(fin_cierre.year, fin_cierre.month, fin_cierre.day) if fin_cierre else None, 'Hora de Cierre': fin_cierre.time() if fin_cierre else None,
            'Notas': g(r, 'Notas'),
            'Fecha inicio': ini, 'Fecha Primer contacto': pc, 'Fecha Fin': fin, '1er contacto en segundos': seg, 'Respuesta final minutos': mins}
        for h in pasan:
            base[h] = g(r, h)
        salida.append(tuple(base.get(h) for h in nuevos_h))
    for fila, h, v in ignoradas[:20]:
        print(f"AVISO: Tickets Diarios, fila {fila}: «{h}» trae «{v}», que no es una fecha con hora; se ignoró esa celda.")
    return nuevos_h, {h: i for i, h in enumerate(nuevos_h)}, salida


def integra_tiempos_kpi(kpi_headers, kpi_idx, kpi_rows, tk_idx, tk_rows):
    """Parche 18.29: la 1ª Respuesta (seg) y la Respuesta Final (min) de «KPIs Diarios» salen de los tickets que ya traen «Fecha Primer contacto»:
    promedio por agente y por día de «Fecha inicio». Donde hay dato de tickets manda sobre lo capturado a mano; donde no lo hay (el histórico anterior al
    layout nuevo) se queda lo que ya estaba. Si el agente-día no tenía renglón de KPIs, se crea (sin Calidad ni CSAT). Devuelve (actualizados, creados)."""
    need = ('Fecha de Recepción', 'Nombre del Agente', '1er contacto en segundos', 'Respuesta final minutos')
    if not all(h in tk_idx for h in need) or not all(h in kpi_idx for h in ('Fecha', 'Nombre del Agente', '1ª Respuesta (seg)', 'Respuesta Final (min)')):
        return 0, 0
    grupos = defaultdict(lambda: {'seg': [], 'min': [], 'tipo': None})
    for r in tk_rows:
        f, nom = r[tk_idx['Fecha de Recepción']], r[tk_idx['Nombre del Agente']]
        if 'Fecha inicio' in tk_idx and r[tk_idx['Fecha inicio']] is not None:
            f = r[tk_idx['Fecha inicio']]                                       # 19.0.3: el día es el de «Fecha inicio»: ahí empieza a trabajar el ejecutivo el ticket
        if f is None or not nom:
            continue
        gp = grupos[(d(f), str(nom).strip())]
        gp['tipo'] = gp['tipo'] or r[tk_idx['Tipo de Agente (auto)']] if 'Tipo de Agente (auto)' in tk_idx else gp['tipo']
        s_, m_ = r[tk_idx['1er contacto en segundos']], r[tk_idx['Respuesta final minutos']]
        if isinstance(s_, (int, float)) and not isinstance(s_, bool):
            gp['seg'].append(s_)
        if isinstance(m_, (int, float)) and not isinstance(m_, bool):
            gp['min'].append(m_)
    existentes = {}
    for n, r in enumerate(kpi_rows):
        if r[kpi_idx['Fecha']] is not None and r[kpi_idx['Nombre del Agente']]:
            existentes[(d(r[kpi_idx['Fecha']]), str(r[kpi_idx['Nombre del Agente']]).strip())] = n
    actualizados = creados = 0
    for clave, gp in sorted(grupos.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        if not gp['seg'] and not gp['min']:
            continue
        r1 = round(sum(gp['seg']) / len(gp['seg']), 1) if gp['seg'] else None
        rf = round(sum(gp['min']) / len(gp['min']), 1) if gp['min'] else None
        if clave in existentes:
            fila = list(kpi_rows[existentes[clave]])
            if r1 is not None:
                fila[kpi_idx['1ª Respuesta (seg)']] = r1
            if rf is not None:
                fila[kpi_idx['Respuesta Final (min)']] = rf
            kpi_rows[existentes[clave]] = tuple(fila)
            actualizados += 1
        else:
            fila = [None] * len(kpi_headers)
            fila[kpi_idx['Fecha']] = datetime(clave[0].year, clave[0].month, clave[0].day)
            fila[kpi_idx['Nombre del Agente']] = clave[1]
            if 'Tipo de Agente (auto)' in kpi_idx:
                fila[kpi_idx['Tipo de Agente (auto)']] = gp['tipo']
            fila[kpi_idx['1ª Respuesta (seg)']], fila[kpi_idx['Respuesta Final (min)']] = r1, rf
            kpi_rows.append(tuple(fila))
            creados += 1
    if actualizados or creados:
        print(f"AVISO: KPIs Diarios: 1ª Respuesta y Respuesta Final tomadas de Tickets Diarios en {actualizados} renglón(es) y {creados} nuevo(s).")
    return actualizados, creados


def _fecha_texto(v):
    """Una fecha capturada como texto (2026-11-19 o 19/11/2026) se lee como fecha; lo que no se entiende da None."""
    t = str(v).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(t, fmt)
        except ValueError:
            continue
    return None


def sanear_fechas(rows, idx, columnas, hoja, no_futuras=()):
    """Parche 18.22: una celda de fecha con texto (o con una fecha escrita a mano) rompía todo el recálculo y el dash se quedaba con los datos
    del día anterior. Ahora se lee si se entiende y, si no, se ignora esa celda y se deja el aviso en el log con la fila."""
    ignoradas = []
    for n, r in enumerate(rows):
        for c in columnas:
            if c not in idx:
                continue
            v = r[idx[c]]
            if v is None:
                continue
            if isinstance(v, (datetime, date)):
                # Parche 18.29: una fecha de cierre futura es un error de captura (ej. 2062 por 2026). Contaba el ticket Resuelto como pendiente
                # (el «uno de más» de Pendientes). Se ignora la celda y el ticket queda como «resuelto sin fecha de cierre».
                if c in no_futuras and d(v) > date.today() + timedelta(days=1):
                    ignoradas.append((n + 2, c, v.isoformat()[:10] + ' (fecha futura)'))
                    r = tuple(None if i == idx[c] else x for i, x in enumerate(r))
                    rows[n] = r
                continue
            nuevo = _fecha_texto(v) if isinstance(v, str) else None
            if nuevo is None:
                ignoradas.append((n + 2, c, v))
            r = tuple(nuevo if i == idx[c] else x for i, x in enumerate(r))
        rows[n] = r
    for fila, c, v in ignoradas[:20]:
        print(f"AVISO: {hoja}, fila {fila}: «{c}» trae «{v}», que no es una fecha; se ignoró esa celda.")
    return len(ignoradas)


def _numero_texto(v, factor_tiempo=1.0):
    """Una cifra capturada como texto («97.0%», «97,5», « 88 ») se lee como número; un valor de hora/duración se pasa a segundos × factor_tiempo.
    Lo que no se entiende da None."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, timedelta):
        return v.total_seconds() * factor_tiempo
    if hasattr(v, 'hour') and hasattr(v, 'minute') and not hasattr(v, 'year'):          # datetime.time
        return (v.hour * 3600 + v.minute * 60 + v.second) * factor_tiempo
    if isinstance(v, str):
        t = v.strip().replace('%', '').replace(' ', '')
        if t.count(',') == 1 and '.' not in t:
            t = t.replace(',', '.')
        try:
            return float(t)
        except ValueError:
            return None
    return None


def sanear_numeros(rows, idx, columnas, hoja):
    """Parche 18.23: una celda de cifra con texto (el CSAT «97.0%» del 6-nov) tiraba todo el recálculo. Ahora se lee el número; si no se entiende
    se ignora esa celda y queda una línea AVISO en el log con la hoja y la fila. `columnas` = {nombre: factor} (factor solo para horas/duraciones)."""
    ignoradas, leidas = [], 0
    for n, r in enumerate(rows):
        cambiado = False
        r2 = list(r)
        for c, factor in columnas.items():
            if c not in idx:
                continue
            v = r[idx[c]]
            if v is None or (isinstance(v, (int, float)) and not isinstance(v, bool)):
                continue
            nuevo = _numero_texto(v, factor)
            if nuevo is None:
                ignoradas.append((n + 2, c, v))
            else:
                leidas += 1
            r2[idx[c]] = nuevo
            cambiado = True
        if cambiado:
            rows[n] = tuple(r2)
    for fila, c, v in ignoradas[:20]:
        print(f"AVISO: {hoja}, fila {fila}: «{c}» trae «{v}», que no es un número; se ignoró esa celda.")
    if leidas:
        print(f"AVISO: {hoja}: {leidas} celda(s) con cifra escrita como texto se leyeron como número.")
    return len(ignoradas)


def fmt_mmss(total_seconds):
    total_seconds = round(total_seconds)
    m, s = divmod(total_seconds, 60)
    return f"{m}:{s:02d}"


def fmt_hhmm_or_min(total_minutes):
    # Igual que el original: si pasa de 60 min se muestra H:MM, si no, "MM:SS" con decimales de min.
    if total_minutes >= 60:
        h = int(total_minutes // 60)
        m = round(total_minutes - h * 60)
        return f"{h}:{m:02d}"
    else:
        m = int(total_minutes)
        s = round((total_minutes - m) * 60)
        if s == 60:
            m += 1
            s = 0
        return f"{m}:{s:02d}"


def band_pct(value, meta, warn_margin=5):
    if value >= meta:
        return 'good'
    if value >= meta - warn_margin:
        return 'warning'
    return 'critical'


def band_time(value_seconds, meta_seconds, warn_factor=1.2):
    if value_seconds <= meta_seconds:
        return 'good'
    if value_seconds <= meta_seconds * warn_factor:
        return 'warning'
    return 'critical'


def ring_offset(fraction, circumference=326.73):
    fraction = max(0.0, min(1.0, fraction))
    return round(circumference * (1 - fraction), 2)


def mean(vals):
    vals = [v for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]   # 18.23: un texto suelto ya no tira el cálculo
    return sum(vals) / len(vals) if vals else None


def build_kpis_period(kpi_rows, kpi_idx, date_filter):
    """date_filter(fecha) -> bool. Regresa el bloque de datos para la ficha de KPIs."""
    sub = [r for r in kpi_rows if r[kpi_idx['Fecha']] is not None and date_filter(d(r[kpi_idx['Fecha']]))]
    out = {}
    metrics = [
        ('calidad', 'Calidad (%)', 'pct', 90, None),
        ('csat', 'CSAT (%)', 'pct', 90, None),
        ('primera_respuesta', '1ª Respuesta (seg)', 'time_sec', 900, None),      # meta <= 15:00 min
        ('respuesta_final', 'Respuesta Final (min)', 'time_min', 120, None),     # meta <= 2:00 h = 120 min
    ]
    for key, col, kind, meta, _ in metrics:
        exp_vals = [r[kpi_idx[col]] for r in sub if r[kpi_idx['Tipo de Agente (auto)']] == 'Experts/SMB' and r[kpi_idx[col]] is not None]
        tc_vals = [r[kpi_idx[col]] for r in sub if r[kpi_idx['Tipo de Agente (auto)']] == 'Tech Champs' and r[kpi_idx[col]] is not None]
        exp_avg = mean(exp_vals)
        tc_avg = mean(tc_vals)
        groups_present = [v for v in (exp_avg, tc_avg) if v is not None]
        overall = mean(groups_present) if groups_present else None
        out[key] = {
            'overall': overall, 'exp': exp_avg, 'tc': tc_avg,
            'n_exp': len(exp_vals), 'n_tc': len(tc_vals),
            'kind': kind, 'meta': meta,
        }
    out['n_dias'] = len(set(d(r[kpi_idx['Fecha']]) for r in sub))
    out['tiene_datos'] = bool(sub)

    # Ronda (21-sep-2026, pedido de Jeremy): desglose por agente nombrado, para el "por qué"
    # / "quién" detrás del movimiento de cada KPI mes contra mes. La hoja "KPIs Diarios" trae
    # 'Nombre del Agente' por renglón, así que este desglose es dato real capturado — no es
    # estimado ni generado por IA.
    by_agent_rows = defaultdict(list)
    for r in sub:
        nombre = r[kpi_idx['Nombre del Agente']]
        if nombre is None:
            continue
        by_agent_rows[nombre].append(r)

    by_agent = {}
    for nombre, rows in by_agent_rows.items():
        tipos = [r[kpi_idx['Tipo de Agente (auto)']] for r in rows if r[kpi_idx['Tipo de Agente (auto)']]]
        tipo = tipos[0] if tipos else None
        entry = {'tipo': tipo, 'n_dias': len(set(d(r[kpi_idx['Fecha']]) for r in rows))}
        for key, col, kind, meta, _ in metrics:
            vals = [r[kpi_idx[col]] for r in rows if r[kpi_idx[col]] is not None]
            entry[key] = mean(vals)
        by_agent[nombre] = entry
    out['by_agent'] = by_agent

    return out


def _puntaje(v):
    """El puntaje como número, o None si la celda está vacía o no es un número (por ejemplo texto o un error de Excel)."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if v == v else None                                      # NaN también cuenta como vacío
    try:
        t = str(v).strip().replace('%', '').replace(',', '.')
        return float(t) if t else None
    except ValueError:
        return None


def build_calidad_period(tc_rows, tc_idx, exp_rows, exp_idx, date_filter):
    sub_tc = [r for r in tc_rows if r[tc_idx['Fecha']] is not None and date_filter(d(r[tc_idx['Fecha']]))]
    sub_exp = [r for r in exp_rows if r[exp_idx['Fecha']] is not None and date_filter(d(r[exp_idx['Fecha']]))]

    def agent_scores(rows, idx):
        # Las evaluaciones con el «Puntaje Ponderado (%)» vacío (o que no es número) no entran al promedio ni al ranking:
        # antes una sola celda vacía hacía fallar toda la actualización (ranking.sort con None).
        by_agent = defaultdict(list)
        for r in rows:
            punt = _puntaje(r[idx['Puntaje Ponderado (%)']])
            if punt is not None:
                by_agent[r[idx['Nombre del Agente']]].append(punt)
        return {a: mean(v) for a, v in by_agent.items()}, {a: len(v) for a, v in by_agent.items()}

    tc_scores, tc_counts = agent_scores(sub_tc, tc_idx)
    exp_scores, exp_counts = agent_scores(sub_exp, exp_idx)

    tc_avg = mean(list(tc_scores.values()))
    exp_avg = mean(list(exp_scores.values()))
    groups_present = [v for v in (tc_avg, exp_avg) if v is not None]
    overall = mean(groups_present) if groups_present else None

    def crit_breakdown(rows, idx, weights, labels, notes):
        n = len(rows)
        bars = []
        for crit, w in weights.items():
            fails = sum(1 for r in rows if r[idx[crit]] == 'No')
            fail_rate = (fails / n) if n else 0.0
            pts = w * fail_rate
            bars.append({
                'crit': labels[crit], 'weight': w, 'fail_rate': fail_rate,
                'fails': fails, 'pts': pts, 'note': notes[crit],
            })
        bars.sort(key=lambda b: b['pts'], reverse=True)
        max_pts = bars[0]['pts'] if bars and bars[0]['pts'] > 0 else 1
        for b in bars:
            b['width'] = round((b['pts'] / max_pts) * 100) if max_pts else 0
            if b['width'] >= 90:
                b['cls'] = 'critical'
            elif b['width'] >= 40:
                b['cls'] = 'warning'
            else:
                b['cls'] = 'neutral'
        return bars

    bars_tc = crit_breakdown(sub_tc, tc_idx, WEIGHTS_TC, CRIT_LABEL_TC, CRIT_NOTE_TC)
    bars_exp = crit_breakdown(sub_exp, exp_idx, WEIGHTS_EXP, CRIT_LABEL_EXP, CRIT_NOTE_EXP)

    ranking = []
    for a, s in tc_scores.items():
        ranking.append({'nombre': a, 'tipo': 'Tech Champs', 'score': s, 'evals': tc_counts[a]})
    for a, s in exp_scores.items():
        ranking.append({'nombre': a, 'tipo': 'Customer Operations', 'score': s, 'evals': exp_counts[a]})
    ranking.sort(key=lambda r: (r['score'] is None, r['score'] if r['score'] is not None else 0))

    # Ronda (21-sep-2026, pedido de Jeremy): mismo modelo de desglose por agente que ya se usa
    # en KPIs Diarios (build_kpis_period) — necesario para poder diagnosticar mes contra mes
    # quién explica el movimiento del score de Calidad Interna, no solo verlo en el ranking del
    # periodo actual.
    by_agent = {}
    for a, s in tc_scores.items():
        by_agent[a] = {'tipo': 'Tech Champs', 'score': s, 'evals': tc_counts[a]}
    for a, s in exp_scores.items():
        by_agent[a] = {'tipo': 'Customer Operations', 'score': s, 'evals': exp_counts[a]}

    return {
        'overall': overall, 'customer_operations': exp_avg, 'tech_champs': tc_avg,
        'n_customer_operations': len(sub_exp), 'n_tech_champs': len(sub_tc),
        'n_agentes_co': len(exp_scores), 'n_agentes_tc': len(tc_scores),
        'bars_tc': bars_tc, 'bars_exp': bars_exp, 'ranking': ranking, 'by_agent': by_agent,
        'tiene_datos': bool(sub_tc or sub_exp),
    }


SIN_TIPO = 'Sin clasificar'


def tipos_conocidos(tk_rows, tk_idx, tc_rows=None, tc_idx=None, exp_rows=None, exp_idx=None):
    """{agente: tipo} para quien perdió su «Tipo de Agente (auto)» (27-nov-2026).

    Ese campo se calcula contra la hoja Agentes: cuando alguien se da de baja y se borra de ahí, sus tickets
    viejos quedan sin tipo y el dashboard lo mostraba como «null». Se recupera, en este orden, de (1) cualquier
    otro ticket suyo que sí lo traiga, (2) la hoja de Calidad en la que aparece (Experts -> Experts/SMB, que el
    dashboard enseña como Customer Operations; Tech Champs -> Tech Champs)."""
    out = {}
    if 'Tipo de Agente (auto)' in tk_idx and 'Nombre del Agente' in tk_idx:
        for r in tk_rows:
            t = r[tk_idx['Tipo de Agente (auto)']]
            if t:
                out[r[tk_idx['Nombre del Agente']]] = t
    for rows, idx, tipo in ((exp_rows, exp_idx, 'Experts/SMB'), (tc_rows, tc_idx, 'Tech Champs')):
        if rows and idx and 'Nombre del Agente' in idx:
            for r in rows:
                n = r[idx['Nombre del Agente']]
                if n and n not in out:
                    out[n] = tipo
    return out


def build_produccion_period(tk_rows, tk_idx, date_filter, cap_start=None, cap_end=None, agentes_baja=None, tipos_ref=None):
    sub = [r for r in tk_rows if r[tk_idx['Fecha de Recepción']] is not None and date_filter(d(r[tk_idx['Fecha de Recepción']]))]

    recibidos = len(sub)
    resueltos_mismo_dia = sum(
        1 for r in sub
        if r[tk_idx['Fecha de Cierre']] is not None and d(r[tk_idx['Fecha de Cierre']]) == d(r[tk_idx['Fecha de Recepción']])
    )
    # Ronda (22-oct-2026): "sin cerrar" = pendiente por ESTATUS (ver ESTATUS_PENDIENTES): sin Fecha
    # de Cierre Y estatus distinto de Resuelto. Un Resuelto sin Fecha de Cierre es un hueco de
    # captura ('resuelto_sin_cierre'), no un pendiente — si no, 650 tickets ya resueltos inflarían
    # el KPI de pendientes imputables.
    def _sin_cerrar(r):
        return r[tk_idx['Fecha de Cierre']] is None and r[tk_idx['Estatus del Ticket']] != 'Resuelto'
    sin_cerrar = sum(1 for r in sub if _sin_cerrar(r))
    resuelto_sin_cierre = sum(
        1 for r in sub
        if r[tk_idx['Fecha de Cierre']] is None and r[tk_idx['Estatus del Ticket']] == 'Resuelto'
    )
    # Ronda #31: de los "sin_cerrar", cuántos son realmente atribuibles al equipo (excluye
    # Escalado/En Espera — detenidos por una causa externa, no por carga del agente).
    sin_cerrar_imputable = sum(
        1 for r in sub
        if _sin_cerrar(r) and es_pendiente_imputable(r, tk_idx)
    )

    # Ronda (21-sep-2026, pedido de Jeremy tras observación de Luis): "Capacidad del Equipo"
    # (tickets/día, capacidad teórica, utilización) YA NO se calcula solo con el mes/día en
    # curso — usa una ventana ACUMULADA (todo lo capturado en la bitácora desde el inicio hasta
    # el corte de este periodo, "conforme lo vayamos capturando"). Motivo verificado con datos
    # reales: con solo septiembre, José Alberto salía en 124% y Alejandro en 115% de
    # utilización — una muestra de 20 días es sensible a que un solo mes sea más lento de lo
    # normal para un agente. Con agosto completo + septiembre a la fecha (51 días), el mismo
    # cálculo da 83.5% y 66.7% respectivamente, y ningún agente del equipo queda por encima de
    # 100%. Esto NO es una garantía matemática de que nunca pueda superarse el 100% — si a
    # futuro el ritmo real y sostenido de un agente de verdad excede lo que asume el modelo
    # (480min ÷ tiempo promedio de atención, que asume atención secuencial y no en paralelo),
    # podría volver a pasar, y ahí sí sería una señal real de carga, no un problema de muestra.
    # "Recibidos / Resueltos Mismo Día / Pendientes" arriba SIGUEN siendo del periodo exacto
    # (mes o día) que se está viendo — esto solo cambia la sub-sección de Capacidad por Agente.
    if cap_start is not None and cap_end is not None:
        cap_sub = [
            r for r in tk_rows
            if r[tk_idx['Fecha de Recepción']] is not None
            and cap_start <= d(r[tk_idx['Fecha de Recepción']]) <= cap_end
        ]
    else:
        cap_sub = sub

    by_agent = defaultdict(lambda: {'n': 0, 'tipo': None, 'dias': set()})
    for r in cap_sub:
        ag = r[tk_idx['Nombre del Agente']]
        by_agent[ag]['n'] += 1
        by_agent[ag]['tipo'] = r[tk_idx['Tipo de Agente (auto)']] or by_agent[ag]['tipo']
        by_agent[ag]['dias'].add(d(r[tk_idx['Fecha de Recepción']]))

    # Quien tuvo producción en el periodo se conserva todo ese mes (aunque ya no esté en la hoja Agentes);
    # en los meses sin tickets suyos deja de aparecer solo. Si su tipo se perdió con la baja, se recupera.
    for ag, info in by_agent.items():
        if not info['tipo']:
            info['tipo'] = (tipos_ref or {}).get(ag) or SIN_TIPO

    n_dias = len(set(d(r[tk_idx['Fecha de Recepción']]) for r in cap_sub)) or 1
    agentes = []
    for ag, info in by_agent.items():
        # Ronda (23-oct-2026, pedido de Jeremy): la capacidad ya NO usa la ventana acumulada de
        # toda la bitácora ni divide entre todos los días de la operación: se calcula sobre el
        # periodo que se está viendo (mes o día) y el promedio es por DÍA TRABAJADO del agente
        # (días con tickets registrados), para que quien entró hace poco o no trabajó todos los
        # días no salga castigado.
        dias_activos = len(info['dias']) or 1
        tickets_dia_raw = info['n'] / dias_activos
        tickets_dia = round(tickets_dia_raw)
        # Regla 22-oct-2026 (Jeremy): capacidad teórica = TICKETS_POR_HORA x HORAS_JORNADA
        # (4 x 8 = 32/día), igual para todos los agentes. Antes: 480 min ÷ tiempo promedio.
        cap_teorica_r = CAPACIDAD_DIA
        # Ronda (23-sep-2026, pedido de Jeremy): Utilización se calcula con el MISMO
        # tickets_dia YA REDONDEADO que se muestra en la tabla (no con el valor exacto sin
        # redondear) — antes, un agente con actividad mínima (ej. 14 tickets en 53 días =
        # 0.26/día) mostraba "0" en la columna "Tickets/Día" (por el redondeo de la ronda
        # anterior) pero su Utilización SÍ se calculaba con el 0.26 exacto, dando un 2-3%
        # que parecía salido de la nada junto a un "0" — Jeremy lo notó (Sandra Zertuche 2%,
        # Oscar Vega 3%, ambos con "0" tickets/día) y confirmó: si no hay actividad (redondea
        # a 0), no debe haber impacto en Utilización tampoco. Con este cambio, "0 tickets/día"
        # siempre corresponde a "0% de utilización" — las 2 columnas quedan consistentes entre
        # sí. Para el resto de los agentes (actividad real, tickets_dia >= 1) esto SÍ puede mover
        # su % unos puntos respecto a antes (más notorio mientras más bajo es el conteo de
        # tickets, porque redondear 0.6 a 1 es un salto relativo grande) — es la consecuencia
        # esperada de usar el mismo número entero en las 2 columnas; no es un error nuevo.
        util = (tickets_dia / cap_teorica_r * 100) if cap_teorica_r else None
        # Ronda (23-sep-2026, pedido de Jeremy): si el agente tiene una Fecha de Baja
        # capturada en la pestaña 'Agentes' (ver load_agentes_baja) y esa fecha ya pasó al
        # corte de ESTE periodo (cap_end), se marca 'baja_desde' — el HTML lo muestra como
        # "Baja (desde DD-MM-AAAA)" en vez de un % de utilización. Para periodos ANTERIORES
        # a su baja (cap_end todavía no llega a esa fecha, ej. un mes ya cerrado donde sí
        # trabajó) esto no aplica y el agente se sigue viendo normal, con su historial real
        # intacto — la baja no borra el pasado, solo dejar de "impactar" hacia adelante.
        baja_fecha = (agentes_baja or {}).get(ag)
        baja_desde = baja_fecha.isoformat() if (baja_fecha and cap_end and baja_fecha <= cap_end) else None
        agentes.append({
            'nombre': ag, 'tipo': info['tipo'],
            # Ronda 21-sep (pedido de Jeremy): número cerrado — "o es 13 o es 14, no un 13.4".
            # Ronda 23-sep (mismo pedido, encontrado por Jeremy en "Capacidad Teórica"): se había
            # aplicado a tickets_dia y util, pero cap_teorica seguía con 1 decimal (ej. 12.6,
            # 22.5) — mismo criterio, ahora también entero.
            'tickets_dia': tickets_dia,
            'tickets': info['n'], 'dias_activos': dias_activos,
            'cap_teorica': cap_teorica_r,
            'util': round(util) if util is not None else None,
            'baja_desde': baja_desde,
        })
    # Los agentes de baja se van siempre al final de la tabla (ya no compiten por "más
    # ocupado"/"menos ocupado"), y entre ellos, alfabético; el resto sigue ordenado por
    # Utilización descendente como antes.
    def sort_key(a):
        if a['baja_desde']:
            return (1, a['nombre'], 0)
        return (0, '', -(a['util'] or 0))
    agentes.sort(key=sort_key)

    tipos_presentes = set(a['tipo'] for a in agentes)
    split = {}
    for tipo in tipos_presentes:
        us = [a['util'] for a in agentes if a['tipo'] == tipo and a['util'] is not None]
        split[tipo] = round(mean(us)) if us else None

    return {
        'recibidos': recibidos, 'resueltos_mismo_dia': resueltos_mismo_dia, 'sin_cerrar': sin_cerrar,
        'sin_cerrar_imputable': sin_cerrar_imputable,
        'resuelto_sin_cierre': resuelto_sin_cierre,
        # Recibidos del periodo que ya no están pendientes (por estatus, no por Fecha de Cierre).
        'resueltos': recibidos - sin_cerrar,
        'cap_tickets_por_hora': TICKETS_POR_HORA, 'cap_horas_jornada': HORAS_JORNADA,
        'agentes': agentes, 'split': split, 'n_dias': n_dias,
        'cap_desde': cap_start.isoformat() if cap_start else None,
        'cap_hasta': cap_end.isoformat() if cap_end else None,
        'tiene_datos': bool(sub),
    }


def build_pendientes_por_asignacion(tk_rows, tk_idx, corte, estatus_esperado=None, tipos_ref=None):
    """Pedido de Jeremy (2-dic-2026): los pendientes de hoy se pueden ver TODOS juntos, sin importar el mes, o filtrados por el mes en que se asignaron.
    Un ticket es pendiente si sigue abierto (sin cierre y no Resuelto). El mes sale de «Fecha de Llegada del Ticket» (la asignación); si falta, de la recepción.
    {'corte', 'todos': seguimiento, 'meses': [{'mes': 'AAAA-MM', 'label', 'total', 'seguimiento'}] (el más reciente primero)}."""
    k_asig = tk_idx.get('Fecha de Llegada del Ticket')
    k_rec = tk_idx['Fecha de Recepción']
    abiertos = [r for r in tk_rows if es_abierto_al_corte(r, tk_idx, corte, True)]
    por_mes = defaultdict(list)
    for r in abiertos:
        v = (r[k_asig] if k_asig is not None else None) or r[k_rec]
        por_mes[d(v).strftime('%Y-%m')].append(r)

    def seg(filas):
        x = build_seguimiento_pendientes(filas, tk_idx, corte, estatus_esperado, tipos_ref=tipos_ref, estado_actual=True)
        x['tendencia'] = None                                     # la comparación con hace 7 días no tiene sentido sobre un subconjunto
        return x
    meses = []
    for m in sorted(por_mes, reverse=True):
        meses.append({'mes': m, 'label': f"{MESES[int(m[5:7]) - 1]} de {m[:4]}", 'total': len(por_mes[m]), 'seguimiento': seg(por_mes[m])})
    return {'corte': corte.isoformat(), 'todos': seg(abiertos), 'meses': meses}


def pendientes_snapshot(tk_rows, tk_idx, corte, mes_actual_num, anio_actual, estado_actual=False):
    """Tickets sin Fecha de Cierre, recibidos hasta 'corte' (inclusive). Separa los que son
    del mes/año que se está viendo vs. arrastrados de meses anteriores, Y separa cuántos son
    imputables al equipo vs. detenidos por una causa externa (Escalado / En Espera — Ronda #31)."""
    abiertos = [r for r in tk_rows if es_abierto_al_corte(r, tk_idx, corte, estado_actual)]
    del_mes = sum(1 for r in abiertos if d(r[tk_idx['Fecha de Recepción']]).month == mes_actual_num and d(r[tk_idx['Fecha de Recepción']]).year == anio_actual)
    arrastrados = len(abiertos) - del_mes
    imputables = [r for r in abiertos if es_pendiente_imputable(r, tk_idx)]
    return {
        'total': len(abiertos), 'del_mes': del_mes, 'arrastrados': arrastrados,
        'imputable': len(imputables), 'no_imputable': len(abiertos) - len(imputables),
    }


def build_tickets_por_dia_mes(tk_rows, tk_idx, anio, mes, corte):
    """Ronda (23-sep-2026, idea de Jeremy): serie de tickets RECIBIDOS por cada día del mes
    (Fecha de Recepción), para la gráfica nueva de tendencia diaria dentro de Producción — el
    pedido es poder ver, dentro de un mes, cómo se mueve el volumen día a día, y comparar esa
    forma contra la de otro mes (ej. agosto vs. septiembre) para saber si "llegaron más o menos".

    Principio de honestidad (mismo criterio que el resto del proyecto con datos acumulados/
    parciales): un mes en curso solo se captura hasta 'corte' (el último día con datos reales de
    ese mes, mismo valor que ya usa build_produccion_period) — nunca se rellenan con 0 los días
    que todavía no se han capturado, porque "0 tickets" y "todavía no hay dato" son cosas
    distintas y no hay que confundirlas. Un mes ya cerrado sí trae los 28-31 días completos
    (corte = su último día real, que coincide con el último día del mes).
    Días SIN ningún ticket recibido (ej. un fin de semana sin operación) sí se incluyen con n=0
    — ahí sí sabemos con certeza que fueron 0, porque el mes ya se capturó hasta ese punto."""
    sub = [r for r in tk_rows
           if r[tk_idx['Fecha de Recepción']] is not None
           and d(r[tk_idx['Fecha de Recepción']]).year == anio
           and d(r[tk_idx['Fecha de Recepción']]).month == mes]
    por_dia = defaultdict(int)
    for r in sub:
        por_dia[d(r[tk_idx['Fecha de Recepción']]).day] += 1

    dias_en_mes = calendar.monthrange(anio, mes)[1]
    out = []
    for dia in range(1, dias_en_mes + 1):
        fecha = date(anio, mes, dia)
        if fecha > corte:
            break
        out.append({'dia': dia, 'fecha': fecha.isoformat(), 'n': por_dia.get(dia, 0)})
    return out


def build_facturacion_period(fc_rows, fc_idx, dh_rows, dh_idx, date_filter):
    """Ronda (22-sep-2026, pedido de Jeremy): Facturación y Cobranza pasa a ser navegable por
    Día/Mes/Año igual que KPIs/Calidad/Producción, en vez de mostrar solo "el último registro"
    fijo — necesario para poder ver el histórico 2025 que Finanzas proporcionó (agregado como
    renglones nuevos en la misma pestaña "Facturación y Cobranza", no en una pestaña aparte).
    "Facturación y Cobranza" es una hoja de ESTADO (igual que Rentabilidad/Licencias), no de
    eventos acumulables: dentro del periodo filtrado, el renglón con la Fecha de Registro más
    reciente es el que manda. "Facturación — Detalle por Hora" si trae desglose real por perfil
    para ese mismo mes (no siempre existe — el histórico 2025 no trae ese nivel de detalle,
    solo el monto total pagado ese mes) se usa para la tabla por perfil; si no, se cae al monto
    global de "Monto Pagado del Periodo ($)" sin inventar un desglose que no existe."""
    sub_fc = [r for r in fc_rows if r[fc_idx['Fecha de Registro']] is not None and date_filter(d(r[fc_idx['Fecha de Registro']]))]
    if not sub_fc:
        return {'tiene_datos': False}
    row = max(sub_fc, key=lambda r: d(r[fc_idx['Fecha de Registro']]))
    row_fecha = d(row[fc_idx['Fecha de Registro']])

    def val(col):
        v = row[fc_idx[col]] if col in fc_idx else None
        return d(v) if isinstance(v, datetime) else v

    # Ronda (22-sep-2026): "Facturación y Cobranza" trae la fecha de CAPTURA (cuándo se llenó el
    # renglón en la bitácora), no necesariamente el mismo mes calendario que el ciclo de
    # facturación que describe (ej.: la captura de Septiembre 2026 documenta el ciclo de Julio
    # 2026, ver su propia Nota). Por eso el desglose por perfil de "Facturación — Detalle por
    # Hora" NO se busca por "mismo mes que este periodo", sino por "el más reciente capturado
    # hasta la fecha de este renglón" — mismo criterio de "último estado conocido" que ya usan
    # Rentabilidad/Licencias, y evita que un mes sin desglose propio (como Septiembre) se quede
    # sin la tabla por perfil que en realidad sí tiene disponible (la de Julio).
    sub_dh = [
        r for r in dh_rows
        if r[dh_idx['Fecha de Registro']] is not None
        and d(r[dh_idx['Fecha de Registro']]) <= row_fecha
        and not (r[dh_idx['Notas']] and 'EJEMPLO con datos ficticios' in str(r[dh_idx['Notas']]))
    ]
    detalle_hora = []
    detalle_hora_fecha = None
    if sub_dh:
        max_fecha_dh = max(d(r[dh_idx['Fecha de Registro']]) for r in sub_dh)
        detalle_hora_fecha = max_fecha_dh.isoformat()
        for r in sub_dh:
            if d(r[dh_idx['Fecha de Registro']]) != max_fecha_dh:
                continue
            detalle_hora.append({
                'perfil': r[dh_idx['Perfil']],
                'tarifa': r[dh_idx['Tarifa por Hora ($)']],
                'horas': r[dh_idx['Horas Facturadas']],
                'importe': r[dh_idx['Importe ($)']],
            })

    # Ronda (22-sep-2026): diciembre 2025 trae DOS renglones reales con la misma Fecha de
    # Registro (160 y 161 — dos facturas distintas del mismo ciclo, confirmado por Jeremy, ver
    # Notas de cada uno). max() sobre sub_fc solo puede quedarse con UNO para los campos
    # descriptivos (folio, fechas, notas, etc. — no tiene sentido "sumarlos"), pero el monto SÍ
    # debe sumar todos los renglones empatados en esa fecha, o se pierde silenciosamente el
    # segundo pago del total del periodo. Se suma explícitamente aquí en vez de tomar solo el de
    # `row`.
    same_date_rows = [r for r in sub_fc if d(r[fc_idx['Fecha de Registro']]) == row_fecha]
    montos_mismo_dia = [
        r[fc_idx['Monto Pagado del Periodo ($)']]
        for r in same_date_rows
        if 'Monto Pagado del Periodo ($)' in fc_idx and r[fc_idx['Monto Pagado del Periodo ($)']] is not None
    ]
    monto_periodo = sum(montos_mismo_dia) if montos_mismo_dia else None
    if detalle_hora:
        subtotal = sum((it['importe'] or 0) for it in detalle_hora)
    else:
        subtotal = monto_periodo
    iva = round(subtotal * 0.16, 2) if subtotal is not None else None
    total_con_iva = round(subtotal + iva, 2) if subtotal is not None else None

    return {
        'tiene_datos': True,
        'fecha_registro': val('Fecha de Registro').isoformat() if val('Fecha de Registro') else None,
        'centro_costos': val('Centro de Costos'),
        'prefactura_fecha': val('Prefactura Enviada a Finanzas (Fecha)').isoformat() if val('Prefactura Enviada a Finanzas (Fecha)') else None,
        'prefactura_id': val('ID de Prefactura'),
        'factura_fecha': val('Factura Enviada al Cliente (Fecha)').isoformat() if val('Factura Enviada al Cliente (Fecha)') else None,
        'factura_id': val('ID de Factura'),
        'tipo_pago': val('Tipo de Pago'),
        'factura_pagada': val('Factura Pagada'),
        'estado_pago_cliente': val('Estado de Pago del Cliente'),
        # Ronda (22-sep-2026): "Última Factura Pagada — Folio" es un NÚMERO de folio (ej. 46262 —
        # así lo confirma la propia hoja "Resumen (Último Valor)" de la bitácora), pero la celda
        # en "Facturación y Cobranza" hereda el mismo estilo con formato de fecha que sus columnas
        # vecinas (A/C/E/K) — openpyxl entonces la devuelve como datetime(2026,8,28) en vez del
        # número real. val() la fecha-ificaría sin más (un dato distinto al capturado). Aquí, si
        # llega un datetime, se reconstruye el número de serie de Excel (días desde 1899-12-30)
        # para recuperar el folio real tal como está tecleado en la bitácora — no una fecha.
        'ultima_factura_folio': (lambda raw: (raw.date() - date(1899, 12, 30)).days if isinstance(raw, datetime) else raw)(row[fc_idx['Última Factura Pagada — Folio']]) if 'Última Factura Pagada — Folio' in fc_idx else None,
        'ultima_factura_fecha': val('Última Factura Pagada — Fecha').isoformat() if val('Última Factura Pagada — Fecha') else None,
        'detalle_hora': detalle_hora,
        'detalle_hora_fecha': detalle_hora_fecha,
        'monto_periodo': monto_periodo,
        'subtotal': subtotal,
        'iva': iva,
        'total_con_iva': total_con_iva,
        'notas': val('Notas'),
    }


def build_rentabilidad_period(rc_rows, rc_idx, cutoff):
    """Ronda (25-sep-2026, pedido de Jeremy): "Rentabilidad y Contrato" YA tenía su propia
    pestaña en la bitácora (con historial real desde el 24-ago-2026), pero nunca se conectó al
    proceso automático — el dashboard mostraba un valor tecleado a mano una sola vez en el HTML,
    copiado del último renglón capturado el 05-sep-2026, y nunca se volvía a actualizar aunque
    se capturaran renglones nuevos.

    A diferencia de "Facturación y Cobranza" (que trae un renglón por cada mes, incluido el
    histórico 2025 backfilleado, así que "lo capturado exactamente este mes" siempre tiene algo),
    aquí los renglones son esporádicos (4 capturas en total, en fechas sueltas de agosto y
    septiembre) — filtrar "solo lo de este mes" dejaría la ficha vacía en cualquier mes sin
    captura nueva, aunque el dato más reciente siga vigente. Por eso 'cutoff' es la fecha de
    corte del periodo (día/mes) que se está viendo, y se toma el renglón con la Fecha de
    Registro más reciente que sea <= cutoff — "el último estado conocido a esa fecha", no
    "lo tecleado ese mes exacto".

    Se descarta la fila marcada "EJEMPLO con datos ficticios" (24-ago-2026, ver Notas) — principio
    de honestidad: nunca tratar un dato de ejemplo como si fuera la operación real."""
    def es_ejemplo(r):
        if 'Notas' not in rc_idx:
            return False
        notas = r[rc_idx['Notas']]
        return bool(notas and 'EJEMPLO con datos ficticios' in str(notas))

    sub = [
        r for r in rc_rows
        if r[rc_idx['Fecha de Registro']] is not None
        and d(r[rc_idx['Fecha de Registro']]) <= cutoff
        and not es_ejemplo(r)
    ]
    if not sub:
        return {'tiene_datos': False}
    row = max(sub, key=lambda r: d(r[rc_idx['Fecha de Registro']]))

    def val(col):
        v = row[rc_idx[col]] if col in rc_idx else None
        return d(v) if isinstance(v, datetime) else v

    contrato_firmado_raw = val('Contrato Firmado')
    contrato_firmado = None
    if isinstance(contrato_firmado_raw, str):
        norm = contrato_firmado_raw.strip().lower()
        if norm in ('sí', 'si'):
            contrato_firmado = True
        elif norm == 'no':
            contrato_firmado = False

    utilidad_base = val('Utilidad Base (%)')

    return {
        'tiene_datos': True,
        'fecha_registro': val('Fecha de Registro').isoformat() if val('Fecha de Registro') else None,
        'plantilla_contratada': val('Plantilla Contratada (#)'),
        'personal_operando': val('Personal Operando (#)'),
        'costo_posicion': val('Costo por Posición ($)'),
        'costo_operacion_base': val('Costo de Operación Base ($)'),
        'pago_cliente': val('Pago del Cliente ($)'),
        'utilidad_base_pct': round(utilidad_base * 100, 2) if utilidad_base is not None else None,
        'contrato_firmado': contrato_firmado,
        'fecha_firma_contrato': val('Fecha de Firma de Contrato').isoformat() if val('Fecha de Firma de Contrato') else None,
        'ultima_actualizacion_contrato': val('Última Actualización del Contrato').isoformat() if val('Última Actualización del Contrato') else None,
        'renta_asignada_pct': val('% de Renta Asignado'),
        'notas': val('Notas') if 'Notas' in rc_idx else None,
    }


def build_licencias_period(lic_rows, lic_idx, agentes_rows, agentes_idx, cutoff):
    """Ronda (25-sep-2026, pedido de Jeremy): mismo problema y mismo fix que
    build_rentabilidad_period, para "Licencias y Equipo" — hoy son renglones (data-contratado/
    data-asignado/data-costo-unitario/etc.) tecleados a mano en el HTML, copiados de la única
    captura real que existe en la bitácora (24-ago-2024) y nunca vueltos a leer desde ahí.

    Cada renglón (ej. "Licencia Evolution", "Equipos Asignados") se trata por separado: se toma,
    para CADA renglón, el más reciente con Fecha de Registro <= cutoff — mismo criterio de
    "último estado conocido a esa fecha" que Rentabilidad, porque tampoco hay un renglón nuevo
    cada mes para cada concepto.

    "Licencias por Agente" alimenta la lista de quién trae asignado cada renglón (la tarjeta de
    detalle que ya existe en el HTML) — solo se incluye a alguien con Estado 'Activo', para no
    mostrar a quien ya la trae dada de baja."""
    agentes_por_concepto = defaultdict(list)
    if agentes_rows is not None:
        for r in agentes_rows:
            concepto = r[agentes_idx['Concepto']] if 'Concepto' in agentes_idx else None
            nombre = r[agentes_idx['Nombre del Agente']] if 'Nombre del Agente' in agentes_idx else None
            if not concepto or not nombre:
                continue
            estado = r[agentes_idx['Estado']] if 'Estado' in agentes_idx else None
            if estado and str(estado).strip().lower() != 'activo':
                continue
            fecha_asig = r[agentes_idx['Fecha de Asignación']] if 'Fecha de Asignación' in agentes_idx else None
            agentes_por_concepto[concepto].append({
                'nombre': nombre,
                'identificador': r[agentes_idx['Identificador (línea, correo, tag, etc.)']] if 'Identificador (línea, correo, tag, etc.)' in agentes_idx else None,
                'fecha_asignacion': d(fecha_asig).isoformat() if fecha_asig else None,
            })

    by_renglon = defaultdict(list)
    for r in lic_rows:
        fecha = r[lic_idx['Fecha de Registro']]
        renglon = r[lic_idx['Renglón']] if 'Renglón' in lic_idx else None
        if fecha is None or not renglon:
            continue
        fecha_d = d(fecha)
        if fecha_d > cutoff:
            continue
        notas = r[lic_idx['Notas']] if 'Notas' in lic_idx else None
        if notas and 'EJEMPLO con datos ficticios' in str(notas):
            continue
        by_renglon[renglon].append((fecha_d, r))

    renglones = []
    costo_extra_total = 0
    for renglon, entries in sorted(by_renglon.items()):
        entries.sort(key=lambda e: e[0])
        fecha_d, row = entries[-1]

        def val(col):
            v = row[lic_idx[col]] if col in lic_idx else None
            return d(v) if isinstance(v, datetime) else v

        costo_extra = val('Costo Extra si hay Excedente ($)') or 0
        costo_extra_total += costo_extra
        renglones.append({
            'renglon': renglon,
            'fecha_registro': fecha_d.isoformat(),
            'contratado': val('Contratado / Stock (#)'),
            'asignado': val('Asignado (#)'),
            'diferencia': val('Diferencia (#)'),
            'costo_unitario': val('Costo Unitario ($)'),
            'costo_extra': costo_extra,
            'justificacion': val('Justificación'),
            'notas': val('Notas') if 'Notas' in lic_idx else None,
            'agentes': agentes_por_concepto.get(renglon, []),
        })

    return {
        'tiene_datos': bool(renglones),
        'renglones': renglones,
        'costo_extra_total': costo_extra_total,
    }


def build_inventario_antiguedad(inv_rows, inv_idx, cutoff):
    """Ronda (28-sep-2026, hallazgo de Jeremy: "veo que sí viene modelos de pc... en la
    bitácora" -- en respuesta a que "Antigüedad Promedio de Equipo" llevaba mostrando
    "Pendiente de Dato" desde siempre): la pestaña "Inventario de Equipo" YA tenía captura
    real por equipo (Fecha de Compra, Estado) desde hace rondas, pero nunca se había
    conectado a este pipeline -- el HTML/JS ya estaba listo para recibir el dato real (lee
    el atributo data-antiguedad-anios del .card-block, ver renderLicenciasCampaign en el
    archivo de trabajo), solo faltaba esta función.

    Se promedia SOLO el equipo de cómputo (Desktop/PC, Laptop) -- coincide con el texto del
    tooltip ya existente en el HTML ("Antigüedad promedio del equipo de cómputo asignado a
    la campaña"), no periféricos (mouse, teclado, diadema, monitor, cámara, celular). Se
    excluye el renglón "EJEMPLO con datos ficticios" y cualquier equipo que no esté Activo.
    La edad se calcula contra el CUTOFF del periodo (no contra "hoy") para que un periodo de
    agosto no muestre la antigüedad de septiembre -- a diferencia de la fórmula de la propia
    hoja de Excel (que sí usa TODAY(), porque ahí solo hay un valor "a hoy", no por periodo).
    """
    EQUIPO_COMPUTO = ('Desktop/PC', 'Laptop')
    edades = []
    conteo_por_tipo = defaultdict(int)
    for r in inv_rows:
        equipo_id = r[inv_idx['ID de Equipo']] if 'ID de Equipo' in inv_idx else None
        if not equipo_id:
            continue
        notas = r[inv_idx['Notas']] if 'Notas' in inv_idx else None
        if notas and 'EJEMPLO con datos ficticios' in str(notas):
            continue
        tipo = r[inv_idx['Tipo de Equipo']] if 'Tipo de Equipo' in inv_idx else None
        if tipo not in EQUIPO_COMPUTO:
            continue
        estado = r[inv_idx['Estado']] if 'Estado' in inv_idx else None
        if estado and str(estado).strip().lower() != 'activo':
            continue
        fecha_compra = r[inv_idx['Fecha de Compra']] if 'Fecha de Compra' in inv_idx else None
        if not fecha_compra:
            continue
        fc = d(fecha_compra)
        if fc > cutoff:
            continue
        edades.append((cutoff - fc).days / 365.25)
        conteo_por_tipo[tipo] += 1

    # Ronda (28-sep-2026, hallazgo de Jeremy: "aquí se ve por el modelo que son PC de
    # escritorio, pero no lo veo [reflejado]" -- sobre "Tipo de Equipo (PC)", un campo que
    # existe en el HTML desde la Ronda #26 pero NUNCA se conectó a ningún dato, en ningún
    # lado -- siempre mostró "Pendiente de Dato" fijo). El tooltip ya existente pide "Modelo o
    # tipo de equipo principal asignado a la campaña (ej. laptop vs. desktop)" -- se reporta
    # la categoría (Desktop/PC o Laptop) con más unidades activas del mismo conteo que ya
    # usa el promedio de Antigüedad; empate o sin equipo -> None (Pendiente de Dato, no se
    # inventa un ganador).
    tipo_principal = None
    if conteo_por_tipo:
        max_conteo = max(conteo_por_tipo.values())
        ganadores = [t for t, c in conteo_por_tipo.items() if c == max_conteo]
        if len(ganadores) == 1:
            tipo_principal = ganadores[0]

    return {
        'antiguedad_promedio_anios': round(sum(edades) / len(edades), 1) if edades else None,
        'tipo_equipo_principal': tipo_principal,
        'n_equipos_computo': len(edades),
    }


TIPO_EQUIPO_A_RENGLON = {
    'Desktop/PC': 'Equipos Asignados',
    'Laptop': 'Equipos Asignados',
    'Teléfono Celular': 'Equipos Telefónicos',
}


def build_equipo_detalle_por_renglon(inv_rows, inv_idx, cutoff):
    """Ronda (28-sep-2026, hallazgo de Jeremy: "tienes el modelo y la fecha [en Inventario de
    Equipo] y me dices que no está capturado" -- en respuesta a que "Equipos Asignados" y
    "Equipos Telefónicos", en la ficha de Licencias y Equipo, mostraban el conteo agregado
    pero "sin detalle por agente ni su fecha -- falta capturarlo en Licencias por Agente".
    Tenía razón: ese detalle nunca vivió en "Licencias por Agente" (esa pestaña es de
    licencias de software -- Evolution, Office 365, WhatsApp -- nunca tuvo filas para equipo
    físico) -- vive en "Inventario de Equipo", que ya se conectó la ronda pasada pero solo
    para el promedio de Antigüedad, nunca para este detalle por agente.

    Arma, por RENGLÓN de "Licencias y Equipo" (no por Tipo de Equipo), la lista de quién
    tiene asignado qué equipo, con marca/modelo y fecha de compra -- mismos filtros de
    siempre (excluye EJEMPLO, excluye equipo no Activo, corte a la fecha del periodo)."""
    detalle = defaultdict(list)
    for r in inv_rows:
        equipo_id = r[inv_idx['ID de Equipo']] if 'ID de Equipo' in inv_idx else None
        if not equipo_id:
            continue
        notas = r[inv_idx['Notas']] if 'Notas' in inv_idx else None
        if notas and 'EJEMPLO con datos ficticios' in str(notas):
            continue
        tipo = r[inv_idx['Tipo de Equipo']] if 'Tipo de Equipo' in inv_idx else None
        renglon = TIPO_EQUIPO_A_RENGLON.get(tipo)
        if not renglon:
            continue
        estado = r[inv_idx['Estado']] if 'Estado' in inv_idx else None
        if estado and str(estado).strip().lower() != 'activo':
            continue
        agente = r[inv_idx['Agente Asignado']] if 'Agente Asignado' in inv_idx else None
        if not agente:
            continue
        fecha_compra = r[inv_idx['Fecha de Compra']] if 'Fecha de Compra' in inv_idx else None
        fecha_iso = None
        if fecha_compra:
            fc = d(fecha_compra)
            if fc > cutoff:
                continue
            fecha_iso = fc.isoformat()
        modelo = r[inv_idx['Marca / Modelo']] if 'Marca / Modelo' in inv_idx else None
        detalle[renglon].append({
            'nombre': agente,
            'identificador': None,
            'fecha_asignacion': fecha_iso,
            'modelo': modelo,
        })
    return detalle


def build_licencias_con_inventario(lic_rows, lic_idx, la_rows, la_idx, inv_rows, inv_idx, cutoff,
                                   agentes_baja=None):
    """Junta build_licencias_period() con build_inventario_antiguedad() en un solo dict --
    así el llamador (build_period_data(), en los 2 lugares donde arma 'licencias') no se repite.

    Ronda (28-sep-2026): también inyecta, renglón por renglón, el detalle real de
    "Equipos Asignados" / "Equipos Telefónicos" desde Inventario de Equipo (ver
    build_equipo_detalle_por_renglon) -- "Licencias por Agente" nunca tuvo esos 2 renglones,
    así que antes siempre quedaban con 'agentes': [] aunque el detalle real sí existiera."""
    licencias = build_licencias_period(lic_rows, lic_idx, la_rows, la_idx, cutoff)
    licencias.update(build_inventario_antiguedad(inv_rows, inv_idx, cutoff))
    equipo_detalle = build_equipo_detalle_por_renglon(inv_rows, inv_idx, cutoff)
    for renglon in licencias.get('renglones', []):
        if renglon['renglon'] in equipo_detalle and not renglon.get('agentes'):
            renglon['agentes'] = equipo_detalle[renglon['renglon']]
        # Ronda (23-oct-2026, corrección de Jeremy): un agente dado de baja que SIGUE con la
        # licencia/equipo asignado es un pendiente real de Operaciones (se paga algo que nadie
        # usa) — NO se oculta: se marca con 'baja_desde' y se cuenta en 'con_baja'. Deja de salir
        # solo cuando Operaciones lo libera (Estado distinto de 'Activo' en Licencias por Agente).
        for a in renglon.get('agentes', []):
            baja = (agentes_baja or {}).get(a.get('nombre'))
            a['baja_desde'] = baja.isoformat() if (baja and baja <= cutoff) else None
    licencias['con_baja'] = [
        {'renglon': r['renglon'], 'nombre': a['nombre'], 'baja_desde': a['baja_desde']}
        for r in licencias.get('renglones', []) for a in r.get('agentes', []) if a.get('baja_desde')
    ]
    return licencias


def load_otros_costos_all(wb):
    """Ronda (18-sep-2026, pedido del C.O. vía Jeremy; rediseñado 22-sep-2026, pedido de
    Jeremy): gastos eventuales / no recurrentes (viáticos, traslados por visita a cliente,
    etc.) capturados en la pestaña "Otros Costos" — NO tocamos nada de Facturación/
    Rentabilidad (siguen congeladas), esta es una bitácora nueva e independiente.
    Se descarta cualquier renglón sin Fecha, y también la fila EJEMPLO (marcada con la misma
    nota estándar que usa el resto del archivo) — principio de honestidad: nunca mostrar un
    dato ficticio como si fuera un gasto real capturado.
    Devuelve la lista COMPLETA (fecha como objeto date, sin filtrar por periodo todavía) —
    el filtrado por Día/Mes/Año lo hace otros_costos_for_period() más abajo, una vez por
    cada periodo, igual que build_facturacion_period. Jeremy pidió (22-sep-2026) que esta
    ficha deje de ser un histórico corrido fijo en Finanzas y pase a moverse con el mismo
    picklist Día/Mes/Año que ya mueve KPIs/Calidad/Producción/Facturación, y que viva como
    su propia ficha dentro de "Licencias y Equipo" en vez de Finanzas."""
    if 'Otros Costos' not in wb.sheetnames:
        return []
    headers, idx, rows = load_sheet(wb, 'Otros Costos')
    out = []
    for r in rows:
        fecha = r[idx['Fecha de Registro']]
        notas = r[idx['Notas']]
        if fecha is None:
            continue
        if notas and 'EJEMPLO con datos ficticios' in str(notas):
            continue
        out.append({
            'fecha': d(fecha),
            'concepto': r[idx['Concepto']],
            'monto': r[idx['Monto ($)']],
            'notas': notas,
        })
    return out


def load_agentes_baja(wb):
    """Ronda (23-sep-2026, pedido de Jeremy tras ver a Sandra Zertuche con 0 tickets/día
    pero seguir apareciendo en 'Capacidad del Equipo'): la pestaña 'Agentes' ya traía una
    columna 'Activo' (Sí/No) que el dashboard nunca leía, y se le agregó una columna nueva
    'Fecha de Baja' (vía cirugía XML, no openpyxl.save() — ver nota del proyecto sobre por
    qué). Devuelve {nombre_del_agente: fecha_de_baja} SOLO para quienes tengan esa fecha
    capturada — un agente con 'Activo: No' pero sin fecha (dato viejo/incompleto) no entra
    aquí; se sigue tratando como cualquier otro hasta que se capture la fecha real."""
    headers, idx, rows = load_sheet(wb, 'Agentes')
    if 'Fecha de Baja' not in idx:
        return {}
    out = {}
    for r in rows:
        nombre = r[idx['Nombre del Agente']]
        fecha_baja = r[idx['Fecha de Baja']]
        if nombre and fecha_baja is not None:
            out[nombre] = d(fecha_baja)
    return out


def _hhmm(v):
    """Convierte lo que traiga una celda de hora a 'HH:MM' (o None si está vacía / no se entiende).
    Excel guarda la hora como fracción del día (float), datetime.time o datetime según cómo se capture;
    también se acepta texto '9:00' / '09:00'."""
    import datetime as _dt
    import re as _re
    if v is None or v == '':
        return None
    if isinstance(v, _dt.datetime):
        return f"{v.hour:02d}:{v.minute:02d}"
    if isinstance(v, _dt.time):
        return f"{v.hour:02d}:{v.minute:02d}"
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if 0 <= v < 1:
            m = int(round(v * 1440)) % 1440
            return f"{m // 60:02d}:{m % 60:02d}"
        return None
    m = _re.match(r'^\s*(\d{1,2}):(\d{2})', str(v))
    if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
        return f"{int(m.group(1)):02d}:{m.group(2)}"
    return None


def _horario_de_texto(v):
    """Entrada y salida a partir del texto de la columna 'Horario' de Agentes (p. ej. '09:00 - 17:00'; 26-oct-2026: la bitácora vigente no
    trae las columnas Hora de Entrada / Hora de Salida). Misma regla que se acordó con las columnas: la jornada en sitio son 9 h (8 de labor +
    1 de comida), así que la salida es la entrada + 9 h, o la del texto si ya dura más. Sin comida (no se conoce)."""
    import re as _re
    vacio = {'entrada': None, 'salida': None, 'comida_ini': None, 'comida_fin': None}
    m = _re.search(r'(\d{1,2}):(\d{2})\s*(?:-|–|—|a|hasta)\s*(\d{1,2}):(\d{2})', str(v or ''))
    if not m:
        return vacio
    h1, m1, h2, m2 = (int(x) for x in m.groups())
    if not (0 <= h1 <= 23 and 0 <= h2 <= 24 and m1 < 60 and m2 < 60):
        return vacio
    ini, fin = h1 * 60 + m1, h2 * 60 + m2
    sal = max(fin, ini + 540)
    if sal >= 1440:
        sal = fin
    return {'entrada': f"{ini // 60:02d}:{ini % 60:02d}", 'salida': f"{sal // 60:02d}:{sal % 60:02d}", 'comida_ini': None, 'comida_fin': None}


def load_agentes_horarios(wb):
    """Ronda (19-oct-2026, pedido de Jeremy): horario programado de cada agente -- entrada, salida e
    inicio/fin de comida -- para mostrarlo junto a la checada real en Asistencia. Vive en la pestaña
    'Agentes' (columnas 'Hora de Entrada', 'Hora de Salida', 'Inicio de Comida', 'Fin de Comida', todas
    opcionales; se leen por nombre de encabezado como el resto). Devuelve una lista (una por agente
    activo con al menos una hora capturada) con 'num' (No. de Empleado, el PIN del biométrico), 'nombre'
    y las 4 horas como 'HH:MM' o None. Quien tenga 'Activo: No' no entra. Si la pestaña no trae las
    columnas todavía, devuelve []."""
    headers, idx, rows = load_sheet(wb, 'Agentes')
    cols = {'entrada': 'Hora de Entrada', 'salida': 'Hora de Salida', 'comida_ini': 'Inicio de Comida', 'comida_fin': 'Fin de Comida'}
    if not any(c in idx for c in cols.values()) and 'Horario' not in idx:
        return []
    out = []
    for r in rows:
        nombre = r[idx['Nombre del Agente']]
        if not nombre:
            continue
        if 'Activo' in idx and str(r[idx['Activo']] or '').strip().lower() in ('no', 'n'):
            continue
        item = {k: _hhmm(r[idx[c]]) if c in idx else None for k, c in cols.items()}
        if not any(item.values()) and 'Horario' in idx:
            item = _horario_de_texto(r[idx['Horario']])      # la bitácora real solo trae el texto "09:00 - 17:00" de la columna Horario
        if not any(item.values()):
            continue
        num = r[idx['No. de Empleado']] if 'No. de Empleado' in idx else None
        if isinstance(num, float) and num.is_integer():
            num = int(num)
        out.append({'num': str(num).strip() if num not in (None, '') else '', 'nombre': str(nombre).strip(), **item})
    return out


def load_agentes_numeros(wb):
    """Ronda (20-oct-2026): No. de Empleado (PIN del biométrico) de cada persona de la hoja Agentes, con o sin horario
    capturado y activa o no. Lo usa el módulo de checadas del backend para quedarse SOLO con la gente de la campaña
    cuando consulta la API del sistema de asistencia (el token de esa API ve solo la empresa INOVITZ y no se puede limitar por campaña). Devuelve
    [{'num','nombre','activo'}]; [] si la columna 'No. de Empleado' no existe o está vacía. Este campo NO viaja al
    navegador (ver get_period_payload_for_profile en app/routers/dashboard.py)."""
    headers, idx, rows = load_sheet(wb, 'Agentes')
    if 'No. de Empleado' not in idx or 'Nombre del Agente' not in idx:
        return []
    col_rol = next((idx[h] for h in ('Puesto', 'Rol', 'Cargo', 'Tipo de Puesto', 'Perfil') if h in idx), None)      # opcional: quién es líder/supervisor (ver asistencia/permisos.py)
    out, nombres = [], {}
    for r in rows:
        num = r[idx['No. de Empleado']]
        if isinstance(num, float) and num.is_integer():
            num = int(num)
        num = str(num).strip() if num not in (None, '') else ''
        if not num:
            continue
        nombre = r[idx['Nombre del Agente']]
        activo = str(r[idx['Activo']] or '').strip().lower() not in ('no', 'n') if 'Activo' in idx else True
        nombre = str(nombre).strip() if nombre else ''
        nombres.setdefault(num, set()).add(nombre.lower())
        if any(a['num'] == num for a in out):      # misma persona capturada dos veces: se queda la primera
            continue
        item = {'num': num, 'nombre': nombre, 'activo': activo}
        if col_rol is not None and r[col_rol]:
            item['rol'] = str(r[col_rol]).strip()
        out.append(item)
    # Ronda (24-oct-2026): un mismo No. de Empleado capturado en dos personas DISTINTAS (caso 90299) no se asigna a ninguna:
    # antes se quedaba con la primera y le atribuía las checadas de otra persona. Se avisa en el log del cron.
    repetidos = sorted(n for n, nn in nombres.items() if len(nn) > 1)
    if repetidos:
        import logging
        logging.getLogger(__name__).warning('No. de Empleado repetido en dos personas en la hoja Agentes (se ignora): %s', ', '.join(repetidos))
    return [a for a in out if a['num'] not in repetidos]


def otros_costos_for_period(all_items, date_filter):
    """Filtra la lista completa de Otros Costos a los eventos que caen dentro de este
    periodo (mismo date_filter — day_filter o month_filter — que usa el resto de las
    fichas navegables), y regresa la fecha ya como isoformat (string) para el JSON."""
    out = [
        {
            'fecha': it['fecha'].isoformat(),
            'concepto': it['concepto'],
            'monto': it['monto'],
            'notas': it['notas'],
        }
        for it in all_items if date_filter(it['fecha'])
    ]
    out.sort(key=lambda e: e['fecha'], reverse=True)
    return out


def build_period_data(src_path, out_path=None, overlay=None, wb=None):
    """
    Calcula period_data a partir del Excel en src_path. Si out_path se da,
    tambien lo escribe a disco (mismo formato que el pipeline original). Se
    reusa tal cual la logica de calculo ya validada -- unico cambio real es
    que la ruta de entrada/salida ya no esta hardcodeada como constante de
    modulo, para que el backend pueda invocarlo con el archivo que acaba de
    descargar de SharePoint via Graph API.
    """
    # Capa de cargas hechas desde el dashboard (base `bitacora`): overlay=None -> se usa si hay BITACORA_DB_URL; False -> se ignora; dict -> esa capa.
    cap, altas_capa = None, []
    if overlay is not False:
        from app.bitacora import db as _bdb, overlay as _ov
        if overlay or _bdb.activo():
            cap = overlay if isinstance(overlay, dict) else _ov.capa()
    if wb is None:      # parche 18.19: con la base como fuente las hojas de operación se arman desde la base (ver app/bitacora/fuente.py)
        wb = openpyxl.load_workbook(src_path, data_only=True)
        if cap is not None:
            try:
                from app.bitacora import fuente as _fuente
                if _fuente.es_base():
                    _fuente.a_base(wb, cap)
            except Exception:
                import logging as _lg
                _lg.getLogger(__name__).exception("No se pudo armar el libro desde la base; se usa el Excel tal cual")
                wb = openpyxl.load_workbook(src_path, data_only=True)
    kpi_headers, kpi_idx, kpi_rows = load_sheet(wb, 'KPIs Diarios')
    tc_headers, tc_idx, tc_rows = load_sheet(wb, 'Calidad Interna - Tech Champs')
    exp_headers, exp_idx, exp_rows = load_sheet(wb, 'Calidad Interna - Experts')
    tk_headers, tk_idx, tk_rows = load_sheet(wb, 'Tickets Diarios')
    sanear_fechas(kpi_rows, kpi_idx, ['Fecha'], 'KPIs Diarios')
    sanear_numeros(kpi_rows, kpi_idx, {'Calidad (%)': 1.0, 'CSAT (%)': 1.0, '1ª Respuesta (seg)': 1.0, 'Respuesta Final (min)': 1 / 60.0}, 'KPIs Diarios')
    sanear_numeros(tc_rows, tc_idx, {'Puntaje Ponderado (%)': 1.0}, 'Calidad Interna - Tech Champs')
    sanear_numeros(exp_rows, exp_idx, {'Puntaje Ponderado (%)': 1.0}, 'Calidad Interna - Experts')
    sanear_fechas(tk_rows, tk_idx, ['Fecha de Recepción', 'Fecha de Cierre'], 'Tickets Diarios', no_futuras=('Fecha de Cierre',))
    fc_headers, fc_idx, fc_rows = load_sheet(wb, 'Facturación y Cobranza')
    dh_headers, dh_idx, dh_rows = load_sheet(wb, 'Facturación — Detalle por Hora')
    otros_costos_all = load_otros_costos_all(wb)
    # Parche 18.21: lo capturado en el dash (Facturación, Licencias y Equipo, Otros Costos, Contrato) se mezcla encima del Excel (app/bitacora/admin.py).
    adm = None
    if overlay is not False:
        try:
            from app.bitacora import admin as _adm
            adm = _adm.cargar()
            if adm:
                otros_costos_all = _adm.otros_costos(otros_costos_all, adm)
        except Exception:
            import logging as _lg
            _lg.getLogger(__name__).exception("No se pudo leer la captura administrativa; se calcula solo con el Excel")
            adm = None
    agentes_baja = load_agentes_baja(wb)
    tipos_ref = tipos_conocidos(tk_rows, tk_idx, tc_rows, tc_idx, exp_rows, exp_idx)
    agentes_horarios = load_agentes_horarios(wb)
    agentes_numeros = load_agentes_numeros(wb)
    estatus_esperado = load_estatus_esperado(wb)
    if cap is not None:
        agentes_cat, tipifs_cat = _ov.catalogos(wb)
        altas_capa = sorted(cap.get('altas', {}).values(), key=lambda a: (a['ing'], a['emp']))
        agentes_cat = _ov.agentes_con_altas(agentes_cat, altas_capa)
        _ov.fusionar(cap, agentes_cat, (kpi_headers, kpi_idx, kpi_rows), (tk_headers, tk_idx, tk_rows),
                     (tc_headers, tc_idx, tc_rows), (exp_headers, exp_idx, exp_rows))

    try:                                                                         # parche 19.2.0: lo que los agentes marcaron en «Mis pendientes» (cerrado / escalado) cuenta en Pendientes y Producción
        from app.auxiliares import pendientes as _pa_marcas
        _pa_marcas.aplicar(tk_idx, tk_rows)
    except Exception:
        import logging as _lg2
        _lg2.getLogger(__name__).exception("No se pudieron aplicar las marcas de los agentes; se calcula solo con la bitácora")
    integra_tiempos_kpi(kpi_headers, kpi_idx, kpi_rows, tk_idx, tk_rows)        # parche 18.29: tiempos de respuesta desde Tickets Diarios

    # Ronda (25-sep-2026, pedido de Jeremy: "el costo posición, la rentabilidad... hoy no tiene
    # una fuente de vida"): "Rentabilidad y Contrato" y "Licencias y Equipo" YA tenían su propia
    # pestaña en la bitácora — con historial real — pero nunca se habían conectado a este
    # proceso; se guardan con un candado (sheetnames) para no romper el pipeline de otras
    # campañas que todavía no tengan estas pestañas capturadas.
    if 'Rentabilidad y Contrato' in wb.sheetnames:
        rc_headers, rc_idx, rc_rows = load_sheet(wb, 'Rentabilidad y Contrato')
    else:
        rc_headers, rc_idx, rc_rows = [], {}, []
    if 'Licencias y Equipo' in wb.sheetnames:
        lic_headers, lic_idx, lic_rows = load_sheet(wb, 'Licencias y Equipo')
    else:
        lic_headers, lic_idx, lic_rows = [], {}, []
    if 'Licencias por Agente' in wb.sheetnames:
        la_headers, la_idx, la_rows = load_sheet(wb, 'Licencias por Agente')
    else:
        la_headers, la_idx, la_rows = [], {}, []
    # Ronda (28-sep-2026, hallazgo de Jeremy): "Inventario de Equipo" -- ver
    # build_inventario_antiguedad() más arriba. Mismo candado por sheetnames que Rentabilidad/
    # Licencias, por si alguna campaña futura no trae esta pestaña todavía.
    if 'Inventario de Equipo' in wb.sheetnames:
        inv_headers, inv_idx, inv_rows = load_sheet(wb, 'Inventario de Equipo')
    else:
        inv_headers, inv_idx, inv_rows = [], {}, []

    all_dates = set()
    for rows, idx, col in [(kpi_rows, kpi_idx, 'Fecha'), (tk_rows, tk_idx, 'Fecha de Recepción')]:
        for r in rows:
            if r[idx[col]] is not None:
                all_dates.add(d(r[idx[col]]))
    all_dates = sorted(all_dates)
    cierres_fechas = set()
    if 'Fecha de Cierre' in tk_idx:
        for r in tk_rows:
            fc = r[tk_idx['Fecha de Cierre']]
            if isinstance(fc, (datetime, date)):                                  # una celda con texto se ignora
                cierres_fechas.add(d(fc))
    hoy_corte = date.today()
    print("Días con datos:", all_dates[0], "a", all_dates[-1], "(", len(all_dates), "días )")

    periods = {}

    # --- Meses con datos reales de KPIs/Calidad/Producción ---
    months_present = sorted(set((dt.year, dt.month) for dt in all_dates))
    for (anio, mes) in months_present:
        key = f"{anio}-{mes:02d}"
        mes_cerrado = (anio, mes) < (hoy_corte.year, hoy_corte.month)       # un mes ya terminado muestra como pendiente solo lo que sigue abierto hoy
        month_filter = lambda dt, m=mes, y=anio: dt.month == m and dt.year == y
        last_day_of_data = max([dt for dt in all_dates if dt.year == anio and dt.month == mes])
        # Parche 18.22: un día en que solo se cerraron tickets (sin tickets nuevos ni KPIs) también es un día con datos.
        # Sin esto el corte se quedaba en el último día con recepción/KPI y los cierres posteriores no bajaban los pendientes.
        cierres_mes = [c for c in cierres_fechas if c.year == anio and c.month == mes and c <= hoy_corte]
        if cierres_mes:
            last_day_of_data = max(last_day_of_data, max(cierres_mes))
        periods[key] = {
            'label': f"{MESES[mes-1]} de {anio}",
            'tipo': 'mes',
            'kpis': build_kpis_period(kpi_rows, kpi_idx, month_filter),
            'calidad': build_calidad_period(tc_rows, tc_idx, exp_rows, exp_idx, month_filter),
            # Ronda 21-sep: Capacidad usa ventana acumulada (desde el primer día con datos hasta
            # el último día capturado de este mes) — ver nota dentro de build_produccion_period.
            'produccion': build_produccion_period(tk_rows, tk_idx, month_filter, cap_start=None, cap_end=last_day_of_data, agentes_baja=agentes_baja, tipos_ref=tipos_ref),
            # Ronda (23-sep-2026, idea de Jeremy): serie diaria de tickets recibidos DENTRO de
            # este mes (no acumulada, no confundir con la ventana acumulada de Capacidad arriba)
            # -- alimenta la gráfica nueva de tendencia diaria + comparación mes contra mes.
            'tickets_por_dia': build_tickets_por_dia_mes(tk_rows, tk_idx, anio, mes, last_day_of_data),
            'pendientes': pendientes_snapshot(tk_rows, tk_idx, last_day_of_data, mes, anio, estado_actual=mes_cerrado),
            'seguimiento': build_seguimiento_pendientes(tk_rows, tk_idx, last_day_of_data, estatus_esperado, tipos_ref=tipos_ref, estado_actual=mes_cerrado),
            'corte': last_day_of_data.isoformat(),
            'facturacion': build_facturacion_period(fc_rows, fc_idx, dh_rows, dh_idx, month_filter),
            'otros_costos': otros_costos_for_period(otros_costos_all, month_filter),
            'rentabilidad': build_rentabilidad_period(rc_rows, rc_idx, last_day_of_data),
            'licencias': build_licencias_con_inventario(lic_rows, lic_idx, la_rows, la_idx, inv_rows, inv_idx, last_day_of_data,
                                                       agentes_baja=agentes_baja),
        }

    # Ronda (22-sep-2026, pedido de Jeremy): Facturación y Cobranza ahora trae histórico 2025
    # (renglones agregados a la misma pestaña, ver add_historico_2025.py) que NO tiene KPIs/
    # Calidad/Producción capturados — esos meses no pasan por el loop de arriba (solo se arma a
    # partir de las fechas de "KPIs Diarios"/"Tickets Diarios"). Se agrega aquí un periodo tipo
    # 'mes' propio para cada mes que SÍ tenga Facturación pero no haya quedado ya cubierto arriba
    # — con kpis/calidad/producción vacíos (tiene_datos:false, ficha en blanco, principio de
    # honestidad) y solo 'facturacion' con dato real.
    fc_months = sorted(set(
        (d(r[fc_idx['Fecha de Registro']]).year, d(r[fc_idx['Fecha de Registro']]).month)
        for r in fc_rows if r[fc_idx['Fecha de Registro']] is not None
    ))
    for (anio, mes) in fc_months:
        key = f"{anio}-{mes:02d}"
        if key in periods:
            continue
        month_filter = lambda dt, m=mes, y=anio: dt.month == m and dt.year == y
        mes_cutoff = date(anio, mes, calendar.monthrange(anio, mes)[1])
        periods[key] = {
            'label': f"{MESES[mes-1]} de {anio}",
            'tipo': 'mes',
            'kpis': {'tiene_datos': False},
            'calidad': {'tiene_datos': False},
            'produccion': {'tiene_datos': False},
            'pendientes': None,
            'corte': None,
            'facturacion': build_facturacion_period(fc_rows, fc_idx, dh_rows, dh_idx, month_filter),
            'otros_costos': otros_costos_for_period(otros_costos_all, month_filter),
            'rentabilidad': build_rentabilidad_period(rc_rows, rc_idx, mes_cutoff),
            'licencias': build_licencias_con_inventario(lic_rows, lic_idx, la_rows, la_idx, inv_rows, inv_idx, mes_cutoff,
                                                       agentes_baja=agentes_baja),
        }

    # --- Días con datos reales ---
    for dt in all_dates:
        key = dt.isoformat()
        day_filter = lambda d0, target=dt: d0 == target
        periods[key] = {
            'label': f"{dt.day} de {MESES[dt.month-1]} de {dt.year}",
            'tipo': 'dia',
            'kpis': build_kpis_period(kpi_rows, kpi_idx, day_filter),
            'calidad': build_calidad_period(tc_rows, tc_idx, exp_rows, exp_idx, day_filter),
            # Ronda 21-sep: misma ventana acumulada que en los periodos de mes (ver nota en
            # build_produccion_period) — desde el primer día con datos hasta este día.
            'produccion': build_produccion_period(tk_rows, tk_idx, day_filter, cap_start=None, cap_end=dt, agentes_baja=agentes_baja, tipos_ref=tipos_ref),
            'pendientes': pendientes_snapshot(tk_rows, tk_idx, dt, dt.month, dt.year),
            'seguimiento': build_seguimiento_pendientes(tk_rows, tk_idx, dt, estatus_esperado, tipos_ref=tipos_ref),
            'corte': dt.isoformat(),
            'otros_costos': otros_costos_for_period(otros_costos_all, day_filter),
        }
        # "Resueltos Ayer (de N)" para la vista de día: el día anterior.
        prev = dt - timedelta(days=1)
        prev_recibidos = [r for r in tk_rows if r[tk_idx['Fecha de Recepción']] is not None and d(r[tk_idx['Fecha de Recepción']]) == prev]
        prev_resueltos_mismo_dia = sum(1 for r in prev_recibidos if r[tk_idx['Fecha de Cierre']] is not None and d(r[tk_idx['Fecha de Cierre']]) == prev)
        periods[key]['ayer'] = {'recibidos': len(prev_recibidos), 'resueltos_mismo_dia': prev_resueltos_mismo_dia, 'tiene_datos': bool(prev_recibidos)}

    if adm:
        try:
            _adm.sobre_periodos(periods, adm, (la_idx, la_rows), (inv_idx, inv_rows), agentes_baja=agentes_baja)
        except Exception:
            import logging as _lg
            _lg.getLogger(__name__).exception("No se pudo aplicar la captura administrativa a los periodos; se deja el Excel tal cual")

    result = {
        'rango': {'inicio': all_dates[0].isoformat(), 'fin': all_dates[-1].isoformat()},
        'periods': periods,
        'pendientes_por_asignacion': build_pendientes_por_asignacion(tk_rows, tk_idx, max([c for c in (all_dates[-1], *cierres_fechas) if c <= hoy_corte] or [all_dates[-1]]), estatus_esperado, tipos_ref),
        # Horario programado por agente (ver load_agentes_horarios); [] si la bitácora aún no trae las columnas.
        'agentes_horarios': agentes_horarios,
        # No. de Empleado de la campaña (para filtrar la API de asistencia); no se envía al navegador.
        'agentes_numeros': agentes_numeros,
    }
    if cap is not None:
        _ov.inyectar_altas(result, altas_capa)
        if out_path:
            _ov.escribir_estado(os.path.join(os.path.dirname(out_path) or '.', 'bitacora_estado.json'), wb, (tk_headers, tk_idx, tk_rows), agentes_cat, tipifs_cat)
    if out_path:
        # Ronda (24-oct-2026): ahora el proceso corre cada hora, así que alguien puede abrir el dashboard mientras se escribe el
        # archivo. Se escribe a un temporal en la misma carpeta y se reemplaza de un golpe (os.replace es atómico): quien lee ve
        # siempre el archivo completo anterior o el nuevo, nunca uno a medias.
        tmp_path = out_path + '.tmp'
        with open(tmp_path, 'w', encoding='utf-8') as f:
            json.dump(result, f, ensure_ascii=False, indent=1, default=str)
        os.replace(tmp_path, out_path)
        print("Escrito:", out_path, "-", len(periods), "periodos -", len(otros_costos_all), "otros costos (total capturado, sin filtrar por periodo)")
    return result


def main():
    """Compatibilidad con el uso original por línea de comandos (ad hoc, en el archivo de trabajo)."""
    build_period_data(
        src_path="/home/claude/dashboard-inovtiz/excel/Bitacora_Conekta_2026.xlsx",
        out_path="/home/claude/dashboard-inovtiz/period_data.json",
    )


if __name__ == '__main__':
    main()
