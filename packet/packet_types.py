from enum import IntEnum


class MainType(IntEnum):
    OTA = 0x00
    COMMAND = 0x01
    TELEMETRY = 0x02
    DEBUG = 0x03


class OtaType(IntEnum):
    START = 0x00
    START_ACK = 0x01
    METADATA = 0x02
    METADATA_ACK = 0x03
    DATA = 0x04
    DATA_ACK = 0x05
    FINISH = 0x06
    RESULT = 0x07
    ABORT = 0x08
    ABORT_ACK = 0x09
    SKIP = 0x0A
    SKIP_ACK = 0x0B


class OtaResult(IntEnum):
    SUCCESS = 0x00
    INVALID_STATE = 0x01
    INVALID_ARGUMENT = 0x02
    INVALID_SESSION_STATE = 0x03
    EXECUTION_FAILED = 0x04
    CRC_MISMATCH = 0x05
    INVALID_APPLICATION = 0x06


def ota_error(payload: bytes) -> str:
    if len(payload) != 1:
        return "Expected one OTA result byte."
    try:
        result = OtaResult(payload[0])
    except ValueError:
        return f"Unknown OTA result 0x{payload[0]:02X}."
    return "" if result == OtaResult.SUCCESS else result.name.replace("_", " ").capitalize()


class CommandType(IntEnum):
    START = 0x00
    START_ACK = 0x01
    END = 0x02
    END_ACK = 0x03
    ROBOT_CONTROL = 0x10
    CHASSIS_CONTROL = 0x11
    GIMBAL_CONTROL = 0x12
    SHOOTER_CONTROL = 0x13
    MOTOR_CURRENT = 0x20
    MOTOR_VELOCITY = 0x21
    MOTOR_POSITION = 0x22


class CommandMode(IntEnum):
    IDLE = 0
    VEHICLE = 1
    CHASSIS = 2
    GIMBAL = 3
    SHOOTER = 4
    MOTOR_TEST = 5


class CommandStopReason(IntEnum):
    NONE = 0
    END_COMMAND = 1
    SESSION_LOST = 2
    COMMAND_TIMEOUT = 3
    FEEDBACK_TIMEOUT = 4
    CONTROL_STALL = 5
    CHASSIS_DISABLED = 6
    PID_FAILED = 7
    CURRENT_REJECTED = 8
    CAN_TX_FAILED = 9


class CommandResult(IntEnum):
    SUCCESS = 0
    INVALID_STATE = 1
    INVALID_ARGUMENT = 2
    INVALID_SESSION_STATE = 3


def command_error(payload: bytes) -> str:
    if len(payload) != 1:
        return "Expected one Command result byte."
    try:
        result = CommandResult(payload[0])
    except ValueError:
        return f"Unknown Command result 0x{payload[0]:02X}."
    return "" if result == CommandResult.SUCCESS else result.name.replace("_", " ").capitalize()


class TelemetryType(IntEnum):
    SYSTEM_INFO = 0x00
    MOTOR_INFO = 0x01
    IMU_INFO = 0x02
    CHASSIS_INFO = 0x10
    CHASSIS_MOTOR_INFO = 0x11


class DebugType(IntEnum):
    HELLO = 0x00
    HELLO_ACK = 0x01
    ENTER_BOOTLOADER = 0x02
    ENTER_BOOTLOADER_ACK = 0x03


class DeviceRole(IntEnum):
    PC = 0x00
    APPLICATION = 0x01
    BOOTLOADER = 0x02


PC_HELLO = bytes([DeviceRole.PC])
APPLICATION_HELLO = bytes([DeviceRole.APPLICATION])
BOOTLOADER_HELLO = bytes([DeviceRole.BOOTLOADER])
OTA_PAYLOAD_LIMIT = 512
FRAME_CONFIG = {
    MainType.OTA: (OTA_PAYLOAD_LIMIT, 4),
    MainType.COMMAND: (64, 2),
    MainType.TELEMETRY: (64, 2),
    MainType.DEBUG: (64, 2),
}
SUBTYPES = {
    MainType.OTA: frozenset(OtaType),
    MainType.COMMAND: frozenset(CommandType),
    MainType.TELEMETRY: frozenset(TelemetryType),
    MainType.DEBUG: frozenset(DebugType),
}
