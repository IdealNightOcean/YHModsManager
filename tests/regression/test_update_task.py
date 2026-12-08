import io
import json
import threading
import unittest
from unittest.mock import Mock, mock_open, patch

from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton

from services.update_service import UpdateInfo, UpdateService
from ui.dialogs.about_dialog import AboutDialog
from ui.dialogs.update_dialog import ChangelogDialog, UpdateCheckDialog
from ui.i18n import tr
from utils.app_info import get_app_info
from yh_mods_manager_sdk import Platform


class UpdateTaskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_source_and_packaged_builds_use_the_same_main_manifest(self):
        manifest = {
            "channel": "stable", "latest_version": "2.0.1",
            "changelog": [{"version": "2.0.1", "date": "2026-12-07", "changes": ["Published"]}],
            "platforms": {"windows": {
                "download_url": "https://example.com/update.zip", "file_name": "update.zip",
                "sha256": "a" * 64, "file_size": 12,
            }},
        }
        builds = (
            (None, "2.0.0"),
            ("YHModsManager-dev.exe", "2.0.0.1"),
            ("YHModsManager-preview.exe", "2.0.1-rc.1"),
            ("YHModsManager.exe", "2.0.0"),
        )
        for executable, current in builds:
            service = UpdateService(app_info=dict(get_app_info(), current_version=current))
            with (self.subTest(executable=executable),
                  patch.object(service, "_get_current_exe_path", return_value=executable),
                  patch.object(Platform, "current", return_value=Platform.WINDOWS),
                  patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(manifest).encode())) as open_url):
                available, info = service.check_for_updates(raise_on_error=True)
                self.assertTrue(available)
                self.assertEqual(info.version, "2.0.1")
                self.assertEqual(info.requires_manual_installation, executable is None)
                self.assertEqual(service.get_changelog_entries()[0].version, "2.0.1")
                open_url.assert_called_once()
                request = open_url.call_args.args[0]
                self.assertEqual(request.full_url,
                                 "https://raw.githubusercontent.com/IdealNightOcean/YHModsManager/main/version.json")

    def test_update_check_uses_the_pages_mirror_when_raw_github_fails(self):
        app_info = dict(get_app_info(), current_version="2.0.0")
        manifest = {
            "channel": "stable", "latest_version": "v2.1.0",
            "platforms": {"windows": {
                "download_url": "https://example.com/update.zip", "file_name": "update.zip",
                "sha256": "a" * 64, "file_size": 12,
            }},
        }
        service = UpdateService(app_info=app_info)
        with (patch.object(Platform, "current", return_value=Platform.WINDOWS),
              patch("urllib.request.urlopen", side_effect=[OSError("raw unavailable"),
                                                           io.BytesIO(json.dumps(manifest).encode())]) as open_url):
            available, info = service.check_for_updates(raise_on_error=True)
        self.assertTrue(available)
        self.assertEqual(info.version, "2.1.0")
        self.assertEqual([call.args[0].full_url for call in open_url.call_args_list],
                         [app_info["version_check_url"], app_info["version_check_fallback_url"]])

    def test_offline_changelog_displays_bundled_entries_without_faking_an_update(self):
        service = UpdateService()
        manifest = '{"changelog": [{"version": "2.1.0", "date": "2026-12-07", "changes": ["Published"]}]}'
        with (patch("ui.dialogs.update_dialog.get_update_service", return_value=service),
              patch("services.update_service.open", mock_open(read_data=manifest)),
              patch("urllib.request.urlopen", side_effect=OSError("offline")) as open_url):
            dialog = ChangelogDialog()
            self.addCleanup(dialog.close)
            self.assertIn("v2.1.0", [label.text() for label in dialog.findChildren(QLabel)])
            open_url.assert_not_called()
            with self.assertRaisesRegex(OSError, "offline"):
                service.check_for_updates(force=True, raise_on_error=True)
            self.assertEqual(open_url.call_count, 2)

    def test_release_candidate_uses_its_base_version_to_compare_stable_releases(self):
        self.assertGreater(UpdateService._compare_versions("2.0.0", "2.0.0-rc.1"), 0)
        self.assertLess(UpdateService._compare_versions("2.0.0", "2.1.0-rc.1"), 0)
        self.assertGreater(UpdateService._compare_versions("2.0.0-rc.10", "2.0.0-rc.2"), 0)

    def test_about_keeps_update_actions_available_in_source_runs(self):
        service = UpdateService()
        with patch("ui.dialogs.about_dialog.get_update_service", return_value=service):
            dialog = AboutDialog()
            self.addCleanup(dialog.close)
            actions = [button.text() for button in dialog.findChildren(QPushButton)]
            self.assertIn(tr("about_check_update"), actions)
            self.assertIn(tr("about_changelog"), actions)

    def test_source_update_links_to_release_without_running_the_installer(self):
        info = UpdateInfo("2.1.0", "", "", "https://example.com/update.zip", 0, "update.zip",
                          release_url="https://example.com/releases", manual_install_only=True)
        dialog = UpdateCheckDialog(update_info=info)
        self.addCleanup(dialog.close)
        self.assertEqual(dialog._cancel_btn.text(), tr("update_release_page"))
        with patch("urllib.request.urlopen") as open_url:
            dialog._start_download()
            self.assertIsNone(dialog._worker)
            self.assertIsNone(UpdateService.download_update(info))
            open_url.assert_not_called()

    def finish_dialog(self, dialog, release):
        release.set()
        if dialog._worker is not None:
            dialog._worker.wait(5000)
        self.app.processEvents()
        dialog.close()

    def test_cancel_during_download_discards_the_late_result(self):
        started, release = threading.Event(), threading.Event()
        cancellation_checks = []

        def download(*_, cancelled):
            started.set()
            release.wait(5)
            cancellation_checks.append(cancelled())
            return "update.zip"

        info = UpdateInfo("2.0", "", "", "", 0, "update.zip")
        service = Mock()
        service.download_update.side_effect = download
        with patch("ui.dialogs.update_dialog.get_update_service", return_value=service):
            dialog = UpdateCheckDialog(update_info=info)
            self.addCleanup(self.finish_dialog, dialog, release)
            dialog._action_btn.click()
            self.assertTrue(started.wait(5))
            self.assertTrue(dialog._cancel_btn.isEnabled())
            rejected = QSignalSpy(dialog.rejected)
            dialog._cancel_btn.click()
            self.assertEqual(len(rejected), 0)
            release.set()
            self.assertTrue(rejected.wait(5000))
            self.assertEqual(cancellation_checks, [True])
            self.assertIsNone(dialog._download_path)
            self.assertIsNone(dialog._worker)

    def test_accept_during_check_keeps_its_result_after_the_worker_finishes(self):
        started, release = threading.Event(), threading.Event()

        def check(*, force, raise_on_error):
            self.assertTrue(force)
            self.assertTrue(raise_on_error)
            started.set()
            release.wait(5)
            return False, None

        service = Mock()
        service.check_for_updates.side_effect = check
        with patch("ui.dialogs.update_dialog.get_update_service", return_value=service):
            dialog = UpdateCheckDialog()
            self.addCleanup(self.finish_dialog, dialog, release)
            self.assertTrue(started.wait(5))
            accepted = QSignalSpy(dialog.accepted)
            rejected = QSignalSpy(dialog.rejected)
            dialog.accept()
            self.assertEqual(len(accepted), 0)
            release.set()
            self.assertTrue(accepted.wait(5000))
            self.assertEqual(len(rejected), 0)
            self.assertIsNone(dialog._worker)
