from datetime import timedelta

from django.contrib.auth.models import Permission
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.social.models import ContentReport, FoodPost, PostComment

from .administrators import grant_administrator_access
from .models import User

PASSWORD = 'a-strong-test-password-2026'


def make_user(email, **fields):
    fields.setdefault('password', PASSWORD)
    return User.objects.create_user(username=email, email=email, **fields)


def ago(days):
    return timezone.now() - timedelta(days=days)


# Admin pages link to Django's admin CSS; see apps/accounts/test_admin.py.
@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class ActivityTestCase(TestCase):
    """#59: administrators view basic platform activity."""

    url = '/admin/activity/'

    def setUp(self):
        self.root = User.objects.create_superuser(username='root@nyu.edu', email='root@nyu.edu', password=PASSWORD)
        self.mod = make_user('mod@nyu.edu')
        grant_administrator_access(self.mod)
        self.alex = make_user('alex@nyu.edu', last_login=ago(1))
        self.sam = make_user('sam@nyu.edu', last_login=ago(20))
        self.jordan = make_user('jordan@nyu.edu')  # never signed in
        self.gone = make_user('gone@nyu.edu', is_active=False)
        User.objects.filter(pk=self.alex.pk).update(date_joined=ago(2))
        User.objects.filter(pk=self.sam.pk).update(date_joined=ago(40))
        User.objects.filter(pk=self.jordan.pk).update(date_joined=ago(100))
        User.objects.filter(pk=self.gone.pk).update(date_joined=ago(100))

        self.new_post = FoodPost.objects.create(author=self.alex, place_name='New spot', description='SECRET-POST-TEXT')
        self.old_post = FoodPost.objects.create(author=self.sam, place_name='Old spot', description='Old')
        FoodPost.objects.filter(pk=self.old_post.pk).update(created_at=ago(40))
        self.removed_post = FoodPost.objects.create(
            author=self.sam, place_name='Bad', description='Bad', removed_at=timezone.now(), removed_by=self.root, removal_reason='Spam',
        )
        FoodPost.objects.create(author=self.gone, place_name='Hidden', description='Hidden by deactivation')

        self.comment = PostComment.objects.create(post=self.new_post, author=self.sam, body='SECRET-COMMENT-TEXT')
        self.old_comment = PostComment.objects.create(post=self.new_post, author=self.alex, body='old')
        PostComment.objects.filter(pk=self.old_comment.pk).update(created_at=ago(40))
        PostComment.objects.create(post=self.new_post, author=self.sam, body='gone', removed_at=timezone.now(), removed_by=self.root)
        PostComment.objects.create(post=self.removed_post, author=self.alex, body='on a removed post')

        self.open_report = ContentReport.objects.create(reporter=self.sam, post=self.new_post, reason='spam')
        ContentReport.objects.create(reporter=self.jordan, comment=self.comment, reason='harassment')
        self.old_report = ContentReport.objects.create(reporter=self.alex, post=self.old_post, reason='spam')
        ContentReport.objects.filter(pk=self.old_report.pk).update(created_at=ago(10))
        ContentReport.objects.create(
            reporter=self.jordan, post=self.removed_post, reason='other', reviewed_at=timezone.now(), reviewed_by=self.root,
        )
        self.client.force_login(self.root)

    def get(self, query='', client=None):
        return (client or self.client).get(self.url + query)

    def signed_in_as(self, user):
        client = Client()
        client.force_login(user)
        return client

    def staff_with(self, *permissions, email='staff@nyu.edu'):
        staff = make_user(email, is_staff=True)
        staff.user_permissions.set(Permission.objects.filter(codename__in=permissions))
        return staff

    def section(self, response, key):
        return {s['key']: s for s in response.context['sections']}[key]

    def stats(self, response, key):
        return {item['label']: item['value'] for item in self.section(response, key)['stats']}


