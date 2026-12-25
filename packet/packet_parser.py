from collections.abc import Callable
from dataclasses import dataclass

from packet.crc import frame_crc
from packet.packet import HEADER, MAGIC, VERSION, Packet
from packet.packet_types import FRAME_CONFIG, SUBTYPES, MainType


@dataclass(frozen=True)
class FrameReport:
    raw: bytes
    byte_count: int
    reason: str = ""
    has_header: bool = False
    crc_status: str = "Unchecked"
    expected_crc: bytes = b""


class PacketParser:
    def __init__(self, report: Callable[[FrameReport], None] | None = None):
        self._buffer = bytearray()
        self._report = report

    def reset(self, reason: str = "Incomplete frame at stream reset."):
        self.report_pending(reason)
        self._buffer.clear()

    def report_pending(self, reason: str):
        if self._buffer:
            self._emit(0, len(self._buffer), reason,
                       has_header=len(self._buffer) >= HEADER.size)

    def _emit(self, start, end, reason="", *, has_header=False,
              crc_status="Unchecked", expected_crc=b""):
        if self._report and end > start:
            self._report(FrameReport(bytes(self._buffer[start:min(end, start + 4096)]),
                                     end - start, reason, has_header, crc_status, expected_crc))

    def feed(self, chunk: bytes) -> list[Packet]:
        self._buffer.extend(chunk)
        packets = []
        cursor = 0
        reported_until = 0
        while True:
            start = self._buffer.find(MAGIC, cursor)
            if start < 0:
                # Preserve a possible first magic byte across reads.
                cursor = len(self._buffer)
                if cursor and self._buffer.endswith(MAGIC[:1]):
                    cursor -= 1
                self._emit(reported_until, cursor, "No packet magic.")
                break
            self._emit(reported_until, start, "No packet magic.")
            reported_until = max(reported_until, start)
            cursor = start
            if len(self._buffer) - start < HEADER.size:
                break
            _, version, main, subtype, seq, size = HEADER.unpack_from(self._buffer, start)
            reason = ""
            if version != VERSION:
                reason = f"Unsupported version {version}."
            elif main not in FRAME_CONFIG:
                reason = f"Unknown main type 0x{main:02X}."
            elif subtype not in SUBTYPES[main]:
                reason = f"Unknown subtype 0x{subtype:02X}."
            elif size > FRAME_CONFIG[main][0]:
                reason = f"Length {size} exceeds the type limit of {FRAME_CONFIG[main][0]}."
            if reason:
                self._emit(start, start + HEADER.size, reason, has_header=True)
                reported_until = max(reported_until, start + HEADER.size)
                cursor += 1
                continue
            _, crc_size = FRAME_CONFIG[main]
            payload_start = start + HEADER.size
            crc_start = payload_start + size
            end = crc_start + crc_size
            if end > len(self._buffer):
                break
            expected_crc = frame_crc(self._buffer[start:crc_start], crc_size)
            if expected_crc != self._buffer[crc_start:end]:
                self._emit(start, end, "CRC mismatch.", has_header=True,
                           crc_status="Failed", expected_crc=expected_crc)
                reported_until = max(reported_until, end)
                cursor += 1
                continue
            self._emit(start, end, has_header=True, crc_status="OK", expected_crc=expected_crc)
            packets.append(Packet(MainType(main), subtype, seq,
                                  bytes(self._buffer[payload_start:crc_start])))
            cursor = end
            reported_until = max(reported_until, end)
        del self._buffer[:cursor]
        return packets
