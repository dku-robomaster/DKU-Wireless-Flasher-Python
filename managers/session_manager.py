from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, IntEnum
from time import monotonic

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from communication.serial_manager import SerialManager
from packet.packet import HEADER_PREFIX, MAGIC, Packet
from packet.telemetry import ImuInfo, SystemInfo, decode
from packet.packet_builder import build_packet
from packet.packet_types import (
    APPLICATION_HELLO, BOOTLOADER_HELLO, PC_HELLO, CommandMode, CommandType,
    command_error, DebugType, MainType, OtaResult, OtaType, ota_error,
)


class Mode(Enum):
    UNSELECTED = "Unselected"
    OTA = "OTA"
    COMMAND = "Command"
    UNKNOWN = "Unconfirmed"


ReplyHandler = Callable[[Packet | None, str], None]
ModeHandler = Callable[[bool, str], None]


@dataclass
class PendingRequest:
    frame: bytes
    main_type: MainType
    reply_subtype: IntEnum
    seq: int
    timeout_ms: int
    retries_left: int
    complete: ReplyHandler


def _wire_sequences(data: bytes, start_limit: int) -> set[int]:
    """Find sequence fields even in malformed raw frames."""
    sequences = set()
    start = data.find(MAGIC)
    while 0 <= start < start_limit and start + HEADER_PREFIX.size <= len(data):
        *_, seq = HEADER_PREFIX.unpack_from(data, start)
        sequences.add(seq)
        start = data.find(MAGIC, start + 1)
    return sequences


