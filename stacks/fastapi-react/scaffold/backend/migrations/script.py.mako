# @trace scaffold
# MasterBA が生成しました。変更しないでください。
% for name in config.attributes.get("data_loss", []):
# @data-loss ${name}
% endfor
import sqlalchemy as sa
from alembic import op
${imports if imports else ""}

revision = ${repr(up_revision)}
down_revision = ${repr(down_revision)}
branch_labels = None
depends_on = None


def upgrade() -> None:
    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    ${downgrades if downgrades else "pass"}
