"""Controls shared by the native viewer, shot browser and export inspector."""
from bisect import bisect_right
from functools import lru_cache
from PyQt5.QtCore import Qt, QProcess, QTimer, QSize, QRectF, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtSvg import QSvgRenderer
from PyQt5.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QHBoxLayout, QLabel,
                             QListView, QListWidget, QPushButton, QSlider,
                             QStyledItemDelegate, QWidget)


# Each glyph uses the same 24-unit grid as the design master.
GLYPHS = {
    "close": '<path d="M6 6l12 12M18 6 6 18"/>',
    "open": '<path d="M12 3v12m-5-5 5 5 5-5M4 14v4q0 2 2 2h12q2 0 2-2v-4"/>',
    "send": '<path d="M12 15V3m-4.5 4.5L12 3l4.5 4.5M8 10H5q-1.5 0-1.5 1.5V19q0 2 2 2h13q2 0 2-2v-7.5Q20.5 10 19 10h-3"/>',
    "film": '<rect x="3" y="5" width="18" height="15" rx="2.5"/><path d="M3 10h18M9 5l-3 5m10-5-3 5m7-4-2 4"/>',
    "library": '<rect x="3" y="4" width="18" height="16" rx="2.7"/><path d="M9 4v16M5.5 8h1m-1 3h1"/>',
    "view": '<rect x="2" y="4" width="20" height="16" rx="3"/><path d="M15.5 4v16M3 15h12"/>',
    "layout": '<rect x="2" y="4" width="20" height="16" rx="3"/><path d="M2 14h20M8 4v10"/>',
    "up": '<path d="M6 15l6-6 6 6"/>',
    "down": '<path d="M6 9l6 6 6-6"/>',
    "two": '<path d="M7 9l5-5 5 5M7 15l5 5 5-5"/>',
    "rewind": '<path d="M5 5v14"/><path d="M18 5.5a.8.8 0 0 0-1.3-.7L7 11a1.2 1.2 0 0 0 0 2l9.7 6.2a.8.8 0 0 0 1.3-.7Z" fill="currentColor" stroke="none"/>',
    "forward": '<path d="M19 5v14"/><path d="M6 5.5a.8.8 0 0 1 1.3-.7L17 11a1.2 1.2 0 0 1 0 2l-9.7 6.2A.8.8 0 0 1 6 18.5Z" fill="currentColor" stroke="none"/>',
    "play": '<path d="M5.7 4q0-2.4 2.2-1.1l12.4 7.7q2.3 1.4 0 2.8L7.9 21.1Q5.7 22.4 5.7 20Z" fill="currentColor" stroke="none"/>',
    "pause": '<rect x="5" y="4" width="5" height="16" rx="1.1" fill="currentColor" stroke="none"/><rect x="14" y="4" width="5" height="16" rx="1.1" fill="currentColor" stroke="none"/>',
    "reset": '<path d="M4 9a8.5 8.5 0 1 1 .6 7M4 3v6h5"/>',
    "full": '<path d="M4 9V4h5M15 4h5v5M4 15v5h5M15 20h5v-5"/>',
    "rows": '<path d="M4 6h2m3 0h11M4 12h2m3 0h11M4 18h2m3 0h11"/>',
    "cut": '<rect x="2" y="5" width="20" height="14" rx="2.5"/><path d="M7 5v14M17 5v14M2 10h5m-5 4h5m10-4h5m-5 4h5"/>',
    "waveform": '<path d="M2 11v3m4-7v10m4-14v18m4-15v12m4-9v6m4-4v2"/>',
    "audio": '<path d="M3 9h4l5-4v14l-5-4H3zM16 9q3 3 0 6M19 6q6 6 0 12"/>',
    "folder": '<path d="M2.5 7V6q0-2 2-2H10l2.5 3H20q2 0 2 2v8.5q0 2-2 2H5q-2.5 0-2.5-2.5Z M3 10h18"/>',
    "controls": '<path d="M3 7h3m5 0h10M3 17h11m5 0h2"/><circle cx="8.5" cy="7" r="2.5"/><circle cx="16.5" cy="17" r="2.5"/>',
    "minus": '<path d="M5 12h14"/>',
    "plus": '<path d="M5 12h14M12 5v14"/>',
    "ellipsis": '<g fill="currentColor" stroke="none"><circle cx="5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="19" cy="12" r="1.8"/></g>',
    "check": '<path d="M5 12l5 5 9-10"/>',
}


