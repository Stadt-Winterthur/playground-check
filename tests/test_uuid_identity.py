"""UUID identity regression checks without an external database."""
import os
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

os.environ.setdefault('PLAYGROUND_SECURITY_KEY', 'test-security-key-at-least-32-characters-long')
from playground_check import account_identity, auth, session_repository
from playground_check.config import settings
from playground_check.http import Request


class UUIDIdentityTest(unittest.TestCase):
    def test_session_creation_and_revalidation_without_fid(self):
        account_uuid = uuid4()
        row = {'fid': None, 'uuid': account_uuid, 'email': 'test@example.invalid',
               'active': True, 'role': 'inspector'}
        user = account_identity._user_dict(row)
        token = auth.issue_token(user)
        claims = auth.decode_token(token)
        self.assertEqual(claims['sub'], str(account_uuid))
        db = MagicMock()
        session_repository.create_session(db, token, user['uuid'])
        statement, params = db.execute.call_args.args
        self.assertIn('uuid_kontrolleur', statement)
        self.assertEqual(params[1], account_uuid)
        db.__enter__.return_value = db
        with patch.object(account_identity.user_repository, 'user_by_uuid', return_value=row), \
             patch.object(session_repository, 'is_active', return_value=True):
            request = Request({'HTTP_AUTHORIZATION': 'Bearer ' + token})
            self.assertIsNone(account_identity.current_user(request, connect_db=lambda: db, config=settings)['fid'])
            row['fid'] = 123
            self.assertEqual(account_identity.current_user(request, connect_db=lambda: db, config=settings)['fid'], 123)

    def test_wrong_uuid_cannot_create_session(self):
        token = auth.issue_token({'uuid': str(uuid4()), 'mailAddress': 'test@example.invalid',
                                  'firstName': 'Test', 'lastName': 'User', 'role': 'inspector'})
        db = MagicMock()
        with self.assertRaises(ValueError):
            session_repository.create_session(db, token, str(uuid4()))
        db.execute.assert_not_called()

    def test_old_token_without_uuid_cannot_authenticate(self):
        token = auth.issue_token({'mailAddress': 'test@example.invalid', 'firstName': 'Test',
                                  'lastName': 'User', 'role': 'inspector'})
        connect = MagicMock()
        self.assertIsNone(account_identity.current_user(Request({'HTTP_AUTHORIZATION': 'Bearer ' + token}),
                         connect_db=connect, config=settings))
        connect.assert_not_called()
