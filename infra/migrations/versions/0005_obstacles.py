"""Obstacles et leur histoire (ADR 0011).

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "obstacles",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", _TS, server_default=sa.func.now(), nullable=False),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("stops_work", sa.Boolean(), nullable=False),
        sa.Column("blocked_person", sa.String(120), nullable=False),
        sa.Column("holder", sa.String(120), nullable=False),
        sa.Column("holder_since", _TS, nullable=False),
        sa.Column("reported_at", _TS, nullable=False),
        sa.Column("needed_by", sa.Date()),
        sa.Column("amount_cad", sa.Numeric(14, 2)),
        sa.Column("confirmed_by", sa.String(120)),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.CheckConstraint("amount_cad IS NULL OR amount_cad >= 0", name="amount_non_negative"),
        sa.CheckConstraint(
            "status <> 'resolved' OR confirmed_by IS NOT NULL", name="confirmed_by_required"
        ),
    )
    op.create_table(
        "obstacle_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", _TS, server_default=sa.func.now(), nullable=False),
        sa.Column(
            "obstacle_id",
            sa.Uuid(),
            sa.ForeignKey("obstacles.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("at", _TS, nullable=False),
        sa.Column("step", sa.String(9), nullable=False),
        sa.Column("author", sa.String(120), nullable=False),
        sa.Column("holder", sa.String(120), nullable=False),
        sa.Column("note", sa.Text()),
        sa.UniqueConstraint("obstacle_id", "position"),
    )


def downgrade() -> None:
    op.drop_table("obstacle_events")
    op.drop_table("obstacles")
