from django.contrib.auth.models import Group, Permission
from django.db import transaction
from django.db.models import Q

# #60: who can use the admin site, and who decides that.
#
# Two levels of administrator:
#   - Super administrators (is_superuser) can do everything, including granting
#     and revoking administrator access. The first one is created with
#     `python manage.py createsuperuser`; they are never changed from the admin.
#   - Administrators (is_staff, in the "Administrators" group) can sign in to
#     the admin, manage student accounts (#54), review reported content
#     (#67, #56), remove community posts and comments (#57) and manage platform
#     settings (#55). Nothing else: they cannot see other administrators or
#     change who has access.
ADMIN_GROUP_NAME = 'Administrators'
# What the group holds, as (app, model, permission) triples: managing student
# accounts (#54), reviewing reported content (#67, #56), removing or restoring
# community posts and comments (#57), and viewing and changing the platform
# settings (#55).
ADMIN_PERMISSIONS = (
    ('accounts', 'user', 'view_user'),
    ('accounts', 'user', 'change_user'),
    ('accounts', 'user', 'delete_user'),
    ('accounts', 'platformsettings', 'view_platformsettings'),
    ('accounts', 'platformsettings', 'change_platformsettings'),
    ('social', 'contentreport', 'view_contentreport'),
    ('social', 'contentreport', 'review_contentreport'),
    ('social', 'foodpost', 'view_foodpost'),
    ('social', 'foodpost', 'remove_foodpost'),
    ('social', 'postcomment', 'view_postcomment'),
    ('social', 'postcomment', 'remove_postcomment'),
)


def can_manage_administrators(user):
    # The "authorized user" check: only an active super administrator decides
    # who else gets administrator access.
    return bool(user.is_active and user.is_superuser)


def access_level(user):
    if user.is_superuser:
        return 'Super administrator'
    if user.is_staff:
        return 'Administrator'
    return 'Student'


def administrator_group():
    # Created on first use and re-synced every time, so the group always holds
    # exactly the student-account and report permissions and never drifts.
    group, _ = Group.objects.get_or_create(name=ADMIN_GROUP_NAME)
    wanted = Q()
    for app_label, model, codename in ADMIN_PERMISSIONS:
        wanted |= Q(content_type__app_label=app_label, content_type__model=model, codename=codename)
    group.permissions.set(Permission.objects.filter(wanted))
    return group


def sync_administrator_group(sender=None, **kwargs):
    # After a deploy's migrate, bring an existing group up to date, so
    # administrators granted earlier get permissions added since. (Nothing is
    # created here: the group appears when the first administrator is granted.)
    if Group.objects.filter(name=ADMIN_GROUP_NAME).exists():
        administrator_group()


def has_administrator_group(user):
    return user.groups.filter(name=ADMIN_GROUP_NAME).exists()


def grant_block_reason(request, user):
    # An account someone marked as staff by other means (the shell, say) has no
    # permissions until it joins the group, so granting finishes the job for it.
    if user.is_superuser or (user.is_staff and has_administrator_group(user)):
        return 'already has administrator access'
    if not user.is_active:
        return 'the account is deactivated, so reactivate it first'
    return None


def revoke_block_reason(request, user):
    if user.pk == request.user.pk:
        return 'you cannot do this to your own account'
    if user.is_superuser:
        return 'super administrators are managed outside the admin site'
    return None


@transaction.atomic
def grant_administrator_access(user):
    user.is_staff = True
    user.save(update_fields=['is_staff'])
    user.groups.add(administrator_group())


@transaction.atomic
def revoke_administrator_access(user):
    # Admin pages check is_staff on every request, so this takes effect on the
    # person's very next click even if they are signed in right now.
    user.is_staff = False
    user.save(update_fields=['is_staff'])
    user.groups.remove(administrator_group())
