"""Regression tests for real DRF/GUI responses and mocked SMTP/DB boundaries."""
import os
import smtplib
import unittest
from email.message import EmailMessage
from unittest.mock import MagicMock, patch

from playground_check.mail_errors import MailFailure, classify_delivery_error, gui_mail_message
from playground_check.mail_service import deliver, MailConnectionError, MailConnectionTimeout

os.environ.setdefault("PLAYGROUND_SECURITY_KEY", "test-security-key-at-least-32-characters-long")


class SMTPFailureTests(unittest.TestCase):
    def setUp(self):
        self.message = EmailMessage()
        self.message["From"] = "sender@example.org"
        self.message["To"] = "recipient@example.org"

    def test_connect_errors_are_distinguished_from_uncertain_delivery(self):
        for error, expected in [(ConnectionRefusedError(), MailConnectionError),
                                (TimeoutError(), MailConnectionTimeout)]:
            with self.subTest(error=error), patch.dict(os.environ, {"SMTP_PORT": "25"}), \
                 patch("playground_check.mail_service.smtplib.SMTP", side_effect=error):
                with self.assertRaises(expected):
                    deliver(self.message, "recipient@example.org")

    def test_smtp_wrapped_timeout(self):
        try:
            try:
                raise TimeoutError("timed out")
            except TimeoutError:
                raise smtplib.SMTPServerDisconnected("connection lost")
        except smtplib.SMTPServerDisconnected as exc:
            self.assertIs(classify_delivery_error(exc), MailFailure.TIMEOUT)

    def test_quit_failure_after_acceptance_is_not_a_send_failure(self):
        with patch.dict(os.environ, {"SMTP_PORT": "25"}), \
             patch("playground_check.mail_service.smtplib.SMTP") as factory:
            smtp = factory.return_value
            smtp.send_message.return_value = {}
            smtp.quit.side_effect = smtplib.SMTPServerDisconnected("QUIT failed")
            with self.assertLogs("playground_check.mail_service", "WARNING"):
                deliver(self.message, "recipient@example.org")
            smtp.send_message.assert_called_once()
            smtp.close.assert_called_once()

    def test_unknown_response_body_never_reaches_gui(self):
        self.assertEqual(gui_mail_message(502, b"<script>secret</script>"),
                         MailFailure.UNKNOWN.message)
        self.assertEqual(gui_mail_message(503, MailFailure.ACCEPTED_NOT_RECORDED.message.encode()),
                         MailFailure.ACCEPTED_NOT_RECORDED.message)

    def test_partial_refusal_is_not_success(self):
        with patch.dict(os.environ, {"SMTP_PORT": "25"}), \
             patch("playground_check.mail_service.smtplib.SMTP") as factory:
            smtp = factory.return_value
            smtp.send_message.return_value = {"recipient@example.org": (550, b"unknown")}
            with self.assertRaises(smtplib.SMTPRecipientsRefused):
                deliver(self.message, "recipient@example.org")
            smtp.close.assert_called_once()


try:
    import django
    import rest_framework
except ImportError:
    django = None


