#!/usr/bin/env python3
"""Video Translator - desktop app (PySide6).

Start it with VideoTranslator.bat or the desktop shortcut that setup.bat creates.
"""
import logging
import os
import re
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG_DIR = ROOT / "logs"
LOG_DIR.mkdir(exist_ok=True)
if sys.stdout is None or sys.stderr is None:  # pythonw.exe has no console
    _console = open(LOG_DIR / "console.log", "w", encoding="utf-8", buffering=1)
    sys.stdout = sys.stdout or _console
    sys.stderr = sys.stderr or _console

from PySide6.QtCore import QObject, Qt, QThread, QUrl, Signal, Slot  # noqa: E402
from PySide6.QtGui import QDesktopServices, QIcon  # noqa: E402
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox,  # noqa: E402
                               QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                               QLineEdit, QListWidget, QMainWindow, QMessageBox, QPlainTextEdit,
                               QProgressBar, QPushButton, QRadioButton, QSpinBox, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

sys.path.insert(0, str(ROOT))
from translator import hardware, video  # noqa: E402
from translator.common import Cancelled  # noqa: E402
from translator.languages import LANG_LABELS, LANG_NAMES, SOURCES, TARGETS  # noqa: E402
from translator.llm import ModelMissing, Ollama, OllamaError  # noqa: E402
from translator.pipeline import MEDIA_EXT, Job, Pipeline  # noqa: E402
from translator.settings import Settings  # noqa: E402
from translator.subtitles import Cue  # noqa: E402

APP_NAME = "Video Translator"
WHISPER_MODELS = [
    ("tiny", "fastest, least accurate"), ("base", "very fast"), ("small", "fast, good"),
    ("medium", "slower, better"), ("large-v3-turbo", "best on an NVIDIA GPU"),
    ("large-v3", "most accurate, slowest")]
LLM_SUGGESTIONS = [
    ("qwen3:1.7b", "1.4 GB - PCs with little memory"), ("qwen3:4b", "2.6 GB - 8 GB RAM"),
    ("qwen3:8b", "5.2 GB - 16 GB RAM or an 8 GB GPU"), ("qwen3:14b", "9.3 GB - GPU with 12+ GB"),
    ("qwen3:30b", "19 GB - 32 GB RAM or a 24 GB GPU")]
VIDEO_FILTER = ("Videos and audio (" + " ".join(f"*{e}" for e in sorted(MEDIA_EXT)) + ");;"
                "Subtitle files (*.srt);;All files (*)")
TEXT_FILTER = "Text files (*.txt);;All files (*)"


# ============================================================================ background work
_current = {"worker": None}


def emit_log(msg):
    """Pipeline log callback: forwards to whichever window started the running task."""
    logging.info(msg)
    w = _current["worker"]
    if w is not None:
        w.log.emit(str(msg))


def emit_progress(frac, msg=""):
    w = _current["worker"]
    if w is not None:
        w.progress.emit(float(frac), str(msg))


class Worker(QObject):
    progress = Signal(float, str)
    log = Signal(str)
    done = Signal(object)
    failed = Signal(object)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    @Slot()
    def run(self):
        try:
            result = self.fn()
        except BaseException as e:  # noqa: BLE001 - every error is reported in the window
            if not isinstance(e, Cancelled):
                logging.exception("Background task failed")
            self.failed.emit(e)
        else:
            self.done.emit(result)


class Runner(QObject):
    """Runs one background task at a time; results arrive in the GUI thread."""

    def __init__(self, parent):
        super().__init__(parent)
        self.thread = self.worker = self.callbacks = None

    def busy(self):
        return self.thread is not None

    def start(self, fn, on_done, on_failed, on_progress=None, on_log=None):
        self.thread, self.worker = QThread(), Worker(fn)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        if on_progress:
            self.worker.progress.connect(on_progress)
        if on_log:
            self.worker.log.connect(on_log)
        self.worker.done.connect(self._done)
        self.worker.failed.connect(self._failed)
        self.callbacks = (on_done, on_failed)
        _current["worker"] = self.worker
        self.thread.start()

    def _stop(self):
        callbacks = self.callbacks
        self.thread.quit()
        self.thread.wait()
        if _current["worker"] is self.worker:
            _current["worker"] = None
        self.thread = self.worker = self.callbacks = None
        return callbacks

    @Slot(object)
    def _done(self, result):
        self._stop()[0](result)

    @Slot(object)
    def _failed(self, err):
        self._stop()[1](err)


