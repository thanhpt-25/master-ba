"""What a failed browser test saw reaches the agents (spec 47 section 6.6)."""

from pathlib import Path

from impl.test_docker_sandbox import FakeEngine
from masterba.impl.causes import group_causes
from masterba.impl.docker_sandbox import DockerSandbox
from masterba.impl.recorded import as_data, from_data
from masterba.impl.sandbox import Limits, SandboxResult, SandboxStep, page_snapshot, parse_junit
from masterba.impl.stack import STACKS_DIR, load_profile

# The shape Playwright 1.6x writes: the message is one line, the facts are in the body.
TIMEOUT = """<testsuites><testsuite name="a.e2e.ts">
<testcase name="TC-ST-0002 registers" classname="a.e2e.ts" time="30.0">
<system-out><![CDATA[
[[ATTACHMENT|../../test-results/a-TC-ST-0002/error-context.md]]
]]></system-out>
<error message="Test timeout of 30000ms exceeded." type="Error"><![CDATA[  a.e2e.ts:59:5

    Test timeout of 30000ms exceeded.

    Error: locator.inputValue: Test timeout of 30000ms exceeded.
    Call log:
      - waiting for getByLabel('従業員番号', { exact: true })
        - locator resolved to <input/>

      57 | const page = 1;
    > 59 | const no = await page.getByLabel('従業員番号', { exact: true }).inputValue();
         |                                                                ^
        at register (/workspace/e2e/tests/a.e2e.ts:59:64)
        at /workspace/node_modules/x/index.js:1:1
]]></error></testcase>
<testcase name="TC-ST-0028 lists" classname="a.e2e.ts" time="5.0">
<failure message="expect(locator).toBeVisible() failed" type="expect.toBeVisible"><![CDATA[
    Error: expect(locator).toBeVisible() failed

    Locator: getByRole('region', { name: '従業員基本情報' })
    Expected: visible
    Error: element(s) not found
]]></failure></testcase>
<testcase name="TC-ST-0040 imports" classname="a.e2e.ts" time="5.0">
<failure message="expect(locator).toBeVisible() failed" type="expect.toBeVisible"><![CDATA[
    Locator: getByText('エラー0件')
    Expected: visible
]]></failure></testcase>
</testsuite></testsuites>"""
CONTEXT = """# Test info

# Page snapshot

```yaml
- heading "従業員登録"
- alert: 権限がありません
```
"""


def test_the_body_of_a_failure_says_what_the_test_waited_for() -> None:
    timeout, hidden, _ = parse_junit(TIMEOUT)
    assert timeout.message == "Test timeout of 30000ms exceeded."
    assert timeout.detail.splitlines() == [
        "Error: locator.inputValue: Test timeout of 30000ms exceeded.",
        "- waiting for getByLabel('従業員番号', { exact: true })",
        "> 59 | const no = await page.getByLabel('従業員番号', { exact: true }).inputValue();",
        "at register (/workspace/e2e/tests/a.e2e.ts:59:64)",
    ]
    assert timeout.reason.endswith("waiting for getByLabel('従業員番号', { exact: true })")
    assert "Error: element(s) not found" in hidden.detail


def test_two_elements_that_do_not_show_are_two_causes() -> None:
    cases = parse_junit(TIMEOUT)
    found = group_causes({c.tc_ids[0]: c.reason for c in cases})
    assert len(found) == 3


def test_the_page_of_a_failed_browser_test_is_read(tmp_path: Path) -> None:
    (tmp_path / "e2e").mkdir()
    (tmp_path / "e2e" / "a.ts").write_text("x")
    files = {
        "e2e/reports/junit/st.xml": TIMEOUT,
        "e2e/test-results/a-TC-ST-0002/error-context.md": CONTEXT,
    }
    profile = load_profile(STACKS_DIR, "nestjs-react")
    sandbox = DockerSandbox(profile, "image", engine=FakeEngine(files=files))
    result = sandbox.run(tmp_path, SandboxStep.TEST_ST, Limits())
    assert result.cases[0].page == '- heading "従業員登録"\n- alert: 権限がありません'
    assert result.cases[1].page == ""
    again = from_data(as_data(result))
    assert again.cases == result.cases


def test_a_context_file_without_a_snapshot_gives_no_page() -> None:
    assert page_snapshot("# Test info\n") == ""


def test_an_older_record_is_still_read() -> None:
    data = as_data(SandboxResult(SandboxStep.TEST_ST, 1, tuple(parse_junit(TIMEOUT))))
    for case in data["cases"]:
        for name in ("detail", "page", "attachments"):
            del case[name]
    assert from_data(data).cases[0].detail == ""
