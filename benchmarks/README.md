# Quality benchmark

Spec: [specs/17-quality-benchmark.md](../specs/17-quality-benchmark.md).

- `cases/<case>/`: a fixed intake and its `case.json` (language, stages, project settings). All four intakes are synthetic; `large-ja/intake.md` is written by `scripts/make_large_intake.py`.
- `thresholds.json`: the pass level of `bench report` (lowest and average reviewer score, missing sections, chain done rate).
- `results/<batch>/`: batches of `bench run`, one folder per case and run with `record.json`, the documents as Markdown and the reviewer's `scores.json`.
- `recordings/<name>/`: run folders written with `--transcripts`; `tests/bench/test_recordings.py` replays each of them in CI with no model call.

```bash
# calls the models: tokens are spent
uv run masterba bench run --all --model MODEL --repeat 3 --out benchmarks/results/2027-01-05-MODEL --prices prices.json --transcripts
# fill in results/<batch>/<case>/run-<n>/scores.json (1 to 5 per criterion and document), then
uv run masterba bench report benchmarks/results/2027-01-05-MODEL --out benchmarks/results/2027-01-05-MODEL/report.md
uv run masterba bench report benchmarks/results/NEW --against benchmarks/results/OLD
# no model call
uv run masterba bench replay benchmarks/recordings/timesheet-ja
```

A chain of `timesheet-ja` used 421,345 tokens on 2026-11-03; `large-ja` is about four times its size.
