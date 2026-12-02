-- Parche 19.0.3 · restricciones CHECK de aux_evento con TODOS los estados que usa el código.
-- Motivo: el 19.0 agregó el estado «des» (Desayuno) y el 18.30/19.0 «tkt» (Con ticket) y «fac» (Trabajando), pero la base conservaba los 8 estados originales
-- (on, com, per, ret, cap, reu, rh, tec). Cada intento de Desayuno fallaba con CheckViolation y la API respondía 409.
-- Hay que correrlo como el dueño de la tabla (guardias_owner). No borra ni cambia filas; es seguro repetirlo.
-- Si en el futuro se agrega otro estado, hay que tocar `ESTADOS` en app/auxiliares/store.py Y volver a correr este script con el estado nuevo
-- (la prueba tests/test_aux_evento_checks.py avisa si las dos listas no coinciden).
--
-- Estados:  on com des per ret cap reu rh tec tkt fac
-- Modos:    home ofi          (sin cambio; se vuelve a crear igual)

-- ===== PostgreSQL =====
BEGIN;
ALTER TABLE aux_evento DROP CONSTRAINT IF EXISTS aux_evento_estado_check;
ALTER TABLE aux_evento ADD CONSTRAINT aux_evento_estado_check
    CHECK (estado IN ('on','com','des','per','ret','cap','reu','rh','tec','tkt','fac'));
ALTER TABLE aux_evento DROP CONSTRAINT IF EXISTS aux_evento_modo_check;
ALTER TABLE aux_evento ADD CONSTRAINT aux_evento_modo_check
    CHECK (modo IN ('home','ofi'));
COMMIT;

-- Verificación (debe listar los 11 estados):
--   SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = 'aux_evento'::regclass AND contype = 'c';

-- ===== SQL Server =====
-- IF EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = 'aux_evento_estado_check') ALTER TABLE aux_evento DROP CONSTRAINT aux_evento_estado_check;
-- ALTER TABLE aux_evento ADD CONSTRAINT aux_evento_estado_check CHECK (estado IN ('on','com','des','per','ret','cap','reu','rh','tec','tkt','fac'));
-- IF EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = 'aux_evento_modo_check') ALTER TABLE aux_evento DROP CONSTRAINT aux_evento_modo_check;
-- ALTER TABLE aux_evento ADD CONSTRAINT aux_evento_modo_check CHECK (modo IN ('home','ofi'));

-- ===== MySQL 8.0.16+ =====
-- ALTER TABLE aux_evento DROP CHECK aux_evento_estado_check;
-- ALTER TABLE aux_evento ADD CONSTRAINT aux_evento_estado_check CHECK (estado IN ('on','com','des','per','ret','cap','reu','rh','tec','tkt','fac'));
-- ALTER TABLE aux_evento DROP CHECK aux_evento_modo_check;
-- ALTER TABLE aux_evento ADD CONSTRAINT aux_evento_modo_check CHECK (modo IN ('home','ofi'));
