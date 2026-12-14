"""Copy into backend/tests/contract/ in the authorized class checkout."""
from pathlib import Path

from alembic.script import ScriptDirectory


def test_deploy_has_exactly_one_migration_head():
    backend = Path(__file__).resolve().parents[2]
    heads = ScriptDirectory(str(backend / "alembic")).get_heads()
    assert len(heads) == 1, f"alembic upgrade head needs one head; found {heads}"
