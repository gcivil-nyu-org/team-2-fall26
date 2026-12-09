import json
from datetime import timedelta

from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Permission
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.administrators import grant_administrator_access
from apps.accounts.models import User

from .models import ContentReport, DirectMessage, FoodPost, FriendRequest, PostComment, SavedPost
from .views import REMOVAL_NOTICE_DAYS

PASSWORD = 'a-strong-test-password-2026'
REMOVE = 'remove_posts'
RESTORE = 'restore_posts'


def make_user(email, **fields):
    fields.setdefault('password', PASSWORD)
    return User.objects.create_user(username=email, email=email, **fields)


# Admin pages link to Django's admin CSS; tests use the plain static storage so
# they don't need `collectstatic` first (same as the account admin tests).
@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class ModerationTestCase(TestCase):
    """#57: administrators remove community posts that break the guidelines."""

    def setUp(self):
        self.root = User.objects.create_superuser(username='root@nyu.edu', email='root@nyu.edu', password=PASSWORD)
        self.sam = make_user('sam@nyu.edu', first_name='Sam', last_name='Lee')
        self.kim = make_user('kim@nyu.edu', first_name='Kim', last_name='Park')
        self.lee = make_user('lee@nyu.edu', first_name='Lee')
        self.good = FoodPost.objects.create(author=self.kim, place_name='Katz\'s', description='Pastrami.')
        self.bad = FoodPost.objects.create(author=self.sam, place_name='Spam Place', description='Buy followers now!')
        self.client.force_login(self.root)
        self.changelist = reverse('admin:social_foodpost_changelist')

    def change_url(self, post):
        return reverse('admin:social_foodpost_change', args=[post.pk])

    def remove_url(self, post):
        return reverse('admin:social_foodpost_remove', args=[post.pk])

    def restore_url(self, post):
        return reverse('admin:social_foodpost_restore', args=[post.pk])

    def post_url(self, post):
        return reverse('social:post', args=[post.pk])

    def signed_in_as(self, user):
        client = Client()
        client.force_login(user)
        return client

    def administrator(self, email='mod@nyu.edu'):
        # An ordinary administrator granted access the normal way (#60).
        admin_user = make_user(email)
        grant_administrator_access(admin_user)
        return admin_user

    def staff_with(self, *codenames, email='staff@nyu.edu'):
        staff = make_user(email, is_staff=True)
        staff.user_permissions.set(Permission.objects.filter(content_type__app_label='social', codename__in=codenames))
        return staff

    def start_removal(self, posts, client=None):
        # Step one: choose the action. It must only ask for confirmation.
        return (client or self.client).post(
            self.changelist, {'action': REMOVE, '_selected_action': [post.pk for post in posts]},
        )

    def confirm_removal(self, posts, reason='Breaks the guidelines.', client=None, **extra):
        return (client or self.client).post(
            self.changelist,
            {'action': REMOVE, '_selected_action': [post.pk for post in posts], 'confirm': 'yes', 'reason': reason, **extra},
            follow=True,
        )

    def remove(self, *posts, reason='Breaks the guidelines.'):
        self.confirm_removal(posts, reason)
        for post in posts:
            post.refresh_from_db()

    def messages(self, response):
        return [str(message) for message in response.context['messages']]

    def history(self, post):
        return list(LogEntry.objects.filter(object_id=str(post.pk)).values_list('change_message', flat=True))

    def feed_ids(self, viewer=None):
        client = self.signed_in_as(viewer or self.lee)
        return [post['id'] for post in client.get(reverse('social:posts')).json()['posts']]


