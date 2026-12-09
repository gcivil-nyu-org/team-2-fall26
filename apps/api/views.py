import json
import logging
from django.conf import settings
from datetime import timedelta

from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.forms import (
    AccountActionForm, NotificationPreferencesForm, PrivacySettingsForm, ProfileForm, ProfilePictureForm, SignUpForm,
)
from apps.accounts.models import DEADLINE_REMINDER_HOUR_CHOICES, STUDY_REMINDER_MINUTE_CHOICES, PlatformSettings, User
from apps.coursework.forms import AssignmentForm, CourseForm, ExamForm
from apps.coursework.models import Assignment, Course, Exam
from apps.study.models import StudySession
from apps.study.services import session_item_payload

logger = logging.getLogger(__name__)


def _json_body(request):
    try:
        body = json.loads(request.body or '{}')
        return body if isinstance(body, dict) else None
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None


def _errors(form):
    return {
        field: [item['message'] for item in messages.get_json_data()]
        for field, messages in form.errors.items()
    }


def _unauthorized():
    return JsonResponse({'detail': 'Authentication required.'}, status=401)


def _user_payload(user):
    return {
        'id': user.pk,
        'email': user.email,
        'first_name': user.first_name,
        'last_name': user.last_name,
        'profile_picture': user.profile_picture.url if user.profile_picture else None,
        'bio': user.bio,
        # Only ever sent to the user themselves (see _user_payload's callers);
        # what other students actually see is built in apps/social/views.py.
        'show_email': user.show_email,
        'show_bio': user.show_bio,
        'show_profile_picture': user.show_profile_picture,
        'show_event_attendance': user.show_event_attendance,
    }


def _course_payload(course, include_assignments=False):
    data = {
        'id': course.pk,
        'name': course.name,
        'code': course.code,
        'semester': course.semester,
        'assignment_count': getattr(course, 'assignment_count', course.assignments.count()),
    }
    if include_assignments:
        data['assignments'] = [_assignment_payload(item) for item in course.assignments.all()]
        data['exams'] = [_exam_payload(item) for item in course.exams.all()]
    return data


def _assignment_payload(assignment):
    due_date = timezone.localtime(assignment.due_date).isoformat() if assignment.due_date else None
    completed_at = timezone.localtime(assignment.completed_at).isoformat() if assignment.completed_at else None
    return {
        'id': assignment.pk,
        'title': assignment.title,
        'description': assignment.description,
        'due_date': due_date,
        'priority': assignment.priority,
        'priority_label': assignment.get_priority_display() if assignment.priority else '',
        'estimated_workload': (
            float(assignment.estimated_workload)
            if assignment.estimated_workload is not None
            else None
        ),
        'status': assignment.status,
        'completed_at': completed_at,
        'is_overdue': assignment.is_overdue,
        'schedule_warning': _schedule_warning(assignment, assignment.due_date),
        'course': {
            'id': assignment.course_id,
            'name': assignment.course.name,
            'code': assignment.course.code,
        },
    }


def _exam_payload(exam):
    return {
        'id': exam.pk,
        'kind': 'exam',
        'title': exam.title,
        'starts_at': timezone.localtime(exam.starts_at).isoformat(),
        'location': exam.location,
        'schedule_warning': _schedule_warning(exam, exam.starts_at),
        'priority': exam.priority,
        'priority_label': exam.get_priority_display() if exam.priority else '',
        'estimated_workload': (
            float(exam.estimated_workload)
            if exam.estimated_workload is not None
            else None
        ),
        'course': {
            'id': exam.course_id,
            'name': exam.course.name,
            'code': exam.course.code,
        },
    }


def _schedule_warning(item, deadline):
    if deadline and item.study_sessions.filter(is_complete=False, ends_at__gt=deadline, starts_at__gte=timezone.now()).exists():
        return 'Study sessions extend beyond this deadline. Review the calendar or regenerate your study plan.'
    return ''


def _upcoming_payload(assignments, exams):
    # One outstanding-work list: soonest first, so overdue assignments lead and
    # undated assignments trail, with exams slotted in by their start time.
    items = [(item.due_date, item.title, {**_assignment_payload(item), 'kind': 'assignment'}) for item in assignments]
    items += [(item.starts_at, item.title, _exam_payload(item)) for item in exams]
    items.sort(key=lambda item: (item[0] is None, item[0] or timezone.now(), item[1]))
    return [payload for _, _, payload in items]