class DisplayTests(ActivityTestCase):
    def test_shows_every_category_to_a_super_administrator(self):
        response = self.get()
        self.assertEqual(response.status_code, 200)
        self.assertEqual([s['key'] for s in response.context['sections']], ['users', 'posts', 'comments', 'reports'])
        for title in ('Users', 'Posts', 'Comments', 'Reports'):
            self.assertContains(response, title)

    def test_user_counts_cover_students_only(self):
        stats = self.stats(self.get(), 'users')
        self.assertEqual(stats['Student accounts'], 4)
        self.assertEqual(stats['Active'], 3)
        self.assertEqual(stats['Deactivated'], 1)
        self.assertEqual(stats['Never signed in'], 2)  # jordan and the deactivated account
        self.assertEqual(stats['Joined in this period'], 1)
        self.assertEqual(stats['Signed in during this period'], 1)

    def test_post_counts_follow_what_students_can_see(self):
        stats = self.stats(self.get(), 'posts')
        # new + old are visible; the removed post and the deactivated author's post are not.
        self.assertEqual(stats['Visible to students'], 2)
        self.assertEqual(stats['Posted in this period'], 1)
        self.assertEqual(stats['Removed by administrators'], 1)

    def test_comment_counts_follow_what_students_can_see(self):
        stats = self.stats(self.get(), 'comments')
        # Hidden: the removed comment and the comment on a removed post.
        self.assertEqual(stats['Visible to students'], 2)
        self.assertEqual(stats['Posted in this period'], 1)
        self.assertEqual(stats['Removed by administrators'], 1)

    def test_report_counts(self):
        response = self.get()
        stats = self.stats(response, 'reports')
        self.assertEqual(stats['Open'], 3)
        self.assertEqual(stats['Open on posts'], 2)
        self.assertEqual(stats['Open on comments'], 1)
        self.assertEqual(stats['Reviewed'], 1)
        self.assertEqual(stats['Reported in this period'], 3)
        self.assertEqual(stats['Oldest open report'], '10 days old')

    def test_reports_are_broken_down_by_reason(self):
        breakdown = {i['label']: i['value'] for i in self.section(self.get(), 'reports')['breakdown']}
        self.assertEqual(breakdown, {'Spam': 1, 'Harassment or bullying': 1, 'Inappropriate content': 0, 'Something else': 1})

    def test_no_open_reports_means_nothing_needs_attention(self):
        ContentReport.objects.update(reviewed_at=timezone.now())
        response = self.get()
        self.assertEqual(self.stats(response, 'reports')['Oldest open report'], 'None')
        self.assertEqual(response.context['attention_count'], 0)
        self.assertNotContains(response, 'needs attention')

    def test_open_and_stale_reports_are_flagged(self):
        response = self.get()
        self.assertEqual(response.context['attention_count'], 2)  # open reports, and the 10 day old one
        self.assertContains(response, 'needs attention')

    def test_a_single_day_old_report_is_not_plural_or_stale(self):
        ContentReport.objects.update(reviewed_at=timezone.now())
        report = ContentReport.objects.create(reporter=self.alex, post=self.new_post, reason='other')
        ContentReport.objects.filter(pk=report.pk).update(created_at=ago(1))
        response = self.get()
        self.assertEqual(self.stats(response, 'reports')['Oldest open report'], '1 day old')
        self.assertEqual(response.context['attention_count'], 1)

    def test_only_counts_are_shown_never_what_students_wrote(self):
        response = self.get()
        for text in ('SECRET-POST-TEXT', 'SECRET-COMMENT-TEXT', 'alex@nyu.edu', 'sam@nyu.edu'):
            self.assertNotContains(response, text)


