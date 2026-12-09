from django.contrib.auth.models import AbstractUser
from django.db import models


# How early a study-session reminder appears on the dashboard (#37).
STUDY_REMINDER_MINUTE_CHOICES = (15, 30, 60, 120)
# How far ahead an assignment or exam shows up as "due soon" on the dashboard.
DEADLINE_REMINDER_HOUR_CHOICES = (6, 24, 48, 72)


class User(AbstractUser):
    email = models.EmailField(unique=True)
    profile_picture = models.ImageField(upload_to='profile-pictures/', blank=True, null=True)
    bio = models.TextField(max_length=300, blank=True)
    # Privacy (#31): what other students may see. Everything is visible by
    # default (the behavior before this existed); a student opts out per
    # field. The name is intentionally not hideable - friends and friend
    # requests need something to identify who they are looking at.
    show_email = models.BooleanField(default=True)
    show_bio = models.BooleanField(default=True)
    show_profile_picture = models.BooleanField(default=True)
    # #27: friends can see which NYU events you've saved to your calendar
    # ("going"). On by default like the fields above; turning it off leaves you
    # out of every friend's "Friends going" list and count.
    show_event_attendance = models.BooleanField(default=True)
    # Notification preferences (#37). Defaults match how reminders behaved
    # before this existed: on, one hour ahead.
    study_reminders_enabled = models.BooleanField(default=True)
    study_reminder_minutes = models.PositiveSmallIntegerField(
        default=60, choices=[(minutes, f'{minutes} minutes') for minutes in STUDY_REMINDER_MINUTE_CHOICES],
    )
    deadline_reminders_enabled = models.BooleanField(default=True)
    deadline_reminder_hours = models.PositiveSmallIntegerField(
        default=24, choices=[(hours, f'{hours} hours') for hours in DEADLINE_REMINDER_HOUR_CHOICES],
    )
    # Badges in the sidebar for pending friend requests and unread messages.
    friend_request_alerts_enabled = models.BooleanField(default=True)
    message_alerts_enabled = models.BooleanField(default=True)

    def __str__(self):
        return self.email


class PlatformSettings(models.Model):
    """#55: settings administrators manage for the whole platform.

    There is exactly one row (see `load`), edited in the admin under
    Accounts > Platform settings. Today it holds the announcement banner shown
    to every signed-in student. It keeps who changed it last and when, so the
    admin can say so, and every change is also written to its History.
    """

    class AnnouncementLevel(models.TextChoices):
        INFO = 'info', 'Information'
        WARNING = 'warning', 'Warning'

    announcement_enabled = models.BooleanField(
        'show the announcement', default=False,
        help_text='Show the message below at the top of the app for every signed-in student.',
    )
    announcement_message = models.CharField(
        'announcement message', max_length=300, blank=True,
        help_text='Up to 300 characters. Kept when the announcement is turned off, so it can be shown again later.',
    )
    announcement_level = models.CharField(
        'announcement style', max_length=10, choices=AnnouncementLevel.choices, default=AnnouncementLevel.INFO,
        help_text='Use Warning for outages or deadlines students must not miss.',
    )
    # Set only when an administrator actually changes something; empty until then.
    updated_at = models.DateTimeField(null=True, blank=True, editable=False)
    updated_by = models.ForeignKey(
        'accounts.User', null=True, blank=True, editable=False, on_delete=models.SET_NULL, related_name='+',
    )

    class Meta:
        verbose_name = 'platform settings'
        verbose_name_plural = 'platform settings'

    def __str__(self):
        return 'Platform settings'

    def save(self, *args, **kwargs):
        # One row only: every save is a save of row 1.
        self.pk = 1
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        # Settings are changed, never removed.
        raise models.ProtectedError('Platform settings cannot be deleted.', {self})

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]

    @property
    def announcement_is_live(self):
        return bool(self.announcement_enabled and self.announcement_message.strip())
