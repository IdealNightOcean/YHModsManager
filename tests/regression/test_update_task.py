import threading
import unittest
from unittest.mock import Mock, patch

from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QApplication, QPushButton

from services.update_service import UpdateInfo, UpdateService
from ui.dialogs.about_dialog import AboutDialog
from ui.dialogs.update_dialog import UpdateCheckDialog
from ui.i18n import tr
from utils.app_info import get_app_info


class UpdateTaskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_preview_build_omits_update_actions_and_never_uses_a_feed(self):
        app_info = dict(get_app_info(), update_channel="preview", current_version="2.0.0-rc.1")
        service = UpdateService(app_info=app_info)
        with patch("ui.dialogs.about_dialog.get_update_service", return_value=service):
            dialog = AboutDialog()
            self.addCleanup(dialog.close)
            actions = [button.text() for button in dialog.findChildren(QPushButton)]
            self.assertNotIn(tr("about_check_update"), actions)
            self.assertNotIn(tr("about_changelog"), actions)

        with patch("services.update_service._open_update_url") as open_url:
            self.assertEqual(service.check_for_updates(force=True, raise_on_error=True), (False, None))
            self.assertEqual(service.get_changelog_entries(), [])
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

        def check(**_):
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
