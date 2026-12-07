from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Dict, List, Optional, TYPE_CHECKING

from PyQt6.QtCore import Qt, QPoint, QRect, pyqtSignal
from PyQt6.QtGui import QPainter, QColor, QPen, QPainterPath, QPolygon, QFont, QBrush
from PyQt6.QtWidgets import (
    QListWidgetItem, QWidget, QSizePolicy
)

from .i18n import tr
from .styles import get_ui_constant, get_calculated_font_size, FontSize
from .theme_manager import get_color, get_dependency_colors, get_border_radius

if TYPE_CHECKING:
    from .draggable_list import DraggableListWidget

_dependency_lines_config_cache: Optional[Dict] = None
_legend_config_cache: Optional[Dict] = None


def _get_dependency_lines_config():
    """获取依赖线配置（带缓存）"""
    global _dependency_lines_config_cache
    if _dependency_lines_config_cache is not None:
        return _dependency_lines_config_cache

    _dependency_lines_config_cache = {
        'line_width': get_ui_constant('dependency_lines', 'line_width', 0.8),
        'highlight_line_width': get_ui_constant('dependency_lines', 'highlight_line_width', 1.6),
        'highlight_alpha': get_ui_constant('dependency_lines', 'highlight_alpha', 255),
        'max_line_area_width': get_ui_constant('dependency_lines', 'max_line_area_width', 56),
        'scrollbar_width': get_ui_constant('dependency_lines', 'scrollbar_width', 10),
        'scrollbar_margin': get_ui_constant('dependency_lines', 'scrollbar_margin', 4),
        'max_lines_in_area': get_ui_constant('dependency_lines', 'max_lines_in_area', 5),
        'step_x': get_ui_constant('dependency_lines', 'step_x', 10),
    }
    return _dependency_lines_config_cache


def _get_legend_config():
    """获取图例配置（带缓存）"""
    global _legend_config_cache
    if _legend_config_cache is not None:
        return _legend_config_cache

    _legend_config_cache = {
        'item_height': get_ui_constant('legend_widget', 'item_height', 22),
        'min_width': get_ui_constant('legend_widget', 'min_width', 140),
        'collapsed_min_width': get_ui_constant('legend_widget', 'collapsed_min_width', 40),
    }
    return _legend_config_cache


@dataclass
class DependencyLineGroup:
    color: QColor
    offset_index: int
    branches: dict[str, int]


class ModHighlightMixin:
    def __init__(self):
        self._highlight_mod_id: Optional[str] = None
        self._selected_mod_id: Optional[str] = None

    def _has_selected_row(self) -> bool:
        return False

    def set_highlight_mod(self, mod_id: Optional[str], is_selected: bool = False):
        if is_selected:
            self._selected_mod_id = mod_id
        if is_selected or mod_id is None or not self._has_selected_row():
            if is_selected or mod_id != self._highlight_mod_id:
                self._highlight_mod_id = mod_id
                self.update()


