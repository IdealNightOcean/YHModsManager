import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from core.config_manager import ConfigManager
from core.highlight_rule_manager import HighlightRuleManager
from core.manager_collection import ManagerCollection
from plugin_system.plugin_loader import PluginLoader
from yh_mods_manager_sdk import Mod, PluginEventType, PluginType, get_event_bus


_FEATURE = """
from yh_mods_manager_sdk import FeaturePlugin, PluginEventType

class Probe(FeaturePlugin):
    PLUGIN_ID = "probe-runtime"
    event_count = 0

    def get_subscribed_events(self):
        return [PluginEventType.GAME_CHANGED]

    def on_event(self, event):
        self.event_count += 1

    def on_startup_complete(self, context):
        self.register_highlight_rule("probe-highlight", lambda mod: True, "#123456")
"""


class PluginLifecycleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.enterContext(patch("plugin_system.plugin_loader.get_app_data_dir", return_value=temporary.name))
        self.enterContext(patch.object(PluginLoader, "_instance", None))
        self.loader = PluginLoader()
        self.addCleanup(self.loader.cleanup)
        self.config = ConfigManager(app_data_dir=temporary.name)
        self.highlights = HighlightRuleManager()
        self.managers = ManagerCollection(config_manager=self.config, highlight_rule_manager=self.highlights)
        self.start_loader()

    def stage_package(self, version, source):
        path = self.root / f"probe-{version}.vpkg"
        with zipfile.ZipFile(path, "w") as package:
            package.writestr("manifest.json", json.dumps({
                "plugin_id": "probe", "plugin_type": "feature", "sdk_major": 2,
                "plugin_version": version, "entry_point": "plugin",
            }))
            package.writestr("plugin.py", source)
        self.assertTrue(self.loader.install_plugin(str(path), lambda info, replacing: True))

    def start_loader(self):
        self.loader.initialize(str(self.root / "plugins"), config_manager=self.config)

    def test_installed_feature_unsubscribes_and_removes_highlights_on_unload(self):
        self.stage_package("1.0.0", _FEATURE)
        self.assertEqual(self.loader.get_available_feature_plugins(), {})
        self.assertTrue(self.loader.initialize_feature_plugins(self.managers)["probe"][0])
        plugin = self.loader.get_available_feature_plugins()["probe"]
        mod = Mod(id="example")
        get_event_bus().publish(PluginEventType.GAME_CHANGED)
        self.assertEqual(plugin.event_count, 1)
        self.assertEqual(self.highlights.get_highlight(mod).plugin_id, "probe-runtime")

        self.assertTrue(self.loader.unload_plugin("probe"))
        get_event_bus().publish(PluginEventType.GAME_CHANGED)
        self.assertEqual(plugin.event_count, 1)
        self.assertIsNone(self.highlights.get_highlight(mod))
        self.assertEqual(self.loader.get_available_feature_plugins(), {})

    def test_failed_upgrade_keeps_the_installed_version(self):
        self.stage_package("1.0.0", _FEATURE)
        self.assertTrue(self.loader.initialize_feature_plugins(self.managers)["probe"][0])
        installed = self.loader.get_installed_plugins(PluginType.FEATURE)["probe"]
        path = Path(installed.plugin_path)
        original = path.read_bytes()
        self.stage_package("2.0.0", "from .missing_module import resource\n")

        self.loader.cleanup()
        self.start_loader()
        with self.assertLogs("plugin_system.plugin_loader", level="WARNING"):
            self.assertTrue(self.loader.initialize_feature_plugins(self.managers)["probe"][0])
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(self.loader.get_plugin_info("probe").plugin_version, "1.0.0")
        self.assertIn("probe", self.loader.get_available_feature_plugins())
        self.assertEqual(self.loader.get_pending_plugins(PluginType.FEATURE), {})
        failure, = self.loader.take_installation_failures()
        self.assertIn("ModuleNotFoundError", failure.reason)
        self.assertFalse(failure.rollback_error)