def open_folder(path):
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


# ============================================================================ model download
class DownloadDialog(QDialog):
    def __init__(self, parent, settings, model):
        super().__init__(parent)
        self.setWindowTitle(f"Downloading {model}")
        self.setMinimumWidth(460)
        self.model = model
        self.cancel = threading.Event()
        self.label = QLabel(f"Downloading the translation model {model} ...")
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.cancel.set)
        lay = QVBoxLayout(self)
        lay.addWidget(self.label)
        lay.addWidget(self.bar)
        lay.addWidget(cancel, alignment=Qt.AlignmentFlag.AlignRight)
        client = Ollama(settings.ollama_host)

        def task():
            client.ensure_running()
            client.pull(model, progress=emit_progress, cancel=self.cancel)

        self.runner = Runner(self)
        self.runner.start(task, self._done, self._failed, on_progress=self._progress)

    @Slot(float, str)
    def _progress(self, frac, status):
        if frac >= 0:
            self.bar.setValue(int(frac * 1000))
        self.label.setText(f"{self.model}: {status}")

    def _done(self, _):
        self.accept()

    def _failed(self, err):
        if not isinstance(err, Cancelled):
            QMessageBox.warning(self, APP_NAME, f"Download failed:\n{err}")
        self.reject()

    def reject(self):
        if self.runner.busy():  # still downloading: ask it to stop, close when it has
            self.cancel.set()
            return
        super().reject()


