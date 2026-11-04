"""Revoke existing sessions when credentials or account status change."""
from alembic import op
import sqlalchemy as sa

revision = '7a4d2e901bc6'
down_revision = 'f37c8b5d0213'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('users', sa.Column('token_version', sa.Integer(), nullable=False, server_default='0'))


def downgrade():
    op.drop_column('users', 'token_version')
