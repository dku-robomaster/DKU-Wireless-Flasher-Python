# RobotController/User/Common/Drivers/Flash/flash_layout.hpp
APP_START = 0x08020000
APP_END = 0x08100000  # Exclusive. Sector 3 holds the OTA commit.
MAX_IMAGE_SIZE = APP_END - APP_START


def valid_initial_stack(address: int) -> bool:
    in_sram = 0x20000000 < address <= 0x20020000
    in_ccm = 0x10000000 < address <= 0x10010000
    return (in_sram or in_ccm) and address % 8 == 0
