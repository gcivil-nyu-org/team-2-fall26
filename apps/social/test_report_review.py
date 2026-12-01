import json

from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Group, Permission
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.administrators import ADMIN_GROUP_NAME, grant_administrator_access, revoke_administrator_access
from apps.accounts.models import User

from .models import ContentReport, FoodPost, PostComment

PASSWORD = 'a-strong-test-password-2026'
MARK = 'mark_reviewed'
REOPEN = 'mark_open'


def make_user(email, **fields):
    fields.setdefault('password', PASSWORD)
    return User.objects.create_user(username=email, email=email, **fields)


# Admin pages link to Django's admin CSS; see apps/accounts/test_admin.py.
@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class ReviewTestCase(TestCase):
    """#56: administrators review the content students reported."""

    def setUp(self):
        self.root = User.objects.create_superuser(username='root@nyu.edu', email='root@nyu.edu', password=PASSWORD)
        self.alex = make_user('alex@nyu.edu', first_name='Alex')
        self.sam = make_user('sam@nyu.edu', first_name='Sam', last_name='Lee')
        self.jordan = make_user('jordan@nyu.edu', first_name='Jordan')
        self.post = FoodPost.objects.create(
            author=self.sam, place_name="Joe's Pizza", description='Buy followers now!', cuisine='Pizza', location='7 Carmine St',
        )
        self.comment = PostComment.objects.create(post=self.post, author=self.jordan, body='Check out my crypto course')
        self.post_report = ContentReport.objects.create(
            reporter=self.alex, post=self.post, reason='spam', details='Advertising, third time this week',
        )
        self.post_report_2 = ContentReport.objects.create(reporter=self.jordan, post=self.post, reason='harassment')
        self.comment_report = ContentReport.objects.create(reporter=self.alex, comment=self.comment, reason='inappropriate')
        self.client.force_login(self.root)
        self.queue = reverse('admin:social_contentreport_changelist')

    def detail_url(self, report):
        return reverse('admin:social_contentreport_change', args=[report.pk])

    def review_url(self, report):
        return reverse('admin:social_contentreport_review', args=[report.pk])

    def reopen_url(self, report):
        return reverse('admin:social_contentreport_reopen', args=[report.pk])

    def signed_in_as(self, user):
        client = Client()
        client.force_login(user)
        return client

    def administrator(self, email='mod@nyu.edu'):
        admin_user = make_user(email)
        grant_administrator_access(admin_user)
        return admin_user

    def staff_with(self, *codenames, email='staff@nyu.edu'):
        staff = make_user(email, is_staff=True)
        staff.user_permissions.set(Permission.objects.filter(content_type__app_label='social', codename__in=codenames))
        return staff

    def run_action(self, action, reports, client=None):
        return (client or self.client).post(
            self.queue, {'action': action, '_selected_action': [r.pk for r in reports]}, follow=True,
        )

    def messages(self, response):
        return [str(message) for message in response.context['messages']]

    def history(self, report):
        return list(LogEntry.objects.filter(
            object_id=str(report.pk), content_type__model='contentreport',
        ).values_list('change_message', flat=True))

    def listed(self, **query):
        return [r.pk for r in self.client.get(self.queue, query).context['cl'].result_list]


