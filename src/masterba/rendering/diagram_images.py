"""Draw Mermaid diagrams as PNG pictures for the workbook (spec 34).

A local headless Chromium renders a page that loads the vendored `mermaid.min.js`; nothing is
fetched from the network. Pictures are content-addressed (`diagram_key`) and cached under
`projects/<id>/diagrams/`, so re-rendering unchanged content gives the same bytes whatever
browser the machine has. No browser means no pictures, never an error.
"""

import base64
import binascii
import glob
import gzip
import hashlib
import json
import logging
import os
import re
import shutil
import struct
import subprocess
import tempfile
from collections.abc import Sequence
from functools import cache
from pathlib import Path
from typing import Protocol

from masterba.models import DocumentDiagram
from masterba.models.enums import DiagramKind
from masterba.rendering.context import DiagramImage

logger = logging.getLogger(__name__)

MERMAID_VERSION = "12.4.0"
VENDORED_SCRIPT = Path(__file__).parent / "vendor" / "mermaid.min.js.gz"
BROWSER_ENV = "MASTERBA_CHROMIUM"
OFF = "off"
TIMEOUT_SECONDS = 30.0
MAX_CSS_PIXELS = 4000  # a larger drawing is refused: it would print unreadably small
SCALE = 2  # the PNG has twice the CSS pixels, so it prints sharp
CACHE_DIR = "diagrams"

BROWSER_NAMES = (
    "chromium",
    "chromium-browser",
    "google-chrome",
    "google-chrome-stable",
    "chrome-headless-shell",
    "chrome",
)
MAC_BROWSERS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
)
PLAYWRIGHT_DIRS = ("~/.cache/ms-playwright", "~/Library/Caches/ms-playwright")
PLAYWRIGHT_GLOBS = (
    "chromium_headless_shell-*/*/chrome-headless-shell",
    "chromium-*/chrome-linux*/chrome",
    "chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium",
)

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PNG = re.compile(r'data-masterba-png="([A-Za-z0-9+/=]+)"')
_ERROR = re.compile(r'data-masterba-error="([^"]*)"')

# The page draws the diagram as SVG at its own size with a white margin, paints it on a canvas
# at SCALE times its size and records the PNG (or Mermaid's error) on <body>.
_PAGE = """<!doctype html>
<html><head><meta charset="utf-8">
<style>body{{margin:0;background:#fff}}</style>
<script src="mermaid.min.js"></script></head>
<body><div id="out"></div>
<script type="application/json" id="source">{source}</script>
<script>
const FONTS = '"Noto Sans CJK JP", "Hiragino Sans", "Yu Gothic", "Meiryo", "WenQuanYi Zen Hei", '
  + 'sans-serif';
const MARGIN = 16, SCALE = {scale}, LIMIT = {limit};
function done(name, value) {{ document.body.setAttribute(name, value); }}
mermaid.initialize({{startOnLoad: false, securityLevel: "strict", deterministicIds: true,
  theme: "neutral", fontFamily: FONTS}});
const text = JSON.parse(document.getElementById("source").textContent);
mermaid.render("diagram", text).then((result) => {{
  const out = document.getElementById("out");
  out.innerHTML = result.svg;
  const svg = out.querySelector("svg");
  const view = svg.viewBox.baseVal;
  const width = Math.ceil(view.width) + 2 * MARGIN, height = Math.ceil(view.height) + 2 * MARGIN;
  if (width > LIMIT || height > LIMIT) {{ done("data-masterba-error", "too large"); return; }}
  // Mermaid scales the drawing to the window; draw it at its own size instead.
  svg.removeAttribute("style");
  svg.setAttribute("width", width);
  svg.setAttribute("height", height);
  svg.setAttribute("viewBox", [view.x - MARGIN, view.y - MARGIN, width, height].join(" "));
  const image = new Image();
  image.onload = () => {{
    const canvas = document.createElement("canvas");
    canvas.width = width * SCALE;
    canvas.height = height * SCALE;
    const paint = canvas.getContext("2d");
    paint.fillStyle = "#fff";
    paint.fillRect(0, 0, canvas.width, canvas.height);
    paint.scale(SCALE, SCALE);
    paint.drawImage(image, 0, 0, width, height);
    done("data-masterba-png", canvas.toDataURL("image/png").split(",")[1]);
  }};
  image.onerror = () => done("data-masterba-error", "the drawing could not be painted");
  const xml = new XMLSerializer().serializeToString(svg);
  image.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(xml);
}}).catch((error) => done("data-masterba-error", String(error).slice(0, 200)));
</script></body></html>
"""