class DependencyLegendWidget(QWidget, ModHighlightMixin):
    legend_clicked = pyqtSignal(str)
    toggle_lines_requested = pyqtSignal()

    def __init__(self, parent=None, base_font_size=12):
        QWidget.__init__(self, parent)
        ModHighlightMixin.__init__(self)
        self._base_font_size = base_font_size
        legend_config = _get_legend_config()
        self._item_height = legend_config['item_height']
        self._min_width = legend_config['min_width']
        self._collapsed_min_width = legend_config['collapsed_min_width']

        lines_config = _get_dependency_lines_config()
        self._scrollbar_width = lines_config['scrollbar_width']
        self._scrollbar_margin = lines_config['scrollbar_margin']

        self._colors: tuple[tuple[str, QColor], ...] = ()
        self._collapsed = False
        self._mod_names: Dict[str, str] = {}
        self._show_lines = True
        self._toggle_btn_rect: Optional[QRect] = None
        self._scroll_offset = 0
        self._header_height = 40
        self._dragging_scrollbar = False
        self._scrollbar_drag_start_y = 0
        self._scrollbar_drag_start_offset = 0
        self._scrollbar_rect: Optional[QRect] = None
        self._scrollbar_hovered = False
        self._scrollbar_track_rect: Optional[QRect] = None

        self.setMinimumWidth(self._min_width)
        self.setMinimumHeight(get_ui_constant('legend_widget', 'min_height', 100))
        self.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.FocusPolicy.WheelFocus)

    def set_show_lines(self, show: bool):
        self._show_lines = show
        self.update()

    def set_colors(self, colors: tuple[tuple[str, QColor], ...]):
        self._colors = colors
        self._scroll_offset = 0
        self._dragging_scrollbar = False
        self._scrollbar_rect = None
        self._scrollbar_track_rect = None
        self.update()

    def set_mod_names(self, names: Dict[str, str]):
        self._mod_names = names
        self._scroll_offset = 0
        self.update()

    def set_collapsed(self, collapsed: bool):
        self._collapsed = collapsed
        if collapsed:
            self.setMinimumWidth(self._collapsed_min_width)
        else:
            self.setMinimumWidth(self._min_width)
        self.update()

    def toggle_collapsed(self):
        self.set_collapsed(not self._collapsed)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        br = get_border_radius('card')
        bg_rect = self.rect().adjusted(4, 4, -4, -4)
        painter.setBrush(QBrush(QColor(get_color('surface_light'))))
        painter.setPen(QColor(get_color('border')))
        painter.drawRoundedRect(bg_rect, br, br)

        if self._collapsed:
            painter.setPen(QColor(get_color('accent')))
            font = QFont()
            font.setPointSize(get_calculated_font_size(self._base_font_size, FontSize.TINY))
            painter.setFont(font)
            painter.drawText(10, 25, tr("legend_collapsed_1"))
            painter.drawText(10, 45, tr("legend_collapsed_2"))
            painter.end()
            return

        painter.setPen(QColor(get_color('accent')))
        font = QFont()
        font.setBold(True)
        font.setPointSize(get_calculated_font_size(self._base_font_size, FontSize.SMALL))
        painter.setFont(font)
        painter.drawText(14, 24, tr("dependency_legend"))

        btn_text = "🔗" if self._show_lines else "⛓️‍💥"
        btn_rect = QRect(self.width() - 34, 8, 24, 24)
        self._toggle_btn_rect = btn_rect

        btn_color = QColor(get_color('border')) if self._show_lines else QColor(get_color('surface_light'))
        painter.setBrush(QBrush(btn_color))
        painter.setPen(QColor(get_color('border_light')))
        painter.drawRoundedRect(btn_rect, 4, 4)

        painter.setPen(QColor(get_color('drop_indicator')))
        font.setPointSize(get_calculated_font_size(self._base_font_size, FontSize.SMALL))
        painter.setFont(font)
        painter.drawText(btn_rect, Qt.AlignmentFlag.AlignCenter, btn_text)

        if not self._colors:
            painter.end()
            return

        content_height = len(self._colors) * self._item_height
        max_scroll = self._get_max_scroll_offset()
        self._scroll_offset = min(self._scroll_offset, max_scroll)
        list_area_top = self._header_height
        list_area_height = self.height() - self._header_height - 8
        list_area_rect = QRect(4, list_area_top, self.width() - 8, list_area_height)

        painter.setClipRect(list_area_rect)

        font.setBold(False)
        font.setPointSize(get_calculated_font_size(self._base_font_size, FontSize.TINY))
        painter.setFont(font)

        start_row = self._scroll_offset // self._item_height
        end_row = (self._scroll_offset + list_area_height + self._item_height - 1) // self._item_height
        for row in range(start_row, min(len(self._colors), end_row)):
            mod_id, color = self._colors[row]
            y_offset = self._header_height + 12 + row * self._item_height - self._scroll_offset

            is_highlighted = self._highlight_mod_id == mod_id

            display_name = self._mod_names.get(mod_id, mod_id)
            if len(display_name) > 12:
                display_name = display_name[:10] + "..."

            item_rect = QRect(8, y_offset - 12, self.width() - 16, self._item_height)
            if is_highlighted:
                painter.fillRect(item_rect, QColor(get_color('legend_item_hover')))
                painter.setPen(QColor(get_color('border_focus')))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(item_rect, 4, 4)
            else:
                painter.fillRect(item_rect, QColor(get_color('legend_item_background')))
                painter.setPen(QColor(get_color('border')))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(item_rect, 4, 4)

            painter.setBrush(QBrush(color))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(18, y_offset - 5, 10, 10)

            text_color = QColor(color)
            if not is_highlighted and self._highlight_mod_id:
                text_color.setAlpha(100)
            else:
                text_color.setAlpha(255)

            painter.setPen(text_color)
            painter.drawText(33, y_offset + 3, display_name)

        painter.setClipping(False)

        if max_scroll > 0:
            scrollbar_track_width = self._scrollbar_width + 4
            scrollbar_area_height = list_area_height - 8
            scrollbar_height = max(30, int(scrollbar_area_height * list_area_height / content_height))
            scrollbar_y = list_area_top + 4 + int(
                (scrollbar_area_height - scrollbar_height) * self._scroll_offset / max_scroll)

            self._scrollbar_track_rect = QRect(
                self.width() - scrollbar_track_width - self._scrollbar_margin - 4,
                list_area_top + 4,
                scrollbar_track_width,
                list_area_height - 8
            )

            track_color = QColor(get_color('surface_light'))
            track_color.setAlpha(180)
            painter.setBrush(QBrush(track_color))
            painter.setPen(QColor(get_color('border_light')))
            painter.drawRoundedRect(self._scrollbar_track_rect, 4, 4)

            self._scrollbar_rect = QRect(
                self.width() - self._scrollbar_width - self._scrollbar_margin - 6,
                scrollbar_y,
                self._scrollbar_width,
                scrollbar_height
            )

            if self._dragging_scrollbar:
                scrollbar_color = QColor(get_color('accent'))
            elif self._scrollbar_hovered:
                scrollbar_color = QColor(get_color('accent'))
                scrollbar_color.setAlpha(200)
            else:
                scrollbar_color = QColor(get_color('border'))
                scrollbar_color.setAlpha(180)

            painter.setBrush(QBrush(scrollbar_color))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(self._scrollbar_rect, 5, 5)
        else:
            self._scrollbar_rect = None
            self._scrollbar_track_rect = None

        painter.end()

    def _get_max_scroll_offset(self) -> int:
        content_height = len(self._colors) * self._item_height
        return max(0, content_height - (self.height() - self._header_height - 8))

    def _entry_at(self, y: float) -> str | None:
        if self._header_height <= y < self.height() - 8:
            row = int(y - self._header_height + self._scroll_offset) // self._item_height
            if row < len(self._colors):
                return self._colors[row][0]
        return None

    def wheelEvent(self, event):
        if self._collapsed:
            return

        delta = event.angleDelta().y()
        scroll_step = self._item_height

        if delta > 0:
            self._scroll_offset = max(0, self._scroll_offset - scroll_step)
        else:
            max_scroll = self._get_max_scroll_offset()
            self._scroll_offset = min(max_scroll, self._scroll_offset + scroll_step)

        self.update()

    def mousePressEvent(self, event):
        if self._collapsed:
            self.toggle_collapsed()
            return

        if self._toggle_btn_rect and self._toggle_btn_rect.contains(event.position().toPoint()):
            self.toggle_lines_requested.emit()
            return

        if self._scrollbar_rect and self._scrollbar_rect.contains(event.position().toPoint()):
            self._dragging_scrollbar = True
            self._scrollbar_drag_start_y = event.position().y()
            self._scrollbar_drag_start_offset = self._scroll_offset
            self.update()
            return

        if self._scrollbar_track_rect and self._scrollbar_track_rect.contains(event.position().toPoint()):
            max_scroll = self._get_max_scroll_offset()
            if max_scroll > 0:
                list_area_height = self.height() - self._header_height - 8
                scrollbar_area_height = list_area_height - 8

                click_y = event.position().y() - (self._header_height + 4)
                scroll_ratio = click_y / scrollbar_area_height
                self._scroll_offset = max(0, min(max_scroll, int(scroll_ratio * max_scroll)))
                self.update()
            return

        mod_id = self._entry_at(event.position().y())
        if mod_id is not None:
            self.legend_clicked.emit(mod_id)

    def mouseReleaseEvent(self, event):
        if self._dragging_scrollbar:
            self._dragging_scrollbar = False
            self.update()

    def mouseMoveEvent(self, event):
        if self._collapsed:
            self.update()
            return

        if self._dragging_scrollbar:
            max_scroll = self._get_max_scroll_offset()
            if max_scroll > 0:
                delta_y = event.position().y() - self._scrollbar_drag_start_y
                travel = self._scrollbar_track_rect.height() - self._scrollbar_rect.height()
                scroll_ratio = delta_y / travel if travel > 0 else 0
                new_offset = self._scrollbar_drag_start_offset + int(scroll_ratio * max_scroll)
                self._scroll_offset = max(0, min(max_scroll, new_offset))
            self.update()
            return

        hovered = bool(self._scrollbar_rect and self._scrollbar_rect.contains(event.position().toPoint()))
        mod_id = self._highlight_mod_id if self._selected_mod_id else self._entry_at(event.position().y())
        if hovered != self._scrollbar_hovered or mod_id != self._highlight_mod_id:
            self._scrollbar_hovered = hovered
            self._highlight_mod_id = mod_id
            self.update()

    def leaveEvent(self, event):
        self._scrollbar_hovered = False
        self.update()