class ViewReportsTests(ReviewTestCase):
    """AC: I can view reported content; each report names the content and the reason."""

    def test_the_queue_lists_every_report_with_its_content_author_reason_and_reporter(self):
        page = self.client.get(self.queue)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(sorted(self.listed()), sorted([self.post_report.pk, self.post_report_2.pk, self.comment_report.pk]))
        for text in (
            'Joe&#x27;s Pizza', 'Check out my crypto course', 'sam@nyu.edu', 'jordan@nyu.edu',
            'Spam', 'Harassment or bullying', 'Inappropriate content', 'alex@nyu.edu',
        ):
            self.assertContains(page, text)
        self.assertContains(page, 'Post')
        self.assertContains(page, 'Comment')

    def test_a_report_page_shows_the_full_report_and_the_content(self):
        page = self.client.get(self.detail_url(self.post_report))
        for text in (
            'Spam', 'Advertising, third time this week', 'alex@nyu.edu', 'Buy followers now!', 'Pizza', '7 Carmine St',
            'sam@nyu.edu', 'Visible', 'Open',
        ):
            self.assertContains(page, text)

    def test_a_comment_report_shows_the_comment_and_the_post_it_is_on(self):
        page = self.client.get(self.detail_url(self.comment_report))
        self.assertContains(page, 'Check out my crypto course')
        self.assertContains(page, 'On the post')
        self.assertContains(page, 'Joe&#x27;s Pizza')
        self.assertContains(page, 'jordan@nyu.edu')
        self.assertContains(page, 'Inappropriate content')

    def test_reported_text_is_escaped(self):
        evil = FoodPost.objects.create(author=self.sam, place_name='<script>alert(1)</script>', description='<b>x</b>')
        report = ContentReport.objects.create(reporter=self.alex, post=evil, reason='other')
        for url in (self.queue, self.detail_url(report)):
            page = self.client.get(url)
            self.assertNotContains(page, '<script>alert(1)</script>')
            self.assertContains(page, '&lt;script&gt;')

    def test_each_report_links_to_the_post_page_and_the_content_in_the_admin(self):
        post_page = self.client.get(self.detail_url(self.post_report))
        self.assertContains(post_page, f'/app/community/posts/{self.post.pk}')
        self.assertContains(post_page, reverse('admin:social_foodpost_change', args=[self.post.pk]))
        comment_page = self.client.get(self.detail_url(self.comment_report))
        self.assertContains(comment_page, f'/app/community/posts/{self.post.pk}')
        self.assertContains(comment_page, reverse('admin:social_postcomment_change', args=[self.comment.pk]))

    def test_repeat_reports_on_the_same_content_are_counted(self):
        counts = {r.pk: r._report_count for r in self.client.get(self.queue).context['cl'].result_list}
        self.assertEqual(counts, {self.post_report.pk: 2, self.post_report_2.pk: 2, self.comment_report.pk: 1})
        self.assertContains(self.client.get(self.detail_url(self.post_report)), 'Times reported')

    def test_reports_about_removed_content_stay_in_the_queue_and_say_so(self):
        self.post.removed_at = timezone.now()
        self.post.save()
        self.assertEqual(len(self.listed()), 3)
        self.assertContains(self.client.get(self.detail_url(self.post_report)), 'Removed')
        self.assertContains(self.client.get(self.queue), 'Removed')

    def test_the_queue_can_be_filtered_by_review_status_type_and_reason(self):
        self.run_action(MARK, [self.post_report_2])
        self.assertEqual(sorted(self.listed(review='open')), sorted([self.post_report.pk, self.comment_report.pk]))
        self.assertEqual(self.listed(review='reviewed'), [self.post_report_2.pk])
        self.assertEqual(sorted(self.listed(type='post')), sorted([self.post_report.pk, self.post_report_2.pk]))
        self.assertEqual(self.listed(type='comment'), [self.comment_report.pk])
        self.assertEqual(self.listed(reason__exact='spam'), [self.post_report.pk])

    def test_the_queue_can_be_searched(self):
        for term, expected in (
            ('followers', [self.post_report.pk, self.post_report_2.pk]),
            ('crypto', [self.comment_report.pk]),
            ('jordan@nyu.edu', [self.post_report_2.pk, self.comment_report.pk]),
            ('third time', [self.post_report.pk]),
            ('Carmine', []),
        ):
            self.assertEqual(sorted(self.listed(q=term)), sorted(expected), term)

    def test_open_reports_come_first_then_the_newest(self):
        self.run_action(MARK, [self.comment_report])
        self.assertEqual(self.listed(), [self.post_report_2.pk, self.post_report.pk, self.comment_report.pk])

    def test_the_queue_is_empty_without_reports(self):
        ContentReport.objects.all().delete()
        self.assertEqual(self.client.get(self.queue).status_code, 200)
        self.assertEqual(self.listed(), [])


