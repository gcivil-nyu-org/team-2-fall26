"""Regression cases from the November testing party; no production data used."""
import json
from datetime import time, timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.core.management import call_command
from django.db import connection
from django.test import override_settings
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from apps.coursework.forms import AssignmentForm, CourseForm, ExamForm
from apps.coursework.models import Assignment, Exam
from apps.events.models import Event, SavedEvent
from apps.social.forms import FoodPostForm, PostCommentForm, SendDirectMessageForm
from apps.social.models import FriendRequest
from apps.study.models import AvailabilityBlock, ClassMeeting, StudySession
from apps.study.planner import generate_study_plan
from apps.study.services import reschedule_warnings
from apps.study.test_generation import NOW, eastern
from apps.study.tests import StudyTestCase


class UATRegressions(StudyTestCase):
    def post(self, path, body):
        return self.client.post(path, json.dumps(body), content_type='application/json')

    def test_nested_availability_overlaps_flag_every_affected_block(self):
        response = self.client.put('/api/study/availability/', json.dumps({'blocks': [
            {'weekday': 0, 'start_time': start, 'end_time': end}
            for start, end in [('09:00', '11:00'), ('10:30', '10:45'), ('10:50', '12:00')]
        ]}), content_type='application/json')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(set(response.json()['errors']), {'0', '1', '2'})
        self.assertFalse(self.user.availability_blocks.exists())

    def test_deadline_bounds_apply_to_assignments_and_exams(self):
        for form_type, field in [(AssignmentForm, 'due_date'), (ExamForm, 'starts_at')]:
            for value in ['9999-12-31T23:30', '1899-01-01T12:00']:
                with self.subTest(form=form_type, value=value):
                    form = form_type({'title': 'Report', field: value})
                    self.assertFalse(form.is_valid())
                    self.assertIn('1900 and 2100', str(form.errors[field]))
            self.assertTrue(form_type({'title': 'Report', field: '2100-12-31T23:59'}).is_valid())

    def test_dst_errors_are_readable_and_preserved_instants_still_edit(self):
        for value in ['2027-11-07T01:30', '2027-03-14T02:30']:
            form = AssignmentForm({'title': 'Report', 'due_date': value})
            self.assertFalse(form.is_valid())
            self.assertIn('clocks change in New York', str(form.errors['due_date']))
        self.assignment.due_date = eastern('2027-03-14T03:30')
        form = AssignmentForm({'title': 'Report', 'due_date': '2027-03-14T03:30'}, instance=self.assignment)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['due_date'], self.assignment.due_date)

    def test_required_coursework_and_community_text_must_be_visible(self):
        cases = [(CourseForm, {'name': '\u200b\u200d', 'semester': 'Fall 2026'}, 'name'),
                 (AssignmentForm, {'title': '\u200b', 'due_date': '2027-01-01T12:00'}, 'title'),
                 (ExamForm, {'title': '\u200b', 'starts_at': '2027-01-01T12:00'}, 'title'),
                 (FoodPostForm, {'place_name': 'Place', 'description': '\u200b'}, 'description'),
                 (PostCommentForm, {'body': '\u200b'}, 'body'),
                 (SendDirectMessageForm, {'body': '\u200b'}, 'body')]
        for kind, data, field in cases:
            form = kind(data)
            self.assertFalse(form.is_valid(), kind)
            self.assertIn(field, form.errors)
        self.assertTrue(PostCommentForm({'body': '👩\u200d💻 مرحبا'}).is_valid())

    def test_post_descriptions_have_a_server_limit(self):
        self.assertTrue(FoodPostForm({'place_name': 'Place', 'description': 'a' * 5000}).is_valid())
        form = FoodPostForm({'place_name': 'Place', 'description': 'a' * 5001})
        self.assertFalse(form.is_valid())
        self.assertIn('description', form.errors)

    def test_null_event_search_is_a_validation_error(self):
        for field in ['q', 'category']:
            self.assertEqual(self.client.get('/api/events/', {field: '\x00'}).status_code, 400)

    def test_deactivated_users_are_not_socially_available(self):
        friendship = FriendRequest.objects.create(sender=self.user, recipient=self.other, status='accepted')
        self.other.is_active = False
        self.other.save()
        self.assertEqual(self.client.get('/api/social/friends/').json()['friends'], [])
        self.assertEqual(self.client.get(f'/api/social/messages/{self.other.pk}/').status_code, 404)
        self.assertEqual(self.post(f'/api/social/messages/{self.other.pk}/', {'body': 'Hello'}).status_code, 404)
        self.assertEqual(self.client.get(f'/api/social/friends/{friendship.pk}/').status_code, 404)
        self.assertEqual(self.post('/api/social/friends/requests/', {'email': self.other.email}).status_code, 400)

    def test_inactive_login_explains_only_after_correct_password(self):
        self.user.is_active = False
        self.user.save()
        self.client.logout()
        correct = self.post('/api/auth/login/', {'email': self.user.email, 'password': 'study-test-password'})
        self.assertIn('deactivated', str(correct.json()))
        wrong = self.post('/api/auth/login/', {'email': self.user.email, 'password': 'wrong'})
        self.assertNotIn('deactivated', str(wrong.json()))

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_inactive_password_reset_is_neutral_and_cannot_confirm(self):
        self.user.is_active = False
        self.user.save()
        uid = urlsafe_base64_encode(force_bytes(self.user.pk))
        token = default_token_generator.make_token(self.user)
        self.assertEqual(self.post('/api/auth/password-reset/', {'email': self.user.email}).status_code, 200)
        self.assertEqual(len(mail.outbox), 0)
        response = self.post('/api/auth/password-reset/confirm/', {
            'uid': uid, 'token': token, 'password': 'Another-strong-password', 'password_confirm': 'Another-strong-password',
        })
        self.assertEqual(response.status_code, 400)

    def test_null_and_non_text_passwords_are_rejected(self):
        uid = urlsafe_base64_encode(force_bytes(self.user.pk))
        token = default_token_generator.make_token(self.user)
        for value in [None, 123, [], {}]:
            self.assertEqual(self.post('/api/auth/password-reset/confirm/', {
                'uid': uid, 'token': token, 'password': value, 'password_confirm': value,
            }).status_code, 400)
            self.assertEqual(self.post('/api/auth/change-password/', {
                'current_password': 'study-test-password', 'new_password': value, 'new_password_confirm': value,
            }).status_code, 400)

    def test_saved_events_are_busy_but_cancelled_events_are_not(self):
        AvailabilityBlock.objects.create(owner=self.user, weekday=0, start_time=time(9), end_time=time(13))
        self.assignment.due_date = eastern('2026-11-09T18:00')
        self.assignment.estimated_workload = 2
        self.assignment.save()
        event = Event.objects.create(source_id='uat', title='Saved event', status='confirmed',
                                     starts_at=eastern('2026-11-09T09:00'), ends_at=eastern('2026-11-09T11:00'), last_seen_at=NOW)
        SavedEvent.objects.create(owner=self.user, event=event)
        result = generate_study_plan(self.user, now=NOW)
        self.assertEqual(result.sessions[0].starts_at, eastern('2026-11-09T11:00'))
        event.status = 'cancelled'
        event.save()
        result = generate_study_plan(self.user, now=NOW)
        self.assertEqual(result.sessions[0].starts_at, eastern('2026-11-09T09:00'))

    def test_rescheduling_reports_deadline_past_length_classes_and_events(self):
        self.assignment.due_date = eastern('2026-11-09T09:00')
        self.assignment.save()
        session = self.session('2026-11-09T14:00', '2026-11-09T15:00')
        start, end = eastern('2026-11-09T09:00'), eastern('2026-11-09T12:00')
        ClassMeeting.objects.create(course=self.course, source_uid='uat', term='Fall 2026', starts_at=start, ends_at=end)
        event = Event.objects.create(source_id='uat', title='Event', status='confirmed', starts_at=start, ends_at=end, last_seen_at=NOW)
        SavedEvent.objects.create(owner=self.user, event=event)
        with patch('apps.study.services.timezone.now', return_value=end):
            warnings = reschedule_warnings(self.user, session, start, end)
        self.assertTrue(any('assignment is due' in warning for warning in warnings))
        self.assertTrue(any('past' in warning for warning in warnings))
        self.assertTrue(any('two hours' in warning for warning in warnings))
        self.assertTrue(any('class meeting' in warning for warning in warnings))
        self.assertTrue(any('event you saved' in warning for warning in warnings))

    def test_completed_assignment_cancels_future_sessions_but_keeps_history(self):
        past = self.session('2026-11-08T12:00', '2026-11-08T13:00')
        future = self.session('2026-11-10T12:00', '2026-11-10T13:00')
        complete = self.session('2026-11-10T14:00', '2026-11-10T15:00')
        complete.is_complete = True
        complete.save()
        with patch('django.utils.timezone.now', return_value=NOW):
            self.assignment.mark_complete()
        self.assertFalse(StudySession.objects.filter(pk=future.pk).exists())
        self.assertEqual(StudySession.objects.filter(pk__in=[past.pk, complete.pk]).count(), 2)

    def test_deadline_edit_returns_a_calendar_warning(self):
        self.assignment.due_date = eastern('2026-11-10T10:00')
        self.assignment.save()
        StudySession.objects.create(assignment=self.assignment, starts_at=eastern('2026-11-10T12:00'), ends_at=eastern('2026-11-10T13:00'))
        with patch('django.utils.timezone.now', return_value=NOW):
            response = self.client.get(reverse('api:assignment', args=[self.assignment.pk]))
        self.assertIn('regenerate', response.json()['assignment']['schedule_warning'])

    @override_settings(MEDIA_UPLOADS_ENABLED=False)
    def test_unconfigured_deployed_media_does_not_claim_upload_success(self):
        response = self.client.post('/api/profile/picture/')
        self.assertEqual(response.status_code, 503)
        self.assertIn('configure media storage', response.json()['detail'])

    def test_invalid_database_timestamp_can_be_repaired_without_deserialization(self):
        with connection.cursor() as cursor:
            cursor.execute('UPDATE coursework_assignment SET due_date = %s WHERE id = %s', ['10000-01-01 04:30:00+00:00', self.assignment.pk])
        output = StringIO()
        call_command('repair_deadline', 'assignment', str(self.assignment.pk), stdout=output)
        self.assertIn('Dry run', output.getvalue())
        call_command('repair_deadline', 'assignment', str(self.assignment.pk), deadline='2027-01-01T12:00', apply=True, stdout=output)
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.due_date, eastern('2027-01-01T12:00'))

    def test_wrongly_typed_social_and_coursework_inputs_return_400(self):
        exam = Exam.objects.create(course=self.course, title='Midterm', starts_at=eastern('2026-12-10T10:00'))
        for path in ('/api/social/friends/requests/', '/api/social/posts/'):
            for body in ([], 123, 'text'):
                with self.subTest(path=path, body=body):
                    response = self.post(path, body)
                    self.assertEqual(response.status_code, 400)
                    self.assertEqual(response.json()['detail'], 'Invalid JSON.')
        for bad_date in (20261210, True, [1], {'date': '2026-12-10'}):
            with self.subTest(bad_date=bad_date):
                create_assignment = self.post(
                    f'/api/courses/{self.course.pk}/assignments/',
                    {'title': 'HW', 'due_date': bad_date},
                )
                self.assertEqual(create_assignment.status_code, 400)
                self.assertEqual(create_assignment.json()['errors']['due_date'], ['Enter a valid deadline date and time.'])
                create_exam = self.post(
                    f'/api/courses/{self.course.pk}/exams/',
                    {'title': 'Final', 'starts_at': bad_date},
                )
                self.assertEqual(create_exam.status_code, 400)
                self.assertEqual(create_exam.json()['errors']['starts_at'], ['Enter a valid exam date and time.'])
                edit_assignment = self.client.put(
                    f'/api/assignments/{self.assignment.pk}/',
                    json.dumps({'title': 'HW', 'due_date': bad_date}),
                    content_type='application/json',
                )
                self.assertEqual(edit_assignment.status_code, 400)
                self.assertEqual(edit_assignment.json()['errors']['due_date'], ['Enter a valid deadline date and time.'])
                edit_exam = self.client.put(
                    f'/api/exams/{exam.pk}/',
                    json.dumps({'title': 'Final', 'starts_at': bad_date}),
                    content_type='application/json',
                )
                self.assertEqual(edit_exam.status_code, 400)
                self.assertEqual(edit_exam.json()['errors']['starts_at'], ['Enter a valid exam date and time.'])