class PeriodTests(ActivityTestCase):
    def test_defaults_to_seven_days(self):
        self.assertEqual(self.get().context['days'], 7)

    def test_a_longer_period_counts_older_activity(self):
        response = self.get('?days=90')
        self.assertEqual(response.context['days'], 90)
        self.assertEqual(self.stats(response, 'users')['Joined in this period'], 2)
        self.assertEqual(self.stats(response, 'users')['Signed in during this period'], 2)
        self.assertEqual(self.stats(response, 'posts')['Posted in this period'], 2)
        self.assertEqual(self.stats(response, 'comments')['Posted in this period'], 2)
        self.assertEqual(self.stats(response, 'reports')['Reported in this period'], 4)

    def test_thirty_days(self):
        response = self.get('?days=30')
        self.assertEqual(self.stats(response, 'posts')['Posted in this period'], 1)
        self.assertEqual(self.stats(response, 'reports')['Reported in this period'], 4)

    def test_an_unknown_period_falls_back_to_the_default(self):
        for value in ('5', '0', '-7', 'abc', ''):
            self.assertEqual(self.get(f'?days={value}').context['days'], 7, value)

    def test_the_period_links_are_offered(self):
        response = self.get('?days=30')
        self.assertContains(response, '?days=7')
        self.assertContains(response, '?days=90')
        self.assertContains(response, '<strong>Last 30 days</strong>')


class LinkTests(ActivityTestCase):
    def test_every_link_opens_a_working_admin_page(self):
        response = self.get()
        urls = [item['url'] for section in response.context['sections'] for item in section['stats'] + section.get('breakdown', []) if item['url']]
        self.assertGreater(len(urls), 10)
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_the_open_reports_link_lists_the_open_reports(self):
        url = next(i['url'] for i in self.section(self.get(), 'reports')['stats'] if i['label'] == 'Open')
        self.assertEqual(self.client.get(url).context['cl'].result_count, 3)

    def test_the_deactivated_link_lists_the_deactivated_students(self):
        url = next(i['url'] for i in self.section(self.get(), 'users')['stats'] if i['label'] == 'Deactivated')
        self.assertEqual([u.email for u in self.client.get(url).context['cl'].result_list], ['gone@nyu.edu'])

    def test_links_for_administrators_stay_inside_their_permissions(self):
        response = self.get(client=self.signed_in_as(self.mod))
        for section in response.context['sections']:
            for item in section['stats']:
                if item['url']:
                    self.assertEqual(self.signed_in_as(self.mod).get(item['url']).status_code, 200, item['url'])


class AuthorizationTests(ActivityTestCase):
    def test_the_administrators_group_sees_every_category(self):
        response = self.get(client=self.signed_in_as(self.mod))
        self.assertEqual([s['key'] for s in response.context['sections']], ['users', 'posts', 'comments', 'reports'])

    def test_a_category_is_hidden_without_its_view_permission(self):
        cases = {
            'view_user': 'users', 'view_foodpost': 'posts', 'view_postcomment': 'comments', 'view_contentreport': 'reports',
        }
        for codename, key in cases.items():
            staff = self.staff_with(codename, email=f'{codename}@nyu.edu')
            response = self.get(client=self.signed_in_as(staff))
            self.assertEqual(response.status_code, 200, codename)
            self.assertEqual([s['key'] for s in response.context['sections']], [key], codename)

    def test_a_category_needs_view_not_just_any_permission(self):
        staff = self.staff_with('remove_foodpost', 'review_contentreport', 'change_user')
        self.assertEqual(self.get(client=self.signed_in_as(staff)).status_code, 403)

    def test_staff_who_may_view_nothing_get_permission_denied(self):
        staff = make_user('empty@nyu.edu', is_staff=True)
        response = self.get(client=self.signed_in_as(staff))
        self.assertEqual(response.status_code, 403)
        self.assertNotContains(response, 'Student accounts', status_code=403)

    def test_hidden_categories_do_not_leak_into_the_page(self):
        staff = self.staff_with('view_contentreport')
        response = self.get(client=self.signed_in_as(staff))
        self.assertContains(response, 'Reports')
        for hidden in ('Student accounts', 'Visible to students', 'Removed by administrators'):
            self.assertNotContains(response, hidden)

    def test_administrator_accounts_are_counted_for_super_administrators_only(self):
        self.assertIn('Administrator accounts', self.stats(self.get(), 'users'))
        self.assertEqual(self.stats(self.get(), 'users')['Administrator accounts'], 2)
        response = self.get(client=self.signed_in_as(self.mod))
        self.assertNotIn('Administrator accounts', self.stats(response, 'users'))
        self.assertNotContains(response, 'root@nyu.edu')

    def test_the_student_links_are_scoped_to_students_for_super_administrators(self):
        url = next(i['url'] for i in self.section(self.get(), 'users')['stats'] if i['label'] == 'Student accounts')
        self.assertIn('role=student', url)
        mod_url = next(i['url'] for i in self.section(self.get(client=self.signed_in_as(self.mod)), 'users')['stats'] if i['label'] == 'Student accounts')
        self.assertNotIn('role', mod_url)

    def test_the_admin_home_links_to_the_page_when_allowed(self):
        link = reverse('platform_activity')
        self.assertContains(self.client.get(reverse('admin:index')), link)
        self.assertContains(self.signed_in_as(self.mod).get(reverse('admin:index')), link)
        staff = self.staff_with('view_contentreport')
        self.assertContains(self.signed_in_as(staff).get(reverse('admin:index')), link)

    def test_the_admin_home_has_no_link_without_permission(self):
        staff = make_user('empty@nyu.edu', is_staff=True)
        self.assertNotContains(self.signed_in_as(staff).get(reverse('admin:index')), reverse('platform_activity'))

    def test_the_page_lives_at_the_expected_address(self):
        self.assertEqual(reverse('platform_activity'), '/admin/activity/')


