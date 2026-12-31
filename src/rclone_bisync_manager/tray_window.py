"""The window: jobs, log and program. It shows what `tray_text` says and hands every wish to `app`."""

import html
import os
import platform

from PySide6.QtCore import Qt, QTimer, qVersion
from PySide6.QtGui import QColor, QFontMetrics, QGuiApplication, QPainter, QPalette, QSyntaxHighlighter, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMenu, QPlainTextEdit, QPushButton, QRadioButton, QScrollArea, QSizePolicy, QSplitter, QTabWidget, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
    QWidget)

from rclone_bisync_manager import status_protocol as sp
from rclone_bisync_manager import autostart, runs, tray_runs, tray_text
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


def _one_line(text):
    """A name may hold a line break; in a list it must stay one line."""
    return "".join("\ufffd" if c < " " or c == "\x7f" else c for c in text)


class Errors(QSyntaxHighlighter):
    """Lines marked with ✖ in red."""

    def __init__(self, view):
        super().__init__(view.document())
        self.view = view

    def highlightBlock(self, text):
        if text.startswith("✖"):
            red = QTextCharFormat()
            red.setForeground(QColor(COLOURS["bad"][is_dark(self.view)]))
            self.setFormat(0, len(text), red)


def system():
    return (f"{platform.platform()}, Python {platform.python_version()}, Qt {qVersion()}, "
            f"{QGuiApplication.platformName()}")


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
            commands = job.text.partition("In a terminal:\n")[2]       # for the check file: there to be copied
            grid.addWidget(label(tray_text.breakable(job.text), select=bool(commands)), 1, 1)
        if trouble:
            grid.addWidget(when, 2, 1)
        if job.local:
            grid.addWidget(label(tray_text.breakable(f"{job.local}  ↔  {job.remote}"), dim=True), 3, 1)
        row = QHBoxLayout()
        for action, text in job.actions:
            row.addWidget(button(text, lambda a=action: app.act(job.key, a)))
        if job.text and commands:       # as they are: what is shown has places to break at in it
            row.addWidget(button("Copy commands", lambda: QGuiApplication.clipboard().setText(commands)))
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
        grid.addLayout(row, 4, 1)


