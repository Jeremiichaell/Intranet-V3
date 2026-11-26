"""Unificación Asistencia + Checadas (3-nov-2026): una sola cuadrícula; el detalle sale en una ficha al dar clic.
El comportamiento en navegador se verificó con Playwright; aquí se protege la estructura del dashboard."""
import pathlib

HTML = (pathlib.Path(__file__).resolve().parents[1] / "app" / "frontend" / "dashboard.html").read_text(encoding="utf-8")


def test_ficha_y_columna_horas():
    assert "function openFicha(" in HTML
    assert "function openFichaPersona(" in HTML
    assert "data-fi=" in HTML
    assert "'<th>Horas</th><th class=\"al\">Alertas</th>'" in HTML


def test_ya_no_hay_segunda_cuadricula_de_checadas():
    assert "<th>Horas</th><th>Extra</th>" not in HTML
    assert "Checadas y horas extra</div>" not in HTML
    assert "Horas extra y revisión" not in HTML          # la lista y las tarjetas de abajo se quitaron: el semáforo avisa y se autoriza desde la ficha


def test_tarjetas_de_asistencia():
    assert ">Horas extra de la semana<" in HTML
    assert "'Jornadas incompletas'" in HTML
    assert "'Rachas en alerta'" not in HTML
    assert "data-att-act=\"authall\"" not in HTML.split("function punchHtml")[1].split("function downloadPunchTemplate")[0]


def test_acciones_de_la_ficha_resuelven_la_campana():
    assert "function rootOf(" in HTML
    assert "data-camp=\"' + camp + '\"" in HTML


def test_las_fichas_muestran_fecha_completa_con_mes_y_anio():
    html = HTML
    assert "function dayFull(" in html and "function rangeFull(" in html
    assert html.count("esc(dayFull(d))") >= 3 and "esc(rangeFull(days[0], days[6]))" in html
