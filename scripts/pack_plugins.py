"""Pack plugins from the main repository."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from yh_mods_manager_sdk.plugin_cli import main


if __name__ == "__main__":
    raise SystemExit(main(ROOT / "plugins_dev", ROOT / "plugins"))
