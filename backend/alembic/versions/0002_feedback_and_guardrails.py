# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Add message guardrail metadata and message_feedback table.

Revision ID: 0002_feedback_and_guardrails
Revises: 0001_initial_schema
Create Date: 2026-12-20
"""

from typing import Sequence, Union
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_feedback_and_guardrails"
down_revision: Union[str, Sequence[str], None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add guardrail columns to messages and create message_feedback table."""
    op.add_column(
        "messages",
        sa.Column(
            "retrieved_chunk_ids",
            postgresql.JSONB(),
            server_default="[]",
            nullable=False,
        ),
    )
    op.add_column(
        "messages",
        sa.Column("top_rerank_score", sa.Float(), nullable=True),
    )
    op.add_column(
        "messages",
        sa.Column(
            "grounding_warning",
            sa.Boolean(),
            server_default="false",
            nullable=False,
        ),
    )

    op.create_table(
        "message_feedback",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "message_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("messages.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("rating", sa.String(16), nullable=False),
        sa.Column("reason_code", sa.String(64), nullable=True),
        sa.Column("rewritten_query", sa.Text(), nullable=True),
        sa.Column(
            "retrieved_chunk_ids",
            postgresql.JSONB(),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("top_rerank_score", sa.Float(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_message_feedback_message_id", "message_feedback", ["message_id"])
    op.create_index("ix_message_feedback_tenant_id", "message_feedback", ["tenant_id"])


def downgrade() -> None:
    """Drop message_feedback table and guardrail columns."""
    op.drop_table("message_feedback")
    op.drop_column("messages", "grounding_warning")
    op.drop_column("messages", "top_rerank_score")
    op.drop_column("messages", "retrieved_chunk_ids")
