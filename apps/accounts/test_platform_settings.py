from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Permission
from django.db.models import ProtectedError
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from .administrators import ADMIN_GROUP_NAME, grant_administrator_access, sync_administrator_group
from .models import PlatformSettings
from .test_admin import AdminTestCase, make_user


class SettingsTestCase(AdminTestCase):
    """#55: administrators manage platform settings (the announcement banner)."""

    def setUp(self):
        super().setUp()
        self.mod = make_user('mod@nyu.edu', first_name='Mo')
        grant_administrator_access(self.mod)
        self.settings_list = reverse('admin:accounts_platformsettings_changelist')
        self.settings_page = reverse('admin:accounts_platformsettings_change', args=[1])

    def signed_in_as(self, user):
        client = Client()
        client.force_login(user)
        return client

    def staff_with(self, *codenames, email='staff@nyu.edu'):
        staff = make_user(email, is_staff=True)
        staff.user_permissions.set(Permission.objects.filter(content_type__app_label='accounts', codename__in=codenames))
        return staff

    def update(self, data=None, client=None, follow=True, **fields):
        # What the form posts: unchecked boxes are simply left out.
        payload = {'announcement_message': '', 'announcement_level': 'info', '_save': 'Save'}
        payload.update(data or {})
        payload.update(fields)
        return (client or self.client).post(self.settings_page, payload, follow=follow)

    def messages(self, response):
        return [str(message) for message in response.context['messages']]

    def current(self):
        return PlatformSettings.load()


class ViewingTests(SettingsTestCase):
    def test_the_settings_open_from_the_list_without_a_list_of_one(self):
        response = self.client.get(self.settings_list)
        self.assertRedirects(response, self.settings_page)

    def test_the_page_shows_the_available_settings(self):
        page = self.client.get(self.settings_page)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Announcement banner')
        self.assertContains(page, 'name="announcement_enabled"')
        self.assertContains(page, 'name="announcement_message"')
        self.assertContains(page, 'name="announcement_level"')
        self.assertContains(page, 'Up to 300 characters')

    def test_a_fresh_install_shows_the_defaults(self):
        page = self.client.get(self.settings_page)
        self.assertContains(page, 'Not changed yet')
        self.assertContains(page, 'Not showing')
        settings = self.current()
        self.assertFalse(settings.announcement_enabled)
        self.assertEqual(settings.announcement_message, '')
        self.assertEqual(settings.announcement_level, 'info')

    def test_the_settings_are_listed_on_the_admin_home(self):
        home = self.client.get(reverse('admin:index'))
        self.assertContains(home, self.settings_list)
        self.assertContains(home, 'Platform settings')
        self.assertContains(self.signed_in_as(self.mod).get(reverse('admin:index')), self.settings_list)

    def test_there_is_only_ever_one_settings_row(self):
        first = PlatformSettings.load()
        second = PlatformSettings.load()
        self.assertEqual(first.pk, second.pk)
        extra = PlatformSettings(announcement_message='Another')
        extra.save()
        self.assertEqual(PlatformSettings.objects.count(), 1)
        self.assertEqual(extra.pk, 1)

    def test_the_settings_page_shows_who_last_changed_it(self):
        self.update(announcement_enabled='on', announcement_message='Hello')
        page = self.client.get(self.settings_page)
        self.assertContains(page, 'root@nyu.edu')
        self.assertNotContains(page, 'Not changed yet')

    def test_the_page_has_no_save_and_continue_or_add_buttons(self):
        page = self.client.get(self.settings_page)
        self.assertNotContains(page, 'name="_continue"')
        self.assertNotContains(page, 'name="_addanother"')
        self.assertNotContains(page, 'deletelink')

    def test_the_string_form_of_the_settings(self):
        self.assertEqual(str(PlatformSettings.load()), 'Platform settings')


