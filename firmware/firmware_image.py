from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class FirmwareImage:
    path: Path
    data: bytes
    load_address: int
    entry_point: int
    reset_vector: int
    initial_stack: int
    crc32: int
    segment_count: int
