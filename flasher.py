"""Manual Bootloader-only entry point for applications without the RM protocol."""

import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QApplication, QComboBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from bridge_handoff import (
    choose_startup_port, launch_bridge, probe_port_role,
)
from communication.serial_config import SerialConfig
from communication.serial_manager import SerialManager
from managers.ota_manager import OtaManager, OtaState
from managers.session_manager import Mode, SessionManager
from packet.packet import Packet
from packet.packet_parser import PacketParser
from packet.packet_types import (
    BOOTLOADER_HELLO, PC_HELLO, DebugType, MainType, OtaType, ota_error,
)
from ui.pages.ota_page import OtaPage


class FlasherWindow(QWidget):
    def __init__(self, serial: SerialManager | None = None):
        super().__init__()
        self.setWindowTitle("DKU RoboMaster · Wireless Flasher")
        self.resize(690, 540)
        self.serial = serial if serial is not None else SerialManager()
        self.session = SessionManager(self.serial)
        self.ota = OtaManager(self.session)
        self.parser = PacketParser()
        self._bridge_process = None
        self._bridge_port = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        layout.addWidget(QLabel("Wireless Flasher", objectName="pageTitle"))
        hint = QLabel("Press RESET on the C board, then open the Bootloader.   ·   2000000  8N1")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        row = QHBoxLayout()
        self.port = QComboBox()
        self.port.setMinimumContentsLength(12)
        self.port.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.refresh = QPushButton("Refresh")
        self.open_button = QPushButton("Open Bootloader")
        self.open_button.setObjectName("primary")
        row.addWidget(self.port, 1)
        row.addWidget(self.refresh)
        row.addWidget(self.open_button)
        layout.addLayout(row)
        self.status = QLabel("Port closed. Select the Controller data port.")
        self.status.setWordWrap(True)
        self.status.setObjectName("status")
        layout.addWidget(self.status)
        self.page = OtaPage()
        self.page.layout().setContentsMargins(0, 6, 0, 0)
        self.page.start.setObjectName("primary")
        layout.addWidget(self.page, 1)
        self.setStyleSheet("""
            QWidget { font-size: 14px; }
            QLabel#pageTitle { font-size: 20px; font-weight: bold; }
            QLabel#status { background: #e6f1fa; color: #16466e; padding: 10px; border-radius: 5px; }
            QPushButton, QComboBox { padding: 6px 10px; }
            QPushButton#primary:enabled { color: white; background: #175ba6;
                border: 1px solid #175ba6; border-radius: 4px; }
            QPushButton#primary:hover:enabled { background: #104983; }
            QPlainTextEdit { font-family: Consolas, monospace; font-size: 13px; padding: 6px; }
        """)

        self.refresh.clicked.connect(self.refresh_ports)
        self.open_button.clicked.connect(self.toggle_port)
        self.serial.connected_changed.connect(self.port_changed)
        self.serial.received.connect(self.read_packets)
        self.serial.error.connect(self.notice)
        self.session.changed.connect(self.update_controls)
        self.session.log.connect(self.page.append_log)
        self.ota.changed.connect(self.update_controls)
        self.ota.progress.connect(self.page.update_progress)
        self.ota.log.connect(self.page.append_log)
        self.ota.finished.connect(self.page.show_result)
        self.page.start_requested.connect(self.ota.start)
        self.page.abort_requested.connect(self.ota.abort)
        self.page.application.clicked.connect(self.launch)
        self.refresh_ports()

    def refresh_ports(self):
        selected = self.port.currentData()
        self.port.clear()
        for device in self.serial.ports():
            name = device.portName()
            description = device.description()
            self.port.addItem(f"{name} · {description}" if description else name, name)
        index = self.port.findData(selected)
        if index >= 0:
            self.port.setCurrentIndex(index)
        self.port.setPlaceholderText("No serial ports found")
        self.update_controls()

    def notice(self, message: str):
        self.status.setText(message)
        self.page.append_log(message)

    def update_controls(self):
        opened = self.serial.connected
        transferring = self.ota.running or self.ota.state == OtaState.ABORTING
        self.port.setEnabled(not opened)
        self.refresh.setEnabled(not opened)
        self.open_button.setText("Close Port" if opened else "Open Bootloader")
        self.open_button.setEnabled(bool(opened or self.port.currentData())
                                    and not transferring and not self.session.busy)
        self.page.update_state(self.ota.can_start, self.ota.running, self.ota.state,
                               self.ota.can_abort)
        self.page.application.setEnabled(self.session.can_enter_application and not transferring)

    def toggle_port(self):
        if self.serial.connected:
            self.serial.close()
        elif self.port.currentData():
            self.serial.open(SerialConfig(self.port.currentData()))

    def port_changed(self, opened: bool):
        self.parser.reset()
        if not opened:
            self.status.setText("Port closed. Press RESET before opening the Bootloader again.")
            self.session.on_port_changed(False)
            return
        self.page.result.clear()
        self.page.update_progress(0, 100)
        # A manual open is the only path that sends Hello. Never ask an App to reset.
        self.notice("Waiting for Bootloader HelloAck…")
        self.session.request(MainType.DEBUG, DebugType.HELLO, DebugType.HELLO_ACK,
                             PC_HELLO, self.hello_reply, timeout_ms=1000, retries=2)

    def hello_reply(self, packet: Packet | None, error: str):
        if packet is None or packet.payload != BOOTLOADER_HELLO:
            self.serial.close()
            self.notice("Bootloader not confirmed. Press RESET, then click Open Bootloader. "
                        + (error or "Unexpected device role."))
            return
        self.session.remote_connected = True
        self.session.mode = Mode.UNSELECTED
        self.notice(f"Bootloader connected on {self.port.currentData()}.")

    def read_packets(self, data: bytes):
        for packet in self.parser.feed(data):
            if not self.serial.connected:
                break
            # SessionManager normally responds to unsolicited Application Hello.
            if packet.main_type == MainType.OTA or (
                packet.main_type == MainType.DEBUG and packet.subtype == DebugType.HELLO_ACK
            ):
                self.session.receive(packet)

    def launch(self):
        if not self.session.can_enter_application or self.ota.running:
            return
        self.notice("Waiting for SkipAck…")
        self.session.request(MainType.OTA, OtaType.SKIP, OtaType.SKIP_ACK,
                             b"", self.skip_reply, timeout_ms=2000)

    def skip_reply(self, packet: Packet | None, error: str):
        port = self.port.currentData()
        if packet is None:
            self.serial.close()
            self.notice(f"Launch unconfirmed. Port closed. {error}")
            return
        reason = ota_error(packet.payload)
        if reason:
            self.notice(f"Launch rejected. {reason}.")
            return
        self.serial.close()
        self.notice("Bootloader accepted the launch request. Port released. Starting dr16_bridge…")
        self._handoff_to_bridge(port)

    def _handoff_to_bridge(self, port: str | None):
        if not port:
            self.notice("Application started, but no serial port is selected for dr16_bridge.")
            return
        try:
            process = launch_bridge(port)
        except Exception as exc:
            self.notice(f"Application started, but dr16_bridge failed to launch: {exc}")
            self.refresh_ports()
            return
        self._bridge_process = process
        self._bridge_port = port
        self.page.append_log(f"dr16_bridge started on {port} at 2000000 8N1.")
        self.status.setText(
            f"Application running. dr16_bridge controls {port}. "
            "Closing the bridge window ends the control program.")
        self.hide()
        self._bridge_process = None
        # dr16_bridge owns its own console/window. The flasher's job is done: exit it
        # completely instead of bringing back the Bootloader page when control ends.
        QTimer.singleShot(0, QApplication.instance().quit)

    def open_detected_bootloader(self, port: str):
        index = self.port.findData(port)
        if index >= 0 and not self.serial.connected:
            self.port.setCurrentIndex(index)
            self.toggle_port()

    def closeEvent(self, event):
        if self.ota.running or self.ota.state == OtaState.ABORTING:
            self.page.append_log("Wait for OTA to finish or abort it before closing.")
            event.ignore()
            return
        self.serial.close()
        super().closeEvent(event)


def _argument_port(argv: list[str]) -> str | None:
    for index, value in enumerate(argv):
        if value == "--port" and index + 1 < len(argv):
            return argv[index + 1]
        if value.startswith("--port="):
            return value.split("=", 1)[1]
    return None


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    port = choose_startup_port(_argument_port(args))
    role = probe_port_role(port) if port else "unavailable"
    if role == "application":
        try:
            process = launch_bridge(port)
        except Exception as exc:
            print(f"Application detected on {port}, but dr16_bridge failed to launch: {exc}",
                  file=sys.stderr)
        else:
            print(f"Application detected on {port}; dr16_bridge started (pid {process.pid}).")
            return 0

    app = QApplication([sys.argv[0]])
    window = FlasherWindow()
    window.show()
    if role == "bootloader" and port:
        QTimer.singleShot(100, lambda: window.open_detected_bootloader(port))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
