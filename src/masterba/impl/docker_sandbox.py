"""The real sandbox: one locked-down Docker container per step (spec 44 section 6).

MasterBA talks to the Docker Engine API over HTTP (a Unix socket, or the socket proxy of the
compose `sandbox` profile through `DOCKER_HOST=tcp://...`), never through a shell. Each step gets
a fresh container and a fresh volume: no network, read-only root file system, every capability
dropped, a non-root user, CPU/memory/PID/wall-clock limits, and only the workspace copied in.
Nothing of MasterBA (environment, keys, `.masterba/`, other projects) is ever visible inside.
"""

import dataclasses
import datetime as dt
import fnmatch
import hashlib
import io
import json
import os
import posixpath
import re
import secrets
import shlex
import tarfile
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

import httpx

from masterba.impl.code_gates import is_production
from masterba.impl.env_names import example_values, settings_read
from masterba.impl.sandbox import (
    CaseOutcome,
    JUnitError,
    Limits,
    Network,
    SandboxResult,
    SandboxStep,
    cut,
    page_snapshot,
    parse_junit,
    selected_command,
)
from masterba.impl.stack import StackProfile
from masterba.impl.test_accounts import (
    account_names,
    account_password,
    account_values,
    person_names,
    person_values,
)
from masterba.models.sandbox_clock import faketime_env

SANDBOX_UID = 1000
WORKSPACE = "/workspace"
LABEL = "masterba.sandbox"
MAX_WORKSPACE_BYTES = 50_000_000
MAX_RESULT_BYTES = 10_000_000
# The file Playwright writes for a failed test, and how many of them one run reads.
PAGE_FILE = "error-context.md"
MAX_PAGES = 60
# Never copied into the sandbox: dependencies come from the image, reports are produced inside.
SKIPPED_PARTS = frozenset(
    {"node_modules", "reports", "dist", ".vite-cache", ".git", "__pycache__", ".venv"}
)
# Folders of a stack that never go into its image build context.
BUILD_SKIPPED_PARTS = SKIPPED_PARTS | {"test-results", ".pytest_cache", ".mypy_cache"}
CA_FILE_ENV = "MASTERBA_SANDBOX_CA_FILE"
# The steps on an internal network: the database (IT, the migrations) and the started system (ST).
SYSTEM_STEPS = frozenset({SandboxStep.TEST_IT, SandboxStep.TEST_ST, SandboxStep.MIGRATION})
DATABASE_HOST = "db"
DB_WAIT_SECONDS = 60
APP_WAIT_SECONDS = 180
DOCKER_HOST_ENV = "DOCKER_HOST"


# One wait request lasts at most this long: the Docker socket proxy cuts a request at 600 s.
WAIT_TURN_SECONDS = 60.0


class SandboxUnavailableError(RuntimeError):
    """Docker cannot be reached, or the stack's image cannot be built."""


class Engine(Protocol):
    """The Docker Engine API calls the sandbox needs (a fake implements it in tests)."""

    def ping(self) -> None: ...
    def image_exists(self, tag: str) -> bool: ...
    def build_image(self, context: bytes, tag: str) -> None: ...
    def create_volume(self, name: str) -> None: ...
    def remove_volume(self, name: str) -> None: ...
    def create_container(self, name: str, config: Mapping[str, Any]) -> str: ...
    def put_archive(self, container: str, path: str, archive: bytes) -> None: ...
    def start(self, container: str) -> None: ...
    def wait(self, container: str, seconds: float) -> int | None: ...
    def kill(self, container: str) -> None: ...
    def logs(self, container: str) -> tuple[str, str]: ...
    def get_archive(self, container: str, path: str) -> bytes | None: ...
    def remove_container(self, container: str) -> None: ...
    def pull_image(self, reference: str) -> None: ...
    def create_network(self, name: str) -> None: ...
    def remove_network(self, name: str) -> None: ...


