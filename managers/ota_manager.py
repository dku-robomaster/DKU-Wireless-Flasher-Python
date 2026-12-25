import struct
from enum import Enum

from PySide6.QtCore import QObject, Signal

from firmware.firmware_image import FirmwareImage
from managers.session_manager import Mode, SessionManager
from packet.packet import HEADER, Packet
from packet.packet_types import FRAME_CONFIG, OTA_PAYLOAD_LIMIT, MainType, OtaType, ota_error


_DATA_OFFSET = struct.Struct("<I")
_DATA_BYTES_PER_PACKET = OTA_PAYLOAD_LIMIT - _DATA_OFFSET.size
_DATA_FRAME_OVERHEAD = HEADER.size + _DATA_OFFSET.size + FRAME_CONFIG[MainType.OTA][1]


def _data_packet_count(image_size: int) -> int:
    return (image_size + _DATA_BYTES_PER_PACKET - 1) // _DATA_BYTES_PER_PACKET


class OtaState(Enum):
    IDLE = "Ready"
    STARTING = "Waiting for StartAck"
    METADATA = "Waiting for MetadataAck"
    TRANSFERRING = "Transferring firmware"
    ABORTING = "Waiting to abort OTA"
    ABORTED = "OTA aborted"
    VERIFYING = "Waiting for verification"
    COMPLETE = "Firmware verified"
    FAILED = "Update stopped"


class OtaManager(QObject):
    changed = Signal()
    progress = Signal(int, int)
    log = Signal(str)
    finished = Signal(bool, str)

    def __init__(self, session: SessionManager):
        super().__init__()
        self.session = session
        self.state = OtaState.IDLE
        self._image: FirmwareImage | None = None
        self._offset = 0

    @property
    def running(self) -> bool:
        return self._image is not None

    @property
    def can_start(self) -> bool:
        return (not self.running and self.state != OtaState.ABORTING
                and self.session.serial.connected
                and self.session.remote_connected and not self.session.busy
                and not self.session.application_connected and not self.session.launching_application
                and self.session.mode == Mode.UNSELECTED)

    @property
    def can_abort(self) -> bool:
        return (self.session.serial.connected and self.session.remote_connected
                and not self.session.application_connected and not self.session.launching_application
                and (self.session.mode in (Mode.OTA, Mode.UNKNOWN) or self.state == OtaState.STARTING)
                and self.state not in (OtaState.VERIFYING, OtaState.ABORTING)
                and (self.running or not self.session.busy))

    def abort(self):
        if not self.can_abort:
            return
        self._set_state(OtaState.ABORTING)
        if self.session.busy:
            # Let the in-flight erase/write finish before sending Abort.
            self.session.stop_ota_retries()
            self.log.emit("Abort requested. Waiting for the current reply or timeout.")
        else:
            self.session.abort_ota(self._abort_reply)

    def _abort_reply(self, ok: bool, error: str):
        self._image = None
        self._set_state(OtaState.ABORTED if ok else OtaState.FAILED)
        message = "OTA aborted." if ok else f"Abort not confirmed. {error}"
        self.log.emit(message)
        self.finished.emit(False, message)

    def start(self, image: FirmwareImage):
        if not self.can_start:
            return
        self._image = image
        self._offset = 0
        self.progress.emit(0, len(image.data))
        self._set_state(OtaState.STARTING)
        self.log.emit(f"Starting OTA for {image.path.name}.")
        self.session.enter_mode(Mode.OTA, self._start_reply)

    def _start_reply(self, ok: bool, error: str):
        if not ok:
            self._stop(False, f"OTA Start not confirmed. {error}")
            return
        if self.state == OtaState.ABORTING:
            self.session.abort_ota(self._abort_reply)
            return
        image = self._image
        image_size = len(image.data)
        self._set_state(OtaState.METADATA)
        packet_count = _data_packet_count(image_size)
        self.log.emit(f"{image.path.name}: {image_size:,} bytes, CRC32 0x{image.crc32:08X}.")
        self.log.emit(
            f"Planned transfer: {packet_count:,} Data packets, up to "
            f"{_DATA_BYTES_PER_PACKET} firmware bytes per packet "
            f"({_DATA_BYTES_PER_PACKET + _DATA_FRAME_OVERHEAD} bytes per full frame)."
        )
        if packet_count:
            last_size = image_size - (packet_count - 1) * _DATA_BYTES_PER_PACKET
            self.log.emit(
                f"Last Data packet: {last_size} firmware bytes "
                f"({last_size + _DATA_FRAME_OVERHEAD} bytes including header, offset and CRC)."
            )
        payload = struct.pack("<II", image_size, image.crc32)
        # Allow time for synchronous sector erases.
        self.session.request(MainType.OTA, OtaType.METADATA, OtaType.METADATA_ACK,
                             payload, self._metadata_reply, timeout_ms=30000)

    def _metadata_reply(self, packet: Packet | None, error: str):
        if self._accepted(packet, error, "Metadata"):
            self._set_state(OtaState.TRANSFERRING)
            self.log.emit("Metadata accepted. Sending firmware data.")
            self._send_data()

    def _send_data(self):
        data = self._image.data
        offset = self._offset
        end = min(offset + _DATA_BYTES_PER_PACKET, len(data))
        payload = _DATA_OFFSET.pack(offset) + data[offset:end]
        packet_number = offset // _DATA_BYTES_PER_PACKET + 1
        packet_count = _data_packet_count(len(data))
        packet_label = f"Data packet {packet_number:,}/{packet_count:,} (offset {offset:,})"
        self.log.emit(
            f"Sending {packet_label}, {end - offset} firmware bytes, "
            f"{end - offset + _DATA_FRAME_OVERHEAD} frame bytes."
        )

        def finish(packet, error):
            if not self._accepted(packet, error, packet_label):
                return
            self._offset = end
            self.progress.emit(end, len(data))
            if end < len(data):
                self._send_data()
            else:
                self._set_state(OtaState.VERIFYING)
                self.log.emit("All bytes acknowledged. Requesting flash verification.")
                self.session.request(MainType.OTA, OtaType.FINISH, OtaType.RESULT, b"",
                                     self._result, timeout_ms=15000, retries=1)

        self.session.request(MainType.OTA, OtaType.DATA, OtaType.DATA_ACK,
                             payload, finish, timeout_ms=4000, retries=2)

    def _result(self, packet: Packet | None, error: str):
        reason = ota_error(packet.payload) if packet is not None else error or "No Result received."
        self.session.finish_ota(not reason)
        if reason:
            self._stop(False, f"Verification not confirmed. {reason}")
        else:
            self._stop(True, "Firmware verified. You can now enter Application.")

    def _accepted(self, packet: Packet | None, error: str, stage: str) -> bool:
        if self.state == OtaState.ABORTING:
            self.session.abort_ota(self._abort_reply)
            return False
        if packet is not None:
            reason = ota_error(packet.payload)
            if not reason:
                return True
        else:
            reason = error
        self._stop(False, f"{stage}: {reason}")
        return False

    def _set_state(self, state: OtaState):
        self.state = state
        self.changed.emit()

    def _stop(self, success: bool, message: str):
        self._image = None
        self._set_state(OtaState.COMPLETE if success else OtaState.FAILED)
        self.log.emit(message)
        self.finished.emit(success, message)