class MarkReviewedTests(ReviewTestCase):
    """AC: I can mark a report as reviewed."""

    def test_marking_reports_reviewed_records_who_and_when(self):
        response = self.run_action(MARK, [self.post_report, self.comment_report])
        self.assertIn('Marked 2 reports as reviewed.', self.messages(response))
        for report in (self.post_report, self.comment_report):
            report.refresh_from_db()
            self.assertTrue(report.is_reviewed)
            self.assertEqual(report.reviewed_by, self.root)
            self.assertLess((timezone.now() - report.reviewed_at).total_seconds(), 60)
        self.post_report_2.refresh_from_db()
        self.assertFalse(self.post_report_2.is_reviewed)

    def test_a_single_report_message_is_singular(self):
        response = self.run_action(MARK, [self.post_report])
        self.assertIn('Marked 1 report as reviewed.', self.messages(response))

    def test_the_review_is_written_to_the_reports_history(self):
        self.run_action(MARK, [self.post_report])
        self.assertEqual(self.history(self.post_report), ['Marked as reviewed.'])
        self.assertContains(self.client.get(reverse('admin:social_contentreport_history', args=[self.post_report.pk])), 'Marked as reviewed.')

    def test_an_already_reviewed_report_keeps_its_original_reviewer_and_time(self):
        mod = self.administrator()
        self.run_action(MARK, [self.post_report], client=self.signed_in_as(mod))
        self.post_report.refresh_from_db()
        first = (self.post_report.reviewed_at, self.post_report.reviewed_by)
        response = self.run_action(MARK, [self.post_report])
        self.assertIn('Nothing to do: the selected reports are already reviewed.', self.messages(response))
        self.post_report.refresh_from_db()
        self.assertEqual((self.post_report.reviewed_at, self.post_report.reviewed_by), first)
        self.assertEqual(len(self.history(self.post_report)), 1)

    def test_reports_can_be_reopened(self):
        self.run_action(MARK, [self.post_report])
        response = self.run_action(REOPEN, [self.post_report])
        self.assertIn('Reopened 1 report.', self.messages(response))
        self.post_report.refresh_from_db()
        self.assertEqual((self.post_report.reviewed_at, self.post_report.reviewed_by), (None, None))
        self.assertEqual(self.history(self.post_report), ['Reopened.', 'Marked as reviewed.'])

    def test_reopening_an_open_report_does_nothing(self):
        response = self.run_action(REOPEN, [self.post_report])
        self.assertIn('Nothing to do: the selected reports are still open.', self.messages(response))
        self.assertEqual(self.history(self.post_report), [])

    def test_a_report_page_has_a_mark_reviewed_button_that_changes_to_reopen(self):
        page = self.client.get(self.detail_url(self.post_report))
        self.assertContains(page, 'Mark as reviewed')
        self.assertContains(page, self.review_url(self.post_report))
        self.assertNotContains(page, 'Reopen report')
        response = self.client.post(self.review_url(self.post_report), follow=True)
        self.assertRedirects(response, self.detail_url(self.post_report))
        self.assertIn('Marked the report as reviewed.', self.messages(response))
        self.assertContains(response, 'Reopen report')
        self.assertContains(response, 'Reviewed')
        self.assertContains(response, 'root@nyu.edu')
        self.assertNotContains(response, 'Mark as reviewed</button>')
        response = self.client.post(self.reopen_url(self.post_report), follow=True)
        self.assertIn('Reopened the report.', self.messages(response))
        self.assertContains(response, 'Mark as reviewed')

    def test_marking_twice_from_the_page_is_harmless(self):
        self.client.post(self.review_url(self.post_report))
        self.post_report.refresh_from_db()
        first = self.post_report.reviewed_at
        self.client.post(self.review_url(self.post_report))
        self.post_report.refresh_from_db()
        self.assertEqual(self.post_report.reviewed_at, first)
        self.assertEqual(len(self.history(self.post_report)), 1)

    def test_review_and_reopen_need_a_post_request(self):
        for url in (self.review_url(self.post_report), self.reopen_url(self.post_report)):
            self.assertEqual(self.client.get(url).status_code, 405)
        self.post_report.refresh_from_db()
        self.assertFalse(self.post_report.is_reviewed)

    def test_missing_reports_are_not_found(self):
        self.assertEqual(self.client.post(reverse('admin:social_contentreport_review', args=[99999])).status_code, 404)
        self.assertEqual(self.client.post('/admin/social/contentreport/abc/review/').status_code, 404)
        self.assertEqual(self.client.post(reverse('admin:social_contentreport_reopen', args=[99999])).status_code, 404)

    def test_reviewing_never_changes_the_content_or_the_students_view_of_it(self):
        self.run_action(MARK, [self.post_report, self.post_report_2, self.comment_report])
        self.post.refresh_from_db()
        self.comment.refresh_from_db()
        self.assertEqual((self.post.is_removed, self.post.description), (False, 'Buy followers now!'))
        self.assertEqual((self.comment.is_removed, self.comment.body), (False, 'Check out my crypto course'))
        client = self.signed_in_as(self.alex)
        feed = client.get(reverse('social:posts')).json()['posts']
        self.assertEqual([p['id'] for p in feed], [self.post.pk])
        self.assertTrue(feed[0]['is_reported'])

    def test_students_are_never_shown_review_details(self):
        self.run_action(MARK, [self.post_report])
        client = self.signed_in_as(self.alex)
        for url in (reverse('social:posts'), reverse('social:post', args=[self.post.pk]), reverse('social:post_comments', args=[self.post.pk])):
            body = client.get(url).content.decode()
            for secret in ('reviewed', 'root@nyu.edu', 'Marked as reviewed'):
                self.assertNotIn(secret, body)

    def test_a_reviewed_report_keeps_the_record_when_the_reviewer_leaves(self):
        mod = self.administrator()
        self.run_action(MARK, [self.post_report], client=self.signed_in_as(mod))
        mod.delete()
        self.post_report.refresh_from_db()
        self.assertTrue(self.post_report.is_reviewed)
        self.assertIsNone(self.post_report.reviewed_by)
        self.assertContains(self.client.get(self.detail_url(self.post_report)), 'Reviewed')

    def test_the_page_offers_removal_of_the_reported_content_until_it_is_removed(self):
        page = self.client.get(self.detail_url(self.post_report))
        self.assertContains(page, 'Remove this post')
        self.assertContains(page, reverse('admin:social_foodpost_remove', args=[self.post.pk]))
        self.assertContains(self.client.get(self.detail_url(self.comment_report)), 'Remove this comment')
        self.post.removed_at = timezone.now()
        self.post.save()
        self.assertNotContains(self.client.get(self.detail_url(self.post_report)), 'Remove this post')

    def test_removal_is_offered_only_to_administrators_who_can_remove(self):
        viewer = self.signed_in_as(self.staff_with('view_contentreport', 'review_contentreport', email='rev@nyu.edu'))
        self.assertNotContains(viewer.get(self.detail_url(self.post_report)), 'Remove this post')
        mod = self.signed_in_as(self.administrator())
        self.assertContains(mod.get(self.detail_url(self.post_report)), 'Remove this post')


