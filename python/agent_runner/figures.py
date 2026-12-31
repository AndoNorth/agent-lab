"""The engine's export of a spec's figures: the shaper writes a figure's draw.io source, and this turns it into the
`.drawio.svg` a person is shown, with the headless draw.io this repository already runs for `docs/diagrams/`
(`scripts/export-diagrams.sh`). No other diagram tool is involved.

`SFCT_DRAWIO_EXPORT` picks how: `docker` runs the headless draw.io image, `fake` draws a plain stand-in for the mock stack
(which has no Docker), and a path runs that program as `<program> <source> <image> <flags...>`. Empty exports nothing,
and a session that draws a figure is then told so.
"""

import html
import re
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from xml.etree import ElementTree

from agent_runner.artifacts import MAX_BYTES, ArtifactError, check_drawio, check_svg

IMAGE = "rlespinasse/drawio-desktop-headless"

# Each step exports a smaller image than the one before. The store refuses an artifact over MAX_BYTES, and four of the
# six figures of the speccing design are over it with the plain export, so a figure that is over is exported smaller
# before it is refused. The diagram stays embedded in each, so the pair still opens in draw.io.
FLAGS: tuple[tuple[str, ...], ...] = (
    (),
    ("--optimize-svg",),
    ("--optimize-svg", "--embed-svg-fonts", "false"),
)


class FigureError(Exception):
    """The figure could not be exported or is too large once exported. The text goes back to the session."""


Runner = Callable[[Path, Path, tuple[str, ...]], None]


def _docker(src: Path, dst: Path, flags: tuple[str, ...]) -> None:
    # No -u: container uid 0 is the host user on a rootless Docker, and any other uid cannot write the mounted folder.
    cmd = [
        "docker", "run", "--rm", "-e", "HOME=/tmp", "-v", f"{src.parent}:/data", "-w", "/data",
        IMAGE, "-x", "-f", "svg", "-e", "-b", "10", "--theme", "light", *flags,
        "-o", f"/data/{dst.name}", f"/data/{src.name}",
    ]  # fmt: skip
    _run(cmd)


def _program(program: str) -> Runner:
    def run(src: Path, dst: Path, flags: tuple[str, ...]) -> None:
        _run([program, str(src), str(dst), *flags])

    return run


def _run(cmd: list[str]) -> None:
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise FigureError(f"the figure export could not run: {err}") from err
    if done.returncode != 0:
        tail = (done.stderr or done.stdout).strip()[-300:]
        raise FigureError(f"the figure export failed: {tail}")


def _fake(src: Path, dst: Path, flags: tuple[str, ...]) -> None:
    """A stand-in for the mock stack: the cell labels as text in an SVG that names its source, so a run can be driven
    without Docker. It draws no layout. The real export is `docker`."""
    root = ElementTree.fromstring(src.read_text())
    labels = [c.get("value", "") for c in root.iter("mxCell") if c.get("value")]
    rows = "".join(
        f'<text x="12" y="{28 + 22 * i}" fill="#e6e6e6" font-family="sans-serif" font-size="14">'
        f"{html.escape(re.sub('<[^>]+>', '', label))}</text>"
        for i, label in enumerate(labels)
    )
    height = 40 + 22 * len(labels)
    dst.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" width="480" height="{height}" viewBox="0 0 480 {height}">'
        f'<rect width="480" height="{height}" fill="#1f2430"/>{rows}</svg>'
    )


class Exporter:
    def __init__(self, how: str) -> None:
        self.how = how
        self._run: Runner | None = (
            None if not how else {"docker": _docker, "fake": _fake}.get(how) or _program(how)
        )

    @property
    def enabled(self) -> bool:
        return self._run is not None

    def export(self, source: str) -> str:
        """The `.drawio.svg` of a figure source, the smallest step of FLAGS that fits the store's limit."""
        if self._run is None:
            raise FigureError("the engine has no figure exporter configured (SFCT_DRAWIO_EXPORT)")
        try:
            check_drawio(source)
        except ArtifactError as err:
            raise FigureError("; ".join(err.detail or [err.reason])) from err
        with tempfile.TemporaryDirectory(prefix="figure-") as tmp:
            src, dst = Path(tmp) / "figure.drawio", Path(tmp) / "figure.drawio.svg"
            src.write_text(source)
            size = 0
            for flags in FLAGS:
                dst.unlink(missing_ok=True)
                self._run(src, dst, flags)
                if not dst.is_file():
                    raise FigureError("the figure export wrote no image")
                image = dst.read_text()
                size = len(image.encode())
                if size <= MAX_BYTES:
                    try:
                        check_svg(image)
                    except ArtifactError as err:
                        raise FigureError("; ".join(err.detail or [err.reason])) from err
                    return image
        raise FigureError(
            f"the exported image is {size // 1024} KiB, over the {MAX_BYTES // 1024} KiB limit even "
            "optimised: draw fewer shapes or split the figure in two"
        )
