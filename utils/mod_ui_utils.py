import os
from typing import Optional

from yh_mods_manager_sdk import Mod, PlatformUtils


class ModUIUtils:
    @staticmethod
    def open_mod_folder(mod: Optional[Mod]) -> bool:
        if mod and mod.path:
            path = mod.path
            if os.path.exists(path):
                if os.path.isfile(path):
                    path = os.path.dirname(path)
                os.startfile(path)
                return True
        return False

    @staticmethod
    def open_workshop_page(mod: Optional[Mod]) -> bool:
        if mod and mod.source.is_steam_workshop:
            result = PlatformUtils.open_workshop_page(mod.source.item_id)
            return result.success
        return False
