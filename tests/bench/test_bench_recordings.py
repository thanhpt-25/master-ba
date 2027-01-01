"""Every committed recording replays with no model call (spec 17 section 6)."""

from pathlib import Path

import pytest

from masterba.bench import replay_recording

BENCHMARKS = Path(__file__).parents[2] / "benchmarks"
RECORDINGS = sorted(
    p for p in (BENCHMARKS / "recordings").glob("*") if (p / "record.json").is_file()
)


@pytest.mark.parametrize("recording", RECORDINGS, ids=[p.name for p in RECORDINGS])
def test_a_committed_recording_replays(recording: Path, tmp_path: Path) -> None:
    result = replay_recording(recording, BENCHMARKS / "cases", work=tmp_path)
    assert result.ok, result.as_dict()


def test_there_is_a_recording_or_the_replay_is_skipped() -> None:
    if not RECORDINGS:
        pytest.skip("no recording yet: the baseline run of spec 17 records one per case")
    assert all((p / "transcripts").is_dir() for p in RECORDINGS)
