"""Custom-painted widgets: invisible tile wrapper, 3D video surface, seamless backdrop, top bar."""

from __future__ import annotations

import math
from typing import Optional

from . import win32
from .designs import DESIGN_ORDER, DESIGNS, qcolor
from .models import Game
from .qt import QtCore, QtGui, QtWidgets, Signal

QPoint = QtCore.QPoint
QPointF = QtCore.QPointF
QRectF = QtCore.QRectF
QSize = QtCore.QSize
Qt = QtCore.Qt
QTimer = QtCore.QTimer

QBrush = QtGui.QBrush
QColor = QtGui.QColor
QFont = QtGui.QFont
QFontMetricsF = QtGui.QFontMetricsF
QIcon = QtGui.QIcon
QLinearGradient = QtGui.QLinearGradient
QPainter = QtGui.QPainter
QPainterPath = QtGui.QPainterPath
QPen = QtGui.QPen
QPixmap = QtGui.QPixmap
QPolygonF = QtGui.QPolygonF
QRadialGradient = QtGui.QRadialGradient
QTransform = QtGui.QTransform

QButtonGroup = QtWidgets.QButtonGroup
QFrame = QtWidgets.QFrame
QHBoxLayout = QtWidgets.QHBoxLayout
QLabel = QtWidgets.QLabel
QPushButton = QtWidgets.QPushButton
QSizePolicy = QtWidgets.QSizePolicy
QVBoxLayout = QtWidgets.QVBoxLayout
QWidget = QtWidgets.QWidget

_FONT_FALLBACKS = {
    "Cascadia Mono": ["Cascadia Mono", "Consolas", "Courier New"],
    "Segoe UI Variable Display": ["Segoe UI Variable Display", "Segoe UI Variable Text", "Segoe UI"],
    "Segoe UI Semibold": ["Segoe UI Semibold", "Segoe UI Variable Display", "Segoe UI"],
    "Georgia": ["Georgia", "Cambria", "Times New Roman"],
}
_WEIGHTS = {
    100: QFont.Weight.Thin, 200: QFont.Weight.ExtraLight, 300: QFont.Weight.Light,
    400: QFont.Weight.Normal, 500: QFont.Weight.Medium, 600: QFont.Weight.DemiBold,
    700: QFont.Weight.Bold, 800: QFont.Weight.ExtraBold, 900: QFont.Weight.Black,
}

AA_HINTS = (
    QPainter.RenderHint.Antialiasing
    | QPainter.RenderHint.TextAntialiasing
    | QPainter.RenderHint.SmoothPixmapTransform
)


def make_font(family: str, size: float, weight: int = 400, spacing: float = 0.0,
              italic: bool = False) -> QFont:
    f = QFont()
    f.setFamilies(_FONT_FALLBACKS.get(family, [family, "Segoe UI"]))
    f.setPointSizeF(size)
    f.setWeight(_WEIGHTS.get(int(round(weight / 100.0)) * 100, QFont.Weight.Normal))
    f.setItalic(italic)
    if spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


def with_alpha(color, alpha: float) -> QColor:
    c = qcolor(color)
    c.setAlphaF(max(0.0, min(1.0, c.alphaF() * alpha)))
    return c


