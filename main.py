import os
import sys
import wave
import traceback
import subprocess
import threading
import re
import base64
import numpy as np
import miniaudio
import sounddevice as sd
import lameenc
import mutagen
from mutagen.id3 import ID3, ID3NoHeaderError, TIT2, TPE1, TALB, TPE2, TDRC, TCON, TRCK, APIC
from mutagen.flac import FLAC, Picture
from mutagen.mp4 import MP4, MP4Cover
from mutagen.wave import WAVE
from mutagen.aiff import AIFF
from scipy.signal import butter, sosfilt
from PySide6.QtCore import (Qt, QTimer, QThread, Signal, QPropertyAnimation, QEasingCurve,
                            QSequentialAnimationGroup, QPauseAnimation, QVariantAnimation,
                            QRectF, QSize, QUrl, QEvent, QAbstractAnimation,
                            QRegularExpression, QBuffer, QIODevice)
from PySide6.QtGui import (QDesktopServices, QPainter, QColor, QPen, QFont,
                           QFontDatabase, QFontMetrics, QIcon, QPainterPath, QPixmap, QImage,
                           QRegularExpressionValidator)
from PySide6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout,
                               QLabel, QPushButton, QSlider, QFileDialog,
                               QMessageBox, QFrame, QTabWidget, QTabBar, QComboBox,
                               QGraphicsOpacityEffect, QLineEdit)

SR = 44100
AUDIO_EXTS = (".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac", ".wma", ".opus", ".aiff", ".webm", ".mp4")

QSS = """
* { font-family: '__FONT__'; color: #F0F0F0; outline: none; }
QWidget#root { background: #0A0A0A; }
QFrame#card { background: #161616; border: 1px solid #262626; border-radius: 28px; }
QLabel#title { font-size: 26px; font-weight: 600; color: #FFFFFF; }
QLabel#subtitle { font-size: 13px; color: #888888; font-weight: 500; }
QLabel#track { font-size: 15px; color: #E0E0E0; }
QLabel#hint { font-size: 12px; color: #888888; }
QLabel#value { font-size: 14px; font-weight: 600; color: #FFFFFF; }
/* кнопки, ползунки и вкладки рисуются вручную (AnimatedButton, AnimatedSlider, AnimatedTabBar),
   тут только размеры */
QPushButton { background: transparent; border: 1px solid transparent;
              padding: 10px 22px; font-size: 14px; font-weight: 600; }
QPushButton#fab { font-size: 20px; font-weight: bold; min-width: 68px; max-width: 68px;
                  min-height: 68px; max-height: 68px; padding: 0; }
QPushButton#link_btn { padding: 6px 18px; font-size: 12px; font-weight: 600; min-height: 32px; }
QTabWidget::pane { border: none; }
QTabBar { background: transparent; }
QComboBox { background: #1C1C1C; color: #FFFFFF; border: 1px solid #333333;
            border-radius: 12px; padding: 8px 14px; font-size: 14px; }
QComboBox:hover { background: #242424; border: 1px solid #555555; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox QAbstractItemView { background: #161616; color: #FFFFFF;
                               selection-background-color: #333333; border: 1px solid #333333; }
QLabel#caption { font-size: 11px; font-weight: 600; color: #888888; }
QLineEdit { background: #1C1C1C; color: #FFFFFF; border: 1px solid #333333;
            border-radius: 12px; padding: 7px 12px; font-size: 14px;
            selection-background-color: #4A4A4A; }
QLineEdit:hover { background: #222222; border: 1px solid #555555; }
QLineEdit:focus { background: #202020; border: 1px solid #FFFFFF; }
QLineEdit:disabled { background: #121212; color: #555555; border: 1px solid #1A1A1A; }
"""

FONT_CANDIDATES = ("Google Sans", "Google Sans Text", "Google Sans Flex", "Product Sans")
FALLBACK_FONT = "Segoe UI"


def load_app_font():
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    fonts_dir = os.path.join(base, "fonts")
    if os.path.isdir(fonts_dir):
        for name in sorted(os.listdir(fonts_dir)):
            if name.lower().endswith((".ttf", ".otf")):
                QFontDatabase.addApplicationFont(os.path.join(fonts_dir, name))
    available = set(QFontDatabase.families())
    for fam in FONT_CANDIDATES:
        if fam in available:
            return fam
    print("Google Sans не найден, кинь .ttf в папку fonts. Пока будет", FALLBACK_FONT)
    return FALLBACK_FONT


def resource_path(name):
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, name)


def mix(c1, c2, t):
    a, b = QColor(c1), QColor(c2)
    t = max(0.0, min(1.0, t))
    return QColor(int(a.red() + (b.red() - a.red()) * t),
                  int(a.green() + (b.green() - a.green()) * t),
                  int(a.blue() + (b.blue() - a.blue()) * t))


def animate_attr(obj, attr, end, ms=200, curve=QEasingCurve.OutCubic):
    anims = obj.__dict__.setdefault("_anims", {})
    a = anims.get(attr)
    if a is None:
        a = QVariantAnimation(obj)
        a.valueChanged.connect(lambda v, at=attr: (setattr(obj, at, float(v)), obj.update()))
        anims[attr] = a
    a.stop()
    a.setStartValue(float(getattr(obj, attr)))
    a.setEndValue(float(end))
    a.setDuration(ms)
    a.setEasingCurve(curve)
    a.start()


def stop_attr(obj, attr):
    a = obj.__dict__.get("_anims", {}).get(attr)
    if a is not None:
        a.stop()


def fade_in(widget, duration=350, delay=0):
    token = getattr(widget, "_fade_token", 0) + 1
    widget._fade_token = token
    prev = getattr(widget, "_fade_anim", None)
    if prev is not None:
        prev.stop()

    effect = QGraphicsOpacityEffect(widget)
    effect.setOpacity(0.0)
    widget.setGraphicsEffect(effect)

    fade = QPropertyAnimation(effect, b"opacity")
    fade.setDuration(duration)
    fade.setStartValue(0.0)
    fade.setEndValue(1.0)
    fade.setEasingCurve(QEasingCurve.OutCubic)

    group = QSequentialAnimationGroup(widget)
    if delay:
        group.addAnimation(QPauseAnimation(delay))
    group.addAnimation(fade)

    def finish():
        if getattr(widget, "_fade_token", None) == token:
            widget.setGraphicsEffect(None)

    group.finished.connect(finish)
    widget._fade_anim = group
    group.start()


