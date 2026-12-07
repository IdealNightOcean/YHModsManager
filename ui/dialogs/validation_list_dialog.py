from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QWidget, QScrollArea, QApplication
)

from ..i18n import tr
from ..styles import get_calculated_font_size, FontSize, get_ui_constant
from yh_mods_manager_sdk.ui_enums import PropertyName, ButtonType
from ..ui_enums import LocalButtonType, LabelType, ScrollAreaType, DialogType


class ValidationListDialog(QDialog):
    """带滚动列表和复制按钮的验证对话框基类

    提供通用的布局结构：标题信息 + 滚动列表 + 复制按钮 + 操作按钮
    子类可填充默认滚动区域，也可提供自己的内容控件。
    """

    def __init__(self, base_font_size: int = 14, parent=None):
        super().__init__(parent)
        self._base_font_size = base_font_size
        self._setup_ui()

    def _get_config_key(self) -> str:
        """返回ui_constants.json中的配置键名"""
        raise NotImplementedError

    def _get_window_title_key(self) -> str:
        """返回窗口标题的翻译key"""
        raise NotImplementedError

    def _get_info_text(self) -> str:
        """返回信息标签文本"""
        raise NotImplementedError

    def _populate_scroll_content(self, scroll_layout: QVBoxLayout):
        """填充滚动区域内容"""
        raise NotImplementedError

    def _get_copy_text(self) -> str:
        """返回复制到剪贴板的文本"""
        raise NotImplementedError

    def _get_copy_button_text(self) -> str:
        """返回复制按钮的文本翻译key"""
        raise NotImplementedError

    def _get_reset_copy_button_text(self) -> str:
        """返回重置后复制按钮的文本翻译key"""
        raise NotImplementedError

    def _create_action_buttons(self, btn_layout: QHBoxLayout):
        """创建底部操作按钮，子类可覆盖"""
        btn_layout.addStretch()
        ok_btn = QPushButton(tr("ok"))
        ok_btn.setProperty(PropertyName.BUTTON_TYPE.value, ButtonType.ACCENT.value)
        ok_btn.clicked.connect(self.accept)
        btn_layout.addWidget(ok_btn)

    def _setup_ui(self):
        config_key = self._get_config_key()

        self.setWindowTitle(tr(self._get_window_title_key()))
        self.setMinimumWidth(get_ui_constant(config_key, 'min_width', 550))
        self.setMinimumHeight(get_ui_constant(config_key, 'min_height', 400))

        layout = QVBoxLayout(self)
        layout.setSpacing(get_ui_constant(config_key, 'spacing', 12))
        layout.setContentsMargins(*([get_ui_constant(config_key, 'margin', 16)] * 4))

        self._apply_dialog_style()

        info_label = QLabel(self._get_info_text())
        info_label.setWordWrap(True)
        info_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.VALIDATION_INFO.value)
        font = info_label.font()
        font.setBold(True)
        font.setPointSize(get_calculated_font_size(self._base_font_size, FontSize.BASE))
        info_label.setFont(font)
        layout.addWidget(info_label)

        layout.addWidget(self._create_content(config_key), 1)

        copy_layout = QHBoxLayout()
        copy_layout.addStretch()

        self.copy_btn = QPushButton(tr(self._get_copy_button_text()))
        self.copy_btn.setProperty(PropertyName.BUTTON_TYPE.value, ButtonType.STANDARD.value)
        self.copy_btn.clicked.connect(self._on_copy)
        copy_layout.addWidget(self.copy_btn)

        layout.addLayout(copy_layout)

        btn_layout = QHBoxLayout()
        self._create_action_buttons(btn_layout)
        layout.addLayout(btn_layout)

    def _create_content(self, config_key: str) -> QWidget:
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll_area.setProperty(PropertyName.SCROLL_AREA_TYPE.value, ScrollAreaType.VALIDATION.value)

        scroll_content = QWidget()
        scroll_layout = QVBoxLayout(scroll_content)
        scroll_layout.setContentsMargins(*([get_ui_constant(config_key, 'scroll_margin', 8)] * 4))
        scroll_layout.setSpacing(get_ui_constant(config_key, 'scroll_spacing', 4))
        self._populate_scroll_content(scroll_layout)
        scroll_layout.addStretch()
        scroll_area.setWidget(scroll_content)
        return scroll_area

    def _apply_dialog_style(self):
        self.setProperty(PropertyName.DIALOG_TYPE.value, DialogType.VALIDATION.value)

    def _on_copy(self):
        text = self._get_copy_text()
        clipboard = QApplication.clipboard()
        clipboard.setText(text)

        self.copy_btn.setText(tr("copied"))
        self.copy_btn.setProperty(PropertyName.BUTTON_TYPE.value, LocalButtonType.COPIED.value)
        self.copy_btn.style().unpolish(self.copy_btn)
        self.copy_btn.style().polish(self.copy_btn)

        QTimer.singleShot(1500, self._reset_copy_button)

    def _reset_copy_button(self):
        self.copy_btn.setText(tr(self._get_reset_copy_button_text()))
        self.copy_btn.setProperty(PropertyName.BUTTON_TYPE.value, ButtonType.STANDARD.value)
        self.copy_btn.style().unpolish(self.copy_btn)
        self.copy_btn.style().polish(self.copy_btn)
