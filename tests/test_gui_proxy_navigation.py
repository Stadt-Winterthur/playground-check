"""Exercise the real Django middleware boundary, not just individual views."""
import os
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault('PLAYGROUND_SECURITY_KEY', 'test-security-key-at-least-32-characters-long')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'playground_check.django_project.settings')
import django
django.setup()
from django.test import Client
from playground_check.django_project import python_ui as ui
from playground_check import remaining_reads_repository as reads
from playground_check.upload_limits import UPLOAD_REQUEST_MAX_BYTES

USER = {'fid': None, 'uuid': '550e8400-e29b-41d4-a716-446655440000',
        'role': 'inspector', 'mailAddress': 'test@example.invalid'}
PREFIX = '/stadtgruen/spielplatzkontrolle'


class ProxyNavigationTests(unittest.TestCase):
    def test_no_fid_navigation_and_empty_inspections(self):
        with patch.object(ui, 'require_user', return_value=(USER, None)), patch.object(ui, 'connect'), \
             patch.object(reads, 'gui_playground_page', return_value=[]) as places, \
             patch.object(reads, 'gui_defect_page', return_value=[]) as defects, \
             patch.object(reads, 'inspection_type_rows', return_value=[]):
            client = Client()
            client.cookies[ui.settings.auth_cookie_name] = 'test-token'
            for path in ('/', '/profile/', '/assigned/', '/assigned/?mode=inspection',
                         '/assigned/?mode=inspection&inspectiontype=Hauptinspektion%20(HI)', '/defects/'):
                response = client.get(path, SCRIPT_NAME=PREFIX, HTTP_ACCEPT='text/html')
                self.assertEqual(response.status_code, 200)
                self.assertNotIn('X-UI-Original-Status', response)
                self.assertNotIn(b'Konto noch nicht synchronisiert', response.content)
            places.assert_called_once()
            defects.assert_called_once()
            response = client.get('/assigned/?mode=inspection')
            self.assertIn(b'keine Spielpl', response.content)

    def test_no_fid_gui_writes_denied_before_query(self):
        with patch.object(ui, 'require_user', return_value=(USER, None)), patch.object(ui, 'connect') as db:
            for path in ('/inspection/', '/defect/', '/defect/edit/'):
                response = Client().post(path, {'tid': '42', 'action': 'save'}, HTTP_ACCEPT='text/html')
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response['X-UI-Original-Status'], '403')
            db.assert_not_called()

    def test_readonly_defect_and_later_fid(self):
        from playground_check.defect_detail_reads import DefectDetailReads
        data = {'tid': 42, 'playdeviceFid': 3, 'responsibleUserFid': -1,
                'defectDescription': 'Test defect', 'assignmentStatus': '',
                'defectPicsTids': [17], 'defectPicsAfterFixingTids': [18]}
        with patch.object(ui, 'require_user', return_value=(USER, None)) as auth, \
             patch.object(DefectDetailReads, 'detail', return_value=({}, data, [])):
            client = Client()
            result = client.get('/defect/?tid=42')
            self.assertEqual(result.status_code, 200)
            self.assertIn(b'Test defect', result.content)
            self.assertIn(b'/Defect/Picture/17/', result.content)
            self.assertNotIn(b'name="action"', result.content)
            self.assertNotIn(b'<textarea', result.content)
            auth.return_value = ({**USER, 'fid': 42}, None)
            result = client.get('/defect/?tid=42')
            self.assertIn(b'value="save"', result.content)

    def test_no_fid_api_writes_denied_before_query(self):
        from playground_check import domain_support as service
        with patch.object(service, 'require_user', return_value=(USER, None)), \
             patch.object(service, 'current_user', return_value=USER) as current_user, \
             patch.object(service, 'connect') as db:
            client = Client()
            for method, path in [('post', '/Defect/'), ('put', '/Defect/'),
                                 ('put', '/Defect/Picture/42/'), ('delete', '/Defect/Picture/42/'),
                                 ('post', '/Defect/42/send-mail/'), ('post', '/Defect/42/accept/'),
                                 ('post', '/Defect/42/reject/'), ('post', '/Inspection/')]:
                response = getattr(client, method)(path, '{}', content_type='application/json')
                self.assertEqual(response.status_code, 403, path)
                self.assertNotIn('X-UI-Original-Status', response)
            current_user.assert_called_once()
            db.assert_not_called()

    def test_no_fid_defect_api_reads_and_device_permission(self):
        from playground_check import domain_support as service
        from playground_check.django_project.inspection_device_commands import _require_device_editor
        with patch.object(service, 'require_user', return_value=(USER, None)), \
             patch.object(service, 'connect'), \
             patch.object(service.inspection_defect_repository, 'defect_by_tid', return_value=None):
            response = Client().get('/Defect/?tid=42')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(_require_device_editor(None), (USER, None))

    def test_empty_assignments_are_not_a_permission_error(self):
        user = {**USER, 'fid': 42}
        with patch.object(ui, 'require_user', return_value=(user, None)), \
             patch.object(ui, 'connect', return_value=MagicMock()), \
             patch.object(reads, 'inspection_type_rows', return_value=[{'value': 'Hauptinspektion', 'short_value': 'HI'}]), \
             patch.object(reads, 'gui_playground_page', return_value=[]) as rows:
            response = Client().get('/assigned/', {'mode': 'inspection', 'inspectiontype': 'Hauptinspektion (HI)'})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('X-UI-Original-Status', response)
        self.assertIn('keine verfügbaren Spielplätze zugeordnet'.encode(), response.content)
        self.assertEqual(rows.call_args.args[1], user)

    def test_htmx_full_error_retargets_main_region(self):
        with patch.object(ui, 'require_user', return_value=(USER, None)), patch.object(ui, 'connect') as db:
            response = Client().get('/inspection/?append=1', HTTP_HX_REQUEST='true')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['HX-Retarget'], '#content')
        self.assertEqual(response['HX-Reselect'], '#content')
        self.assertEqual(response['HX-Reswap'], 'outerHTML')
        self.assertEqual(response['X-UI-Original-Status'], '403')
        db.assert_not_called()

    def test_expired_session_redirects_browser_and_htmx_to_prefixed_login(self):
        with patch.object(ui, 'require_user', return_value=(None, object())), patch.object(ui, 'connect') as db:
            client = Client()
            client.cookies[ui.settings.auth_cookie_name] = 'expired-test-token'
            normal = client.get('/assigned/', SCRIPT_NAME=PREFIX, HTTP_ACCEPT='text/html')
            fragment = client.get('/assigned/', SCRIPT_NAME=PREFIX, HTTP_HX_REQUEST='true')
            anonymous = Client().get('/assigned/', SCRIPT_NAME=PREFIX, HTTP_ACCEPT='text/html')
        self.assertEqual(normal.status_code, 302)
        self.assertEqual(normal['Location'], PREFIX + '/login/?session_expired=1')
        self.assertEqual(anonymous['Location'], PREFIX + '/login/')
        self.assertEqual(fragment.status_code, 200)
        self.assertEqual(fragment['HX-Redirect'], normal['Location'])
        self.assertEqual(fragment['X-UI-Original-Status'], '401')
        db.assert_not_called()

    def test_role_denial_remains_denied_in_app(self):
        with patch.object(ui, 'require_user', return_value=({**USER, 'fid': 42}, None)), patch.object(ui, 'connect') as db:
            response = Client().get('/admin/users/', HTTP_ACCEPT='text/html')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['X-UI-Original-Status'], '403')
        self.assertIn('Keine Berechtigung'.encode(), response.content)
        db.assert_not_called()

    def test_technical_errors_keep_layout_and_do_not_leak_details(self):
        with patch.object(ui, 'require_user', return_value=({**USER, 'fid': 42}, None)), \
             patch.object(ui, 'connect', side_effect=RuntimeError('private database detail')):
            with self.assertLogs(ui.LOGGER, level='ERROR'):
                response = Client().get('/defects/', HTTP_ACCEPT='text/html')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['X-UI-Original-Status'], '503')
        self.assertEqual(response['X-UI-Outcome'], 'error')
        self.assertIn(b'class="side-navigation"', response.content)
        self.assertNotIn(b'private database detail', response.content)

    def test_framework_errors_and_early_rejections_are_safe(self):
        client = Client()
        with patch.object(ui, 'require_user') as identity, patch.object(ui, 'connect') as db:
            for response, status in (
                (client.get('/not-a-route/', HTTP_ACCEPT='text/html'), 404),
                (client.get('/session/end/', HTTP_ACCEPT='text/html'), 405),
                (client.post('/profile/', HTTP_SEC_FETCH_SITE='cross-site', HTTP_ACCEPT='text/html'), 403),
                (client.post('/profile/', CONTENT_LENGTH=str(UPLOAD_REQUEST_MAX_BYTES + 1), HTTP_ACCEPT='text/html'), 413),
            ):
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response['X-UI-Original-Status'], str(status))
                self.assertIn(b'class="app-header"', response.content)
            identity.assert_not_called()
            db.assert_not_called()

    def test_api_and_static_errors_keep_http_semantics_even_with_html_accept(self):
        client = Client()
        for path, status in (('/Account/Login/', 406), ('/Account/unknown/', 404), ('/static/missing.png', 404)):
            response = client.get(path, HTTP_ACCEPT='text/html')
            self.assertEqual(response.status_code, status)
            self.assertNotIn('X-UI-Original-Status', response)

        response = client.get('/Account/Login/', HTTP_ACCEPT='application/json')
        self.assertEqual(response.status_code, 405)
        self.assertNotIn('X-UI-Original-Status', response)