def _study_reminder_payload(user, now):
    # A student can turn reminders off, or change how far ahead they appear (#37).
    if not user.study_reminders_enabled:
        return []
    # Nothing to remind about once a session is already marked complete.
    sessions = StudySession.objects.owned_by(user).filter(
        is_complete=False,
        starts_at__gt=now,
        starts_at__lte=now + timedelta(minutes=user.study_reminder_minutes),
    ).with_course()
    return [
        {
            'id': session.pk,
            'starts_at': timezone.localtime(session.starts_at).isoformat(),
            'ends_at': timezone.localtime(session.ends_at).isoformat(),
            **session_item_payload(session),
        }
        for session in sessions
    ]


def _deadline_reminder_payload(user, now):
    # Assignments and exams coming up within the student's chosen window (#37).
    # Overdue work isn't a reminder: the dashboard already counts it.
    if not user.deadline_reminders_enabled:
        return []
    until = now + timedelta(hours=user.deadline_reminder_hours)
    assignments = (
        Assignment.objects.owned_by(user).outstanding()
        .filter(due_date__gt=now, due_date__lte=until).select_related('course')
    )
    exams = Exam.objects.owned_by(user).upcoming().filter(starts_at__gt=now, starts_at__lte=until).select_related('course')
    items = [
        {
            'id': item.pk,
            'kind': 'assignment',
            'title': item.title,
            'when': timezone.localtime(item.due_date).isoformat(),
            'course': {'id': item.course_id, 'name': item.course.name, 'code': item.course.code},
        }
        for item in assignments
    ] + [
        {
            'id': item.pk,
            'kind': 'exam',
            'title': item.title,
            'when': timezone.localtime(item.starts_at).isoformat(),
            'course': {'id': item.course_id, 'name': item.course.name, 'code': item.course.code},
        }
        for item in exams
    ]
    return sorted(items, key=lambda item: (item['when'], item['title']))


def _semester_payload(instance=None):
    form = CourseForm(instance=instance)
    selected = form['semester'].value()
    return {
        'choices': [{'value': value, 'label': label} for value, label in form.fields['semester'].choices],
        'default': selected,
    }


@never_cache
@require_GET
def announcement_view(request):
    # #55: the announcement administrators set in the platform settings. Only
    # what students are meant to read is returned, and only while it is on.
    if not request.user.is_authenticated:
        return _unauthorized()
    # A plain read: the settings row is created by the admin, never by a student's request.
    platform = PlatformSettings.objects.filter(pk=1).first()
    if platform is None or not platform.announcement_is_live:
        return JsonResponse({'announcement': None})
    return JsonResponse({'announcement': {
        'message': platform.announcement_message,
        'level': platform.announcement_level,
    }})


@ensure_csrf_cookie
@require_GET
def session_view(request):
    return JsonResponse({
        'authenticated': request.user.is_authenticated,
        'user': _user_payload(request.user) if request.user.is_authenticated else None,
    })


@require_POST
def login_view(request):
    body = _json_body(request)
    if body is None:
        return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
    email = str(body.get('email', '')).strip().lower()
    user = authenticate(request, username=email, password=body.get('password', ''))
    if user is None:
        inactive = User.objects.filter(email=email, is_active=False).first()
        password = body.get('password')
        if inactive and isinstance(password, str) and inactive.check_password(password):
            return JsonResponse({'errors': {'non_field_errors': ['This account is deactivated. Ask an administrator to reactivate it before signing in.']}}, status=400)
        return JsonResponse({'errors': {'non_field_errors': ['The email or password is incorrect.']}}, status=400)
    login(request, user)
    return JsonResponse({'user': _user_payload(user)})


@require_POST
def signup_view(request):
    body = _json_body(request)
    if body is None:
        return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
    form = SignUpForm({
        'email': body.get('email', ''),
        'password1': body.get('password', ''),
        'password2': body.get('password_confirm', ''),
    })
    if not form.is_valid():
        return JsonResponse({'errors': _errors(form)}, status=400)
    user = form.save()
    login(request, user)
    return JsonResponse({'user': _user_payload(user)}, status=201)