BTN = {
    "default":  dict(bg="#242424", hv="#333333", pr="#404040", bd="#333333", bdh="#555555", fg="#FFFFFF", r=16),
    "tonal":    dict(bg="#1F1F1F", hv="#2B2B2B", pr="#383838", bd="#333333", bdh="#444444", fg="#FFFFFF", r=16),
    "link_btn": dict(bg="#181818", hv="#262626", pr="#303030", bd="#333333", bdh="#444444", fg="#FFFFFF", r=18),
    "fab":      dict(bg="#FFFFFF", hv="#E0E0E0", pr="#C4C4C4", bd=None, bdh=None, fg="#000000", r=34),
}
BTN_OFF = dict(bg="#121212", bd="#1A1A1A", fg="#555555")


class AnimatedButton(QPushButton):

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self._hover = 0.0
        self._press = 0.0
        self._en = 1.0
        self._pop = 1.0
        self.setCursor(Qt.PointingHandCursor)

    def setText(self, text, animate=True):
        changed = text != self.text()
        super().setText(text)
        if changed and animate and self.isVisible():
            self._pop = 0.0
            curve = QEasingCurve.OutBack if self.objectName() == "fab" else QEasingCurve.OutCubic
            animate_attr(self, "_pop", 1.0, 280, curve)

    def enterEvent(self, e):
        animate_attr(self, "_hover", 1.0, 160)
        super().enterEvent(e)

    def leaveEvent(self, e):
        animate_attr(self, "_hover", 0.0, 240)
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        super().mousePressEvent(e)
        if e.button() == Qt.LeftButton and self.isEnabled():
            animate_attr(self, "_press", 1.0, 90)

    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        animate_attr(self, "_press", 0.0, 260, QEasingCurve.OutBack)

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.Type.EnabledChange:
            target = 1.0 if self.isEnabled() else 0.0
            if self.isVisible():
                animate_attr(self, "_en", target, 240)
            else:
                self._en = target
            self.setCursor(Qt.PointingHandCursor if self.isEnabled() else Qt.ArrowCursor)

    def paintEvent(self, e):
        name = self.objectName()
        v = BTN.get(name, BTN["default"])
        fab = name == "fab"
        hover, press, en = self._hover, max(0.0, self._press), self._en

        bg = mix(mix(v["bg"], v["hv"], hover), v["pr"], press)
        if v["bd"] is None:
            bd = QColor(bg)
        else:
            bd = mix(mix(v["bd"], v["bdh"], hover), v["bdh"], press)
        fg = QColor(v["fg"])
        bg = mix(BTN_OFF["bg"], bg, en)
        bd = mix(BTN_OFF["bd"], bd, en)
        fg = mix(BTN_OFF["fg"], fg, en)

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)

        scale = 1.0 - (0.06 if fab else 0.025) * press
        if fab:
            scale *= 0.8 + 0.2 * self._pop
        c = QRectF(self.rect()).center()
        p.translate(c)
        p.scale(scale, scale)
        p.translate(-c)

        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if fab:
            rect = rect.adjusted(2, 2, -2, -2)
        r = min(v["r"], rect.height() / 2)
        p.setPen(QPen(bd, 1))
        p.setBrush(bg)
        p.drawRoundedRect(rect, r, r)

        fg.setAlphaF(max(0.0, min(1.0, self._pop)))
        p.setPen(fg)
        p.setFont(self.font())
        p.drawText(QRectF(self.rect()), Qt.AlignCenter, self.text())


class AnimatedSlider(QSlider):
    PAD = 15

    def __init__(self, orientation=Qt.Horizontal, smooth=True, parent=None):
        super().__init__(orientation, parent)
        self.smooth = smooth
        self._disp = float(self.value())
        self._hover = 0.0
        self._press = 0.0
        self.setFixedHeight(34)
        self.setCursor(Qt.PointingHandCursor)
        self.valueChanged.connect(self._on_value)
        self.rangeChanged.connect(lambda *_: self._on_value(self.value(), True))

    def _on_value(self, v, force_direct=False):
        if force_direct or self.isSliderDown() or not self.smooth or not self.isVisible():
            stop_attr(self, "_disp")
            self._disp = float(v)
            self.update()
        else:
            animate_attr(self, "_disp", v, 240)

    def _set_from_x(self, x):
        x0, x1 = self.PAD, self.width() - self.PAD
        lo, hi = self.minimum(), self.maximum()
        frac = (x - x0) / max(1, x1 - x0)
        self.setValue(int(round(lo + max(0.0, min(1.0, frac)) * (hi - lo))))

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.setSliderDown(True)
            self._set_from_x(e.position().x())
            animate_attr(self, "_press", 1.0, 120)
            e.accept()
        else:
            super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self.isSliderDown():
            self._set_from_x(e.position().x())
            e.accept()
        else:
            super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self.isSliderDown():
            self.setSliderDown(False)
            animate_attr(self, "_press", 0.0, 220)
            e.accept()
        else:
            super().mouseReleaseEvent(e)

    def enterEvent(self, e):
        animate_attr(self, "_hover", 1.0, 160)
        super().enterEvent(e)

    def leaveEvent(self, e):
        animate_attr(self, "_hover", 0.0, 220)
        super().leaveEvent(e)

    def paintEvent(self, e):
        w, h = self.width(), self.height()
        lo, hi = self.minimum(), self.maximum()
        span = max(1, hi - lo)
        x0, x1 = float(self.PAD), float(w - self.PAD)
        cy = h / 2.0
        hx = x0 + (self._disp - lo) / span * (x1 - x0)
        hx = max(x0, min(x1, hx))

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)

        p.setBrush(QColor("#262626"))
        p.drawRoundedRect(QRectF(x0, cy - 3, x1 - x0, 6), 3, 3)

        fill_w = max(0.0, hx - x0)
        if fill_w > 0:
            p.setBrush(QColor("#FFFFFF"))
            p.drawRoundedRect(QRectF(x0, cy - 3, fill_w, 6), min(3.0, fill_w / 2), min(3.0, fill_w / 2))

        r = 10.0 + 1.0 * self._hover + 1.5 * max(0.0, self._press)
        act = max(self._hover * 0.6, self._press)
        if act > 0.01:
            halo = QColor(255, 255, 255, int(40 * min(1.0, act)))
            p.setBrush(halo)
            p.drawEllipse(QRectF(hx - r - 3.5 * act, cy - r - 3.5 * act,
                                 (r + 3.5 * act) * 2, (r + 3.5 * act) * 2))
        p.setBrush(mix("#FFFFFF", "#D4D4D4", self._hover))
        p.drawEllipse(QRectF(hx - r, cy - r, r * 2, r * 2))


