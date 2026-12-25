from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar, QPushButton,
    QVBoxLayout, QWidget,
)

from firmware.elf_loader import load_elf
from firmware.firmware_image import FirmwareImage
from managers.ota_manager import OtaState


class OtaPage(QWidget):
    abort_requested = Signal()
    start_requested = Signal(FirmwareImage)

    def __init__(self):
        super().__init__()
        self._image = None
        self._can_start = False
        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        header.addWidget(QLabel("OTA", objectName="pageTitle"), 1)
        self.application = QPushButton("Enter Application")
        header.addWidget(self.application)
        layout.addLayout(header)
        row = QHBoxLayout()
        self.browse = QPushButton("Choose ELF…")
        self.browse.clicked.connect(self._select_file)
        row.addWidget(self.browse)
        self.file_name = QLabel("No file selected")
        self.file_name.setWordWrap(True)
        row.addWidget(self.file_name, 1)
        layout.addLayout(row)
        self.validation = QLabel()
        self.validation.setWordWrap(True)
        layout.addWidget(self.validation)
        self.start = QPushButton("Start OTA")
        self.start.clicked.connect(self._start_update)
        self.abort = QPushButton("Abort OTA")
        self.abort.clicked.connect(self.abort_requested)
        actions = QHBoxLayout()
        actions.addWidget(self.start)
        actions.addWidget(self.abort)
        layout.addLayout(actions)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        layout.addWidget(self.progress)
        self.result = QLabel()
        self.result.setWordWrap(True)
        layout.addWidget(self.result)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.document().setMaximumBlockCount(400)
        self.log.setPlaceholderText("Update log")
        layout.addWidget(self.log, 1)

    def _select_file(self):
        file_name, _ = QFileDialog.getOpenFileName(self, "Choose Firmware ELF", "",
                                                    "ELF files (*.elf);;All files (*)")
        if file_name:
            self.select_file(Path(file_name))

    def select_file(self, path: Path):
        self._image = None
        self.file_name.setText(path.name)
        self.file_name.setToolTip(str(path))
        self.result.clear()
        self.update_progress(0, 100)
        try:
            image = load_elf(path)
        except (OSError, ValueError) as exc:
            self.validation.setText(f"Validation failed. {exc}")
        else:
            self._image = image
            self.validation.setText(
                f"Validation passed · {image.segment_count} load segments\n"
                f"Flash 0x{image.load_address:08X}–"
                f"0x{image.load_address + len(image.data) - 1:08X} · "
                f"{len(image.data):,} bytes\n"
                f"Entry 0x{image.entry_point:08X} · CRC-32 0x{image.crc32:08X}"
            )
        self.start.setEnabled(self._can_start and self._image is not None)

    def _start_update(self):
        if self._can_start and self._image is not None:
            self.start_requested.emit(self._image)

    def update_state(self, can_start: bool, running: bool, state: OtaState, can_abort: bool):
        self.abort.setEnabled(can_abort)
        self._can_start = can_start
        self.browse.setEnabled(not running and state != OtaState.ABORTING)
        self.start.setEnabled(can_start and self._image is not None)
        tooltip = ""
        if not can_start and not running:
            tooltip = ("Abort the interrupted transfer before restarting."
                       if can_abort else "Requires an idle Bootloader connection.")
        self.start.setToolTip(tooltip)
        if not running and can_abort:
            self.result.setText("Session not cleared. Use Abort OTA before restarting.")
        elif running or state in (OtaState.ABORTING, OtaState.IDLE):
            self.result.setText(state.value)

    def update_progress(self, acknowledged: int, total: int):
        self.progress.setValue(100 * acknowledged // max(total, 1))

    def append_log(self, message: str):
        self.log.appendPlainText(message)

    def show_result(self, success: bool, message: str):
        self.result.setText(f"{'Success' if success else 'Stopped'} · {message}")