@require_POST
def logout_view(request):
    logout(request)
    return JsonResponse({'ok': True})


def _account_action(request, action):
    if not request.user.is_authenticated:
        return _unauthorized()
    body = _json_body(request)
    if not isinstance(body, dict):
        return JsonResponse({'detail': 'Send a JSON object with your current password and confirmation.'}, status=400)
    for field in ('current_password', 'confirmation'):
        if field in body and not isinstance(body[field], str):
            return JsonResponse({'errors': {field: ['Enter a text value.']}}, status=400)
    with transaction.atomic():
        # Only the signed-in account can be changed, regardless of any ID in
        # the request. Recheck credentials against the locked, current row.
        user = User.objects.select_for_update().filter(pk=request.user.pk, is_active=True).first()
        if user is None:
            return _unauthorized()
        form = AccountActionForm(body, user=user, action=action)
        if not form.is_valid():
            return JsonResponse({'errors': _errors(form)}, status=400)
        if action == 'delete':
            user.delete()
        else:
            user.is_active = False
            # Rehash the same password to retire existing session hashes and
            # reset tokens, even if an administrator later reactivates access.
            user.set_password(form.cleaned_data['current_password'])
            user.save(update_fields=['is_active', 'password'])
    logout(request)
    return JsonResponse({'ok': True, 'action': action})


@require_POST
def account_deactivate_view(request):
    return _account_action(request, 'deactivate')


@require_http_methods(['DELETE'])
def account_delete_view(request):
    return _account_action(request, 'delete')


@require_POST
def password_reset_request_view(request):
    body = _json_body(request)
    if body is None:
        return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
    email = str(body.get('email', '')).strip().lower()
    user = User.objects.filter(email=email, is_active=True).first()
    if user is not None:
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        token = default_token_generator.make_token(user)
        reset_url = request.build_absolute_uri(f'/app/reset-password/{uid}/{token}')
        try:
            send_mail(
                subject='Reset your SemesterPilot password',
                message=(
                    f'Use this link to reset your password: {reset_url}\n\n'
                    'If you did not request this, you can ignore this email.'
                ),
                from_email=None,
                recipient_list=[user.email],
            )
        except Exception:
            # Don't let a broken mail server surface to the requester (that would
            # also leak whether the account exists) — but do log it, so a
            # misconfigured EMAIL_* setup in staging/prod shows up somewhere.
            logger.exception('Failed to send password reset email to %s', user.email)
    # Same response whether or not the account exists, so this endpoint never
    # reveals which emails have accounts.
    return JsonResponse({'ok': True})


@require_POST
def password_reset_confirm_view(request):
    body = _json_body(request)
    if body is None:
        return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
    try:
        user = User.objects.get(pk=urlsafe_base64_decode(body.get('uid', '')).decode())
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        user = None
    if user is None or not user.is_active or not isinstance(body.get('token'), str) or not default_token_generator.check_token(user, body.get('token', '')):
        return JsonResponse({'detail': 'This reset link is invalid or has expired.'}, status=400)
    password = body.get('password', '')
    if not isinstance(password, str) or not isinstance(body.get('password_confirm', ''), str):
        return JsonResponse({'errors': {'password': ['Enter a valid password.']}}, status=400)
    if password != body.get('password_confirm', ''):
        return JsonResponse({'errors': {'password_confirm': ['Passwords do not match.']}}, status=400)
    try:
        validate_password(password, user=user)
    except DjangoValidationError as exc:
        return JsonResponse({'errors': {'password': list(exc.messages)}}, status=400)
    user.set_password(password)
    user.save()
    return JsonResponse({'ok': True})


@require_http_methods(['GET', 'PUT'])
def profile_view(request):
    if not request.user.is_authenticated:
        return _unauthorized()
    if request.method == 'GET':
        return JsonResponse({'user': _user_payload(request.user)})
    body = _json_body(request)
    if body is None:
        return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
    # A client that only sends the name fields shouldn't wipe an existing bio.
    form = ProfileForm({'bio': request.user.bio, **body}, instance=request.user)
    if not form.is_valid():
        return JsonResponse({'errors': _errors(form)}, status=400)
    user = form.save()
    return JsonResponse({'user': _user_payload(user)})


