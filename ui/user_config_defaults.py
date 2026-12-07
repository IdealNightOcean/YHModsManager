"""将当前主题的默认值提供给用户配置层。"""

from core.user_config_manager import UserConfigDefaults
from .styles import get_ui_constant
from .theme_manager import get_theme_manager


def get_user_config_defaults() -> UserConfigDefaults:
    theme = get_theme_manager()
    palette = get_ui_constant("fallback_colors", "default_color_palette", {
        "color_red": "#FF6B6B",
        "color_green": "#4ECDC4",
        "color_blue": "#4A90D9",
        "color_yellow": "#F1C40F",
        "color_purple": "#9B59B6",
        "color_orange": "#E67E22",
        "color_pink": "#E91E63",
        "color_cyan": "#00BCD4",
    })
    return UserConfigDefaults(theme.get_tag_colors(), dict(palette), theme.DEFAULT_COLOR)
