"""Quien se da de baja y se borra de la hoja Agentes pierde su «Tipo de Agente (auto)»: no debe salir «null»."""
import datetime as dt

from app.data import pipeline as P

IDX = {'Fecha de Recepción': 0, 'Fecha de Cierre': 1, 'Estatus del Ticket': 2, 'Nombre del Agente': 3, 'Tipo de Agente (auto)': 4}


def _t(dia, agente, tipo):
    f = dt.datetime(2026, 10, dia)
    return [f, f, 'Resuelto', agente, tipo]


def _prod(rows, mes, tipos_ref=None):
    return P.build_produccion_period(rows, IDX, lambda d: d.month == mes, cap_end=dt.date(2026, mes, 28), tipos_ref=tipos_ref)


def test_tipo_perdido_se_recupera_de_otro_ticket_y_no_sale_null():
    rows = [_t(2, 'David', None), _t(3, 'David', 'Experts/SMB'), _t(2, 'Ana', 'Tech Champs')]
    out = _prod(rows, 10, P.tipos_conocidos(rows, IDX))
    assert None not in out['split']
    assert {a['nombre']: a['tipo'] for a in out['agentes']}['David'] == 'Experts/SMB'


def test_tipo_perdido_se_recupera_de_calidad():
    rows = [_t(2, 'David', None)]
    exp_idx = {'Nombre del Agente': 0}
    ref = P.tipos_conocidos(rows, IDX, exp_rows=[['David']], exp_idx=exp_idx)
    assert _prod(rows, 10, ref)['agentes'][0]['tipo'] == 'Experts/SMB'


def test_sin_ninguna_pista_queda_sin_clasificar_no_null():
    out = _prod([_t(2, 'David', None)], 10, {})
    assert list(out['split']) == [P.SIN_TIPO]


def test_con_produccion_se_conserva_ese_mes_y_al_siguiente_ya_no_sale():
    rows = [_t(2, 'David', None), _t(5, 'Ana', 'Tech Champs')]
    ref = {'David': 'Experts/SMB'}
    octubre = _prod(rows, 10, ref)
    assert 'David' in [a['nombre'] for a in octubre['agentes']]
    rows_nov = rows + [[dt.datetime(2026, 11, 3), dt.datetime(2026, 11, 3), 'Resuelto', 'Ana', 'Tech Champs']]
    nov = P.build_produccion_period(rows_nov, IDX, lambda d: d.month == 11, cap_end=dt.date(2026, 11, 28), tipos_ref=ref)
    assert 'David' not in [a['nombre'] for a in nov['agentes']]


def test_seguimiento_de_pendientes_tambien_recupera_el_tipo():
    idx = dict(IDX, **{'Subcategoría de Cierre': 5, 'SLA Esperado (auto)': 6, 'Folio de Ticket (Conekta)': 7, 'Categoría (auto)': 8})
    f = dt.datetime(2026, 10, 2)
    fila = [f, None, 'En Espera', 'David', None, 'X', 3, 1001, 'Cat']
    out = P.build_seguimiento_pendientes([fila], idx, dt.date(2026, 10, 20), tipos_ref={'David': 'Experts/SMB'})
    assert [a['tipo'] for a in out['por_agente']] == ['Experts/SMB']
    sin = P.build_seguimiento_pendientes([fila], idx, dt.date(2026, 10, 20))
    assert [a['tipo'] for a in sin['por_agente']] == [P.SIN_TIPO]
