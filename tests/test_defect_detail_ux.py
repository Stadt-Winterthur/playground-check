"""Regression coverage for the task-oriented defect detail (no live services)."""
import os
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

    def render(self, lang="de", readonly=False, post=None):
        user = {"fid": None if readonly else 17, "role": "inspector", "uiLanguage": lang}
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
                self.assertIn(tr("Verlauf und Metadaten", lang), html)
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