# ============================================================================ settings
class SettingsDialog(QDialog):
    def __init__(self, parent, settings):
        super().__init__(parent)
        self.s = settings
        self.setWindowTitle("Settings")
        self.setMinimumWidth(600)
        rec = settings.recommended if settings.recommended.get("hw") else hardware.recommend()
        self.rec = rec

        hw = QLabel(f"<b>This PC:</b> {hardware.describe(rec['hw'])}<br>"
                    f"<b>Recommended:</b> translation model <b>{rec['llm_model']}</b>, "
                    f"speech model <b>{rec['whisper_model']}</b> on the {rec['whisper_device'].upper()}<br>"
                    + "<br>".join(f"<small>{r}</small>" for r in rec["reasons"]))
        hw.setWordWrap(True)

        self.llm = QComboBox()
        self.llm.setEditable(True)
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.refresh_models)
        download = QPushButton("Download...")
        download.clicked.connect(self.download_model)
        llm_row = QHBoxLayout()
        llm_row.addWidget(self.llm, 1)
        llm_row.addWidget(refresh)
        llm_row.addWidget(download)
        self.llm_note = QLabel()
        self.llm_note.setWordWrap(True)

        self.whisper = QComboBox()
        for name, note in WHISPER_MODELS:
            self.whisper.addItem(f"{name}  ({note})", name)
        self.device = QComboBox()
        for d, label in (("auto", "Automatic"), ("cpu", "CPU"), ("cuda", "NVIDIA GPU (CUDA)")):
            self.device.addItem(label, d)
        self.beam = QSpinBox()
        self.beam.setRange(1, 5)
        self.beam.setToolTip("1 = fastest, 5 = most accurate")
        self.batch = QSpinBox()
        self.batch.setRange(1, 30)
        self.batch.setToolTip("Lines per translation request. Larger is a little faster; "
                              "smaller is safer with small models.")

        self.glossary = QLineEdit()
        browse = QPushButton("Browse...")
        browse.clicked.connect(self.browse_glossary)
        edit = QPushButton("Edit")
        edit.clicked.connect(self.edit_glossary)
        gl_row = QHBoxLayout()
        gl_row.addWidget(self.glossary, 1)
        gl_row.addWidget(browse)
        gl_row.addWidget(edit)

        self.encoder = QComboBox()
        self.encoder.addItem("Automatic (fastest that works)", "auto")
        for enc, name in video.ENCODER_NAMES.items():
            self.encoder.addItem(name, enc)
        self.encoder_note = QLabel()
        self.host = QLineEdit()

        form = QFormLayout()
        form.addRow(hw)
        form.addRow("Translation model:", llm_row)
        form.addRow("", self.llm_note)
        form.addRow("Speech model (Whisper):", self.whisper)
        form.addRow("Speech device:", self.device)
        form.addRow("Speech accuracy (beam size):", self.beam)
        form.addRow("Lines per request:", self.batch)
        form.addRow("Glossary file:", gl_row)
        form.addRow("Video encoder (burn-in):", self.encoder)
        form.addRow("", self.encoder_note)
        form.addRow("Ollama address:", self.host)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        reset = buttons.addButton("Use recommended", QDialogButtonBox.ButtonRole.ResetRole)
        reset.clicked.connect(self.use_recommended)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(buttons)

        self.load(settings)
        self.refresh_models()
        self.check_encoders()

    def load(self, s):
        self.llm.setCurrentText(s.llm_model)
        self._select(self.whisper, s.whisper_model)
        self._select(self.device, s.whisper_device)
        self.beam.setValue(int(s.whisper_beam_size))
        self.batch.setValue(int(s.batch_size))
        self.glossary.setText(s.glossary)
        self._select(self.encoder, s.video_encoder)
        self.host.setText(s.ollama_host)

    @staticmethod
    def _select(combo, data):
        i = combo.findData(data)
        if i < 0 and combo.isEditable():
            combo.setCurrentText(data)
        else:
            combo.setCurrentIndex(max(i, 0))

    def use_recommended(self):
        self.llm.setCurrentText(self.rec["llm_model"])
        self._select(self.whisper, self.rec["whisper_model"])
        self._select(self.device, "auto")
        self.beam.setValue(self.rec["whisper_beam_size"])

    def refresh_models(self):
        current = self.llm.currentText()
        self.llm.clear()
        client = Ollama(self.host.text() or self.s.ollama_host)
        try:
            client.ensure_running(wait=10)
            models = client.list_models()
        except OllamaError as e:
            self.llm_note.setText(f"<small>{e}</small>")
            self.llm.setCurrentText(current)
            return
        for m in models:
            star = "  (recommended)" if m["name"] == self.rec["llm_model"] else ""
            self.llm.addItem(f"{m['name']}{star}", m["name"])
        self.llm.setCurrentText(current)
        i = self.llm.findData(current)
        if i >= 0:
            self.llm.setCurrentIndex(i)
        names = ", ".join(m["name"] for m in models) or "none"
        self.llm_note.setText(f"<small>Downloaded: {names}. Use Download... to get another model.</small>")

    def selected_model(self):
        i = self.llm.currentIndex()
        if i >= 0 and self.llm.itemText(i) == self.llm.currentText():
            return self.llm.itemData(i) or self.llm.currentText().strip()
        return self.llm.currentText().split("  (")[0].strip()

    def download_model(self):
        items = [f"{name}  -  {note}" for name, note in LLM_SUGGESTIONS]
        default = next((i for i, (n, _) in enumerate(LLM_SUGGESTIONS) if n == self.rec["llm_model"]), 2)
        choice, ok = QInputDialog.getItem(self, "Download a translation model",
                                          "Model (or type any Ollama model name):", items, default, True)
        if not ok or not choice.strip():
            return
        model = choice.split("  -  ")[0].strip()
        if DownloadDialog(self, self.s, model).exec() == QDialog.DialogCode.Accepted:
            self.llm.setCurrentText(model)
            self.refresh_models()
            self.llm.setCurrentText(model)

    def browse_glossary(self):
        path, _ = QFileDialog.getOpenFileName(self, "Glossary file", str(ROOT), "Glossary (*.tsv *.txt);;All files (*)")
        if path:
            self.glossary.setText(path)

    def edit_glossary(self):
        p = Path(self.glossary.text() or "glossary.tsv")
        p = p if p.is_absolute() else ROOT / p
        if not p.exists():
            p.write_text("en | ja | zh-TW\n", encoding="utf-8")
        os.startfile(str(p)) if os.name == "nt" else open_folder(p)

    def check_encoders(self):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            ok = video.working_encoders()
            self.encoder_note.setText("<small>Working on this PC: " +
                                      ", ".join(video.ENCODER_NAMES[e] for e in ok) + "</small>")
        except RuntimeError as e:
            self.encoder_note.setText(f"<small>{e}</small>")
        finally:
            QApplication.restoreOverrideCursor()

    def accept(self):
        s = self.s
        s.llm_model = self.selected_model() or s.llm_model
        s.whisper_model = self.whisper.currentData()
        s.whisper_device = self.device.currentData()
        s.whisper_beam_size = self.beam.value()
        s.batch_size = self.batch.value()
        s.glossary = self.glossary.text().strip()
        s.video_encoder = self.encoder.currentData()
        s.ollama_host = self.host.text().strip() or "http://localhost:11434"
        s.save()
        super().accept()


