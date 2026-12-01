from django.contrib.auth.models import Permission
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.administrators import grant_administrator_access
from apps.accounts.models import User

from .models import ContentReport, FoodPost, PostComment

PASSWORD = 'a-strong-test-password-2026'


def make_user(email, **fields):
    fields.setdefault('password', PASSWORD)
    return User.objects.create_user(username=email, email=email, **fields)


# Admin pages link to Django's admin CSS; see apps/accounts/test_admin.py.
@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class ContentManagementTestCase(TestCase):
    """#58: administrators view, search, filter and remove community content."""

    def setUp(self):
        self.root = User.objects.create_superuser(username='root@nyu.edu', email='root@nyu.edu', password=PASSWORD)
        self.sam = make_user('sam@nyu.edu', first_name='Sam', last_name='Lee')
        self.kim = make_user('kim@nyu.edu', first_name='Kim', last_name='Park')
        self.gone = make_user('gone@nyu.edu', first_name='Gone', is_active=False)
        self.pizza = FoodPost.objects.create(
            author=self.sam, place_name="Joe's Pizza", description='Plain slice', cuisine='Pizza', location='Carmine St', rating=5,
        )
        self.ramen = FoodPost.objects.create(
            author=self.kim, place_name='Ramen Bar', description='Rich broth', cuisine='Ramen', location='St Marks', rating=3,
        )
        self.removed = FoodPost.objects.create(
            author=self.sam, place_name='Spam Diner', description='Buy followers', cuisine='Diner', rating=1,
            removed_at=timezone.now(), removed_by=self.root, removal_reason='Spam.',
        )
        self.orphan = FoodPost.objects.create(author=self.gone, place_name='Ghost Kitchen', description='Hidden', cuisine='Pizza')
        self.nice = PostComment.objects.create(post=self.pizza, author=self.kim, body='Great slice!')
        self.rude = PostComment.objects.create(post=self.ramen, author=self.sam, body='This place is awful')
        self.gone_comment = PostComment.objects.create(post=self.pizza, author=self.gone, body='Comment by a gone account')
        self.on_removed = PostComment.objects.create(post=self.removed, author=self.kim, body='Reply on a removed post')
        self.removed_comment = PostComment.objects.create(
            post=self.pizza, author=self.kim, body='Bad words', removed_at=timezone.now(), removed_by=self.root, removal_reason='Rude.',
        )
        self.on_orphan = PostComment.objects.create(post=self.orphan, author=self.kim, body='Reply on a hidden post')
        ContentReport.objects.create(reporter=self.kim, post=self.ramen, reason='spam')
        ContentReport.objects.create(reporter=self.sam, comment=self.rude, reason='harassment')
        self.client.force_login(self.root)
        self.posts = reverse('admin:social_foodpost_changelist')
        self.comments = reverse('admin:social_postcomment_changelist')

    def signed_in_as(self, user):
        client = Client()
        client.force_login(user)
        return client

    def administrator(self, email='mod@nyu.edu'):
        admin_user = make_user(email)
        grant_administrator_access(admin_user)
        return admin_user

    def listed(self, url, query='', client=None):
        response = (client or self.client).get(url + query)
        self.assertEqual(response.status_code, 200, query)
        return [item.pk for item in response.context['cl'].result_list]


