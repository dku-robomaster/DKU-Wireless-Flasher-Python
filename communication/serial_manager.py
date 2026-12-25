from PySide6.QtCore import QIODevice, QObject, Signal, Slot
from PySide6.QtSerialPort import QSerialPort, QSerialPortInfo

from communication.serial_config import SerialConfig


class SerialManager(QObject):
    received = Signal(bytes)
    transmitted = Signal(bytes)
    connected_changed = Signal(bool)
    error = Signal(str)

    def __init__(self):
        super().__init__()
        self._port = QSerialPort(self)
        self._pending_write = b""
        self._port.readyRead.connect(self._read)
        self._port.bytesWritten.connect(self._continue_write)
        self._port.errorOccurred.connect(self._on_error)

    @staticmethod
    def ports():
        return sorted(QSerialPortInfo.availablePorts(), key=lambda port: port.portName())

    @property
    def connected(self) -> bool:
        return self._port.isOpen()

    @property
    def write_busy(self) -> bool:
        return bool(self._pending_write or self._port.bytesToWrite())

    def open(self, config: SerialConfig):
        if self.connected:
            return
        self._port.setPortName(config.port)
        settings = (
            self._port.setBaudRate(config.baud_rate),
            self._port.setDataBits(config.data_bits),
            self._port.setStopBits(config.stop_bits),
            self._port.setParity(config.parity),
            self._port.setFlowControl(config.flow_control),
        )
        if not all(settings) or not self._port.open(QIODevice.OpenModeFlag.ReadWrite):
            self.error.emit(self._port.errorString())
            return
        self.connected_changed.emit(True)

    @Slot()
    def close(self):
        self._pending_write = b""
        if self.connected:
            self._port.close()
            self.connected_changed.emit(False)

    def send(self, data: bytes) -> bool:
        if not self.connected or self.write_busy:
            return False
        self._pending_write = data
        if not self._write_pending():
            return False
        self.transmitted.emit(data)
        return True

    def _write_pending(self) -> bool:
        data = self._pending_write
        if not data:
            return True
        written = self._port.write(data)
        if written <= 0 or not self.connected:
            self._pending_write = b""
            return False
        self._pending_write = data[written:]
        return True

    @Slot(int)
    def _continue_write(self, _written):
        if not self._write_pending():
            self.error.emit("Could not write the rest of the serial frame.")
            self.close()

    @Slot()
    def _read(self):
        data = bytes(self._port.readAll())
        if data:
            self.received.emit(data)

    @Slot(QSerialPort.SerialPortError)
    def _on_error(self, error):
        if not self.connected or error == QSerialPort.SerialPortError.NoError:
            return
        self.error.emit(self._port.errorString())
        if error in (QSerialPort.SerialPortError.ResourceError,
                     QSerialPort.SerialPortError.ReadError,
                     QSerialPort.SerialPortError.WriteError):
            self.close()
