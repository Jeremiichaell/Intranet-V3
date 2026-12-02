"""Parche 19.0.2: acceso de Alan como Dirección y reglas de «En Espera» con Fecha Fin."""
from datetime import datetime

from app.access.profiles import AccessDirectory, Perfil
from app.data import pipeline as p

H = ['Estatus', 'ID', 'Fecha Asignacion', 'Agente', 'Fecha inicio', 'Fecha Primer contacto', 'Fecha Fin', 'Hora de asignacion', 'Fecha de cierre',
     'Hora de cierre', 'Tipificacion', '1er contacto en segundos', 'Respuesta final minutos']


def _filas(*rows):
    idx = {h: i for i, h in enumerate(H)}
    return H, idx, list(rows)


def _fila(estatus, folio, asig, ini, pc, fin):
    return (estatus, folio, asig, 'Ana', ini, pc, fin, None, None, None, 'Tema', None, None)


def test_alan_entra_como_direccion():
    d = AccessDirectory()
    assert d.get_profile("alan.jimenez@grupocsi.com") == Perfil.DIRECCION
    assert d.get_profile("Alan.Jimenez@grupocsi.com") == Perfil.DIRECCION      # sin importar mayúsculas
    assert d.get_profile("otra.persona@grupocsi.com") is None


def test_en_espera_con_fecha_fin_sigue_pendiente_y_calcula_respuesta_final():
    dia = datetime(2026, 12, 1)
    h, idx, rows = p.normaliza_tickets(*_filas(
        _fila('En Espera', 1, dia, datetime(2026, 12, 1, 15, 26), datetime(2026, 12, 1, 15, 39), datetime(2026, 12, 1, 16, 33)),
        _fila('Resuelto', 2, dia, datetime(2026, 12, 1, 9, 0), datetime(2026, 12, 1, 9, 10), datetime(2026, 12, 1, 10, 0)),
    ))
    esp, res = rows
    assert esp[idx['Fecha de Cierre']] is None                         # sin cierre mientras siga En Espera
    assert esp[idx['Respuesta final minutos']] == 54                   # pero la respuesta final se mide hasta el último toque
    assert res[idx['Fecha de Cierre']] == datetime(2026, 12, 1)
    assert res[idx['Respuesta final minutos']] == 50


def test_ticket_sin_fecha_inicio_cuenta_el_dia_de_su_asignacion():
    dia = datetime(2026, 12, 1, 8, 30)
    h, idx, rows = p.normaliza_tickets(*_filas(_fila('En Espera', 3, dia, None, None, None)))
    assert rows[0][idx['Fecha de Recepción']] == datetime(2026, 12, 1)


def test_mes_cerrado_no_cuenta_como_pendiente_lo_que_ya_se_cerro():
    from datetime import date
    idx = {'Fecha de Recepción': 0, 'Fecha de Cierre': 1, 'Estatus del Ticket': 2}
    cerrado_despues = (datetime(2026, 10, 30), datetime(2026, 11, 23), 'Resuelto')
    sigue_abierto = (datetime(2026, 10, 30), None, 'En Espera')
    corte = date(2026, 10, 31)
    assert p.es_abierto_al_corte(cerrado_despues, idx, corte) is True                          # foto del día (vistas diarias)
    assert p.es_abierto_al_corte(cerrado_despues, idx, corte, estado_actual=True) is False     # mes ya cerrado: ya no es pendiente
    assert p.es_abierto_al_corte(sigue_abierto, idx, corte, estado_actual=True) is True


def test_pendientes_por_mes_de_asignacion_y_todos():
    from datetime import date
    H2 = ['Fecha de Llegada del Ticket', 'Fecha de Recepción', 'Fecha de Cierre', 'Estatus del Ticket', 'Subcategoría de Cierre', 'SLA Esperado (auto)',
          'Nombre del Agente', 'Tipo de Agente (auto)', 'Folio de Ticket (Conekta)', 'Categoría (auto)']
    idx = {h: i for i, h in enumerate(H2)}
    def t(asig, rec, cierre, st):
        return (asig, rec, cierre, st, 'Tema', None, 'Ana', None, 1, None)
    rows = [t(datetime(2026, 11, 20), datetime(2026, 11, 20), None, 'En Espera'),
            t(datetime(2026, 11, 30), datetime(2026, 12, 1), None, 'En Espera'),         # asignado en noviembre, empezó en diciembre
            t(datetime(2026, 12, 1), datetime(2026, 12, 1), None, 'En Espera'),
            t(datetime(2026, 10, 30), datetime(2026, 10, 30), datetime(2026, 11, 23), 'Resuelto')]
    x = p.build_pendientes_por_asignacion(rows, idx, date(2026, 12, 2))
    assert x['todos']['total'] == 3
    assert [(m['mes'], m['total']) for m in x['meses']] == [('2026-12', 1), ('2026-11', 2)]
    assert x['meses'][1]['seguimiento']['total'] == 2


def test_excel_de_pendientes_respeta_el_mes_de_asignacion():
    from datetime import date
    from app.data import pendientes_export as X
    H2 = ['Fecha de Llegada del Ticket', 'Fecha de Recepción', 'Fecha de Cierre', 'Estatus del Ticket', 'Subcategoría de Cierre', 'SLA Esperado (auto)',
          'Nombre del Agente', 'Tipo de Agente (auto)', 'Folio de Ticket (Conekta)', 'Categoría (auto)']
    idx = {h: i for i, h in enumerate(H2)}
    def t(asig, rec, cierre, st, folio):
        return (asig, rec, cierre, st, 'Tema', None, 'Ana', None, folio, None)
    rows = [t(datetime(2026, 11, 20), datetime(2026, 11, 20), None, 'En Espera', 1), t(datetime(2026, 12, 1), datetime(2026, 12, 1), None, 'En Espera', 2),
            t(datetime(2026, 10, 30), datetime(2026, 10, 30), datetime(2026, 11, 23), 'Resuelto', 3)]
    tk = (H2, idx, rows)
    corte = date(2026, 12, 2)
    assert len(X.pendientes_detalle(None, corte, tk, asig='todos', actual=True)['filas']) == 2
    assert len(X.pendientes_detalle(None, corte, tk, asig='2026-11', actual=True)['filas']) == 1
    assert len(X.pendientes_detalle(None, date(2026, 10, 31), tk)['filas']) == 1            # foto al 31-oct: el de octubre estaba abierto
    assert len(X.pendientes_detalle(None, date(2026, 10, 31), tk, actual=True)['filas']) == 0  # mes cerrado: ya no
