from PyQt6.QtCore import Qt, QRect
from PyQt6.QtGui import QPainter, QColor, QPen, QBrush, QFontMetrics, QFont
from PyQt6.QtWidgets import QListWidgetItem, QStyledItemDelegate, QStyle, QStyleOptionViewItem

from yh_mods_manager_sdk import ListType, StatusType, Mod, ListItemState
from yh_mods_manager_sdk.enum_extension import EnumExtension
from utils.icons import IconManager, get_mod_type_icon, get_status_icon, get_tooltip_with_icon
from ..i18n import tr
from ..styles import FontSize, get_calculated_font_size, get_ui_constant
from ..theme_manager import get_color


def get_status_colors():
    return {
        StatusType.NORMAL: get_color('status_normal'),
        StatusType.WARNING: get_color('status_warning'),
        StatusType.ERROR: get_color('status_error'),
    }


class DelegateDataProvider:
    """为ModListDelegate提供数据的接口，解耦Delegate与MainWindow的直接依赖

    在paint()前由列表控件更新数据，Delegate仅读取，不反向访问MainWindow。
    """

    def __init__(self):
        self._selection_states: dict = {}
        self._primary_id: str = None
        self._is_primary_enabled: bool = False
        self._primary_dependencies: set = set()
        self._plugin_highlights: dict = {}

    def update(self, selection_manager=None, mod_manager=None, highlight_manager=None, all_mod_ids: list = None):
        """从管理器中提取数据，缓存到本地"""
        self._selection_states.clear()
        self._primary_id = None
        self._is_primary_enabled = False
        self._primary_dependencies.clear()
        self._plugin_highlights.clear()

        if selection_manager:
            self._primary_id = selection_manager.get_primary_selection()
            if all_mod_ids:
                for mod_id in all_mod_ids:
                    self._selection_states[mod_id] = selection_manager.get_state(mod_id)

        if mod_manager and self._primary_id:
            self._is_primary_enabled = mod_manager.is_mod_enabled(self._primary_id)
            self._primary_dependencies = mod_manager.get_mod_dependencies(self._primary_id)

        if highlight_manager:
            pass  # highlight逐mod查询，见get_plugin_highlight

    def update_highlights(self, highlight_manager, mod_ids: list):
        """批量更新插件高亮"""
        self._plugin_highlights.clear()
        if highlight_manager:
            for mod_id in mod_ids:
                mod = None
                # highlight_manager需要Mod对象，由调用方提供
                # 此处仅缓存已有结果

    def set_plugin_highlight(self, mod_id: str, highlight):
        """设置单个mod的插件高亮"""
        if highlight:
            self._plugin_highlights[mod_id] = highlight

    def get_selection_state(self, mod_id: str) -> ListItemState:
        return self._selection_states.get(mod_id, ListItemState.NONE)

    def get_primary_id(self) -> str:
        return self._primary_id

    def is_primary_enabled(self) -> bool:
        return self._is_primary_enabled

    def is_dependency_of_primary(self, mod_id: str) -> bool:
        return mod_id in self._primary_dependencies

    def get_plugin_highlight(self, mod_id: str):
        return self._plugin_highlights.get(mod_id)


class ModListItem(QListWidgetItem):

    def __init__(self, mod: Mod, show_order: bool = False, order: int = 0, is_masked: bool = False, parent=None):
        super().__init__(parent)
        self.mod = mod
        self.show_order = show_order
        self.order = order
        self.is_masked = is_masked
        self.update_display()

    def update_display(self):
        mod = self.mod
        self.setText(mod.display_name)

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
                                                       get_color(color_key), 14) + (":" if details else ""))

            if details:
                for detail in details:
                    tooltip_parts.append(f"  - {detail}")

        self.setToolTip("<br>".join(tooltip_parts))