class AccessRestrictionTests(ActivityTestCase):
    def assert_sent_to_sign_in(self, response):
        self.assertEqual(response.status_code, 302)
        self.assertIn('/admin/login/', response['Location'])

    def test_students_cannot_open_it(self):
        response = self.get(client=self.signed_in_as(self.alex))
        self.assert_sent_to_sign_in(response)
        self.assertNotIn(b'Student accounts', response.content)

    def test_students_cannot_open_any_period(self):
        for days in (7, 30, 90):
            self.assert_sent_to_sign_in(self.get(f'?days={days}', client=self.signed_in_as(self.alex)))

    def test_signed_out_visitors_are_sent_to_sign_in(self):
        self.assert_sent_to_sign_in(self.get(client=Client()))

    def test_a_deactivated_administrator_cannot_open_it(self):
        self.mod.is_active = False
        self.mod.save()
        self.assert_sent_to_sign_in(self.get(client=self.signed_in_as(self.mod)))

    def test_a_former_administrator_loses_access(self):
        client = self.signed_in_as(self.mod)
        self.assertEqual(self.get(client=client).status_code, 200)
        self.mod.is_staff = False
        self.mod.save()
        self.assert_sent_to_sign_in(self.get(client=client))

    def test_a_student_with_view_permissions_but_no_staff_flag_is_still_blocked(self):
        self.alex.user_permissions.set(Permission.objects.filter(codename__startswith='view_'))
        self.assert_sent_to_sign_in(self.get(client=self.signed_in_as(self.alex)))

    def test_the_admin_home_does_not_advertise_it_to_students(self):
        # The admin home itself is closed to students, so nothing is advertised.
        response = self.signed_in_as(self.alex).get(reverse('admin:index'))
        self.assert_sent_to_sign_in(response)
        self.assertNotIn(b'/admin/activity/', response.content)

    def test_the_page_only_reads_data(self):
        for method in ('post', 'put', 'patch', 'delete'):
            response = getattr(self.client, method)(self.url)
            self.assertEqual(response.status_code, 405, method)
        self.assertEqual(ContentReport.objects.filter(reviewed_at__isnull=True).count(), 3)
        self.assertEqual(self.client.head(self.url).status_code, 200)

    def test_viewing_the_page_changes_nothing(self):
        counts = (User.objects.count(), FoodPost.objects.count(), PostComment.objects.count(), ContentReport.objects.count())
        self.get('?days=90')
        self.assertEqual(
            counts, (User.objects.count(), FoodPost.objects.count(), PostComment.objects.count(), ContentReport.objects.count()),
        )
