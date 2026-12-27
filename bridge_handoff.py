"""Launch dr16_bridge as a child process after the bootloader releases the port."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import serial
from serial.tools import list_ports

from packet.packet import Packet
from packet.packet_builder import build_packet
from packet.packet_parser import PacketParser
from packet.packet_types import (
    APPLICATION_HELLO, BOOTLOADER_HELLO, PC_HELLO, DebugType, MainType,
)

BRIDGE_BAUD = 2_000_000
PREFERRED_PORT = "COM6"
PASSIVE_LISTEN_S = 0.60
BOOTLOADER_REPLY_S = 0.60
HANDOFF_SETTLE_S = 0.12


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
    # Let the adapter release the probe's handle and DTR/RTS lines before reopening.
    time.sleep(HANDOFF_SETTLE_S)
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


def choose_startup_port(preferred: str | None = None) -> str | None:
    """Choose the Controller data port without asking when the choice is unambiguous."""
    explicit = preferred or os.environ.get("DKU_CONTROL_PORT")
    ports = sorted(device.device for device in list_ports.comports())
    if explicit:
        return explicit if explicit in ports else None
    if PREFERRED_PORT in ports:
        return PREFERRED_PORT
    if len(ports) == 1:
        return ports[0]
    return None


def _looks_like_application_telemetry(chunk: bytes) -> bool:
    """Application sends printable numeric/CSV telemetry; Bootloader waits silently for Hello."""
    if not chunk:
        return False
    try:
        text = chunk.decode("ascii")
    except UnicodeDecodeError:
        return False
    printable = sum(ch.isprintable() or ch in "\r\n\t" for ch in text)
    return bool(text.strip()) and printable == len(text) and any(ch.isdigit() for ch in text)


def _hello_packet() -> bytes:
    return build_packet(Packet(MainType.DEBUG, DebugType.HELLO, 0, PC_HELLO))


def _role_from_packets(packets: list[Packet]) -> str | None:
    for packet in packets:
        if (packet.main_type == MainType.DEBUG and
                packet.subtype == DebugType.HELLO_ACK):
            if packet.payload == BOOTLOADER_HELLO:
                return "bootloader"
            if packet.payload == APPLICATION_HELLO:
                return "application"
    return None


def probe_port_role(port: str, baud: int = BRIDGE_BAUD,
                    passive_timeout: float = PASSIVE_LISTEN_S,
                    reply_timeout: float = BOOTLOADER_REPLY_S) -> str:
    """Return bootloader/application for an openable port, or unavailable if it cannot open."""
    try:
        link = serial.Serial(
            port=port, baudrate=int(baud), bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE, stopbits=serial.STOPBITS_ONE,
            timeout=0.04, write_timeout=0.20)
    except (serial.SerialException, OSError, ValueError):
        return "unavailable"

    parser = PacketParser()
    try:
        # 与 dr16_bridge 一样立即释放 DTR/RTS。探测时若不关，某些 USB-UART
        # 会拉复位或让双模式桥停在错误方向；表现为重开控制后只有遥测、不能动。
        link.dtr = False
        link.rts = False
        link.reset_input_buffer()
        deadline = time.monotonic() + max(0.0, passive_timeout)
        while time.monotonic() < deadline:
            chunk = link.read(256)
            if not chunk:
                continue
            role = _role_from_packets(parser.feed(chunk))
            if role:
                return role
            if _looks_like_application_telemetry(chunk):
                return "application"

        # Only positive Application telemetry counts as Application. Otherwise ask Bootloader.
        # CH343 can deliver a stream of idle 0x00 bytes before the first request; flush those
        # again right before TX, otherwise the valid HelloAck is missed and Bootloader is
        # wrongly treated as a silent Application.
        for _attempt in range(3):
            try:
                link.reset_input_buffer()
                link.write(_hello_packet())
                link.flush()
            except (serial.SerialException, serial.SerialTimeoutException, OSError):
                return "unknown"
            deadline = time.monotonic() + max(0.0, reply_timeout)
            while time.monotonic() < deadline:
                chunk = link.read(256)
                if not chunk:
                    continue
                role = _role_from_packets(parser.feed(chunk))
                if role:
                    return role
                if _looks_like_application_telemetry(chunk):
                    return "application"
        return "unknown"
    except (serial.SerialException, OSError):
        return "unavailable"
    finally:
        try:
            link.close()
        except Exception:
            pass
