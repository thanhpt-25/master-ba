"""`masterba sandbox ...`: list stacks, check Docker, build a stack's image (spec 44 section 6)."""

import argparse
import json
import signal
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from masterba.impl.budget import cancel_stop, request_stop
from masterba.impl.docker_sandbox import (
    DockerEngine,
    DockerSandbox,
    Engine,
    SandboxUnavailableError,
    ensure_image,
    image_tag,
)
from masterba.impl.preflight import ModelsUnreachableError, check_models
from masterba.impl.stack import STACKS_DIR, list_profiles, load_profile
from masterba.impl.stops import ADVICE
from masterba.impl.tiers import ModelPicker
from masterba.llm import LLM
from masterba.llm.replay import ReplayLLM, ReplayStop, read_record
from masterba.models import StackChoice
from masterba.models.enums import TeamRunStatus
from masterba.pipeline.impl import (
    NothingToRerunError,
    impl_summary,
    propagator,
    run_impl_autonomously,
    stack_of,
)
from masterba.pipeline.impl_check import check_code
from masterba.pipeline.impl_estimate import estimate_run
from masterba.pipeline.stage import Resume
from masterba.trace_store import ProjectStore


def add_sandbox_parsers(commands: Any) -> None:
    sandbox = commands.add_parser("sandbox", help="the Docker sandbox of the Implementation phase")
    subs = sandbox.add_subparsers(dest="sandbox_command", required=True)
    subs.add_parser("stacks", help="list the stack profiles")
    subs.add_parser("check", help="check that Docker can be reached")
    build = subs.add_parser("build", help="build a stack's sandbox image")
    build.add_argument("profile", help="stack profile id, e.g. nestjs-react")
    build.add_argument("--rebuild", action="store_true", help="build even if the image exists")


def _emit(data: object) -> None:
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def dispatch_sandbox(
    args: argparse.Namespace, stacks_dir: Path = STACKS_DIR, engine: Engine | None = None
) -> int:
    command: str = args.sandbox_command
    if command == "stacks":
        _emit(
            [
                {"id": p.id, "title": p.title, "image": image_tag(stacks_dir / p.id)}
                for p in list_profiles(stacks_dir)
            ]
        )
        return 0
    try:
        docker = engine or DockerEngine()
        docker.ping()
        if command == "check":
            _emit({"docker": "ok"})
            return 0
        load_profile(stacks_dir, args.profile)
        tag = ensure_image(docker, stacks_dir / args.profile, rebuild=args.rebuild)
    except SandboxUnavailableError as error:
        sys.stderr.write(f"error: {error}\n")
        return 1
    _emit({"profile": args.profile, "image": tag})
    return 0


def _option(value: str) -> tuple[str, str]:
    key, sep, choice = value.partition("=")
    if not sep or not key or not choice:
        raise argparse.ArgumentTypeError(f"{value!r} is not KEY=VALUE")
    return key, choice


def add_impl_parser(stages: Any, project_id: Callable[[str], str]) -> None:
    impl = stages.add_parser(
        "impl", help="approved design + tests -> code, by a TDD agent team in the sandbox"
    )
    impl.add_argument("--project", type=project_id, required=True)
    impl.add_argument(
        "--stack", default=None, help="stack profile id (first run), e.g. nestjs-react"
    )
    impl.add_argument(
        "--option",
        type=_option,
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="stack option, e.g. frontend=none",
    )
    impl.add_argument(
        "--resume", default=None, metavar="RUN-####", help="continue an escalated run"
    )
    impl.add_argument(
        "--reopen-system",
        action="store_true",
        help="with --resume: reopen the system step of a run that ended done or escalated "
        "(runs IT, ST, the review and the access sweep again)",
    )
    impl.add_argument(
        "--resume-from-dr",
        default=None,
        metavar="DR-####",
        help="apply a propagated Decision Record: re-run only the slices it affects",
    )
    impl.add_argument(
        "--replay",
        default=None,
        type=Path,
        metavar="DIR",
        help="with --resume, on a copy: answer every model call from the transcripts of a "
        "later copy of the run, in DIR; no model is called (spec 53)",
    )


def add_stop_parser(stages: Any, project_id: Callable[[str], str]) -> None:
    stop = stages.add_parser(
        "stop",
        help="ask the running implementation run to stop at its next safe point (spec 55)",
    )
    stop.add_argument("--project", type=project_id, required=True)
    stop.add_argument("--cancel", action="store_true", help="withdraw the request")


def stop_cli(args: argparse.Namespace, store: ProjectStore) -> int:
    """`masterba run stop`: the run stops before its next slice or system fix (spec 55 s. 5)."""
    if args.cancel:
        had = cancel_stop(store)
        _emit({"project": store.project_id, "stop": "cancelled" if had else "none"})
        return 0
    request_stop(store)
    _emit({"project": store.project_id, "stop": "requested"})
    return 0


def add_impl_estimate_parser(commands: Any, project_id: Callable[[str], str]) -> None:
    estimate = commands.add_parser(
        "impl-estimate",
        help="estimate the tokens of an implementation run from its test cases and the "
        "finished runs of the work tree; no model call (spec 57)",
    )
    estimate.add_argument("--project", type=project_id, required=True)


def impl_estimate_cli(store: ProjectStore) -> int:
    """`masterba impl-estimate`: 0 with an estimate, 3 when the work tree has no measure."""
    result = estimate_run(store)
    if result is None:
        _emit(
            {
                "project": store.project_id,
                "status": "no_measures",
                "reason": "no finished implementation run with call totals in the work tree",
            }
        )
        return 3
    _emit(result)
    return 0


