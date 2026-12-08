"""Head to head: saved comparison of two documents.

Revision ID: 0005_comparisons
Revises: 0004_reports_chat
Create Date: 2026-12-08
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_comparisons"
down_revision: Union[str, None] = "0004_reports_chat"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "comparisons",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("document_a_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("document_b_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("facts_hash", sa.String(64), nullable=False),
        sa.Column("result", sa.JSON, nullable=False),
        sa.Column("model", sa.String(100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_comparisons_document_a_id", "comparisons", ["document_a_id"])
    op.create_index("ix_comparisons_document_b_id", "comparisons", ["document_b_id"])
    op.create_unique_constraint("uq_comparisons_pair", "comparisons", ["document_a_id", "document_b_id"])


def downgrade() -> None:
    op.drop_constraint("uq_comparisons_pair", "comparisons", type_="unique")
    op.drop_index("ix_comparisons_document_b_id", table_name="comparisons")
    op.drop_index("ix_comparisons_document_a_id", table_name="comparisons")
    op.drop_table("comparisons")