class AnimatedTabBar(QTabBar):
    GAP = 8
    HEIGHT = 40

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDrawBase(False)
        self.setExpanding(False)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self._hover = {}
        self._hover_anims = {}
        self._hover_idx = -1
        self._t = 1.0
        self._from = None
        self._to = None
        self._ind_anim = QVariantAnimation(self)
        self._ind_anim.setStartValue(0.0)
        self._ind_anim.setEndValue(1.0)
        self._ind_anim.setDuration(360)
        self._ind_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._ind_anim.valueChanged.connect(self._on_t)
        self.currentChanged.connect(self._on_changed)

    def _font(self):
        f = QFont(self.font())
        f.setPixelSize(14)
        f.setWeight(QFont.DemiBold)
        return f

    def tabSizeHint(self, index):
        fm = QFontMetrics(self._font())
        return QSize(fm.horizontalAdvance(self.tabText(index)) + 44 + self.GAP, self.HEIGHT)

    def minimumTabSizeHint(self, index):
        return self.tabSizeHint(index)

    def _rect(self, i):
        return QRectF(self.tabRect(i)).adjusted(0, 0, -self.GAP, 0)

    def _on_t(self, v):
        self._t = float(v)
        self.update()

    def _current_rect(self):
        i = self.currentIndex()
        target = self._rect(i) if i >= 0 else QRectF()
        if self._from is None or self._ind_anim.state() != QAbstractAnimation.State.Running:
            return target
        a, b, t = self._from, target, self._t
        return QRectF(a.x() + (b.x() - a.x()) * t, a.y() + (b.y() - a.y()) * t,
                      a.width() + (b.width() - a.width()) * t, a.height() + (b.height() - a.height()) * t)

    def _on_changed(self, i):
        if not self.isVisible():
            self._from = None
            self.update()
            return
        self._from = self._current_rect_before()
        self._ind_anim.stop()
        self._ind_anim.start()

    def _current_rect_before(self):
        if self._from is not None and self._ind_anim.state() == QAbstractAnimation.State.Running:
            return self._current_rect()
        last = getattr(self, "_last_rect", None)
        return last if last is not None else self._current_rect()

    def _hv(self, i, target):
        a = self._hover_anims.get(i)
        if a is None:
            a = QVariantAnimation(self)
            a.valueChanged.connect(lambda v, i=i: (self._hover.__setitem__(i, float(v)), self.update()))
            self._hover_anims[i] = a
        a.stop()
        a.setStartValue(self._hover.get(i, 0.0))
        a.setEndValue(float(target))
        a.setDuration(180)
        a.setEasingCurve(QEasingCurve.OutCubic)
        a.start()

    def _set_hover(self, idx):
        if idx == self._hover_idx:
            return
        if self._hover_idx >= 0:
            self._hv(self._hover_idx, 0.0)
        if idx >= 0:
            self._hv(idx, 1.0)
        self._hover_idx = idx

    def mouseMoveEvent(self, e):
        self._set_hover(self.tabAt(e.position().toPoint()))
        super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        self._set_hover(-1)
        super().leaveEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        ind = self._current_rect()
        self._last_rect = QRectF(ind)

        for i in range(self.count()):
            r = self._rect(i).adjusted(0.5, 0.5, -0.5, -0.5)
            p.setPen(QPen(mix("#222222", "#3A3A3A", self._hover.get(i, 0.0)), 1))
            p.setBrush(QColor("#161616"))
            p.drawRoundedRect(r, 16, 16)

        if self.count() > 0 and ind.width() > 0:
            p.setPen(QPen(QColor("#FFFFFF"), 1))
            p.setBrush(QColor("#FFFFFF"))
            p.drawRoundedRect(ind.adjusted(0.5, 0.5, -0.5, -0.5), 16, 16)

        p.setFont(self._font())
        for i in range(self.count()):
            r = self._rect(i)
            overlap = max(0.0, min(r.right(), ind.right()) - max(r.left(), ind.left()))
            ov = overlap / r.width() if r.width() > 0 else 0.0
            col = mix(mix("#888888", "#CCCCCC", self._hover.get(i, 0.0)), "#000000", ov)
            p.setPen(col)
            p.drawText(r, Qt.AlignCenter, self.tabText(i))


class AnimatedTabWidget(QTabWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.bar = AnimatedTabBar()
        self.setTabBar(self.bar)
        self.currentChanged.connect(self._page_changed)

    def _page_changed(self, i):
        page = self.widget(i)
        if page is not None and self.isVisible():
            fade_in(page, 320)


class CoverWidget(QWidget):
    clicked = Signal()

    def __init__(self, size=180, parent=None):
        super().__init__(parent)
        self._pix = None
        self._hover = 0.0
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)

    def set_cover(self, data):
        if not data:
            self._pix = None
            self.update()
            return True
        pm = QPixmap()
        if not pm.loadFromData(data):
            self._pix = None
            self.update()
            return False
        self._pix = pm
        self.update()
        return True

    def enterEvent(self, e):
        animate_attr(self, "_hover", 1.0, 160)
        super().enterEvent(e)

    def leaveEvent(self, e):
        animate_attr(self, "_hover", 0.0, 240)
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.isEnabled() and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.Type.EnabledChange:
            self.setCursor(Qt.PointingHandCursor if self.isEnabled() else Qt.ArrowCursor)
            self.update()

    def paintEvent(self, e):
        on = self.isEnabled()
        hover = self._hover if on else 0.0
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setRenderHint(QPainter.TextAntialiasing)

        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 22, 22)

        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#1C1C1C") if on else QColor("#121212"))
        p.drawPath(path)

        f = QFont(self.font())
        f.setPixelSize(13)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)

        if self._pix is not None:
            pw, ph = self._pix.width(), self._pix.height()
            side = min(pw, ph)
            src = QRectF((pw - side) / 2.0, (ph - side) / 2.0, side, side)
            p.save()
            p.setClipPath(path)
            p.drawPixmap(rect, self._pix, src)
            if hover > 0.01:
                p.fillRect(rect, QColor(0, 0, 0, int(150 * hover)))
                p.setPen(QColor(255, 255, 255, int(255 * hover)))
                p.drawText(rect, Qt.AlignCenter, "Change cover")
            p.restore()
        else:
            p.setPen(mix("#777777", "#FFFFFF", hover) if on else QColor("#444444"))
            p.drawText(rect, Qt.AlignCenter, "No cover\nClick to add" if on else "No cover")

        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(mix("#333333", "#555555", hover), 1))
        p.drawPath(path)


def fmt(sec):
    sec = int(sec)
    return f"{sec // 60}:{sec % 60:02d}"

def get_ffmpeg_path():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"

