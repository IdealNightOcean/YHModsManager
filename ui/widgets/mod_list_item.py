from html import escape

from PyQt6.QtCore import Qt, QRect
from PyQt6.QtGui import QPainter, QColor, QPen, QBrush, QFontMetrics, QFont
from PyQt6.QtWidgets import QListWidgetItem, QStyledItemDelegate, QStyle, QStyleOptionViewItem

from yh_mods_manager_sdk import ListType, StatusType, Mod, ListItemState, ToggleListEntry
from yh_mods_manager_sdk.enum_extension import EnumExtension
from utils.icons import IconManager, get_mod_type_icon, get_status_icon, get_tooltip_with_icon
from ..i18n import tr
from ..styles import FontSize, get_calculated_font_size, get_ui_constant
from ..theme_manager import get_color


# 模块级缓存：主题变化时清空
_status_colors_cache = {}
_status_colors_theme_id = None


def get_cached_status_colors():
    """带缓存的状态颜色获取，主题变化时自动刷新"""
    global _status_colors_cache, _status_colors_theme_id
    from ui.theme_manager import get_theme_manager
    current_theme = get_theme_manager().current_theme_id
    if current_theme != _status_colors_theme_id:
        _status_colors_cache = {
            StatusType.NORMAL: get_color('status_normal'),
            StatusType.WARNING: get_color('status_warning'),
            StatusType.ERROR: get_color('status_error'),
        }
        _status_colors_theme_id = current_theme
    return _status_colors_cache


class DelegateDataProvider:
    """Store selection state and evaluate plugin highlights for rows as Qt paints them."""

    def __init__(self, resolve_plugin_highlight=None):
        self._selection_states: dict = {}
        self._primary_id: str = None
        self._is_primary_enabled: bool = False
        self._primary_dependencies: set = set()
        self._resolve_plugin_highlight = resolve_plugin_highlight
        self._plugin_highlights: dict = {}

    def update(self, selection_manager, mod_manager):
        """从管理器中提取数据，缓存到本地"""
        self._selection_states = {
            mod_id: selection_manager.get_state(mod_id) for mod_id in selection_manager.get_selected_ids()
        }
        self._primary_id = selection_manager.get_primary_selection()
        self._is_primary_enabled = bool(self._primary_id and mod_manager.is_mod_enabled(self._primary_id))
        self._primary_dependencies = mod_manager.get_mod_dependencies(self._primary_id) if self._primary_id else set()
        self.invalidate_plugin_highlights()

    def invalidate_plugin_highlights(self):
        self._plugin_highlights.clear()

    def get_selection_state(self, mod_id: str) -> ListItemState:
        return self._selection_states.get(mod_id, ListItemState.NONE)

    def get_primary_id(self) -> str:
        return self._primary_id

    def is_primary_enabled(self) -> bool:
        return self._is_primary_enabled

    def is_dependency_of_primary(self, mod_id: str) -> bool:
        return mod_id in self._primary_dependencies

    def get_plugin_highlight(self, mod: Mod):
        if self._resolve_plugin_highlight is None:
            return None
        if mod.id not in self._plugin_highlights:
            self._plugin_highlights[mod.id] = self._resolve_plugin_highlight(mod)
        return self._plugin_highlights[mod.id]