def demux(raw: bytes) -> tuple[str, str]:
    """Split Docker's multiplexed log stream (8-byte frame headers) into stdout and stderr."""
    out, err = bytearray(), bytearray()
    pos = 0
    while pos + 8 <= len(raw) and raw[pos] in (0, 1, 2) and raw[pos + 1 : pos + 4] == b"\0\0\0":
        stream = raw[pos]
        size = int.from_bytes(raw[pos + 4 : pos + 8], "big")
        chunk = raw[pos + 8 : pos + 8 + size]
        (err if stream == 2 else out).extend(chunk)
        pos += 8 + size
    if pos < len(raw):  # a TTY stream has no frames
        out.extend(raw[pos:])
    return out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


class DockerEngine:
    """Engine API client over httpx; `DOCKER_HOST` is `unix:///path` or `tcp://host:port`."""

    def __init__(self, host: str | None = None, timeout: float = 30.0) -> None:
        host = host or os.environ.get(DOCKER_HOST_ENV) or "unix:///var/run/docker.sock"
        if host.startswith("unix://"):
            transport = httpx.HTTPTransport(uds=host[len("unix://") :])
            self._client = httpx.Client(transport=transport, base_url="http://docker")
        elif host.startswith("tcp://"):
            self._client = httpx.Client(base_url="http://" + host[len("tcp://") :])
        else:
            raise SandboxUnavailableError(f"unsupported DOCKER_HOST {host!r}")
        self._timeout = timeout

    def _call(
        self,
        method: str,
        path: str,
        *,
        ok: tuple[int, ...] = (200, 201, 204),
        timeout: float | None = None,
        **kwargs: Any,
    ) -> httpx.Response:
        try:
            response = self._client.request(
                method, path, timeout=timeout or self._timeout, **kwargs
            )
        except httpx.TransportError as error:
            raise SandboxUnavailableError(f"Docker is not reachable: {error}") from error
        if response.status_code not in ok:
            raise SandboxUnavailableError(
                f"Docker {method} {path}: {response.status_code} {response.text[:300]}"
            )
        return response

    def ping(self) -> None:
        self._call("GET", "/_ping")

    def image_exists(self, tag: str) -> bool:
        return self._call("GET", f"/images/{tag}/json", ok=(200, 404)).status_code == 200

    def build_image(self, context: bytes, tag: str) -> None:
        response = self._call(
            "POST",
            "/build",
            params={"t": tag, "rm": "1", "forcerm": "1", "labels": json.dumps({LABEL: "image"})},
            content=context,
            headers={"Content-Type": "application/x-tar"},
            timeout=1800.0,
        )
        for line in response.text.splitlines():
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(event, dict) and event.get("error"):
                raise SandboxUnavailableError(f"image build failed: {event['error']}")

    def create_volume(self, name: str) -> None:
        self._call("POST", "/volumes/create", json={"Name": name, "Labels": {LABEL: "volume"}})

    def remove_volume(self, name: str) -> None:
        self._call("DELETE", f"/volumes/{name}", params={"force": "1"}, ok=(204, 404))

    def create_container(self, name: str, config: Mapping[str, Any]) -> str:
        response = self._call("POST", "/containers/create", params={"name": name}, json=config)
        return str(response.json()["Id"])

    def put_archive(self, container: str, path: str, archive: bytes) -> None:
        self._call(
            "PUT",
            f"/containers/{container}/archive",
            params={"path": path},
            content=archive,
            headers={"Content-Type": "application/x-tar"},
        )

    def start(self, container: str) -> None:
        self._call("POST", f"/containers/{container}/start", ok=(204, 304))

    def wait(self, container: str, seconds: float) -> int | None:
        """The exit code, or None after `seconds`. Asks in short turns: a proxy cuts a long one."""
        deadline = time.monotonic() + seconds
        while True:
            turn = min(WAIT_TURN_SECONDS, max(deadline - time.monotonic(), 0.001))
            try:
                response = self._call("POST", f"/containers/{container}/wait", timeout=turn)
            except SandboxUnavailableError as error:
                if not isinstance(error.__cause__, httpx.TimeoutException):
                    raise
                if time.monotonic() >= deadline:
                    return None
                continue
            return int(response.json().get("StatusCode", 1))

    def kill(self, container: str) -> None:
        self._call("POST", f"/containers/{container}/kill", ok=(204, 404, 409))

    def logs(self, container: str) -> tuple[str, str]:
        response = self._call(
            "GET", f"/containers/{container}/logs", params={"stdout": "1", "stderr": "1"}
        )
        return demux(response.content)

    def get_archive(self, container: str, path: str) -> bytes | None:
        response = self._call(
            "GET", f"/containers/{container}/archive", params={"path": path}, ok=(200, 404)
        )
        return response.content if response.status_code == 200 else None

    def remove_container(self, container: str) -> None:
        self._call(
            "DELETE", f"/containers/{container}", params={"force": "1", "v": "1"}, ok=(204, 404)
        )

    def pull_image(self, reference: str) -> None:
        name, _, tag = reference.rpartition(":") if ":" in reference else (reference, "", "latest")
        response = self._call(
            "POST", "/images/create", params={"fromImage": name, "tag": tag}, timeout=900.0
        )
        for line in response.text.splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(event, dict) and event.get("error"):
                raise SandboxUnavailableError(f"pulling {reference} failed: {event['error']}")

    def create_network(self, name: str) -> None:
        # Internal: no route out of the network, only the step and its database inside.
        self._call(
            "POST",
            "/networks/create",
            json={"Name": name, "Internal": True, "Labels": {LABEL: "network"}},
        )

    def remove_network(self, name: str) -> None:
        self._call("DELETE", f"/networks/{name}", ok=(204, 404))