PRIVACY_FIELDS = ('show_email', 'show_bio', 'show_profile_picture', 'show_event_attendance')


@require_http_methods(['PUT'])
def profile_privacy_view(request):
    if not request.user.is_authenticated:
        return _unauthorized()
    body = _json_body(request)
    if not isinstance(body, dict):
        return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
    # A field left out keeps its current value, so a client can change one
    # setting without resending the others. A BooleanField would read a
    # missing key as False (and any non-empty junk as True), so insist on
    # real booleans instead of letting a typo silently hide or show a field.
    errors = {
        field: ['Choose on or off.']
        for field in PRIVACY_FIELDS
        if field in body and not isinstance(body[field], bool)
    }
    if errors:
        return JsonResponse({'errors': errors}, status=400)
    data = {field: getattr(request.user, field) for field in PRIVACY_FIELDS}
    data.update({field: body[field] for field in PRIVACY_FIELDS if field in body})
    form = PrivacySettingsForm(data, instance=request.user)
    if not form.is_valid():
        return JsonResponse({'errors': _errors(form)}, status=400)
    user = form.save()
    return JsonResponse({'user': _user_payload(user)})


@require_http_methods(['POST', 'DELETE'])
def profile_picture_view(request):
    if not request.user.is_authenticated:
        return _unauthorized()
    if request.method == 'POST' and not settings.MEDIA_UPLOADS_ENABLED:
        return JsonResponse({'detail': 'Profile photo uploads are temporarily unavailable. The administrator needs to configure media storage.'}, status=503)
    # Capture the old file's storage name up front. We delete it through
    # storage directly (below) rather than via its FieldFile.delete(), because
    # FieldFile.delete() also resets request.user.profile_picture on this
    # instance as a side effect — which, if called after saving the new
    # picture, would wipe out the picture we just saved (in memory and
    # therefore in the JSON response), even though the DB row stays correct.
    old_name = request.user.profile_picture.name if request.user.profile_picture else None
    if request.method == 'DELETE':
        request.user.profile_picture = None
        request.user.save()
        if old_name:
            request.user.profile_picture.storage.delete(old_name)
        return JsonResponse({'user': _user_payload(request.user)})
    form = ProfilePictureForm(request.POST, request.FILES, instance=request.user)
    if not form.is_valid():
        return JsonResponse({'errors': _errors(form)}, status=400)
    form.save()
    if old_name:
        # Clean up the previous file now that the new one is safely saved
        # under its own (storage-assigned) name.
        request.user.profile_picture.storage.delete(old_name)
    return JsonResponse({'user': _user_payload(request.user)})


# Every notification setting, with the kind of value it takes. Booleans are
# on/off switches; the others take one of a fixed list of choices (#37).
NOTIFICATION_SWITCHES = (
    'study_reminders_enabled',
    'deadline_reminders_enabled',
    'friend_request_alerts_enabled',
    'message_alerts_enabled',
)
NOTIFICATION_CHOICES = {
    'study_reminder_minutes': (STUDY_REMINDER_MINUTE_CHOICES, 'Choose how early to be reminded.'),
    'deadline_reminder_hours': (DEADLINE_REMINDER_HOUR_CHOICES, 'Choose how early to be reminded.'),
}


def _notification_payload(user):
    return {
        key: getattr(user, key)
        for key in (*NOTIFICATION_SWITCHES, *NOTIFICATION_CHOICES)
    }


def _notification_response(user):
    # The choices come from the server so the settings screen can't drift out
    # of step with what the API accepts.
    return JsonResponse({
        'notifications': _notification_payload(user),
        'options': {key: list(choices) for key, (choices, _) in NOTIFICATION_CHOICES.items()},
    })