def decode_any_audio(path):
    try:
        d = miniaudio.decode_file(
            path,
            output_format=miniaudio.SampleFormat.SIGNED16,
            nchannels=2,
            sample_rate=SR
        )
        x = np.frombuffer(d.samples, dtype=np.int16).astype(np.float32) / 32768.0
        if len(x) >= 2:
            return x[:len(x) - (len(x) % 2)].reshape(-1, 2)
    except Exception:
        pass

    ffmpeg_exe = get_ffmpeg_path()
    cmd = [
        ffmpeg_exe,
        "-y",
        "-i", path,
        "-vn",
        "-f", "s16le",
        "-acodec", "pcm_s16le",
        "-ac", "2",
        "-ar", str(SR),
        "-"
    ]
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=creationflags)
    except FileNotFoundError:
        raise RuntimeError("FFmpeg not found. Please rebuild using build_exe.bat.")

    if proc.returncode != 0 or len(proc.stdout) < 4:
        err_text = proc.stderr.decode("utf-8", errors="ignore").strip().splitlines()
        last_err = err_text[-1] if err_text else "Unknown decoding error"
        raise RuntimeError(last_err)

    raw = proc.stdout
    raw = raw[:len(raw) - (len(raw) % 4)]
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return x.reshape(-1, 2)

def encode_to_mp3(pcm_int16, out_path, bitrate=192):
    enc = lameenc.Encoder()
    enc.set_bit_rate(bitrate)
    enc.set_in_sample_rate(SR)
    enc.set_channels(2)
    enc.set_quality(2)
    with open(out_path, "wb") as f:
        f.write(bytes(enc.encode(pcm_int16.tobytes())) + bytes(enc.flush()))

TAG_EXTS = (".mp3", ".wav", ".aiff", ".flac", ".ogg", ".opus", ".m4a", ".mp4")
ID3_EXTS = (".mp3", ".wav", ".aiff")
MP4_EXTS = (".m4a", ".mp4")
VORBIS_EXTS = (".flac", ".ogg", ".opus")
PNG_SIG = b"\x89PNG\r\n\x1a\n"
TAG_NAMES = ("title", "artist", "album", "albumartist", "year", "genre", "track")
ID3_FRAMES = (("title", TIT2), ("artist", TPE1), ("album", TALB), ("albumartist", TPE2),
              ("year", TDRC), ("genre", TCON), ("track", TRCK))
VORBIS_KEYS = (("title", "title"), ("artist", "artist"), ("album", "album"),
               ("albumartist", "albumartist"), ("year", "date"), ("genre", "genre"),
               ("track", "tracknumber"))
MP4_KEYS = (("title", "\xa9nam"), ("artist", "\xa9ART"), ("album", "\xa9alb"),
            ("albumartist", "aART"), ("year", "\xa9day"), ("genre", "\xa9gen"))
TAGS_UNSUPPORTED = "Tags are not supported for this format. Convert the file to MP3 in the MP3 Converter tab first."


def file_ext(path):
    return os.path.splitext(path)[1].lower()


def detect_mime(data):
    return "image/png" if data[:8] == PNG_SIG else "image/jpeg"


def clean_year(text):
    text = str(text).strip()
    return text[:4] if text[:4].isdigit() else ""


def parse_track(text):
    m = re.fullmatch(r"\s*(\d+)\s*(?:/\s*(\d+))?\s*", text)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2) or 0)


def normalize_cover(raw):
    img = QImage.fromData(raw)
    if img.isNull():
        raise RuntimeError("This image can't be read.")
    if raw[:8] == PNG_SIG or raw[:3] == b"\xff\xd8\xff":
        return raw
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.convertToFormat(QImage.Format_RGB32).save(buf, "JPEG", 92)
    return bytes(buf.data())


def make_picture(cover):
    img = QImage.fromData(cover)
    pic = Picture()
    pic.type = 3
    pic.mime = detect_mime(cover)
    pic.desc = ""
    pic.width = img.width()
    pic.height = img.height()
    pic.depth = 24
    pic.data = cover
    return pic


def _id3_open(path):
    ext = file_ext(path)
    if ext == ".wav":
        holder = WAVE(path)
    elif ext == ".aiff":
        holder = AIFF(path)
    else:
        try:
            return ID3(path), None
        except ID3NoHeaderError:
            return ID3(), None
    if holder.tags is None:
        holder.add_tags()
    return holder.tags, holder


def _read_id3(path):
    tags, _ = _id3_open(path)
    out = {}
    for name, cls in ID3_FRAMES:
        fr = tags.get(cls.__name__)
        out[name] = str(fr.text[0]) if fr is not None and fr.text else ""
    out["year"] = clean_year(out["year"])
    pics = tags.getall("APIC")
    front = [a for a in pics if a.type == 3] or pics
    out["cover"] = bytes(front[0].data) if front else None
    return out


def _write_id3(path, fields, cover, touch_cover):
    tags, holder = _id3_open(path)
    for name, cls in ID3_FRAMES:
        tags.delall(cls.__name__)
        val = fields.get(name, "").strip()
        if val:
            tags.add(cls(encoding=1, text=val))
    if touch_cover:
        tags.delall("APIC")
        if cover:
            tags.add(APIC(encoding=1, mime=detect_mime(cover), type=3, desc="Cover", data=cover))
    if holder is None:
        tags.save(path, v2_version=3)
    else:
        holder.save(v2_version=3)


def _open_vorbis(path):
    audio = FLAC(path) if file_ext(path) == ".flac" else mutagen.File(path)
    if audio is None:
        raise RuntimeError("Unsupported or damaged file.")
    return audio


def _vorbis_get(t, key):
    v = t.get(key) if t is not None else None
    return str(v[0]) if v else ""


def _read_vorbis(path):
    audio = _open_vorbis(path)
    out = {name: _vorbis_get(audio.tags, key) for name, key in VORBIS_KEYS}
    out["year"] = clean_year(out["year"])
    if isinstance(audio, FLAC):
        pics = list(audio.pictures)
    else:
        pics = []
        if audio.tags is not None:
            for b64 in audio.tags.get("metadata_block_picture", []):
                try:
                    pics.append(Picture(base64.b64decode(b64)))
                except Exception:
                    pass
    front = [x for x in pics if x.type == 3] or pics
    out["cover"] = bytes(front[0].data) if front else None
    return out


def _write_vorbis(path, fields, cover, touch_cover):
    audio = _open_vorbis(path)
    if audio.tags is None:
        audio.add_tags()
    t = audio.tags
    for name, key in VORBIS_KEYS:
        val = fields.get(name, "").strip()
        if val:
            t[key] = [val]
        elif key in t:
            del t[key]
    if touch_cover:
        if isinstance(audio, FLAC):
            audio.clear_pictures()
            if cover:
                audio.add_picture(make_picture(cover))
        else:
            if "metadata_block_picture" in t:
                del t["metadata_block_picture"]
            if cover:
                t["metadata_block_picture"] = [base64.b64encode(make_picture(cover).write()).decode("ascii")]
    audio.save()