class RemovePostTests(ModerationTestCase):
    """AC: I can remove a post, and the system asks me to confirm first."""

    def test_choosing_remove_only_asks_for_confirmation(self):
        response = self.start_removal([self.bad])
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'admin/social/removal/confirmation.html')
        self.assertContains(response, 'Spam Place')
        self.assertContains(response, 'sam@nyu.edu')
        self.assertContains(response, 'Reason for removal')
        self.assertContains(response, 'No, take me back')
        self.bad.refresh_from_db()
        self.assertFalse(self.bad.is_removed)
        self.assertEqual(self.history(self.bad), [])
        self.assertIn(self.bad.pk, self.feed_ids())

    def test_the_confirmation_lists_every_selected_post(self):
        response = self.start_removal([self.bad, self.good])
        self.assertContains(response, 'Spam Place')
        self.assertContains(response, 'Katz')
        self.assertContains(response, 'these posts')

    def test_confirming_with_a_reason_removes_the_post(self):
        response = self.confirm_removal([self.bad], 'Spam.')
        self.bad.refresh_from_db()
        self.assertTrue(self.bad.is_removed)
        self.assertEqual(self.bad.removed_by, self.root)
        self.assertEqual(self.bad.removal_reason, 'Spam.')
        self.assertIn('Removed 1 post. It no longer appears in the community.', self.messages(response))

    def test_confirming_without_a_reason_removes_nothing_and_asks_again(self):
        for reason in ('', '   '):
            response = self.confirm_removal([self.bad], reason)
            self.assertContains(response, 'Say why this is being removed')
            self.assertTemplateUsed(response, 'admin/social/removal/confirmation.html')
        self.bad.refresh_from_db()
        self.assertFalse(self.bad.is_removed)

    def test_a_reason_over_300_characters_is_refused(self):
        response = self.confirm_removal([self.bad], 'x' * 301)
        self.assertContains(response, 'The reason must be 300 characters or fewer.')
        self.bad.refresh_from_db()
        self.assertFalse(self.bad.is_removed)

    def test_the_reason_is_trimmed(self):
        self.remove(self.bad, reason='   Spam.   ')
        self.assertEqual(self.bad.removal_reason, 'Spam.')

    def test_several_posts_can_be_removed_at_once(self):
        response = self.confirm_removal([self.bad, self.good], 'Cleaning up.')
        self.assertTrue(FoodPost.objects.filter(pk__in=[self.bad.pk, self.good.pk], removed_at__isnull=False).count() == 2)
        self.assertIn('Removed 2 posts. They no longer appear in the community.', self.messages(response))

    def test_only_the_selected_posts_are_removed(self):
        self.remove(self.bad)
        self.good.refresh_from_db()
        self.assertFalse(self.good.is_removed)

    def test_an_already_removed_post_is_not_removed_twice(self):
        self.remove(self.bad, reason='First.')
        first_time = self.bad.removed_at
        response = self.start_removal([self.bad])
        self.assertTrue(any('already removed' in m for m in self.messages(self.client.get(self.changelist))) or response.status_code == 302)
        self.bad.refresh_from_db()
        self.assertEqual((self.bad.removed_at, self.bad.removal_reason), (first_time, 'First.'))

    def test_post_text_is_escaped_on_the_confirmation_page(self):
        evil = FoodPost.objects.create(author=self.sam, place_name='<script>alert(1)</script>', description='<b>x</b>')
        response = self.start_removal([evil])
        self.assertNotContains(response, '<script>alert(1)</script>')
        self.assertContains(response, '&lt;script&gt;')

    def test_the_post_page_has_a_remove_button_that_asks_to_confirm_first(self):
        page = self.client.get(self.change_url(self.bad))
        self.assertContains(page, 'Remove post')
        self.assertContains(page, self.remove_url(self.bad))
        confirm = self.client.get(self.remove_url(self.bad))
        self.assertTemplateUsed(confirm, 'admin/social/removal/confirmation.html')
        self.assertContains(confirm, 'Spam Place')
        self.bad.refresh_from_db()
        self.assertFalse(self.bad.is_removed)

    def test_confirming_from_the_post_page_removes_it_and_returns_to_the_post(self):
        response = self.client.post(self.remove_url(self.bad), {'confirm': 'yes', 'reason': 'Spam.'})
        self.assertRedirects(response, self.change_url(self.bad))
        self.bad.refresh_from_db()
        self.assertTrue(self.bad.is_removed)
        self.assertEqual((self.bad.removed_by, self.bad.removal_reason), (self.root, 'Spam.'))

    def test_posting_the_remove_page_without_confirming_removes_nothing(self):
        self.client.post(self.remove_url(self.bad), {'reason': 'Spam.'})
        self.bad.refresh_from_db()
        self.assertFalse(self.bad.is_removed)

    def test_removing_from_the_post_page_needs_a_reason_too(self):
        response = self.client.post(self.remove_url(self.bad), {'confirm': 'yes', 'reason': ''})
        self.assertContains(response, 'Say why this is being removed')
        self.bad.refresh_from_db()
        self.assertFalse(self.bad.is_removed)

    def test_removing_a_removed_post_from_its_page_just_says_so(self):
        self.remove(self.bad)
        response = self.client.get(self.remove_url(self.bad), follow=True)
        self.assertIn('This post is already removed.', self.messages(response))

    def test_a_missing_post_is_not_found(self):
        self.assertEqual(self.client.get(reverse('admin:social_foodpost_remove', args=[99999])).status_code, 404)
        self.assertEqual(self.client.get('/admin/social/foodpost/abc/remove/').status_code, 404)


