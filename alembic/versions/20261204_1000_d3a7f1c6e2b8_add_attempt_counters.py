"""add download and index attempt counters

download_attempts and index_attempts count how many times a tender has
moved to DOWNLOADING and to CHUNKING. A tender whose count for its failed
stage reaches 3 is an abandoned tender. Existing rows start at 0.

Revision ID: d3a7f1c6e2b8
Revises: b5d1e8a3c9f2
Create Date: 2026-12-04 10:00:00.000000

"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d3a7f1c6e2b8"
down_revision: str | None = "b5d1e8a3c9f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for column in ("download_attempts", "index_attempts"):
        op.add_column(
            "tender_records",
            sa.Column(column, sa.Integer(), nullable=False, server_default="0"),
        )


def downgrade() -> None:
    op.drop_column("tender_records", "index_attempts")
    op.drop_column("tender_records", "download_attempts")
