import json
import os
import shutil
import tempfile
from datetime import timedelta
from unittest import mock

from django.conf import settings
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import PlatformSettings, User
from apps.coursework.models import Assignment, Course, Exam
from apps.study.models import StudySession

# The smallest possible valid GIF (1x1, transparent) — enough for Pillow/
# ImageField to accept it as a real image without shipping a binary fixture.
SMALL_GIF = (
    b'\x47\x49\x46\x38\x39\x61\x01\x00\x01\x00\x00\x00\x00\x21\xf9\x04'
    b'\x01\x0a\x00\x01\x00\x2c\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02'
    b'\x02\x4c\x01\x00\x3b'
)


class ApiTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='student@nyu.edu', email='student@nyu.edu', password='testpass123',
        )

    def json_post(self, url, body):
        return self.client.post(url, json.dumps(body), content_type='application/json')

    def json_put(self, url, body):
        return self.client.put(url, json.dumps(body), content_type='application/json')

    def json_patch(self, url, body):
        return self.client.patch(url, json.dumps(body), content_type='application/json')


class SessionApiTests(ApiTestCase):
    def test_session_sets_csrf_cookie_and_reports_auth_state(self):
        response = self.client.get(reverse('api:session'))
        self.assertFalse(response.json()['authenticated'])
        self.assertIn('csrftoken', response.cookies)
        self.client.force_login(self.user)
        response = self.client.get(reverse('api:session'))
        self.assertTrue(response.json()['authenticated'])
        self.assertEqual(response.json()['user']['email'], 'student@nyu.edu')

    def test_login_signup_and_logout(self):
        response = self.json_post(reverse('api:login'), {
            'email': 'STUDENT@nyu.edu', 'password': 'testpass123',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['user']['email'], 'student@nyu.edu')
        self.assertEqual(self.json_post(reverse('api:logout'), {}).status_code, 200)
        response = self.json_post(reverse('api:signup'), {
            'email': 'new@nyu.edu', 'password': 'strongpass456', 'password_confirm': 'strongpass456',
        })
        self.assertEqual(response.status_code, 201)
        self.assertTrue(User.objects.filter(email='new@nyu.edu').exists())

    def test_signup_returns_validation_errors_without_creating_user(self):
        response = self.json_post(reverse('api:signup'), {
            'email': 'not-an-email',
            'password': '12345678',
            'password_confirm': 'different',
        })

        self.assertEqual(response.status_code, 400)
        self.assertIn('email', response.json()['errors'])
        self.assertIn('password2', response.json()['errors'])
        self.assertEqual(User.objects.count(), 1)

    def test_signup_rejects_non_nyu_email(self):
        response = self.json_post(reverse('api:signup'), {
            'email': 'student@gmail.com', 'password': 'strongpass456', 'password_confirm': 'strongpass456',
        })

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()['errors']['email'],
            ['Please sign up with your NYU email address (@nyu.edu).'],
        )
        self.assertFalse(User.objects.filter(email='student@gmail.com').exists())

    def test_signup_accepts_nyu_school_subdomain_email(self):
        response = self.json_post(reverse('api:signup'), {
            'email': 'new@stern.nyu.edu', 'password': 'strongpass456', 'password_confirm': 'strongpass456',
        })

        self.assertEqual(response.status_code, 201)
        self.assertTrue(User.objects.filter(email='new@stern.nyu.edu').exists())