class UpdatingTests(SettingsTestCase):
    def test_turning_the_announcement_on_saves_it(self):
        response = self.update(announcement_enabled='on', announcement_message='Finals week: the library is open 24 hours.')
        settings = self.current()
        self.assertTrue(settings.announcement_enabled)
        self.assertEqual(settings.announcement_message, 'Finals week: the library is open 24 hours.')
        self.assertTrue(settings.announcement_is_live)
        self.assertContains(response, 'Showing to every signed-in student')

    def test_the_page_confirms_exactly_what_changed(self):
        response = self.update(announcement_enabled='on', announcement_message='Hello', announcement_level='warning')
        self.assertEqual(self.messages(response), [
            'Platform settings updated: announcement turned on, announcement message updated, announcement style set to Warning.',
        ])
        self.assertEqual(response.redirect_chain[-1][0], self.settings_page)

    def test_a_single_change_is_named_on_its_own(self):
        self.update(announcement_enabled='on', announcement_message='Hello')
        response = self.update(announcement_enabled='on', announcement_message='Hello', announcement_level='warning')
        self.assertEqual(self.messages(response), ['Platform settings updated: announcement style set to Warning.'])
        response = self.update(announcement_message='Hello', announcement_level='warning')
        self.assertEqual(self.messages(response), ['Platform settings updated: announcement turned off.'])

    def test_it_records_who_changed_it_and_when(self):
        before = timezone.now()
        self.update(client=self.signed_in_as(self.mod), announcement_enabled='on', announcement_message='Hello')
        settings = self.current()
        self.assertEqual(settings.updated_by, self.mod)
        self.assertGreaterEqual(settings.updated_at, before)
        self.assertContains(self.client.get(self.settings_page), 'mod@nyu.edu')

    def test_the_latest_change_replaces_the_earlier_one(self):
        self.update(client=self.signed_in_as(self.mod), announcement_enabled='on', announcement_message='One')
        self.update(announcement_enabled='on', announcement_message='Two')
        settings = self.current()
        self.assertEqual(settings.updated_by, self.root)
        self.assertEqual(settings.announcement_message, 'Two')

    def test_saving_without_changes_says_so_and_does_not_claim_an_update(self):
        response = self.update()
        self.assertEqual(self.messages(response), ['No changes to save: the platform settings are as they were.'])
        self.assertIsNone(self.current().updated_at)
        self.assertIsNone(self.current().updated_by)
        self.assertContains(response, 'Not changed yet')

    def test_turning_it_off_keeps_the_message_for_later(self):
        self.update(announcement_enabled='on', announcement_message='Maintenance tonight.')
        self.update(announcement_message='Maintenance tonight.')
        settings = self.current()
        self.assertFalse(settings.announcement_enabled)
        self.assertFalse(settings.announcement_is_live)
        self.assertEqual(settings.announcement_message, 'Maintenance tonight.')

    def test_the_message_is_trimmed(self):
        self.update(announcement_enabled='on', announcement_message='   Hello   ')
        self.assertEqual(self.current().announcement_message, 'Hello')

    def test_it_cannot_be_turned_on_without_a_message(self):
        for message in ('', '   '):
            response = self.update(announcement_enabled='on', announcement_message=message)
            self.assertContains(response, 'Write the announcement before turning it on.')
            self.assertFalse(self.current().announcement_enabled)
        self.assertIsNone(self.current().updated_at)

    def test_a_message_over_300_characters_is_refused(self):
        response = self.update(announcement_enabled='on', announcement_message='x' * 301)
        self.assertContains(response, 'at most 300 characters')
        self.assertEqual(self.current().announcement_message, '')
        self.update(announcement_enabled='on', announcement_message='x' * 300)
        self.assertEqual(len(self.current().announcement_message), 300)

    def test_an_unknown_style_is_refused(self):
        response = self.update(announcement_enabled='on', announcement_message='Hi', announcement_level='alarm')
        self.assertContains(response, 'Select a valid choice')
        self.assertEqual(self.current().announcement_level, 'info')

    def test_a_rejected_save_shows_the_error_and_keeps_what_was_typed(self):
        response = self.update(announcement_enabled='on', announcement_message='')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'errornote')
        self.assertContains(response, 'name="announcement_enabled"')

    def test_every_change_is_in_the_history(self):
        self.update(announcement_enabled='on', announcement_message='Hello')
        entry = LogEntry.objects.get(content_type__model='platformsettings')
        self.assertEqual(entry.user, self.root)
        self.assertIn('Show the announcement', entry.change_message)
        self.assertIn('Announcement message', entry.change_message)
        self.assertContains(self.client.get(reverse('admin:accounts_platformsettings_history', args=[1])), 'root@nyu.edu')

    def test_html_in_the_message_is_kept_as_text_and_escaped_in_the_admin(self):
        self.update(announcement_enabled='on', announcement_message='<script>alert(1)</script>')
        self.assertEqual(self.current().announcement_message, '<script>alert(1)</script>')
        page = self.client.get(self.settings_page)
        self.assertNotContains(page, '<script>alert(1)</script>')

    def test_the_settings_cannot_be_deleted_or_added(self):
        self.assertEqual(self.client.get(reverse('admin:accounts_platformsettings_delete', args=[1])).status_code, 403)
        self.assertEqual(self.client.get(reverse('admin:accounts_platformsettings_add')).status_code, 403)
        with self.assertRaises(ProtectedError):
            PlatformSettings.load().delete()
        self.assertEqual(PlatformSettings.objects.count(), 1)

    def test_an_administrator_can_update_them(self):
        client = self.signed_in_as(self.mod)
        response = self.update(client=client, announcement_enabled='on', announcement_message='Hello')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.current().announcement_enabled)

    def test_a_settings_page_for_another_id_does_not_exist(self):
        response = self.client.get(reverse('admin:accounts_platformsettings_change', args=[2]), follow=True)
        self.assertEqual(PlatformSettings.objects.count(), 1)
        self.assertNotEqual(response.status_code, 500)