@require_http_methods(['GET', 'PUT'])
def profile_notifications_view(request):
    if not request.user.is_authenticated:
        return _unauthorized()
    if request.method == 'GET':
        return _notification_response(request.user)
    body = _json_body(request)
    if not isinstance(body, dict):
        return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
    # A setting left out keeps its current value. Check types ourselves: a
    # BooleanField would read a missing key as False and "false" as True-ish
    # junk, and a number field would accept "60" or 60.0 where we want a
    # real choice from the list.
    errors = {}
    for key in NOTIFICATION_SWITCHES:
        if key in body and not isinstance(body[key], bool):
            errors[key] = ['Choose on or off.']
    for key, (choices, message) in NOTIFICATION_CHOICES.items():
        if key in body:
            value = body[key]
            if isinstance(value, bool) or not isinstance(value, int) or value not in choices:
                errors[key] = [message]
    if errors:
        return JsonResponse({'errors': errors}, status=400)
    data = _notification_payload(request.user)
    data.update({key: body[key] for key in data if key in body})
    form = NotificationPreferencesForm(data, instance=request.user)
    if not form.is_valid():
        return JsonResponse({'errors': _errors(form)}, status=400)
    form.save()
    return _notification_response(request.user)


@require_POST
def change_password_view(request):
    if not request.user.is_authenticated:
        return _unauthorized()
    body = _json_body(request)
    if body is None:
        return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
    current_password = body.get('current_password', '')
    new_password = body.get('new_password', '')
    new_password_confirm = body.get('new_password_confirm', '')
    if any(not isinstance(value, str) for value in (current_password, new_password, new_password_confirm)):
        return JsonResponse({'errors': {'new_password': ['Enter a valid password.']}}, status=400)
    if not request.user.check_password(current_password):
        return JsonResponse({'errors': {'current_password': ['Current password is incorrect.']}}, status=400)
    if new_password != new_password_confirm:
        return JsonResponse({'errors': {'new_password_confirm': ['Passwords do not match.']}}, status=400)
    try:
        validate_password(new_password, user=request.user)
    except DjangoValidationError as exc:
        return JsonResponse({'errors': {'new_password': list(exc.messages)}}, status=400)
    request.user.set_password(new_password)
    request.user.save()
    # Keep the current session valid across the password change, instead of
    # forcing an immediate re-login (Django invalidates the session hash on
    # password change by default).
    update_session_auth_hash(request, request.user)
    return JsonResponse({'ok': True})


@require_GET
def dashboard_view(request):
    if not request.user.is_authenticated:
        return _unauthorized()
    now = timezone.now()
    week_end = now + timedelta(days=7)
    assignments = Assignment.objects.owned_by(request.user)
    outstanding = assignments.outstanding().select_related('course')
    exams = Exam.objects.owned_by(request.user).upcoming().select_related('course')
    courses = request.user.courses.annotate(assignment_count=Count('assignments'))
    return JsonResponse({
        'user': _user_payload(request.user),
        'metrics': {
            'courses': courses.count(),
            'due_this_week': (
                outstanding.filter(due_date__gte=now, due_date__lte=week_end).count()
                + exams.filter(starts_at__lte=week_end).count()
            ),
            'overdue': assignments.overdue().count(),
        },
        'courses': [_course_payload(course) for course in courses],
        'assignments': [_assignment_payload(item) for item in outstanding],
        'upcoming': _upcoming_payload(outstanding, exams),
        'study_reminders': _study_reminder_payload(request.user, now),
        'deadline_reminders': _deadline_reminder_payload(request.user, now),
    })


@require_http_methods(['GET', 'POST'])
def courses_view(request):
    if not request.user.is_authenticated:
        return _unauthorized()
    if request.method == 'GET':
        courses = request.user.courses.annotate(assignment_count=Count('assignments'))
        return JsonResponse({
            'courses': [_course_payload(course) for course in courses],
            'semester': _semester_payload(),
        })
    body = _json_body(request)
    if body is None:
        return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
    form = CourseForm(body)
    if not form.is_valid():
        return JsonResponse({'errors': _errors(form)}, status=400)
    course = form.save(commit=False)
    course.owner = request.user
    course.save()
    return JsonResponse({'course': _course_payload(course)}, status=201)


