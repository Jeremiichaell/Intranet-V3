#!/usr/bin/env python3
"""
Proceso de actualización (adaptación de gen_period_data.py / build_period_data.py del
archivo de trabajo original): descarga la bitácora más reciente vía Graph
API y regenera period_data.json para que el backend lo sirva.

Frecuencia (decisión de Jeremy, 24-oct-2026): **cada hora, de lunes a viernes** (antes: una vez al día a las
11:00). Hora de Ciudad de México (America/Mexico_City, CST, UTC-6, sin horario de verano -- zona horaria
confirmada por Ángel/TI el 25-sep-2026, así que el timer/cron del sistema ya corre en esa zona).

Timer de systemd (dashboard-inovitz-refresh.timer), en lugar de la línea de 11:00:
    OnCalendar=Mon..Fri *-*-* *:00:00
    Persistent=false
Para limitarlo a horario de oficina, por ejemplo de 7 a 21 h:  OnCalendar=Mon..Fri *-*-* 07..21:00:00
Después:  systemctl daemon-reload && systemctl restart dashboard-inovitz-refresh.timer
Equivalente en crontab:  0 * * * 1-5 cd /opt/dashboard-inovitz/backend && venv/bin/python -m app.cron.daily_refresh >> /var/log/dashboard-inovitz/cron.log 2>&1

Seguridad de la corrida cada hora: si una corrida sigue en marcha cuando llega la siguiente, la nueva no arranca (candado
de archivo); si la descarga o el cálculo fallan, period_data.json no se toca (se conserva el anterior); y el archivo se
reemplaza de forma atómica, así que nadie lo lee a medias. El nombre del módulo no cambió (daily_refresh) para no tocar
la unidad de systemd.

*** Sin probar en vivo *** — depende de app/graph/sharepoint.py, que no se
pudo ejercitar desde este entorno de trabajo (ver README.md). Antes de
confiar en el cron real, correr este script a mano una vez en el servidor y
confirmar que period_data.json se actualiza sin errores.
"""
import logging
import os
import shutil
import sys
import tempfile

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("daily_refresh")


def main() -> int:
    import fcntl
    from app.data.pipeline import build_period_data
    from app.routers.dashboard import PERIOD_DATA_PATH

    lock_dir = os.path.dirname(PERIOD_DATA_PATH) or tempfile.gettempdir()
    try:
        os.makedirs(lock_dir, exist_ok=True)
    except OSError:
        lock_dir = tempfile.gettempdir()
    lock = open(os.path.join(lock_dir, ".refresh.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log.warning("Ya hay una actualización en curso; se omite esta corrida.")
        return 0
    from app.graph.sharepoint import download_excel

    with tempfile.TemporaryDirectory() as tmp:
        excel_path = os.path.join(tmp, "Bitacora_Conekta_2026.xlsx")
        log.info("Descargando bitácora desde SharePoint vía Graph API...")
        download_excel(excel_path)
        log.info("Descarga OK, tamaño: %d bytes", os.path.getsize(excel_path))

        # Copia de la bitácora para la descarga de pendientes en Excel (se reemplaza de golpe, igual que period_data.json).
        from app.data.pendientes_export import bitacora_copy_path
        destino = bitacora_copy_path()
        os.makedirs(os.path.dirname(destino), exist_ok=True)
        shutil.copyfile(excel_path, destino + ".tmp")
        os.replace(destino + ".tmp", destino)

        os.makedirs(os.path.dirname(PERIOD_DATA_PATH), exist_ok=True)
        log.info("Recalculando period_data.json...")
        result = build_period_data(excel_path, out_path=PERIOD_DATA_PATH)
        log.info("Listo: %d periodos escritos en %s", len(result["periods"]), PERIOD_DATA_PATH)
    try:                                                   # aviso por correo de las retros de asistencia que pasaron de 48 h (no hace nada sin BITACORA_DB_URL)
        from app.bitacora import retro_avisos
        n = retro_avisos.revisar()
        if n:
            log.info("Retros vencidas avisadas por correo: %d", n)
    except Exception:                                      # noqa: BLE001
        log.exception("No se pudo revisar las retros vencidas (la actualización de datos ya terminó bien).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