def _read_mp4(path):
    f = MP4(path)
    t = f.tags if f.tags is not None else {}

    def first(key):
        v = t.get(key)
        return str(v[0]) if v else ""

    out = {name: first(key) for name, key in MP4_KEYS}
    out["year"] = clean_year(out["year"])
    trkn = t.get("trkn")
    out["track"] = ""
    if trkn:
        n, total = trkn[0]
        if n:
            out["track"] = f"{n}/{total}" if total else str(n)
    covr = t.get("covr")
    out["cover"] = bytes(covr[0]) if covr else None
    return out


def _write_mp4(path, fields, cover, touch_cover):
    f = MP4(path)
    if f.tags is None:
        f.add_tags()
    t = f.tags
    for name, key in MP4_KEYS:
        val = fields.get(name, "").strip()
        if val:
            t[key] = [val]
        elif key in t:
            del t[key]
    parsed = parse_track(fields.get("track", ""))
    if parsed:
        t["trkn"] = [parsed]
    elif "trkn" in t:
        del t["trkn"]
    if touch_cover:
        if cover:
            fmt_id = MP4Cover.FORMAT_PNG if detect_mime(cover) == "image/png" else MP4Cover.FORMAT_JPEG
            t["covr"] = [MP4Cover(cover, imageformat=fmt_id)]
        elif "covr" in t:
            del t["covr"]
    f.save()


def read_tags(path):
    ext = file_ext(path)
    if ext in ID3_EXTS:
        return _read_id3(path)
    if ext in MP4_EXTS:
        return _read_mp4(path)
    if ext in VORBIS_EXTS:
        return _read_vorbis(path)
    raise RuntimeError(TAGS_UNSUPPORTED)


def write_tags(path, fields, cover, touch_cover):
    ext = file_ext(path)
    if ext in ID3_EXTS:
        _write_id3(path, fields, cover, touch_cover)
    elif ext in MP4_EXTS:
        _write_mp4(path, fields, cover, touch_cover)
    elif ext in VORBIS_EXTS:
        _write_vorbis(path, fields, cover, touch_cover)
    else:
        raise RuntimeError(TAGS_UNSUPPORTED)


class ConvertWorker(QThread):
    done = Signal(bool, str)

    def __init__(self, src_path, out_path, bitrate):
        super().__init__()
        self.src_path = src_path
        self.out_path = out_path
        self.bitrate = bitrate

    def run(self):
        try:
            audio = decode_any_audio(self.src_path)
            pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)
            encode_to_mp3(pcm, self.out_path, bitrate=self.bitrate)
            self.done.emit(True, "File successfully converted to MP3!")
        except Exception as ex:
            self.done.emit(False, "Conversion error:\n" + str(ex))

