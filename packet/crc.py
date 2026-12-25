from binascii import crc_hqx
from zlib import crc32


def frame_crc(data: bytes, size: int) -> bytes:
    value = crc32(data) if size == 4 else crc_hqx(data, 0xFFFF)
    return value.to_bytes(size, "little")