class PersistenceTests(SettingsTestCase):
    def test_updated_settings_are_still_there_after_refreshing_the_page(self):
        self.update(announcement_enabled='on', announcement_message='Hello', announcement_level='warning')
        for _ in range(2):  # reload twice, as a student refreshing would
            page = self.client.get(self.settings_page)
            self.assertContains(page, 'Hello')
            self.assertContains(page, 'checked')
            self.assertContains(page, 'value="warning" selected')

    def test_they_are_still_there_for_a_different_administrator_and_session(self):
        self.update(announcement_enabled='on', announcement_message='Hello')
        page = self.signed_in_as(self.mod).get(self.settings_page)
        self.assertContains(page, 'Hello')
        self.assertContains(page, 'root@nyu.edu')

    def test_they_are_stored_in_the_database_not_the_session(self):
        self.update(announcement_enabled='on', announcement_message='Hello')
        fresh = PlatformSettings.objects.get(pk=1)
        self.assertEqual((fresh.announcement_enabled, fresh.announcement_message), (True, 'Hello'))

    def test_changing_one_setting_leaves_the_others_alone(self):
        self.update(announcement_enabled='on', announcement_message='Hello', announcement_level='warning')
        self.update(announcement_enabled='on', announcement_message='Hello', announcement_level='info')
        settings = self.current()
        self.assertEqual((settings.announcement_message, settings.announcement_level), ('Hello', 'info'))
        self.assertTrue(settings.announcement_enabled)