def diagram_key(kind: DiagramKind, source: str) -> str:
    """The cache key of a drawing: the Mermaid version, the kind and the source."""
    text = f"mermaid-{MERMAID_VERSION}\n{kind.value}\n{source}"
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def png_size(data: bytes) -> tuple[int, int] | None:
    """Pixel width and height from a PNG header, or None when `data` is not a PNG."""
    if len(data) < 24 or not data.startswith(_PNG_SIGNATURE) or data[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", data[16:24])
    return (width, height) if width and height else None


def to_image(data: bytes) -> DiagramImage | None:
    size = png_size(data)
    return DiagramImage(data, *size) if size else None


def is_drawn(diagram: DocumentDiagram) -> bool:
    """Mermaid kinds are drawn; a wireframe is plain text."""
    return diagram.kind is not DiagramKind.WIREFRAME


class DiagramRenderer(Protocol):
    def render(self, source: str) -> bytes | None:
        """A PNG of the Mermaid `source`, or None when it cannot be drawn."""
        ...


@cache
def _script() -> bytes:
    return gzip.decompress(VENDORED_SCRIPT.read_bytes())


def page_html(source: str) -> str:
    # `<` escaped so the JSON can never close the script element.
    payload = json.dumps(source, ensure_ascii=False).replace("<", "\\u003c")
    return _PAGE.format(source=payload, scale=SCALE, limit=MAX_CSS_PIXELS)


def _needs_no_sandbox() -> bool:
    # Chromium's sandbox needs user namespaces, which root and most containers do not have.
    geteuid = getattr(os, "geteuid", None)
    return bool(os.environ.get("MASTERBA_IN_CONTAINER")) or (geteuid is not None and geteuid() == 0)


class ChromiumRenderer:
    """Draws with a local Chromium or Chrome binary in headless mode (spec 34 section 1)."""

    def __init__(self, browser: Path, timeout: float = TIMEOUT_SECONDS) -> None:
        self.browser = browser
        self.timeout = timeout

    def _run(self, folder: Path, args: Sequence[str]) -> str | None:
        sandboxed = not _needs_no_sandbox()
        done = self._launch(folder, args, sandboxed)
        if done is not None and done.returncode != 0 and sandboxed:
            # Some hosts (Ubuntu 24.04 with AppArmor) refuse the sandbox's user namespaces and
            # the browser aborts; the page is local and loads nothing, so run it without.
            logger.info("browser exited %s with its sandbox; retrying without", done.returncode)
            done = self._launch(folder, args, sandboxed=False)
        if done is None:
            return None
        if done.returncode != 0:
            logger.warning("diagram not drawn: browser exited %s", done.returncode)
            return None
        return done.stdout

    def _launch(
        self, folder: Path, args: Sequence[str], sandboxed: bool
    ) -> subprocess.CompletedProcess[str] | None:
        command = [
            str(self.browser),
            "--headless",
            "--disable-gpu",
            "--hide-scrollbars",
            "--no-first-run",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-sync",
            "--disable-dev-shm-usage",  # a container's /dev/shm is small
            f"--user-data-dir={folder / 'profile'}",
            "--virtual-time-budget=10000",
            *([] if sandboxed else ["--no-sandbox"]),
            *args,
            (folder / "page.html").as_uri(),
        ]
        for attempt in (1, 2):
            try:
                return subprocess.run(
                    command, capture_output=True, text=True, timeout=self.timeout, check=False
                )
            except subprocess.TimeoutExpired as exc:
                # spec 34 section 1: a loaded machine may need a second run
                logger.warning("diagram browser timed out (try %s): %s", attempt, exc)
            except OSError as exc:
                logger.warning("diagram not drawn: %s", exc)
                return None
        return None

    def render(self, source: str) -> bytes | None:
        with tempfile.TemporaryDirectory(prefix="masterba-diagram-") as tmp:
            folder = Path(tmp)
            (folder / "mermaid.min.js").write_bytes(_script())
            (folder / "page.html").write_text(page_html(source), encoding="utf-8")
            dom = self._run(folder, ["--dump-dom"])
        if dom is None:
            return None
        found = _PNG.search(dom)
        if found is None:
            error = _ERROR.search(dom)
            logger.warning("diagram not drawn: %s", error.group(1) if error else "no picture")
            return None
        try:
            data = base64.b64decode(found.group(1), validate=True)
        except binascii.Error:
            return None
        return data if png_size(data) else None


def find_browser() -> Path | None:
    """The browser to draw with: `MASTERBA_CHROMIUM`, then PATH, macOS apps, Playwright."""
    configured = os.environ.get(BROWSER_ENV, "").strip()
    if configured.lower() == OFF:
        return None
    if configured:
        path = Path(configured).expanduser()
        return path if path.is_file() else None
    for name in BROWSER_NAMES:
        found = shutil.which(name)
        if found:
            return Path(found)
    for candidate in MAC_BROWSERS:
        if Path(candidate).is_file():
            return Path(candidate)
    roots = [os.environ.get("PLAYWRIGHT_BROWSERS_PATH", ""), *PLAYWRIGHT_DIRS]
    for root in filter(None, roots):
        for pattern in PLAYWRIGHT_GLOBS:
            matches = sorted(glob.glob(str(Path(root).expanduser() / pattern)), reverse=True)
            if matches:
                return Path(matches[0])
    return None


def default_renderer() -> DiagramRenderer | None:
    browser = find_browser()
    return ChromiumRenderer(browser) if browser else None


def diagram_images(
    diagrams: Sequence[DocumentDiagram],
    cache_dir: Path | None,
    renderer: DiagramRenderer | None,
    write: bool,
) -> tuple[dict[str, DiagramImage], list[Path]]:
    """The pictures of `diagrams` by key, and the cache files written (spec 34 section 2).

    A cached picture is never drawn again. With `write` False nothing is written: missing
    pictures are drawn in memory only.
    """
    images: dict[str, DiagramImage] = {}
    written: list[Path] = []
    for diagram in diagrams:
        if not is_drawn(diagram):
            continue
        key = diagram_key(diagram.kind, diagram.source)
        if key in images:
            continue
        cached = cache_dir / f"{key}.png" if cache_dir is not None else None
        data = cached.read_bytes() if cached is not None and cached.is_file() else None
        image = to_image(data) if data is not None else None
        if image is None and renderer is not None:
            drawn = renderer.render(diagram.source)
            image = to_image(drawn) if drawn is not None else None
            if image is not None and cached is not None and write:
                cached.parent.mkdir(parents=True, exist_ok=True)
                cached.write_bytes(image.png)
                written.append(cached)
        if image is not None:
            images[key] = image
    return images, written