class SessionManager(QObject):
    changed = Signal()
    log = Signal(str)
    reply_timeout = Signal()
    telemetry_received = Signal(object)
    command_stopped = Signal(str)
    imu_received = Signal(object)
    application_started = Signal()

    def __init__(self, serial: SerialManager):
        super().__init__()
        self.serial = serial
        self.remote_connected = False
        self.application_connected = False
        self._application_hello_seq: int | None = None
        self._hello_retry_until = 0.0
        self.mode = Mode.UNSELECTED
        self.command_mode = CommandMode.IDLE
        self._seq = 0
        # Keep reservations across reopen so delayed bridge replies cannot match.
        self._manual_sequences: set[int] = set()
        self._tx_tail = b""
        self._last_send_manual = False
        self._pending: PendingRequest | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._timeout)
        self._write_retry = QTimer(self)
        self._write_retry.setSingleShot(True)
        self._write_retry.timeout.connect(self._send_pending)
        self._boot_complete: ModeHandler | None = None
        self._launch_complete: ModeHandler | None = None
        self._application_timer = QTimer(self)
        self._application_timer.setSingleShot(True)
        self._application_timer.timeout.connect(self._probe_application)

    @property
    def busy(self) -> bool:
        return self._pending is not None

    @property
    def launching_application(self) -> bool:
        return self._launch_complete is not None

    @property
    def can_enter_application(self) -> bool:
        return (self.serial.connected and self.remote_connected and not self.application_connected
                and self.mode in (Mode.UNSELECTED, Mode.UNKNOWN)
                and not self.busy and not self.launching_application)

    @property
    def launch_status(self) -> str:
        if self._application_timer.isActive() or (self.busy and self._pending.main_type == MainType.DEBUG):
            return "Waiting for Application Hello"
        return "Waiting for SkipAck" if self.launching_application else ""

    def _available_sequences(self):
        for offset in range(1, 0x10001):
            seq = (self._seq + offset) & 0xFFFF
            if seq not in self._manual_sequences:
                yield seq

    def next_sequence(self) -> int | None:
        return next(self._available_sequences(), None)

    def send_manual(self, frame: bytes, *, invalidate_mode: bool) -> bool:
        if self.busy or self.launching_application or not frame or not self.serial.send(frame):
            return False
        data = self._tx_tail + frame
        self._manual_sequences.update(_wire_sequences(data, len(data)))
        self._tx_tail = data[-(HEADER_PREFIX.size - 1):]
        self._last_send_manual = True
        if invalidate_mode:
            self.remote_connected = False
            self.application_connected = False
            self._application_hello_seq = None
            self.mode = Mode.UNKNOWN
        self.changed.emit()
        return True

    @Slot(bool)
    def on_port_changed(self, connected: bool):
        if not connected:
            self.remote_connected = False
            self.application_connected = False
            self._application_hello_seq = None
            if self.mode in (Mode.OTA, Mode.COMMAND):
                self.mode = Mode.UNKNOWN
            if self.busy:
                self._finish(None, "Serial port closed.")
            if self.launching_application:
                self._finish_application(False, "Serial port closed.")
            self.changed.emit()
            return
        self.probe()

    @Slot()
    def probe(self):
        if not self.serial.connected or self.busy or self.launching_application:
            return
        self.remote_connected = False
        self.log.emit("Sending Hello.")
        self.request(MainType.DEBUG, DebugType.HELLO, DebugType.HELLO_ACK,
                     PC_HELLO, self._hello_reply, retries=2)

    def _hello_reply(self, packet: Packet | None, error: str):
        role = packet.payload if packet is not None else None
        self.remote_connected = role in (BOOTLOADER_HELLO, APPLICATION_HELLO)
        self.application_connected = role == APPLICATION_HELLO
        if self.application_connected:
            self.application_started.emit()
        self._application_hello_seq = None
        self._hello_retry_until = monotonic() + 1.5 if self.application_connected else 0.0
        if self.launching_application:
            if self.application_connected:
                self.mode = Mode.UNSELECTED
            self._finish_application(self.application_connected, "" if self.application_connected
                                     else error or "Application did not confirm its role.")
        self.log.emit("Device replied to Hello." if self.remote_connected
                      else error or "HelloAck has an unexpected device role.")

    def enter_bootloader(self, complete: ModeHandler):
        if (not self.serial.connected or not self.remote_connected or not self.application_connected
                or self.busy or self.launching_application or self.mode != Mode.UNSELECTED):
            complete(False, "Connect to Application and end Command first.")
            return
        self._boot_complete = complete
        # Never retransmit a reset. If its ACK is lost, probe the running image.
        self.request(MainType.DEBUG, DebugType.ENTER_BOOTLOADER, DebugType.ENTER_BOOTLOADER_ACK,
                     PC_HELLO, self._boot_reply, timeout_ms=1000)

    def _boot_reply(self, packet: Packet | None, error: str):
        if not self.serial.connected:
            self._finish_boot(False, error)
            return
        if packet is not None and packet.payload != b"\x00":
            if packet.payload == b"\x01":
                self.mode = Mode.UNKNOWN
                error = "Application still has an active Command. Use End Command first."
            elif packet.payload == b"\x02":
                error = "CAN transmission failed. Application cancelled the reset."
            else:
                error = "Invalid EnterBootloaderAck."
            self._finish_boot(False, error)
            return
        if error:
            self.log.emit(error)
        self.remote_connected = False
        self.application_connected = False
        self.log.emit("Waiting for Bootloader HelloAck.")
        self.request(MainType.DEBUG, DebugType.HELLO, DebugType.HELLO_ACK,
                     PC_HELLO, self._boot_hello, timeout_ms=500, retries=4)

    def _boot_hello(self, packet: Packet | None, error: str):
        self._hello_reply(packet, error)
        if packet is not None and packet.payload == BOOTLOADER_HELLO:
            self.mode = Mode.UNSELECTED
            self.command_mode = CommandMode.IDLE
            self._finish_boot(True, "")
        else:
            self._finish_boot(False, error or "Bootloader not confirmed. Check Application firmware.")

    def _finish_boot(self, ok: bool, error: str):
        complete = self._boot_complete
        self._boot_complete = None
        complete(ok, error)

    def enter_application(self, complete: ModeHandler):
        if not self.can_enter_application:
            complete(False, "Connect to the Bootloader and exit any OTA session first.")
            return
        self._launch_complete = complete
        self.request(MainType.OTA, OtaType.SKIP, OtaType.SKIP_ACK, b"", self._skip_reply,
                     timeout_ms=2000)

    def _skip_reply(self, packet: Packet | None, error: str):
        if not self.serial.connected:
            self._finish_application(False, error)
            return
        if packet is not None:
            message = ota_error(packet.payload)
            if packet.payload == bytes([OtaResult.INVALID_APPLICATION]):
                message = "No bootable Application. Upload firmware in OTA first."
            elif packet.payload == bytes([OtaResult.INVALID_STATE]):
                message = "Abort the unfinished OTA transfer first."
                self.mode = Mode.UNKNOWN
            if message:
                self._finish_application(False, message)
                return

        # Wait for the startup announcement before falling back to an active probe.
        self.remote_connected = False
        if error:
            self.log.emit(error)
        self._application_timer.start(1500)

    def _probe_application(self):
        if self.launching_application and not self.busy:
            self.request(MainType.DEBUG, DebugType.HELLO, DebugType.HELLO_ACK,
                         PC_HELLO, self._hello_reply, timeout_ms=500, retries=4)

    def _finish_application(self, ok: bool, error: str):
        complete = self._launch_complete
        self._launch_complete = None
        self._application_timer.stop()
        complete(ok, error)
        self.changed.emit()

    def enter_mode(self, mode: Mode, complete: ModeHandler,
                   command_mode: CommandMode = CommandMode.CHASSIS):
        if (not self.remote_connected or self.mode != Mode.UNSELECTED or self.busy
                or self.launching_application
                or mode not in (Mode.OTA, Mode.COMMAND)
                or (mode == Mode.COMMAND) != self.application_connected):
            complete(False, "A device handshake and an unselected mode are required.")
            return
        if mode == Mode.OTA:
            main, request, reply = MainType.OTA, OtaType.START, OtaType.START_ACK
        else:
            main, request, reply = MainType.COMMAND, CommandType.START, CommandType.START_ACK
            if not isinstance(command_mode, CommandMode) or command_mode == CommandMode.IDLE:
                complete(False, "Select a non-idle command mode.")
                return
        self._change_mode(main, request, reply, mode, complete,
                          command_mode if mode == Mode.COMMAND else CommandMode.IDLE)

    def leave_command(self, complete: ModeHandler):
        if (not self.remote_connected or self.busy or self.launching_application
                or not self.application_connected or self.mode not in (Mode.COMMAND, Mode.UNKNOWN)):
            complete(False, "No confirmed Command mode is available to exit.")
            return
        self._change_mode(MainType.COMMAND, CommandType.END, CommandType.END_ACK,
                          Mode.UNSELECTED, complete)

    def finish_ota(self, confirmed: bool):
        # A lost Result may mean the device has already committed the image.
        self.mode = Mode.UNSELECTED if confirmed else Mode.UNKNOWN
        self.changed.emit()

    def abort_ota(self, complete: ModeHandler):
        if (not self.remote_connected or self.application_connected or self.busy
                or self.launching_application or self.mode not in (Mode.OTA, Mode.UNKNOWN)):
            complete(False, "Cannot abort OTA without a Bootloader connection.")
            return
        self._change_mode(MainType.OTA, OtaType.ABORT, OtaType.ABORT_ACK,
                          Mode.UNSELECTED, complete)

    def stop_ota_retries(self):
        pending = self._pending
        if (pending and pending.main_type == MainType.OTA
                and pending.reply_subtype in (OtaType.START_ACK, OtaType.METADATA_ACK, OtaType.DATA_ACK)):
            pending.retries_left = 0

    def _change_mode(self, main, request, reply, target, complete,
                     command_mode=CommandMode.IDLE):
        def finish(packet, error):
            if packet is not None:
                if main == MainType.OTA:
                    error = ota_error(packet.payload)
                else:
                    error = command_error(packet.payload)
            if packet is not None and not error:
                self.command_mode = command_mode
                self.mode = target
                complete(True, "")
                return
            self.mode = Mode.UNKNOWN
            complete(False, error or f"{reply.name} has an unexpected payload.")

        # Both firmware targets can acknowledge a repeated mode request.
        payload = bytes([command_mode]) if target == Mode.COMMAND else b""
        self.request(main, request, reply, payload, finish, retries=1,
                     timeout_ms=150 if main == MainType.COMMAND else 1500)

    def _new_frame(self, main, subtype, payload):
        tail = self._tx_tail if self._last_send_manual else b""
        for seq in self._available_sequences():
            frame = build_packet(Packet(main, subtype, seq, payload))
            # A partial raw header can take its remaining bytes from this frame.
            if seq not in _wire_sequences(tail + frame, len(tail)):
                return seq, frame
        return None

    def request(self, main, subtype, expected, payload, complete: ReplyHandler,
                *, timeout_ms=1500, retries=0):
        if not self.serial.connected or self.busy:
            complete(None, "Serial port unavailable or another request is pending.")
            return
        outgoing = self._new_frame(main, subtype, payload)
        if outgoing is None:
            complete(None, "No sequence number is available outside manual traffic.")
            self.changed.emit()
            return
        seq, frame = outgoing
        self._seq = seq
        self._pending = PendingRequest(frame, main, expected, self._seq,
                                       timeout_ms, retries, complete)
        self._send_pending()
        self.changed.emit()

    def send_velocity(self, payload: bytes) -> int | None:
        if (self.mode != Mode.COMMAND or self.command_mode != CommandMode.CHASSIS
                or len(payload) != 12 or not self.remote_connected
                or not self.application_connected or self.busy):
            return None
        outgoing = self._new_frame(MainType.COMMAND, CommandType.CHASSIS_CONTROL, payload)
        if outgoing is None:
            return None
        seq, frame = outgoing
        if not self._send_frame(frame):
            return None
        self._seq = seq
        return seq

    def _send_frame(self, frame: bytes) -> bool:
        if not self.serial.send(frame):
            return False
        if self._last_send_manual:
            self._manual_sequences.update(
                _wire_sequences(self._tx_tail + frame, len(self._tx_tail))
            )
        self._tx_tail = frame[-(HEADER_PREFIX.size - 1):]
        self._last_send_manual = False
        return True

    def _send_pending(self):
        pending = self._pending
        if pending is None:
            return
        if self.serial.connected and self.serial.write_busy:
            if not self._timer.isActive():
                self._timer.start(pending.timeout_ms)
            self._write_retry.start(10)
            return
        self._write_retry.stop()
        if self._send_frame(pending.frame):
            if self._pending is pending:
                self._timer.start(pending.timeout_ms)
        elif self._pending is pending:
            self._finish(None, "Serial write failed or the previous write has not drained.")

    def receive(self, packet: Packet):
        if (packet.main_type == MainType.DEBUG and packet.subtype == DebugType.HELLO
                and packet.payload == APPLICATION_HELLO):
            # A delayed startup announcement cannot confirm or cancel a reset.
            if self._boot_complete is None:
                self._accept_application_hello(packet)
            return
        if packet.main_type == MainType.TELEMETRY:
            if not self.application_connected:
                return
            sample = decode(packet)
            if isinstance(sample, ImuInfo):
                if self.remote_connected:
                    self.imu_received.emit(sample)
                return
            if self.mode != Mode.COMMAND:
                return
            if isinstance(sample, SystemInfo) and sample.mode == CommandMode.IDLE:
                # Stop streaming even for an unfamiliar firmware reason code.
                self.mode = Mode.UNSELECTED
                self.command_mode = CommandMode.IDLE
                self.changed.emit()
                message = sample.stop_message()
                self.command_stopped.emit(message)
                self.log.emit(message)
            elif sample is not None:
                self.telemetry_received.emit(sample)
            return
        pending = self._pending
        if pending and (packet.main_type, packet.subtype, packet.seq) == (
            pending.main_type, pending.reply_subtype, pending.seq
        ):
            self._finish(packet, "")

    def _accept_application_hello(self, packet: Packet):
        ack = build_packet(Packet(MainType.DEBUG, DebugType.HELLO_ACK, packet.seq, PC_HELLO))
        if not self._send_frame(ack):
            return  # Application retries until its ACK arrives.
        # Firmware can reuse the same sequence after reset. Deduplicate only
        # through the five 200 ms retries plus transport margin.
        now = monotonic()
        if (self.application_connected and now < self._hello_retry_until
                and self._application_hello_seq in (None, packet.seq)):
            self._application_hello_seq = packet.seq
            return
        self._hello_retry_until = now + 1.5
        launching = self.launching_application
        if self.busy and (launching or self._pending.main_type == MainType.DEBUG):
            self._take_pending()
        elif self.busy:
            self._finish(None, "Application started a new session.")
        self.remote_connected = True
        self.application_connected = True
        self._application_hello_seq = packet.seq
        self.command_mode = CommandMode.IDLE
        self.mode = Mode.UNSELECTED
        self.application_started.emit()
        self.log.emit("Application handshake confirmed.")
        if launching:
            self._finish_application(True, "")
        else:
            self.changed.emit()

    def _timeout(self):
        pending = self._pending
        if pending is None:
            return
        self.reply_timeout.emit()
        if pending.retries_left:
            pending.retries_left -= 1
            self.log.emit(f"ACK timeout. Resending sequence {pending.seq}.")
            self._send_pending()
        else:
            self._finish(
                None,
                f"Timed out waiting for {pending.main_type.name}.{pending.reply_subtype.name} "
                f"(sequence {pending.seq}).",
            )

    def _take_pending(self):
        pending = self._pending
        self._timer.stop()
        self._write_retry.stop()
        self._pending = None
        return pending

    def _finish(self, packet, error):
        pending = self._take_pending()
        pending.complete(packet, error)
        self.changed.emit()