@lru_cache(maxsize=64)
def action_icon(name, dark=False):
    ink = "#111113" if dark else "#efeff2"
    path = GLYPHS[name].replace("currentColor", ink)
    xml = (f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" '
           f'fill="none" stroke="{ink}" stroke-width="1.75" stroke-linecap="round" '
           f'stroke-linejoin="round">{path}</svg>')
    pix = QPixmap(96, 96)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    QSvgRenderer(xml.encode("ascii")).render(p)
    p.end()
    return QIcon(pix)


def label(text, kind=""):
    result = QLabel(text)
    result.setTextFormat(Qt.PlainText)
    result.setObjectName(kind)
    return result


def button(name, text, hint, callback, kind="tool", size=19):
    b = QPushButton(text)
    b.setObjectName(kind)
    b.setAccessibleName(hint)
    b.setToolTip(hint)
    b.setCursor(Qt.PointingHandCursor)
    b.setFocusPolicy(Qt.StrongFocus)
    if name:
        b.setIcon(action_icon(name, kind == "export"))
        b.setIconSize(QSize(size, size))
    if kind == "tool":
        b.setFixedSize(32, 32)
    b.clicked.connect(callback)
    return b


def line(vertical=False):
    divider = QFrame()
    divider.setObjectName("line")
    if vertical:
        divider.setFixedSize(1, 18)
    else:
        divider.setFixedHeight(1)
    return divider


def bar(name="panelBar", pad=16, gap=7):
    widget = QWidget()
    widget.setObjectName(name)
    row = QHBoxLayout(widget)
    row.setContentsMargins(pad, 0, pad, 0)
    row.setSpacing(gap)
    return widget, row


class StrengthSlider(QSlider):
    """A precise adjustment that doesn't capture scrolling in the inspector."""
    def __init__(self, title, hint):
        super().__init__(Qt.Horizontal)
        self.setAccessibleName(title)
        self.setToolTip(hint + " 双击恢复 100%。")
        self.setRange(0, 100)
        self.setValue(100)
        self.setTracking(False)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(22)

    def wheelEvent(self, event):
        event.ignore()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setValue(100)
        else:
            super().mouseDoubleClickEvent(event)


