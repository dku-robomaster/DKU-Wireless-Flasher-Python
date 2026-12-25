from dataclasses import dataclass
from math import isfinite
from struct import Struct

from packet.packet import Packet
from packet.packet_types import CommandMode, CommandStopReason, MainType, TelemetryType

_SYSTEM = Struct("<IBBBB")
_CHASSIS = Struct("<I6fB")
_IMU = Struct("<I7fBBI")
_TICK = Struct("<I")
_MOTOR = Struct("<hhhHBBh")
# ChassisMotorInfo omits IDs. Record positions match firmware MotorID 0..3.
WHEEL_NAMES = ("FL", "FR", "RR", "RL")
Velocity = tuple[float, float, float]


@dataclass(frozen=True)
class SystemInfo:
    tick: int
    mode: CommandMode
    available: bool
    stop_reason: int
    stop_detail: int

    def stop_message(self) -> str:
        reason = self.stop_reason
        description = {
            CommandStopReason.NONE: "No reason reported",
            CommandStopReason.END_COMMAND: "End Command",
            CommandStopReason.SESSION_LOST: "Session lost",
            CommandStopReason.COMMAND_TIMEOUT: "No valid velocity command for 250 ms",
            CommandStopReason.FEEDBACK_TIMEOUT: "Motor feedback timeout (100 ms)",
            CommandStopReason.CONTROL_STALL: "Control cycle delayed (100 ms or more)",
            CommandStopReason.CHASSIS_DISABLED: "Chassis disabled during control",
            CommandStopReason.PID_FAILED: "Speed PID calculation failed",
            CommandStopReason.CURRENT_REJECTED: "Motor current command rejected or limited",
            CommandStopReason.CAN_TX_FAILED: "CAN transmit submission failed",
        }.get(reason, f"Unknown stop reason 0x{reason:02X}")
        labels = ()
        if reason == CommandStopReason.CAN_TX_FAILED:
            labels = ("Chassis CAN1 0x200", "Yaw CAN1 0x1FE", "Pitch CAN2 0x1FE")
        elif reason in (CommandStopReason.FEEDBACK_TIMEOUT, CommandStopReason.PID_FAILED,
                        CommandStopReason.CURRENT_REJECTED):
            labels = WHEEL_NAMES
        affected = [name for i, name in enumerate(labels) if self.stop_detail & (1 << i)]
        if self.stop_detail >> len(labels):
            affected.append(f"mask 0x{self.stop_detail:02X}")
        if affected:
            description += " · " + ", ".join(affected)
        return f"Command stopped · {description} · tick {self.tick} ms"


@dataclass(frozen=True)
class ImuInfo:
    tick: int
    accel: tuple[float, float, float] | None
    gyro: tuple[float, float, float] | None
    temperature: float | None
    status: int
    errors: int


@dataclass(frozen=True)
class ChassisInfo:
    tick: int
    target: Velocity
    measured: Velocity | None


@dataclass(frozen=True)
class Motor:
    motor_id: int
    target: int | None
    rpm: int | None
    current: int | None
    angle: int | None
    temperature: int | None
    target_current: int


@dataclass(frozen=True)
class MotorInfo:
    tick: int
    motors: tuple[Motor, ...]


def _motor(data: bytes, offset: int, motor_id: int) -> Motor:
    target, rpm, current, angle, temp, flags, target_current = _MOTOR.unpack_from(data, offset)
    target = target if flags & 1 else None
    if not flags & 2:
        return Motor(motor_id, target, None, None, None, None, target_current)
    return Motor(motor_id, target, rpm, current, angle, temp, target_current)


def decode(packet: Packet) -> SystemInfo | ChassisInfo | MotorInfo | ImuInfo | None:
    if packet.main_type != MainType.TELEMETRY:
        return None
    kind, data = packet.subtype, packet.payload
    if kind == TelemetryType.IMU_INFO and len(data) == _IMU.size:
        tick, ax, ay, az, gx, gy, gz, temp, flags, status, errors = _IMU.unpack(data)
        if flags & ~7 or not all(map(isfinite, (ax, ay, az, gx, gy, gz, temp))):
            return None
        return ImuInfo(tick, (ax, ay, az) if flags & 1 else None,
                       (gx, gy, gz) if flags & 2 else None,
                       temp if flags & 4 else None, status, errors)
    if kind == TelemetryType.SYSTEM_INFO and len(data) == _SYSTEM.size:
        tick, mode, available, reason, detail = _SYSTEM.unpack(data)
        try:
            return SystemInfo(tick, CommandMode(mode), bool(available), reason, detail)
        except ValueError:
            return None
    if kind == TelemetryType.CHASSIS_INFO and len(data) == _CHASSIS.size:
        tick, x, y, w, mx, my, mw, fresh = _CHASSIS.unpack(data)
        if fresh in (0, 1) and all(map(isfinite, (x, y, w, mx, my, mw))):
            return ChassisInfo(tick, (x, y, w), (mx, my, mw) if fresh else None)
    if kind == TelemetryType.MOTOR_INFO and len(data) == 5 + _MOTOR.size:
        return MotorInfo(_TICK.unpack_from(data)[0], (_motor(data, 5, data[4]),))
    if kind == TelemetryType.CHASSIS_MOTOR_INFO and len(data) == 4 + len(WHEEL_NAMES) * _MOTOR.size:
        motors = tuple(_motor(data, 4 + i * _MOTOR.size, i) for i in range(len(WHEEL_NAMES)))
        return MotorInfo(_TICK.unpack_from(data)[0], motors)
    return None