class ViewingTests(ContentManagementTestCase):
    def test_posts_are_listed_newest_first_with_their_details(self):
        response = self.client.get(self.posts)
        self.assertEqual(self.listed(self.posts)[0], self.orphan.pk)
        for text in ('Joe&#x27;s Pizza', 'Ramen Bar', 'sam@nyu.edu', 'Pizza', 'Spam Diner'):
            self.assertContains(response, text)

    def test_comments_are_listed_newest_first_with_their_details(self):
        response = self.client.get(self.comments)
        self.assertEqual(self.listed(self.comments)[0], self.on_orphan.pk)
        for text in ('Great slice!', 'kim@nyu.edu', "Joe&#x27;s Pizza"):
            self.assertContains(response, text)

    def test_every_post_and_comment_is_listed(self):
        self.assertEqual(len(self.listed(self.posts)), 4)
        self.assertEqual(len(self.listed(self.comments)), 6)

    def test_a_post_page_shows_its_full_text(self):
        page = self.client.get(reverse('admin:social_foodpost_change', args=[self.pizza.pk]))
        self.assertContains(page, 'Plain slice')
        self.assertContains(page, 'Carmine St')

    def test_the_status_column_says_why_content_is_not_visible(self):
        post_page = self.client.get(self.posts).content.decode()
        for status in ('Visible', 'Removed', 'Hidden (account deactivated)'):
            self.assertIn(status, post_page)
        comment_page = self.client.get(self.comments).content.decode()
        for status in ('Visible', 'Removed', 'Hidden (account deactivated)', 'Hidden (post removed)', 'Hidden (post hidden, account deactivated)'):
            self.assertIn(status, comment_page)

    def test_each_row_shows_how_many_times_it_was_reported(self):
        ContentReport.objects.create(reporter=self.sam, post=self.ramen, reason='other')
        posts = {row.pk: row._report_count for row in self.client.get(self.posts).context['cl'].result_list}
        self.assertEqual(posts[self.ramen.pk], 2)
        self.assertEqual(posts[self.pizza.pk], 0)
        comments = {row.pk: row._report_count for row in self.client.get(self.comments).context['cl'].result_list}
        self.assertEqual(comments[self.rude.pk], 1)
        self.assertContains(self.client.get(self.posts), 'Reports')

    def test_the_report_count_can_be_sorted(self):
        column = list(self.client.get(self.posts).context['cl'].list_display).index('report_count')
        ordered = self.listed(self.posts, f'?o=-{column}')
        self.assertEqual(ordered[0], self.ramen.pk)


class PostDiscussionTests(ContentManagementTestCase):
    def link_for(self, post):
        row = next(r for r in self.client.get(self.posts).context['cl'].result_list if r.pk == post.pk)
        return row, self.posts_comments_link(row)

    def posts_comments_link(self, row):
        admin_instance = self.client.get(self.posts).context['cl'].model_admin
        return str(admin_instance.comments_link(row))

    def test_a_post_links_to_its_comments(self):
        row, html = self.link_for(self.pizza)
        self.assertEqual(row._comment_count, 3)  # nice, the gone account's and the removed one
        self.assertIn(f'?post__id__exact={self.pizza.pk}', html)

    def test_the_link_lists_only_that_posts_comments(self):
        ids = self.listed(self.comments, f'?post__id__exact={self.pizza.pk}')
        self.assertEqual(set(ids), {self.nice.pk, self.gone_comment.pk, self.removed_comment.pk})
        self.assertEqual(self.listed(self.comments, f'?post__id__exact={self.ramen.pk}'), [self.rude.pk])

    def test_a_post_without_comments_shows_zero_and_no_link(self):
        FoodPost.objects.create(author=self.kim, place_name='Quiet Cafe', description='Calm')
        quiet = FoodPost.objects.get(place_name='Quiet Cafe')
        row, html = self.link_for(quiet)
        self.assertEqual(html, '0')

    def test_the_comment_count_can_be_sorted(self):
        column = list(self.client.get(self.posts).context['cl'].list_display).index('comments_link')
        self.assertEqual(self.listed(self.posts, f'?o=-{column}')[0], self.pizza.pk)

    def test_the_link_needs_the_same_permission_as_the_comment_list(self):
        staff = make_user('posts-only@nyu.edu', is_staff=True)
        staff.user_permissions.set(Permission.objects.filter(codename='view_foodpost'))
        client = self.signed_in_as(staff)
        self.assertEqual(client.get(self.comments + f'?post__id__exact={self.pizza.pk}').status_code, 403)