class ExportChoice(QComboBox):
    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.StrongFocus)
        self.setItemDelegate(QStyledItemDelegate(self))
        self.setView(QListView())
        self.setMinimumHeight(26)

    def wheelEvent(self, event):
        event.ignore()

    def showPopup(self):
        width = max((self.fontMetrics().horizontalAdvance(self.itemText(i))
                     for i in range(self.count())), default=0)
        self.view().setMinimumWidth(max(self.width(), width + 48))
        super().showPopup()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = self.rect().adjusted(1, 1, -1, -1)
        preset = self.objectName() == "preset"
        if preset or self.underMouse() or self.hasFocus():
            p.setPen(QColor("#858589") if self.hasFocus() else QColor(255, 255, 255, 15))
            p.setBrush(QColor("#39393c") if preset else QColor(255, 255, 255, 16))
            p.drawRoundedRect(rect, 7, 7)
        if not self.isEnabled():
            p.setOpacity(.5)
        data, title = self.currentData(), self.currentText()
        if self.objectName() == "model" and data != "auto":
            title = title.split("·")[0].strip()
        if data == "auto":
            title = title.replace("自动   ·   ", "自动 · ").replace("自动 · 按片源选择", "自动匹配")
        if self.objectName() == "resolution" and "·" in title:
            title = title.split("·")[-1].strip()
        field = rect.adjusted(10 if preset else 3, 0, -24, 0)
        p.setPen(QColor("#f6f6f7"))
        p.drawText(field, Qt.AlignVCenter | (Qt.AlignLeft if preset else Qt.AlignRight),
                   self.fontMetrics().elidedText(title, Qt.ElideRight, field.width()))
        action_icon("two").paint(p, self.width() - 19, (self.height() - 14) // 2, 14, 14)


def timecode(seconds, fps):
    rate = max(1, round(fps))
    frames = round(max(0, seconds) * fps)
    minutes, rest = divmod(frames, rate * 60)
    return f"{minutes // 60:02d}:{minutes % 60:02d}:{rest // rate:02d}:{rest % rate:02d}"


class ShotDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        w = self.parent().viewport().width()
        return QSize(w, self.parent().row_height())

    def paint(self, p, option, index):
        p.save()
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        r = QRectF(option.rect).adjusted(16, 6, -16, -35)
        listing = self.parent()
        pic = listing.images.get(index.row())
        path = QPainterPath()
        path.addRoundedRect(r, 5, 5)
        p.fillPath(path, QColor("#121214"))
        if pic is not None:
            p.setClipPath(path, Qt.IntersectClip)
            scale = max(r.width() / pic.width(), r.height() / pic.height())
            w, h = pic.width() * scale, pic.height() * scale
            p.drawImage(QRectF(r.center().x() - w / 2, r.center().y() - h / 2, w, h), pic)
            p.setClipping(False)
        active = listing.currentRow() == index.row()
        if active:
            p.setPen(QPen(QColor("#f2f2f3"), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(-3, -3, 3, 3), 7, 7)
        font = QFont("Microsoft YaHei UI")
        font.setPixelSize(12)
        font.setBold(active)
        p.setFont(font)
        p.setPen(QColor("#ececee"))
        text = QRectF(r.x(), r.bottom() + 4, r.width(), 22)
        p.drawText(text, Qt.AlignLeft | Qt.AlignVCenter, index.data())
        font = QFont("Consolas")
        font.setPixelSize(11)
        p.setFont(font)
        p.setPen(QColor("#bcbcc2"))
        if text.width() >= 135:
            p.drawText(text, Qt.AlignRight | Qt.AlignVCenter,
                       timecode(listing.times[index.row()], listing.fps))
        p.restore()


class ShotList(QListWidget):
    """Only decode thumbnails near the visible viewport, at most one at a time."""
    jump = pyqtSignal(float)

    def __init__(self):
        super().__init__()
        self.setAccessibleName("镜头列表")
        self.setSpacing(0)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setUniformItemSizes(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setItemDelegate(ShotDelegate(self))
        self.setCursor(Qt.PointingHandCursor)
        self.times, self.images = [], {}
        self.proc = self.exe = None
        self.fps = 24
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.request)
        self.verticalScrollBar().valueChanged.connect(self.schedule)
        self.itemClicked.connect(self.choose)
        self.itemActivated.connect(self.choose)

    def choose(self, item):
        row = self.row(item)
        if 0 <= row < len(self.times):
            self.jump.emit(self.times[row])

    def row_height(self):
        return max(103, round((self.viewport().width() - 32) * 9 / 16) + 39)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.scheduleDelayedItemsLayout()
        self.schedule()

    def showEvent(self, event):
        super().showEvent(event)
        self.schedule()

    def schedule(self, *_):
        if hasattr(self, "timer") and self.times:
            self.timer.start(75)

    def stop(self):
        self.timer.stop()
        proc, self.proc = self.proc, None
        if proc is not None:
            proc.kill()
            proc.waitForFinished(800)
            proc.deleteLater()

    def load(self, times, fps=24, exe=None, path="", stream="V:0"):
        self.stop()
        self.clear()
        self.times, self.images, self.fps = list(times), {}, fps
        self.exe, self.path, self.stream = exe, path, stream
        for i in range(len(times)):
            self.addItem(f"镜头 {i + 1:02d}")
        self.scrollToTop()
        self.schedule()

    def select_time(self, seconds):
        if not self.times:
            return
        n = max(0, bisect_right(self.times, seconds + .0001) - 1)
        if self.currentRow() != n:
            self.setCurrentRow(n)
            visible = max(1, self.viewport().height() // self.row_height())
            first = max(0, min(n - visible // 2, self.count() - visible))
            self.scrollToItem(self.item(first), QAbstractItemView.PositionAtTop)
            self.schedule()

    def request(self):
        if not self.exe or self.proc or not self.times or not self.isVisible() or not self.isEnabled():
            return
        start = self.verticalScrollBar().value() // self.row_height()
        end = min(len(self.times), start + self.height() // self.row_height() + 2)
        i = next((n for n in range(start, end) if n not in self.images), None)
        if i is None:
            return
        if len(self.images) > 80:
            self.images = {n: pic for n, pic in self.images.items() if start - 12 <= n <= end + 12}
        proc = self.proc = QProcess(self)
        timeout = QTimer(proc)
        timeout.setSingleShot(True)
        timeout.timeout.connect(proc.kill)

        def done(*_):
            if self.proc is not proc:
                return
            self.proc = None
            timeout.stop()
            pic = QImage.fromData(bytes(proc.readAllStandardOutput()), "PNG")
            self.images[i] = None if pic.isNull() else pic
            self.viewport().update()
            proc.deleteLater()
            self.schedule()

        proc.finished.connect(done)
        proc.errorOccurred.connect(lambda err: done() if err == QProcess.FailedToStart else None)
        timeout.start(5500)
        proc.start(str(self.exe), ["-nostdin", "-v", "error", "-ss", f"{self.times[i]:.6f}",
                                   "-threads", "2", "-i", str(self.path), "-map", f"0:{self.stream}",
                                   "-frames:v", "1", "-filter_threads", "1",
                                   "-vf", "scale=384:240:force_original_aspect_ratio=decrease",
                                   "-threads", "1", "-pix_fmt", "rgb24", "-f", "image2pipe",
                                   "-c:v", "png", "pipe:1"])


STUDIO_STYLE = """
    QMainWindow, QScrollArea, #canvas { background: #09090b; border: none; }
    #panel, #footer, #panelBar, QScrollArea > QWidget > QWidget#panel { background: #202022; }
    #header { background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #29292b,stop:1 #242426); border-bottom: 1px solid #101012; }
    #viewerBar { background: #1b1b1d; }
    #timelineTools { background: #222224; border-top: 1px solid #070709; border-bottom: 1px solid #070709; }
    #footer { border-top: 1px solid #2f2f31; }
    #panelBar { border-bottom: 1px solid #2b2b2e; }
    QFrame#reviewTabs { background: #111113; border: 1px solid #37373a; border-radius: 7px; }
    QFrame#line { background: rgba(255,255,255,26); }
    QLabel, QPushButton, QComboBox, QSpinBox, QDoubleSpinBox, QMenu {
        color: #efeff2; background: transparent; font: 12px "Microsoft YaHei UI"; border: 0;
    }
    QLabel#brand { font-size: 15px; font-weight: 600; }
    QLabel#section, QLabel#filename { font-size: 13px; font-weight: 600; }
    QLabel#heading { font-size: 17px; font-weight: 600; }
    QLabel#muted, QLabel#caption { color: #b9b9bf; }
    QLabel#modelHint, QLabel#detail, QLabel#message { font-size: 12px; color: #bdbdc2; }
    QLabel#readonly { color: #b9b9bf; font: 12px "Segoe UI"; }
    QLabel#recommendTitle { font-size: 13px; font-weight: 600; color: #ededf0; }
    QLabel#recommendReason { font-size: 12px; color: #b9b9bf; }
    QPushButton#apply { padding: 3px 9px; font-size: 12px; color: #f3f3f5;
        background: #38383b; border: 1px solid #4b4b4e; border-radius: 7px; }
    QPushButton#apply:hover { background: #49494d; }
    QPushButton#apply:pressed { background: #303032; }
    QPushButton#apply:disabled { color: #abaeb1; border-color: transparent; background: transparent; }
    QLabel#current { font: 15px "Consolas"; }
    QLabel#timing { font: 13px "Consolas"; color: #afafb5; }
    QLabel#summary { font-size: 12px; color: #e4e4e7; }
    QWidget#statusDock { background: rgba(19,19,21,215); border-radius: 16px; }
    QPushButton { border: 1px solid transparent; border-radius: 7px; padding: 0; }
    QPushButton#import { background: #323234; border: 1px solid #454548; padding: 4px 9px; border-radius: 7px; }
    QPushButton#export { color: #151517; background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 white,stop:1 #dedee2);
        padding: 0 13px; min-height: 28px; font-weight: 600; border-radius: 15px; }
    QPushButton#review { color: #bdbdc3; padding: 2px 10px; min-height: 18px; border-radius: 5px; }
    QPushButton#review:hover { background: #303034; }
    QPushButton#review:checked { color: white; background: #46464b; font-weight: 600; }
    QPushButton#section { text-align: left; font-weight: 600; }
    QPushButton#track { text-align: center; padding: 0 6px; min-height: 25px; }
    QPushButton#flat { padding: 4px; color: #cccccF; }
    QPushButton:hover { background: rgba(255,255,255,25); }
    QPushButton#export:hover { background: white; }
    QPushButton#export:disabled { background: #3a3a3d; color: #aaaab0; }
    QPushButton:pressed, QPushButton#import:pressed { background: rgba(255,255,255,52); }
    QPushButton#export:pressed { background: #c4c4c8; }
    QPushButton:focus, QSpinBox:focus, QDoubleSpinBox:focus { border: 1px solid #aaaab0; }
    QPushButton#tool:!checked[panel="true"] { background: #171719; }
    QSpinBox, QDoubleSpinBox { background: #303034; padding: 4px; border-radius: 5px; min-height: 26px; }
    QComboBox { font: 12px "Microsoft YaHei UI"; }
    QListWidget { background: #202022; outline: none; border: none; }
    QMenu, QComboBox QAbstractItemView { font: 12px "Microsoft YaHei UI"; background: #29292c;
        border: 1px solid #515155; padding: 4px; color: #efeff0; outline: none; }
    QComboBox QAbstractItemView::item, QMenu::item { min-height: 22px; padding: 2px 8px; border-radius: 4px; }
    QComboBox QAbstractItemView::item:selected, QMenu::item:selected { background: #505055; color: white; }
    QLabel#strengthValue { font: 12px "Consolas"; color: #f1f1f3; }
    StrengthSlider::handle:horizontal:focus { background: #bcdcff; }
    QSlider::groove:horizontal { height: 4px; background: rgba(244,244,248,65); border-radius: 2px; }
    QSlider::sub-page:horizontal { background: #efeff0; border-radius: 2px; }
    QSlider::handle:horizontal { width: 12px; margin: -4px 0; border-radius: 6px; background: white; }
    QProgressBar { background: #45454a; border: none; border-radius: 2px; }
    QProgressBar::chunk { background: white; border-radius: 2px; }
    QScrollBar:vertical { background: #202022; width: 7px; }
    QScrollBar::handle:vertical { background: #626268; border-radius: 3px; min-height: 25px; }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
"""