class ModListItem(QListWidgetItem):

    def __init__(self, mod: Mod):
        super().__init__()
        self.mod = mod
        self.is_masked = False

    def data(self, role):
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            return self.mod.display_name
        if role == Qt.ItemDataRole.ToolTipRole:
            return self._tooltip()
        return super().data(role)

    def _tooltip(self):
        mod = self.mod
        tooltip_parts = []
        if mod.custom_name:
            tooltip_parts.append(f"{tr('custom_name')}: {mod.custom_name}")
            tooltip_parts.append(f"{tr('original_name')}: {mod.name}")
        else:
            tooltip_parts.append(f"{tr('info_name')}: {mod.name}")
        tooltip_parts.append(f"ID: {mod.original_id}")
        if mod.note:
            tooltip_parts.append(f"{tr('note')}: {mod.note}")

        for issue_status in EnumExtension.PREDEFINE_MOD_ISSUES_STATUS:
            if not mod.has_visible_issue(issue_status):
                continue

            details = mod.get_issue_details(issue_status)
            if not details:
                continue

            icon_name, color_key = "", "text"
            if issue_status in IconManager.STATUS_ICON_MAP:
                icon_name, color_key = IconManager.STATUS_ICON_MAP[issue_status]

            tooltip_parts.append("")
            tooltip_parts.append(get_tooltip_with_icon(tr(EnumExtension.get_issue_label_key(issue_status)), icon_name,
                                                       get_color(color_key), 14) + ":")
            tooltip_parts.extend(f"  - {detail}" for detail in details)

        return "<br>".join(tooltip_parts)


class ToggleListItem(QListWidgetItem):
    def __init__(self, entry: ToggleListEntry, parent=None):
        super().__init__(entry.title, parent)
        self.entry = entry
        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if entry.can_toggle:
            flags |= Qt.ItemFlag.ItemIsDragEnabled
        self.setFlags(flags)
        self.setData(Qt.ItemDataRole.UserRole, entry.id)

    def update_display(self, metadata=None):
        title = metadata.custom_name if metadata and metadata.custom_name else self.entry.title
        if self.entry.annotation:
            title = f"{title} ({self.entry.annotation})"
        self.setText(title)

        tooltip = [title]
        if metadata and metadata.custom_name:
            tooltip.append(f"{tr('original_name')}: {self.entry.title}")
        if metadata and metadata.note:
            tooltip.append(f"{tr('note')}: {metadata.note}")
        self.setToolTip("<br>".join(escape(line) for line in tooltip))
        color = QColor(metadata.custom_color) if metadata and metadata.custom_color else QColor()
        self.setForeground(QBrush(color) if color.isValid() else QBrush())