class AccessTests(ReviewTestCase):
    """AC: only authorized administrators can access reported content."""

    def untouched(self):
        for report in (self.post_report, self.post_report_2, self.comment_report):
            report.refresh_from_db()
            self.assertFalse(report.is_reviewed)
        self.assertEqual(LogEntry.objects.filter(content_type__model='contentreport').count(), 0)

    def attempt_everything(self, client):
        client.get(self.queue)
        client.get(self.detail_url(self.post_report))
        client.post(self.queue, {'action': MARK, '_selected_action': [self.post_report.pk]})
        client.post(self.review_url(self.post_report))
        client.post(self.reopen_url(self.post_report))
        client.post(self.detail_url(self.post_report), {'reason': 'other'})
        client.post(reverse('admin:social_contentreport_delete', args=[self.post_report.pk]), {'post': 'yes'})

    def test_students_and_signed_out_visitors_cannot_see_or_review_reports(self):
        for client in (self.signed_in_as(self.alex), self.signed_in_as(self.sam), Client()):
            for url in (self.queue, self.detail_url(self.post_report), self.review_url(self.post_report)):
                response = client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn('/admin/login/', response['Location'])
            self.attempt_everything(client)
        self.untouched()

    def test_staff_without_any_report_permission_get_nothing(self):
        client = self.signed_in_as(make_user('plain@nyu.edu', is_staff=True))
        self.attempt_everything(client)
        self.assertEqual(client.get(self.queue).status_code, 403)
        self.assertEqual(client.get(self.detail_url(self.post_report)).status_code, 403)
        self.untouched()

    def test_staff_who_can_only_view_cannot_review(self):
        viewer = self.signed_in_as(self.staff_with('view_contentreport', email='viewer@nyu.edu'))
        page = viewer.get(self.queue)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'Mark selected reports as reviewed')
        self.assertNotContains(page, 'Reopen selected reports')
        detail = viewer.get(self.detail_url(self.post_report))
        self.assertEqual(detail.status_code, 200)
        self.assertNotContains(detail, 'Mark as reviewed')
        self.attempt_everything(viewer)
        self.assertEqual(viewer.post(self.review_url(self.post_report)).status_code, 403)
        self.assertEqual(viewer.post(self.reopen_url(self.post_report)).status_code, 403)
        self.untouched()

    def test_an_ordinary_administrator_can_view_and_review(self):
        mod = self.administrator()
        client = self.signed_in_as(mod)
        self.assertContains(client.get(self.queue), 'Mark selected reports as reviewed')
        self.assertContains(client.get(self.detail_url(self.post_report)), 'Mark as reviewed')
        self.run_action(MARK, [self.post_report], client=client)
        self.post_report.refresh_from_db()
        self.assertEqual(self.post_report.reviewed_by, mod)
        client.post(self.reopen_url(self.post_report))
        self.post_report.refresh_from_db()
        self.assertFalse(self.post_report.is_reviewed)

    def test_the_administrators_group_holds_the_review_permission(self):
        self.administrator()
        group = Group.objects.get(name=ADMIN_GROUP_NAME)
        self.assertTrue(group.permissions.filter(codename='review_contentreport').exists())
        self.assertTrue(group.permissions.filter(codename='view_contentreport').exists())

    def test_an_administrator_whose_access_was_revoked_loses_access(self):
        mod = self.administrator()
        client = self.signed_in_as(mod)
        revoke_administrator_access(mod)
        self.attempt_everything(client)
        self.assertEqual(client.get(self.queue).status_code, 302)
        self.untouched()

    def test_a_deactivated_administrator_cannot_review(self):
        mod = self.administrator()
        client = self.signed_in_as(mod)
        User.objects.filter(pk=mod.pk).update(is_active=False)
        self.attempt_everything(client)
        self.untouched()

    def test_nobody_adds_edits_or_deletes_reports_in_the_admin(self):
        self.assertEqual(self.client.get(reverse('admin:social_contentreport_add')).status_code, 403)
        self.assertEqual(self.client.get(reverse('admin:social_contentreport_delete', args=[self.post_report.pk])).status_code, 403)
        self.client.post(self.detail_url(self.post_report), {'reason': 'other', 'details': 'changed'})
        self.client.post(self.queue, {'action': 'delete_selected', '_selected_action': [self.post_report.pk], 'post': 'yes'})
        self.post_report.refresh_from_db()
        self.assertEqual((self.post_report.reason, self.post_report.details), ('spam', 'Advertising, third time this week'))
        self.assertNotContains(self.client.get(self.queue), 'Delete selected')

    def test_students_can_still_report_and_nothing_about_reporting_changed(self):
        fresh = FoodPost.objects.create(author=self.jordan, place_name='Fresh', description='New')
        response = self.signed_in_as(self.alex).post(
            reverse('social:post_report', args=[fresh.pk]), json.dumps({'reason': 'other'}), content_type='application/json',
        )
        self.assertEqual(response.status_code, 201)
        report = ContentReport.objects.get(post=fresh)
        self.assertFalse(report.is_reviewed)
        self.assertIn(report.pk, self.listed(review='open'))


