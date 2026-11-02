"""Immutable content versions, including current-content snapshots for existing documents."""

from alembic import op
import sqlalchemy as sa

revision = "20261101_03"
down_revision = "20261101_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "document_versions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_id", sa.Integer(), sa.ForeignKey("documents.id"), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("author_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("source_version_id", sa.Integer(), sa.ForeignKey("document_versions.id"), nullable=True),
        sa.UniqueConstraint("document_id", "version_number"),
        sa.CheckConstraint("version_number > 0"),
    )
    op.create_index("ix_document_versions_document_id", "document_versions", ["document_id"])
    op.execute(
        sa.text(
            """
            INSERT INTO document_versions (document_id, version_number, content, author_id)
            SELECT d.id, 1, d.current_content,
                   COALESCE(
                       (SELECT a.actor_id FROM audit_logs AS a
                        WHERE a.workspace_id = d.workspace_id
                          AND a.resource_type = 'document'
                          AND a.resource_id = d.id
                          AND a.action = 'document.edit'
                        ORDER BY a.created_at DESC, a.id DESC LIMIT 1),
                       d.created_by
                   )
            FROM documents AS d
            """
        )
    )


def downgrade() -> None:
    op.drop_table("document_versions")
