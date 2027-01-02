"""A work tree with the demo chain and a company set that has template fields (spec 59)."""

import shutil
from pathlib import Path

import pytest

from fieldhelpers import FIELDS, SET
from masterba.library import clone
from masterba.library.fields import add_field
from masterba.models.enums import DocType
from masterba.trace_store import ProjectStore, get_config, set_config
from masterba.trace_store.git import commit_paths

REPO = Path(__file__).parents[2]


@pytest.fixture
def work(chain: ProjectStore) -> Path:
    """The chain's work tree with the bundled templates and set `acme` (a clone of sample-sier)."""
    root = chain.root.parent
    shutil.copytree(REPO / "templates", root / "templates")
    commit_paths(root, [root / "templates"], "templates")
    clone(root, "sample-sier", SET)
    return root


@pytest.fixture
def with_fields(work: Path, chain: ProjectStore) -> Path:
    """`acme` has three Basic Design template fields and the project renders with `acme`."""
    for field in FIELDS:
        add_field(work, SET, DocType.BASIC_DESIGN, field)
    set_config(chain, get_config(chain).model_copy(update={"company_id": SET}))
    return work
