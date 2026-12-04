"""Continuous-scroll page view with editing tools.

The scene is laid out in PDF points; zoom is a view transform. Pages are
rendered lazily (only when painted) and cached at the current zoom.
"""

from __future__ import annotations

from collections import OrderedDict
from enum import Enum
from math import hypot

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush, QColor, QImage, QKeySequence, QPainter, QPainterPath, QPen, QPixmap,
    QTransform,
)
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QGraphicsItem, QGraphicsScene, QGraphicsView,
    QInputDialog, QMessageBox,
)

from folio.engine import Annotation, AnnotKind, FormField, Link, Rect, Word
from folio.ui.session import DocumentSession

PAGE_GAP = 16.0
MIN_ZOOM, MAX_ZOOM = 0.1, 8.0
PIXMAP_CACHE_SIZE = 24


class Tool(str, Enum):
    SELECT = "select"
    TEXT = "text"
    HIGHLIGHT = "highlight"
    UNDERLINE = "underline"
    STRIKEOUT = "strikeout"
    NOTE = "note"
    FREETEXT = "freetext"
    RECT = "rect"
    ELLIPSE = "ellipse"
    INK = "ink"
    REDACT = "redact"
    IMAGE = "image"


_MARKUP_TOOLS = {Tool.HIGHLIGHT: AnnotKind.HIGHLIGHT,
                 Tool.UNDERLINE: AnnotKind.UNDERLINE,
                 Tool.STRIKEOUT: AnnotKind.STRIKEOUT}
_TEXT_TOOLS = {Tool.TEXT, *_MARKUP_TOOLS}
_BOX_TOOLS = {Tool.FREETEXT, Tool.RECT, Tool.ELLIPSE, Tool.REDACT, Tool.IMAGE}


def _qrect(r: Rect) -> QRectF:
    n = r.normalized()
    return QRectF(n.x0, n.y0, n.width, n.height)


class PageItem(QGraphicsItem):
    def __init__(self, view: "PageView", index: int, width: float, height: float):
        super().__init__()
        self.view = view
        self.index = index
        self.w = width
        self.h = height

    def boundingRect(self) -> QRectF:
        return QRectF(-4, -4, self.w + 8, self.h + 8)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        page = QRectF(0, 0, self.w, self.h)
        # drop shadow
        painter.fillRect(page.translated(2, 3), QColor(0, 0, 0, 40))
        pix = self.view.pixmap_for(self.index)
        if pix is not None:
            painter.drawPixmap(page, pix, QRectF(pix.rect()))
        else:
            painter.fillRect(page, Qt.white)
        self.view.paint_overlays(painter, self.index)


