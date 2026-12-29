"""Track physical file removals across failed commits and restarts."""
import sqlalchemy as sa
from alembic import op

revision = "a9d2e80872bc"
down_revision = "7a4d2e901bc6"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "pending_file_deletions",
        sa.Column("relative_path", sa.String(512), primary_key=True),
        sa.Column("queued_at", sa.DateTime(), nullable=False),
    )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT 1 FROM pending_file_deletions LIMIT 1")):
        raise RuntimeError("Drain pending photo removals before downgrade")
    op.drop_table("pending_file_deletions")
