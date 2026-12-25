"""Corrected end-to-end tests leave the passing ones alone (spec 47 section 6.7)."""

from masterba.impl.e2e_blocks import blocks_of, keep_tests, weakened

OLD = """import { test, expect } from '../support/base';

test.describe('staff', () => {
  test('TC-ST-0001 lists', async ({ page }) => {
    await expect(page.getByRole('table')).toBeVisible();
  });

  test('TC-ST-0002 edits', async ({ page }) => {
    if (page) {
      await expect(page.getByText('a')).toBeVisible();
    }
  });
});
test('TC-ST-0003 one line', async () => { expect(1).toBe(1); });
"""
PASSING = OLD.split("test('TC-ST-0001")[1].split("  test('TC-ST-0002")[0]


def test_each_test_is_found_with_its_ids() -> None:
    found = blocks_of(OLD)
    assert sorted(found) == [("TC-ST-0001",), ("TC-ST-0002",), ("TC-ST-0003",)]
    start, end = found[("TC-ST-0002",)]
    assert OLD[start:end].endswith("    }\n  });")


def test_the_test_of_a_passing_case_is_put_back() -> None:
    new = OLD.replace("getByRole('table')", "locator('body')").replace("'a'", "'b'")
    text, kept = keep_tests(OLD, new, {"TC-ST-0001"})
    assert kept == ["TC-ST-0001"]
    assert "getByRole('table')" in text and "getByText('b')" in text


def test_a_test_with_an_unclear_end_is_left_as_written() -> None:
    broken = "test('TC-ST-0001 a', async () => {\n  x\ntest('TC-ST-0002 b', async () => {\n});\n"
    assert list(blocks_of(broken)) == [("TC-ST-0002",)]


def test_a_test_is_not_switched_off_and_keeps_a_check() -> None:
    assert weakened("a.e2e.ts", OLD, OLD) == []
    off = OLD.replace("  test('TC-ST-0002", "  test.fixme('TC-ST-0002")
    assert "do not switch a test off" in weakened("a.e2e.ts", OLD, off)[0]
    empty = OLD.replace("await expect(page.getByText('a')).toBeVisible()", "await page.title()")
    assert "TC-ST-0002 checks nothing" in weakened("a.e2e.ts", OLD, empty)[0]