def add_impl_check_parser(commands: Any, project_id: Callable[[str], str]) -> None:
    check = commands.add_parser(
        "impl-check",
        help="run type check, lint, tests and code gates on the generated code as it is; "
        "no model call, nothing is written to the project",
    )
    check.add_argument("--project", type=project_id, required=True)


def impl_check_cli(
    store: ProjectStore, stacks_dir: Path = STACKS_DIR, engine: Engine | None = None
) -> int:
    """`masterba impl-check` (spec 47 section 3): 0 when every level passes, else 3."""
    profile = load_profile(stacks_dir, stack_of(store))
    try:
        docker = engine or DockerEngine()
        docker.ping()
        tag = ensure_image(docker, stacks_dir / profile.id)
        report = check_code(store, DockerSandbox(profile, tag, docker), stacks_dir=stacks_dir)
    except SandboxUnavailableError as error:
        sys.stderr.write(f"masterba: error: {error}\n")
        return 1
    _emit(report.to_json())
    return 0 if report.passed else 3


@contextmanager
def _stop_is_interrupt() -> Iterator[None]:
    """SIGTERM ends a run like Ctrl-C, so a green slice is kept (spec 47 section 5.6)."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def interrupt(_signum: int, _frame: object) -> None:
        raise KeyboardInterrupt

    before = signal.signal(signal.SIGTERM, interrupt)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, before)


def run_impl_cli(
    args: argparse.Namespace,
    store: ProjectStore,
    llm_factory: Callable[[str], LLM],
    stacks_dir: Path = STACKS_DIR,
    engine: Engine | None = None,
    templates_root: Path | None = None,
) -> int:
    """`masterba run impl`: build the stack's image if needed, then run the team."""
    choice = StackChoice(profile=args.stack, options=dict(args.option)) if args.stack else None
    if args.reopen_system and not args.resume:
        raise ValueError("--reopen-system needs --resume RUN-####")
    if choice is None and args.option:
        raise ValueError("--option needs --stack")
    replay = _replay(args, store)
    if replay is not None:
        llm_factory = replay.factory  # one record answers every model of the run
    profile_id = choice.profile if choice else stack_of(store)
    profile = load_profile(stacks_dir, profile_id)
    try:
        docker = engine or DockerEngine()
        docker.ping()
        tag = ensure_image(docker, stacks_dir / profile.id)
    except SandboxUnavailableError as error:
        sys.stderr.write(f"masterba: error: {error}\n")
        return 1
    try:
        picker = ModelPicker(llm_factory)
        propagate = (
            propagator(store, templates_root, picker)
            if templates_root is not None
            else (lambda _dr: False)
        )
        resume = Resume(args.resume, reopen_system=args.reopen_system) if args.resume else None
        with _stop_is_interrupt():
            result = run_impl_autonomously(
                store,
                picker,
                DockerSandbox(profile, tag, docker),
                propagate,
                stack=choice,
                stacks_dir=stacks_dir,
                resume=resume,
                templates_root=templates_root,
                from_dr=args.resume_from_dr,
                before_open=lambda: check_models(picker),
            )
    except ReplayStop as stop:
        assert replay is not None
        return _replay_done(replay, store, args.resume, str(stop))
    except NothingToRerunError as error:
        _emit({"stage": "CODE", "status": "nothing_to_rerun", "reason": str(error)})
        return 0
    except ModelsUnreachableError as error:
        sys.stderr.write(f"masterba: error: {error}\n")
        _emit(
            {
                "stage": "CODE",
                "status": "not_started",
                "stop_reason": "unreachable",
                "models": error.models,
                "advice": ADVICE["unreachable"],
            }
        )
        return 1
    _emit(impl_summary(result))
    if replay is not None:
        return _replay_done(replay, store, args.resume, "")
    return 3 if result.status is TeamRunStatus.ESCALATED else 0


def _replay(args: argparse.Namespace, store: ProjectStore) -> ReplayLLM | None:
    """The record that answers a replayed resume (spec 53), or None for a paid run."""
    source: Path | None = getattr(args, "replay", None)
    if source is None:
        return None
    if not args.resume:
        raise ValueError("--replay needs --resume RUN-####")
    own = store.path / "runs" / args.resume / "transcripts"
    if not source.is_dir():
        raise ValueError(f"--replay: {source} is not a folder of transcripts")
    if own.is_dir() and source.resolve() == own.resolve():
        raise ValueError("--replay: DIR is the run's own transcripts, which the replay writes")
    numbers = [int(p.name.split("-", 1)[0]) for p in own.glob("[0-9]*-round-*.txt")]
    after = max(numbers, default=0)
    return ReplayLLM(read_record(source, after=after), source=str(source))


def _replay_done(replay: ReplayLLM, store: ProjectStore, run_id: str, stop: str) -> int:
    """Write and print what the replay found; 3 when the run went another way (spec 53)."""
    path = replay.write_report(store.path / "runs" / run_id)
    report = replay.report()
    summary = {k: v for k, v in report.items() if k != "calls"}
    out: dict[str, Any] = {"stage": "CODE", "replay": summary, "report": str(path)}
    if stop:
        out["stop"] = stop
    _emit(out)
    return 3 if report["ended"] == "diverged" else 0