@unittest.skipUnless(django, "Django/DRF not installed")
class InfomailFlowTests(unittest.TestCase):
    def setUp(self):
        from playground_check.django_project import wsgi  # noqa: F401
        from playground_check.django_project import defect_commands, defect_views, python_ui
        from django.test import RequestFactory
        self.native = defect_commands
        self.views = defect_views
        self.ui = python_ui
        self.rf = RequestFactory()
        self.user = {"fid": 17, "mailAddress": "staff@example.org", "uiLanguage": "de"}
        self.row = {"tid": 55, "playdevice_fid": 12, "responsible_user_fid": 9}
        self.recipient = {"fid": 9, "active": True, "name": "Recipient", "email": "to@example.org"}
        self.data = {"tid": 55, "playdeviceFid": 12, "defectDescription": "Broken",
                     "responsibleUserFid": 9, "assignmentStatus": "", "defectPicsTids": [],
                     "defectPicsAfterFixingTids": [], "priority": 1}
        self.addCleanup(patch.stopall)
        repo = self.native.service.mail_repository
        patch.object(self.native.service, "require_user", return_value=(self.user, None)).start()
        self.connect = patch.object(self.native.service, "connect", return_value=MagicMock()).start()
        self.defect = patch.object(repo, "defect", return_value=self.row).start()
        self.recipient_lookup = patch.object(repo, "recipient", return_value=self.recipient).start()
        patch.object(repo, "device", return_value={"fid": 12}).start()
        self.pictures = patch.object(repo, "pictures", return_value=[]).start()
        self.compose = patch.object(self.native, "compose_defect_mail", return_value="message").start()
        self.deliver = patch.object(self.native, "deliver").start()
        self.mark = patch.object(repo, "mark_sent", return_value=1).start()
        patch.object(self.native.service, "_defect_dict", return_value={"tid": 55}).start()

    def api(self):
        from playground_check.django_project.gui_error_policy import BrowserFormErrorMiddleware
        request = self.rf.post("/Defect/55/send-mail/", HTTP_ACCEPT="application/json")
        return BrowserFormErrorMiddleware(lambda req: self.views.defect_send_mail(req, tid=55))(request)

    def assert_failure(self, response, expected, status=None):
        self.assertEqual(response.status_code, status or expected.status)
        self.assertEqual(response.content.decode(), expected.message)
        self.assertNotIn("example.org", response.content.decode())
        self.assertFalse(response.has_header("X-UI-Original-Status"))

    def test_smtp_failures_keep_status_and_do_not_mark_sent(self):
        cases = [
            (smtplib.SMTPRecipientsRefused({"to@example.org": (554, b"5.7.1 Relay access denied")}), MailFailure.RELAY_DENIED),
            (smtplib.SMTPRecipientsRefused({"to@example.org": (550, b"unknown")}), MailFailure.RECIPIENT_REFUSED),
            (smtplib.SMTPDataError(552, b"message too large"), MailFailure.MESSAGE_TOO_LARGE),
            (smtplib.SMTPDataError(451, b"temporary failure"), MailFailure.REJECTED),
            (MailConnectionError("connection refused"), MailFailure.CONNECTION),
            (MailConnectionTimeout("connection timeout"), MailFailure.CONNECTION_TIMEOUT),
            (TimeoutError("timed out during DATA"), MailFailure.TIMEOUT),
            (smtplib.SMTPServerDisconnected("no reply"), MailFailure.UNCERTAIN),
        ]
        for exc, expected in cases:
            with self.subTest(expected=expected):
                self.deliver.side_effect = exc
                with self.assertLogs(self.native.__name__, "ERROR") as log:
                    self.assert_failure(self.api(), expected)
                self.assertIn("defect=55", "\n".join(log.output))
                self.mark.assert_not_called()

    def test_no_assignee_inactive_and_invalid_address_never_deliver(self):
        for fid, recipient, expected in [
                (None, None, MailFailure.NO_ASSIGNEE),
                (9, None, MailFailure.INACTIVE_ASSIGNEE),
                (9, {**self.recipient, "active": False}, MailFailure.INACTIVE_ASSIGNEE),
                (9, {**self.recipient, "email": "invalid"}, MailFailure.INVALID_ADDRESS)]:
            with self.subTest(expected=expected):
                self.defect.return_value = {**self.row, "responsible_user_fid": fid}
                self.recipient_lookup.return_value = recipient
                self.assert_failure(self.api(), expected)
        self.deliver.assert_not_called()
        self.mark.assert_not_called()

    def test_invalid_or_oversized_attachment_never_delivers(self):
        from playground_check.mail_service import MailAttachmentError
        self.pictures.return_value = [{"tid": 7, "picture": b"not-an-image"}]
        self.assert_failure(self.api(), MailFailure.INVALID_ATTACHMENT)
        self.pictures.return_value = []
        self.compose.side_effect = MailAttachmentError("too large")
        self.assert_failure(self.api(), MailFailure.LARGE_ATTACHMENT)
        self.deliver.assert_not_called()
        self.mark.assert_not_called()

    def test_post_acceptance_failure_does_not_suggest_retry(self):
        from psycopg import OperationalError
        self.mark.side_effect = OperationalError("database unavailable")
        self.assert_failure(self.api(), MailFailure.ACCEPTED_NOT_RECORDED, status=503)
        self.deliver.assert_called_once()
        self.mark.assert_called_once()

    def test_commit_failure_after_acceptance(self):
        from psycopg import OperationalError
        prepare, record = MagicMock(), MagicMock()
        record.__exit__.side_effect = OperationalError("commit failed")
        self.connect.side_effect = [prepare, record]
        self.assert_failure(self.api(), MailFailure.ACCEPTED_NOT_RECORDED, status=503)
        self.deliver.assert_called_once()
        self.mark.assert_called_once()

    def test_changed_assignment_after_acceptance(self):
        self.mark.return_value = 0
        self.assert_failure(self.api(), MailFailure.ASSIGNMENT_CHANGED)
        self.deliver.assert_called_once()

    def test_success(self):
        response = self.api()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b'{"tid":55}')
        self.mark.assert_called_once_with(self.connect.return_value.__enter__.return_value, 55, "Recipient", 9)

    def gui(self, *, unavailable=False):
        from playground_check.django_project.gui_error_policy import BrowserFormErrorMiddleware
        from playground_check.defect_detail_reads import DefectDetailReads
        request = self.rf.post("/defect/", {"tid": "55", "action": "mail"}, HTTP_ACCEPT="text/html")
        with patch.object(self.ui, "require_user", return_value=(self.user, None)), \
             patch.object(DefectDetailReads, "detail", return_value=(self.row, self.data, []),
                          side_effect=RuntimeError("unavailable") if unavailable else None):
            return BrowserFormErrorMiddleware(self.ui.defect_detail)(request)

    def test_gui_inline_relay_error_in_all_languages(self):
        from playground_check.django_project.localization import tr
        self.deliver.side_effect = smtplib.SMTPRecipientsRefused(
            {"to@example.org": (554, b"5.7.1 Relay access denied")})
        for lang in ("de", "fr", "it", "rm", "en"):
            with self.subTest(lang=lang):
                self.user["uiLanguage"] = lang
                response = self.gui()
                html = response.content.decode()
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["X-UI-Original-Status"], "502")
                self.assertEqual(response["X-UI-Outcome"], "error")
                self.assertIn('class="app-inline-error" role="alert"', html)
                self.assertNotIn('class="app-form-error" role="alert"', html)
                self.assertIn(tr(MailFailure.RELAY_DENIED.message, lang), html)
                self.assertLess(html.index('value="mail"'), html.index('class="app-inline-error"'))
                self.assertNotIn("Relay access denied", html)
                self.assertNotIn("to@example.org", html)
        self.mark.assert_not_called()

    def test_gui_success_keeps_post_redirect_get(self):
        response = self.gui()
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].endswith("/defect/?tid=55&saved=mail"))

    def test_gui_preserves_post_acceptance_warning_when_detail_read_fails(self):
        self.mark.side_effect = RuntimeError("write failed")
        response = self.gui(unavailable=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["X-UI-Original-Status"], "500")
        self.assertContainsMessage(response, MailFailure.ACCEPTED_NOT_RECORDED.message)
        self.assertNotIn(b'value="mail"', response.content)

    def assertContainsMessage(self, response, message):
        self.assertIn(message, response.content.decode())

    def test_catalogs_cover_every_failure(self):
        from playground_check.django_project.localization import catalogs
        for lang in ("fr", "it", "rm", "en"):
            catalog = catalogs()[lang]
            for failure in MailFailure:
                with self.subTest(lang=lang, failure=failure):
                    self.assertIn(failure.message, catalog)
                    self.assertNotEqual(failure.message, catalog[failure.message])
