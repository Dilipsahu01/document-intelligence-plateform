# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Add last_active_at to tenants for 7-day inactivity cleanup.

Revision ID: 0004_tenant_last_active
Revises: 0003_tenant_rls
Create Date: 2026-12-28
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "0004_tenant_last_active"
down_revision: Union[str, Sequence[str], None] = "0003_tenant_rls"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "tenants",
        sa.Column(
            "last_active_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.execute("UPDATE tenants SET last_active_at = created_at")


def downgrade() -> None:
    op.drop_column("tenants", "last_active_at")
