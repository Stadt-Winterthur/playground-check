"""Regression coverage for the task-oriented defect detail (no live services)."""
import os
from datetime import date, datetime, timezone
from html import unescape
import re
import unittest
from html.parser import HTMLParser
from unittest.mock import MagicMock, patch

os.environ.setdefault("PLAYGROUND_SECURITY_KEY", "test-security-key-at-least-32-characters-long")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "playground_check.django_project.settings")
import django
django.setup()
from django.test import RequestFactory
from playground_check.django_project import python_ui as ui
from playground_check.django_project.localization import tr, catalogs
from playground_check.django_project.defect_forms import defect_detail_presentation
from playground_check.defect_detail_reads import DefectDetailReads
from playground_check import inspection_defect_repository as repo, domain_support, user_repository


class Forms(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.form = None
        self.fields = {}
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form":
            assert self.form is None, "Nested form"
            self.form = attrs.get("id", "independent")
        if tag in ("input", "textarea", "select", "button") and attrs.get("name"):
            self.fields.setdefault((attrs.get("name"), attrs.get("value")), []).append(
                (attrs.get("form", self.form), attrs))

    def handle_endtag(self, tag):
        if tag == "form":
            self.form = None


class DefectDetailUXTests(unittest.TestCase):
    def setUp(self):
        self.rf = RequestFactory()
        self.row = {"tid": 321, "record_version": "7", "playdevice_fid": 42, "responsible_user_fid": 17}
        self.data = {"tid": 321, "playdeviceFid": 42, "defectDescription": "Schraube locker <test>",
                     "priority": 2, "defectsResponsibleBodyId": 1, "responsibleUserFid": 17,
                     "assignmentStatus": "zugewiesen", "done": False,
                     "defectPicsTids": [1], "defectPicsAfterFixingTids": [],
                     "device_context": {"device_fid": 42, "playground_name": "Park & Garten", "device_type": "Klettergerät"}}
        self.users = [{"fid": 17, "first_name": "Anna", "last_name": "Muster"}]

    def render(self, lang="de", readonly=False, post=None, fid=17):
        user = {"fid": None if readonly else fid, "role": "inspector", "uiLanguage": lang}
        request = (self.rf.post("/defect/", post, SCRIPT_NAME="/test-app") if post else
                   self.rf.get("/defect/", {"tid": 321}, SCRIPT_NAME="/test-app"))
        with patch.object(ui, "require_user", return_value=(user, None)), \
             patch.object(DefectDetailReads, "detail", return_value=(self.row, self.data, self.users)), \
             patch.object(DefectDetailReads, "find", return_value=self.row):
            return ui.defect_detail(request)

    def test_read_context_does_not_remove_orphan_defects(self):
        db = MagicMock()
        db.__enter__.return_value = db
        for location in (None, self.data["device_context"]):
            with self.subTest(location=location), patch.object(repo, "defect_by_tid", return_value=self.row), \
                 patch.object(repo, "defect_device_context", return_value=location) as lookup, \
                 patch.object(domain_support, "_defect_dict", return_value={"tid": 321}), \
                 patch.object(user_repository, "assignable_users", return_value=self.users):
                row, data, users = DefectDetailReads(lambda: db).detail(321)
                self.assertEqual(data["device_context"], location or {})
                self.assertEqual(row, self.row)
                lookup.assert_called_once_with(db, 42)
        repo.defect_device_context(db, 42)
        sql, params = db.execute.call_args.args
        self.assertIn("LEFT JOIN", sql)
        self.assertEqual(params, (42,))

    def test_all_languages_and_independent_form_ownership(self):
        template = (ui.TEMPLATE_ROOT / "defect_detail.html").read_text()
        labels = set(re.findall(r'{% tr "([^"]+)"', template))
        for lang in ("de", "fr", "it", "rm", "en"):
            with self.subTest(lang=lang):
                if lang != "de":
                    self.assertTrue(labels <= catalogs()[lang].keys(), labels - catalogs()[lang].keys())
                response = self.render(lang)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode()
                self.assertIn(f'<html lang="{lang}">', html)
                self.assertIn("Schraube locker &lt;test&gt;", html)
                self.assertIn("/test-app/detail/?name=Park%20%26%20Garten#device-42", html)
                self.assertIn(tr("Mangel offen", lang), html)
                self.assertIn(tr("Verlauf", lang), html)
                self.assertIn(tr("Metadaten", lang), html)
                self.assertIn(tr("Nächster Schritt", lang), html)
                self.assertIn(tr("Auftrag beantworten", lang), html)
                self.assertIn(tr("Zuständige Person informieren", lang), html)
                self.assertIn(tr("Mängeldaten gespeichert.", lang), unescape(html))
                self.assertEqual(html.count('class="privacy-hint"'), 1)
                fields = Forms(html).fields
                for name in ("description", "priority", "body_id", "person_id", "done", "defect_comment"):
                    self.assertEqual([owner for (n, _), entries in fields.items() if n == name
                                      for owner, _ in entries], ["defect-edit"])
                self.assertEqual(fields[("action", "save")][0][0], "defect-edit")
                for action in ("mail", "accept", "reject", "photo_before", "photo_after", "replace_before", "delete_before"):
                    self.assertEqual(fields[("action", action)][0][0], "independent")
                self.assertIn("disabled", fields[("action", "photo_after")][0][1])

    def test_readonly_has_no_write_controls_and_unknown_device_is_not_linked(self):
        self.data["device_context"] = {}
        html = self.render(readonly=True).content.decode()
        self.assertIn("Spielplatz unbekannt", html)
        self.assertIn("Spielgerät unbekannt", html)
        self.assertNotIn('data-defect-edit', html)
        self.assertNotIn('data-defect-independent', html)
        self.assertNotIn('data-next-step-saved', html)
        self.assertNotIn('#device-42', html)
        self.assertIn("/test-app/Defect/Picture/1/", html)

    def test_validation_error_keeps_edits_but_not_as_saved_status(self):
        response = self.render(post={"tid": 321, "action": "save", "description": "Ungespeichert",
                                     "priority": 2, "body_id": -1, "person_id": -1, "done": "on"})
        self.assertEqual(response.status_code, 400)
        html = response.content.decode()
        self.assertIn("Ungespeichert", html)
        self.assertIn("Mangel offen", html)
        self.assertIn('data-form-error="true"', html)
        forms = Forms(html).fields
        self.assertIn("disabled", forms[("action", "photo_after")][0][1])
        self.assertNotIn("disabled", forms[("action", "mail")][0][1])

    def test_saved_completion_allows_after_photos(self):
        self.data["done"] = True
        html = self.render().content.decode()
        self.assertNotIn("disabled", Forms(html).fields[("action", "photo_after")][0][1])


    def test_next_step_is_based_only_on_saved_assignment_and_permission(self):
        cases = [
            (-1, "", False, 17, "Zuständigkeit prüfen"),
            (17, "zugewiesen", False, 17, "Auftrag beantworten"),
            (17, "zugewiesen", False, 18, "Auftragsantwort prüfen"),
            (17, "abgelehnt", False, 17, "Zuständigkeit prüfen"),
            (17, "angenommen", False, 17, "Bearbeitungsstand prüfen"),
            (17, "legacy", False, 17, "Auftragsstatus prüfen"),
            (-1, "", True, 17, "Mangel erledigt"),
        ]
        for responsible, status, done, viewer, label in cases:
            self.data.update(responsibleUserFid=responsible, assignmentStatus=status, done=done)
            for priority in (1, 2, 3):
                self.data["priority"] = priority
                for lang in ("de", "fr", "it", "rm", "en"):
                    with self.subTest(status=status, priority=priority, lang=lang, viewer=viewer):
                        can_respond = responsible == viewer and status != "angenommen"
                        info = defect_detail_presentation(self.data, can_respond)["next_step"]
                        self.assertEqual(info["label"], label)
                        if lang != "de":
                            self.assertIn(info["label"], catalogs()[lang])
                            self.assertIn(info["detail"], catalogs()[lang])
                        html = unescape(self.render(lang, fid=viewer).content.decode())
                        self.assertIn(tr(info["label"], lang), html)
                        self.assertIn(tr(info["detail"], lang), html)
                        self.assertNotIn("Mangel beurteilen", html)

    def test_timeline_only_documents_known_events_newest_first(self):
        self.data.update(
            dateCreation=date(2023, 1, 24), createdByName="Eva <Test>",
            assignmentStatus="angenommen", dateAssignmentCreated=datetime(2026, 9, 23, 9, 14),
            dateAssignmentAccepted=datetime(2026, 9, 23, 7, 23, tzinfo=timezone.utc),
            dateAssignmentRejected=datetime(2026, 8, 5),  # not the current decision
            infoMailSentAt=datetime(2026, 9, 23, 9, 30), infoMailRecipientName="Anna Muster",
            done=False, dateDone=datetime(2026, 9, 24),  # not currently resolved
            assignmentHistory=[
                {"changedAt": datetime(2026, 9, 22, 8), "previousUserFid": -1,
                 "newUserFid": 18, "newUserName": "Peter"},
                {"changedAt": datetime(2026, 9, 23, 9, 14, 1), "previousUserFid": 18,
                 "newUserFid": 17, "newUserName": "Anna Muster", "changedByName": "Eva <Test>"},
                {"changedAt": None, "previousUserFid": 99, "newUserFid": -1},
            ],
        )
        events = defect_detail_presentation(self.data)["defect_events"]
        self.assertEqual([e["kind"] for e in events], ["mail", "accepted", "assignment", "assignment", "created", "assignment"])
        self.assertEqual(events[1]["when"], datetime(2026, 9, 23, 9, 23))
        self.assertFalse(events[4]["has_time"])
        self.assertEqual(events[-1]["previous"], "FID 99")
        for lang in ("de", "fr", "it", "rm", "en"):
            html = self.render(lang).content.decode()
            self.assertEqual(re.findall(r'data-event-kind="([^"]+)"', html), [e["kind"] for e in events])
            for event in events:
                if lang != "de":
                    self.assertIn(event["label"], catalogs()[lang])
                self.assertIn(tr(event["label"], lang), unescape(html))
            self.assertIn("Eva &lt;Test&gt;", html)
            self.assertIn("24.01.2023", html)
            self.assertNotIn("24.01.2023 00:00", html)
            self.assertIn('class="defect-history-meta"', html)
        self.data.update(done=True, dateDone=date(2026, 9, 24), doneByName="Anna Muster")
        self.assertEqual(defect_detail_presentation(self.data)["defect_events"][0]["kind"], "done")

    def test_timeline_current_assignment_fallback_and_empty_history(self):
        self.assertEqual(defect_detail_presentation(self.data)["defect_events"], [])
        self.data.update(dateAssignmentCreated=datetime(2026, 9, 23), assignmentStatus="abgelehnt",
                         dateAssignmentRejected=datetime(2026, 9, 24))
        self.assertEqual([e["kind"] for e in defect_detail_presentation(self.data)["defect_events"]],
                         ["rejected", "assigned"])

    def test_saved_assignment_distinguished_on_failed_save(self):
        html = self.render().content.decode()
        self.assertRegex(html, r'data-saved-assignee\s+hidden')
        self.assertIn('data-saved-person="17"', html)
        self.assertIn('data-saved-body="1"', html)
        response = self.render(post={"tid": 321, "action": "save", "description": "Ungespeichert",
                                     "priority": 2, "body_id": -1, "person_id": -1, "done": "on"})
        html = response.content.decode()
        self.assertEqual(response.status_code, 400)
        self.assertNotRegex(html, r'data-saved-assignee\s+hidden')
        self.assertIn("Gespeicherte Zuweisung:", html)
        self.assertIn("Auftrag beantworten", html)
        self.assertIn('data-saved-person="17"', html)