class DependencyLinesWidget(QWidget, ModHighlightMixin):
    colors_updated = pyqtSignal(tuple)

    def __init__(self, parent=None):
        QWidget.__init__(self, parent)
        ModHighlightMixin.__init__(self)
        self._list_widget: Optional[DraggableListWidget] = None
        self._line_groups: dict[tuple[str, bool], DependencyLineGroup] = {}
        self._groups_by_mod: dict[str, list[tuple[str, bool]]] = {}
        self._source_line_counts: Counter[str] = Counter()
        self._visible_layout: tuple[list[str], dict[tuple[str, bool], list[str]]] | None = None

        config = _get_dependency_lines_config()
        self._line_width = config['line_width']
        self._highlight_line_width = config['highlight_line_width']
        self._highlight_alpha = config['highlight_alpha']
        self._max_line_area_width = config['max_line_area_width']
        self._max_lines_in_area = config['max_lines_in_area']
        self._step_x = config['step_x']
        self._show_lines = True

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

    def set_list_widget(self, list_widget: "DraggableListWidget"):
        self._list_widget = list_widget
        model = list_widget.model()
        model.rowsInserted.connect(self.invalidate_visibility)
        model.rowsRemoved.connect(self.invalidate_visibility)
        model.rowsMoved.connect(self.invalidate_visibility)
        model.modelReset.connect(self.invalidate_visibility)
        model.dataChanged.connect(self.invalidate_visibility)

    def _has_selected_row(self) -> bool:
        widget = self._list_widget
        return self._selected_mod_id is not None and widget is not None and self._selected_mod_id in widget.mod_rows()

    def invalidate_visibility(self):
        if self._visible_layout is not None:
            self._visible_layout = None
            self.update()

    def _get_visible_layout(self, rows: dict[str, tuple[int, QListWidgetItem]]):
        if self._visible_layout is None:
            visible_rows = {mod_id: row for mod_id, (row, item) in rows.items() if not item.isHidden()}
            visible_branches = {}
            for key, group in self._line_groups.items():
                if key[0] not in visible_rows:
                    continue
                sources = [mod_id for mod_id in group.branches if mod_id in visible_rows]
                if sources:
                    sources.sort(key=visible_rows.__getitem__)
                    visible_branches[key] = sources
            self._visible_layout = list(visible_rows), visible_branches
        return self._visible_layout

    def _branch_y(self, rect: QRect, source_id: str, group: DependencyLineGroup) -> int:
        count = self._source_line_counts[source_id]
        height = rect.height()
        if count == 1:
            return rect.top() + height // 2
        margin = max(6, height * 0.25)
        step = (height - 2 * margin) / (count - 1)
        return int(rect.top() + margin + group.branches[source_id] * step)

    def toggle_lines(self):
        self._show_lines = not self._show_lines
        self.update()

    def is_showing_lines(self) -> bool:
        return self._show_lines

    def update_dependencies(self, dependency_map: dict[str, list[str]]):
        rows = self._list_widget.mod_rows() if self._list_widget is not None and dependency_map else {}
        normal_edges = []
        wrong_edges = []
        targets = {}
        for source_id, target_ids in dependency_map.items():
            if source_id not in rows:
                continue
            for target_id in target_ids:
                if target_id not in rows:
                    continue
                targets[target_id] = None
                edges = normal_edges if rows[target_id][0] < rows[source_id][0] else wrong_edges
                edges.append((source_id, target_id))

        palette = get_dependency_colors() or [get_color('text')]
        colors = {mod_id: QColor(palette[index % len(palette)]) for index, mod_id in enumerate(targets)}
        # Keep the first color's slots free when laying out dependency lines.
        slots = [index for index, color in enumerate(palette) if color != palette[0]] or [0]
        target_offsets = {}
        for index, target_id in enumerate(targets):
            cycle, slot = divmod(index, len(slots))
            target_offsets[target_id] = cycle * len(palette) + slots[slot]

        groups: dict[tuple[str, bool], DependencyLineGroup] = {}
        self._source_line_counts.clear()
        wrong_color = QColor(get_color('wrong_order'))
        for is_wrong, edges in ((False, normal_edges), (True, wrong_edges)):
            for index, (source_id, target_id) in enumerate(edges):
                key = (target_id, is_wrong)
                if key not in groups:
                    offset = index % 5 if is_wrong else target_offsets[target_id]
                    color = wrong_color if is_wrong else colors[target_id]
                    groups[key] = DependencyLineGroup(color, offset, {})
                groups[key].branches[source_id] = self._source_line_counts[source_id]
                self._source_line_counts[source_id] += 1
        self._line_groups = groups
        groups_by_mod = defaultdict(list)
        for key, group in groups.items():
            target_id, _ = key
            groups_by_mod[target_id].append(key)
            for source_id in group.branches:
                if source_id != target_id:
                    groups_by_mod[source_id].append(key)
        self._groups_by_mod = groups_by_mod
        self._visible_layout = None

        self.update()
        self.colors_updated.emit(tuple(colors.items()))

    def paintEvent(self, event):
        widget = self._list_widget
        if not self._show_lines or not self._line_groups or widget is None:
            return

        rows = widget.mod_rows()
        selected = self._selected_mod_id if self._selected_mod_id in rows else None
        selected_keys = self._groups_by_mod.get(selected, ()) if selected is not None else ()
        if selected is not None and not selected_keys:
            return
        visible_ids, visible_branches = self._get_visible_layout(rows)
        if not visible_branches:
            return
        rects: dict[str, QRect] = {}

        def item_rect(mod_id: str) -> QRect:
            if mod_id not in rects:
                rects[mod_id] = widget.visualItemRect(rows[mod_id][1])
            return rects[mod_id]

        # This list uses one column, so visible item geometry follows row order.
        height = self.height()
        first = bisect_left(visible_ids, -8, key=lambda mod_id: item_rect(mod_id).bottom())
        end = bisect_right(visible_ids, height + 8, key=lambda mod_id: item_rect(mod_id).top())
        if first >= end:
            return
        first_row = rows[visible_ids[first]][0]
        last_row = rows[visible_ids[end - 1]][0]

        selected_visible = selected is not None and not rows[selected][1].isHidden()
        highlight_mod_id = selected if selected is not None else self._highlight_mod_id
        pass_through = {}
        overlapping_branches = {}
        detailed = []
        groups = (
            ((key, visible_branches.get(key)) for key in selected_keys)
            if selected is not None else visible_branches.items()
        )
        for key, branches in groups:
            target_id, wrong_order = key
            if not branches:
                continue
            group = self._line_groups[key]
            highlighted = highlight_mod_id == target_id or highlight_mod_id in group.branches
            if selected is not None and selected != target_id:
                if not selected_visible:
                    continue
                branches = [selected]

            target_row = rows[target_id][0]
            if (max(target_row, rows[branches[-1]][0]) < first_row
                    or min(target_row, rows[branches[0]][0]) > last_row):
                continue

            first_visible = bisect_left(branches, first_row, key=lambda mod_id: rows[mod_id][0])
            visible_branch = first_visible < len(branches) and rows[branches[first_visible]][0] <= last_row
            visible_target = first_row <= target_row <= last_row
            line_x = self._max_line_area_width - 6 - (group.offset_index % self._max_lines_in_area) * self._step_x
            draw = (target_id, group, branches, first_visible, line_x, highlighted)
            if not (highlighted or visible_branch or visible_target):
                # Off-screen endpoints leave identical vertical strokes in the viewport.
                pass_through[line_x, wrong_order] = group.color
            elif not visible_target and visible_branch and len(branches) == 1:
                source_id = branches[0]
                y = self._branch_y(item_rect(source_id), source_id, group)
                # Several off-screen targets can have the same stroke and arrow on one source row.
                stroke = (source_id, y, line_x, target_row < first_row, wrong_order, highlighted)
                overlapping_branches[stroke] = draw
            else:
                detailed.append(draw)
        detailed.extend(overlapping_branches.values())

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        h_scroll_offset = widget.horizontalScrollBar().value()
        painter.translate(-h_scroll_offset, 0)

        clip_rect = self.rect().translated(h_scroll_offset, 0)
        painter.setClipRect(clip_rect)

        for (line_x, _), line_color in pass_through.items():
            color = QColor(line_color)
            color.setAlpha(60)
            pen = QPen(color)
            pen.setWidthF(self._line_width)
            painter.setPen(pen)
            painter.drawLine(line_x, 0, line_x, height)

        for target_id, group, branches, first_visible, main_line_x, is_highlighted in detailed:
            target_rect = item_rect(target_id)
            first_rect = item_rect(branches[0])
            last_rect = item_rect(branches[-1])
            if not (target_rect.isValid() and first_rect.isValid() and last_rect.isValid()):
                continue

            target_y = target_rect.top() + target_rect.height() // 2
            line_top = min(target_y, first_rect.top() + first_rect.height() // 2)
            line_bottom = max(target_y, last_rect.top() + last_rect.height() // 2)
            if line_bottom < 0 or line_top > height:
                continue

            color = QColor(group.color)
            color.setAlpha(self._highlight_alpha if is_highlighted else 60)
            pen = QPen(color)
            pen.setWidthF(self._highlight_line_width if is_highlighted else self._line_width)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)

            painter.drawLine(main_line_x, max(-8, line_top), main_line_x, min(height + 8, line_bottom))

            branch_end_x = self._max_line_area_width - 2
            if -8 <= target_y <= height + 8:
                painter.drawLine(main_line_x, target_y, branch_end_x, target_y)
                dot_radius = 4 if is_highlighted else 3
                painter.setBrush(QBrush(color))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(QPoint(branch_end_x, target_y), dot_radius, dot_radius)

            for index in range(first_visible, len(branches)):
                source_id = branches[index]
                if rows[source_id][0] > last_row:
                    break
                source_rect = item_rect(source_id)
                source_y = self._branch_y(source_rect, source_id, group)
                center_y = source_rect.top() + source_rect.height() // 2

                painter.setPen(pen)
                if source_y == center_y:
                    painter.drawLine(main_line_x, center_y, branch_end_x, center_y)
                else:
                    offset_diff = abs(source_y - center_y)
                    base_bend = min(offset_diff, 16)
                    path = QPainterPath()
                    path.moveTo(main_line_x, center_y)
                    ctrl1_x = main_line_x + base_bend * 0.5
                    ctrl2_x = main_line_x + base_bend
                    path.cubicTo(ctrl1_x, center_y, ctrl2_x, source_y, branch_end_x, source_y)
                    painter.drawPath(path)

                arrow_size = 7 if is_highlighted else 5
                painter.setBrush(QBrush(color))
                painter.setPen(Qt.PenStyle.NoPen)

                arrow_points = [
                    QPoint(branch_end_x + arrow_size, source_y),
                    QPoint(branch_end_x - arrow_size // 2, source_y - arrow_size // 2),
                    QPoint(branch_end_x - arrow_size // 2, source_y + arrow_size // 2)
                ]
                painter.drawPolygon(QPolygon(arrow_points))

        painter.end()
