from masterba.impl.agents import FileChanges


def test_files_written_as_json_text_are_read() -> None:
    text = '[{"path": "backend/test/a.spec.ts", "content": "it(1);"}]'
    changes = FileChanges.model_validate({"files": text, "delete": '["old.ts"]', "note": "x"})
    assert [f.path for f in changes.files] == ["backend/test/a.spec.ts"]
    assert changes.delete == ["old.ts"]


def test_files_that_are_not_json_text_still_fail() -> None:
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        FileChanges.model_validate({"files": "not json"})


def test_json_text_with_raw_line_breaks_in_a_file_is_read() -> None:
    text = '[{"path": "e2e/tests/a.e2e.ts", "content": "line 1\nline 2"}]'
    changes = FileChanges.model_validate({"files": text})
    assert changes.files[0].content == "line 1\nline 2"
