"""Moteur de base de données. SQLite : chaque transaction réserve l'écriture dès le
début (BEGIN IMMEDIATE), ce qui sérialise aussi les écritures entre processus
(site web et commandes), en plus du verrou du journal d'audit."""

from typing import Any

from sqlalchemy import Engine, create_engine, event, inspect, text
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateColumn

from boussole.core.models import Base


def make_engine(url: str) -> Engine:
    engine = create_engine(url)
    if engine.dialect.name == "sqlite":
        _immediate_transactions(engine)
    return engine


def _immediate_transactions(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _no_implicit_begin(dbapi_connection: Any, _: Any) -> None:
        dbapi_connection.isolation_level = None

    @event.listens_for(engine, "begin")
    def _begin_immediate(connection: Any) -> None:
        connection.exec_driver_sql("BEGIN IMMEDIATE")


def serialize_writes(session: Session) -> None:
    """Verrou d'écriture partagé par le journal d'audit et les réservations de budget.

    PostgreSQL : verrou consultatif de transaction. SQLite : la transaction a déjà
    réservé l'écriture (BEGIN IMMEDIATE, voir make_engine).
    """
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(hashtext('agent_log'))"))


def add_missing_columns(engine: Engine) -> None:
    """Mode léger : une colonne facultative ajoutée au modèle est ajoutée à la table existante.

    Ajouts seulement : rien n'est supprimé, renommé ni converti. Une colonne obligatoire
    demande une vraie migration, donc le démarrage s'arrête.
    """
    with engine.begin() as connection:
        found = inspect(connection)
        for table in Base.metadata.sorted_tables:
            present = {c["name"] for c in found.get_columns(table.name)}
            for column in table.columns:
                if column.name in present:
                    continue
                if not column.nullable:
                    raise RuntimeError(f"Migration requise : {table.name}.{column.name}")
                ddl = CreateColumn(column).compile(dialect=engine.dialect)
                connection.execute(text(f"ALTER TABLE {table.name} ADD COLUMN {ddl}"))
