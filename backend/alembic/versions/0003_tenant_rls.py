# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Enable and force PostgreSQL Row-Level Security on all tenant-scoped tables.

Revision ID: 0003_tenant_rls
Revises: 0002_feedback_and_guardrails
Create Date: 2026-12-24
"""

from typing import Sequence, Union
from alembic import op

revision: str = "0003_tenant_rls"
down_revision: Union[str, Sequence[str], None] = "0002_feedback_and_guardrails"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TENANT_TABLES = (
    "documents",
    "document_versions",
    "chunks",
    "ingestion_jobs",
    "conversations",
    "messages",
    "message_feedback",
)


def upgrade() -> None:
    """Enable and force RLS policies keyed on app.tenant_id."""
    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table};")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation ON {table}
            USING (
                current_setting('app.bypass_rls', true) = 'on'
                OR tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            )
            WITH CHECK (
                current_setting('app.bypass_rls', true) = 'on'
                OR tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            );
            """
        )


def downgrade() -> None:
    """Drop RLS policies and disable RLS on tenant-scoped tables."""
    for table in TENANT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table};")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")
