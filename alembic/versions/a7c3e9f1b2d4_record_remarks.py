"""record: add remarks

Revision ID: a7c3e9f1b2d4
Revises: f6b8d0e2a4c6
Create Date: 2026-12-08 00:00:00.000000

General remarks on a record. Separate from field_note, which is printed
on the specimen label.
"""
from alembic import op
import sqlalchemy as sa


revision = 'a7c3e9f1b2d4'
down_revision = 'f6b8d0e2a4c6'
branch_labels = None
depends_on = None


def upgrade():
    # IF NOT EXISTS: the column may have been added to prod by hand before
    # this migration was deployed
    op.execute('ALTER TABLE record ADD COLUMN IF NOT EXISTS remarks text')


def downgrade():
    op.drop_column('record', 'remarks')