class PasswordResetApiTests(ApiTestCase):
    def _reset_link(self):
        self.json_post(reverse('api:password_reset_request'), {'email': self.user.email})
        body = mail.outbox[-1].body
        path = body.split('/app/reset-password/')[1].split('\n')[0].strip()
        uid, token = path.split('/')
        return uid, token

    def test_request_sends_email_with_a_working_link_for_an_existing_account(self):
        response = self.json_post(reverse('api:password_reset_request'), {'email': 'STUDENT@nyu.edu'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(self.user.email, mail.outbox[0].to)
        self.assertIn('/app/reset-password/', mail.outbox[0].body)

    def test_request_does_not_reveal_whether_an_account_exists(self):
        response = self.json_post(reverse('api:password_reset_request'), {'email': 'nobody@nyu.edu'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'ok': True})
        self.assertEqual(len(mail.outbox), 0)

    def test_confirm_changes_the_password(self):
        uid, token = self._reset_link()

        response = self.json_post(reverse('api:password_reset_confirm'), {
            'uid': uid, 'token': token, 'password': 'brand-new-pass-456', 'password_confirm': 'brand-new-pass-456',
        })

        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('brand-new-pass-456'))

    def test_confirm_rejects_a_bad_token(self):
        uid, _ = self._reset_link()

        response = self.json_post(reverse('api:password_reset_confirm'), {
            'uid': uid, 'token': 'not-a-real-token', 'password': 'brand-new-pass-456', 'password_confirm': 'brand-new-pass-456',
        })

        self.assertEqual(response.status_code, 400)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('testpass123'))

    @override_settings(PASSWORD_RESET_TIMEOUT=-1)
    def test_confirm_rejects_an_expired_token(self):
        uid, token = self._reset_link()

        response = self.json_post(reverse('api:password_reset_confirm'), {
            'uid': uid, 'token': token, 'password': 'brand-new-pass-456', 'password_confirm': 'brand-new-pass-456',
        })

        self.assertEqual(response.status_code, 400)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('testpass123'))

    def test_can_log_in_with_the_new_password_after_reset(self):
        uid, token = self._reset_link()
        self.json_post(reverse('api:password_reset_confirm'), {
            'uid': uid, 'token': token, 'password': 'brand-new-pass-456', 'password_confirm': 'brand-new-pass-456',
        })

        response = self.json_post(reverse('api:login'), {
            'email': self.user.email, 'password': 'brand-new-pass-456',
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['user']['email'], self.user.email)

    def test_a_broken_mail_server_does_not_fail_the_request(self):
        with mock.patch('apps.api.views.send_mail', side_effect=OSError('smtp unreachable')):
            response = self.json_post(reverse('api:password_reset_request'), {'email': self.user.email})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'ok': True})

    def test_confirm_rejects_an_unknown_account(self):
        response = self.json_post(reverse('api:password_reset_confirm'), {
            'uid': 'not-a-real-uid', 'token': 'not-a-real-token', 'password': 'brand-new-pass-456', 'password_confirm': 'brand-new-pass-456',
        })

        self.assertEqual(response.status_code, 400)

    def test_confirm_rejects_mismatched_passwords(self):
        uid, token = self._reset_link()

        response = self.json_post(reverse('api:password_reset_confirm'), {
            'uid': uid, 'token': token, 'password': 'brand-new-pass-456', 'password_confirm': 'does-not-match',
        })

        self.assertEqual(response.status_code, 400)
        self.assertIn('password_confirm', response.json()['errors'])

    def test_confirm_enforces_password_validators(self):
        uid, token = self._reset_link()

        response = self.json_post(reverse('api:password_reset_confirm'), {
            'uid': uid, 'token': token, 'password': '12345678', 'password_confirm': '12345678',
        })

        self.assertEqual(response.status_code, 400)
        self.assertIn('password', response.json()['errors'])

    def test_a_used_token_cannot_be_reused(self):
        uid, token = self._reset_link()
        self.json_post(reverse('api:password_reset_confirm'), {
            'uid': uid, 'token': token, 'password': 'brand-new-pass-456', 'password_confirm': 'brand-new-pass-456',
        })

        response = self.json_post(reverse('api:password_reset_confirm'), {
            'uid': uid, 'token': token, 'password': 'another-pass-789', 'password_confirm': 'another-pass-789',
        })

        self.assertEqual(response.status_code, 400)


class ProfileApiTests(ApiTestCase):
    def test_requires_authentication(self):
        self.assertEqual(self.client.get(reverse('api:profile')).status_code, 401)
        self.assertEqual(self.json_put(reverse('api:profile'), {'first_name': 'Jane', 'last_name': 'Doe'}).status_code, 401)

    def test_get_returns_the_current_users_name_and_email(self):
        self.user.first_name = 'Jane'
        self.user.last_name = 'Doe'
        self.user.save()
        self.client.force_login(self.user)

        response = self.client.get(reverse('api:profile'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['user'], {
            'id': self.user.pk, 'email': 'student@nyu.edu', 'first_name': 'Jane', 'last_name': 'Doe',
            'profile_picture': None, 'bio': '',
            'show_email': True, 'show_bio': True, 'show_profile_picture': True, 'show_event_attendance': True,
        })

    def test_put_updates_the_name(self):
        self.client.force_login(self.user)

        response = self.json_put(reverse('api:profile'), {'first_name': 'Jane', 'last_name': 'Doe'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['user']['first_name'], 'Jane')
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, 'Jane')
        self.assertEqual(self.user.last_name, 'Doe')

    def test_put_rejects_a_blank_name(self):
        self.client.force_login(self.user)

        response = self.json_put(reverse('api:profile'), {'first_name': '', 'last_name': 'Doe'})

        self.assertEqual(response.status_code, 400)
        self.assertIn('first_name', response.json()['errors'])
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, '')

    def test_put_does_not_change_the_email(self):
        self.client.force_login(self.user)

        self.json_put(reverse('api:profile'), {
            'first_name': 'Jane', 'last_name': 'Doe', 'email': 'someoneelse@nyu.edu',
        })

        self.user.refresh_from_db()
        self.assertEqual(self.user.email, 'student@nyu.edu')

    def test_put_saves_edits_and_clears_the_bio(self):
        self.client.force_login(self.user)
        url = reverse('api:profile')

        response = self.json_put(url, {'first_name': 'Jane', 'last_name': 'Doe', 'bio': '  CS junior, into ML.  '})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['user']['bio'], 'CS junior, into ML.')

        self.json_put(url, {'first_name': 'Jane', 'last_name': 'Doe', 'bio': 'Senior now.'})
        self.user.refresh_from_db()
        self.assertEqual(self.user.bio, 'Senior now.')

        self.json_put(url, {'first_name': 'Jane', 'last_name': 'Doe', 'bio': ''})
        self.user.refresh_from_db()
        self.assertEqual(self.user.bio, '')

    def test_put_rejects_a_bio_over_300_characters(self):
        self.user.bio = 'Original bio.'
        self.user.save()
        self.client.force_login(self.user)

        response = self.json_put(reverse('api:profile'), {'first_name': 'Jane', 'last_name': 'Doe', 'bio': 'x' * 301})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['errors']['bio'], ['Bio must be 300 characters or fewer.'])
        self.user.refresh_from_db()
        self.assertEqual(self.user.bio, 'Original bio.')
        self.assertEqual(self.user.first_name, '')

    def test_put_accepts_a_bio_of_exactly_300_characters(self):
        self.client.force_login(self.user)
        response = self.json_put(reverse('api:profile'), {'first_name': 'Jane', 'last_name': 'Doe', 'bio': 'x' * 300})
        self.assertEqual(response.status_code, 200)

    def test_put_without_a_bio_keeps_the_existing_one(self):
        self.user.bio = 'Keep me.'
        self.user.save()
        self.client.force_login(self.user)

        self.json_put(reverse('api:profile'), {'first_name': 'Jane', 'last_name': 'Doe'})

        self.user.refresh_from_db()
        self.assertEqual(self.user.bio, 'Keep me.')

    def test_another_users_name_is_unaffected(self):
        other = User.objects.create_user(username='other@nyu.edu', email='other@nyu.edu', password='testpass123')
        self.client.force_login(self.user)

        self.json_put(reverse('api:profile'), {'first_name': 'Jane', 'last_name': 'Doe'})

        other.refresh_from_db()
        self.assertEqual(other.first_name, '')