def _skipped(relative: PurePosixPath, parts: frozenset[str]) -> bool:
    return any(part in parts for part in relative.parts)


def _files(root: Path, parts: frozenset[str]) -> Iterator[tuple[PurePosixPath, Path]]:
    for path in sorted(root.rglob("*")):
        relative = PurePosixPath(path.relative_to(root).as_posix())
        if _skipped(relative, parts) or path.is_symlink() or not path.is_file():
            continue
        yield relative, path


_SECRET_NAME = re.compile(r"\b([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*_(?:KEY|SECRET|TOKEN))\b")
_SECRET_FILES = (".ts", ".tsx", ".js", ".mjs", ".py", ".example", ".env", ".yml", ".yaml")
_SECRET_READ_LIMIT = 200_000
_SECRET_NAME_LIMIT = 40


def app_secret_names(workspace: Path) -> list[str]:
    """Names of the keys, secrets and tokens the generated app reads (spec 45 section 6).

    Found in `.env.example` and in the source, by their ending: `_KEY`, `_SECRET`, `_TOKEN`.
    """
    names: set[str] = set()
    for relative, path in _files(workspace, SKIPPED_PARTS):
        if relative.suffix not in _SECRET_FILES and ".env" not in relative.name:
            continue
        try:
            text = path.read_text(encoding="utf-8")[:_SECRET_READ_LIMIT]
        except (OSError, UnicodeDecodeError):
            continue
        names.update(_SECRET_NAME.findall(text))
    return sorted(names)[:_SECRET_NAME_LIMIT]


def app_values(workspace: Path, profile: StackProfile) -> dict[str, str]:
    """The values an IT or ST step gives to the settings of the application, by name.

    The same for the application and for the tests: both read this environment. `system_env`
    holds the fixed ones and wins.
    """
    files = [r.as_posix() for r, _ in _files(workspace, SKIPPED_PARTS)]
    # A key the app reads and the sandbox does not set gets a random test value.
    values = {name: secrets.token_hex(32) for name in app_secret_names(workspace)}
    # Spec 44 10.44: accounts of the roles that the application seeds from env keys.
    accounts = account_names(workspace, files)
    settings = settings_read(workspace, [p for p in files if is_production(profile, p)])
    people = person_names(accounts, [name for name, needed in settings.items() if needed])
    for more in (
        account_values(accounts),
        person_values(people),
        example_values(workspace, settings),  # spec 47 6.15: as the README starts it
    ):
        values = {**more, **values}
    return values