class PageView(QGraphicsView):
    annotation_selected = Signal(int, int)    # page, annot id (-1 = none)
    field_clicked = Signal(int, int)          # page, field id
    external_link = Signal(str)               # web address or file to open
    current_page_changed = Signal(int)
    zoom_changed = Signal(float)
    status_message = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(QColor("#525659"))
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setMouseTracking(True)

        self.session: DocumentSession | None = None
        self.items: list[PageItem] = []
        self.zoom = 1.0
        self.tool = Tool.SELECT
        self.ink_color = QColor(0, 0, 255)
        self.shape_color = QColor(220, 0, 0)
        self.highlight_fields = True

        self._pixmaps: OrderedDict[int, QPixmap] = OrderedDict()
        self._words: dict[int, list[Word]] = {}
        self._annots: dict[int, list[Annotation]] = {}
        self._fields: dict[int, list[FormField]] = {}
        self._links: dict[int, list[Link]] = {}

        self.selected_annot: tuple[int, int] | None = None
        self.text_selection: tuple[int, list[Word]] | None = None
        self.search_hits: dict[int, list[Rect]] = {}
        self.current_hit: tuple[int, int] | None = None

        # in-progress gesture
        self._drag_page: int | None = None
        self._drag_start: QPointF | None = None
        self._drag_now: QPointF | None = None
        self._ink: list[QPointF] = []
        self._last_page = -1

        self.verticalScrollBar().valueChanged.connect(self._update_current_page)

    # ---- document --------------------------------------------------------
    def set_session(self, session: DocumentSession | None) -> None:
        if self.session is not None:
            self.session.changed.disconnect(self.refresh)
        self.session = session
        if session is not None:
            session.changed.connect(self.refresh)
        self.selected_annot = None
        self.text_selection = None
        self.search_hits = {}
        self.current_hit = None
        self._rebuild()
        self.verticalScrollBar().setValue(0)

    def _rebuild(self) -> None:
        scene = self.scene()
        scene.clear()
        self.items = []
        self._invalidate()
        if self.session is None:
            return
        doc = self.session.document
        y = PAGE_GAP
        widest = 0.0
        for i in range(doc.page_count):
            w, h = doc.page_size(i)
            item = PageItem(self, i, w, h)
            item.setPos(-w / 2, y)
            scene.addItem(item)
            self.items.append(item)
            y += h + PAGE_GAP
            widest = max(widest, w)
        scene.setSceneRect(-widest / 2 - PAGE_GAP, 0, widest + 2 * PAGE_GAP, y)
        self._last_page = -1
        self._update_current_page()

    def _invalidate(self) -> None:
        self._pixmaps.clear()
        self._words.clear()
        self._annots.clear()
        self._fields.clear()
        self._links.clear()

    def refresh(self, structural: bool = False) -> None:
        if structural:
            keep = self.verticalScrollBar().value()
            self.selected_annot = None
            self.text_selection = None
            self.search_hits = {}
            self.current_hit = None
            self._rebuild()
            self.verticalScrollBar().setValue(keep)
        else:
            self._invalidate()
            if self.selected_annot and not any(
                    a.id == self.selected_annot[1] for a in self.annots(self.selected_annot[0])):
                self.selected_annot = None
                self.annotation_selected.emit(-1, -1)
        self.viewport().update()

    # ---- cached page data -------------------------------------------------
    def pixmap_for(self, index: int) -> QPixmap | None:
        if self.session is None:
            return None
        pix = self._pixmaps.get(index)
        if pix is not None:
            self._pixmaps.move_to_end(index)
            return pix
        scale = self.zoom * self.devicePixelRatioF()
        r = self.session.document.render(index, scale)
        img = QImage(r.samples, r.width, r.height, r.stride, QImage.Format_RGB888)
        pix = QPixmap.fromImage(img.copy())
        self._pixmaps[index] = pix
        while len(self._pixmaps) > PIXMAP_CACHE_SIZE:
            self._pixmaps.popitem(last=False)
        return pix

    def words(self, i: int) -> list[Word]:
        if i not in self._words:
            self._words[i] = self.session.document.words(i)
        return self._words[i]

    def annots(self, i: int) -> list[Annotation]:
        if i not in self._annots:
            self._annots[i] = self.session.document.annotations(i)
        return self._annots[i]

    def links(self, i: int) -> list[Link]:
        if i not in self._links:
            self._links[i] = self.session.document.links(i)
        return self._links[i]

    def _link_at(self, page: int, p: QPointF) -> Link | None:
        for link in self.links(page):
            if link.rect.contains_point(p.x(), p.y()):
                return link
        return None

    def follow_link(self, link: Link) -> None:
        if link.page >= 0:
            self.go_to_page(link.page)
        elif link.uri:
            self.external_link.emit(link.uri)

    def fields(self, i: int) -> list[FormField]:
        if i not in self._fields:
            self._fields[i] = self.session.document.form_fields(i)
        return self._fields[i]

    # ---- zoom & navigation -------------------------------------------------
    def set_zoom(self, zoom: float) -> None:
        zoom = max(MIN_ZOOM, min(MAX_ZOOM, zoom))
        if abs(zoom - self.zoom) < 1e-4:
            return
        self.zoom = zoom
        self.setTransform(QTransform.fromScale(zoom, zoom))
        self._pixmaps.clear()
        self.zoom_changed.emit(zoom)

    def zoom_in(self) -> None:
        self.set_zoom(self.zoom * 1.25)

    def zoom_out(self) -> None:
        self.set_zoom(self.zoom / 1.25)

    def fit_width(self) -> None:
        if self.items:
            widest = max(it.w for it in self.items)
            self.set_zoom((self.viewport().width() - 40) / widest)

    def fit_page(self) -> None:
        if self.items:
            item = self.items[max(self._last_page, 0)]
            zw = (self.viewport().width() - 40) / item.w
            zh = (self.viewport().height() - 2 * PAGE_GAP) / item.h
            self.set_zoom(min(zw, zh))
            self.go_to_page(item.index)

    def go_to_page(self, index: int) -> None:
        if 0 <= index < len(self.items):
            item = self.items[index]
            top = self.mapFromScene(QPointF(0, item.y() - PAGE_GAP / 2)).y()
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() + top)

    def ensure_rect_visible(self, page: int, rect: Rect) -> None:
        item = self.items[page]
        self.ensureVisible(item.mapRectToScene(_qrect(rect)), 50, 80)

    def current_page(self) -> int:
        return max(self._last_page, 0)

    def _update_current_page(self) -> None:
        if not self.items:
            return
        center = self.mapToScene(self.viewport().rect().center()).y()
        page = 0
        for item in self.items:
            if item.y() <= center:
                page = item.index
            else:
                break
        if page != self._last_page:
            self._last_page = page
            self.current_page_changed.emit(page)

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.ControlModifier:
            if event.angleDelta().y() > 0:
                self.zoom_in()
            else:
                self.zoom_out()
            event.accept()
        else:
            super().wheelEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_current_page()

    # ---- search ------------------------------------------------------------
    def set_search_hits(self, hits: dict[int, list[Rect]],
                        current: tuple[int, int] | None) -> None:
        self.search_hits = hits
        self.current_hit = current
        if current is not None:
            self.ensure_rect_visible(current[0], hits[current[0]][current[1]])
        self.viewport().update()

    # ---- tools -------------------------------------------------------------
    def set_tool(self, tool: Tool) -> None:
        self.tool = tool
        self._cancel_gesture()
        cursors = {Tool.SELECT: Qt.ArrowCursor, Tool.TEXT: Qt.IBeamCursor}
        self.viewport().setCursor(
            cursors.get(tool, Qt.IBeamCursor if tool in _TEXT_TOOLS else Qt.CrossCursor))
        if tool != Tool.SELECT:
            self._select_annot(None)

    def _cancel_gesture(self) -> None:
        self._drag_page = self._drag_start = self._drag_now = None
        self._ink = []
        self.viewport().update()

    def _hit(self, view_pos) -> tuple[PageItem, QPointF] | None:
        scene_pos = self.mapToScene(view_pos)
        for item in self.items:
            local = item.mapFromScene(scene_pos)
            if 0 <= local.x() <= item.w and 0 <= local.y() <= item.h:
                return item, local
        return None

    def _local_on(self, page: int, view_pos) -> QPointF:
        item = self.items[page]
        p = item.mapFromScene(self.mapToScene(view_pos))
        return QPointF(min(max(p.x(), 0), item.w), min(max(p.y(), 0), item.h))

    def _select_annot(self, sel: tuple[int, int] | None) -> None:
        self.selected_annot = sel
        self.annotation_selected.emit(*(sel or (-1, -1)))
        self.viewport().update()

    def _annot_at(self, page: int, p: QPointF) -> Annotation | None:
        # Smallest annotation under the point wins (so nested ones are reachable).
        hits = [a for a in self.annots(page) if a.rect.contains_point(p.x(), p.y())]
        return min(hits, key=lambda a: a.rect.width * a.rect.height, default=None)

    def _field_at(self, page: int, p: QPointF) -> FormField | None:
        for f in self.fields(page):
            if f.rect.contains_point(p.x(), p.y()):
                return f
        return None

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.LeftButton or self.session is None:
            return super().mousePressEvent(event)
        hit = self._hit(event.position().toPoint())
        if hit is None:
            if self.tool == Tool.SELECT:
                self._select_annot(None)
            self.text_selection = None
            self.viewport().update()
            return
        item, p = hit
        page = item.index

        if self.tool == Tool.SELECT:
            annot = self._annot_at(page, p)
            if annot is not None:
                self._select_annot((page, annot.id))
                return
            self._select_annot(None)
            field = self._field_at(page, p)
            if field is not None:
                self.field_clicked.emit(page, field.id)
                return
            link = self._link_at(page, p)
            if link is not None:
                self.follow_link(link)
            return

        if self.tool == Tool.NOTE:
            text, ok = QInputDialog.getMultiLineText(self, "Add note", "Note text:")
            if ok and text.strip():
                self.session.apply("Add note",
                                   lambda d: d.add_note(page, p.x(), p.y(), text))
            return

        self._drag_page = page
        self._drag_start = p
        self._drag_now = p
        if self.tool == Tool.INK:
            self._ink = [p]
        if self.tool in _TEXT_TOOLS:
            self.text_selection = None
        self.viewport().update()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_page is None:
            if self.tool == Tool.SELECT and self.session is not None:
                self._hover(event.position().toPoint())
            return super().mouseMoveEvent(event)
        p = self._local_on(self._drag_page, event.position().toPoint())
        self._drag_now = p
        if self.tool == Tool.INK:
            if not self._ink or hypot(p.x() - self._ink[-1].x(), p.y() - self._ink[-1].y()) > 1.0:
                self._ink.append(p)
        elif self.tool in _TEXT_TOOLS:
            words = self._words_between(self._drag_page, self._drag_start, p)
            self.text_selection = (self._drag_page, words) if words else None
        self.viewport().update()

    def _hover(self, view_pos) -> None:
        hit = self._hit(view_pos)
        link = self._link_at(hit[0].index, hit[1]) if hit else None
        if link is not None and self._annot_at(hit[0].index, hit[1]) is None:
            self.viewport().setCursor(Qt.PointingHandCursor)
            tip = f"Go to page {link.page + 1}" if link.page >= 0 else link.uri
            if self.viewport().toolTip() != tip:
                self.viewport().setToolTip(tip)
        else:
            self.viewport().setCursor(Qt.ArrowCursor)
            self.viewport().setToolTip("")

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_page is None:
            return super().mouseReleaseEvent(event)
        page, start, end = self._drag_page, self._drag_start, self._drag_now
        ink = self._ink
        self._cancel_gesture()
        rect = Rect(start.x(), start.y(), end.x(), end.y()).normalized()
        try:
            self._finish_gesture(page, rect, ink)
        except Exception as exc:  # surface engine errors instead of crashing
            QMessageBox.warning(self, "Folio", str(exc))

    def _finish_gesture(self, page: int, rect: Rect, ink: list[QPointF]) -> None:
        tiny = rect.width < 4 and rect.height < 4
        s = self.session
        if self.tool == Tool.INK:
            pts = [(q.x(), q.y()) for q in ink]
            if len(pts) >= 2:
                color = self.ink_color.getRgbF()[:3]
                s.apply("Draw", lambda d: d.add_ink(page, [pts], color=color))
        elif self.tool in _MARKUP_TOOLS:
            sel = self.text_selection
            if sel and sel[1]:
                rects = self._line_rects(sel[1])
                kind = _MARKUP_TOOLS[self.tool]
                s.apply(kind.value.capitalize(), lambda d: d.add_text_markup(page, kind, rects))
            self.text_selection = None
        elif self.tool == Tool.TEXT:
            if self.text_selection:
                n = len(self.text_selection[1])
                self.status_message.emit(f"{n} word{'s' if n != 1 else ''} selected — Ctrl+C to copy")
        elif self.tool in _BOX_TOOLS and not tiny:
            self._finish_box(page, rect)
        self.viewport().update()

    def _finish_box(self, page: int, rect: Rect) -> None:
        s = self.session
        if self.tool == Tool.FREETEXT:
            text, ok = QInputDialog.getMultiLineText(self, "Add text", "Text:")
            if ok and text:
                s.apply("Add text box", lambda d: d.add_freetext(page, rect, text))
        elif self.tool in (Tool.RECT, Tool.ELLIPSE):
            kind = AnnotKind.RECT if self.tool == Tool.RECT else AnnotKind.ELLIPSE
            color = self.shape_color.getRgbF()[:3]
            s.apply("Add shape", lambda d: d.add_shape(page, kind, rect, color=color))
        elif self.tool == Tool.REDACT:
            s.apply("Mark redaction", lambda d: d.mark_redaction(page, rect))
            self.status_message.emit("Marked for redaction — use Edit ▸ Apply Redactions to remove permanently")
        elif self.tool == Tool.IMAGE:
            path, _ = QFileDialog.getOpenFileName(
                self, "Insert image", "", "Images (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff)")
            if path:
                s.apply("Insert image", lambda d: d.insert_image(page, rect, path))

    def mouseDoubleClickEvent(self, event) -> None:
        if self.tool != Tool.SELECT or self.session is None:
            return super().mouseDoubleClickEvent(event)
        hit = self._hit(event.position().toPoint())
        if hit is None:
            return
        item, p = hit
        annot = self._annot_at(item.index, p)
        if annot is not None and annot.kind in (AnnotKind.NOTE, AnnotKind.FREETEXT,
                                                 AnnotKind.HIGHLIGHT, AnnotKind.RECT,
                                                 AnnotKind.ELLIPSE, AnnotKind.INK,
                                                 AnnotKind.UNDERLINE, AnnotKind.STRIKEOUT):
            self.edit_annotation(item.index, annot.id)

    def edit_annotation(self, page: int, annot_id: int) -> None:
        annot = next((a for a in self.annots(page) if a.id == annot_id), None)
        if annot is None:
            return
        label = "Text:" if annot.kind == AnnotKind.FREETEXT else "Comment:"
        text, ok = QInputDialog.getMultiLineText(self, "Edit", label, annot.contents)
        if ok and text != annot.contents:
            self.session.apply("Edit comment",
                               lambda d: d.set_annotation_contents(page, annot_id, text))

    def delete_selected(self) -> bool:
        if self.selected_annot is None:
            return False
        page, aid = self.selected_annot
        self.session.apply("Delete annotation", lambda d: d.delete_annotation(page, aid))
        self._select_annot(None)
        return True

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.delete_selected():
            return
        if event.matches(QKeySequence.Copy) and self.copy_selection():
            return
        if event.key() == Qt.Key_Escape:
            self._cancel_gesture()
            self.text_selection = None
            self._select_annot(None)
            return
        super().keyPressEvent(event)

    # ---- text selection ------------------------------------------------------
    def _nearest_word(self, words: list[Word], p: QPointF) -> int:
        def dist(w: Word) -> float:
            r = w.rect
            dx = max(r.x0 - p.x(), 0, p.x() - r.x1)
            dy = max(r.y0 - p.y(), 0, p.y() - r.y1)
            return hypot(dx, dy * 2)  # prefer the same line
        return min(range(len(words)), key=lambda i: dist(words[i]))

    def _words_between(self, page: int, a: QPointF, b: QPointF) -> list[Word]:
        words = self.words(page)
        if not words:
            return []
        i, j = self._nearest_word(words, a), self._nearest_word(words, b)
        if i > j:
            i, j = j, i
        return words[i:j + 1]

    @staticmethod
    def _line_rects(words: list[Word]) -> list[Rect]:
        """Merge selected words into one rectangle per text line."""
        lines: dict[tuple[int, int], Rect] = {}
        for w in words:
            key = (w.block, w.line)
            r = lines.get(key)
            lines[key] = w.rect if r is None else Rect(
                min(r.x0, w.rect.x0), min(r.y0, w.rect.y0),
                max(r.x1, w.rect.x1), max(r.y1, w.rect.y1))
        return list(lines.values())

    def selected_text(self) -> str:
        if not self.text_selection:
            return ""
        out, prev = [], None
        for w in self.text_selection[1]:
            if prev is not None:
                out.append("\n" if (w.block, w.line) != prev else " ")
            out.append(w.text)
            prev = (w.block, w.line)
        return "".join(out)

    def copy_selection(self) -> bool:
        text = self.selected_text()
        if text:
            QApplication.clipboard().setText(text)
            self.status_message.emit("Copied to clipboard")
            return True
        return False

    # ---- overlays --------------------------------------------------------------
    def paint_overlays(self, painter: QPainter, page: int) -> None:
        painter.save()
        painter.setPen(Qt.NoPen)
        if self.highlight_fields:
            painter.setBrush(QColor(80, 140, 255, 45))
            for f in self.fields(page):
                painter.drawRect(_qrect(f.rect))

        hits = self.search_hits.get(page)
        if hits:
            for n, r in enumerate(hits):
                current = self.current_hit == (page, n)
                painter.setBrush(QColor(255, 140, 0, 130) if current else QColor(255, 220, 0, 90))
                painter.drawRect(_qrect(r))

        if self.text_selection and self.text_selection[0] == page:
            painter.setBrush(QColor(50, 120, 255, 80))
            for r in self._line_rects(self.text_selection[1]):
                painter.drawRect(_qrect(r))

        if self.selected_annot and self.selected_annot[0] == page:
            a = next((a for a in self.annots(page) if a.id == self.selected_annot[1]), None)
            if a is not None:
                pen = QPen(QColor(30, 110, 255), 1.5, Qt.DashLine)
                pen.setCosmetic(True)
                painter.setPen(pen)
                painter.setBrush(Qt.NoBrush)
                painter.drawRect(_qrect(a.rect).adjusted(-2, -2, 2, 2))

        if self._drag_page == page and self._drag_start is not None:
            pen = QPen(QColor(30, 110, 255), 1, Qt.DashLine)
            pen.setCosmetic(True)
            if self.tool == Tool.INK and len(self._ink) > 1:
                ink_pen = QPen(self.ink_color, 2)
                painter.setPen(ink_pen)
                path = QPainterPath(self._ink[0])
                for q in self._ink[1:]:
                    path.lineTo(q)
                painter.setBrush(Qt.NoBrush)
                painter.drawPath(path)
            elif self.tool in _BOX_TOOLS:
                painter.setPen(pen)
                fill = QColor(0, 0, 0, 90) if self.tool == Tool.REDACT else QColor(30, 110, 255, 25)
                painter.setBrush(QBrush(fill))
                r = QRectF(self._drag_start, self._drag_now).normalized()
                if self.tool == Tool.ELLIPSE:
                    painter.drawEllipse(r)
                else:
                    painter.drawRect(r)
        painter.restore()
