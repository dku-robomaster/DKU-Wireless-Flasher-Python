from dataclasses import dataclass

from PySide6.QtSerialPort import QSerialPort


@dataclass(frozen=True)
class SerialConfig:
    port: str
    baud_rate: int = 2000000
    data_bits: QSerialPort.DataBits = QSerialPort.DataBits.Data8
    stop_bits: QSerialPort.StopBits = QSerialPort.StopBits.OneStop
    parity: QSerialPort.Parity = QSerialPort.Parity.NoParity
    flow_control: QSerialPort.FlowControl = QSerialPort.FlowControl.NoFlowControl