class LarpStudio(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("root")
        self.setWindowTitle("Larp Studio")
        self.setWindowIcon(QIcon(resource_path("icon.ico")))
        self.setMinimumSize(620, 700)
        self.setAcceptDrops(True)

        self.src_path_original = None
        self.src = None
        self.low = None
        self.data = None
        self.pos = 0
        self.playing = False
        self.finished = False
        self.seeking = False
        self.lock = threading.Lock()
        self.conv_source_path = None
        self.worker = None
        self.tag_path = None
        self.tag_cover = None
        self.tag_cover_touched = False
        self._dots = 0
        self.dots_timer = QTimer(self, interval=380)
        self.dots_timer.timeout.connect(self._dots_tick)

        self._build_ui()

        self.stream = None
        try:
            self.stream = sd.OutputStream(samplerate=SR, channels=2,
                                          dtype="float32", callback=self._cb)
            self.stream.start()
        except Exception as ex:
            print("Audio output init warning:", ex)

        self.debounce = QTimer(self, singleShot=True, interval=250)
        self.debounce.timeout.connect(self._apply)
        self.ticker = QTimer(self, interval=33)
        self.ticker.timeout.connect(self._tick)
        self.ticker.start()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(16)

        self.header_w = QWidget()
        header_layout = QHBoxLayout(self.header_w)
        header_layout.setContentsMargins(0, 0, 0, 0)

        title_layout = QVBoxLayout()
        title_layout.setSpacing(4)
        title = QLabel("Larp Studio")
        title.setObjectName("title")
        subtitle = QLabel("v1.1.0 • by qwerty101dev")
        subtitle.setObjectName("subtitle")
        title_layout.addWidget(title)
        title_layout.addWidget(subtitle)
        header_layout.addLayout(title_layout)

        header_layout.addStretch()

        links_layout = QHBoxLayout()
        links_layout.setSpacing(8)

        gh_btn = AnimatedButton("GitHub")
        gh_btn.setObjectName("link_btn")
        gh_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://github.com/qwerty101dev")))

        tb_btn = AnimatedButton("Trashbox")
        tb_btn.setObjectName("link_btn")
        tb_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://trashbox.ru/users/qwerty101dev/")))

        pda_btn = AnimatedButton("4PDA")
        pda_btn.setObjectName("link_btn")
        pda_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://4pda.to/forum/index.php?showuser=12677480")))

        tg_btn = AnimatedButton("Telegram")
        tg_btn.setObjectName("link_btn")
        tg_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://t.me/qwerty101dev")))

        links_layout.addWidget(gh_btn)
        links_layout.addWidget(tb_btn)
        links_layout.addWidget(pda_btn)
        links_layout.addWidget(tg_btn)

        header_layout.addLayout(links_layout)
        root.addWidget(self.header_w)

        self.tabs = AnimatedTabWidget()
        root.addWidget(self.tabs)

        studio_tab = QWidget()
        st_layout = QVBoxLayout(studio_tab)
        st_layout.setContentsMargins(0, 12, 0, 0)
        st_layout.setSpacing(16)

        self.card1 = QFrame()
        self.card1.setObjectName("card")
        cl = QVBoxLayout(self.card1)
        cl.setContentsMargins(24, 24, 24, 24)
        cl.setSpacing(12)

        self.track = QLabel("Drag & drop audio here or click 'Open'")
        self.track.setObjectName("track")
        self.track.setWordWrap(True)
        cl.addWidget(self.track)

        self.seek = AnimatedSlider(Qt.Horizontal, smooth=False)
        self.seek.setRange(0, 1000)
        self.seek.sliderPressed.connect(lambda: setattr(self, "seeking", True))
        self.seek.sliderReleased.connect(self._seek_release)
        cl.addWidget(self.seek)

        self.time = QLabel("0:00 / 0:00")
        self.time.setObjectName("hint")
        cl.addWidget(self.time)

        row = QHBoxLayout()
        row.addStretch()
        self.play_btn = AnimatedButton("▶")
        self.play_btn.setObjectName("fab")
        self.play_btn.clicked.connect(self.toggle)
        self.play_btn.setEnabled(False)
        row.addWidget(self.play_btn)
        row.addStretch()
        cl.addLayout(row)
        st_layout.addWidget(self.card1)

        self.card2 = QFrame()
        self.card2.setObjectName("card")
        c2 = QVBoxLayout(self.card2)
        c2.setContentsMargins(24, 20, 24, 20)
        c2.setSpacing(8)

        self.speed, self.speed_lbl = self._slider(c2, "Speed", 50, 200, 100)
        self.bass, self.bass_lbl = self._slider(c2, "Bass Boost", 0, 100, 0)
        self.speed.valueChanged.connect(self._changed)
        self.bass.valueChanged.connect(self._changed)
        self._labels()

        st_layout.addWidget(self.card2)

        self.btns_w = QWidget()
        btns = QHBoxLayout(self.btns_w)
        btns.setContentsMargins(0, 0, 0, 0)
        self.open_btn = AnimatedButton("Open Audio")
        self.open_btn.clicked.connect(self.open_dialog)

        self.save_btn = AnimatedButton("Save")
        self.save_btn.setObjectName("tonal")
        self.save_btn.clicked.connect(self.save)
        self.save_btn.setEnabled(False)

        reset = AnimatedButton("Reset")
        reset.setObjectName("tonal")
        reset.clicked.connect(self._reset)

        btns.addWidget(self.open_btn)
        btns.addWidget(self.save_btn)
        btns.addWidget(reset)
        st_layout.addWidget(self.btns_w)

        self.tabs.addTab(studio_tab, "Studio")

        conv_tab = QWidget()
        cv_layout = QVBoxLayout(conv_tab)
        cv_layout.setContentsMargins(0, 12, 0, 0)
        cv_layout.setSpacing(16)

        self.conv_card = QFrame()
        self.conv_card.setObjectName("card")
        ccl = QVBoxLayout(self.conv_card)
        ccl.setContentsMargins(24, 24, 24, 24)
        ccl.setSpacing(16)

        self.conv_lbl = QLabel("Select any audio file (WAV, FLAC, OGG, M4A, AAC, OPUS, WMA, MP4...) or drag & drop here")
        self.conv_lbl.setObjectName("track")
        self.conv_lbl.setWordWrap(True)
        ccl.addWidget(self.conv_lbl)

        br_row = QHBoxLayout()
        br_row.addWidget(QLabel("MP3 Bitrate:"))
        br_row.addStretch()
        self.bitrate_box = QComboBox()
        self.bitrate_box.addItems(["128 kbps", "192 kbps", "256 kbps", "320 kbps"])
        self.bitrate_box.setCurrentIndex(1)
        br_row.addWidget(self.bitrate_box)
        ccl.addLayout(br_row)

        conv_hint = QLabel("Files will be decoded and exported to standard MP3 (44.1 kHz, Stereo).")
        conv_hint.setObjectName("hint")
        conv_hint.setWordWrap(True)
        ccl.addWidget(conv_hint)
        ccl.addStretch()

        conv_btns = QHBoxLayout()
        self.conv_pick_btn = AnimatedButton("Select File")
        self.conv_pick_btn.clicked.connect(self.pick_convert_file)

        self.conv_go_btn = AnimatedButton("Convert to MP3")
        self.conv_go_btn.setObjectName("tonal")
        self.conv_go_btn.setEnabled(False)
        self.conv_go_btn.clicked.connect(self.run_convert)

        conv_btns.addWidget(self.conv_pick_btn)
        conv_btns.addWidget(self.conv_go_btn)
        ccl.addLayout(conv_btns)

        cv_layout.addWidget(self.conv_card)
        self.tabs.addTab(conv_tab, "MP3 Converter")
        self._build_tags_tab()

    def _tag_field(self, layout, caption, validator=None, stretch=0):
        box = QVBoxLayout()
        box.setSpacing(4)
        cap = QLabel(caption)
        cap.setObjectName("caption")
        edit = QLineEdit()
        if validator is not None:
            edit.setValidator(QRegularExpressionValidator(QRegularExpression(validator), edit))
        box.addWidget(cap)
        box.addWidget(edit)
        layout.addLayout(box, stretch)
        return edit

    def _build_tags_tab(self):
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(0, 12, 0, 0)
        lay.setSpacing(16)

        card = QFrame()
        card.setObjectName("card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(24, 24, 24, 24)
        cl.setSpacing(14)

        self.tag_lbl = QLabel("Drag & drop audio here or click 'Open File' to edit its tags")
        self.tag_lbl.setObjectName("track")
        self.tag_lbl.setWordWrap(True)
        cl.addWidget(self.tag_lbl)

        top = QHBoxLayout()
        top.setSpacing(18)
        self.cover_w = CoverWidget(180)
        self.cover_w.clicked.connect(self.tag_pick_cover)
        top.addWidget(self.cover_w, 0, Qt.AlignTop)

        col = QVBoxLayout()
        col.setSpacing(8)
        self.tag_title = self._tag_field(col, "Title")
        self.tag_artist = self._tag_field(col, "Artist")
        self.tag_album = self._tag_field(col, "Album")
        top.addLayout(col, 1)
        cl.addLayout(top)

        self.tag_albumartist = self._tag_field(cl, "Album artist")

        row = QHBoxLayout()
        row.setSpacing(12)
        self.tag_year = self._tag_field(row, "Year", r"\d{0,4}", 1)
        self.tag_track = self._tag_field(row, "Track", r"\d{0,4}(/\d{0,4})?", 1)
        self.tag_genre = self._tag_field(row, "Genre", None, 2)
        cl.addLayout(row)
        cl.addStretch()

        self.tag_edits = {
            "title": self.tag_title,
            "artist": self.tag_artist,
            "album": self.tag_album,
            "albumartist": self.tag_albumartist,
            "year": self.tag_year,
            "track": self.tag_track,
            "genre": self.tag_genre,
        }
        lay.addWidget(card)

        btns_w = QWidget()
        tb = QHBoxLayout(btns_w)
        tb.setContentsMargins(0, 0, 0, 0)

        self.tag_open_btn = AnimatedButton("Open File")
        self.tag_open_btn.clicked.connect(self.tag_open_dialog)

        self.tag_cover_btn = AnimatedButton("Change Cover")
        self.tag_cover_btn.setObjectName("tonal")
        self.tag_cover_btn.clicked.connect(self.tag_pick_cover)

        self.tag_rm_btn = AnimatedButton("Remove Cover")
        self.tag_rm_btn.setObjectName("tonal")
        self.tag_rm_btn.clicked.connect(self.tag_remove_cover)

        self.tag_save_btn = AnimatedButton("Save Tags")
        self.tag_save_btn.clicked.connect(self.tag_save)

        tb.addWidget(self.tag_open_btn)
        tb.addWidget(self.tag_cover_btn)
        tb.addWidget(self.tag_rm_btn)
        tb.addWidget(self.tag_save_btn)
        lay.addWidget(btns_w)

        self._tag_set_enabled(False)
        self.tabs.addTab(tab, "Tag Editor")

    def _tag_set_enabled(self, flag):
        for w in list(self.tag_edits.values()) + [self.cover_w, self.tag_cover_btn,
                                                  self.tag_rm_btn, self.tag_save_btn]:
            w.setEnabled(flag)

    def tag_open_dialog(self):
        p, _ = QFileDialog.getOpenFileName(
            self,
            "Open Audio File",
            "",
            "Audio Files (*.mp3 *.wav *.aiff *.flac *.ogg *.opus *.m4a *.mp4);;All Files (*.*)"
        )
        if p:
            self.tag_load(p)

    def tag_load(self, path):
        try:
            data = read_tags(path)
        except Exception as ex:
            QMessageBox.warning(self, "Larp Studio", "Failed to read tags:\n" + str(ex))
            return
        self.tag_path = path
        for name, edit in self.tag_edits.items():
            edit.setText(data.get(name, ""))
        self.tag_cover = data.get("cover")
        self.tag_cover_touched = False
        self.cover_w.set_cover(self.tag_cover)
        self.tag_lbl.setText(os.path.basename(path))
        fade_in(self.tag_lbl, 320)
        self._tag_set_enabled(True)

    def tag_pick_cover(self):
        if not self.tag_path:
            return
        p, _ = QFileDialog.getOpenFileName(
            self,
            "Choose Cover",
            "",
            "Images (*.jpg *.jpeg *.png *.webp *.bmp);;All Files (*.*)"
        )
        if not p:
            return
        try:
            with open(p, "rb") as f:
                data = normalize_cover(f.read())
        except Exception as ex:
            QMessageBox.warning(self, "Larp Studio", "Failed to open image:\n" + str(ex))
            return
        self.tag_cover = data
        self.tag_cover_touched = True
        self.cover_w.set_cover(data)

    def tag_remove_cover(self):
        self.tag_cover = None
        self.tag_cover_touched = True
        self.cover_w.set_cover(None)

    def tag_save(self):
        if not self.tag_path:
            return
        fields = {name: edit.text().strip() for name, edit in self.tag_edits.items()}
        try:
            write_tags(self.tag_path, fields, self.tag_cover, self.tag_cover_touched)
        except PermissionError:
            QMessageBox.warning(self, "Larp Studio", "Can't write to the file. It may be open in another program or read-only.")
        except Exception as ex:
            QMessageBox.warning(self, "Larp Studio", "Save error:\n" + str(ex))
        else:
            self.tag_cover_touched = False
            QMessageBox.information(self, "Larp Studio", "Tags saved!")

    def showEvent(self, e):
        super().showEvent(e)
        if getattr(self, "_intro_done", False):
            return
        self._intro_done = True
        self.setWindowOpacity(0.0)
        self._win_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._win_anim.setDuration(320)
        self._win_anim.setStartValue(0.0)
        self._win_anim.setEndValue(1.0)
        self._win_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._win_anim.start()
        fade_in(self.header_w, 450, 0)
        fade_in(self.tabs.bar, 450, 90)
        fade_in(self.card1, 600, 160)
        fade_in(self.card2, 600, 290)
        fade_in(self.btns_w, 500, 420)

    def _slider(self, layout, name, lo, hi, val):
        head = QHBoxLayout()
        head.addWidget(QLabel(name))
        head.addStretch()
        v = QLabel()
        v.setObjectName("value")
        head.addWidget(v)
        layout.addLayout(head)

        s = AnimatedSlider(Qt.Horizontal)
        s.setRange(lo, hi)
        s.setValue(val)
        layout.addWidget(s)
        return s, v

    def _labels(self):
        self.speed_lbl.setText(f"{self.speed.value() / 100:.2f}×")
        val = self.bass.value()
        if val == 0:
            self.bass_lbl.setText("0%")
        else:
            self.bass_lbl.setText(f"{val}%")

    def _reset(self):
        self.speed.setValue(100)
        self.bass.setValue(0)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            p = u.toLocalFile()
            if os.path.isfile(p) and p.lower().endswith(AUDIO_EXTS):
                idx = self.tabs.currentIndex()
                if idx == 1:
                    self._set_convert_file(p)
                elif idx == 2:
                    self.tag_load(p)
                else:
                    self.load(p)
                break

    def _set_convert_file(self, path):
        self.conv_source_path = path
        fname = os.path.basename(path)
        self.conv_lbl.setText("Selected file:\n" + fname)
        fade_in(self.conv_lbl, 320)
        self.conv_go_btn.setEnabled(True)

    def pick_convert_file(self):
        p, _ = QFileDialog.getOpenFileName(
            self,
            "Select Audio File",
            "",
            "Audio Files (*.mp3 *.wav *.ogg *.flac *.m4a *.aac *.wma *.opus *.aiff *.webm *.mp4);;All Files (*.*)"
        )
        if p:
            self._set_convert_file(p)

    def run_convert(self):
        if not self.conv_source_path:
            return
        base_name = os.path.splitext(os.path.basename(self.conv_source_path))[0]
        out_path, _ = QFileDialog.getSaveFileName(
            self,
            "Save as MP3",
            base_name + " Edited Larp Studio.mp3",
            "MP3 (*.mp3)"
        )
        if not out_path:
            return

        bitrate = int(self.bitrate_box.currentText().split()[0])
        self.conv_go_btn.setEnabled(False)
        self.conv_pick_btn.setEnabled(False)
        self.conv_go_btn.setText("Converting")
        self._dots = 0
        self.dots_timer.start()

        self.worker = ConvertWorker(self.conv_source_path, out_path, bitrate)
        self.worker.done.connect(self._on_convert_done)
        self.worker.start()

    def _dots_tick(self):
        self._dots = (self._dots + 1) % 4
        self.conv_go_btn.setText("Converting" + "." * self._dots, animate=False)

    def _on_convert_done(self, ok, msg):
        self.dots_timer.stop()
        self.conv_go_btn.setText("Convert to MP3")
        self.conv_go_btn.setEnabled(True)
        self.conv_pick_btn.setEnabled(True)
        if ok:
            QMessageBox.information(self, "Larp Studio", msg)
        else:
            QMessageBox.warning(self, "Larp Studio", msg)

    def open_dialog(self):
        p, _ = QFileDialog.getOpenFileName(
            self,
            "Open Audio File",
            "",
            "Audio Files (*.mp3 *.wav *.ogg *.flac *.m4a *.aac *.wma *.opus *.aiff *.webm *.mp4);;All Files (*.*)"
        )
        if p:
            self.load(p)

    def load(self, path):
        try:
            stereo = decode_any_audio(path)
        except Exception as ex:
            QMessageBox.warning(self, "Larp Studio", "Failed to open file:\n" + str(ex))
            return

        with self.lock:
            self.playing = False
            self.src_path_original = path
            self.src = stereo
            sos = butter(3, 220, "low", fs=SR, output="sos")
            self.low = sosfilt(sos, self.src, axis=0).astype(np.float32)
            self.data = None
            self._apply_unlocked()
            self.pos = 0
            self.finished = False

        self.track.setText(os.path.basename(path))
        fade_in(self.track, 320)
        self.play_btn.setEnabled(True)
        self.save_btn.setEnabled(True)
        self.play_btn.setText("▶")

    def _render(self):
        if self.src is None:
            return np.zeros((0, 2), dtype=np.float32)

        amt = self.bass.value() / 100.0
        if amt <= 0.0:
            x = self.src.copy()
        else:
            bass_gain = 10 ** ((amt * 36.0) / 20.0)
            sub = self.low * bass_gain

            hard = np.clip(sub, -0.75, 0.75)
            soft = np.tanh(sub * 1.8)
            mix_factor = min(1.0, amt * 1.3)
            dist_bass = (1.0 - mix_factor) * soft + mix_factor * hard

            orig_mid = self.src - self.low
            sidechain_duck = 1.0 - (np.abs(dist_bass).mean(axis=1, keepdims=True) * amt * 0.45)
            sidechain_duck = np.clip(sidechain_duck, 0.35, 1.0)

            master_drive = 1.0 + amt * 3.5
            mixed = (orig_mid * sidechain_duck * (1.0 - amt * 0.15) + dist_bass * (0.8 + amt * 1.5)) * master_drive

            x = np.clip(mixed, -0.98, 0.98)

        n = len(x)
        m = max(1, int(n / (self.speed.value() / 100)))
        t = np.linspace(0, n - 1, m)
        idx = np.arange(n)
        out = np.empty((m, 2), dtype=np.float32)
        for c in range(2):
            out[:, c] = np.interp(t, idx, x[:, c])
        return np.ascontiguousarray(out)

    def _apply_unlocked(self):
        if self.src is None:
            return
        new = self._render()
        old_len = len(self.data) if self.data is not None and len(self.data) > 0 else 0
        frac = self.pos / old_len if old_len > 0 else 0
        self.data = new
        self.pos = int(frac * len(new))

    def _apply(self):
        with self.lock:
            self._apply_unlocked()

    def _changed(self):
        self._labels()
        self.debounce.start()

    def _cb(self, outdata, frames, time, status):
        with self.lock:
            d = self.data
            if d is None or not self.playing:
                outdata.fill(0)
                return

            if self.pos >= len(d):
                self.playing = False
                self.finished = True
                outdata.fill(0)
                return

            end = min(self.pos + frames, len(d))
            chunk = d[self.pos:end]
            outdata[:len(chunk)] = chunk
            outdata[len(chunk):] = 0
            self.pos = end
            if end >= len(d):
                self.playing = False
                self.finished = True

    def toggle(self):
        with self.lock:
            if self.data is None:
                return
            if self.finished:
                self.pos = 0
                self.finished = False
            self.playing = not self.playing
            is_playing = self.playing
        self.play_btn.setText("II" if is_playing else "▶")

    def _seek_release(self):
        with self.lock:
            if self.data is not None and len(self.data) > 0:
                self.pos = int(self.seek.value() / 1000 * len(self.data))
                self.finished = False
        self.seeking = False

    def _tick(self):
        with self.lock:
            if self.finished:
                self.finished = False
                self.pos = 0
                self.play_btn.setText("▶")

            d = self.data
            if d is None or len(d) == 0:
                return
            total = len(d)
            current_pos = self.pos

        if not self.seeking:
            self.seek.setValue(int(current_pos / total * 1000))
        t = fmt(current_pos / SR) + " / " + fmt(total / SR)
        if t != self.time.text():
            self.time.setText(t)

    def save(self):
        if self.src is None:
            return

        default_name = "audio Edited Larp Studio.mp3"
        if self.src_path_original:
            base_name = os.path.splitext(os.path.basename(self.src_path_original))[0]
            default_name = base_name + " Edited Larp Studio.mp3"

        path, _ = QFileDialog.getSaveFileName(self, "Save Audio", default_name,
                                              "MP3 (*.mp3);;WAV (*.wav)")
        if not path:
            return
        try:
            with self.lock:
                rendered = self._render()
            pcm = (np.clip(rendered, -1, 1) * 32767).astype(np.int16)

            path_lower = path.lower()
            if path_lower.endswith(".wav"):
                with wave.open(path, "wb") as w:
                    w.setnchannels(2)
                    w.setsampwidth(2)
                    w.setframerate(SR)
                    w.writeframes(pcm.tobytes())
            else:
                if not path_lower.endswith(".mp3"):
                    path += ".mp3"
                encode_to_mp3(pcm, path, bitrate=192)
            QMessageBox.information(self, "Larp Studio", "Done! File saved successfully.")
        except Exception as ex:
            QMessageBox.warning(self, "Larp Studio", "Save error:\n" + str(ex))

    def closeEvent(self, e):
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
        super().closeEvent(e)

def handle_exception(exc_type, exc_value, exc_tb):
    err = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    QMessageBox.critical(None, "Critical Error - Larp Studio", err)

if __name__ == "__main__":
    sys.excepthook = handle_exception

    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("larp.studio.app")
    except Exception:
        pass

    app = QApplication(sys.argv)
    app.setWindowIcon(QIcon(resource_path("icon.ico")))
    family = load_app_font()
    base_font = QFont()
    base_font.setFamilies([family, FALLBACK_FONT])
    app.setFont(base_font)
    app.setStyleSheet(QSS.replace("__FONT__", family))
    w = LarpStudio()
    w.show()
    sys.exit(app.exec())