class FilterTests(ContentManagementTestCase):
    def test_post_status_filter(self):
        self.assertEqual(set(self.listed(self.posts, '?status=visible')), {self.pizza.pk, self.ramen.pk})
        self.assertEqual(set(self.listed(self.posts, '?status=hidden')), {self.orphan.pk})
        self.assertEqual(set(self.listed(self.posts, '?status=removed')), {self.removed.pk})

    def test_comment_status_filter_matches_what_students_see(self):
        self.assertEqual(set(self.listed(self.comments, '?status=visible')), {self.nice.pk, self.rude.pk})
        self.assertEqual(set(self.listed(self.comments, '?status=hidden')), {self.gone_comment.pk, self.on_removed.pk, self.on_orphan.pk})
        self.assertEqual(set(self.listed(self.comments, '?status=removed')), {self.removed_comment.pk})

    def test_the_visible_filter_agrees_with_the_community_feed(self):
        visible = set(self.listed(self.posts, '?status=visible'))
        self.assertEqual(visible, set(FoodPost.objects.community().values_list('pk', flat=True)))

    def test_reported_filter_for_posts(self):
        self.assertEqual(set(self.listed(self.posts, '?reported=yes')), {self.ramen.pk})
        self.assertEqual(set(self.listed(self.posts, '?reported=no')), {self.pizza.pk, self.removed.pk, self.orphan.pk})

    def test_reported_filter_for_comments(self):
        self.assertEqual(set(self.listed(self.comments, '?reported=yes')), {self.rude.pk})
        self.assertNotIn(self.rude.pk, self.listed(self.comments, '?reported=no'))

    def test_a_post_reported_twice_is_listed_once(self):
        ContentReport.objects.create(reporter=self.sam, post=self.ramen, reason='other')
        self.assertEqual(self.listed(self.posts, '?reported=yes'), [self.ramen.pk])

    def test_filters_combine(self):
        self.assertEqual(self.listed(self.posts, '?status=visible&reported=yes'), [self.ramen.pk])
        self.assertEqual(self.listed(self.posts, '?status=removed&reported=yes'), [])

    def test_cuisine_and_rating_filters(self):
        self.assertEqual(set(self.listed(self.posts, '?cuisine=Pizza')), {self.pizza.pk, self.orphan.pk})
        self.assertEqual(self.listed(self.posts, '?rating__exact=3'), [self.ramen.pk])

    def test_date_filters(self):
        today = timezone.now()
        year = today.year
        self.assertEqual(len(self.listed(self.posts, f'?created_at__year={year}')), 4)
        self.assertEqual(self.listed(self.posts, f'?created_at__year={year - 1}'), [])
        self.assertEqual(len(self.listed(self.comments, f'?created_at__year={year}')), 6)

    def test_the_filters_are_offered_on_the_page(self):
        page = self.client.get(self.posts)
        for label in ('Visible to students', 'Reported by students', 'Never reported', 'By cuisine', 'By rating', 'Hidden by a deactivated account'):
            self.assertContains(page, label)
        self.assertContains(self.client.get(self.comments), 'Reported by students')


class SearchTests(ContentManagementTestCase):
    def test_search_posts_by_place_text_cuisine_location_and_author(self):
        for query, expected in (
            ('Pizza', {self.pizza.pk, self.orphan.pk}),  # place name and cuisine
            ('broth', {self.ramen.pk}),
            ('Carmine', {self.pizza.pk}),
            ('kim@nyu.edu', {self.ramen.pk}),
            ('Park', {self.ramen.pk}),
            ('Sam', {self.pizza.pk, self.removed.pk}),
        ):
            self.assertEqual(set(self.listed(self.posts, f'?q={query}')), expected, query)

    def test_search_comments_by_text_post_and_author(self):
        for query, expected in (
            ('awful', {self.rude.pk}),
            ('Ramen', {self.rude.pk}),
            ('kim@nyu.edu', {self.nice.pk, self.on_removed.pk, self.removed_comment.pk, self.on_orphan.pk}),
            ('Lee', {self.rude.pk}),
        ):
            self.assertEqual(set(self.listed(self.comments, f'?q={query}')), expected, query)

    def test_search_with_no_match_is_empty(self):
        self.assertEqual(self.listed(self.posts, '?q=zzzz'), [])
        self.assertEqual(self.listed(self.comments, '?q=zzzz'), [])

    def test_search_and_filters_work_together(self):
        self.assertEqual(self.listed(self.posts, '?q=Pizza&status=visible'), [self.pizza.pk])
        self.assertEqual(self.listed(self.comments, '?q=kim@nyu.edu&status=removed'), [self.removed_comment.pk])


