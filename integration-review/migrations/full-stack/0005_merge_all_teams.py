"""Merge existing migration heads; no schema changes."""
revision = "0005_merge_all_teams"
down_revision = ("0004_merge_mobility_twin", "0004_traffic_signal_state")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
