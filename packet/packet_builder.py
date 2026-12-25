from packet.crc import frame_crc
from packet.packet import HEADER, MAGIC, VERSION, Packet
from packet.packet_types import FRAME_CONFIG, SUBTYPES, MainType


def build_packet(packet: Packet, *, version: int = VERSION) -> bytes:
    main_type = MainType(packet.main_type)
    limit, crc_size = FRAME_CONFIG[main_type]
    if packet.subtype not in SUBTYPES[main_type]:
        raise ValueError("Unsupported packet subtype.")
    if len(packet.payload) > limit or not 0 <= packet.seq <= 0xFFFF:
        raise ValueError("Invalid packet length or sequence number.")
    if not 0 <= version <= 0xFF:
        raise ValueError("Invalid protocol version.")
    header = HEADER.pack(MAGIC, version, main_type, packet.subtype,
                         packet.seq, len(packet.payload))
    data = header + packet.payload
    return data + frame_crc(data, crc_size)
