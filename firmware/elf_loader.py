from pathlib import Path
import struct
from zlib import crc32

from elftools.common.exceptions import ELFError
from elftools.elf.elffile import ELFFile

from firmware.firmware_image import FirmwareImage
from firmware.memory_layout import APP_END, APP_START, valid_initial_stack


def load_elf(path: Path) -> FirmwareImage:
    try:
        with path.open("rb") as stream:
            stream.seek(0, 2)
            file_size = stream.tell()
            stream.seek(0)
            elf = ELFFile(stream)
            if (elf.elfclass != 32 or not elf.little_endian
                    or elf["e_machine"] != "EM_ARM" or elf["e_type"] != "ET_EXEC"):
                raise ValueError("Expected a 32-bit little-endian ARM executable ELF.")

            segments = []
            executable_ranges = []
            for segment in elf.iter_segments(type="PT_LOAD"):
                size = segment["p_filesz"]
                if not size:
                    continue
                address = segment["p_paddr"]
                if address < APP_START or address + size > APP_END:
                    raise ValueError(
                        f"Load range 0x{address:08X}–0x{address + size - 1:08X} "
                        f"is outside Application flash 0x{APP_START:08X}–0x{APP_END - 1:08X}."
                    )
                if size > segment["p_memsz"] or segment["p_offset"] + size > file_size:
                    raise ValueError("Invalid or truncated ELF load segment.")
                data = segment.data()
                if len(data) != size:
                    raise ValueError("Truncated ELF load segment.")
                segments.append((address, data))
                if segment["p_flags"] & 1 and segment["p_vaddr"] == address:
                    executable_ranges.append((address, address + size))
            entry = elf["e_entry"]
    except ELFError as exc:
        raise ValueError(f"Invalid ELF file: {exc}") from exc

    segments.sort(key=lambda segment: segment[0])
    if not segments or segments[0][0] != APP_START or len(segments[0][1]) < 8:
        raise ValueError(f"Missing vector table at 0x{APP_START:08X}.")
    image = bytearray()
    for address, data in segments:
        gap = address - APP_START - len(image)
        if gap < 0:
            raise ValueError("Overlapping ELF load segments.")
        image.extend(b"\xFF" * gap)
        image.extend(data)

    stack, reset = struct.unpack_from("<II", image)
    if not valid_initial_stack(stack):
        raise ValueError(f"Invalid initial stack pointer 0x{stack:08X}.")
    if not reset & 1 or not any(start <= (reset & ~1) < end for start, end in executable_ranges):
        raise ValueError(f"Reset vector 0x{reset:08X} must point to Thumb code in Application flash.")
    if not any(start <= (entry & ~1) < end for start, end in executable_ranges):
        raise ValueError(f"Entry point 0x{entry:08X} is outside executable Application flash.")
    return FirmwareImage(path, bytes(image), APP_START, entry, reset, stack,
                         crc32(image), len(segments))