class FeedVisibilityTests(ModerationTestCase):
    """AC: removed content no longer appears in the community feed."""

    def setUp(self):
        super().setUp()
        self.remove(self.bad)

    def test_a_removed_post_is_not_in_the_feed(self):
        self.assertEqual(self.feed_ids(), [self.good.pk])

    def test_a_removed_post_is_hidden_from_its_own_author_too(self):
        self.assertEqual(self.feed_ids(self.sam), [self.good.pk])

    def test_a_removed_post_cannot_be_opened(self):
        self.assertEqual(self.signed_in_as(self.lee).get(self.post_url(self.bad)).status_code, 404)
        self.assertEqual(self.signed_in_as(self.lee).get(self.post_url(self.good)).status_code, 200)

    def test_a_removed_post_cannot_be_saved_or_shared(self):
        FriendRequest.objects.create(sender=self.lee, recipient=self.kim).accept()
        client = self.signed_in_as(self.lee)
        self.assertEqual(client.put(reverse('social:post_save', args=[self.bad.pk])).status_code, 404)
        shared = client.post(
            reverse('social:post_share', args=[self.bad.pk]),
            json.dumps({'friend_id': self.kim.pk}), content_type='application/json',
        )
        self.assertEqual(shared.status_code, 404)

    def test_a_removed_post_cannot_be_liked_commented_on_or_reported(self):
        client = self.signed_in_as(self.lee)
        self.assertEqual(client.put(reverse('social:post_like', args=[self.bad.pk])).status_code, 404)
        self.assertEqual(client.post(
            reverse('social:post_comments', args=[self.bad.pk]), json.dumps({'body': 'hi'}), content_type='application/json',
        ).status_code, 404)
        self.assertEqual(client.post(
            reverse('social:post_report', args=[self.bad.pk]), json.dumps({'reason': 'spam'}), content_type='application/json',
        ).status_code, 404)
        self.assertFalse(ContentReport.objects.exists())

    def test_a_removed_post_leaves_everyones_saved_list(self):
        other = FoodPost.objects.create(author=self.sam, place_name='Saved earlier', description='Fine.')
        SavedPost.objects.create(user=self.lee, post=other)
        self.remove(other)
        saved = self.signed_in_as(self.lee).get(reverse('social:saved_posts')).json()['posts']
        self.assertEqual(saved, [])

    def test_a_removed_post_that_was_shared_shows_as_no_longer_available(self):
        FriendRequest.objects.create(sender=self.lee, recipient=self.kim).accept()
        shared = FoodPost.objects.create(author=self.sam, place_name='Shared one', description='Hello.')
        DirectMessage.objects.create(sender=self.lee, recipient=self.kim, body='try this', shared_post=shared, shares_post=True)
        client = self.signed_in_as(self.kim)
        card = client.get(reverse('social:conversation', args=[self.lee.pk])).json()['messages'][0]['shared_post']
        self.assertTrue(card['available'])
        self.remove(shared)
        card = client.get(reverse('social:conversation', args=[self.lee.pk])).json()['messages'][0]
        self.assertEqual(card['shared_post'], {'available': False})
        self.assertEqual(card['body'], 'try this')

    def test_the_removed_posts_content_is_nowhere_in_the_feed_response(self):
        body = self.signed_in_as(self.lee).get(reverse('social:posts')).content.decode()
        self.assertNotIn('Spam Place', body)
        self.assertNotIn('Buy followers now', body)

    def test_restoring_a_post_brings_it_back_everywhere(self):
        FriendRequest.objects.create(sender=self.lee, recipient=self.kim).accept()
        SavedPost.objects.create(user=self.lee, post=self.bad)
        DirectMessage.objects.create(sender=self.lee, recipient=self.kim, body='', shared_post=self.bad, shares_post=True)
        self.client.post(self.changelist, {'action': RESTORE, '_selected_action': [self.bad.pk]})
        self.assertIn(self.bad.pk, self.feed_ids())
        client = self.signed_in_as(self.lee)
        self.assertEqual(client.get(self.post_url(self.bad)).status_code, 200)
        self.assertEqual([p['id'] for p in client.get(reverse('social:saved_posts')).json()['posts']], [self.bad.pk])
        card = self.signed_in_as(self.kim).get(reverse('social:conversation', args=[self.lee.pk])).json()['messages'][0]
        self.assertTrue(card['shared_post']['available'])

    def test_removal_details_are_never_sent_to_students_even_after_a_restore(self):
        self.remove(self.good, reason='Private note for admins.')
        self.client.post(self.changelist, {'action': RESTORE, '_selected_action': [self.good.pk]})
        comment = PostComment.objects.create(post=self.good, author=self.sam, body='Hello')
        for url in (reverse('social:posts'), self.post_url(self.good), reverse('social:post_comments', args=[self.good.pk])):
            body = self.signed_in_as(self.lee).get(url).content.decode()
            for secret in ('removed_at', 'removed_by', 'removal_reason', 'Private note', 'root@nyu.edu'):
                self.assertNotIn(secret, body)
        self.assertEqual(comment.removed_at, None)

    def test_removal_stays_after_refreshing_and_for_a_new_session(self):
        self.client.get(self.changelist)
        self.assertEqual(self.feed_ids(), [self.good.pk])
        self.bad.refresh_from_db()
        self.assertTrue(self.bad.is_removed)

    def test_the_post_is_kept_in_the_database(self):
        self.assertTrue(FoodPost.objects.filter(pk=self.bad.pk).exists())


class RecordTests(ModerationTestCase):
    """AC: the removal action is recorded for administrative purposes."""

    def test_the_post_records_who_removed_it_when_and_why(self):
        self.remove(self.bad, reason='Advertising.')
        self.assertEqual(self.bad.removed_by, self.root)
        self.assertEqual(self.bad.removal_reason, 'Advertising.')
        self.assertIsNotNone(self.bad.removed_at)

    def test_the_removal_is_written_to_the_posts_history(self):
        self.remove(self.bad, reason='Advertising.')
        self.assertEqual(self.history(self.bad), ['Removed post. Reason: Advertising.'])
        page = self.client.get(reverse('admin:social_foodpost_history', args=[self.bad.pk]))
        self.assertContains(page, 'Removed post. Reason: Advertising.')
        self.assertContains(page, 'root@nyu.edu')

    def test_the_removal_details_show_on_the_post_page(self):
        self.remove(self.bad, reason='Advertising.')
        page = self.client.get(self.change_url(self.bad))
        self.assertContains(page, 'Advertising.')
        self.assertContains(page, 'root@nyu.edu')
        self.assertContains(page, 'Restore post')
        self.assertNotContains(page, 'Remove post')

    def test_restoring_is_recorded_and_clears_the_current_removal(self):
        self.remove(self.bad, reason='Advertising.')
        response = self.client.post(self.changelist, {'action': RESTORE, '_selected_action': [self.bad.pk]}, follow=True)
        self.bad.refresh_from_db()
        self.assertFalse(self.bad.is_removed)
        self.assertEqual((self.bad.removed_by, self.bad.removal_reason), (None, ''))
        self.assertIn('Restored 1 post.', self.messages(response))
        self.assertEqual(self.history(self.bad), ['Restored post.', 'Removed post. Reason: Advertising.'])

    def test_restoring_from_the_post_page(self):
        self.remove(self.bad)
        response = self.client.post(self.restore_url(self.bad), follow=True)
        self.assertRedirects(response, self.change_url(self.bad))
        self.bad.refresh_from_db()
        self.assertFalse(self.bad.is_removed)
        self.assertIn('Restored the post. It shows in the community again.', self.messages(response))

    def test_restoring_needs_a_post_request(self):
        self.remove(self.bad)
        self.assertEqual(self.client.get(self.restore_url(self.bad)).status_code, 405)
        self.bad.refresh_from_db()
        self.assertTrue(self.bad.is_removed)

    def test_restoring_a_visible_post_does_nothing(self):
        response = self.client.post(self.changelist, {'action': RESTORE, '_selected_action': [self.good.pk]}, follow=True)
        self.assertIn('Nothing to restore: the selected posts are not removed.', self.messages(response))
        self.assertEqual(self.history(self.good), [])

    def test_the_list_shows_each_posts_status_and_can_filter_removed_posts(self):
        self.remove(self.bad)
        listed = lambda **q: {p.pk for p in self.client.get(self.changelist, q).context['cl'].result_list}
        self.assertEqual(listed(), {self.good.pk, self.bad.pk})
        self.assertEqual(listed(status='removed'), {self.bad.pk})
        self.assertEqual(listed(status='visible'), {self.good.pk})
        html = self.client.get(self.changelist).content.decode()
        self.assertIn('Removed', html)
        self.assertIn('Visible', html)

    def test_posts_can_be_found_by_place_author_or_text(self):
        for term, expected in (('Spam', {self.bad.pk}), ('kim@nyu.edu', {self.good.pk}), ('followers', {self.bad.pk})):
            found = {p.pk for p in self.client.get(self.changelist, {'q': term}).context['cl'].result_list}
            self.assertEqual(found, expected, term)

    def test_the_record_survives_the_removing_administrator_leaving(self):
        mod = self.administrator()
        self.confirm_removal([self.bad], 'Spam.', client=self.signed_in_as(mod))
        mod.delete()
        self.bad.refresh_from_db()
        self.assertTrue(self.bad.is_removed)
        self.assertIsNone(self.bad.removed_by)
        self.assertEqual(self.bad.removal_reason, 'Spam.')


