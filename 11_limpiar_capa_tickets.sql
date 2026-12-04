-- Parche 19.0.5 · Borra de la base de Conekta los tickets cargados al dashboard (la capa que pisaba a la bitácora).
-- Solo toca tickets de Conekta: KPIs, calidad, altas, retros y demás NO se tocan.
-- Antes de borrar guarda un respaldo en dos tablas (dash_fila_tickets_resp y dash_lote_tickets_resp). PostgreSQL.
-- Hacer ANTES: respaldo normal de la base. Se puede correr completo en una sola transacción.

BEGIN;

-- 1) Respaldo
CREATE TABLE IF NOT EXISTS dash_lote_tickets_resp AS
  SELECT * FROM dash_lote WHERE modulo = 'tickets' AND campana = 'conekta';
CREATE TABLE IF NOT EXISTS dash_fila_tickets_resp AS
  SELECT f.* FROM dash_fila f JOIN dash_lote l ON l.id = f.lote_id WHERE f.modulo = 'tickets' AND l.campana = 'conekta';

-- 2) Cuántos se van a borrar (revisar antes del COMMIT)
SELECT (SELECT count(*) FROM dash_lote_tickets_resp) AS lotes, (SELECT count(*) FROM dash_fila_tickets_resp) AS filas;

-- 3) Borrado (primero las filas, luego los lotes)
DELETE FROM dash_fila WHERE modulo = 'tickets' AND lote_id IN (SELECT id FROM dash_lote WHERE campana = 'conekta' AND modulo = 'tickets');
DELETE FROM dash_lote WHERE modulo = 'tickets' AND campana = 'conekta';

COMMIT;

-- Para deshacer (devuelve lo respaldado):
--   INSERT INTO dash_lote SELECT * FROM dash_lote_tickets_resp;
--   INSERT INTO dash_fila SELECT * FROM dash_fila_tickets_resp;
-- Cuando ya no se necesite el respaldo:
--   DROP TABLE dash_fila_tickets_resp; DROP TABLE dash_lote_tickets_resp;
