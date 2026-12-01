from datetime import timedelta

from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.views.decorators.http import require_safe

from apps.social.models import ContentReport, FoodPost, PostComment

from .administrators import can_manage_administrators
from .models import User

# #59: basic platform activity for administrators, grouped by category.
#
# Each category is only shown to an administrator who may already view that
# data in the admin (the same `view_*` permission that opens its list), so the
# page never shows more than the admin does. A staff member who may view none
# of them gets "permission denied"; students are not staff, so the admin sends
# them to its sign-in page like every other admin URL. Only counts are shown,
# never what students wrote.
PERIODS = (7, 30, 90)
DEFAULT_PERIOD = 7
# An open report waiting longer than this is flagged as needing attention.
STALE_REPORT_DAYS = 7

# The permission that unlocks each category. The admin index template lists
# the same ones to decide whether to show the link.
CATEGORY_PERMISSIONS = {
    'users': 'accounts.view_user',
    'posts': 'social.view_foodpost',
    'comments': 'social.view_postcomment',
    'reports': 'social.view_contentreport',
}


def allowed_categories(user):
    return [key for key, permission in CATEGORY_PERMISSIONS.items() if user.is_active and user.has_perm(permission)]


def period_from(request):
    try:
        days = int(request.GET.get('days', DEFAULT_PERIOD))
    except (TypeError, ValueError):
        return DEFAULT_PERIOD
    return days if days in PERIODS else DEFAULT_PERIOD


def stat(label, value, url=None, attention=False, hint=''):
    return {'label': label, 'value': value, 'url': url, 'attention': attention, 'hint': hint}


def changelist(model, **params):
    url = reverse(f'admin:{model._meta.app_label}_{model._meta.model_name}_changelist')
    return f'{url}?{urlencode(params)}' if params else url


def users_section(request, since):
    # Students only: administrator accounts are managed by super
    # administrators (#60), so they are neither counted nor linked here.
    students = User.objects.filter(is_staff=False, is_superuser=False)
    scope = {} if not can_manage_administrators(request.user) else {'role': 'student'}
    stats = [
        stat('Student accounts', students.count(), changelist(User, **scope)),
        stat('Active', students.filter(is_active=True).count(), changelist(User, is_active__exact=1, **scope)),
        stat('Deactivated', students.filter(is_active=False).count(), changelist(User, is_active__exact=0, **scope)),
        stat('Joined in this period', students.filter(date_joined__gte=since).count(),
             changelist(User, date_joined__gte=since.date().isoformat(), **scope)),
        stat('Signed in during this period', students.filter(last_login__gte=since).count()),
        stat('Never signed in', students.filter(last_login__isnull=True).count(), changelist(User, signin='never', **scope)),
    ]
    if can_manage_administrators(request.user):
        stats.append(stat('Administrator accounts', User.objects.filter(is_staff=True).count(), changelist(User, role='admin')))
    return {'key': 'users', 'title': 'Users', 'stats': stats}


def posts_section(request, since):
    posts = FoodPost.objects.all()
    return {'key': 'posts', 'title': 'Posts', 'stats': [
        stat('Visible to students', posts.community().count(), changelist(FoodPost, status='visible')),
        stat('Posted in this period', posts.community().filter(created_at__gte=since).count()),
        stat('Removed by administrators', posts.filter(removed_at__isnull=False).count(), changelist(FoodPost, status='removed')),
    ]}


def comments_section(request, since):
    # A comment is visible only when its own author and its post are.
    comments = PostComment.objects.community().filter(post__in=FoodPost.objects.community())
    return {'key': 'comments', 'title': 'Comments', 'stats': [
        stat('Visible to students', comments.count(), changelist(PostComment, status='visible')),
        stat('Posted in this period', comments.filter(created_at__gte=since).count()),
        stat('Removed by administrators', PostComment.objects.filter(removed_at__isnull=False).count(),
             changelist(PostComment, status='removed')),
    ]}


def reports_section(request, since):
    reports = ContentReport.objects.all()
    open_reports = reports.filter(reviewed_at__isnull=True)
    open_count = open_reports.count()
    oldest = open_reports.order_by('created_at').first()
    oldest_days = (timezone.now() - oldest.created_at).days if oldest else None
    stats = [
        stat('Open', open_count, changelist(ContentReport, review='open'), attention=open_count > 0,
             hint='Waiting for an administrator to review'),
        stat('Open on posts', open_reports.filter(post__isnull=False).count(), changelist(ContentReport, review='open', type='post')),
        stat('Open on comments', open_reports.filter(comment__isnull=False).count(),
             changelist(ContentReport, review='open', type='comment')),
        stat('Oldest open report', 'None' if oldest is None else f'{oldest_days} day{"" if oldest_days == 1 else "s"} old',
             attention=oldest_days is not None and oldest_days >= STALE_REPORT_DAYS),
        stat('Reviewed', reports.filter(reviewed_at__isnull=False).count(), changelist(ContentReport, review='reviewed')),
        stat('Reported in this period', reports.filter(created_at__gte=since).count()),
    ]
    reasons = [
        stat(label, reports.filter(reason=value, created_at__gte=since).count(), changelist(ContentReport, reason__exact=value))
        for value, label in ContentReport.Reason.choices
    ]
    return {'key': 'reports', 'title': 'Reports', 'stats': stats, 'breakdown_title': 'Reported in this period, by reason', 'breakdown': reasons}


SECTIONS = {
    'users': users_section,
    'posts': posts_section,
    'comments': comments_section,
    'reports': reports_section,
}


@require_safe
def activity_view(request):
    allowed = allowed_categories(request.user)
    if not allowed:
        raise PermissionDenied
    days = period_from(request)
    since = timezone.now() - timedelta(days=days)
    sections = [SECTIONS[key](request, since) for key in allowed]
    return TemplateResponse(request, 'admin/activity.html', {
        **admin.site.each_context(request),
        'title': 'Platform activity',
        'sections': sections,
        'days': days,
        'periods': PERIODS,
        'attention_count': sum(1 for section in sections for item in section['stats'] if item['attention']),
    })
