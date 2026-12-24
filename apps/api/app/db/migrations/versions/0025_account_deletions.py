"""Add account_deletions and deleted_account_summaries, and let the outbox run a deletion's work.

An account its owner deletes waits 14 days in account_deletions, then is erased; what is kept of
it is one anonymous deleted_account_summaries row.

Revision ID: 0025_account_deletions
Revises: 0024_mobile_devices
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.db.tables.touch import drop_touch_trigger, touch_trigger

revision: str = "0025_account_deletions"
down_revision: str | Sequence[str] | None = "0024_mobile_devices"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_EFFECTS = (
    "'inbox_desk_provision', 'paid_person_sync', 'provider_account_revoke',"
    " 'subscription_welcome_email', 'subscription_workflow_sync', 'support_emails'"
)


def _replace_effect_check(effects: str) -> None:
    # Replaced at once by one naming the new set: no row ever sits unguarded.
    op.execute(
        "-- squawk-ignore ban-drop-constraint\n"
        "ALTER TABLE outbox DROP CONSTRAINT outbox_effect_check"
    )
    op.create_check_constraint(op.f("outbox_effect_check"), "outbox", f"effect IN ({effects})")


def upgrade() -> None:
    op.create_table('account_deletions',
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('requested_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('erase_after', sa.DateTime(timezone=True), nullable=False),
    sa.Column('surface', sa.Text(), nullable=False),
    sa.Column('plan', sa.Text(), nullable=False, comment='The plan when the account asked, which asking then ends'),
    sa.Column('ended_subscription', sa.Boolean(), nullable=False, comment='Whether asking ends a subscription GAIA can cancel'),
    sa.Column('connected_apps', postgresql.ARRAY(sa.Text()), server_default='{}', nullable=False, comment='The apps connected when the account asked, which asking then disconnects'),
    sa.Column('attempts', sa.Integer(), server_default='0', nullable=False, comment='Erase runs started; above 0 the account can no longer be restored'),
    sa.Column('run_after', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False, comment="When a run may next claim the account: a claim's lease, or the wait after a failure"),
    sa.Column('last_error', sa.Text(), nullable=True, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("plan IN ('free', 'pro')", name=op.f('account_deletions_plan_check')),
    sa.CheckConstraint("surface IN ('phone', 'web')", name=op.f('account_deletions_surface_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('account_deletions_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', name=op.f('account_deletions_pkey')),
    comment='An account its owner asked to delete: locked now, erased once erase_after passes. Restoring deletes the row.'
    )
    op.create_index('ix_account_deletions_erase_after', 'account_deletions', ['erase_after'], unique=False)
    op.create_table('deleted_account_summaries',
    sa.Column('id', sa.Text(), nullable=False, comment='Random: it holds no time and points at nothing'),
    sa.Column('joined_month', sa.Date(), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('left_month', sa.Date(), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('plan', sa.Text(), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('ever_paid', sa.Boolean(), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('months_subscribed', sa.Text(), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('total_paid_range', sa.Text(), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('region', sa.Text(), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('profession', sa.Text(), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('heard_from', sa.Text(), nullable=True, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('needs', postgresql.ARRAY(sa.Text()), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('onboarding_completed', sa.Boolean(), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('first_used_feature', sa.Text(), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('messages_range', sa.Text(), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('active_days_range', sa.Text(), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('workflows_range', sa.Text(), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('reminders_range', sa.Text(), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('briefs_range', sa.Text(), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('surfaces', postgresql.ARRAY(sa.Text()), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('connected_apps', postgresql.ARRAY(sa.Text()), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('features_used', postgresql.ARRAY(sa.Text()), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('usage_trend', sa.Text(), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('hit_limit', sa.Boolean(), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('contacted_support', sa.Boolean(), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('ai_cost_range', sa.Text(), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.CheckConstraint("active_days_range IN ('0', '1-10', '1000+', '101-1000', '11-100')", name=op.f('deleted_account_summaries_active_days_range_check')),
    sa.CheckConstraint("ai_cost_range IN ('0', '0-1', '1-10', '10-50', '50+')", name=op.f('deleted_account_summaries_ai_cost_range_check')),
    sa.CheckConstraint("briefs_range IN ('0', '1-10', '1000+', '101-1000', '11-100')", name=op.f('deleted_account_summaries_briefs_range_check')),
    sa.CheckConstraint("features_used <@ ARRAY['briefs', 'chat', 'files', 'links', 'none', 'notes', 'reminders', 'todos', 'workflows']::text[]", name=op.f('deleted_account_summaries_features_used_check')),
    sa.CheckConstraint("first_used_feature IN ('briefs', 'chat', 'files', 'links', 'none', 'notes', 'reminders', 'todos', 'workflows')", name=op.f('deleted_account_summaries_first_used_feature_check')),
    sa.CheckConstraint("heard_from IN ('ai_assistant', 'discord', 'friend', 'github', 'google', 'hacker_news', 'instagram', 'linkedin', 'newsletter', 'podcast', 'product_hunt', 'reddit', 'somewhere_else', 'tiktok', 'twitter', 'youtube')", name=op.f('deleted_account_summaries_heard_from_check')),
    sa.CheckConstraint("id <> ''", name=op.f('deleted_account_summaries_id_nonblank_check')),
    sa.CheckConstraint("messages_range IN ('0', '1-10', '1000+', '101-1000', '11-100')", name=op.f('deleted_account_summaries_messages_range_check')),
    sa.CheckConstraint("months_subscribed IN ('0', '1', '12+', '2-3', '4-6', '7-12')", name=op.f('deleted_account_summaries_months_subscribed_check')),
    sa.CheckConstraint("needs <@ ARRAY['calendar', 'creative_deadlines', 'creative_revisions', 'engineering_notifications', 'engineering_prs', 'executive_decisions', 'executive_reports', 'finance_numbers', 'finance_reports', 'founder_competitors', 'founder_team_updates', 'grunt_work', 'inbox', 'marketing_content', 'marketing_reports', 'mornings', 'product_feedback', 'product_specs', 'reminders', 'sales_call_research', 'sales_leads', 'student_assignments', 'student_exams', 'tools']::text[]", name=op.f('deleted_account_summaries_needs_check')),
    sa.CheckConstraint("plan IN ('free', 'pro')", name=op.f('deleted_account_summaries_plan_check')),
    sa.CheckConstraint("profession IN ('creative', 'engineering', 'executive', 'finance', 'founder', 'marketing', 'other', 'product', 'sales', 'student', 'unanswered')", name=op.f('deleted_account_summaries_profession_check')),
    sa.CheckConstraint("region IN ('africa', 'america', 'antarctica', 'arctic', 'asia', 'atlantic', 'australia', 'europe', 'indian', 'other', 'pacific')", name=op.f('deleted_account_summaries_region_check')),
    sa.CheckConstraint("reminders_range IN ('0', '1-10', '1000+', '101-1000', '11-100')", name=op.f('deleted_account_summaries_reminders_range_check')),
    sa.CheckConstraint("surfaces <@ ARRAY['background', 'desktop', 'discord', 'imessage', 'mcp', 'mobile', 'slack', 'telegram', 'voice', 'web', 'whatsapp', 'workflow_system']::text[]", name=op.f('deleted_account_summaries_surfaces_check')),
    sa.CheckConstraint("total_paid_range IN ('0', '1-25', '101-300', '26-100', '300+', 'other_currency')", name=op.f('deleted_account_summaries_total_paid_range_check')),
    sa.CheckConstraint("usage_trend IN ('declining', 'growing', 'quiet', 'steady')", name=op.f('deleted_account_summaries_usage_trend_check')),
    sa.CheckConstraint("workflows_range IN ('0', '1-10', '1000+', '101-1000', '11-100')", name=op.f('deleted_account_summaries_workflows_range_check')),
    sa.CheckConstraint('extract(day FROM joined_month) = 1', name=op.f('deleted_account_summaries_joined_month_first_day_check')),
    sa.CheckConstraint('extract(day FROM left_month) = 1', name=op.f('deleted_account_summaries_left_month_first_day_check')),
    sa.PrimaryKeyConstraint('id', name=op.f('deleted_account_summaries_pkey')),
    comment='What is kept of an erased account: months, ranges and closed sets. No column may name or join to a person.'
    )
    op.execute(touch_trigger("account_deletions"))
    _replace_effect_check(f"'account_deletion', {_EFFECTS}")


def downgrade() -> None:
    op.execute("DELETE FROM outbox WHERE effect = 'account_deletion'")
    _replace_effect_check(_EFFECTS)
    op.drop_table("deleted_account_summaries")
    op.execute(drop_touch_trigger("account_deletions"))
    op.drop_table("account_deletions")
