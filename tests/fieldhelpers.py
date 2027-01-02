"""Template fields of spec 59 for the tests: the set and its fields."""

from masterba.models import TemplateField

SET = "acme"

FIELDS = (
    TemplateField(key="owner_team", label="担当チーム", hint="the team that owns the screen"),
    TemplateField(key="priority", label="優先度", value_type="choice", choices=["高", "中", "低"]),
    TemplateField(key="release_on", label="リリース予定日", value_type="date", required=False),
)