def unset_settings(workspace: Path, profile: StackProfile, text: str) -> list[str]:
    """The settings `text` names that the code reads without a default and no step gives."""
    files = [r.as_posix() for r, _ in _files(workspace, SKIPPED_PARTS)]
    settings = settings_read(workspace, [p for p in files if is_production(profile, p)])
    needed = {name for name, need in settings.items() if need} - set(app_values(workspace, profile))
    return sorted(needed & set(re.findall(r"[A-Z][A-Z0-9_]*", text)))


def workspace_archive(workspace: Path, uid: int = SANDBOX_UID) -> bytes:
    """A tar of the workspace owned by the sandbox user; symlinks and build output are left out."""
    buffer = io.BytesIO()
    total = 0
    folders: set[PurePosixPath] = set()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for relative, path in _files(workspace, SKIPPED_PARTS):
            # Folders first, owned by the sandbox user, so the steps may write inside them.
            for parent in reversed(relative.parents[:-1]):
                if parent not in folders:
                    folders.add(parent)
                    folder = tarfile.TarInfo(str(parent))
                    folder.type = tarfile.DIRTYPE
                    folder.mode = 0o755
                    folder.uid = folder.gid = uid
                    tar.addfile(folder)
            data = path.read_bytes()
            total += len(data)
            if total > MAX_WORKSPACE_BYTES:
                raise ValueError("the workspace is larger than the sandbox allows")
            info = tarfile.TarInfo(str(relative))
            info.size = len(data)
            info.mode = 0o644
            info.uid = info.gid = uid
            info.mtime = 0
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def stack_digest(stack_dir: Path) -> str:
    """A hash of the stack folder: the image tag changes whenever the profile or scaffold does."""
    digest = hashlib.sha256()
    for relative, path in _files(stack_dir, BUILD_SKIPPED_PARTS):
        if relative.parts[0] == "ca":
            continue
        digest.update(str(relative).encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()[:12]


def image_tag(stack_dir: Path) -> str:
    return f"masterba-sandbox-{stack_dir.name}:{stack_digest(stack_dir)}"


def build_context(stack_dir: Path, ca_file: Path | None = None) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for relative, path in _files(stack_dir, BUILD_SKIPPED_PARTS):
            if relative.parts[0] == "ca" and relative.suffix == ".pem":
                continue
            tar.add(path, arcname=str(relative))
        if ca_file is not None:
            tar.add(ca_file, arcname="ca/extra.pem")
    return buffer.getvalue()


def ensure_image(engine: Engine, stack_dir: Path, *, rebuild: bool = False) -> str:
    """Build the stack's sandbox image once (or again with `rebuild`); return its tag."""
    tag = image_tag(stack_dir)
    if rebuild or not engine.image_exists(tag):
        ca = os.environ.get(CA_FILE_ENV)
        engine.build_image(build_context(stack_dir, Path(ca) if ca else None), tag)
    return tag


@dataclass(frozen=True)
class _Collected:
    cases: list[CaseOutcome]
    coverage: dict[str, float]
    error: str | None


def _members(archive: bytes) -> Iterator[tuple[str, bytes]]:
    """Regular files of a `get_archive` tar, read in memory (never extracted to disk)."""
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r") as tar:
        for member in tar.getmembers():
            if not member.isfile() or member.size > MAX_RESULT_BYTES:
                continue
            handle = tar.extractfile(member)
            if handle is not None:
                yield member.name, handle.read()


def _glob_root(pattern: str) -> str:
    parts = PurePosixPath(pattern).parts
    fixed: list[str] = []
    for part in parts[:-1]:
        if any(ch in part for ch in "*?["):
            break
        fixed.append(part)
    return "/".join(fixed)


def _declares_only(value: dict[str, Any]) -> bool:
    """No function body and no branch in the file: an interface with its token, a `Protocol`.

    False when the report does not say (an older coverage.py without `functions`).
    """
    functions = value.get("functions")
    if not isinstance(functions, dict):
        return False
    if "branches" in value or "total" in functions:  # Istanbul: totals per kind
        branches = value.get("branches")
        return functions.get("total") == 0 and (branches or {}).get("total") == 0
    named = [f for name, f in functions.items() if name]  # coverage.py: "" is the module itself
    return all(f.get("summary", {}).get("num_statements") == 0 for f in named)


def coverage_lines(text: str, result_path: str, workspace: str = WORKSPACE) -> dict[str, float]:
    """Line coverage per file, keyed by the path relative to the workspace.

    Reads an Istanbul `coverage-summary.json` (Jest, Vitest; absolute paths) or a coverage.py
    `coverage json` report (paths relative to the folder the tests ran in, taken as the first
    folder of `result_path`, for example `backend`). A file that only declares things is left out:
    it has nothing a unit test could reach (spec 44 section 7).
    """
    data = json.loads(text)
    out: dict[str, float] = {}
    if isinstance(data.get("files"), dict) and "meta" in data:
        base = PurePosixPath(result_path).parts[0]
        for key, value in data["files"].items():
            if not isinstance(value, dict) or _declares_only(value):
                continue
            pct = value.get("summary", {}).get("percent_covered")
            if isinstance(pct, int | float):
                out[f"{base}/{key}"] = round(float(pct), 2)
        return out
    prefix = workspace.rstrip("/") + "/"
    for key, value in data.items():
        if key == "total" or not isinstance(value, dict) or _declares_only(value):
            continue
        pct = value.get("lines", {}).get("pct")
        if isinstance(pct, int | float):
            out[key[len(prefix) :] if key.startswith(prefix) else key] = float(pct)
    return out


class DockerSandbox:
    """Runs the commands of one stack profile in its image."""

    def __init__(
        self,
        profile: StackProfile,
        image: str,
        engine: Engine,
        now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
    ) -> None:
        self.profile = profile
        self.image = image
        self.engine = engine
        self.now = now

    def _config(
        self,
        command: str,
        volume: str,
        limits: Limits,
        network: str | None = None,
        env: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        config: dict[str, Any] = {
            "Image": self.image,
            "Cmd": [command],
            "User": f"{SANDBOX_UID}:{SANDBOX_UID}",
            "WorkingDir": WORKSPACE,
            "Env": ["CI=true", *(f"{k}={v}" for k, v in sorted((env or {}).items()))],
            "NetworkDisabled": network is None,
            "Labels": {LABEL: "step"},
            "HostConfig": {
                "NetworkMode": network or "none",
                "ReadonlyRootfs": True,
                "Tmpfs": {"/tmp": "rw,nosuid,nodev,size=512m"},
                "CapDrop": ["ALL"],
                "SecurityOpt": ["no-new-privileges"],
                "PidsLimit": limits.pids,
                "NanoCpus": int(limits.cpus * 1e9),
                "Memory": limits.memory_mb * 1024 * 1024,
                "MemorySwap": limits.memory_mb * 1024 * 1024,
                "Mounts": [{"Type": "volume", "Source": volume, "Target": WORKSPACE}],
            },
        }
        return config

    def _database_config(self, network: str, password: str) -> dict[str, Any]:
        """The throw-away PostgreSQL of an IT or ST step: data in memory, on the step's network."""
        return {
            "Image": self.profile.system.database_image,
            "Env": ["POSTGRES_DB=app", "POSTGRES_USER=app", f"POSTGRES_PASSWORD={password}"],
            "Labels": {LABEL: "database"},
            "NetworkingConfig": {"EndpointsConfig": {network: {"Aliases": [DATABASE_HOST]}}},
            "HostConfig": {
                "NetworkMode": network,
                "Tmpfs": {
                    "/var/lib/postgresql/data": "rw,size=512m",
                    "/var/run/postgresql": "rw,size=16m",
                },
                "CapDrop": ["ALL"],
                # The image's entry point changes the owner of its data folder, then drops root.
                "CapAdd": ["CHOWN", "SETUID", "SETGID", "FOWNER", "DAC_OVERRIDE"],
                "SecurityOpt": ["no-new-privileges"],
                "PidsLimit": 256,
                "Memory": 1024 * 1024 * 1024,
            },
        }

    def system_env(self, password: str) -> dict[str, str]:
        """What an IT or ST step sees: generated test values only, never one of MasterBA's."""
        system = self.profile.system
        return {
            "DATABASE_URL": system.database_url.format(password=password),
            "JWT_SECRET": secrets.token_hex(32),
            "ADMIN_LOGIN_ID": "admin",
            "ADMIN_PASSWORD": account_password(),
            # spec 44 10.33: the database of the step is empty and thrown away afterwards
            "DB_SYNC": "true",
            "FRONTEND_ORIGIN": system.app_url,
            "APP_URL": system.app_url,
            "VITE_API_URL": system.api_url,
        }

    def _command(self, step: SandboxStep, cases: Sequence[str]) -> str:
        if step is SandboxStep.MIGRATION:
            if self.profile.migrations is None:
                raise ValueError(f"{self.profile.id} has no migrations")
            return self.profile.migrations.command
        if not cases:
            return self.profile.commands[step.value]
        return selected_command(self.profile.select[step.value], cases)

    def system_command(self, step: SandboxStep, cases: Sequence[str] = ()) -> str:
        """The step's command, after the database (and for ST the started system) answers."""
        command = self._command(step, cases)
        system = self.profile.system
        lines = [f"masterba-wait {DB_WAIT_SECONDS} {DATABASE_HOST}:5432 || exit 1"]
        if step is SandboxStep.TEST_ST:
            ready = " ".join(shlex.quote(r) for r in system.ready)
            lines += [
                # A subshell keeps the step's working directory and stops on a failed build.
                f"( {system.start} ) || {{ tail -n 60 /tmp/*.log 2>/dev/null; exit 1; }}",
                f"masterba-wait {APP_WAIT_SECONDS} {ready} || {{ tail -n 60 /tmp/*.log; exit 1; }}",
            ]
        # Spec 44 10.11: the runner's own output is printed last, where the cut keeps it.
        lines += [
            f"( {command} ) > /tmp/step.out 2>&1",
            "s=$?",
            '[ "$s" -eq 0 ] || tail -n 60 /tmp/*.log 2>/dev/null',
            "cat /tmp/step.out",
            'exit "$s"',
        ]
        return "\n".join(lines)

    def _collect(self, container: str, step: SandboxStep) -> _Collected:
        patterns = self.profile.results.get(step.value, [])
        if not patterns:
            return _Collected([], {}, None)
        cases: list[CaseOutcome] = []
        coverage: dict[str, float] = {}
        found: set[str] = set()
        roots = sorted({_glob_root(p) for p in patterns})
        for root in roots:
            archive = self.engine.get_archive(container, f"{WORKSPACE}/{root}")
            if archive is None:
                continue
            parent = str(PurePosixPath(root).parent)
            for name, data in _members(archive):
                relative = name if parent == "." else f"{parent}/{name}"
                matched = [p for p in patterns if fnmatch.fnmatchcase(relative, p)]
                if not matched:
                    continue
                found.update(matched)
                try:
                    if relative.endswith(".json"):
                        coverage.update(coverage_lines(data.decode("utf-8"), relative))
                    else:
                        found_cases = parse_junit(data.decode("utf-8"))
                        cases.extend(self._pages(container, relative, found_cases))
                except (UnicodeDecodeError, ValueError, JUnitError) as bad:
                    return _Collected(cases, coverage, f"{relative}: {bad}")
        missing = [p for p in patterns if p not in found]
        error = f"no result file for {', '.join(missing)}" if missing else None
        return _Collected(cases, coverage, error)

    def _migrations(self, container: str) -> dict[str, str]:
        """The files of the migration folder after the step (spec 50 section 3.2)."""
        rules = self.profile.migrations
        if rules is None:
            return {}
        archive = self.engine.get_archive(container, f"{WORKSPACE}/{rules.folder}")
        found: dict[str, str] = {}
        for name, data in _members(archive) if archive else ():
            parts = PurePosixPath(name).parts
            if len(parts) == 2 and fnmatch.fnmatchcase(parts[1], rules.files):
                found[f"{rules.folder}/{parts[1]}"] = data.decode("utf-8")
        return found

    def _pages(
        self, container: str, report: str, cases: Sequence[CaseOutcome]
    ) -> Iterator[CaseOutcome]:
        """The cases with the page a failed browser test ended on (spec 47 section 6.6)."""
        left = MAX_PAGES
        for case in cases:
            context = next((a for a in case.attachments if a.endswith(PAGE_FILE)), None)
            if context is None or not left:
                yield case
                continue
            left -= 1
            path = posixpath.normpath(posixpath.join(posixpath.dirname(report), context))
            archive = None if path.startswith("..") else self._file(container, path)
            page = page_snapshot(archive.decode("utf-8", "replace")) if archive else ""
            yield dataclasses.replace(case, page=page)

    def _file(self, container: str, path: str) -> bytes | None:
        archive = self.engine.get_archive(container, f"{WORKSPACE}/{path}")
        return next((data for _, data in _members(archive)), None) if archive else None

    def run(
        self, workspace: Path, step: SandboxStep, limits: Limits, cases: Sequence[str] = ()
    ) -> SandboxResult:
        if cases and step.value not in self.profile.select:
            return SandboxResult(step, 0)  # the stack cannot run single cases: none ran
        archive = workspace_archive(workspace)
        name = f"masterba-sbx-{uuid.uuid4().hex[:12]}"
        system = step in SYSTEM_STEPS or limits.network is Network.INTERNAL
        started = time.monotonic()
        self.engine.create_volume(name)
        container: str | None = None
        database: str | None = None
        network: str | None = None
        clock: dt.datetime | None = None
        try:
            if system:
                network = name
                password = secrets.token_hex(16)
                if not self.engine.image_exists(self.profile.system.database_image):
                    self.engine.pull_image(self.profile.system.database_image)
                self.engine.create_network(network)
                database = self.engine.create_container(
                    f"{name}-db", self._database_config(network, password)
                )
                self.engine.start(database)
                env = self.system_env(password)
                env = {**app_values(workspace, self.profile), **env}
                # Spec 45 section 6: the system under test runs inside the working hours.
                now = self.now()
                clock = limits.clock.resolve(now)
                if clock is not None:
                    env.update(faketime_env(clock, now))
                config = self._config(self.system_command(step, cases), name, limits, network, env)
            else:
                config = self._config(self._command(step, cases), name, limits)
            container = self.engine.create_container(name, config)
            self.engine.put_archive(container, WORKSPACE, archive)
            self.engine.start(container)
            code = self.engine.wait(container, limits.wall_seconds)
            timed_out = code is None
            if timed_out:
                self.engine.kill(container)
            stdout, stderr = self.engine.logs(container)
            collected = self._collect(container, step)
            made = (
                self._migrations(container) if step is SandboxStep.MIGRATION and code == 0 else {}
            )
        finally:
            if container is not None:
                self.engine.remove_container(container)
            if database is not None:
                self.engine.remove_container(database)
            if network is not None:
                self.engine.remove_network(network)
            self.engine.remove_volume(name)
        return SandboxResult(
            step=step,
            exit_code=-1 if code is None else code,
            cases=tuple(collected.cases),
            seconds=round(time.monotonic() - started, 3),
            timed_out=timed_out,
            result_error="timed out" if timed_out else collected.error,
            coverage=collected.coverage,
            stdout=cut(stdout),
            stderr=cut(stderr),
            clock=None if clock is None else clock.isoformat(timespec="seconds"),
            files=made,
        )