class RemovalFromTheListTests(ContentManagementTestCase):
    def test_removing_a_found_post_removes_it_for_students(self):
        [found] = self.listed(self.posts, '?q=Ramen')
        self.client.post(self.posts, {
            'action': 'remove_posts', '_selected_action': [found], 'confirm': 'yes', 'reason': 'Off topic.',
        })
        self.assertEqual(self.listed(self.posts, '?status=removed').count(found), 1)
        feed = self.signed_in_as(self.sam).get('/api/social/posts/').json()['posts']
        self.assertNotIn(found, [post['id'] for post in feed])

    def test_removing_a_found_comment_removes_it_for_students(self):
        [found] = self.listed(self.comments, '?q=awful')
        self.client.post(self.comments, {
            'action': 'remove_comments', '_selected_action': [found], 'confirm': 'yes', 'reason': 'Rude.',
        })
        response = self.signed_in_as(self.sam).get(reverse('social:post_comments', args=[self.ramen.pk]))
        self.assertNotIn(found, [comment['id'] for comment in response.json()['comments']])
        self.assertIn(found, self.listed(self.comments, '?status=removed'))

    def test_a_restored_post_is_visible_again(self):
        self.client.post(self.posts, {'action': 'restore_posts', '_selected_action': [self.removed.pk]})
        self.assertIn(self.removed.pk, self.listed(self.posts, '?status=visible'))


class AuthorizationTests(ContentManagementTestCase):
    def test_administrators_manage_content(self):
        client = self.signed_in_as(self.administrator())
        self.assertEqual(len(self.listed(self.posts, '?status=visible&reported=no&q=Pizza', client)), 1)
        self.assertEqual(len(self.listed(self.comments, '?status=hidden', client)), 3)

    def test_students_cannot_open_the_lists_or_filter_them(self):
        client = self.signed_in_as(self.sam)
        for url in (self.posts, self.comments, self.posts + '?status=visible', self.posts + '?q=Pizza', self.comments + '?reported=yes'):
            response = client.get(url)
            self.assertEqual(response.status_code, 302, url)
            self.assertIn('/admin/login/', response['Location'])

    def test_signed_out_visitors_are_sent_to_sign_in(self):
        self.assertEqual(Client().get(self.posts).status_code, 302)

    def test_staff_without_view_permission_cannot_see_content(self):
        staff = make_user('empty@nyu.edu', is_staff=True)
        client = self.signed_in_as(staff)
        self.assertEqual(client.get(self.posts + '?q=Pizza').status_code, 403)
        self.assertEqual(client.get(self.comments).status_code, 403)

    def test_viewing_without_remove_permission_does_not_allow_removing(self):
        staff = make_user('viewer@nyu.edu', is_staff=True)
        staff.user_permissions.set(Permission.objects.filter(codename__in=['view_foodpost', 'view_postcomment']))
        client = self.signed_in_as(staff)
        self.assertEqual(len(self.listed(self.posts, '', client)), 4)
        client.post(self.posts, {'action': 'remove_posts', '_selected_action': [self.pizza.pk], 'confirm': 'yes', 'reason': 'x'})
        self.pizza.refresh_from_db()
        self.assertFalse(self.pizza.is_removed)

    def test_only_one_without_view_permission_for_comments_is_blocked_from_comments(self):
        staff = make_user('posts-only@nyu.edu', is_staff=True)
        staff.user_permissions.set(Permission.objects.filter(codename='view_foodpost'))
        client = self.signed_in_as(staff)
        self.assertEqual(client.get(self.posts).status_code, 200)
        self.assertEqual(client.get(self.comments).status_code, 403)