class ModListDelegate(QStyledItemDelegate):
    def __init__(self, parent=None, base_font_size=11, data_provider: DelegateDataProvider = None):
        super().__init__(parent)
        self._base_font_size = base_font_size
        self._default_tag_color = get_color('tag_default')
        self._data_provider = data_provider or DelegateDataProvider()
        self._color_cache: dict = {}
        self._cache_theme_id: str = None

        self._status_bar_width = get_ui_constant('mod_list_item', 'status_bar_width', 4)
        self._order_box_width = get_ui_constant('mod_list_item', 'order_box_width', 28)
        self._order_box_height = get_ui_constant('mod_list_item', 'order_box_height', 20)
        self._info_box_padding = get_ui_constant('mod_list_item', 'info_box_padding', 8)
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
        status_colors = get_status_colors()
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

        if not item:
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

        mod = item.mod
        order = item.order

        provider = self._data_provider

        item_state = provider.get_selection_state(mod.id)
        primary_id = provider.get_primary_id()
        is_selected_enabled = provider.is_primary_enabled()

        is_dependency_of_selected = False
        if primary_id and is_selected_enabled and primary_id != mod.id:
            is_dependency_of_selected = provider.is_dependency_of_primary(mod.id)

        is_global_selected = bool(item_state & ListItemState.GLOBAL_SELECTED)
        is_multi_selected = bool(item_state & ListItemState.MULTI_SELECTED)
        is_any_selected = bool(item_state & ListItemState.SELECTED)

        is_enabled_list = parent.list_type == ListType.ENABLED if parent else False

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

        status_color_str = ModListDelegate._get_status_color(mod)
        status_color = QColor(status_color_str)

        text_color = self._get_text_color(mod)

        box_height = 26
        box_y = item_top + (item_height - box_height) // 2

        left_margin = self._enabled_left_margin if is_enabled_list else self._disabled_left_margin
        current_x = item_left + left_margin

        order_font = QFont(font)
        order_font.setPointSize(get_calculated_font_size(self._order_font_size, FontSize.BASE))
        order_fm = QFontMetrics(order_font)
        order_text = str(order)
        order_box_width = order_fm.horizontalAdvance(order_text) + 8
        order_box_width = max(order_box_width, 22)
        order_box_rect = QRect(current_x, box_y, order_box_width, box_height)

        semi_transparent_status = QColor(status_color)
        semi_transparent_status.setAlpha(180)
        ModListDelegate._draw_rounded_box(painter, order_box_rect, semi_transparent_status, self._cached_color('border'),
                                          self._border_radius)

        order_text_rect = QRect(current_x, box_y, order_box_width, box_height)
        order_text_color = self._cached_color('text')
        painter.setPen(QPen(order_text_color))
        painter.setFont(order_font)
        painter.drawText(order_text_rect, Qt.AlignmentFlag.AlignCenter, order_text)

        current_x = order_box_rect.right() + self._box_spacing

        info_box_left = current_x
        info_box_width = item_right - self._disabled_left_margin - info_box_left

        if info_box_width < 5:
            info_box_width = 5

        info_box_rect = QRect(info_box_left, box_y, info_box_width, box_height)

        plugin_highlight = provider.get_plugin_highlight(mod.id)

        if is_global_selected or is_multi_selected or is_any_selected:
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

        mod_type_icon = get_mod_type_icon(mod.mod_type, icon_size)
        pixmap = mod_type_icon.pixmap(icon_size, icon_size)
        painter.drawPixmap(icon_x, icon_y, pixmap)

        current_x = icon_x + icon_size + self._icon_text_spacing

        status_icon_size = self._status_icon_size
        status_icon_y = box_y + (box_height - status_icon_size) // 2

        for issue_status in EnumExtension.PREDEFINE_MOD_ISSUES_STATUS:
            if mod.has_visible_issue(issue_status):
                icon = get_status_icon(issue_status, status_icon_size)
                pixmap = icon.pixmap(status_icon_size, status_icon_size)
                painter.drawPixmap(current_x, status_icon_y, pixmap)
                current_x += status_icon_size + self._status_icon_spacing

        max_text_width = content_right - current_x - self._icon_text_spacing
        if max_text_width < 0:
            max_text_width = 0

        mod_name = mod.display_name
        if fm.horizontalAdvance(mod_name) > max_text_width:
            mod_name = ModListDelegate._elide_text(mod_name, fm, max_text_width)

        text_rect = QRect(current_x, info_box_rect.top(), max_text_width, info_box_rect.height())

        painter.setPen(QPen(text_color))
        painter.setFont(font)
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, mod_name)

        if item.is_masked:
            mask_color = QColor(self._cached_color('surface'))
            mask_color.setAlpha(180)
            painter.fillRect(option.rect, mask_color)

        painter.restore()

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setHeight(self._item_height)
        return size