# ============================================================================ review
def _fmt(t):
    h, rem = divmod(max(0.0, t), 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02}:{s:06.3f}"


def _parse(text):
    m = re.fullmatch(r"\s*(?:(\d+):)?(\d{1,2}):(\d{1,2}(?:\.\d+)?)\s*", text)
    if not m:
        raise ValueError(text)
    return int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


class ReviewDialog(QDialog):
    """Edit timing and text of every subtitle before the files are written."""

    def __init__(self, parent, prep, pipeline):
        super().__init__(parent)
        self.prep, self.pipeline = prep, pipeline
        job = prep.job
        self.translated = (prep.src_lang or "src") != job.tgt
        self.setWindowTitle(f"Review subtitles - {job.path.name}")
        self.resize(1100, 700)

        info = QLabel(f"{len(prep.cues)} subtitles. Double-click a cell to edit it. Times are h:mm:ss.sss. "
                      "Select rows and press <i>Translate again</i> to get a new translation.")
        info.setWordWrap(True)
        self.table = QTableWidget(len(prep.cues), 4)
        src_name = LANG_NAMES.get(prep.src_lang, "Original")
        self.table.setHorizontalHeaderLabels(["Start", "End", f"Original ({src_name})",
                                              f"Translation ({LANG_NAMES[job.tgt]})"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setWordWrap(True)
        header = self.table.horizontalHeader()
        time_w = self.table.fontMetrics().horizontalAdvance("0:00:00.000") + 28
        for col in (0, 1):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            self.table.setColumnWidth(col, time_w)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        for r, c in enumerate(prep.cues):
            for col, text in enumerate((_fmt(c.start), _fmt(c.end), c.src, c.tgt)):
                self.table.setItem(r, col, QTableWidgetItem(text))
        if not self.translated:
            self.table.setColumnHidden(2, True)
        self.table.resizeRowsToContents()

        self.status = QLabel()
        self.again = QPushButton("Translate again")
        self.again.setEnabled(self.translated)
        self.again.clicked.connect(self.retranslate)
        skip = QPushButton("Skip this file")
        skip.clicked.connect(self.reject)
        self.save = QPushButton("Save")
        self.save.setDefault(True)
        self.save.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addWidget(self.again)
        row.addWidget(self.status, 1)
        row.addWidget(skip)
        row.addWidget(self.save)
        lay = QVBoxLayout(self)
        lay.addWidget(info)
        lay.addWidget(self.table, 1)
        lay.addLayout(row)
        self.runner = Runner(self)

    def retranslate(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        if not rows:
            self.status.setText("Select one or more rows first.")
            return
        texts = [self.table.item(r, 2).text() for r in rows]
        src, tgt = self.prep.src_lang, self.prep.job.tgt
        self._busy(True, f"Translating {len(rows)} line(s) ...")
        self._rows = rows
        self.runner.start(lambda: self.pipeline.retranslate(texts, src, tgt), self._retranslated,
                          self._failed)

    def _retranslated(self, out):
        for r, t in zip(self._rows, out):
            self.table.item(r, 3).setText(t)
        self.table.resizeRowsToContents()
        self._busy(False, f"Translated {len(out)} line(s) again.")

    def _failed(self, err):
        self._busy(False, "")
        QMessageBox.warning(self, APP_NAME, str(err))

    def _busy(self, busy, msg):
        self.again.setEnabled(not busy)
        self.save.setEnabled(not busy)
        self.status.setText(msg)

    def cues(self):
        out = []
        for r, old in enumerate(self.prep.cues):
            start = _parse(self.table.item(r, 0).text())
            end = _parse(self.table.item(r, 1).text())
            if end <= start:
                raise ValueError(f"row {r + 1}: the end time must be after the start time")
            out.append(Cue(start, end, self.table.item(r, 2).text().strip(),
                           self.table.item(r, 3).text().strip(), old.sid))
        return out

    def accept(self):
        try:
            self.prep.cues = self.cues()
        except ValueError as e:
            QMessageBox.warning(self, APP_NAME, f"Please fix the time: {e}")
            return
        super().accept()

    def reject(self):
        if not self.runner.busy():
            super().reject()


# ============================================================================ main window
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = Settings.load()
        self.setWindowTitle(APP_NAME)
        icon = ROOT / "assets" / "app.png"
        if icon.exists():
            self.setWindowIcon(QIcon(str(icon)))
        self.setAcceptDrops(True)
        self.cancel = threading.Event()
        self.pipeline = None
        self.runner = Runner(self)
        self.queue, self.outputs, self.failures = [], [], []
        self.total = 0
        self._build()
        self._restore()
        self._mode_changed()
        self._update_summary()

    # ------------------------------------------------------------------ layout
    def _build(self):
        central = QWidget()
        self.setCentralWidget(central)
        lay = QVBoxLayout(central)

        # 1. files
        g1 = QGroupBox("1. What to translate")
        self.rb_video = QRadioButton("Video / audio / .srt subtitles")
        self.rb_text = QRadioButton("Text file")
        self.mode = QButtonGroup(self)
        self.mode.addButton(self.rb_video)
        self.mode.addButton(self.rb_text)
        self.rb_video.toggled.connect(self._mode_changed)
        self.files = QListWidget()
        self.files.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.files.setMinimumHeight(90)
        self.files.setToolTip("You can also drag files from Explorer into this window.")
        add = QPushButton("Add files...")
        add.clicked.connect(self.add_files)
        remove = QPushButton("Remove")
        remove.clicked.connect(lambda: [self.files.takeItem(self.files.row(i)) for i in self.files.selectedItems()])
        clear = QPushButton("Clear")
        clear.clicked.connect(self.files.clear)
        side = QVBoxLayout()
        for b in (add, remove, clear):
            side.addWidget(b)
        side.addStretch(1)
        grid1 = QGridLayout(g1)
        modes = QHBoxLayout()
        modes.addWidget(self.rb_video)
        modes.addWidget(self.rb_text)
        modes.addStretch(1)
        modes.addWidget(QLabel("<small>Tip: drag files into this window</small>"))
        grid1.addLayout(modes, 0, 0, 1, 2)
        grid1.addWidget(self.files, 1, 0)
        grid1.addLayout(side, 1, 1)

        # 2. languages
        g2 = QGroupBox("2. Languages")
        self.src = QComboBox()
        for code in SOURCES:
            self.src.addItem(LANG_LABELS[code], code)
        self.tgt = QComboBox()
        for code in TARGETS:
            self.tgt.addItem(LANG_LABELS[code], code)
        swap = QPushButton("⇄")
        swap.setFixedWidth(36)
        swap.setToolTip("Swap languages")
        swap.clicked.connect(self.swap_languages)
        row2 = QHBoxLayout(g2)
        row2.addWidget(QLabel("From:"))
        row2.addWidget(self.src, 1)
        row2.addWidget(swap)
        row2.addWidget(QLabel("To:"))
        row2.addWidget(self.tgt, 1)

        # 3. output
        g3 = QGroupBox("3. Output")
        self.rb_file = QRadioButton("Subtitle file only (.ass + .srt) - fast, can be edited later")
        self.rb_burn = QRadioButton("Burn into a new video (.mp4) - re-encodes the video, takes longer")
        self.burn_group = QButtonGroup(self)
        self.burn_group.addButton(self.rb_file)
        self.burn_group.addButton(self.rb_burn)
        self.cb_bilingual = QCheckBox("Two languages (original above the translation)")
        self.cb_review = QCheckBox("Review and edit the subtitles before saving")
        self.cb_txt = QCheckBox("Text (.txt)")
        self.cb_docx = QCheckBox("Word (.docx)")
        self.rb_same = QRadioButton("Same folder as the input")
        self.rb_custom = QRadioButton("Folder:")
        self.out_group = QButtonGroup(self)
        self.out_group.addButton(self.rb_same)
        self.out_group.addButton(self.rb_custom)
        self.out_dir = QLineEdit()
        browse = QPushButton("Browse...")
        browse.clicked.connect(self.browse_out)
        grid3 = QGridLayout(g3)
        grid3.addWidget(self.rb_file, 0, 0, 1, 4)
        grid3.addWidget(self.rb_burn, 1, 0, 1, 4)
        grid3.addWidget(self.cb_bilingual, 2, 0, 1, 4)
        grid3.addWidget(self.cb_review, 3, 0, 1, 4)
        also = QHBoxLayout()
        also.addWidget(QLabel("Also save:"))
        also.addWidget(self.cb_txt)
        also.addWidget(self.cb_docx)
        also.addStretch(1)
        grid3.addLayout(also, 4, 0, 1, 4)
        grid3.addWidget(QLabel("Save to:"), 5, 0)
        grid3.addWidget(self.rb_same, 5, 1)
        grid3.addWidget(self.rb_custom, 6, 1)
        grid3.addWidget(self.out_dir, 6, 2)
        grid3.addWidget(browse, 6, 3)

        # models + run
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        settings_btn = QPushButton("Settings...")
        settings_btn.clicked.connect(self.open_settings)
        row4 = QHBoxLayout()
        row4.addWidget(self.summary, 1)
        row4.addWidget(settings_btn)

        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.status = QLabel("Ready.")
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(3000)
        self.log.setMinimumHeight(140)
        self.open_btn = QPushButton("Open output folder")
        self.open_btn.setEnabled(False)
        self.open_btn.clicked.connect(lambda: open_folder(Path(self.outputs[-1]).parent))
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel_job)
        self.start_btn = QPushButton("Start")
        self.start_btn.setDefault(True)
        self.start_btn.setMinimumWidth(110)
        self.start_btn.clicked.connect(self.start)
        row5 = QHBoxLayout()
        row5.addWidget(self.open_btn)
        row5.addStretch(1)
        row5.addWidget(self.cancel_btn)
        row5.addWidget(self.start_btn)

        for w in (g1, g2, g3):
            lay.addWidget(w)
        lay.addLayout(row4)
        lay.addWidget(self.bar)
        lay.addWidget(self.status)
        lay.addWidget(self.log, 1)
        lay.addLayout(row5)

    # ------------------------------------------------------------------ state
    def _restore(self):
        ui = self.settings.ui
        (self.rb_text if ui.get("mode") == "text" else self.rb_video).setChecked(True)
        self.src.setCurrentIndex(max(0, self.src.findData(ui.get("src", "auto"))))
        self.tgt.setCurrentIndex(max(0, self.tgt.findData(ui.get("tgt", "zh-TW"))))
        (self.rb_burn if ui.get("burn") else self.rb_file).setChecked(True)
        self.cb_bilingual.setChecked(ui.get("bilingual", False))
        self.cb_review.setChecked(ui.get("review", True))
        self.cb_txt.setChecked(ui.get("txt", True))
        self.cb_docx.setChecked(ui.get("docx", True))
        self.out_dir.setText(ui.get("out_dir", ""))
        (self.rb_custom if ui.get("custom_out") and ui.get("out_dir") else self.rb_same).setChecked(True)

    def _save_ui(self):
        self.settings.ui = {
            "mode": "text" if self.rb_text.isChecked() else "video",
            "src": self.src.currentData(), "tgt": self.tgt.currentData(),
            "burn": self.rb_burn.isChecked(), "bilingual": self.cb_bilingual.isChecked(),
            "review": self.cb_review.isChecked(), "txt": self.cb_txt.isChecked(),
            "docx": self.cb_docx.isChecked(), "custom_out": self.rb_custom.isChecked(),
            "out_dir": self.out_dir.text().strip(),
        }
        self.settings.save()

    def _mode_changed(self):
        video_mode = self.rb_video.isChecked()
        for w in (self.rb_file, self.rb_burn, self.cb_bilingual, self.cb_review):
            w.setEnabled(video_mode)
        self.cb_txt.setEnabled(video_mode)
        if not video_mode:
            self.cb_txt.setChecked(True)

    def _update_summary(self):
        s = self.settings
        gl = s.glossary_path()
        self.summary.setText(f"Translation model: <b>{s.llm_model}</b> · Speech model: <b>{s.whisper_model}</b> "
                             f"· Glossary: <b>{gl.name if gl else 'none'}</b>")

    def _set_running(self, running):
        self.start_btn.setEnabled(not running)
        self.cancel_btn.setEnabled(running)

    # ------------------------------------------------------------------ actions
    def add_files(self):
        flt = VIDEO_FILTER if self.rb_video.isChecked() else TEXT_FILTER
        start = self.settings.ui.get("last_dir", str(Path.home()))
        paths, _ = QFileDialog.getOpenFileNames(self, "Choose files", start, flt)
        self._add_paths(paths)

    def _add_paths(self, paths):
        existing = {self.files.item(i).text() for i in range(self.files.count())}
        for p in paths:
            p = str(Path(p))
            if Path(p).is_file() and p not in existing:
                self.files.addItem(p)
                existing.add(p)
                self.settings.ui["last_dir"] = str(Path(p).parent)
        if paths:  # pick the mode that fits the first file
            ext = Path(paths[0]).suffix.lower()
            (self.rb_video if ext in MEDIA_EXT or ext == ".srt" else self.rb_text).setChecked(True)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        self._add_paths([u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()])

    def swap_languages(self):
        src, tgt = self.src.currentData(), self.tgt.currentData()
        if src == "auto":
            return
        self.src.setCurrentIndex(self.src.findData(tgt))
        self.tgt.setCurrentIndex(self.tgt.findData(src))

    def browse_out(self):
        d = QFileDialog.getExistingDirectory(self, "Output folder", self.out_dir.text() or str(Path.home()))
        if d:
            self.out_dir.setText(d)
            self.rb_custom.setChecked(True)

    def open_settings(self):
        if self.runner.busy():
            QMessageBox.information(self, APP_NAME, "Please wait until the current job is finished.")
            return
        if SettingsDialog(self, self.settings).exec() == QDialog.DialogCode.Accepted:
            self.pipeline = None  # rebuilt with the new settings on the next start
            self._update_summary()

    def cancel_job(self):
        self.cancel.set()
        self.status.setText("Cancelling ...")
        self.cancel_btn.setEnabled(False)

    @Slot(str)
    def append_log(self, msg):
        self.log.appendPlainText(msg)

    @Slot(float, str)
    def on_progress(self, frac, msg):
        self.bar.setValue(int(frac * 1000))
        n = self.total - len(self.queue)
        self.status.setText(f"File {n}/{self.total}: {msg}" if self.total > 1 else msg)

    # ------------------------------------------------------------------ jobs
    def start(self):
        paths = [Path(self.files.item(i).text()) for i in range(self.files.count())]
        if not paths:
            QMessageBox.information(self, APP_NAME, "Add one or more files first.")
            return
        missing = [p.name for p in paths if not p.exists()]
        if missing:
            QMessageBox.warning(self, APP_NAME, "These files no longer exist:\n" + "\n".join(missing))
            return
        src, tgt = self.src.currentData(), self.tgt.currentData()
        if src == tgt and self.rb_text.isChecked():
            QMessageBox.information(self, APP_NAME, "The source and target languages are the same.")
            return
        out_dir = None
        if self.rb_custom.isChecked():
            if not self.out_dir.text().strip():
                QMessageBox.information(self, APP_NAME, "Choose an output folder, or save next to the input.")
                return
            out_dir = Path(self.out_dir.text().strip())
        self._save_ui()
        self.cancel.clear()
        if self.pipeline is None:
            self.pipeline = Pipeline(self.settings, log=emit_log, progress=emit_progress, cancel=self.cancel)
        self.job_args = dict(src=src, tgt=tgt, burn=self.rb_burn.isChecked(), bilingual=self.cb_bilingual.isChecked(),
                             txt=self.cb_txt.isChecked(), docx=self.cb_docx.isChecked(), out_dir=out_dir)
        self.queue, self.outputs, self.failures = list(paths), [], []
        self.total = len(paths)
        self.log.clear()
        self._set_running(True)
        self._next()

    def _next(self):
        if self.cancel.is_set() or not self.queue:
            return self._all_done()
        path = self.queue.pop(0)
        job = Job(path=path, **self.job_args)
        self.append_log(f"=== {path.name}  ({self.total - len(self.queue)}/{self.total})")
        self.bar.setValue(0)
        if job.kind == "text":
            self.runner.start(lambda: self.pipeline.run_text(job), self._file_done, self._failed,
                              self.on_progress, self.append_log)
        else:
            self.runner.start(lambda: self.pipeline.prepare(job), self._prepared, self._failed,
                              self.on_progress, self.append_log)

    def _prepared(self, prep):
        if self.cb_review.isChecked() and not self.cancel.is_set():
            self.status.setText("Waiting for your review ...")
            if ReviewDialog(self, prep, self.pipeline).exec() != QDialog.DialogCode.Accepted:
                self.append_log("Skipped: nothing saved for this file.")
                return self._next()
        self.runner.start(lambda: self.pipeline.finish(prep), self._file_done, self._failed,
                          self.on_progress, self.append_log)

    def _file_done(self, outputs):
        self.outputs += [str(p) for p in outputs]
        self.append_log("Saved:\n" + "\n".join(f"  {p}" for p in outputs))
        self.open_btn.setEnabled(True)
        self._next()

    def _failed(self, err):
        if isinstance(err, Cancelled):
            self.append_log("Cancelled.")
            return self._all_done()
        if isinstance(err, ModelMissing):
            self._all_done()
            ask = QMessageBox.question(self, APP_NAME, f"{err}\n\nDownload {err.model} now?")
            if ask == QMessageBox.StandardButton.Yes:
                if DownloadDialog(self, self.settings, err.model).exec() == QDialog.DialogCode.Accepted:
                    QMessageBox.information(self, APP_NAME, "Download finished. Press Start again.")
            return
        self.failures.append(str(err))
        self.append_log(f"Error: {err}")
        if isinstance(err, OllamaError):  # affects every file: stop here
            self._all_done()
            QMessageBox.warning(self, APP_NAME, str(err))
            return
        self._next()

    def _all_done(self):
        self._set_running(False)
        self.queue = []
        if self.cancel.is_set():
            self.status.setText("Cancelled.")
            return
        self.bar.setValue(1000)
        files = len(self.outputs)
        msg = f"Finished: {files} file(s) written" + (f", {len(self.failures)} error(s)." if self.failures else ".")
        self.status.setText(msg)
        self.append_log(msg)

    def closeEvent(self, event):
        if self.runner.busy():
            if QMessageBox.question(self, APP_NAME, "A job is running. Cancel it and quit?") != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.cancel.set()
            self._save_ui()
            if not self.runner.thread.wait(5000):
                # still inside a long model request or ffmpeg run: leave without waiting for it
                logging.info("Quit while a job was still running")
                logging.shutdown()
                os._exit(0)
        self._save_ui()
        event.accept()


def main():
    logging.basicConfig(filename=str(LOG_DIR / "gui.log"), filemode="w", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")

    def excepthook(kind, value, tb):
        logging.error("Unexpected error", exc_info=(kind, value, tb))
        QMessageBox.critical(None, APP_NAME, f"Unexpected error:\n{value}\n\nDetails: {LOG_DIR / 'gui.log'}")

    sys.excepthook = excepthook
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    w = MainWindow()
    w.resize(820, 860)
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
