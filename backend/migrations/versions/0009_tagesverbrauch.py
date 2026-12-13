"""Tagessummen des Claude-Code-Verbrauchs je Konto und Modell (ADR 0023).

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-13 12:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "observed_usage_daily",
        sa.Column("day", sa.String(length=10), nullable=False),
        sa.Column("account_label", sa.String(length=200), nullable=False),
        sa.Column("account_email", sa.String(length=320), nullable=False),
        sa.Column("model", sa.String(length=200), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("cache_read_tokens", sa.Integer(), nullable=False),
        sa.Column("cache_creation_tokens", sa.Integer(), nullable=False),
        sa.Column("cost_usd_micros", sa.Integer(), nullable=False),
        sa.Column("api_request_count", sa.Integer(), nullable=False),
        sa.Column("cost_complete", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint(
            "day",
            "account_label",
            "account_email",
            "model",
            name=op.f("pk_observed_usage_daily"),
        ),
    )


def downgrade() -> None:
    op.drop_table("observed_usage_daily")