class AccessTests(SettingsTestCase):
    def assert_sent_to_sign_in(self, response):
        self.assertEqual(response.status_code, 302)
        self.assertIn('/admin/login/', response['Location'])

    def test_students_cannot_open_the_settings(self):
        client = self.signed_in_as(self.sam)
        for url in (self.settings_list, self.settings_page, reverse('admin:accounts_platformsettings_history', args=[1])):
            self.assert_sent_to_sign_in(client.get(url))

    def test_students_cannot_change_the_settings(self):
        response = self.update(client=self.signed_in_as(self.sam), follow=False, announcement_enabled='on', announcement_message='Pwned')
        self.assert_sent_to_sign_in(response)
        settings = self.current()
        self.assertFalse(settings.announcement_enabled)
        self.assertEqual(settings.announcement_message, '')
        self.assertIsNone(settings.updated_at)

    def test_signed_out_visitors_cannot_open_or_change_them(self):
        self.assert_sent_to_sign_in(Client().get(self.settings_page))
        self.assert_sent_to_sign_in(self.update(client=Client(), follow=False, announcement_enabled='on', announcement_message='x'))
        self.assertFalse(self.current().announcement_enabled)

    def test_a_student_with_the_permissions_but_no_staff_flag_is_still_blocked(self):
        self.sam.user_permissions.set(Permission.objects.filter(codename__in=['view_platformsettings', 'change_platformsettings']))
        self.assert_sent_to_sign_in(self.signed_in_as(self.sam).get(self.settings_page))

    def test_a_deactivated_administrator_is_blocked(self):
        self.mod.is_active = False
        self.mod.save()
        self.assert_sent_to_sign_in(self.signed_in_as(self.mod).get(self.settings_page))

    def test_a_former_administrator_loses_access(self):
        client = self.signed_in_as(self.mod)
        self.assertEqual(client.get(self.settings_page).status_code, 200)
        self.mod.is_staff = False
        self.mod.save()
        self.assert_sent_to_sign_in(client.get(self.settings_page))

    def test_staff_who_may_only_view_cannot_change(self):
        viewer = self.staff_with('view_platformsettings')
        client = self.signed_in_as(viewer)
        page = client.get(self.settings_page)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'name="announcement_message"')
        self.assertNotContains(page, 'name="_save"')
        response = self.update(client=client, announcement_enabled='on', announcement_message='Nope')
        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.current().announcement_enabled)
        self.assertEqual(client.get(self.settings_list).status_code, 302)

    def test_staff_without_any_settings_permission_are_refused(self):
        staff = make_user('empty@nyu.edu', is_staff=True)
        client = self.signed_in_as(staff)
        self.assertEqual(client.get(self.settings_list).status_code, 403)
        self.assertEqual(client.get(self.settings_page).status_code, 403)
        self.assertEqual(self.update(client=client, announcement_enabled='on', announcement_message='x').status_code, 403)
        self.assertFalse(self.current().announcement_enabled)
        self.assertNotContains(client.get(reverse('admin:index')), 'Platform settings')

    def test_other_model_permissions_do_not_open_the_settings(self):
        staff = self.staff_with('view_user', 'change_user', email='accounts@nyu.edu')
        self.assertEqual(self.signed_in_as(staff).get(self.settings_page).status_code, 403)

    def test_the_administrators_group_holds_the_settings_permissions(self):
        sync_administrator_group()
        codenames = set(self.mod.groups.get(name=ADMIN_GROUP_NAME).permissions.values_list('codename', flat=True))
        self.assertTrue({'view_platformsettings', 'change_platformsettings'} <= codenames)
        self.assertNotIn('delete_platformsettings', codenames)
        self.assertNotIn('add_platformsettings', codenames)

    def test_an_existing_administrators_group_gets_the_new_permissions_after_migrate(self):
        group = self.mod.groups.get(name=ADMIN_GROUP_NAME)
        group.permissions.remove(*Permission.objects.filter(codename__in=['view_platformsettings', 'change_platformsettings']))
        self.assertEqual(self.signed_in_as(self.mod).get(self.settings_page).status_code, 403)
        sync_administrator_group()
        self.assertEqual(self.signed_in_as(self.mod).get(self.settings_page).status_code, 200)