class RemovalAndReportsTests(ReviewTestCase):
    """Removing reported content (#57) takes its reports out of the open queue."""

    def remove_post(self, client=None):
        return (client or self.client).post(
            reverse('admin:social_foodpost_changelist'),
            {'action': 'remove_posts', '_selected_action': [self.post.pk], 'confirm': 'yes', 'reason': 'Spam.'},
            follow=True,
        )

    def test_removing_a_post_marks_its_open_reports_reviewed(self):
        response = self.remove_post()
        for report in (self.post_report, self.post_report_2):
            report.refresh_from_db()
            self.assertTrue(report.is_reviewed)
            self.assertEqual(report.reviewed_by, self.root)
            self.assertEqual(self.history(report), ['Marked as reviewed (the post was removed).'])
        self.assertIn('Marked 2 open reports about it as reviewed.', self.messages(response))
        self.assertEqual(sorted(self.listed(review='open')), [self.comment_report.pk])

    def test_removing_a_comment_marks_only_its_reports_reviewed(self):
        response = self.client.post(
            reverse('admin:social_postcomment_changelist'),
            {'action': 'remove_comments', '_selected_action': [self.comment.pk], 'confirm': 'yes', 'reason': 'Spam.'}, follow=True,
        )
        self.comment_report.refresh_from_db()
        self.assertTrue(self.comment_report.is_reviewed)
        self.assertIn('Marked 1 open report about it as reviewed.', self.messages(response))
        self.post_report.refresh_from_db()
        self.assertFalse(self.post_report.is_reviewed)

    def test_a_report_that_was_already_reviewed_keeps_its_reviewer(self):
        mod = self.administrator()
        self.run_action(MARK, [self.post_report], client=self.signed_in_as(mod))
        self.post_report.refresh_from_db()
        first = (self.post_report.reviewed_at, self.post_report.reviewed_by)
        response = self.remove_post()
        self.post_report.refresh_from_db()
        self.assertEqual((self.post_report.reviewed_at, self.post_report.reviewed_by), first)
        self.assertIn('Marked 1 open report about it as reviewed.', self.messages(response))

    def test_removing_content_nobody_reported_adds_no_report_message(self):
        quiet = FoodPost.objects.create(author=self.sam, place_name='Quiet', description='Fine')
        response = self.client.post(
            reverse('admin:social_foodpost_changelist'),
            {'action': 'remove_posts', '_selected_action': [quiet.pk], 'confirm': 'yes', 'reason': 'Test.'}, follow=True,
        )
        self.assertFalse(any('open report' in message for message in self.messages(response)))

    def test_restoring_the_content_does_not_reopen_the_reports(self):
        self.remove_post()
        self.client.post(reverse('admin:social_foodpost_changelist'), {'action': 'restore_posts', '_selected_action': [self.post.pk]})
        self.post_report.refresh_from_db()
        self.assertTrue(self.post_report.is_reviewed)
        self.assertContains(self.client.get(self.detail_url(self.post_report)), 'Reopen report')

    def test_an_administrator_removing_from_the_report_page_closes_the_report(self):
        mod = self.administrator()
        client = self.signed_in_as(mod)
        page = client.get(self.detail_url(self.post_report))
        self.assertContains(page, reverse('admin:social_foodpost_remove', args=[self.post.pk]))
        client.post(reverse('admin:social_foodpost_remove', args=[self.post.pk]), {'confirm': 'yes', 'reason': 'Spam.'})
        self.post_report.refresh_from_db()
        self.assertEqual(self.post_report.reviewed_by, mod)

    def test_a_comment_on_a_removed_post_is_marked_hidden_in_the_queue(self):
        self.assertContains(self.client.get(self.detail_url(self.comment_report)), 'Visible')
        self.remove_post()
        page = self.client.get(self.detail_url(self.comment_report))
        self.assertContains(page, 'Hidden (post removed)')
        self.assertContains(self.client.get(self.queue), 'Hidden (post removed)')


class EdgeCaseTests(ReviewTestCase):
    def test_a_missing_report_page_goes_back_to_the_list_not_an_error(self):
        for path in ('/admin/social/contentreport/99999/change/', '/admin/social/contentreport/abc/change/'):
            response = self.client.get(path)
            self.assertIn(response.status_code, (302, 404))

    def test_restoring_content_that_is_not_removed_changes_nothing(self):
        response = self.client.post(reverse('admin:social_foodpost_restore', args=[self.post.pk]), follow=True)
        self.assertEqual(response.status_code, 200)
        self.post.refresh_from_db()
        self.assertFalse(self.post.is_removed)
        self.assertEqual(LogEntry.objects.filter(content_type__model='foodpost').count(), 0)