class ChangePasswordApiTests(ApiTestCase):
    def test_requires_authentication(self):
        response = self.json_post(reverse('api:change_password'), {
            'current_password': 'testpass123', 'new_password': 'brand-new-pass-456', 'new_password_confirm': 'brand-new-pass-456',
        })
        self.assertEqual(response.status_code, 401)

    def test_changes_the_password_when_current_password_is_correct(self):
        self.client.force_login(self.user)

        response = self.json_post(reverse('api:change_password'), {
            'current_password': 'testpass123', 'new_password': 'brand-new-pass-456', 'new_password_confirm': 'brand-new-pass-456',
        })

        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('brand-new-pass-456'))

    def test_keeps_the_current_session_logged_in_after_changing_password(self):
        self.client.force_login(self.user)

        self.json_post(reverse('api:change_password'), {
            'current_password': 'testpass123', 'new_password': 'brand-new-pass-456', 'new_password_confirm': 'brand-new-pass-456',
        })

        response = self.client.get(reverse('api:session'))
        self.assertTrue(response.json()['authenticated'])

    def test_rejects_an_incorrect_current_password(self):
        self.client.force_login(self.user)

        response = self.json_post(reverse('api:change_password'), {
            'current_password': 'not-the-right-password', 'new_password': 'brand-new-pass-456', 'new_password_confirm': 'brand-new-pass-456',
        })

        self.assertEqual(response.status_code, 400)
        self.assertIn('current_password', response.json()['errors'])
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('testpass123'))

    def test_rejects_mismatched_new_passwords(self):
        self.client.force_login(self.user)

        response = self.json_post(reverse('api:change_password'), {
            'current_password': 'testpass123', 'new_password': 'brand-new-pass-456', 'new_password_confirm': 'does-not-match',
        })

        self.assertEqual(response.status_code, 400)
        self.assertIn('new_password_confirm', response.json()['errors'])

    def test_rejects_a_weak_new_password(self):
        self.client.force_login(self.user)

        response = self.json_post(reverse('api:change_password'), {
            'current_password': 'testpass123', 'new_password': '12345', 'new_password_confirm': '12345',
        })

        self.assertEqual(response.status_code, 400)
        self.assertIn('new_password', response.json()['errors'])
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('testpass123'))


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class ProfilePictureApiTests(ApiTestCase):
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)
        super().tearDownClass()

    def _gif(self, name='avatar.gif'):
        return SimpleUploadedFile(name, SMALL_GIF, content_type='image/gif')

    def test_requires_authentication(self):
        self.assertEqual(self.client.post(reverse('api:profile_picture'), {'profile_picture': self._gif()}).status_code, 401)
        self.assertEqual(self.client.delete(reverse('api:profile_picture')).status_code, 401)

    def test_rejects_a_request_with_no_file(self):
        self.client.force_login(self.user)

        response = self.client.post(reverse('api:profile_picture'), {})

        self.assertEqual(response.status_code, 400)
        self.assertIn('profile_picture', response.json()['errors'])

    def test_uploads_a_valid_image(self):
        self.client.force_login(self.user)

        response = self.client.post(reverse('api:profile_picture'), {'profile_picture': self._gif()})

        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(response.json()['user']['profile_picture'])
        self.user.refresh_from_db()
        self.assertTrue(self.user.profile_picture)

    def test_rejects_a_non_image_file(self):
        self.client.force_login(self.user)
        not_an_image = SimpleUploadedFile('notes.txt', b'just some text', content_type='text/plain')

        response = self.client.post(reverse('api:profile_picture'), {'profile_picture': not_an_image})

        self.assertEqual(response.status_code, 400)
        self.assertIn('profile_picture', response.json()['errors'])
        self.user.refresh_from_db()
        self.assertFalse(self.user.profile_picture)

    @override_settings(MAX_PROFILE_PICTURE_SIZE=10)
    def test_rejects_an_image_over_the_size_limit(self):
        self.client.force_login(self.user)

        response = self.client.post(reverse('api:profile_picture'), {'profile_picture': self._gif()})

        self.assertEqual(response.status_code, 400)
        self.assertIn('profile_picture', response.json()['errors'])

    def test_a_rejected_replacement_leaves_the_existing_picture_in_place(self):
        self.client.force_login(self.user)
        self.client.post(reverse('api:profile_picture'), {'profile_picture': self._gif('first.gif')})
        self.user.refresh_from_db()
        existing_name = self.user.profile_picture.name
        not_an_image = SimpleUploadedFile('notes.txt', b'just some text', content_type='text/plain')

        response = self.client.post(reverse('api:profile_picture'), {'profile_picture': not_an_image})

        self.assertEqual(response.status_code, 400)
        self.user.refresh_from_db()
        self.assertEqual(self.user.profile_picture.name, existing_name)
        self.assertTrue(os.path.exists(self.user.profile_picture.path))

    def test_uploading_again_replaces_the_previous_picture(self):
        self.client.force_login(self.user)
        self.client.post(reverse('api:profile_picture'), {'profile_picture': self._gif('first.gif')})
        self.user.refresh_from_db()
        first_name = self.user.profile_picture.name
        first_path = self.user.profile_picture.path

        response = self.client.post(reverse('api:profile_picture'), {'profile_picture': self._gif('second.gif')})

        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertNotEqual(self.user.profile_picture.name, first_name)
        # The response itself must reflect the new picture, not just the DB
        # row: a prior bug cleared the in-memory (and therefore returned)
        # value while the DB stayed correct, because deleting the old file
        # via FieldFile.delete() also reset the field on the same instance.
        self.assertEqual(response.json()['user']['profile_picture'], self.user.profile_picture.url)
        # And the old file should actually be gone from storage, not just
        # unlinked from the user record.
        self.assertFalse(os.path.exists(first_path))

    def test_delete_removes_the_picture(self):
        self.client.force_login(self.user)
        self.client.post(reverse('api:profile_picture'), {'profile_picture': self._gif()})

        response = self.client.delete(reverse('api:profile_picture'))

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()['user']['profile_picture'])
        self.user.refresh_from_db()
        self.assertFalse(self.user.profile_picture)

    def test_delete_with_no_existing_picture_is_a_safe_no_op(self):
        self.client.force_login(self.user)

        response = self.client.delete(reverse('api:profile_picture'))

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()['user']['profile_picture'])

    def test_another_users_picture_is_unaffected(self):
        other = User.objects.create_user(username='other@nyu.edu', email='other@nyu.edu', password='testpass123')
        self.client.force_login(self.user)

        self.client.post(reverse('api:profile_picture'), {'profile_picture': self._gif()})

        other.refresh_from_db()
        self.assertFalse(other.profile_picture)


class CourseworkApiTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)
        self.course = Course.objects.create(
            owner=self.user, name='Software Engineering', code='CS-GY 6063', semester='Fall 2026',
        )
        self.assignment = Assignment.objects.create(
            course=self.course,
            title='Sprint review',
            due_date=timezone.now() + timedelta(days=2),
        )

    def test_dashboard_returns_owned_data_and_metrics(self):
        response = self.client.get(reverse('api:dashboard'))
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['metrics']['courses'], 1)
        self.assertEqual(payload['metrics']['due_this_week'], 1)
        self.assertEqual(payload['courses'][0]['name'], 'Software Engineering')
        self.assertEqual(payload['assignments'][0]['title'], 'Sprint review')

    def test_course_crud_and_three_semester_choices(self):
        response = self.client.get(reverse('api:courses'))
        self.assertEqual(len(response.json()['semester']['choices']), 3)
        semester = response.json()['semester']['default']
        response = self.json_post(reverse('api:courses'), {
            'name': 'Independent Study', 'code': 'CS-GY 9033', 'semester': semester,
        })
        self.assertEqual(response.status_code, 201)
        course_id = response.json()['course']['id']
        response = self.json_put(reverse('api:course', args=[course_id]), {
            'name': 'Guided Study', 'code': '', 'semester': semester,
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['course']['name'], 'Guided Study')

    def test_assignment_create_edit_complete_and_reopen(self):
        response = self.json_post(reverse('api:course_assignments', args=[self.course.pk]), {
            'title': 'Demo', 'due_date': '2026-11-20T17:45', 'description': 'Prepare slides.',
            'priority': 'high', 'estimated_workload': '4.5',
        })
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['assignment']['priority'], 'high')
        self.assertEqual(response.json()['assignment']['priority_label'], 'High')
        self.assertEqual(response.json()['assignment']['estimated_workload'], 4.5)
        assignment_id = response.json()['assignment']['id']
        response = self.json_put(reverse('api:assignment', args=[assignment_id]), {
            'title': 'Final demo', 'due_date': '2026-11-21T17:45', 'description': 'Prepare slides.',
            'priority': 'medium', 'estimated_workload': '2.0',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['assignment']['priority'], 'medium')
        self.assertEqual(response.json()['assignment']['estimated_workload'], 2.0)
        assignment = Assignment.objects.get(pk=assignment_id)
        self.assertEqual(assignment.title, 'Final demo')
        self.assertEqual(assignment.priority, 'medium')
        self.assertEqual(float(assignment.estimated_workload), 2.0)
        response = self.json_patch(reverse('api:assignment', args=[assignment_id]), {'status': 'complete'})
        self.assertEqual(response.json()['assignment']['status'], 'complete')
        response = self.json_patch(reverse('api:assignment', args=[assignment_id]), {'status': 'incomplete'})
        self.assertEqual(response.json()['assignment']['status'], 'incomplete')

    def test_assignment_planning_fields_can_be_omitted_and_cleared(self):
        response = self.json_post(reverse('api:course_assignments', args=[self.course.pk]), {
            'title': 'Reading', 'due_date': '2026-11-20T17:45', 'description': '',
        })
        self.assertEqual(response.status_code, 201)
        assignment = response.json()['assignment']
        self.assertEqual(assignment['priority'], '')
        self.assertIsNone(assignment['estimated_workload'])

        response = self.json_put(reverse('api:assignment', args=[assignment['id']]), {
            'title': 'Reading', 'due_date': '2026-11-20T17:45', 'description': '',
            'priority': 'low', 'estimated_workload': '1.5',
        })
        self.assertEqual(response.status_code, 200)
        response = self.json_put(reverse('api:assignment', args=[assignment['id']]), {
            'title': 'Reading', 'due_date': '2026-11-20T17:45', 'description': '',
            'priority': '', 'estimated_workload': '',
        })
        self.assertEqual(response.json()['assignment']['priority'], '')
        self.assertIsNone(response.json()['assignment']['estimated_workload'])

    def test_ownership_and_auth_are_enforced(self):
        other = User.objects.create_user(username='other@nyu.edu', email='other@nyu.edu', password='pass12345')
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse('api:course', args=[self.course.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('api:assignment', args=[self.assignment.pk])).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(reverse('api:dashboard')).status_code, 401)

    def test_delete_removes_assignment_and_its_details_link(self):
        response = self.client.delete(reverse('api:assignment', args=[self.assignment.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Assignment.objects.filter(pk=self.assignment.pk).exists())
        self.assertEqual(self.client.get(reverse('api:assignment', args=[self.assignment.pk])).status_code, 404)
        self.assertEqual(self.client.delete(reverse('api:assignment', args=[self.assignment.pk])).status_code, 404)

    def test_deleted_assignment_disappears_from_all_coursework_views(self):
        self.assignment.mark_complete()
        self.client.delete(reverse('api:assignment', args=[self.assignment.pk]))
        course = self.client.get(reverse('api:course', args=[self.course.pk])).json()['course']
        self.assertEqual(course['assignments'], [])
        self.assertEqual(course['assignment_count'], 0)
        self.assertEqual(self.client.get(reverse('api:dashboard')).json()['assignments'], [])
        self.assertEqual(self.client.get(reverse('api:assignments')).json()['assignments'], [])
        completed = self.client.get(reverse('api:assignments'), {'status': 'complete'}).json()
        self.assertEqual(completed['assignments'], [])

    def test_delete_preserves_course_and_other_assignments(self):
        sibling = Assignment.objects.create(course=self.course, title='Retro notes')
        self.client.delete(reverse('api:assignment', args=[self.assignment.pk]))
        self.assertTrue(Course.objects.filter(pk=self.course.pk).exists())
        course = self.client.get(reverse('api:course', args=[self.course.pk])).json()['course']
        self.assertEqual([item['id'] for item in course['assignments']], [sibling.pk])

    def test_delete_is_limited_to_the_owner(self):
        other = User.objects.create_user(username='other@nyu.edu', email='other@nyu.edu', password='pass12345')
        self.client.force_login(other)
        self.assertEqual(self.client.delete(reverse('api:assignment', args=[self.assignment.pk])).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.delete(reverse('api:assignment', args=[self.assignment.pk])).status_code, 401)
        self.assertTrue(Assignment.objects.filter(pk=self.assignment.pk).exists())

    def test_delete_course_removes_it_and_its_assignments(self):
        second = Assignment.objects.create(course=self.course, title='Retro notes')
        response = self.client.delete(reverse('api:course', args=[self.course.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Course.objects.filter(pk=self.course.pk).exists())
        self.assertFalse(Assignment.objects.filter(pk__in=[self.assignment.pk, second.pk]).exists())
        self.assertEqual(self.client.get(reverse('api:course', args=[self.course.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('api:assignment', args=[second.pk])).status_code, 404)

    def test_deleted_course_disappears_from_course_list_and_outstanding_work(self):
        self.client.delete(reverse('api:course', args=[self.course.pk]))
        self.assertEqual(self.client.get(reverse('api:courses')).json()['courses'], [])
        dashboard = self.client.get(reverse('api:dashboard')).json()
        self.assertEqual(dashboard['courses'], [])
        self.assertEqual(dashboard['assignments'], [])
        self.assertEqual(dashboard['metrics']['courses'], 0)

    def test_delete_course_preserves_other_courses(self):
        other_course = Course.objects.create(owner=self.user, name='Algorithms', semester='Fall 2026')
        kept = Assignment.objects.create(course=other_course, title='Problem set 1')
        self.client.delete(reverse('api:course', args=[self.course.pk]))
        courses = self.client.get(reverse('api:courses')).json()['courses']
        self.assertEqual([item['id'] for item in courses], [other_course.pk])
        self.assertTrue(Assignment.objects.filter(pk=kept.pk).exists())

    def test_delete_course_is_limited_to_the_owner(self):
        other = User.objects.create_user(username='other@nyu.edu', email='other@nyu.edu', password='pass12345')
        self.client.force_login(other)
        self.assertEqual(self.client.delete(reverse('api:course', args=[self.course.pk])).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.delete(reverse('api:course', args=[self.course.pk])).status_code, 401)
        self.assertTrue(Course.objects.filter(pk=self.course.pk).exists())
        self.assertTrue(Assignment.objects.filter(pk=self.assignment.pk).exists())

    def test_add_exam_to_owned_course(self):
        response = self.json_post(reverse('api:course_exams', args=[self.course.pk]), {
            'title': 'Midterm', 'starts_at': '2026-11-05T14:00', 'location': 'Jacobs 474',
            'priority': 'high', 'estimated_workload': '8.5',
        })
        self.assertEqual(response.status_code, 201)
        exam = response.json()['exam']
        self.assertEqual(exam['kind'], 'exam')
        self.assertEqual(exam['location'], 'Jacobs 474')
        self.assertEqual(exam['priority'], 'high')
        self.assertEqual(exam['priority_label'], 'High')
        self.assertEqual(exam['estimated_workload'], 8.5)
        self.assertEqual(exam['course']['id'], self.course.pk)
        self.assertEqual(Exam.objects.get(pk=exam['id']).course, self.course)
        self.assertEqual(Assignment.objects.count(), 1)

        course = self.client.get(reverse('api:course', args=[self.course.pk])).json()['course']
        self.assertEqual([item['title'] for item in course['exams']], ['Midterm'])
        self.assertEqual([item['title'] for item in course['assignments']], ['Sprint review'])

    def test_exam_planning_fields_can_be_edited_and_persist(self):
        exam = Exam.objects.create(
            course=self.course,
            title='Midterm',
            starts_at=timezone.now() + timedelta(days=3),
        )
        url = reverse('api:exam', args=[exam.pk])

        response = self.json_put(url, {
            'title': 'Midterm',
            'starts_at': '2026-11-05T14:00',
            'location': 'Jacobs 474',
            'priority': 'medium',
            'estimated_workload': '6.0',
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['exam']['priority'], 'medium')
        self.assertEqual(response.json()['exam']['estimated_workload'], 6.0)
        refreshed = self.client.get(url).json()['exam']
        self.assertEqual(refreshed['location'], 'Jacobs 474')
        self.assertEqual(refreshed['priority_label'], 'Medium')
        self.assertEqual(refreshed['estimated_workload'], 6.0)

    def test_exam_edit_is_limited_to_the_owner(self):
        exam = Exam.objects.create(
            course=self.course,
            title='Midterm',
            starts_at=timezone.now() + timedelta(days=3),
        )
        url = reverse('api:exam', args=[exam.pk])
        other = User.objects.create_user(
            username='other@nyu.edu', email='other@nyu.edu', password='pass12345',
        )
        self.client.force_login(other)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.json_put(url, {}).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 401)

    def test_delete_removes_exam_and_its_study_sessions(self):
        exam = Exam.objects.create(
            course=self.course, title='Midterm', starts_at=timezone.now() + timedelta(days=3),
        )
        sibling = Exam.objects.create(
            course=self.course, title='Final', starts_at=timezone.now() + timedelta(days=20),
        )
        start = timezone.now() + timedelta(days=1)
        StudySession.objects.create(exam=exam, starts_at=start, ends_at=start + timedelta(hours=1))
        kept = StudySession.objects.create(exam=sibling, starts_at=start, ends_at=start + timedelta(hours=1))
        url = reverse('api:exam', args=[exam.pk])

        response = self.client.delete(url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'ok': True})
        self.assertFalse(Exam.objects.filter(pk=exam.pk).exists())
        self.assertFalse(StudySession.objects.filter(exam_id=exam.pk).exists())
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.assertTrue(StudySession.objects.filter(pk=kept.pk).exists())
        course = self.client.get(reverse('api:course', args=[self.course.pk])).json()['course']
        self.assertEqual([item['title'] for item in course['exams']], ['Final'])
        upcoming = [item['title'] for item in self.client.get(reverse('api:dashboard')).json()['upcoming']]
        self.assertIn('Final', upcoming)
        self.assertNotIn('Midterm', upcoming)
        self.assertTrue(Course.objects.filter(pk=self.course.pk).exists())

    def test_exam_delete_is_limited_to_the_owner(self):
        exam = Exam.objects.create(
            course=self.course, title='Midterm', starts_at=timezone.now() + timedelta(days=3),
        )
        url = reverse('api:exam', args=[exam.pk])
        other = User.objects.create_user(
            username='other@nyu.edu', email='other@nyu.edu', password='pass12345',
        )
        self.client.force_login(other)
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.delete(url).status_code, 401)
        self.assertTrue(Exam.objects.filter(pk=exam.pk).exists())

    def test_add_exam_rejects_missing_or_invalid_fields(self):
        url = reverse('api:course_exams', args=[self.course.pk])
        response = self.json_post(url, {'title': '', 'starts_at': '', 'location': ''})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['errors']['title'], ['Exam title is required.'])
        self.assertEqual(response.json()['errors']['starts_at'], ['An exam date and time are required.'])
        response = self.json_post(url, {'title': 'Final', 'starts_at': '2026-12-10'})
        self.assertEqual(response.json()['errors']['starts_at'], ['Enter a valid exam date and time.'])
        self.assertFalse(Exam.objects.exists())

    def test_exams_and_priorities_join_outstanding_work_without_changing_deadline_order(self):
        now = timezone.now()
        Assignment.objects.create(
            course=self.course,
            title='Late essay',
            due_date=now - timedelta(days=1),
            priority='low',
        )
        Assignment.objects.create(course=self.course, title='Someday reading')
        Exam.objects.create(
            course=self.course,
            title='Midterm',
            starts_at=now + timedelta(days=1),
            priority='high',
            estimated_workload='8.0',
        )
        Exam.objects.create(course=self.course, title='Final', starts_at=now + timedelta(days=20))
        Exam.objects.create(course=self.course, title='Past quiz', starts_at=now - timedelta(hours=2))

        payload = self.client.get(reverse('api:dashboard')).json()
        self.assertEqual(
            [(item['kind'], item['title']) for item in payload['upcoming']],
            [
                ('assignment', 'Late essay'),
                ('exam', 'Midterm'),
                ('assignment', 'Sprint review'),
                ('exam', 'Final'),
                ('assignment', 'Someday reading'),
            ],
        )
        midterm = next(item for item in payload['upcoming'] if item['title'] == 'Midterm')
        self.assertEqual(midterm['priority_label'], 'High')
        self.assertEqual(midterm['estimated_workload'], 8.0)
        self.assertEqual(payload['metrics']['due_this_week'], 2)
        self.assertEqual(payload['metrics']['overdue'], 1)

    def test_exam_ownership_and_auth_are_enforced(self):
        other = User.objects.create_user(username='other@nyu.edu', email='other@nyu.edu', password='pass12345')
        Exam.objects.create(course=self.course, title='Midterm', starts_at=timezone.now() + timedelta(days=3))
        self.client.force_login(other)
        response = self.json_post(reverse('api:course_exams', args=[self.course.pk]), {
            'title': 'Sneaky', 'starts_at': '2026-11-05T14:00',
        })
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.client.get(reverse('api:dashboard')).json()['upcoming'], [])
        self.client.logout()
        response = self.json_post(reverse('api:course_exams', args=[self.course.pk]), {
            'title': 'Sneaky', 'starts_at': '2026-11-05T14:00',
        })
        self.assertEqual(response.status_code, 401)
        self.assertEqual(list(Exam.objects.values_list('title', flat=True)), ['Midterm'])

    def test_description_edit_preserves_existing_deadline_and_completion_state(self):
        # 1:30 occurs twice in New York on this date. Preserve the stored instant.
        assignment_id = Assignment.objects.create(
            course=self.course, title='Deadline regression', due_date='2026-11-01T06:30:42Z',
            description='Original',
        ).pk
        url = reverse('api:assignment', args=[assignment_id])
        self.json_patch(url, {'status': 'complete'})
        before = self.client.get(url).json()['assignment']
        response = self.json_put(url, {
            'title': before['title'], 'description': 'Updated description',
            'due_date': '2026-11-01T01:30',
            'priority': 'high', 'estimated_workload': '3.0',
        })
        self.assertEqual(response.status_code, 200)
        after = self.client.get(url).json()['assignment']
        self.assertEqual(after['due_date'], '2026-11-01T01:30:42-05:00')
        self.assertEqual(after['due_date'], before['due_date'])
        self.assertEqual(after['description'], 'Updated description')
        self.assertEqual(after['priority'], 'high')
        self.assertEqual(after['estimated_workload'], 3.0)
        self.assertEqual(after['status'], before['status'])
        self.assertEqual(after['completed_at'], before['completed_at'])


class StudyReminderApiTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)
        self.now = timezone.now()
        self.course = Course.objects.create(owner=self.user, name='Software Engineering', code='CS-GY 6063', semester='Fall 2026')
        self.assignment = Assignment.objects.create(course=self.course, title='Sprint review')

    def session(self, starts_in, assignment=None):
        starts_at = self.now + starts_in
        return StudySession.objects.create(
            assignment=assignment or self.assignment, starts_at=starts_at, ends_at=starts_at + timedelta(hours=1),
        )

    def reminders(self):
        with mock.patch('apps.api.views.timezone.now', return_value=self.now):
            return self.client.get(reverse('api:dashboard')).json()['study_reminders']

    def test_only_sessions_starting_within_the_next_hour_are_included(self):
        soon = self.session(timedelta(minutes=30))
        on_the_hour = self.session(timedelta(hours=1))
        self.session(timedelta(hours=1, seconds=1))
        self.session(timedelta(seconds=-1))
        self.session(timedelta(days=-1))
        self.assertEqual([item['id'] for item in self.reminders()], [soon.pk, on_the_hour.pk])

    def test_a_session_starting_right_now_has_already_started(self):
        self.session(timedelta(0))
        self.assertEqual(self.reminders(), [])

    def test_reminder_names_the_course_and_session_time(self):
        session = self.session(timedelta(minutes=30))
        reminder = self.reminders()[0]
        self.assertEqual(reminder['course'], {'id': self.course.pk, 'name': 'Software Engineering', 'code': 'CS-GY 6063'})
        self.assertEqual(reminder['assignment'], {'id': self.assignment.pk, 'title': 'Sprint review'})
        self.assertIsNone(reminder['exam'])
        self.assertEqual(reminder['starts_at'], timezone.localtime(session.starts_at).isoformat())

    def test_soonest_session_comes_first(self):
        later = self.session(timedelta(minutes=50))
        sooner = self.session(timedelta(minutes=10))
        self.assertEqual([item['id'] for item in self.reminders()], [sooner.pk, later.pk])

    def test_exam_prep_sessions_get_reminders_too(self):
        exam = Exam.objects.create(course=self.course, title='Midterm', starts_at=self.now + timedelta(days=2))
        starts_at = self.now + timedelta(minutes=20)
        StudySession.objects.create(exam=exam, starts_at=starts_at, ends_at=starts_at + timedelta(hours=1))
        reminder = self.reminders()[0]
        self.assertEqual(reminder['exam'], {'id': exam.pk, 'title': 'Midterm'})
        self.assertIsNone(reminder['assignment'])

    def test_completed_sessions_do_not_remind(self):
        session = self.session(timedelta(minutes=30))
        session.is_complete = True
        session.save()
        self.assertEqual(self.reminders(), [])

    def test_other_students_sessions_are_never_included(self):
        other = User.objects.create_user(username='other@nyu.edu', email='other@nyu.edu', password='pass12345')
        course = Course.objects.create(owner=other, name='Algorithms', code='', semester='Fall 2026')
        self.session(timedelta(minutes=30), Assignment.objects.create(course=course, title='Theirs'))
        self.assertEqual(self.reminders(), [])


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class ReactShellTests(TestCase):
    def test_root_redirects_to_dashboard(self):
        response = self.client.get('/')

        self.assertRedirects(
            response,
            '/app/dashboard',
            fetch_redirect_response=False,
        )

    def test_spa_routes_render_the_react_shell(self):
        response = self.client.get('/app/courses/new')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<div id="root"></div>', html=True)
        self.assertContains(response, static('frontend/app.js'))

    def test_removed_template_routes_are_not_exposed(self):
        self.assertEqual(self.client.get('/accounts/login/').status_code, 404)
        self.assertEqual(self.client.get('/courses/1/').status_code, 404)


# The admin page used in the last test links to Django's admin CSS; see apps/accounts/test_admin.py.
@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class AnnouncementApiTests(TestCase):
    """#55: students read the announcement administrators set in the platform settings."""

    url = '/api/announcement/'

    def setUp(self):
        self.student = User.objects.create_user(username='sam@nyu.edu', email='sam@nyu.edu', password='a-strong-test-password-2026')
        self.client.force_login(self.student)

    def publish(self, message='Finals week: the library is open 24 hours.', level='info', enabled=True):
        settings = PlatformSettings.load()
        settings.announcement_enabled, settings.announcement_message, settings.announcement_level = enabled, message, level
        settings.updated_by = self.student
        settings.save()

    def test_nothing_is_announced_by_default(self):
        self.assertEqual(self.client.get(self.url).json(), {'announcement': None})

    def test_reading_the_announcement_never_writes_to_the_database(self):
        self.assertEqual(PlatformSettings.objects.count(), 0)
        self.client.get(self.url)
        self.assertEqual(PlatformSettings.objects.count(), 0)

    def test_students_see_the_announcement_while_it_is_on(self):
        self.publish(level='warning')
        self.assertEqual(self.client.get(self.url).json(), {
            'announcement': {'message': 'Finals week: the library is open 24 hours.', 'level': 'warning'},
        })

    def test_it_disappears_when_turned_off_but_is_kept(self):
        self.publish(enabled=False)
        self.assertEqual(self.client.get(self.url).json(), {'announcement': None})
        self.assertEqual(PlatformSettings.load().announcement_message, 'Finals week: the library is open 24 hours.')

    def test_a_blank_message_is_never_announced(self):
        self.publish(message='   ')
        self.assertEqual(self.client.get(self.url).json(), {'announcement': None})

    def test_only_the_message_and_style_are_shared(self):
        self.publish()
        body = self.client.get(self.url).json()['announcement']
        self.assertEqual(set(body), {'message', 'level'})
        self.assertNotIn('sam@nyu.edu', self.client.get(self.url).content.decode())

    def test_signed_out_visitors_are_refused(self):
        self.publish()
        response = Client().get(self.url)
        self.assertEqual(response.status_code, 401)
        self.assertNotIn('library', response.content.decode())

    def test_the_answer_is_never_cached(self):
        self.publish()
        control = self.client.get(self.url)['Cache-Control']
        self.assertIn('no-cache', control)
        self.assertIn('no-store', control)

    def test_students_cannot_change_it_through_the_api(self):
        for method in ('post', 'put', 'patch', 'delete'):
            response = getattr(self.client, method)(self.url, data='{"message": "x"}', content_type='application/json')
            self.assertEqual(response.status_code, 405, method)
        self.assertFalse(PlatformSettings.load().announcement_enabled)

    def test_a_change_in_the_admin_reaches_students_right_away(self):
        self.client.logout()
        root = User.objects.create_superuser(username='root@nyu.edu', email='root@nyu.edu', password='a-strong-test-password-2026')
        self.client.force_login(root)
        self.client.post('/admin/accounts/platformsettings/1/change/', {
            'announcement_enabled': 'on', 'announcement_message': 'Welcome back!', 'announcement_level': 'info', '_save': 'Save',
        })
        student = Client()
        student.force_login(self.student)
        self.assertEqual(student.get(self.url).json()['announcement']['message'], 'Welcome back!')
