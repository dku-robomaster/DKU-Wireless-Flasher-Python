"""Launch dr16_bridge as a child process after the bootloader releases the port."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys


BRIDGE_BAUD = 2_000_000


def _supports_bridge(executable: Path) -> bool:
    """Return whether this interpreter can import both bridge dependencies."""
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(
            [str(executable), "-c", "import pygame, serial"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=8,
            creationflags=creationflags,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def find_bridge_python() -> Path:
    """Choose the current interpreter, an explicit override, or the game env."""
    override = os.environ.get("DKU_BRIDGE_PYTHON")
    candidates: list[Path] = []
    if override:
        candidates.append(Path(os.path.expandvars(override)).expanduser())
    candidates.append(Path(sys.executable))

    # This machine's flasher runs under the Python that has PySide6/pyelftools;
    # pygame currently lives in the Anaconda game environment.
    candidates.append(Path(r"E:\anaconda\envs\game\python.exe"))
    on_path = shutil.which("python")
    if on_path:
        candidates.append(Path(on_path))

    seen: set[str] = set()
    for candidate in candidates:
        key = os.path.normcase(str(candidate))
        if key in seen or not candidate.is_file():
            continue
        seen.add(key)
        if _supports_bridge(candidate):
            return candidate.resolve()
    raise RuntimeError(
        "No Python with pygame and pyserial found; set DKU_BRIDGE_PYTHON "
        "to a suitable python.exe.")


def build_bridge_command(port: str, baud: int = BRIDGE_BAUD) -> tuple[list[str], Path]:
    """Build a command using only the fused folder's own bridge script."""
    if not port:
        raise ValueError("No serial port selected for dr16_bridge.")
    script = Path(__file__).resolve().with_name("dr16_bridge.py")
    if not script.is_file():
        raise FileNotFoundError(f"Bridge script is missing: {script}")
    command = [
        str(find_bridge_python()),
        str(script),
        "--port",
        str(port),
        "--baud",
        str(int(baud)),
    ]
    return command, script.parent


def launch_bridge(port: str, baud: int = BRIDGE_BAUD) -> subprocess.Popen:
    """Start the bridge in its own console; cwd is the fused program folder."""
    command, folder = build_bridge_command(port, baud)
    env = os.environ.copy()
    env.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    env.setdefault("PYTHONUNBUFFERED", "1")
    creationflags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    return subprocess.Popen(
        command,
        cwd=str(folder),
        env=env,
        creationflags=creationflags,
    )
