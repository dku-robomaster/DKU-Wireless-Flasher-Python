from dataclasses import dataclass
from struct import Struct

from packet.packet_types import MainType

MAGIC = b"RM"
VERSION = 1
HEADER = Struct("<2sBBBHH")
HEADER_PREFIX = Struct("<2sBBBH")  # Through the sequence field.


@dataclass(frozen=True)
class Packet:
    main_type: MainType
    subtype: int
    seq: int
    payload: bytes = b""
