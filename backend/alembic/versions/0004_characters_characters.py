"""Characters: looks, stories and jobs, and the Characters fields on faceless_character.

Safe on existing data: it adds three tables, six nullable columns and one
unique index on faceless_character (user_id, handle; existing rows have no
handle, and SQLite lets NULLs repeat). The columns and the index are added in
place, without a table rebuild.

Revision ID: 0004_characters
Revises: 0003_faceless_studio
Create Date: 2026-12-02 14:49:54.711418

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0004_characters'
down_revision: Union[str, Sequence[str], None] = '0003_faceless_studio'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('character_story',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('format', sa.String(length=20), nullable=False),
    sa.Column('aspect', sa.String(length=10), nullable=False),
    sa.Column('target_seconds', sa.Integer(), nullable=False),
    sa.Column('cast_ids', sa.JSON(), nullable=True),
    sa.Column('plan', sa.JSON(), nullable=True),
    sa.Column('plan_version', sa.Integer(), nullable=False),
    sa.Column('messages', sa.JSON(), nullable=True),
    sa.Column('narrator', sa.JSON(), nullable=True),
    sa.Column('music', sa.JSON(), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('output', sa.JSON(), nullable=True),
    sa.Column('busy_until', sa.DateTime(), nullable=True),
    sa.Column('turns_used', sa.Integer(), nullable=False),
    sa.Column('usd_spent', sa.Float(), nullable=False),
    sa.Column('is_archived', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], name=op.f('fk_character_story_user_id_user')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_character_story')),
    sqlite_autoincrement=True
    )
    with op.batch_alter_table('character_story', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_character_story_id'), ['id'], unique=False)
        batch_op.create_index(batch_op.f('ix_character_story_updated_at'), ['updated_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_character_story_user_id'), ['user_id'], unique=False)

    op.create_table('character_job',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('character_id', sa.Integer(), nullable=True),
    sa.Column('look_id', sa.Integer(), nullable=True),
    sa.Column('story_id', sa.Integer(), nullable=True),
    sa.Column('shot_id', sa.String(length=20), nullable=True),
    sa.Column('prompt', sa.Text(), nullable=True),
    sa.Column('final_prompt', sa.Text(), nullable=True),
    sa.Column('inputs', sa.JSON(), nullable=True),
    sa.Column('endpoint', sa.String(length=160), nullable=True),
    sa.Column('arguments', sa.JSON(), nullable=True),
    sa.Column('request_id', sa.String(length=160), nullable=True),
    sa.Column('quote', sa.JSON(), nullable=True),
    sa.Column('estimated_usd', sa.Float(), nullable=False),
    sa.Column('usd_spent', sa.Float(), nullable=False),
    sa.Column('result', sa.JSON(), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('idempotency_key', sa.String(length=80), nullable=True),
    sa.Column('checked_at', sa.DateTime(), nullable=True),
    sa.Column('submitted_at', sa.DateTime(), nullable=True),
    sa.Column('completed_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['character_id'], ['faceless_character.id'], name=op.f('fk_character_job_character_id_faceless_character'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['story_id'], ['character_story.id'], name=op.f('fk_character_job_story_id_character_story'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], name=op.f('fk_character_job_user_id_user')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_character_job')),
    sa.UniqueConstraint('user_id', 'idempotency_key', name='uq_character_job_idem'),
    sqlite_autoincrement=True
    )
    with op.batch_alter_table('character_job', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_character_job_character_id'), ['character_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_character_job_created_at'), ['created_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_character_job_id'), ['id'], unique=False)
        batch_op.create_index(batch_op.f('ix_character_job_status'), ['status'], unique=False)
        batch_op.create_index(batch_op.f('ix_character_job_story_id'), ['story_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_character_job_user_id'), ['user_id'], unique=False)

    op.create_table('character_look',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('character_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=80), nullable=False),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('change', sa.Text(), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('image', sa.JSON(), nullable=True),
    sa.Column('job_id', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['character_id'], ['faceless_character.id'], name=op.f('fk_character_look_character_id_faceless_character'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], name=op.f('fk_character_look_user_id_user')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_character_look')),
    sqlite_autoincrement=True
    )
    with op.batch_alter_table('character_look', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_character_look_character_id'), ['character_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_character_look_id'), ['id'], unique=False)
        batch_op.create_index(batch_op.f('ix_character_look_user_id'), ['user_id'], unique=False)

    with op.batch_alter_table('faceless_character', schema=None) as batch_op:
        batch_op.add_column(sa.Column('handle', sa.String(length=40), nullable=True))
        batch_op.add_column(sa.Column('art_style', sa.String(length=40), nullable=True))
        batch_op.add_column(sa.Column('voice_provider', sa.String(length=20), nullable=True))
        batch_op.add_column(sa.Column('voice_language', sa.String(length=20), nullable=True))
        batch_op.add_column(sa.Column('primary_look_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('element', sa.String(length=20), nullable=True))
        batch_op.create_index('uq_faceless_character_user_handle', ['user_id', 'handle'], unique=True)



def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('faceless_character', schema=None) as batch_op:
        batch_op.drop_index('uq_faceless_character_user_handle')
        batch_op.drop_column('element')
        batch_op.drop_column('primary_look_id')
        batch_op.drop_column('voice_language')
        batch_op.drop_column('voice_provider')
        batch_op.drop_column('art_style')
        batch_op.drop_column('handle')

    with op.batch_alter_table('character_look', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_character_look_user_id'))
        batch_op.drop_index(batch_op.f('ix_character_look_id'))
        batch_op.drop_index(batch_op.f('ix_character_look_character_id'))

    op.drop_table('character_look')
    with op.batch_alter_table('character_job', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_character_job_user_id'))
        batch_op.drop_index(batch_op.f('ix_character_job_story_id'))
        batch_op.drop_index(batch_op.f('ix_character_job_status'))
        batch_op.drop_index(batch_op.f('ix_character_job_id'))
        batch_op.drop_index(batch_op.f('ix_character_job_created_at'))
        batch_op.drop_index(batch_op.f('ix_character_job_character_id'))

    op.drop_table('character_job')
    with op.batch_alter_table('character_story', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_character_story_user_id'))
        batch_op.drop_index(batch_op.f('ix_character_story_updated_at'))
        batch_op.drop_index(batch_op.f('ix_character_story_id'))

    op.drop_table('character_story')