class AuthorizationTests(ModerationTestCase):
    """AC: students without administrator access cannot remove other users' content."""

    def assert_untouched(self):
        for post in (self.bad, self.good):
            post.refresh_from_db()
            self.assertFalse(post.is_removed)
        self.assertEqual(self.history(self.bad), [])

    def attempt_everything(self, client):
        client.get(self.changelist)
        client.post(self.changelist, {'action': REMOVE, '_selected_action': [self.bad.pk], 'confirm': 'yes', 'reason': 'x'})
        client.post(self.remove_url(self.bad), {'confirm': 'yes', 'reason': 'x'})
        client.post(self.restore_url(self.bad))
        client.post(self.change_url(self.bad), {'place_name': 'Hacked'})
        client.post(reverse('admin:social_foodpost_delete', args=[self.bad.pk]), {'post': 'yes'})

    def test_a_student_cannot_remove_anyones_post(self):
        client = self.signed_in_as(self.kim)
        self.attempt_everything(client)
        self.assert_untouched()
        for url in (self.changelist, self.remove_url(self.bad), self.change_url(self.bad)):
            response = client.get(url)
            self.assertEqual(response.status_code, 302)
            self.assertIn('/admin/login/', response['Location'])

    def test_a_student_cannot_remove_their_own_post_either(self):
        client = self.signed_in_as(self.sam)
        self.attempt_everything(client)
        self.assert_untouched()

    def test_signed_out_visitors_cannot_remove_posts(self):
        self.attempt_everything(Client())
        self.assert_untouched()

    def test_a_student_cannot_delete_or_edit_someone_elses_post_through_the_api(self):
        client = self.signed_in_as(self.kim)
        url = self.post_url(self.bad)
        for method in (client.delete, client.patch):
            self.assertEqual(method(url).status_code, 404)
        for method in (client.put, client.post):
            self.assertEqual(method(url).status_code, 405)
        self.assert_untouched()
        self.assertTrue(FoodPost.objects.filter(pk=self.bad.pk).exists())

    def test_the_author_of_a_removed_post_cannot_delete_or_edit_it_to_erase_the_record(self):
        self.remove(self.bad, reason='Spam.')
        client = self.signed_in_as(self.sam)
        self.assertEqual(client.delete(self.post_url(self.bad)).status_code, 404)
        self.assertEqual(client.patch(self.post_url(self.bad), json.dumps({'place_name': 'x'}), content_type='application/json').status_code, 404)
        self.bad.refresh_from_db()
        self.assertEqual((self.bad.is_removed, self.bad.removal_reason, self.bad.place_name), (True, 'Spam.', 'Spam Place'))

    def test_staff_without_the_removal_permission_cannot_remove_or_restore(self):
        for staff in (make_user('nopower@nyu.edu', is_staff=True), self.staff_with('view_foodpost', email='viewer@nyu.edu')):
            client = self.signed_in_as(staff)
            self.attempt_everything(client)
            self.assert_untouched()
        viewer = self.signed_in_as(User.objects.get(email='viewer@nyu.edu'))
        self.assertEqual(viewer.get(self.remove_url(self.bad)).status_code, 403)
        self.assertEqual(viewer.post(self.restore_url(self.bad)).status_code, 403)

    def test_view_only_staff_can_look_but_are_not_offered_removal(self):
        viewer = self.signed_in_as(self.staff_with('view_foodpost'))
        page = viewer.get(self.changelist)
        self.assertEqual(page.status_code, 200)
        html = page.content.decode()
        self.assertNotIn('Remove selected posts', html)
        self.assertNotIn('Restore selected posts', html)
        self.assertNotIn('Remove post', viewer.get(self.change_url(self.bad)).content.decode())

    def test_an_ordinary_administrator_can_remove_and_restore(self):
        client = self.signed_in_as(self.administrator())
        self.assertContains(client.get(self.changelist), 'Remove selected posts')
        self.confirm_removal([self.bad], 'Spam.', client=client)
        self.bad.refresh_from_db()
        self.assertTrue(self.bad.is_removed)
        self.assertEqual(self.bad.removed_by.email, 'mod@nyu.edu')
        client.post(self.restore_url(self.bad))
        self.bad.refresh_from_db()
        self.assertFalse(self.bad.is_removed)

    def test_an_administrator_whose_access_was_revoked_can_no_longer_remove(self):
        mod = self.administrator()
        client = self.signed_in_as(mod)
        from apps.accounts.administrators import revoke_administrator_access
        revoke_administrator_access(mod)
        self.attempt_everything(client)
        self.assert_untouched()

    def test_a_deactivated_administrator_cannot_remove(self):
        mod = self.administrator()
        client = self.signed_in_as(mod)
        User.objects.filter(pk=mod.pk).update(is_active=False)
        self.attempt_everything(client)
        self.assert_untouched()

    def test_nobody_edits_or_deletes_posts_in_the_admin_not_even_a_super_administrator(self):
        self.client.post(self.change_url(self.bad), {'place_name': 'Hacked', 'description': 'x'})
        self.assertEqual(self.client.get(reverse('admin:social_foodpost_delete', args=[self.bad.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse('admin:social_foodpost_add')).status_code, 403)
        self.client.post(self.changelist, {'action': 'delete_selected', '_selected_action': [self.bad.pk], 'post': 'yes'})
        self.bad.refresh_from_db()
        self.assertEqual(self.bad.place_name, 'Spam Place')
        self.assertNotContains(self.client.get(self.changelist), 'Delete selected')

    def test_a_removal_cannot_be_forged_for_a_post_the_admin_did_not_select(self):
        self.confirm_removal([self.bad], 'Spam.')
        self.good.refresh_from_db()
        self.assertFalse(self.good.is_removed)


class CommentModerationTestCase(ModerationTestCase):
    def setUp(self):
        super().setUp()
        self.nice = PostComment.objects.create(post=self.good, author=self.lee, body='Looks great!')
        self.rude = PostComment.objects.create(post=self.good, author=self.sam, body='You are all idiots')
        self.comments_changelist = reverse('admin:social_postcomment_changelist')

    def comment_change_url(self, comment):
        return reverse('admin:social_postcomment_change', args=[comment.pk])

    def comment_remove_url(self, comment):
        return reverse('admin:social_postcomment_remove', args=[comment.pk])

    def comment_restore_url(self, comment):
        return reverse('admin:social_postcomment_restore', args=[comment.pk])

    def confirm_comment_removal(self, comments, reason='Abusive.', client=None):
        return (client or self.client).post(
            self.comments_changelist,
            {'action': 'remove_comments', '_selected_action': [c.pk for c in comments], 'confirm': 'yes', 'reason': reason},
            follow=True,
        )

    def remove_comment(self, comment, reason='Abusive.'):
        self.confirm_comment_removal([comment], reason)
        comment.refresh_from_db()

    def comment_ids(self, post, viewer=None):
        client = self.signed_in_as(viewer or self.kim)
        return [c['id'] for c in client.get(reverse('social:post_comments', args=[post.pk])).json()['comments']]

    def comment_count(self, post, viewer=None):
        client = self.signed_in_as(viewer or self.kim)
        return client.get(self.post_url(post)).json()['post']['comment_count']

    def comment_history(self, comment):
        return list(LogEntry.objects.filter(
            object_id=str(comment.pk), content_type__model='postcomment',
        ).values_list('change_message', flat=True))


class RemoveCommentTests(CommentModerationTestCase):
    """AC: I can remove a comment that violates the guidelines, after confirming."""

    def test_choosing_remove_only_asks_for_confirmation(self):
        response = self.client.post(self.comments_changelist, {'action': 'remove_comments', '_selected_action': [self.rude.pk]})
        self.assertTemplateUsed(response, 'admin/social/removal/confirmation.html')
        self.assertContains(response, 'You are all idiots')
        self.assertContains(response, 'Comment on Katz')
        self.assertContains(response, 'sam@nyu.edu')
        self.assertContains(response, 'No, take me back')
        self.rude.refresh_from_db()
        self.assertFalse(self.rude.is_removed)
        self.assertIn(self.rude.pk, self.comment_ids(self.good))

    def test_confirming_with_a_reason_removes_the_comment_and_records_it(self):
        response = self.confirm_comment_removal([self.rude], 'Abusive.')
        self.rude.refresh_from_db()
        self.assertTrue(self.rude.is_removed)
        self.assertEqual((self.rude.removed_by, self.rude.removal_reason), (self.root, 'Abusive.'))
        self.assertIn('Removed 1 comment. It no longer appears in the community.', self.messages(response))
        self.assertEqual(self.comment_history(self.rude), ['Removed comment. Reason: Abusive.'])
        self.nice.refresh_from_db()
        self.assertFalse(self.nice.is_removed)

    def test_a_reason_is_required_and_limited(self):
        for reason, message in (('', 'Say why this is being removed'), ('x' * 301, '300 characters or fewer')):
            response = self.confirm_comment_removal([self.rude], reason)
            self.assertContains(response, message)
        self.rude.refresh_from_db()
        self.assertFalse(self.rude.is_removed)

    def test_several_comments_can_be_removed_at_once(self):
        response = self.confirm_comment_removal([self.rude, self.nice], 'Cleanup.')
        self.assertEqual(PostComment.objects.filter(removed_at__isnull=False).count(), 2)
        self.assertIn('Removed 2 comments. They no longer appear in the community.', self.messages(response))

    def test_removing_from_the_comment_page_asks_first(self):
        page = self.client.get(self.comment_change_url(self.rude))
        self.assertContains(page, 'Remove comment')
        confirm = self.client.get(self.comment_remove_url(self.rude))
        self.assertTemplateUsed(confirm, 'admin/social/removal/confirmation.html')
        self.rude.refresh_from_db()
        self.assertFalse(self.rude.is_removed)
        response = self.client.post(self.comment_remove_url(self.rude), {'confirm': 'yes', 'reason': 'Abusive.'})
        self.assertRedirects(response, self.comment_change_url(self.rude))
        self.rude.refresh_from_db()
        self.assertTrue(self.rude.is_removed)

    def test_an_already_removed_comment_is_not_removed_twice(self):
        self.remove_comment(self.rude, 'First.')
        first_time = self.rude.removed_at
        response = self.client.get(self.comment_remove_url(self.rude), follow=True)
        self.assertIn('This comment is already removed.', self.messages(response))
        self.client.post(self.comments_changelist, {'action': 'remove_comments', '_selected_action': [self.rude.pk]})
        self.rude.refresh_from_db()
        self.assertEqual((self.rude.removed_at, self.rude.removal_reason), (first_time, 'First.'))

    def test_comment_text_is_escaped_on_the_confirmation_page(self):
        evil = PostComment.objects.create(post=self.good, author=self.sam, body='<script>alert(1)</script>')
        response = self.client.post(self.comments_changelist, {'action': 'remove_comments', '_selected_action': [evil.pk]})
        self.assertNotContains(response, '<script>alert(1)</script>')
        self.assertContains(response, '&lt;script&gt;')

    def test_the_record_survives_the_removing_administrator_leaving(self):
        mod = self.administrator()
        self.confirm_comment_removal([self.rude], 'Abusive.', client=self.signed_in_as(mod))
        mod.delete()
        self.rude.refresh_from_db()
        self.assertTrue(self.rude.is_removed)
        self.assertIsNone(self.rude.removed_by)
        self.assertEqual(self.rude.removal_reason, 'Abusive.')

    def test_missing_comments_are_not_found(self):
        self.assertEqual(self.client.get(reverse('admin:social_postcomment_remove', args=[99999])).status_code, 404)
        self.assertEqual(self.client.get('/admin/social/postcomment/abc/remove/').status_code, 404)


class CommentVisibilityTests(CommentModerationTestCase):
    """AC: removed content no longer appears in the community."""

    def setUp(self):
        super().setUp()
        self.remove_comment(self.rude)

    def test_a_removed_comment_is_not_in_the_comment_list(self):
        self.assertEqual(self.comment_ids(self.good), [self.nice.pk])

    def test_a_removed_comment_is_hidden_from_its_own_author_too(self):
        self.assertEqual(self.comment_ids(self.good, viewer=self.sam), [self.nice.pk])

    def test_the_comment_count_no_longer_includes_it(self):
        self.assertEqual(self.comment_count(self.good), 1)
        feed = self.signed_in_as(self.kim).get(reverse('social:posts')).json()['posts']
        self.assertEqual({post['id']: post['comment_count'] for post in feed}[self.good.pk], 1)

    def test_the_removed_text_is_nowhere_in_the_responses(self):
        client = self.signed_in_as(self.kim)
        for url in (reverse('social:post_comments', args=[self.good.pk]), self.post_url(self.good), reverse('social:posts')):
            self.assertNotIn('idiots', client.get(url).content.decode())

    def test_a_removed_comment_cannot_be_reported(self):
        response = self.signed_in_as(self.kim).post(
            reverse('social:comment_report', args=[self.rude.pk]),
            json.dumps({'reason': 'harassment'}), content_type='application/json',
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(ContentReport.objects.exists())

    def test_the_post_itself_and_other_comments_are_untouched(self):
        self.assertIn(self.good.pk, self.feed_ids())
        self.assertEqual(self.signed_in_as(self.kim).get(self.post_url(self.good)).status_code, 200)
        self.assertTrue(PostComment.objects.filter(pk=self.rude.pk).exists())

    def test_new_comments_can_still_be_added_to_the_post(self):
        response = self.signed_in_as(self.kim).post(
            reverse('social:post_comments', args=[self.good.pk]),
            json.dumps({'body': 'Thanks all'}), content_type='application/json',
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.comment_count(self.good), 2)

    def test_restoring_brings_the_comment_back(self):
        response = self.client.post(self.comments_changelist, {'action': 'restore_comments', '_selected_action': [self.rude.pk]}, follow=True)
        self.assertIn('Restored 1 comment.', self.messages(response))
        self.rude.refresh_from_db()
        self.assertEqual((self.rude.is_removed, self.rude.removed_by, self.rude.removal_reason), (False, None, ''))
        self.assertEqual(self.comment_ids(self.good), [self.nice.pk, self.rude.pk])
        self.assertEqual(self.comment_count(self.good), 2)
        self.assertEqual(self.comment_history(self.rude), ['Restored comment.', 'Removed comment. Reason: Abusive.'])

    def test_restoring_from_the_comment_page_needs_a_post_request(self):
        self.assertEqual(self.client.get(self.comment_restore_url(self.rude)).status_code, 405)
        response = self.client.post(self.comment_restore_url(self.rude), follow=True)
        self.assertIn('Restored the comment. It shows in the community again.', self.messages(response))

    def test_restoring_a_visible_comment_does_nothing(self):
        response = self.client.post(self.comments_changelist, {'action': 'restore_comments', '_selected_action': [self.nice.pk]}, follow=True)
        self.assertIn('Nothing to restore: the selected comments are not removed.', self.messages(response))

    def test_the_list_shows_status_and_filters_and_searches(self):
        listed = lambda **q: {c.pk for c in self.client.get(self.comments_changelist, q).context['cl'].result_list}
        self.assertEqual(listed(), {self.nice.pk, self.rude.pk})
        self.assertEqual(listed(status='removed'), {self.rude.pk})
        self.assertEqual(listed(status='visible'), {self.nice.pk})
        self.assertEqual(listed(q='idiots'), {self.rude.pk})
        self.assertEqual(listed(q='lee@nyu.edu'), {self.nice.pk})
        self.assertEqual(listed(q="Katz"), {self.nice.pk, self.rude.pk})

    def test_the_comment_page_shows_the_record(self):
        page = self.client.get(self.comment_change_url(self.rude))
        self.assertContains(page, 'Abusive.')
        self.assertContains(page, 'root@nyu.edu')
        self.assertContains(page, 'Restore comment')
        history = self.client.get(reverse('admin:social_postcomment_history', args=[self.rude.pk]))
        self.assertContains(history, 'Removed comment. Reason: Abusive.')

    def test_removing_the_post_hides_its_comments_too(self):
        self.remove(self.good, reason='Spam.')
        self.assertEqual(self.signed_in_as(self.kim).get(reverse('social:post_comments', args=[self.good.pk])).status_code, 404)

    def test_a_removed_post_cannot_have_its_comments_reported(self):
        self.remove(self.good, reason='Spam.')
        response = self.signed_in_as(self.sam).post(
            reverse('social:comment_report', args=[self.nice.pk]),
            json.dumps({'reason': 'spam'}), content_type='application/json',
        )
        self.assertEqual(response.status_code, 404)


class CommentAuthorizationTests(CommentModerationTestCase):
    """AC: students without administrator access cannot remove other users' content."""

    def attempt_everything(self, client):
        client.get(self.comments_changelist)
        client.post(self.comments_changelist, {'action': 'remove_comments', '_selected_action': [self.rude.pk], 'confirm': 'yes', 'reason': 'x'})
        client.post(self.comment_remove_url(self.rude), {'confirm': 'yes', 'reason': 'x'})
        client.post(self.comment_restore_url(self.rude))
        client.post(self.comment_change_url(self.rude), {'body': 'Hacked'})
        client.post(reverse('admin:social_postcomment_delete', args=[self.rude.pk]), {'post': 'yes'})

    def assert_untouched(self):
        self.rude.refresh_from_db()
        self.assertFalse(self.rude.is_removed)
        self.assertEqual(self.rude.body, 'You are all idiots')
        self.assertEqual(self.comment_history(self.rude), [])

    def test_students_and_signed_out_visitors_cannot_remove_comments(self):
        for client in (self.signed_in_as(self.kim), self.signed_in_as(self.lee), Client()):
            self.attempt_everything(client)
            self.assert_untouched()
        response = self.signed_in_as(self.kim).get(self.comments_changelist)
        self.assertIn('/admin/login/', response['Location'])

    def test_a_student_cannot_remove_their_own_comment_in_the_admin_either(self):
        self.attempt_everything(self.signed_in_as(self.sam))
        self.assert_untouched()

    def test_the_students_api_has_no_way_to_remove_or_change_a_comment(self):
        client = self.signed_in_as(self.kim)
        for method in ('delete', 'patch', 'put'):
            response = getattr(client, method)(reverse('social:post_comments', args=[self.good.pk]))
            self.assertEqual(response.status_code, 405)
        self.assert_untouched()

    def test_staff_without_the_removal_permission_cannot_remove_or_restore(self):
        viewer = self.staff_with('view_postcomment', email='viewer@nyu.edu')
        client = self.signed_in_as(viewer)
        self.attempt_everything(client)
        self.assert_untouched()
        self.assertEqual(client.get(self.comment_remove_url(self.rude)).status_code, 403)
        self.assertEqual(client.post(self.comment_restore_url(self.rude)).status_code, 403)
        html = client.get(self.comments_changelist).content.decode()
        self.assertNotIn('Remove selected comments', html)
        self.assertNotIn('Remove comment', client.get(self.comment_change_url(self.rude)).content.decode())

    def test_post_removal_permission_does_not_allow_comment_removal(self):
        client = self.signed_in_as(self.staff_with('view_postcomment', 'remove_foodpost', email='postonly@nyu.edu'))
        self.attempt_everything(client)
        self.assert_untouched()

    def test_an_ordinary_administrator_can_remove_and_restore_comments(self):
        mod = self.administrator()
        client = self.signed_in_as(mod)
        self.assertContains(client.get(self.comments_changelist), 'Remove selected comments')
        self.confirm_comment_removal([self.rude], 'Abusive.', client=client)
        self.rude.refresh_from_db()
        self.assertTrue(self.rude.is_removed)
        self.assertEqual(self.rude.removed_by.email, 'mod@nyu.edu')
        client.post(self.comment_restore_url(self.rude))
        self.rude.refresh_from_db()
        self.assertFalse(self.rude.is_removed)

    def test_nobody_edits_adds_or_deletes_comments_in_the_admin(self):
        self.client.post(self.comment_change_url(self.rude), {'body': 'Hacked'})
        self.assertEqual(self.client.get(reverse('admin:social_postcomment_add')).status_code, 403)
        self.assertEqual(self.client.get(reverse('admin:social_postcomment_delete', args=[self.rude.pk])).status_code, 403)
        self.client.post(self.comments_changelist, {'action': 'delete_selected', '_selected_action': [self.rude.pk], 'post': 'yes'})
        self.assert_untouched()


class ReportQueueTests(CommentModerationTestCase):
    """Removing reported content: the report queue points the way."""

    def setUp(self):
        super().setUp()
        self.post_report = ContentReport.objects.create(reporter=self.lee, post=self.bad, reason='spam')
        self.comment_report = ContentReport.objects.create(reporter=self.kim, comment=self.rude, reason='harassment')
        self.reports = reverse('admin:social_contentreport_changelist')

    def test_each_report_links_to_the_content_and_offers_removal(self):
        post_page = self.client.get(reverse('admin:social_contentreport_change', args=[self.post_report.pk]))
        self.assertContains(post_page, self.change_url(self.bad))
        self.assertContains(post_page, self.remove_url(self.bad))
        self.assertContains(post_page, 'Remove this post')
        comment_page = self.client.get(reverse('admin:social_contentreport_change', args=[self.comment_report.pk]))
        self.assertContains(comment_page, self.comment_change_url(self.rude))
        self.assertContains(comment_page, self.comment_remove_url(self.rude))
        self.assertContains(comment_page, 'Remove this comment')
        self.assertContains(self.client.get(self.reports), 'Visible')

    def test_a_report_shows_when_its_content_was_removed_and_stays_listed(self):
        self.remove(self.bad)
        self.remove_comment(self.rude)
        page = self.client.get(self.reports)
        self.assertEqual(page.content.decode().count('>Removed<'), 2)
        self.assertEqual(ContentReport.objects.count(), 2)
        detail = self.client.get(reverse('admin:social_contentreport_change', args=[self.post_report.pk]))
        self.assertContains(detail, 'Removed')

    def test_an_administrator_can_follow_a_report_to_remove_the_content(self):
        client = self.signed_in_as(self.administrator())
        page = client.get(reverse('admin:social_contentreport_change', args=[self.post_report.pk]))
        self.assertContains(page, self.remove_url(self.bad))
        self.confirm_removal([self.bad], 'Spam.', client=client)
        self.bad.refresh_from_db()
        self.assertTrue(self.bad.is_removed)


class RemovalNoticeTests(CommentModerationTestCase):
    """Students are told when an administrator removed something they wrote."""

    url = '/api/social/removed/'

    def removed_for(self, user):
        response = self.signed_in_as(user).get(self.url)
        self.assertEqual(response.status_code, 200)
        return response.json()['removed']

    def test_nothing_is_listed_until_something_is_removed(self):
        self.assertEqual(self.removed_for(self.sam), [])

    def test_the_author_is_told_which_post_was_removed_and_why(self):
        self.remove(self.bad, reason='It was spam.')
        [item] = self.removed_for(self.sam)
        self.assertEqual(item['kind'], 'post')
        self.assertEqual(item['id'], self.bad.pk)
        self.assertEqual(item['title'], 'Spam Place')
        self.assertEqual(item['reason'], 'It was spam.')
        self.assertTrue(item['removed_at'])

    def test_the_author_is_told_which_comment_was_removed_and_why(self):
        self.remove_comment(self.rude, reason='Insulting.')
        [item] = self.removed_for(self.sam)
        self.assertEqual((item['kind'], item['id'], item['title']), ('comment', self.rude.pk, "Katz's"))
        self.assertEqual(item['text'], 'You are all idiots')
        self.assertEqual(item['reason'], 'Insulting.')

    def test_a_long_comment_is_shortened(self):
        long = PostComment.objects.create(post=self.good, author=self.sam, body='x' * 500)
        self.remove_comment(long)
        [item] = self.removed_for(self.sam)
        self.assertEqual(len(item['text']), 120)

    def test_newest_removal_comes_first(self):
        self.remove(self.bad)
        self.remove_comment(self.rude)
        self.assertEqual([item['kind'] for item in self.removed_for(self.sam)], ['comment', 'post'])

    def test_only_the_author_is_told(self):
        self.remove(self.bad)
        self.remove_comment(self.rude)
        for other in (self.kim, self.lee):
            self.assertEqual(self.removed_for(other), [])

    def test_other_students_content_is_never_listed(self):
        self.remove(self.good, reason='Private reason.')
        self.assertEqual(self.removed_for(self.sam), [])
        self.assertNotIn(b'Private reason.', self.signed_in_as(self.sam).get(self.url).content)

    def test_restoring_takes_it_off_the_list(self):
        self.remove(self.bad)
        self.client.post(self.restore_url(self.bad))
        self.assertEqual(self.removed_for(self.sam), [])

    def test_old_removals_stop_being_listed(self):
        self.remove(self.bad)
        self.remove_comment(self.rude)
        old = timezone.now() - timedelta(days=REMOVAL_NOTICE_DAYS + 1)
        FoodPost.objects.filter(pk=self.bad.pk).update(removed_at=old)
        self.assertEqual([item['kind'] for item in self.removed_for(self.sam)], ['comment'])
        PostComment.objects.filter(pk=self.rude.pk).update(removed_at=old)
        self.assertEqual(self.removed_for(self.sam), [])

    def test_content_that_was_never_removed_is_not_listed(self):
        self.assertEqual(self.removed_for(self.kim), [])
        self.assertEqual(self.removed_for(self.lee), [])

    def test_signed_out_visitors_are_refused(self):
        self.assertEqual(Client().get(self.url).status_code, 401)

    def test_it_only_reads(self):
        for method in ('post', 'put', 'patch', 'delete'):
            self.assertEqual(getattr(self.signed_in_as(self.sam), method)(self.url).status_code, 405, method)

    def test_the_confirmation_page_tells_the_administrator_the_author_will_see_the_reason(self):
        response = self.start_removal([self.bad])
        self.assertContains(response, 'The author is told and shown the reason')
        self.assertContains(response, 'The author is told about the removal and sees this reason')


class HiddenCommentStatusTests(CommentModerationTestCase):
    def setUp(self):
        super().setUp()
        self.report = ContentReport.objects.create(reporter=self.kim, comment=self.rude, reason='harassment')

    def status_of_report(self):
        page = self.client.get(reverse('admin:social_contentreport_change', args=[self.report.pk]))
        return page.content.decode()

    def test_a_comment_on_a_removed_post_is_hidden_not_visible(self):
        self.assertIn('Visible', self.status_of_report())
        self.remove(self.good)
        html = self.status_of_report()
        self.assertIn('Hidden (post removed)', html)
        queue = self.client.get(reverse('admin:social_contentreport_changelist'))
        self.assertContains(queue, 'Hidden (post removed)')

    def test_a_removed_comment_still_says_removed(self):
        self.remove_comment(self.rude)
        self.assertIn('Removed', self.status_of_report())
        self.assertNotIn('Hidden (post removed)', self.status_of_report())