def mix_color(c1: QColor, c2: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor(
        int(round(c1.red() + (c2.red() - c1.red()) * t)),
        int(round(c1.green() + (c2.green() - c1.green()) * t)),
        int(round(c1.blue() + (c2.blue() - c1.blue()) * t)),
        int(round(c1.alpha() + (c2.alpha() - c1.alpha()) * t)),
    )


def card_shape_path(r: QRectF, style_id: int, radius: float) -> QPainterPath:
    """Exact card silhouette matching shader.py's mv_sd_card."""
    path = QPainterPath()
    if style_id == 1:
        # Cyber Visor: asymmetric chamfered octagon (bold TR/BL, micro TL/BR)
        cb = min(radius, r.width() * 0.18, r.height() * 0.25)
        cs = cb * 0.32
        path.addPolygon(QPolygonF([
            QPointF(r.left() + cs, r.top()),
            QPointF(r.right() - cb, r.top()),
            QPointF(r.right(), r.top() + cb),
            QPointF(r.right(), r.bottom() - cs),
            QPointF(r.right() - cs, r.bottom()),
            QPointF(r.left() + cb, r.bottom()),
            QPointF(r.left(), r.bottom() - cb),
            QPointF(r.left(), r.top() + cs),
        ]))
        path.closeSubpath()
    elif style_id == 4:
        # Forged Ember: symmetrical 4-corner armored chamfer
        c = min(radius, r.width() * 0.16, r.height() * 0.22)
        path.addPolygon(QPolygonF([
            QPointF(r.left() + c, r.top()),
            QPointF(r.right() - c, r.top()),
            QPointF(r.right(), r.top() + c),
            QPointF(r.right(), r.bottom() - c),
            QPointF(r.right() - c, r.bottom()),
            QPointF(r.left() + c, r.bottom()),
            QPointF(r.left(), r.bottom() - c),
            QPointF(r.left(), r.top() + c),
        ]))
        path.closeSubpath()
    elif radius > 0:
        rr = min(radius, r.width() / 2, r.height() / 2)
        path.addRoundedRect(r, rr, rr)
    else:
        path.addRect(r)
    return path


def paint_seamless_backdrop(p: QPainter, rect: QRectF, design: dict,
                            win_rect: QRectF) -> None:
    """Paint the unified window-space backdrop (matches shader.py mv_backdrop)."""
    bgc = qcolor(design.get("bg_center", design["plate"]))
    bge = qcolor(design.get("bg_edge", design["plate"]))
    cx = win_rect.left() + win_rect.width() * 0.50
    cy = win_rect.top() + win_rect.height() * 0.24
    rad = max(win_rect.width(), win_rect.height()) * 0.90
    g = QRadialGradient(QPointF(cx, cy), max(1.0, rad))
    g.setColorAt(0.0, bgc)
    g.setColorAt(1.0, bge)
    p.fillRect(rect, QBrush(g))

    grid = float(design.get("bg_grid", 0.0))
    if grid > 0.001:
        p.save()
        p.setPen(QPen(QColor(255, 255, 255, int(min(255, grid * 255 * 0.7))), 1.0))
        step = 34.0
        ox = win_rect.left()
        oy = win_rect.top()
        x = ox + math.floor((rect.left() - ox) / step) * step
        while x <= rect.right():
            p.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            x += step
        y = oy + math.floor((rect.top() - oy) / step) * step
        while y <= rect.bottom():
            p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            y += step
        p.restore()


def paint_soft_shadow(p: QPainter, rect: QRectF, style_id: int, radius: float,
                      ox: float, oy: float, alpha: float, spread: float) -> None:
    if alpha <= 0.005 or spread <= 0.5:
        return
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    layers = 5
    for i in range(layers, 0, -1):
        frac = i / layers
        grow = spread * frac
        r = rect.adjusted(-grow * 0.55, -grow * 0.35, grow * 0.55, grow * 0.85)
        r.translate(ox * frac, oy * frac)
        a = alpha * (1.0 - frac * 0.72) / (layers * 0.58)
        p.setBrush(QColor(0, 0, 0, int(max(0, min(255, a * 255)))))
        p.drawPath(card_shape_path(r, style_id, radius + grow * 0.3))
    p.restore()


# ============================================================================
# Video surface (native window MPV renders into, with matching 3D fallback)
# ============================================================================

class VideoSurface(QWidget):
    """Native child window for MPV (``--wid``).

    MPV paints the tilting 3D card + sculpted border + hover-only subtitle title
    directly inside this HWND. Before MPV attaches (or for preview rendering),
    Qt paints a matching preview of the exact same 3D card frame & hover title.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(0, 0)
        self._design: Optional[dict] = None
        self._game: Optional[Game] = None
        self._preview: Optional[QPixmap] = None
        self._tile_uv: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
        self._tx = self._ty = self._hover = self._prox = 0.0
        self._mx = self._my = 0.5
        self._status_text = ""
        self._radius = 0
        self._children: list[int] = []
        self._region_key = None
        self._tries = 0
        self._attach_timer = QTimer(self)
        self._attach_timer.setInterval(120)
        self._attach_timer.timeout.connect(self._try_attach)

    def sizeHint(self) -> QSize:
        return QSize(460, 260)

    def minimumSizeHint(self) -> QSize:
        return QSize(60, 36)

    def set_context(self, design: dict, game: Game) -> None:
        self._design = design
        self._game = game
        self.update()

    def set_tile_uv(self, uv: tuple[float, float, float, float]) -> None:
        self._tile_uv = uv
        if not self._children:
            self.update()

    def set_status_text(self, text: str) -> None:
        self._status_text = text
        if not self._children:
            self.update()

    def set_preview_pixmap(self, pixmap: Optional[QPixmap]) -> None:
        self._preview = pixmap
        self.update()

    def set_tilt_state(self, tx: float, ty: float, hover: float, prox: float,
                       mx: float, my: float) -> None:
        self._tx, self._ty, self._hover, self._prox = tx, ty, hover, prox
        self._mx, self._my = mx, my
        if not self._children:
            self.update()

    def set_radius(self, radius: int) -> None:
        if radius != self._radius:
            self._radius = max(0, int(radius))
            self._apply_regions(force=True)

    def begin_attach(self) -> None:
        self._children = []
        self._tries = 0
        self._attach_timer.start()

    def _try_attach(self) -> None:
        self._tries += 1
        kids = win32.child_windows(int(self.winId()))
        if kids:
            for hwnd in kids:
                win32.disable_input(hwnd)
            self._children = kids
            self._apply_regions(force=True)
            self._attach_timer.stop()
        elif self._tries > 40:
            self._attach_timer.stop()

    def paintEvent(self, event):
        p = QPainter(self)
        w, h = float(self.width()), float(self.height())
        if not self._design or w < 16 or h < 16:
            p.fillRect(self.rect(), QColor("#07090e"))
            return

        p.setRenderHints(AA_HINTS)
        d = self._design
        s = d["shader"]
        style_id = int(d.get("style_id", 0))

        # 1. Seamless window-space backdrop (zero visible tile edges)
        tx0, ty0, tx1, ty1 = self._tile_uv
        dw = max(0.001, tx1 - tx0)
        dh = max(0.001, ty1 - ty0)
        win_w = w / dw
        win_h = h / dh
        win_rect = QRectF(-tx0 * win_w, -ty0 * win_h, win_w, win_h)
        paint_seamless_backdrop(p, QRectF(0, 0, w, h), d, win_rect)

        # 2. Tilted 3D card geometry
        inset = float(s.get("inset", 15))
        rad = float(s.get("radius", 16))
        fw = float(s.get("frame_w", 5.0))
        tx, ty, hv, pr = self._tx, self._ty, self._hover, self._prox
        energy = max(hv, 0.42 * pr)
        lift = 1.0 + float(s.get("lift", 0.026)) * (0.28 * pr + 0.72 * hv)
        tilt_rad = math.radians(float(s.get("angle", 9.0)))

        card = QRectF(inset, inset, max(12.0, w - 2 * inset), max(12.0, h - 2 * inset))
        cx, cy = card.center().x(), card.center().y()

        # Soft perspective drop shadow
        sh_a = float(s.get("shadow", 0.7)) * (0.36 + 0.34 * energy)
        paint_soft_shadow(
            p, card, style_id, rad,
            ox=-tx * 7.0, oy=4.0 + 4.5 * hv - ty * 4.5,
            alpha=sh_a * (0.42 if d.get("light_mode") else 0.92),
            spread=9.0 + 5.0 * hv,
        )

        # Outer ambient glow hugging the card silhouette
        glow_str = float(s.get("glow", 0.0)) * (0.14 + 0.42 * pr + 0.44 * hv)
        if glow_str > 0.01:
            gc = qcolor(s.get("glow_color", d["accent"]))
            p.save()
            p.setBrush(Qt.BrushStyle.NoBrush)
            gpath = card_shape_path(card, style_id, rad)
            for i in range(5, 0, -1):
                frac = i / 5.0
                pen = QPen(with_alpha(gc, min(0.55, glow_str * 0.24 * (1.2 - frac * 0.5))), 14.0 * frac)
                pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                p.setPen(pen)
                p.drawPath(gpath)
            p.restore()

        # Rigid 3D rotation transform shared by BOTH video AND sculpted border!
        p.save()
        tf = QTransform()
        tf.translate(cx, cy)
        tf.scale(lift * (1.0 - abs(tx) * math.sin(tilt_rad) * 0.10),
                 lift * (1.0 - abs(ty) * math.sin(tilt_rad) * 0.10))
        tf.shear(-ty * math.sin(tilt_rad) * 0.14, -tx * math.sin(tilt_rad) * 0.08)
        tf.translate(-cx, -cy)
        p.setTransform(tf)

        outer_path = card_shape_path(card, style_id, rad)
        inner_card = card.adjusted(fw, fw, -fw, -fw)
        inner_path = card_shape_path(inner_card, style_id, max(0.0, rad - fw * 0.8))

        # 3. Video content clipped cleanly inside the sculpted border
        p.save()
        p.setClipPath(outer_path)
        if self._preview and not self._preview.isNull():
            par = float(s.get("parallax", 0.046))
            zoom = 1.0 + par * (2.35 + 0.65 * hv)
            pm = self._preview
            scale = max(card.width() / max(1, pm.width()), card.height() / max(1, pm.height())) * zoom
            pw, ph = pm.width() * scale, pm.height() * scale
            p.drawPixmap(QRectF(cx - pw / 2 - tx * par * pw * 0.78,
                                cy - ph / 2 - ty * par * ph * 0.78, pw, ph),
                         pm, QRectF(pm.rect()))
        else:
            acc = qcolor(d["accent"])
            bg_g = QLinearGradient(card.topLeft(), card.bottomRight())
            bg_g.setColorAt(0.0, mix_color(QColor("#141926"), acc, 0.25))
            bg_g.setColorAt(1.0, QColor("#090b12"))
            p.fillRect(card, QBrush(bg_g))

        # Vignette
        vig = float(s.get("vignette", 0.14))
        if vig > 0.01:
            vg = QRadialGradient(card.center(), max(card.width(), card.height()) * 0.72)
            vg.setColorAt(0.50, QColor(0, 0, 0, 0))
            vg.setColorAt(1.0, QColor(0, 0, 0, int(min(185, vig * 460))))
            p.fillRect(card, QBrush(vg))

        # Prism crystalline holo shimmer
        foil = float(s.get("foil", 0.0))
        if foil > 0.01:
            fm = foil * (0.14 + 0.30 * pr + 0.56 * hv)
            sh = tx * card.width() * 0.35
            fg = QLinearGradient(card.left() + sh, card.top(), card.right() + sh, card.bottom())
            fg.setColorAt(0.0, QColor(180, 120, 255, int(fm * 90)))
            fg.setColorAt(0.4, QColor(103, 232, 249, int(fm * 115)))
            fg.setColorAt(0.7, QColor(244, 180, 255, int(fm * 95)))
            fg.setColorAt(1.0, QColor(129, 140, 248, int(fm * 80)))
            p.fillRect(card, QBrush(fg))

        # Hover-only bottom subtitle scrim inside the trailer
        if hv > 0.01:
            scrim = QLinearGradient(0, card.top() + card.height() * 0.58, 0, card.bottom())
            scrim.setColorAt(0.0, QColor(0, 0, 0, 0))
            scrim.setColorAt(1.0, QColor(0, 0, 0, int(hv * 195)))
            p.fillRect(card, QBrush(scrim))

        # Specular glass sheen following cursor
        glare = float(s.get("glare", 0.45)) * (0.26 * pr + 0.74 * hv)
        if glare > 0.01:
            gx = card.left() + card.width() * self._mx
            gy = card.top() + card.height() * self._my
            gg = QRadialGradient(QPointF(gx, gy), max(card.width(), card.height()) * 0.55)
            gg.setColorAt(0.0, QColor(248, 250, 255, int(min(105, glare * 110))))
            gg.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.fillRect(card, QBrush(gg))
        p.restore()

        # 4. Sculpted 3D border hugging the video edge & rotating with it
        self._paint_sculpted_frame(p, card, inner_card, outer_path, inner_path, style_id, fw, rad)
        p.restore()

        # 5. Hover-only title overlay INSIDE the bottom of the trailer (matches MPV ASS overlay)
        if hv > 0.02 and self._game:
            self._paint_hover_title(p, card, d, hv, tx, ty)

        if self._status_text:
            p.setFont(make_font("Cascadia Mono", 8.5, 700, 1.0))
            p.setPen(qcolor(d["accent"]))
            p.drawText(card.adjusted(12, 10, -14, -10),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
                       self._status_text.upper())

    def _paint_sculpted_frame(self, p: QPainter, card: QRectF, inner: QRectF,
                              outer_path: QPainterPath, inner_path: QPainterPath,
                              style_id: int, fw: float, rad: float) -> None:
        d = self._design
        s = d["shader"]
        fa = qcolor(s.get("frame_a", d["accent"]))
        fb = qcolor(s.get("frame_b", d["accent2"]))
        hv, pr = self._hover, self._prox
        energy = max(hv, 0.42 * pr)
        ring = outer_path.subtracted(inner_path)

        gx = card.left() + card.width() * self._mx
        gy = card.top() + card.height() * self._my

        p.save()
        if style_id == 0:
            # Liquid Sapphire Glass bevel
            g = QLinearGradient(card.topLeft(), card.bottomRight())
            g.setColorAt(0.0, with_alpha(fa, 0.48 + 0.30 * energy))
            g.setColorAt(1.0, with_alpha(fb, 0.25 + 0.28 * energy))
            p.fillPath(ring, QBrush(g))
            rg = QRadialGradient(QPointF(gx, gy), max(card.width(), card.height()) * 0.55)
            rg.setColorAt(0.0, with_alpha("#ffffff", 0.85 * energy))
            rg.setColorAt(0.45, with_alpha(fa, 0.55 * energy))
            rg.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QBrush(rg), 1.6))
            p.drawPath(outer_path)
            p.setPen(QPen(QColor(255, 255, 255, 52), 0.9))
            p.drawPath(outer_path)
            p.setPen(QPen(QColor(0, 0, 0, 120), 1.0))
            p.drawPath(inner_path)
        elif style_id == 1:
            # Cyber Visor: dark titanium bevel + bright cyan/magenta corner clamp brackets
            p.fillPath(ring, QColor("#121720"))
            g = QLinearGradient(card.topLeft(), card.bottomRight())
            g.setColorAt(0.0, with_alpha(fa, 0.55 + 0.40 * energy))
            g.setColorAt(1.0, with_alpha(fb, 0.45 + 0.40 * energy))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QBrush(g), 1.5))
            p.drawPath(outer_path)
            # Corner clamp accents
            p.setClipPath(ring)
            rg = QRadialGradient(QPointF(gx, gy), max(card.width(), card.height()) * 0.55)
            rg.setColorAt(0.0, with_alpha(fa, 0.95 * energy))
            rg.setColorAt(1.0, with_alpha(fa, 0.0))
            p.fillRect(card, QBrush(rg))
            p.setPen(QPen(with_alpha(fa, 0.85 + 0.15 * energy), 3.2))
            k = 34.0
            for x0, y0, dx, dy in (
                (card.left(), card.top(), 1, 1),
                (card.right(), card.bottom(), -1, -1),
            ):
                p.drawPolyline(QPolygonF([QPointF(x0, y0 + dy * k), QPointF(x0, y0), QPointF(x0 + dx * k, y0)]))
            p.setPen(QPen(with_alpha(fb, 0.85 + 0.15 * energy), 3.4))
            cb = min(rad, card.width() * 0.18, card.height() * 0.25)
            p.drawLine(QPointF(card.right() - cb - 14, card.top() + 1.5), QPointF(card.right() - cb, card.top() + 1.5))
            p.drawLine(QPointF(card.right() - cb, card.top() + 1.5), QPointF(card.right() - 1.5, card.top() + cb))
            p.drawLine(QPointF(card.left() + 1.5, card.bottom() - cb), QPointF(card.left() + cb, card.bottom() - 1.5))
            p.drawLine(QPointF(card.left() + cb, card.bottom() - 1.5), QPointF(card.left() + cb + 14, card.bottom() - 1.5))
        elif style_id == 2:
            # Prism Collector: 3-tier metallic holographic slab
            hue = (0.72 + 0.18 * self._tx) % 1.0
            hg = QLinearGradient(card.topLeft(), card.bottomRight())
            hg.setColorAt(0.0, QColor.fromHsvF(hue, 0.52, 0.96))
            hg.setColorAt(0.35, QColor.fromHsvF((hue + 0.18) % 1.0, 0.56, 0.98))
            hg.setColorAt(0.70, QColor.fromHsvF((hue + 0.36) % 1.0, 0.48, 0.96))
            hg.setColorAt(1.0, QColor.fromHsvF((hue + 0.54) % 1.0, 0.55, 0.95))
            p.fillPath(ring, QBrush(hg))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(235, 240, 255, int(150 + 90 * energy)), 1.4))
            p.drawPath(outer_path)
            p.setPen(QPen(QColor(220, 226, 245, 130), 1.0))
            p.drawPath(inner_path)
        elif style_id == 3:
            # Gilded Cinema: ebony inlay + brushed antique-gold outer bevel + inner pinstripe + Deco corners
            p.fillPath(ring, QColor("#15110d"))
            gg = QLinearGradient(card.topLeft(), card.bottomRight())
            gg.setColorAt(0.0, fa.lighter(108))
            gg.setColorAt(0.5, fb)
            gg.setColorAt(1.0, fa)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QBrush(gg), 2.0))
            p.drawPath(outer_path)
            p.setPen(QPen(with_alpha(fa, 0.72 + 0.25 * energy), 1.0))
            p.drawPath(inner_path)
            p.setClipPath(ring)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(with_alpha(fa, 0.85))
            for cx0, cy0 in ((card.left(), card.top()), (card.right() - 14, card.top()),
                             (card.left(), card.bottom() - 14), (card.right() - 14, card.bottom() - 14)):
                p.drawRect(QRectF(cx0, cy0, 14, 14))
        elif style_id == 4:
            # Forged Ember: brushed gunmetal armor + glowing molten seam
            sg = QLinearGradient(card.topLeft(), card.bottomRight())
            sg.setColorAt(0.0, QColor("#2c292b"))
            sg.setColorAt(0.5, QColor("#191718"))
            sg.setColorAt(1.0, QColor("#262223"))
            p.fillPath(ring, QBrush(sg))
            mid_rect = card.adjusted(fw * 0.48, fw * 0.48, -fw * 0.48, -fw * 0.48)
            mid_path = card_shape_path(mid_rect, style_id, max(0.0, rad - fw * 0.45))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(with_alpha(fa, 0.55 + 0.45 * energy), 1.8))
            p.drawPath(mid_path)
            rg = QRadialGradient(QPointF(gx, gy), max(card.width(), card.height()) * 0.48)
            rg.setColorAt(0.0, with_alpha(fb, 0.95 * energy))
            rg.setColorAt(0.5, with_alpha(fa, 0.55 * energy))
            rg.setColorAt(1.0, with_alpha(fa, 0.0))
            p.setPen(QPen(QBrush(rg), 2.2))
            p.drawPath(mid_path)
            p.setPen(QPen(QColor(255, 255, 255, 42), 1.0))
            p.drawPath(outer_path)
        else:
            # Ceramic Gallery: sculpted matte porcelain white mat + recessed inner shadow
            cg = QLinearGradient(card.topLeft(), card.bottomLeft())
            cg.setColorAt(0.0, fa)
            cg.setColorAt(1.0, fb)
            p.fillPath(ring, QBrush(cg))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(15, 23, 42, 34), 1.1))
            p.drawPath(inner_path)
            p.setPen(QPen(QColor(255, 255, 255, 210), 1.0))
            p.drawPath(outer_path)
        p.restore()

    def _paint_hover_title(self, p: QPainter, card: QRectF, d: dict,
                           hv: float, tx: float, ty: float) -> None:
        tcfg = d.get("title", {})
        name = self._game.name.upper() if tcfg.get("upper") else self._game.name
        f = make_font(
            tcfg.get("font", "Segoe UI Semibold"),
            float(tcfg.get("size", 15.0)),
            int(tcfg.get("weight", 600)),
            float(tcfg.get("spacing", 0.4)),
        )
        p.save()
        p.setOpacity(max(0.0, min(1.0, hv)))
        p.setFont(f)
        slide = (1.0 - hv) * 10.0
        box = QRectF(
            card.left() + 22 + tx * 3.0,
            card.bottom() - 48 + slide + ty * 2.0,
            card.width() - 44,
            34,
        )
        align = (Qt.AlignmentFlag.AlignLeft if tcfg.get("align") == "left" else Qt.AlignmentFlag.AlignHCenter) | Qt.AlignmentFlag.AlignVCenter
        txt_col = qcolor(tcfg.get("color", "#ffffff"))

        if tcfg.get("accent_bar"):
            bar = QRectF(box.left(), box.center().y() - 8, 3.5, 16)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qcolor(d["accent"]))
            p.drawRoundedRect(bar, 1.5, 1.5)
            box.adjust(12, 0, 0, 0)

        fm = QFontMetricsF(f)
        elided = fm.elidedText(name, Qt.TextElideMode.ElideRight, max(20.0, box.width()))
        # Soft subtitle shadow
        p.setPen(QColor(0, 0, 0, 175))
        p.drawText(box.translated(0, 1.5), align, elided)
        p.setPen(txt_col)
        p.drawText(box, align, elided)
        p.restore()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_regions()

    def _apply_regions(self, force: bool = False) -> None:
        if not win32.IS_WINDOWS:
            return
        hwnd = int(self.winId())
        w, h = win32.client_size(hwnd)
        if w <= 0 or h <= 0:
            return
        r = int(round(self._radius * self.devicePixelRatioF()))
        key = (w, h, r, tuple(self._children))
        if not force and key == self._region_key:
            return
        self._region_key = key
        if r > 0 or force:
            win32.set_round_region(hwnd, w, h, r)
            for child in self._children:
                cw, ch = win32.client_size(child)
                if cw > 0 and ch > 0:
                    win32.set_round_region(child, cw, ch, r)


# ============================================================================
# Game tile (completely invisible wrapper — zero outer square / border)
# ============================================================================

class GameTile(QWidget):
    """Invisible zero-chrome tile: the video surface fills 100% of the tile."""

    request_menu = Signal(object, QPoint)   # tile, global pos
    request_toggle_pause = Signal(str)      # game_id
    status_changed = Signal(str, str)       # game_id, status_text

    def __init__(self, game: Game, design: dict, index: int = 0, parent=None):
        super().__init__(parent)
        self.game = game
        self.index = index
        self.design = design
        self.is_playing = False
        self.is_paused = False
        # live tilt & proximity state (driven by TiltEngine)
        self.tx = self.ty = self.hover = self.prox = 0.0
        self.mx = self.my = 0.5
        self.tile_uv: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
        # status
        self.status_text = ""
        self.status_kind = ""
        self.progress = -1.0
        self._status_token = 0

        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(0, 0)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)
        self.surface = VideoSurface(self)
        self._layout.addWidget(self.surface, stretch=1)
        self.set_design(design)

    def sizeHint(self) -> QSize:
        return QSize(460, 260)

    def minimumSizeHint(self) -> QSize:
        return QSize(60, 36)

    def set_design(self, design: dict) -> None:
        self.design = design
        self.surface.set_context(design, self.game)

    def set_tile_uv(self, uv: tuple[float, float, float, float]) -> None:
        self.tile_uv = uv
        self.surface.set_tile_uv(uv)

    def surface_radius(self, tilt_mode: str) -> int:
        if tilt_mode == "shader":
            return 0
        return int(self.design["shader"].get("radius", 12))

    def recreate_surface(self) -> None:
        old = self.surface
        preview = old._preview
        self._layout.removeWidget(old)
        old.hide()
        old.setParent(None)
        old.deleteLater()
        self.surface = VideoSurface(self)
        self.surface.set_context(self.design, self.game)
        self.surface.set_tile_uv(self.tile_uv)
        if preview is not None:
            self.surface.set_preview_pixmap(preview)
        self._layout.insertWidget(0, self.surface, stretch=1)

    def invalidate(self) -> None:
        self.surface.set_context(self.design, self.game)

    def set_tilt(self, tx: float, ty: float, hover: float, prox: float,
                 mx: float, my: float) -> None:
        self.tx, self.ty = tx, ty
        self.hover, self.prox = hover, prox
        self.mx, self.my = mx, my
        self.surface.set_tilt_state(tx, ty, hover, prox, mx, my)

    def _emit_status(self) -> None:
        txt = self.status_text
        if 0 <= self.progress < 100 and self.status_kind in ("busy", ""):
            txt = f"{txt} {int(self.progress)}%" if txt else f"{int(self.progress)}%"
        self.surface.set_status_text(txt)
        self.status_changed.emit(self.game.id, txt)

    def set_paused(self, paused: bool) -> None:
        self.is_paused = paused
        if paused:
            self.set_status("Paused", "paused", auto_hide=False)
        elif self.status_kind == "paused":
            self.clear_status()

    def set_status(self, text: str, kind: str = "info", auto_hide: bool = False) -> None:
        self._status_token += 1
        self.status_text, self.status_kind = text, kind
        if auto_hide:
            token = self._status_token
            QTimer.singleShot(2200, lambda: self._expire_status(token))
        self._emit_status()

    def _expire_status(self, token: int) -> None:
        if token == self._status_token:
            self.clear_status()

    def clear_status(self) -> None:
        self._status_token += 1
        self.status_text, self.status_kind = "", ""
        if self.is_paused:
            self.status_text, self.status_kind = "Paused", "paused"
        self._emit_status()

    def set_progress(self, pct: float) -> None:
        self.progress = pct
        if pct >= 100:
            QTimer.singleShot(1200, self._hide_progress)
        self._emit_status()

    def _hide_progress(self) -> None:
        if self.progress >= 100:
            self.progress = -1.0
            self._emit_status()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.request_toggle_pause.emit(self.game.id)
            event.accept()
        else:
            super().mousePressEvent(event)

    def contextMenuEvent(self, event):
        self.request_menu.emit(self, event.globalPos())
        event.accept()


# ============================================================================
# Seamless Backdrop (matches shader.py mv_backdrop pixel-for-pixel)
# ============================================================================

class Backdrop(QWidget):
    """Window canvas painted identically to the GLSL shader's outer background."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._design: Optional[dict] = None
        self._transparent = False

    def set_design(self, design: dict) -> None:
        self._design = design
        self.update()

    def set_ambient(self, on: bool) -> None:
        pass

    def set_transparent(self, on: bool) -> None:
        self._transparent = on
        self.update()

    def set_suspended(self, suspended: bool) -> None:
        pass

    def paintEvent(self, event):
        if self._transparent or not self._design:
            return
        p = QPainter(self)
        r = QRectF(0, 0, self.width(), self.height())
        paint_seamless_backdrop(p, r, self._design, r)


# ============================================================================
# Top bar (minimal studio header + segmented design switcher)
# ============================================================================

def _swatch_icon(colors: tuple[str, str], size: int = 12) -> QIcon:
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    g = QLinearGradient(0, 0, size, size)
    g.setColorAt(0.0, QColor(colors[0]))
    g.setColorAt(1.0, QColor(colors[1]))
    p.setPen(QPen(QColor(128, 128, 128, 95), 0.9))
    p.setBrush(QBrush(g))
    p.drawEllipse(QRectF(1.2, 1.2, size - 2.4, size - 2.4))
    p.end()
    return QIcon(pm)


class LogoMark(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._d: Optional[dict] = None
        self.setFixedSize(116, 36)

    def set_design(self, d: dict) -> None:
        self._d = d
        self.update()

    def paintEvent(self, event):
        if not self._d:
            return
        d = self._d
        p = QPainter(self)
        p.setRenderHints(AA_HINTS)
        cy = self.height() / 2.0
        acc = qcolor(d["accent"])
        acc2 = qcolor(d["accent2"])

        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(with_alpha(acc2, 0.35))
        p.drawRoundedRect(QRectF(2, cy - 8, 13, 16), 3, 3)
        g = QLinearGradient(6, cy - 8, 21, cy + 8)
        g.setColorAt(0.0, acc)
        g.setColorAt(1.0, acc2)
        p.setBrush(QBrush(g))
        p.drawRoundedRect(QRectF(7, cy - 7, 13, 14), 3, 3)
        p.restore()

        f = make_font(d.get("ui_font", "Segoe UI Variable Display"), 11.5, 800, 3.6)
        p.setFont(f)
        p.setPen(qcolor(d["text"]))
        p.drawText(QRectF(28, 0, self.width() - 28, self.height()),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "MOTIV")


class TopBar(QWidget):
    design_selected = Signal(str)
    tilt_clicked = Signal()
    pause_clicked = Signal()
    menu_requested = Signal(QPoint)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._d: Optional[dict] = None
        self.setFixedHeight(50)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 0, 14, 0)
        lay.setSpacing(8)

        self.logo = LogoMark()
        lay.addWidget(self.logo)
        self.info = QLabel()
        self.info.setObjectName("info")
        lay.addWidget(self.info)
        lay.addStretch(1)

        self.switcher = QFrame()
        self.switcher.setObjectName("switcher")
        sw_lay = QHBoxLayout(self.switcher)
        sw_lay.setContentsMargins(4, 4, 4, 4)
        sw_lay.setSpacing(3)

        self.chip_group = QButtonGroup(self)
        self.chip_group.setExclusive(True)
        self.chips: dict[str, QPushButton] = {}
        for i, did in enumerate(DESIGN_ORDER):
            meta = DESIGNS[did]
            b = QPushButton(meta["short"])
            b.setObjectName("chip")
            b.setCheckable(True)
            b.setIcon(_swatch_icon(meta["swatch"]))
            b.setIconSize(QSize(10, 10))
            b.setToolTip(f"{meta['name']}  [{i + 1}]  ·  D = cycle")
            b.clicked.connect(lambda _=False, did=did: self.design_selected.emit(did))
            self.chip_group.addButton(b)
            self.chips[did] = b
            sw_lay.addWidget(b)
        lay.addWidget(self.switcher)

        lay.addSpacing(8)
        self.tilt_btn = QPushButton()
        self.tilt_btn.setObjectName("tool")
        self.tilt_btn.setToolTip("Cycle tilt & parallax: 3D Tilt / Parallax / Off  [T]")
        self.tilt_btn.clicked.connect(self.tilt_clicked.emit)
        lay.addWidget(self.tilt_btn)

        self.pause_btn = QPushButton()
        self.pause_btn.setObjectName("tool")
        self.pause_btn.setToolTip("Pause / resume all trailers  [Space]")
        self.pause_btn.clicked.connect(self.pause_clicked.emit)
        lay.addWidget(self.pause_btn)

        self.menu_btn = QPushButton("⋯")
        self.menu_btn.setObjectName("tool")
        self.menu_btn.setToolTip("Options")
        self.menu_btn.clicked.connect(
            lambda: self.menu_requested.emit(self.menu_btn.mapToGlobal(QPoint(0, self.menu_btn.height() + 4))))
        lay.addWidget(self.menu_btn)

        for b in [*self.chips.values(), self.tilt_btn, self.pause_btn, self.menu_btn]:
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        self.set_paused(False)

    def apply_design(self, d: dict) -> None:
        self._d = d
        self.logo.set_design(d)
        chip = self.chips.get(d["id"])
        if chip:
            chip.setChecked(True)
        light = bool(d.get("light_mode"))
        acc = qcolor(d["accent"])
        txt = qcolor(d["text"])
        dim = qcolor(d["text_dim"])
        plate = qcolor(d["plate"])
        r = d.get("chip_radius", 8)
        font = d.get("ui_font", "Segoe UI Variable Display")

        def rgba(c: QColor, a: float) -> str:
            return f"rgba({c.red()},{c.green()},{c.blue()},{a:.2f})"

        sw_bg = "rgba(15,23,42,0.05)" if light else "rgba(255,255,255,0.04)"
        sw_bdr = "rgba(15,23,42,0.09)" if light else "rgba(255,255,255,0.08)"
        tool_bg = "rgba(15,23,42,0.04)" if light else "rgba(255,255,255,0.04)"
        tool_bdr = "rgba(15,23,42,0.10)" if light else "rgba(255,255,255,0.09)"
        tool_hov = "rgba(15,23,42,0.08)" if light else "rgba(255,255,255,0.09)"
        checked_bg = "#ffffff" if light else "rgba(255,255,255,0.13)"
        checked_bdr = "rgba(15,23,42,0.16)" if light else rgba(acc, 0.58)

        self.setStyleSheet(f"""
            QLabel#info {{
                color: {dim.name()};
                font-family: "{font}";
                font-size: 8.5pt;
                font-weight: 600;
                padding-left: 4px;
            }}
            QFrame#switcher {{
                background: {sw_bg};
                border: 1px solid {sw_bdr};
                border-radius: {r + 3}px;
            }}
            QPushButton#chip {{
                color: {dim.name()};
                background: transparent;
                border: 1px solid transparent;
                border-radius: {r}px;
                padding: 4px 10px;
                font-family: "{font}";
                font-size: 8.5pt;
                font-weight: 600;
            }}
            QPushButton#chip:hover {{
                color: {txt.name()};
                background: {tool_hov};
            }}
            QPushButton#chip:checked {{
                color: {txt.name()};
                background: {checked_bg};
                border: 1px solid {checked_bdr};
            }}
            QPushButton#tool {{
                color: {txt.name()};
                background: {tool_bg};
                border: 1px solid {tool_bdr};
                border-radius: {r}px;
                padding: 5px 11px;
                font-family: "{font}";
                font-size: 8.4pt;
                font-weight: 600;
            }}
            QPushButton#tool:hover {{
                border: 1px solid {rgba(acc, 0.55)};
                background: {tool_hov};
            }}
            QToolTip {{
                color: {txt.name()};
                background: {"#ffffff" if light else plate.lighter(145).name()};
                border: 1px solid {tool_bdr};
                padding: 5px 7px;
            }}
        """)
        self.update()

    def set_info(self, text: str) -> None:
        self.info.setText(text)

    def set_tilt_mode(self, label: str) -> None:
        self.tilt_btn.setText(f"Tilt · {label}")

    def set_paused(self, paused: bool) -> None:
        self.pause_btn.setText("▶  Play" if paused else "❚❚  Pause")

    def paintEvent(self, event):
        if not self._d:
            return
        d = self._d
        p = QPainter(self)
        w, h = self.width(), self.height()
        g = QLinearGradient(0, 0, 0, h)
        g.setColorAt(0, qcolor(d["topbar"][0]))
        g.setColorAt(1, qcolor(d["topbar"][1]))
        p.fillRect(self.rect(), QBrush(g))
        p.fillRect(QRectF(0, h - 1.0, w, 1.0), qcolor(d.get("topbar_line", "rgba(255,255,255,0.08)")))


# ============================================================================
# Empty state
# ============================================================================

class EmptyState(QWidget):
    """Drop-zone card shown when no games are added."""

    SHORTCUTS = (
        ("SPACE", "pause all"), ("1–6", "design"), ("D", "cycle design"),
        ("T", "tilt mode"), ("H", "top bar"), ("F11", "fullscreen"), ("ESC", "exit"),
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self._d: Optional[dict] = None
        self._drag = False

    def set_design(self, d: dict) -> None:
        self._d = d
        self.update()

    def set_drag_active(self, on: bool) -> None:
        self._drag = on
        self.update()

    def paintEvent(self, event):
        if not self._d:
            return
        d = self._d
        light = bool(d.get("light_mode"))
        p = QPainter(self)
        p.setRenderHints(AA_HINTS)
        w, h = self.width(), self.height()
        cw, ch = min(w - 64, 760), min(h - 64, 360)
        if cw < 220 or ch < 160:
            return
        card = QRectF((w - cw) / 2, (h - ch) / 2, cw, ch)
        style_id = int(d.get("style_id", 0))
        rad = max(8.0, float(d["shader"].get("radius", 16)))
        path = card_shape_path(card, style_id, rad)

        paint_soft_shadow(p, card, style_id, rad, 0, 8, 0.18 if light else 0.50, 18)
        p.fillPath(path, QColor("#ffffff") if light else qcolor(d["plate"]).lighter(120))
        p.setPen(QPen(qcolor(d["accent"]) if self._drag else with_alpha(d["accent"], 0.42), 1.4))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

        ui = d.get("ui_font", "Segoe UI Variable Display")
        ty = card.top() + ch * 0.34
        p.setFont(make_font(ui, 28, 800, 8))
        p.setPen(qcolor(d["text"]))
        p.drawText(QRectF(card.left(), ty - 34, cw, 44), Qt.AlignmentFlag.AlignCenter, "MOTIV")

        p.setFont(make_font(ui, 11.5, 600))
        p.setPen(qcolor(d["text"]))
        msg = "Drop to add games" if self._drag else "Drag & drop game folders, shortcuts (.lnk) or executables (.exe)"
        p.drawText(QRectF(card.left() + 24, ty + 18, cw - 48, 24), Qt.AlignmentFlag.AlignCenter, msg)
        p.setFont(make_font(ui, 9.2, 400))
        p.setPen(qcolor(d["text_dim"]))
        p.drawText(QRectF(card.left() + 24, ty + 44, cw - 48, 22), Qt.AlignmentFlag.AlignCenter,
                   "Hover any trailer for title & 3D parallax  ·  click to pause  ·  right-click for options")

        key_f = make_font("Cascadia Mono", 8.0, 700, 0.4)
        lab_f = make_font(ui, 8.2, 500)
        fk, fl = QFontMetricsF(key_f), QFontMetricsF(lab_f)
        items = []
        for key, label in self.SHORTCUTS:
            kw = fk.horizontalAdvance(key) + 14
            items.append((key, label, kw, kw + 6 + fl.horizontalAdvance(label)))
        rows, row, row_w = [], [], 0.0
        for it in items:
            if row and row_w + it[3] + 18 > cw - 60:
                rows.append((row, row_w))
                row, row_w = [], 0.0
            row.append(it)
            row_w += it[3] + (18 if len(row) > 1 else 0)
        if row:
            rows.append((row, row_w))
        y = card.bottom() - 36 - (len(rows) - 1) * 28
        for row, row_w in rows:
            x = card.center().x() - row_w / 2
            for key, label, kw, total in row:
                cap = QRectF(x, y - 11, kw, 22)
                p.setPen(QPen(QColor(15, 23, 42, 32) if light else QColor(255, 255, 255, 32), 1))
                p.setBrush(QColor(15, 23, 42, 12) if light else QColor(255, 255, 255, 14))
                p.drawRoundedRect(cap, 5, 5)
                p.setFont(key_f)
                p.setPen(qcolor(d["text"]))
                p.drawText(cap, Qt.AlignmentFlag.AlignCenter, key)
                p.setFont(lab_f)
                p.setPen(qcolor(d["text_dim"]))
                p.drawText(QRectF(x + kw + 6, y - 11, total - kw, 22),
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, label)
                x += total + 18
            y += 28
