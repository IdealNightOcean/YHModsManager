"""Verify that the installed SDK can build and load the companion plugins."""

import argparse
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import yh_mods_manager_sdk as sdk
from yh_mods_manager_sdk.plugin_cli import main as pack_plugins

ROOT = Path(__file__).resolve().parents[2]


def check_installed_sdk() -> None:
    source_dir = ROOT / "yh_mods_manager_sdk"
    installed_dir = Path(sdk.__file__).resolve().parent
    if installed_dir == source_dir:
        raise ValueError("Install the built SDK wheel and run this check with Python -I")
    for source in [*source_dir.glob("*.py"), source_dir / "py.typed"]:
        installed = installed_dir / source.name
        if not installed.is_file() or source.read_bytes().splitlines() != installed.read_bytes().splitlines():
            raise ValueError(f"Installed SDK does not match the host checkout: {source.name}")


def check_plugin_delivery(source_dir: Path) -> None:
    check_installed_sdk()
    sys.path.insert(0, str(ROOT))
    from core.config_manager import ConfigManager
    from core.manager_collection import ManagerCollection
    from core.mod_manager import ModManager
    from core.mod_service import ModService
    from plugin_system.plugin_loader import PluginLoader
    from ui.i18n import init_i18n

    with TemporaryDirectory() as directory, patch("plugin_system.plugin_loader.get_app_data_dir", return_value=directory):
        config = ConfigManager(app_data_dir=directory)
        init_i18n(config.config_dir)
        managers = ManagerCollection(config_manager=config, mod_service=ModService(ModManager(config)))
        loader = PluginLoader()
        loader.initialize(plugins_dir=str(Path(directory) / "plugins"), config_manager=config)
        try:
            for kind in sdk.PluginType:
                manifests = list((source_dir / kind.value).glob("*/manifest.json"))
                if not manifests:
                    raise ValueError(f"No {kind.value} plugins found under {source_dir}")
                output = Path(directory) / "packages"
                if pack_plugins(source_dir, output, ["--type", kind.value]):
                    raise ValueError(f"Failed to build {kind.value} plugins")
                packages = sorted((output / kind.value).glob("*.vpkg"))
                if len(packages) != len(manifests):
                    raise ValueError(f"Expected {len(manifests)} {kind.value} packages, found {len(packages)}")
                for package in packages:
                    verification = sdk.verify_plugin(str(package))
                    if not verification["valid"] or not loader.load_plugin(str(package), kind):
                        raise ValueError(f"Invalid plugin package: {package.name}")

            results = loader.initialize_feature_plugins(managers, config.config_dir)
            for plugin_id, (success, error) in results.items():
                if not success or plugin_id not in loader.get_available_feature_plugins():
                    raise ValueError(f"Feature plugin {plugin_id} failed to initialize: {error}")
            print(f"Verified installed SDK, {len(loader.get_available_game_plugins())} game plugins "
                  f"and {len(results)} feature plugins")
        finally:
            loader.cleanup()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_dir", type=Path, help="Companion repository plugins_dev directory")
    check_plugin_delivery(parser.parse_args().source_dir.resolve())