class Window(QMainWindow):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.cards = {}
        self.marked = None
        self.marking = QTimer(self, singleShot=True)        # its own: it ends with the window, which a new look builds anew
        self.marking.timeout.connect(self._unmark)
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
        whole, page = QWidget(), QWidget()
        outer = QVBoxLayout(whole)          # what stands on top stays there while the jobs are scrolled
        outer.setContentsMargins(0, 0, 0, 0)
        self.jobs_box = QVBoxLayout(page)
        top = QHBoxLayout()
        self.head = label(bold=True, bigger=1.35)
        top.addWidget(self.head, 1)
        self.sync_all = button("Sync all now", self.app.sync_all)
        top.addWidget(self.sync_all)
        self.pause_all = QPushButton(tray_text.PAUSE_ALL)
        self.pause_all.setAutoDefault(False)
        self.pause_all.setToolTip("No job starts by itself for a while")
        choices = QMenu(self.pause_all)
        for choice, text in tray_text.PAUSES:
            choices.addAction(text, lambda c=choice: self.app.pause(c))
        self.pause_all.setMenu(choices)
        top.addWidget(self.pause_all)
        margins = self.jobs_box.contentsMargins()
        top.setContentsMargins(margins.left(), margins.top(), margins.right(), 0)
        outer.addLayout(top)
        self.notice = QFrame()
        self.notice.setFrameShape(QFrame.Shape.StyledPanel)
        box = QVBoxLayout(self.notice)
        self.notice_text = label(select=True)
        box.addWidget(self.notice_text)
        row = QHBoxLayout()
        self.notice_buttons = {
            "resume": button("Resume now", self.app.resume),
            "create": button("Create a config file…", self.app.create_config),
            "restart": button("Restart to use the new version", self.app.restart),
            "end": button("End it and start anew…", self.app.end_silent),
            "start": button("Start the daemon", self.app.start_daemon),
            "config": button("Open config file", self.app.open_config),
            "reload": button("Reload config", self.app.reload)}
        for b in self.notice_buttons.values():
            row.addWidget(b)
        row.addStretch()
        box.addLayout(row)
        self.jobs_box.addWidget(self.notice)
        self.at_login_hint = QFrame()
        self.at_login_hint.setFrameShape(QFrame.Shape.StyledPanel)
        box = QVBoxLayout(self.at_login_hint)
        box.addWidget(label("After a restart of the computer nothing is synced until you open this program: it does not start at login."))
        row = QHBoxLayout()
        row.addWidget(button("Start at login", lambda: self.at_login.setChecked(True)))
        row.addWidget(button("Leave it so", self._leave_it_so))
        row.addStretch()
        box.addLayout(row)
        self.jobs_box.addWidget(self.at_login_hint)
        self.jobs_box.addStretch()
        self.no_icon = label("This desktop shows no tray icon, so closing the window ends this program. The daemon goes on "
                             "syncing. On GNOME the extension \"AppIndicator and KStatusNotifierItem Support\" "
                             "shows the icon.", dim=True)
        self.jobs_box.addWidget(self.no_icon)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setFrameShape(QFrame.Shape.NoFrame)
        self.area.setWidget(page)
        outer.addWidget(self.area, 1)
        self.tabs.addTab(whole, "Jobs")

    def show_status(self, watch, jobs, icon_shown, afresh=False):
        status = watch.status
        self.head.setText(tray_text.headline(status, jobs, watch.starting, watch.silent, fresh=watch.fresh()))
        text, offered = tray_text.notice(status, watch.start_error, watch.starting, watch.silent, watch.outdated)
        self.notice.setVisible(bool(text or offered))
        self.notice_text.setText(text)
        self.notice_text.setVisible(bool(text))
        for name, b in self.notice_buttons.items():
            b.setVisible(name in offered)
        self.sync_all.setVisible(bool(jobs) and not (status or {}).get(sp.SHUTTING_DOWN))
        self.pause_all.setVisible(bool(jobs) and not any((status or {}).get(k) for k in (sp.SHUTTING_DOWN, sp.PAUSED)))
        self.no_icon.setVisible(not icon_shown)
        self.at_login_hint.setVisible(bool(jobs) and autostart.to_ask())
        if list(self.cards) != [j.key for j in jobs] or afresh:
            for slot, _ in self.cards.values():     # another order: all anew, for the Tab key and screen readers
                self.jobs_box.removeWidget(slot)
                slot.hide()
                slot.deleteLater()
            self.cards = {}
            for place, job in enumerate(jobs, 2):       # after the notice and the hint
                slot = QWidget()
                QVBoxLayout(slot).setContentsMargins(0, 0, 0, 0)
                self.jobs_box.insertWidget(place, slot)
                self.cards[job.key] = (slot, None)
            follow = next((k for k, (_, title) in reversed(self.app.asked.items()) if title is not None and k in self.cards), None)
            if follow:      # the job that was just asked for moved: the view goes with it
                QTimer.singleShot(0, lambda: follow in self.cards and self.area.ensureWidgetVisible(self.cards[follow][0]))
        changed = False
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
            new, changed = Card(self.app, job), True
            slot.layout().addWidget(new)
            self.cards[job.key] = (slot, new)
            self._mark(new)
            for b in new.findChildren(QPushButton) if had_focus else ():
                if b.text() == had_focus:
                    b.setFocus()
        if changed:     # a box made anew would come last for the Tab key
            order = [b for _, card in self.cards.values() if card for b in card.findChildren(QPushButton)]
            for one, following in zip(order, order[1:]):
                self.setTabOrder(one, following)
        self._show_program(watch, icon_shown)
        self.read_log()
        QTimer.singleShot(0, self._smallest)

    def show_notice(self):
        """What is wrong with the whole stands above the jobs, perhaps out of sight."""
        if self.notice.isVisibleTo(self) and self.tabs.currentIndex() == 0:
            QTimer.singleShot(0, lambda: self.area.verticalScrollBar().setValue(0))

    def _leave_it_so(self):
        try:
            autostart.decline()
        except OSError as e:
            return self.app.say("That could not be saved", str(e))
        self.at_login_hint.hide()
        self.statusBar().showMessage("It can be switched on on the Program page.", 10000)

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
        self.marking.start(8000)

    def _unmark(self):
        self.marked = None
        for _, card in self.cards.values():
            self._mark(card)

    # -- log
    def _log_page(self):
        page = QWidget()
        box = QVBoxLayout(page)
        row = QHBoxLayout()
        self.which = QComboBox()
        self.which.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.which.setMinimumContentsLength(20)
        self.which.setAccessibleName("What to show")
        self.which.currentIndexChanged.connect(lambda _: self.read_log(True))
        self.only = QLineEdit()
        self.only.setClearButtonEnabled(True)
        self.only.textChanged.connect(lambda _: self.read_log(True))
        row.addWidget(self.which)
        row.addWidget(self.only, 1)
        box.addLayout(row)
        self.reach = label(dim=True)
        box.addWidget(self.reach)
        self.runs = QListWidget()
        self.runs.setAccessibleName("Runs")
        self.runs.setWordWrap(True)
        self.runs.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.runs.currentItemChanged.connect(lambda *_: self._show_run())
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setTabChangesFocus(True)
        font = self.log.font()
        font.setFamilies(["monospace"])
        self.log.setFont(font)
        Errors(self.log)
        split = QSplitter(Qt.Orientation.Vertical)
        split.setChildrenCollapsible(False)
        self.back = QTreeWidget()       # the files a resync brought back, by folder
        self.back.setAccessibleName("Files that came back")
        self.back.setColumnCount(2)
        self.back.setHeaderHidden(True)
        self.back.header().setStretchLastSection(False)
        self.back.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.back.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.back.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.back.hide()
        self.back_shown = None
        split.addWidget(self.runs)
        split.addWidget(self.back)
        split.addWidget(self.log)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 2)
        split.setStretchFactor(2, 3)
        box.addWidget(split, 1)
        row = QHBoxLayout()
        self.copy_run = button("Copy this run (with file names)", self._copy_run,
                               "For a question to somebody else: versions, settings and this run. The names and folders of "
                               "your files are in it, so look through it before you post it.")
        self.log_folder = button("Open folder", lambda: self.app.open(os.path.dirname(self._log_file() or "")))
        row.addStretch()
        row.addWidget(self.copy_run)
        row.addWidget(self.log_folder)
        box.addLayout(row)
        self.log_seen, self.kept, self.rows, self.shown_run = None, tray_runs.Kept(), [], None
        self._which_items([])
        self.tabs.addTab(page, "Log")

    def _which_items(self, keys):
        """Runs of all jobs or of one, then the two log files."""
        wanted = [("All jobs", ("runs", None)), *((k, ("runs", k)) for k in keys),
                  ("Log file: what the program did", ("file", sp.LOG_FILE_LOCATION)),
                  ("Log file: what rclone said", ("file", sp.RCLONE_LOG_LOCATION))]
        if [self.which.itemData(i) for i in range(self.which.count())] == [d for _, d in wanted]:
            return
        now = self.which.currentData()
        self.which.blockSignals(True)
        self.which.clear()
        for text, data in wanted:
            self.which.addItem(tray_text.shorten(text), data)
        self.which.setCurrentIndex(max(0, next((i for i, (_, d) in enumerate(wanted) if d == now), 0)))
        self.which.blockSignals(False)

    def _log_file(self):
        kind, what = self.which.currentData()
        return (self.app.watch.status or self.app.last_status or {}).get(what) if kind == "file" else None

    def _job_keys(self):
        return list(((self.app.watch.status or self.app.last_status or {}).get(sp.SYNC_JOBS) or {}))

    def read_log(self, anew=False):
        if self.tabs.currentIndex() != 1 or not self.isVisible():
            return
        if not self.which.view().isVisible():
            self._which_items(self._job_keys())
        as_runs = self.which.currentData()[0] == "runs"
        for w in (self.runs, self.copy_run, self.reach):
            w.setVisible(as_runs)
        self.log_folder.setVisible(not as_runs)
        self.only.setPlaceholderText("Find a file by its name …" if as_runs else "Only lines with …")
        if as_runs:
            self._read_runs(anew)
        else:
            self._show_back("", [])
            self._read_file(anew)

    def _read_runs(self, anew):
        one = self.which.currentData()[1]
        keys = [one] if one else self._job_keys()
        kept, word = self.kept.of(keys), self.only.text().strip()
        if word:
            rows, reach = tray_runs.search(kept, word, job=one)
            if one and not rows:
                rows, _ = tray_runs.search(self.kept.of(self._job_keys()), word)
                reach = f"No file with \"{word}\" in its name in the runs of {one}. {'These are of other jobs.' if rows else 'None in those of the other jobs either.'}"
            else:
                reach = reach if rows else f"No file with \"{word}\" in its name. {reach}"
        else:
            rows, reach = [tray_runs.row(p, r, with_job=not one) for p, r in kept], ""
            s = self.app.watch.status or {}
            for key in keys:
                now = runs.running(runs.folder(key))
                if now and (not now["alive"] or s.get(sp.CURRENTLY_SYNCING) in (key, None)):
                    doing = tray_runs.progress(s.get(sp.PROGRESS)) if s.get(sp.CURRENTLY_SYNCING) == key else ""
                    rows.insert(0, tray_runs.Row("run" if now["alive"] else "wait", (
                        f"now  {tray_text.shorten(key)}: syncing" + (f", {doing}" if doing else "") if now["alive"] else
                        f"{tray_text.when(now['started'])}  {tray_text.shorten(key)}: cut off"), f"now:{key}"))
            if not rows:
                reach = "No run is kept yet. They are written down from the next sync on."
        self.reach.setText(reach)
        self.reach.setVisible(bool(reach))
        if rows != self.rows or anew:
            old = self.runs.currentItem().data(Qt.ItemDataRole.UserRole) if self.runs.currentItem() and not anew else None
            top = self.runs.verticalScrollBar().value()
            self.runs.blockSignals(True)
            self.runs.clear()
            for r in rows:
                item = QListWidgetItem(f"{tray_text.SYMBOLS.get(r.state, ' ')}  {r.text}")
                item.setData(Qt.ItemDataRole.UserRole, (r.path, r.name))
                if r.state in COLOURS and r.state != "ok":
                    item.setForeground(QColor(COLOURS[r.state][is_dark(self)]))
                self.runs.addItem(item)
            self.rows = rows
            again = next((i for i, r in enumerate(rows) if (r.path, r.name) == old), 0)
            if rows:
                self.runs.setCurrentRow(again)
                if old and not anew:
                    self.runs.verticalScrollBar().setValue(top)
            self.runs.blockSignals(False)
        self._show_run()

    def _show_run(self):
        item = self.runs.currentItem()
        path, name = item.data(Qt.ItemDataRole.UserRole) if item else ("", "")
        self.copy_run.setEnabled(bool(path) and not path.startswith("now:"))
        if path.startswith("now:"):
            key = path[4:]
            place, s = runs.folder(key), self.app.watch.status or {}
            text = tray_runs.live(key, runs.running(place) or {}, tray_runs.progress(
                s.get(sp.PROGRESS)) if s.get(sp.CURRENTLY_SYNCING) == key else "", tray_text.tail(os.path.join(place, "now.log"), 60_000))
        else:
            run = self.kept.seen.get(path, (0, None))[1]
            tree = tray_runs.back_tree(run) if run else []
            text = tray_runs.describe(run, names=not tree) if run else ""
        self._show_back(path, [] if path.startswith("now:") else tree)
        same = self.shown_run == (path, name)
        if same and self.log.toPlainText() == text:
            return
        bar = self.log.verticalScrollBar()
        at_end, place = bar.value() >= bar.maximum() - 2, bar.value()
        self.log.setPlainText(text)
        if same:
            bar.setValue(bar.maximum() if at_end and path.startswith("now:") else place)
        elif path.startswith("now:"):
            bar.setValue(bar.maximum())
        elif name:
            self._mark_name(name)
        self.shown_run = (path, name)

    def _show_back(self, path, tree):
        """One line for each folder, which opens to its names, and a button that opens the folder."""
        if (path, tree) == self.back_shown:
            return
        self.back_shown = path, tree        # built anew only when it changes: what is opened stays open
        self.back.clear()

        def add(parent, text):
            item = QTreeWidgetItem([_one_line(text)])
            item.setToolTip(0, html.escape(text))
            parent.addChild(item)
            return item

        for heading, lines in tree:
            head = add(self.back.invisibleRootItem(), heading)
            head.setFirstColumnSpanned(True)
            head.setExpanded(True)
            for text, folder, names in lines:
                line = add(head, text)
                for name in names:
                    add(line, name)
                if folder:
                    self.back.setItemWidget(line, 1, button("Open folder", lambda f=folder: self.app.open_folder(f)))
        self.back.setVisible(bool(tree))

    def _mark_name(self, name):
        """The whole name, not another one that begins the same."""
        block = self.log.document().begin()
        while block.isValid():
            line = block.text()
            if line.startswith("    " + name) and line[4 + len(name):][:3] in ("", "   "):
                cursor = QTextCursor(block)
                cursor.setPosition(block.position() + 4)
                cursor.setPosition(block.position() + 4 + len(name.encode("utf-16-le")) // 2, QTextCursor.MoveMode.KeepAnchor)
                return self.log.setTextCursor(cursor)
            block = block.next()
        self.log.find(name)

    def _copy_run(self):
        item = self.runs.currentItem()
        run = self.kept.seen.get(item.data(Qt.ItemDataRole.UserRole)[0], (0, None))[1] if item else None
        if run:
            QGuiApplication.clipboard().setText(tray_runs.copy(run, version(), system()))
            self.statusBar().showMessage("Copied. The names and folders of your files are in it: look through it before "
                                         "you post it.", 15000)

    def _read_file(self, anew):
        path = self._log_file()
        try:
            s = os.stat(path)
            seen = (path, s.st_size, s.st_mtime_ns)
        except (OSError, TypeError):
            seen = (path, None, None)
        if seen == self.log_seen and not anew:
            return
        self.log_seen, self.shown_run = seen, None
        if seen[1] is None:
            text = (f"There is no log file {path} yet. What rclone said is kept with each run, see \"All jobs\"." if path
                    else "The daemon has not said where its log is." if not self.app.watch.status else
                    "rclone has no log file of its own. What it said is kept with each run, see \"All jobs\".")
        else:
            text = tray_text.tail(path)
            word = self.only.text().strip().lower()
            if word:
                text = "\n".join(line for line in text.splitlines() if word in line.lower()) \
                    or f"No line with \"{self.only.text().strip()}\" in the last part of this log. Files are found under \"All jobs\"."
        bar = self.log.verticalScrollBar()
        at_end, place = bar.value() >= bar.maximum() - 2, bar.value()
        self.log.setPlainText(text)
        bar.setValue(bar.maximum() if at_end or anew else place)

    def show_log(self, key, ended=None):
        """The runs of a job, the newest one open, or the one that `ended` then; without a job the log file."""
        self._which_items(self._job_keys())
        wanted = ("runs", key) if key else ("file", sp.LOG_FILE_LOCATION)
        self.only.clear()
        self.which.setCurrentIndex(max(0, next((i for i in range(self.which.count()) if self.which.itemData(i) == wanted), 0)))
        self.tabs.setCurrentIndex(1)
        self.read_log(True)
        at = next((i for i, r in enumerate(self.rows) if ended and r.when == ended), None) if key else None
        if at is not None:
            self.runs.setCurrentRow(at)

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
        self.log_line = line("Log file", button("Show", lambda: self.show_log("")),
                             button("Open folder", lambda: self.app.open(os.path.dirname(self.log_line.text()))))
        self.icon_line = line("This window", button("Quit window and icon", self.app.quit,
                                                    "The daemon goes on syncing."))
        self.at_login = QCheckBox("Start at login (icon only), so that the jobs run without opening this window")
        self.at_login.setChecked(autostart.is_on())
        self.at_login.toggled.connect(self.app.start_at_login)
        form.addRow(label("At login", wrap=False, bold=True), self.at_login)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setWidget(page)
        self.tabs.addTab(area, "Program")

    def _copy_details(self):
        QGuiApplication.clipboard().setText(tray_text.details(
            self.app.watch.status, self.app.watch.start_error, version(), self.app.config_file(),
            system()))
        self.statusBar().showMessage("Copied: versions, state and the paths of config and log file.", 10000)

    def _show_program(self, watch, icon_shown):
        status = watch.status or {}
        running = bool(status)
        ending = bool(status.get(sp.SHUTTING_DOWN))
        self.daemon_line.setText("It is starting." if watch.starting and not running else
                                 "It is stopping." if ending else
                                 f"It runs in the background (process {status.get(sp.PID)}) and does the syncing." if running
                                 else f"It runs (process {watch.silent}), but does not answer." if watch.silent
                                 else "It is not running, so nothing is synced.")
        self.start.setVisible(not running and not watch.starting and not watch.silent)
        self.stop.setVisible(running and not ending)
        self.reload_button.setVisible(running and not ending)
        mine, its = version(), status.get(sp.VERSION)
        self.version_line.setText(mine if its in (None, mine) else
                                  f"{mine}, but the running daemon is {its}. Stop and start it to use the new one.")
        self.config_line.setText("\n\n".join([self.app.config_file(), *(f"⚠ {w}" for w in status.get(sp.CONFIG_WARNINGS) or ())]))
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
        outer = QVBoxLayout(d)
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(12)
        area = QScrollArea()        # a long question on a small screen: the buttons stay in sight
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(page)
        outer.addWidget(area, 1)
        box.addWidget(label(tray_text.breakable(question.title), bold=True, bigger=1.2))
        box.addWidget(label(tray_text.breakable(question.text)))
        names, both, view = tray_text.name_lines(question.names), None, None
        radios = {}
        if question.choices:
            box.addWidget(label(question.ask, bold=True))
            for mode, text, _ in question.choices:
                radios[mode] = QRadioButton(tray_text.breakable(text).replace("&", "&&"))
                radios[mode].setChecked(mode == question.chosen)
                box.addWidget(radios[mode])
        em = QFontMetrics(self.font()).height()
        if names:
            view = QPlainTextEdit("\n".join(names))
            view.setReadOnly(True)
            view.setTabChangesFocus(True)
            view.setMinimumHeight(min(10, len(names) + 1) * em * 5 // 4)
            box.addWidget(view, 1)
            if question.compare:
                both = self._offer_both_versions(question.compare, view)
                outer.addLayout(both)       # beside the buttons, not in what is scrolled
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
            if question.choices:
                question.request["mode"] = question.chosen
                yes.setEnabled(question.chosen is not None)

                def choose(mode, those):
                    question.request["mode"] = mode
                    yes.setEnabled(True)
                    if view:        # no list where the question has no names
                        view.setPlainText("\n".join(tray_text.name_lines(those)))
                for mode, _, those in question.choices:
                    radios[mode].toggled.connect(lambda on, m=mode, t=those: on and choose(m, t))
        outer.addLayout(row)
        no.setAutoDefault(True)
        no.setDefault(True)
        no.setFocus()

        def done(result):
            if self.question is d:
                self.question = None
            if result == QDialog.DialogCode.Accepted:
                on_yes()
        d.finished.connect(done)
        room = (self.screen() or QGuiApplication.primaryScreen()).availableGeometry().height()
        edge = outer.contentsMargins()
        wide = em * 38
        need = box.totalHeightForWidth(wide - edge.left() - edge.right()) + row.sizeHint().height() + outer.spacing() \
            + edge.top() + edge.bottom() + (both.sizeHint().height() + outer.spacing() if both else 0)
        d.resize(wide, min(need, room - em * 6))
        d.open()

    def _offer_both_versions(self, files, view):
        """Of the file at the cursor, else of the first one."""
        def at_cursor():
            block = view.textCursor().block()
            while block.isValid():
                if block.text().strip() in files["names"]:
                    return block.text().strip()
                block = block.previous()
            return files["names"][0]
        both = button("", lambda: self.app.open_versions(files, at_cursor()), "The one of the other side is fetched as a copy, for looking at only")
        show = lambda: both.setText(f"Open both versions of {tray_text.shorten(at_cursor())}".replace("&", "&&"))       # noqa: E731
        view.cursorPositionChanged.connect(show)
        show()
        row = QHBoxLayout()
        row.addWidget(both)
        row.addWidget(label("Click on another file in the list to choose it.", dim=True), 1)
        return row

    def closeEvent(self, event):
        event.ignore()
        self.app.window_closed()
