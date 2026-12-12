"""`masterba sandbox ...`: list stacks, check Docker, build a stack's image (spec 44 section 6)."""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from masterba.impl.docker_sandbox import (
    DockerEngine,
    Engine,
    SandboxUnavailableError,
    ensure_image,
    image_tag,
)
from masterba.impl.stack import STACKS_DIR, list_profiles, load_profile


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