class ModListDelegate(QStyledItemDelegate):
    def __init__(self, parent=None, base_font_size=11, data_provider: DelegateDataProvider = None):
        super().__init__(parent)
        self._base_font_size = base_font_size
        self._data_provider = data_provider or DelegateDataProvider()
        self._color_cache: dict = {}
        self._cache_theme_id: str = None

        self._box_spacing = get_ui_constant('mod_list_item', 'box_spacing', 6)
        self._border_radius = get_ui_constant('mod_list_item', 'border_radius', 6)
        self._order_font_size = get_ui_constant('mod_list_item', 'order_font_size', 9)
        self._item_height = get_ui_constant('mod_list_item', 'item_height', 32)
        self._box_height = get_ui_constant('mod_list_item', 'box_height', 26)
        self._enabled_left_margin = get_ui_constant('mod_list_item', 'enabled_left_margin', 60)
        self._disabled_left_margin = get_ui_constant('mod_list_item', 'disabled_left_margin', 8)
        self._icon_size = get_ui_constant('mod_list_item', 'icon_size', 16)
        self._status_icon_size = get_ui_constant('mod_list_item', 'status_icon_size', 16)
        self._content_padding = get_ui_constant('mod_list_item', 'content_padding', 8)
        self._icon_text_spacing = get_ui_constant('mod_list_item', 'icon_text_spacing', 6)
        self._status_icon_spacing = get_ui_constant('mod_list_item', 'status_icon_spacing', 2)

    def _cached_color(self, key: str) -> QColor:
        """缓存主题颜色，主题变化时自动刷新"""
        from ui.theme_manager import get_theme_manager
        current_theme = get_theme_manager().current_theme_id
        if current_theme != self._cache_theme_id:
            self._color_cache.clear()
            self._cache_theme_id = current_theme
        if key not in self._color_cache:
            self._color_cache[key] = QColor(get_color(key))
        return self._color_cache[key]

    @staticmethod
    def _get_status_color(mod: Mod) -> str:
        status_colors = get_cached_status_colors()
        if mod.has_visible_static_issue():
            return status_colors[StatusType.ERROR]
        elif mod.has_visible_warning_issue():
            return status_colors[StatusType.WARNING]
        else:
            return status_colors[StatusType.NORMAL]

    def _get_text_color(self, mod: Mod) -> QColor:
        if mod.custom_color:
            return QColor(mod.custom_color)
        elif mod.has_visible_error_issue():
            return self._cached_color('error')
        elif mod.has_visible_warning_issue():
            return self._cached_color('warning')
        else:
            return self._cached_color('text')

    @staticmethod
    def _draw_rounded_box(painter: QPainter, rect: QRect, bg_color: QColor, border_color: QColor = None,
                          radius: int = 6):
        painter.setBrush(QBrush(bg_color))
        if border_color:
            painter.setPen(QPen(border_color, 1))
        else:
            painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(rect, radius, radius)

    @staticmethod
    def _elide_text(text: str, fm: QFontMetrics, max_width: int) -> str:
        if fm.horizontalAdvance(text) <= max_width:
            return text
        return fm.elidedText(text, Qt.TextElideMode.ElideRight, max_width)

    def paint(self, painter, option, index):
        from PyQt6.QtCore import QRect

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        parent = self.parent()
        item = parent.itemFromIndex(index) if parent else None

        if not isinstance(item, (ModListItem, ToggleListItem)):
            if option.state & QStyle.StateFlag.State_Selected:
                painter.fillRect(option.rect, self._cached_color('surface_selected'))
            elif option.state & QStyle.StateFlag.State_MouseOver:
                painter.fillRect(option.rect, self._cached_color('surface_lighter'))
            else:
                if option.features & QStyleOptionViewItem.ViewItemFeature.Alternate:
                    painter.fillRect(option.rect, self._cached_color('surface_light'))
                else:
                    painter.fillRect(option.rect, self._cached_color('surface'))
            painter.restore()
            super().paint(painter, option, index)
            return

        mod = item.mod if isinstance(item, ModListItem) else None
        provider = self._data_provider
        if mod is not None:
            item_state = provider.get_selection_state(mod.id)
            is_selected = bool(item_state & (ListItemState.GLOBAL_SELECTED | ListItemState.MULTI_SELECTED | ListItemState.SELECTED))
            primary_id = provider.get_primary_id()
            is_dependency_of_selected = (primary_id and provider.is_primary_enabled() and primary_id != mod.id
                                         and provider.is_dependency_of_primary(mod.id))
            plugin_highlight = None if is_selected or is_dependency_of_selected else provider.get_plugin_highlight(mod)
        else:
            is_selected = bool(option.state & QStyle.StateFlag.State_Selected)
            is_dependency_of_selected = False
            plugin_highlight = None

        if option.features & QStyleOptionViewItem.ViewItemFeature.Alternate:
            painter.fillRect(option.rect, self._cached_color('surface_light'))
        else:
            painter.fillRect(option.rect, self._cached_color('surface'))

        font = option.font
        font.setPointSize(get_calculated_font_size(self._base_font_size, FontSize.SMALL))
        font.setBold(True)
        fm = QFontMetrics(font)
        item_height = option.rect.height()
        item_top = option.rect.top()
        item_left = option.rect.left()
        item_width = option.rect.width()

        if parent:
            viewport_width = parent.viewport().width()
            item_width = viewport_width

        item_right = item_left + item_width

        if mod is not None:
            text_color = self._get_text_color(mod)
        else:
            foreground = item.foreground()
            text_color = (foreground.color() if foreground.style() != Qt.BrushStyle.NoBrush
                          else self._cached_color('text'))

        box_height = self._box_height
        box_y = item_top + (item_height - box_height) // 2

        current_x = item_left + self._disabled_left_margin
        if mod is not None:
            if parent and parent.list_type == ListType.ENABLED:
                current_x = item_left + self._enabled_left_margin
            order_font = QFont(font)
            order_font.setPointSize(get_calculated_font_size(self._order_font_size, FontSize.BASE))
            order_text = str(index.row() + 1)
            order_width = max(QFontMetrics(order_font).horizontalAdvance(order_text) + 8, 22)
            order_rect = QRect(current_x, box_y, order_width, box_height)
            status_color = QColor(ModListDelegate._get_status_color(mod))
            status_color.setAlpha(180)
            ModListDelegate._draw_rounded_box(painter, order_rect, status_color, self._cached_color('border'),
                                              self._border_radius)
            painter.setPen(QPen(self._cached_color('text')))
            painter.setFont(order_font)
            painter.drawText(order_rect, Qt.AlignmentFlag.AlignCenter, order_text)
            current_x = order_rect.right() + self._box_spacing

        info_box_left = current_x
        info_box_width = item_right - self._disabled_left_margin - info_box_left

        if info_box_width < 5:
            info_box_width = 5

        info_box_rect = QRect(info_box_left, box_y, info_box_width, box_height)

        if is_selected:
            info_bg_color = self._cached_color('surface_selected')
            info_border_color = self._cached_color('surface_selected_hover')
        elif is_dependency_of_selected:
            info_bg_color = self._cached_color('surface_dependency_highlight')
            info_border_color = self._cached_color('border_dependency')
        elif plugin_highlight:
            info_bg_color = QColor(plugin_highlight.background_color)
            info_border_color = QColor(plugin_highlight.border_color) if plugin_highlight.border_color else self._cached_color('border')
        elif option.state & QStyle.StateFlag.State_MouseOver:
            info_bg_color = self._cached_color('surface_lighter')
            info_border_color = self._cached_color('border_light')
        else:
            info_bg_color = QColor(self._cached_color('surface_lighter'))
            info_bg_color.setAlpha(180)
            info_border_color = self._cached_color('border')

        ModListDelegate._draw_rounded_box(painter, info_box_rect, info_bg_color, info_border_color, self._border_radius)

        content_left = info_box_rect.left() + self._content_padding
        content_right = info_box_rect.right() - self._content_padding

        icon_size = self._icon_size
        icon_y = box_y + (box_height - icon_size) // 2
        icon_x = content_left

        mod_type = mod.mod_type if mod is not None else item.entry.icon_type
        mod_type_icon = get_mod_type_icon(mod_type, icon_size)
        pixmap = mod_type_icon.pixmap(icon_size, icon_size)
        painter.drawPixmap(icon_x, icon_y, pixmap)

        current_x = icon_x + icon_size + self._icon_text_spacing

        status_icon_size = self._status_icon_size
        status_icon_y = box_y + (box_height - status_icon_size) // 2

        if mod is not None:
            for issue_status in EnumExtension.PREDEFINE_MOD_ISSUES_STATUS:
                if mod.has_visible_issue(issue_status):
                    icon = get_status_icon(issue_status, status_icon_size)
                    pixmap = icon.pixmap(status_icon_size, status_icon_size)
                    painter.drawPixmap(current_x, status_icon_y, pixmap)
                    current_x += status_icon_size + self._status_icon_spacing

        max_text_width = content_right - current_x - self._icon_text_spacing
        if max_text_width < 0:
            max_text_width = 0

        mod_name = mod.display_name if mod is not None else item.text()
        if fm.horizontalAdvance(mod_name) > max_text_width:
            mod_name = ModListDelegate._elide_text(mod_name, fm, max_text_width)

        text_rect = QRect(current_x, info_box_rect.top(), max_text_width, info_box_rect.height())

        painter.setPen(QPen(text_color))
        painter.setFont(font)
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, mod_name)

        if mod is not None and item.is_masked:
            mask_color = QColor(self._cached_color('surface'))
            mask_color.setAlpha(180)
            painter.fillRect(option.rect, mask_color)

        painter.restore()

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setHeight(self._item_height)
        return size
