import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtWidgets import QMessageBox

from core.config_manager import ConfigManager
from core.game_session import SessionToken
from core.mod_manager import ModManager
from core.mod_service import ModService
from ui.views.mixins.profile_mixin import ProfileMixin
from ui.views.mixins.unsaved_changes_mixin import UnsavedChangesMixin
from yh_mods_manager_sdk import Mod


class _ProfileWindow(ProfileMixin, UnsavedChangesMixin):
    def __init__(self, config, manager, profile):
        self.config_manager = config
        self.mod_manager = manager
        self.mod_service = ModService(manager)
        self.game_adapter = None
        self._game_session = SimpleNamespace(token=SessionToken(config.get_game_id(), 1))
        self.current_profile_name = "first"
        self.current_profile = profile
        self._profile_options_draft = None
        self.profile_options_changed = Mock()
        self.profile_bar = Mock()
        self.status_bar = Mock()
        self._refresh_mod_lists = Mock()
        self.mod_service.load_profile(profile)
        self._mark_saved()


class ProfileSelectionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.config = self.reopen()
        self.manager = ModManager(self.config)
        self.manager.set_mods([Mod(id="a"), Mod(id="b")])
        self.first = self.config.create_profile("first", mod_order=["a"], get_mod_by_id=self.manager.get_mod_by_id)
        self.second = self.config.create_profile("second")
        self.assertTrue(self.config.set_last_profile("first"))

    def reopen(self):
        return ConfigManager(app_data_dir=str(self.root), game_id="example")

    def test_failed_selection_write_keeps_active_and_persisted_choices_separate(self):
        with patch.object(self.config._json, "save_to_file", return_value=False):
            self.assertFalse(self.config.set_last_profile("second"))
        self.assertTrue(self.config.profile_selection_pending)
        self.assertIs(self.config.get_active_profile(), self.second)
        self.assertEqual(self.config.get_last_profile_name(), "second")
        self.assertEqual(self.reopen().get_last_profile_name(), "first")

        self.assertTrue(self.config.update_game_settings({"disable_steam_monitor": True}))
        self.assertEqual(self.reopen().get_last_profile_name(), "first")
        self.assertTrue(self.config.save_profile_selection())
        self.assertFalse(self.config.profile_selection_pending)
        self.assertEqual(self.reopen().get_last_profile_name(), "second")

    def test_save_and_retry_preserve_successfully_written_profile_content(self):
        window = _ProfileWindow(self.config, self.manager, self.first)
        save_file = self.config._json.save_to_file
        settings_attempts = iter((False, False, True))

        def write(data, path, **kwargs):
            if path == self.config._game_settings_path and not next(settings_attempts):
                return False
            return save_file(data, path, **kwargs)

        def respond(*_):
            reloaded = self.reopen()
            self.assertEqual(reloaded.get_last_profile_name(), "first")
            if reloaded.get_profile("second").mod_order == ["b"]:
                return QMessageBox.StandardButton.Retry
            return QMessageBox.StandardButton.Ignore

        with (patch.object(self.config._json, "save_to_file", side_effect=write),
              patch.object(QMessageBox, "warning", side_effect=respond) as warning):
            window._on_profile_changed("second", skip_unsaved_check=True)
            self.assertIs(window.current_profile, self.second)
            self.assertTrue(self.config.profile_selection_pending)
            self.assertEqual(window.mod_service.enabled_mod_order, [])
            window.mod_service.enable_mods(["b"])
            self.assertTrue(window._save_current_profile(notify_plugins=False))

        self.assertEqual(warning.call_count, 2)
        self.assertFalse(self.config.profile_selection_pending)
        reloaded = self.reopen()
        self.assertEqual(reloaded.get_last_profile_name(), "second")
        self.assertEqual(reloaded.get_active_profile().mod_order, ["b"])
        self.assertEqual(reloaded.get_profile("first").mod_order, ["a"])
