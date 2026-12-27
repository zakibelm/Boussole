"""Début et fin réels des actions, pour le Gantt (ADR 0014).

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("start_date", sa.Date()))
    op.add_column("tasks", sa.Column("done_date", sa.Date()))


def downgrade() -> None:
    op.drop_column("tasks", "done_date")
    op.drop_column("tasks", "start_date")
