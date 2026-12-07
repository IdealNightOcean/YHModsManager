import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.config_manager import ConfigManager
from core.manager_backup import BackupChange, ManagerBackup


class BackupRecoveryTests(unittest.TestCase):
    def test_interrupted_restore_recovers_original_bytes_and_removes_new_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "config"
            config.mkdir()
            settings = config / ConfigManager.APP_SETTINGS_FILE
            original = b'{ "font_size": 15 }\n'
            settings.write_bytes(original)
            created = config / "user_config.json"
            journal = config / ConfigManager.BACKUP_RESTORE_JOURNAL
            backup = ManagerBackup(config, root / "games")
            write = backup._write

            def interrupt_after_second_write(path, data):
                write(path, data)
                if path == created:
                    raise KeyboardInterrupt

            changes = [
                BackupChange(f"config/{settings.name}", original, {"font_size": 16}, "replace"),
                BackupChange(f"config/{created.name}", None, {"tags": []}, "new"),
            ]
            with (patch.object(backup, "_write", side_effect=interrupt_after_second_write),
                  self.assertRaises(KeyboardInterrupt)):
                backup.restore(changes)
            self.assertTrue(journal.is_file())
            self.assertTrue(created.is_file())
            self.assertNotEqual(settings.read_bytes(), original)

            restarted = ManagerBackup(config, root / "games")
            restarted.recover_interrupted()
            restarted.recover_interrupted()
            self.assertEqual(settings.read_bytes(), original)
            self.assertFalse(created.exists())
            self.assertFalse(journal.exists())
