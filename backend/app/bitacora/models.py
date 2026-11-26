"""Tablas de los módulos del dashboard (espejo de sql/03_modulos_dashboard.sql; en producción las crea TI con ese script)."""
from sqlalchemy import (BigInteger, Column, Date, DateTime, ForeignKey, Index, Integer, JSON, MetaData, String, Table, Text, func)
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()
_J = JSON().with_variant(JSONB(), "postgresql")
_ID = BigInteger().with_variant(Integer(), "sqlite")           # autoincremento también en SQLite (pruebas)

dash_lote = Table(
    "dash_lote", metadata,
    Column("id", _ID, primary_key=True, autoincrement=True),
    Column("campana", Text, nullable=False, server_default="conekta"),
    Column("modulo", Text, nullable=False),
    Column("archivo", Text, nullable=False),
    Column("detalle", Text),
    Column("mes", Text, nullable=False),
    Column("autor", Text, nullable=False),
    Column("autor_nombre", Text),
    Column("creado_en", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("estado", Text, nullable=False, server_default="aplicado"),
    Column("revertido_por", Text),
    Column("revertido_en", DateTime(timezone=True)),
    Column("nota", Text),
    Column("resumen", _J, nullable=False),
)

dash_fila = Table(
    "dash_fila", metadata,
    Column("id", _ID, primary_key=True, autoincrement=True),
    Column("lote_id", BigInteger, ForeignKey("dash_lote.id"), nullable=False, index=True),
    Column("modulo", Text, nullable=False),
    Column("clave", Text, nullable=False),
    Column("datos", _J, nullable=False),
    Index("dash_fila_clave_idx", "modulo", "clave"),
)

dash_cierre_mes = Table(
    "dash_cierre_mes", metadata,
    Column("campana", Text, primary_key=True),
    Column("mes", Text, primary_key=True),
    Column("cerrado_por", Text, nullable=False),
    Column("cerrado_en", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("reabierto_por", Text),
    Column("reabierto_en", DateTime(timezone=True)),
)

dash_config = Table(
    "dash_config", metadata,
    Column("id", _ID, primary_key=True, autoincrement=True),
    Column("campana", Text, nullable=False),
    Column("clave", Text, nullable=False),
    Column("valor", _J, nullable=False),
    Column("vigente_desde", Date, nullable=False),
    Column("autor", Text, nullable=False),
    Column("creado_en", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

dash_retro = Table(
    "dash_retro", metadata,
    Column("id", _ID, primary_key=True, autoincrement=True),
    Column("campana", Text, nullable=False, server_default="conekta"),
    Column("tipo", Text, nullable=False),
    Column("no_empleado", Integer, nullable=False),
    Column("fecha", Date, nullable=False),
    Column("estado", Text, nullable=False, server_default="guardada"),
    Column("datos", _J, nullable=False),
    Column("autor", Text, nullable=False),
    Column("creado_en", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("anulada_por", Text),
    Column("anulada_en", DateTime(timezone=True)),
)
