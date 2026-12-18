"""Widen players.id / answers.player_id to 64 characters.

AI contestants use "<game uuid>:ai:<system>" (up to 49 characters). SQLite does not enforce
VARCHAR lengths, PostgreSQL does: found by running the game against PostgreSQL 16.
The SQLite schema is widened too, so both dialects match the models.

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # batch mode: plain ALTERs on PostgreSQL, a table copy on SQLite (foreign keys are OFF on
    # Alembic's own connection, so rebuilding `players` cannot cascade-delete answers).
    with op.batch_alter_table("answers") as b:
        b.alter_column("player_id", type_=sa.String(64), existing_type=sa.String(36), existing_nullable=False)
    with op.batch_alter_table("players") as b:
        b.alter_column("id", type_=sa.String(64), existing_type=sa.String(36), existing_nullable=False)


def downgrade() -> None:
    with op.batch_alter_table("answers") as b:
        b.alter_column("player_id", type_=sa.String(36), existing_type=sa.String(64), existing_nullable=False)
    with op.batch_alter_table("players") as b:
        b.alter_column("id", type_=sa.String(36), existing_type=sa.String(64), existing_nullable=False)