@require_http_methods(['GET', 'PUT', 'DELETE'])
def course_view(request, pk):
    if not request.user.is_authenticated:
        return _unauthorized()
    course = get_object_or_404(Course.objects.filter(owner=request.user), pk=pk)
    if request.method == 'DELETE':
        course.delete()
        return JsonResponse({'ok': True})
    if request.method == 'GET':
        course = Course.objects.prefetch_related('assignments', 'exams').get(pk=course.pk)
        return JsonResponse({
            'course': _course_payload(course, include_assignments=True),
            'semester': _semester_payload(course),
        })
    body = _json_body(request)
    if body is None:
        return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
    form = CourseForm(body, instance=course)
    if not form.is_valid():
        return JsonResponse({'errors': _errors(form)}, status=400)
    return JsonResponse({'course': _course_payload(form.save())})


@require_POST
def course_assignments_view(request, pk):
    if not request.user.is_authenticated:
        return _unauthorized()
    course = get_object_or_404(Course.objects.filter(owner=request.user), pk=pk)
    body = _json_body(request)
    if body is None:
        return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
    form = AssignmentForm(body)
    if not form.is_valid():
        return JsonResponse({'errors': _errors(form)}, status=400)
    assignment = form.save(commit=False)
    assignment.course = course
    assignment.save()
    return JsonResponse({'assignment': _assignment_payload(assignment)}, status=201)


@require_POST
def course_exams_view(request, pk):
    if not request.user.is_authenticated:
        return _unauthorized()
    course = get_object_or_404(Course.objects.filter(owner=request.user), pk=pk)
    body = _json_body(request)
    if body is None:
        return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
    form = ExamForm(body)
    if not form.is_valid():
        return JsonResponse({'errors': _errors(form)}, status=400)
    exam = form.save(commit=False)
    exam.course = course
    exam.save()
    return JsonResponse({'exam': _exam_payload(exam)}, status=201)


@require_http_methods(['GET', 'PUT', 'DELETE'])
def exam_view(request, pk):
    if not request.user.is_authenticated:
        return _unauthorized()
    exam = get_object_or_404(
        Exam.objects.owned_by(request.user).select_related('course'), pk=pk,
    )
    if request.method == 'GET':
        return JsonResponse({'exam': _exam_payload(exam)})
    if request.method == 'DELETE':
        # Study sessions planned for the exam go with it (CASCADE).
        exam.delete()
        return JsonResponse({'ok': True})
    body = _json_body(request)
    if body is None:
        return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
    form = ExamForm(body, instance=exam)
    if not form.is_valid():
        return JsonResponse({'errors': _errors(form)}, status=400)
    return JsonResponse({'exam': _exam_payload(form.save())})


@require_GET
def assignments_view(request):
    if not request.user.is_authenticated:
        return _unauthorized()
    assignments = Assignment.objects.owned_by(request.user).select_related('course')
    if request.GET.get('status') == Assignment.Status.COMPLETE:
        assignments = assignments.completed()
    elif request.GET.get('status') == Assignment.Status.INCOMPLETE:
        assignments = assignments.outstanding()
    return JsonResponse({'assignments': [_assignment_payload(item) for item in assignments]})


@require_http_methods(['GET', 'PUT', 'PATCH', 'DELETE'])
def assignment_view(request, pk):
    if not request.user.is_authenticated:
        return _unauthorized()
    assignment = get_object_or_404(
        Assignment.objects.owned_by(request.user).select_related('course'), pk=pk,
    )
    if request.method == 'GET':
        return JsonResponse({'assignment': _assignment_payload(assignment)})
    if request.method == 'DELETE':
        assignment.delete()
        return JsonResponse({'ok': True})
    body = _json_body(request)
    if body is None:
        return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
    if request.method == 'PATCH':
        status = body.get('status')
        if status == Assignment.Status.COMPLETE:
            assignment.mark_complete()
        elif status == Assignment.Status.INCOMPLETE:
            assignment.reopen()
        else:
            return JsonResponse({'errors': {'status': ['Choose a valid status.']}}, status=400)
        assignment.refresh_from_db()
        return JsonResponse({'assignment': _assignment_payload(assignment)})
    form = AssignmentForm(body, instance=assignment)
    if not form.is_valid():
        return JsonResponse({'errors': _errors(form)}, status=400)
    return JsonResponse({'assignment': _assignment_payload(form.save())})
