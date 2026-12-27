"""The window: jobs, log and program. It shows what `tray_text` says and hands every wish to `app`."""

import html
import os
import platform

from PySide6.QtCore import Qt, QTimer, qVersion
from PySide6.QtGui import QFontMetrics, QGuiApplication, QPainter, QPalette
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMenu,
    QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QTabWidget, QToolButton, QVBoxLayout, QWidget)

from rclone_bisync_manager import status_protocol as sp
from rclone_bisync_manager import tray_text
from rclone_bisync_manager.tray_watch import version

COLOURS = {     # on light, on dark
    "bad": ("#c01c28", "#ff7b7b"), "wait": ("#9a5b00", "#f5c211"), "run": ("#1a5fb4", "#78aeed"),
    "queue": ("#1a5fb4", "#78aeed"), "new": ("#5e5c64", "#c0bfbc"), "ok": ("#1f7a4d", "#57e389")}


def is_dark(widget):
    return widget.palette().color(QPalette.ColorRole.Window).lightness() < 128


def label(text="", wrap=True, bold=False, dim=False, bigger=1.0, select=False):
    x = QLabel(text)
    x.setTextFormat(Qt.TextFormat.PlainText)        # names of jobs and files are never markup
    x.setWordWrap(wrap)
    if bold or bigger != 1.0:
        font = x.font()
        font.setBold(bold)
        font.setPointSizeF(font.pointSizeF() * bigger)
        x.setFont(font)
    if dim:
        palette = x.palette()
        colour = palette.color(QPalette.ColorRole.WindowText)
        colour.setAlpha(175)
        palette.setColor(QPalette.ColorRole.WindowText, colour)
        x.setPalette(palette)
    if select:
        x.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                  | Qt.TextInteractionFlag.TextSelectableByKeyboard)
    return x


class Name(QLabel):
    """A job's name. Too long a one is shortened in the middle, never the window widened; the tip has it all."""

    def __init__(self, text):
        super().__init__(text)
        self.setTextFormat(Qt.TextFormat.PlainText)
        font = self.font()
        font.setBold(True)
        self.setFont(font)

    def minimumSizeHint(self):
        size = super().minimumSizeHint()
        size.setWidth(min(size.width(), self.fontMetrics().height() * 14))
        return size

    def paintEvent(self, event):
        space = self.contentsRect()
        shown = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideMiddle, space.width())
        self.setToolTip(html.escape(self.text()) if shown != self.text() else "")
        QPainter(self).drawText(space, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shown)


def button(text, action, tip=None):
    b = QPushButton(text.replace("&", "&&"))
    b.setAutoDefault(False)
    b.clicked.connect(lambda: action())
    if tip:
        b.setToolTip(tip)
    return b


class Card(QFrame):
    """One job."""

    def __init__(self, app, job):
        super().__init__()
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.job = job
        self.setAccessibleName(f"{job.key}: {job.title}")
        grid = QGridLayout(self)
        grid.setColumnStretch(1, 1)
        sign = label(tray_text.SYMBOLS[job.state], wrap=False, bigger=1.3)
        sign.setStyleSheet(f"color: {COLOURS[job.state][is_dark(app.window or self)]}")
        sign.setFixedWidth(sign.fontMetrics().height() * 3 // 2)
        sign.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        grid.addWidget(sign, 0, 0, Qt.AlignmentFlag.AlignTop)
        head = QHBoxLayout()
        top = Qt.AlignmentFlag.AlignTop
        head.addWidget(Name(job.key), 0, top)
        head.addWidget(label(job.title, wrap=False), 0, top)
        head.addStretch(1)
        trouble = job.state in tray_text.NEEDS_USER
        when = label(job.when, wrap=trouble, dim=True)
        if not trouble:
            head.addWidget(when, 0, top)
        grid.addLayout(head, 0, 1)
        if job.text:
            grid.addWidget(label(tray_text.breakable(job.text)), 1, 1)
        if trouble:
            grid.addWidget(when, 2, 1)
        elif job.local:
            grid.addWidget(label(tray_text.breakable(f"{job.local}  ↔  {job.remote}"), dim=True), 2, 1)
        row = QHBoxLayout()
        for action, text in job.actions:
            row.addWidget(button(text, lambda a=action: app.act(job.key, a)))
        row.addStretch()
        row.addWidget(button("Log", lambda: app.window.show_log(job.key)))
        more = QToolButton()
        more.setText("More")
        more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        more.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.menu = QMenu(more)
        if job.local:
            self.menu.addAction("Open folder", lambda: app.open(job.local))
        if job.backups:
            self.menu.addAction("Open kept old versions", lambda: app.open(job.backups))
        self.menu.addAction("Change time or folders (config file)", app.open_config)
        self.menu.addAction("Resync…", lambda: app.act(job.key, "resync"))
        more.setMenu(self.menu)
        row.addWidget(more)
        grid.addLayout(row, 3, 1)


class Window(QMainWindow):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.cards = {}
        self.marked = None
        self.question = None
        self.setWindowTitle("rclone bisync manager")
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.setCentralWidget(self.tabs)
        self._jobs_page()
        self._log_page()
        self._program_page()
        self.tabs.currentChanged.connect(lambda _: self.read_log(True))
        self.fit()

    def fit(self):
        """A size that suits the text size, within the screen."""
        em = QFontMetrics(self.font()).height()
        room = (self.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        self.resize(min(em * 43, room.width()), min(em * 32, room.height() - 40))

    # -- jobs
    def _jobs_page(self):
        page = QWidget()
        self.jobs_box = QVBoxLayout(page)
        top = QHBoxLayout()
        self.head = label(bold=True, bigger=1.35)
        top.addWidget(self.head, 1)
        self.sync_all = button("Sync all now", self.app.sync_all)
        top.addWidget(self.sync_all)
        self.jobs_box.addLayout(top)
        self.notice = QFrame()
        self.notice.setFrameShape(QFrame.Shape.StyledPanel)
        box = QVBoxLayout(self.notice)
        self.notice_text = label(select=True)
        box.addWidget(self.notice_text)
        row = QHBoxLayout()
        self.notice_buttons = {
            "start": button("Start the daemon", self.app.start_daemon),
            "config": button("Open config file", self.app.open_config),
            "reload": button("Reload config", self.app.reload)}
        for b in self.notice_buttons.values():
            row.addWidget(b)
        row.addStretch()
        box.addLayout(row)
        self.jobs_box.addWidget(self.notice)
        self.jobs_box.addStretch()
        self.no_icon = label("This desktop shows no tray icon, so closing the window ends this program. The daemon goes on "
                             "syncing. On GNOME the extension \"AppIndicator and KStatusNotifierItem Support\" "
                             "shows the icon.", dim=True)
        self.jobs_box.addWidget(self.no_icon)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setFrameShape(QFrame.Shape.NoFrame)
        self.area.setWidget(page)
        self.tabs.addTab(self.area, "Jobs")

    def show_status(self, watch, jobs, icon_shown, afresh=False):
        status = watch.status
        self.head.setText(tray_text.headline(status, jobs, watch.starting))
        text, offered = tray_text.notice(status, watch.start_error, watch.starting)
        self.notice.setVisible(bool(text or offered))
        self.notice_text.setText(text)
        self.notice_text.setVisible(bool(text))
        for name, b in self.notice_buttons.items():
            b.setVisible(name in offered)
        self.sync_all.setVisible(bool(jobs) and not (status or {}).get(sp.SHUTTING_DOWN))
        self.no_icon.setVisible(not icon_shown)
        if list(self.cards) != [j.key for j in jobs] or afresh:
            for slot, _ in self.cards.values():     # another order: all anew, for the Tab key and screen readers
                self.jobs_box.removeWidget(slot)
                slot.hide()
                slot.deleteLater()
            self.cards = {}
            for place, job in enumerate(jobs, 2):       # after the head and the notice
                slot = QWidget()
                QVBoxLayout(slot).setContentsMargins(0, 0, 0, 0)
                self.jobs_box.insertWidget(place, slot)
                self.cards[job.key] = (slot, None)
        for job in jobs:
            slot, card = self.cards[job.key]
            if card is not None and (card.job == job or card.menu.isVisible()):
                continue        # nothing new, or under the user's hand: the next look does it
            had_focus = None
            if card is not None:
                focus = self.focusWidget()
                had_focus = focus.text() if focus in card.findChildren(QPushButton) else None
                slot.layout().removeWidget(card)
                card.hide()
                card.deleteLater()
            new = Card(self.app, job)
            slot.layout().addWidget(new)
            self.cards[job.key] = (slot, new)
            self._mark(new)
            for b in new.findChildren(QPushButton) if had_focus else ():
                if b.text() == had_focus:
                    b.setFocus()
        self._show_program(watch, icon_shown)
        self.read_log()
        QTimer.singleShot(0, self._smallest)

    def _smallest(self):
        """No narrower than the cards: their buttons are not to be cut off."""
        room = (self.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        page = self.area.widget().minimumSizeHint().width() + self.area.verticalScrollBar().sizeHint().width()
        self.setMinimumSize(min(page, room.width()), min(QFontMetrics(self.font()).height() * 16, room.height()))

    def _mark(self, card):
        marked = card.job.key == self.marked
        card.setLineWidth(3 if marked else 1)
        card.setFrameShape(QFrame.Shape.Box if marked else QFrame.Shape.StyledPanel)

    def show_job(self, key):
        """Bring a job into view and frame it for a while."""
        self.tabs.setCurrentIndex(0)
        self.marked = key
        for _, card in self.cards.values():
            self._mark(card)
        if key in self.cards:
            QTimer.singleShot(0, lambda: key in self.cards and self.area.ensureWidgetVisible(self.cards[key][0]))

        def unmark():
            if self.marked == key:
                self.marked = None
                for _, card in self.cards.values():
                    self._mark(card)
        QTimer.singleShot(8000, unmark)

    # -- log
    def _log_page(self):
        page = QWidget()
        box = QVBoxLayout(page)
        row = QHBoxLayout()
        self.which = QComboBox()
        self.which.addItem("What the program did", sp.LOG_FILE_LOCATION)
        self.which.addItem("What rclone said", sp.RCLONE_LOG_LOCATION)
        self.which.currentIndexChanged.connect(lambda _: self.read_log(True))
        self.only = QLineEdit()
        self.only.setPlaceholderText("Only lines with …")
        self.only.setClearButtonEnabled(True)
        self.only.textChanged.connect(lambda _: self.read_log(True))
        row.addWidget(self.which)
        row.addWidget(self.only, 1)
        row.addWidget(button("Open folder", lambda: self.app.open(os.path.dirname(self._log_file() or ""))))
        box.addLayout(row)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        font = self.log.font()
        font.setFamilies(["monospace"])
        self.log.setFont(font)
        box.addWidget(self.log)
        self.log_seen = None
        self.tabs.addTab(page, "Log")

    def _log_file(self):
        return (self.app.watch.status or self.app.last_status or {}).get(self.which.currentData())

    def read_log(self, anew=False):
        if self.tabs.currentIndex() != 1 or not self.isVisible():
            return
        path = self._log_file()
        try:
            s = os.stat(path)
            seen = (path, s.st_size, s.st_mtime_ns)
        except (OSError, TypeError):
            seen = (path, None, None)
        if seen == self.log_seen and not anew:
            return
        self.log_seen = seen
        if seen[1] is None:
            text = (f"There is no log file {path} yet." if path else "The daemon has not said where its log is."
                    if not self.app.watch.status else "rclone has no log file of its own. What it said is in "
                    "\"What the program did\"; redirect_rclone_log_output in the config file changes that.")
        else:
            text = tray_text.tail(path)
            word = self.only.text().strip().lower()
            if word:
                text = "\n".join(line for line in text.splitlines() if word in line.lower()) \
                    or f"No line with \"{self.only.text().strip()}\" in the last part of this log. It does not name the files that were copied."
        bar = self.log.verticalScrollBar()
        at_end, place = bar.value() >= bar.maximum() - 2, bar.value()
        self.log.setPlainText(text)
        bar.setValue(bar.maximum() if at_end or anew else place)

    def show_log(self, key):
        self.which.setCurrentIndex(0)
        self.only.setText(key)
        self.tabs.setCurrentIndex(1)
        self.read_log(True)

    # -- program
    def _program_page(self):
        page = QWidget()
        form = QFormLayout(page)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setVerticalSpacing(14)

        def line(name, *buttons):
            text = label(select=True)
            box = QVBoxLayout()
            box.addWidget(text)
            if buttons:
                row = QHBoxLayout()
                for b in buttons:
                    row.addWidget(b)
                row.addStretch()
                box.addLayout(row)
            form.addRow(label(name, wrap=False, bold=True), box)
            return text
        self.start, self.stop = (button("Start", self.app.start_daemon), button("Stop…", self.app.stop_daemon))
        self.reload_button = button("Reload config", self.app.reload)
        self.daemon_line = line("Daemon", self.start, self.stop)
        self.version_line = line("Version", button("Copy details", self._copy_details,
                                                   "For a question to somebody else: versions, state and paths"))
        self.config_line = line("Config file", button("Open", self.app.open_config),
                                button("Open folder", lambda: self.app.open(os.path.dirname(self.app.config_file()))),
                                self.reload_button)
        self.log_line = line("Log file", button("Read", lambda: self.show_log("")),
                             button("Open folder", lambda: self.app.open(os.path.dirname(self.log_line.text()))))
        self.icon_line = line("This window", button("Quit window and icon", self.app.quit,
                                                    "The daemon goes on syncing."))
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setWidget(page)
        self.tabs.addTab(area, "Program")

    def _copy_details(self):
        QGuiApplication.clipboard().setText(tray_text.details(
            self.app.watch.status, self.app.watch.start_error, version(), self.app.config_file(),
            f"{platform.platform()}, Python {platform.python_version()}, Qt {qVersion()}, {QGuiApplication.platformName()}"))
        self.statusBar().showMessage("Copied: versions, state and the paths of config and log file.", 10000)

    def _show_program(self, watch, icon_shown):
        status = watch.status or {}
        running = bool(status)
        ending = bool(status.get(sp.SHUTTING_DOWN))
        self.daemon_line.setText("It is starting." if watch.starting and not running else
                                 "It is stopping." if ending else
                                 f"It runs in the background (process {status.get(sp.PID)}) and does the syncing." if running
                                 else "It is not running, so nothing is synced.")
        self.start.setVisible(not running and not watch.starting)
        self.stop.setVisible(running and not ending)
        self.reload_button.setVisible(running and not ending)
        mine, its = version(), status.get(sp.VERSION)
        self.version_line.setText(mine if its in (None, mine) else
                                  f"{mine}, but the running daemon is {its}. Stop and start it to use the new one.")
        self.config_line.setText(self.app.config_file())
        self.log_line.setText((self.app.last_status or {}).get(sp.LOG_FILE_LOCATION) or "Known once the daemon runs.")
        self.icon_line.setText("Closing the window leaves the icon." if icon_shown else
                               "No icon is shown, so closing the window ends this program.")

    # -- questions
    def ask(self, question, on_yes):
        """Cancel is the default. Without a yes-label it only tells."""
        if self.question is not None:
            self.question.close()
        d = self.question = QDialog(self)
        d.setWindowTitle("rclone bisync manager")
        d.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box = QVBoxLayout(d)
        box.setSpacing(12)
        box.addWidget(label(tray_text.breakable(question.title), bold=True, bigger=1.2))
        box.addWidget(label(tray_text.breakable(question.text)))
        names = tray_text.name_lines(question.names)
        em = QFontMetrics(self.font()).height()
        if names:
            view = QPlainTextEdit("\n".join(names))
            view.setReadOnly(True)
            view.setTabChangesFocus(True)
            view.setMinimumHeight(min(12, len(names) + 1) * em * 5 // 4)
            box.addWidget(view, 1)
        else:
            box.addStretch()
        row = QHBoxLayout()
        row.addStretch()
        no = QPushButton("Cancel" if question.yes else "Close")
        no.clicked.connect(d.reject)
        row.addWidget(no)
        if question.yes:
            yes = button(question.yes, d.accept)
            if question.destructive:
                yes.setStyleSheet("QPushButton { background: #c01c28; color: white; padding: 4px 12px; border-radius: 4px }"
                                  "QPushButton:focus { border: 2px solid palette(highlight) }")
            row.addWidget(yes)
        box.addLayout(row)
        no.setAutoDefault(True)
        no.setDefault(True)
        no.setFocus()

        def done(result):
            if self.question is d:
                self.question = None
            if result == QDialog.DialogCode.Accepted:
                on_yes()
        d.finished.connect(done)
        d.resize(em * 36, max(box.totalHeightForWidth(em * 36), 1))
        d.open()

    def closeEvent(self, event):
        event.ignore()
        self.app.window_closed()
