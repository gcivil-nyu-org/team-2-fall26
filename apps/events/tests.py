from datetime import datetime, timezone as dt_timezone
from io import StringIO
from html import escape
from unittest.mock import patch
from urllib.error import URLError

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase

from .campus import BROOKLYN, ONLINE, OTHER, WASHINGTON_SQUARE, campus_for
from .engage import CAREER_CATEGORY, FeedError, is_career_event, MAX_FEED_BYTES, NoRedirects, parse_feed, sync_feed
from .models import Event, EventFeedState

NOW = datetime(2026, 11, 16, 12, tzinfo=dt_timezone.utc)


def item(source_id='123', title='Career workshop', start='Mon, 16 Nov 2026 23:00:00 GMT',
         end='Tue, 17 Nov 2026 01:00:00 GMT', status='confirmed', category=CAREER_CATEGORY,
         description='<p>Meet employers.</p><script>alert(1)</script>', url=None, location='Brooklyn'):
    return f'''<item><title>{title}</title><link>{url or f'https://engage.nyu.edu/event/{source_id}'}</link>
    <description><![CDATA[{description}]]></description><category>{escape(category)}</category>
    <start xmlns="events">{start}</start><end xmlns="events">{end}</end>
    <location xmlns="events">{escape(location)}</location><host xmlns="events">Career Hub</host>
    <status xmlns="events">{status}</status></item>'''


def feed(*items):
    return ('<rss version="2.0"><channel>' + ''.join(items or [item()]) + '</channel></rss>').encode()


class ImportTests(TestCase):
    def test_repeat_sync_updates_in_place_and_replaces_categories(self):
        sync_feed(feed())
        event = Event.objects.get()
        self.assertEqual(event.description, 'Meet employers.')
        self.assertEqual(event.starts_at.hour, 23)
        sync_feed(feed(item(title='New title', status='cancelled', category='Arts')))
        event.refresh_from_db()
        self.assertEqual(Event.objects.count(), 1)
        self.assertEqual(event.title, 'New title')
        self.assertEqual(event.status, 'cancelled')
        self.assertEqual(list(event.categories.values_list('name', flat=True)), ['Arts'])

    def test_bad_feed_preserves_data_and_refresh_time(self):
        sync_feed(feed())
        original = EventFeedState.objects.get().last_success_at
        for bad in (b'<html>Oops</html>', b'<rss>', b'<rss><channel/></rss>',
                    b'<!DOCTYPE rss [<!ENTITY x SYSTEM "file:///etc/passwd">]><rss><channel>&x;</channel></rss>'):
            with self.subTest(bad=bad), self.assertRaises(FeedError):
                sync_feed(bad)
            self.assertEqual(EventFeedState.objects.get().last_success_at, original)
            self.assertEqual(Event.objects.count(), 1)

    def test_invalid_items_are_reported_and_missing_items_are_retained(self):
        sync_feed(feed(item(), item('456')))
        imported, skipped = sync_feed(feed(item(), item('789', start='bad'),
                                          item('333', url='javascript:alert(1)')))
        self.assertEqual((imported, skipped), (1, 2))
        self.assertEqual(Event.objects.count(), 2)
        self.assertEqual(EventFeedState.objects.get().skipped_count, 2)

    def test_conflicting_duplicates_abort_whole_import(self):
        with self.assertRaises(FeedError):
            sync_feed(feed(item(), item(title='Different')))
        self.assertFalse(Event.objects.exists())

    def test_title_with_bare_ampersand_is_preserved(self):
        records, skipped = parse_feed(feed(item(title='Animation Q&amp;A!')))
        self.assertEqual(records['123']['title'], 'Animation Q&A!')
        self.assertEqual(skipped, 0)

    def test_feed_size_and_redirect_limits(self):
        with self.assertRaises(FeedError):
            parse_feed(b' ' * (MAX_FEED_BYTES + 1))
        with self.assertRaises(FeedError):
            NoRedirects().redirect_request(None, None, 302, '', {}, 'http://127.0.0.1/')

    def test_download_failure_returns_command_error_and_preserves_data(self):
        sync_feed(feed())
        with patch('apps.events.engage.download_feed', side_effect=URLError('offline')):
            with self.assertRaises(CommandError):
                call_command('sync_engage_events', stdout=StringIO())
        self.assertEqual(Event.objects.count(), 1)

    def test_database_failure_rolls_back_entire_batch(self):
        sync_feed(feed())
        original = EventFeedState.objects.get().last_success_at
        with patch('apps.events.models.EventCategory.objects.get_or_create', side_effect=RuntimeError('db problem')):
            with self.assertRaises(RuntimeError):
                sync_feed(feed(item(title='Changed')))
        self.assertEqual(Event.objects.get().title, 'Career workshop')
        self.assertEqual(EventFeedState.objects.get().last_success_at, original)


class CareerEventTests(SimpleTestCase):
    def test_career_categories(self):
        self.assertTrue(is_career_event('Weekly meeting', [CAREER_CATEGORY]))
        self.assertTrue(is_career_event('Weekly meeting', ['Social', 'Professional Networking']))
        self.assertFalse(is_career_event('Weekly meeting', ['Mentorship & Advising', 'Business']))

    def test_career_title_keywords(self):
        for title in ('Healthcare Management Careers + Mini Resume Workshop', 'Résumé clinic', 'Summer internships 101',
                      'Gordon Dyal Information Session', 'Info session with Google', 'Spring Job Fair',
                      'LinkedIn headshots', 'Coffee chats with alumni', 'Career fair prep'):
            with self.subTest(title=title):
                self.assertTrue(is_career_event(title, ['Social']))

    def test_words_that_only_look_like_career_words(self):
        for title in ('Recruitment Committee Meetings', 'Resumed choir rehearsal', 'Carefree game night',
                      'Stuck on Repeat', 'Information about the trip'):
            with self.subTest(title=title):
                self.assertFalse(is_career_event(title, ['Social']))


class CampusTests(SimpleTestCase):
    # #26: real locations from the Engage feed.
    def test_washington_square(self):
        for location in ('Kimmel 802', 'KIMMEL CENTER FOR UNIVERSITY LIFE - KC 905/907', 'GCASL 461', 'GC 269',
                         'Global Center for Academic and Spiritual Life, Room 288', 'LL2 Bobst Library',
                         '25 W 4th St, 3rd Floor, Room 327', '194 Mercer, Room 208', '19 UP, Room 222',
                         '7 East 12th Street', 'KMC 2-65', 'Silver Center, 104', 'WWH 13th-floor Lounge',
                         '721 Broadway', '18 Washington Place, Room LL04', 'UC-25', 'UC-50 (Paulson Auditorium)',
                         'Meyer 626', 'Washington Square Park', 'Eisner & Lubin Auditorium'):
            with self.subTest(location=location):
                self.assertEqual(campus_for(location), WASHINGTON_SQUARE)

    def test_brooklyn(self):
        for location in ('2 MTC Rm. 801', 'Tandon Prayer Room 2MTC Rm 807', '6MTC Jasper Kane Entrance',
                         'Room 203 at 6 MetroTech Center', '2 metro tech RM 1054', '370 Jay St. Rm. 1201',
                         '370 J, room 1201', 'C2Smart Room RH460', 'NYU MakerSpace',
                         'Sony October Audio Institute Studio in the media commons'):
            with self.subTest(location=location):
                self.assertEqual(campus_for(location), BROOKLYN)

    def test_online(self):
        for location in ('https://nyu.zoom.us/j/4406557186', 'Zoom', 'https://meet.google.com/abc-defg-hij', 'Online',
                         'Kimmel 802 or on Zoom'):
            with self.subTest(location=location):
                self.assertEqual(campus_for(location), ONLINE)

    def test_places_that_cannot_be_placed_safely_are_other(self):
        for location in ('', None, 'The Metropolitan Museum of Art', 'Roebling Rink at Brooklyn Bridge Park',
                         'Bryant Park', 'T-201', 'Room 825', '1 Broadway Theatre', '345 East 24th St'):
            with self.subTest(location=location):
                self.assertEqual(campus_for(location), OTHER)


@patch('apps.events.views.timezone.now', return_value=NOW)
class EventAPITests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='events', email='events@nyu.edu', password='test-password')
        self.client.force_login(self.user)
        with patch('apps.events.engage.timezone.now', return_value=NOW):
            sync_feed(feed(item(), item('456', title='Art tour', category='Arts'),
                       item('789', status='cancelled'),
                       item('888', start='Sun, 15 Nov 2026 12:00:00 GMT', end='Sun, 15 Nov 2026 13:00:00 GMT')))

    def test_authentication_required_and_read_only(self, now):
        self.client.logout()
        self.assertEqual(self.client.get('/api/events/').status_code, 401)
        self.assertEqual(self.client.get('/api/events/1/').status_code, 401)
        self.client.force_login(self.user)
        self.assertEqual(self.client.post('/api/events/').status_code, 405)

    def test_discovery_excludes_cancelled_and_past_events(self, now):
        data = self.client.get('/api/events/').json()
        self.assertEqual(data['count'], 2)
        self.assertTrue(data['last_synced_at'])
        self.assertEqual(set(data['categories']), {'Arts', CAREER_CATEGORY})
        self.assertNotIn('description', data['events'][0])

    def test_old_and_already_started_events_do_not_appear_even_if_they_end_later(self, now):
        sync_feed(feed(
            item('111', title='October series', start='Thu, 01 Oct 2026 12:00:00 GMT',
                 end='Tue, 01 Dec 2026 12:00:00 GMT', category='Old series'),
            item('222', title='Started earlier today', start='Mon, 16 Nov 2026 11:00:00 GMT',
                 end='Mon, 16 Nov 2026 17:00:00 GMT', category='In progress'),
            item('333', title='Starting now', start='Mon, 16 Nov 2026 12:00:00 GMT',
                 end='Mon, 16 Nov 2026 17:00:00 GMT'),
        ))
        data = self.client.get('/api/events/').json()
        self.assertEqual(data['count'], 2)
        self.assertNotIn('Old series', data['categories'])
        self.assertNotIn('In progress', data['categories'])
        # Selecting historical dates cannot reintroduce events we can no longer attend.
        old = self.client.get('/api/events/', {'date_from': '2026-10-01', 'date_to': '2026-10-31'}).json()
        self.assertEqual(old['events'], [])

    def test_discovery_removes_event_once_its_start_passes(self, now):
        self.assertEqual(self.client.get('/api/events/').json()['count'], 2)
        now.return_value = datetime(2026, 11, 16, 23, 1, tzinfo=dt_timezone.utc)
        self.assertEqual(self.client.get('/api/events/').json()['count'], 0)

    def test_career_category_and_text_search(self, now):
        for params in ({'career': 'true'}, {'category': CAREER_CATEGORY}, {'q': 'workshop'}):
            data = self.client.get('/api/events/', params).json()
            self.assertEqual(data['count'], 1)
            self.assertEqual(data['events'][0]['title'], 'Career workshop')
        self.assertEqual(self.client.get('/api/events/', {'q': 'Career Hub'}).json()['count'], 2)
        self.assertEqual(self.client.get('/api/events/', {'career': 'true', 'category': 'Arts'}).json()['count'], 0)

    def test_career_filter_includes_career_events_tagged_differently(self, now):
        # #24: Engage tags many career events with other categories.
        sync_feed(feed(
            item('501', title='USWIB x SWIB: Resume Review + Networking', category='ThoughtfulLearning'),
            item('502', title='BNP Paribas Markets Info Session', category='Social'),
            item('503', title='Alumni mixer', category='Professional Networking'),
            item('504', title='Recruitment Committee Meetings', category='Fundraising'),
            item('505', title='Stuck on Repeat', category='Mentorship & Advising'),
        ))
        data = self.client.get('/api/events/', {'career': 'true'}).json()
        self.assertEqual(
            {event['title'] for event in data['events']},
            {'Career workshop', 'USWIB x SWIB: Resume Review + Networking', 'BNP Paribas Markets Info Session',
             'Alumni mixer'},
        )
        self.assertTrue(all(event['is_career'] for event in data['events']))
        everything = {event['title']: event['is_career'] for event in self.client.get('/api/events/').json()['events']}
        self.assertFalse(everything['Recruitment Committee Meetings'])
        self.assertFalse(everything['Stuck on Repeat'])
        self.assertFalse(everything['Art tour'])

    def test_detail_says_whether_an_event_is_career(self, now):
        career = Event.objects.get(source_id='123')
        art = Event.objects.get(source_id='456')
        self.assertTrue(self.client.get(f'/api/events/{career.pk}/').json()['event']['is_career'])
        self.assertFalse(self.client.get(f'/api/events/{art.pk}/').json()['event']['is_career'])

    def test_resync_updates_career_flag_when_an_event_changes(self, now):
        sync_feed(feed(item('456', title='Art tour and portfolio networking', category='Arts')))
        self.assertTrue(Event.objects.get(source_id='456').is_career)
        sync_feed(feed(item('456', title='Art tour', category='Arts')))
        self.assertFalse(Event.objects.get(source_id='456').is_career)

    def test_campus_filter(self, now):
        sync_feed(feed(
            item('601', title='Kimmel mixer', location='Kimmel 802', category='Social'),
            item('602', title='Tandon hack night', location='6 MetroTech Center', category='Social'),
            item('603', title='Zoom panel', location='https://nyu.zoom.us/j/123', category='Arts'),
            item('604', title='Museum trip', location='The Metropolitan Museum of Art', category='Arts'),
        ))
        def titles(**params):
            return {event['title'] for event in self.client.get('/api/events/', params).json()['events']}
        self.assertEqual(titles(campus='washington-square'), {'Kimmel mixer'})
        self.assertEqual(titles(campus='brooklyn'), {'Tandon hack night'})
        self.assertEqual(titles(campus='online'), {'Zoom panel'})
        # "Brooklyn" alone isn't a campus, so the default test events are "other".
        self.assertEqual(titles(campus='other'), {'Museum trip', 'Career workshop', 'Art tour'})
        self.assertEqual(titles(campus='online', category='Arts'), {'Zoom panel'})
        self.assertEqual(titles(campus='brooklyn', category='Arts'), set())
        self.assertEqual(titles(campus='washington-square', q='mixer', date_from='2026-11-16'), {'Kimmel mixer'})

    def test_each_event_says_its_campus(self, now):
        sync_feed(feed(item('601', title='Kimmel mixer', location='Kimmel 802')))
        data = self.client.get('/api/events/', {'campus': 'washington-square'}).json()
        self.assertEqual(data['events'][0]['campus'], 'washington-square')
        self.assertEqual(data['events'][0]['campus_label'], 'Washington Square')
        event = Event.objects.get(source_id='601')
        self.assertEqual(self.client.get(f'/api/events/{event.pk}/').json()['event']['campus_label'], 'Washington Square')

    def test_an_unknown_campus_is_400(self, now):
        response = self.client.get('/api/events/', {'campus': 'abu-dhabi'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['detail'], 'Choose a valid campus.')

    def test_resync_updates_the_campus_when_the_location_changes(self, now):
        sync_feed(feed(item('456', title='Art tour', category='Arts', location='GCASL 461')))
        self.assertEqual(Event.objects.get(source_id='456').campus, WASHINGTON_SQUARE)
        sync_feed(feed(item('456', title='Art tour', category='Arts', location='2 MTC Rm 801')))
        self.assertEqual(Event.objects.get(source_id='456').campus, BROOKLYN)

    def test_date_filter_uses_eastern_day_not_utc_day(self, now):
        # End is Nov 17 UTC, but both start/end occur on Nov 16 Eastern.
        self.assertEqual(self.client.get('/api/events/', {'date_from': '2026-11-17'}).json()['count'], 0)
        self.assertEqual(self.client.get('/api/events/', {'date_to': '2026-11-16'}).json()['count'], 2)

    def test_dst_date_boundaries(self, now):
        EventFeedState.objects.update(last_success_at=None)
        with patch('apps.events.views.timezone.now', return_value=datetime(2026, 10, 31, tzinfo=dt_timezone.utc)):
            sync_feed(feed(item('999', start='Mon, 02 Nov 2026 04:00:00 GMT', end='Mon, 02 Nov 2026 04:30:00 GMT')))
            # 23:00 EST on Nov 1, the 25-hour day when clocks move back.
            data = self.client.get('/api/events/', {'date_from': '2026-11-01', 'date_to': '2026-11-01'}).json()
            self.assertEqual([event['title'] for event in data['events']], ['Career workshop'])

    def test_bad_filters_are_400(self, now):
        for params in ({'date_from': '2026-02-30'}, {'date_to': 'nonsense'}, {'page': 'bad'}, {'page': '0'},
                       {'date_from': '2026-11-20', 'date_to': '2026-11-19'}):
            with self.subTest(params=params):
                self.assertEqual(self.client.get('/api/events/', params).status_code, 400)

    def test_detail_retains_cancelled_notice_and_safe_description(self, now):
        event = Event.objects.get(source_id='789')
        data = self.client.get(f'/api/events/{event.pk}/').json()['event']
        self.assertEqual(data['status'], 'cancelled')
        self.assertEqual(data['description'], 'Meet employers.')
        self.assertEqual(self.client.get('/api/events/99999/').status_code, 404)

    def test_pagination_is_stable_without_duplicates(self, now):
        sync_feed(feed(*(item(str(n)) for n in range(1000, 1030))))
        one = self.client.get('/api/events/').json()
        two = self.client.get('/api/events/', {'page': 2}).json()
        self.assertEqual(one['count'], 32)
        self.assertEqual(len(one['events']), 24)
        self.assertEqual(len(two['events']), 8)
        self.assertFalse({x['id'] for x in one['events']} & {x['id'] for x in two['events']})

    def test_missing_or_old_sync_is_reported(self, now):
        EventFeedState.objects.update(last_success_at=NOW.replace(day=14))
        self.assertTrue(self.client.get('/api/events/').json()['stale'])
        Event.objects.all().delete()
        EventFeedState.objects.all().delete()
        data = self.client.get('/api/events/').json()
        self.assertTrue(data['stale'])
        self.assertIsNone(data['last_synced_at'])
        self.assertEqual(data['events'], [])


@patch('apps.events.views.timezone.now', return_value=NOW)
class SaveEventTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='save', email='save@nyu.edu')
        self.other = get_user_model().objects.create_user(username='other', email='other@nyu.edu')
        self.client.force_login(self.user)
        sync_feed(feed())
        self.event = Event.objects.get()
        self.url = f'/api/events/{self.event.pk}/save/'

    def test_save_is_idempotent_private_and_persistent(self, now):
        from .models import SavedEvent
        self.assertEqual(self.client.put(self.url).json(), {'saved': True})
        self.client.put(self.url)
        self.assertEqual(SavedEvent.objects.count(), 1)
        self.assertTrue(self.client.get(f'/api/events/{self.event.pk}/').json()['event']['is_saved'])
        calendar = '/api/study/calendar/?week=2026-11-16'
        self.assertEqual(len(self.client.get(calendar).json()['events']), 1)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(calendar).json()['events'], [])
        self.client.delete(self.url)
        self.assertEqual(SavedEvent.objects.count(), 1)
        self.client.force_login(self.user)
        self.client.delete(self.url)
        self.assertEqual(self.client.get(calendar).json()['events'], [])

    def test_cancellation_updates_calendar_and_can_be_unsaved(self, now):
        self.client.put(self.url)
        Event.objects.filter(pk=self.event.pk).update(status='cancelled')
        self.assertEqual(self.client.put(self.url).status_code, 400)
        events = self.client.get('/api/study/calendar/?week=2026-11-16').json()['events']
        self.assertEqual(events[0]['status'], 'cancelled')
        self.assertEqual(self.client.delete(self.url).status_code, 200)

    def test_missing_event_cannot_be_saved(self, now):
        self.assertEqual(self.client.put('/api/events/999999/save/').status_code, 404)

    def test_login_methods_and_past_events(self, now):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        now.return_value = datetime(2026, 11, 18, tzinfo=dt_timezone.utc)
        self.assertEqual(self.client.put(self.url).status_code, 400)
        self.client.logout()
        self.assertEqual(self.client.put(self.url).status_code, 401)


class CareerBackfillTests(TestCase):
    def test_migration_marks_events_imported_before_the_career_flag(self):
        from importlib import import_module

        from django.apps import apps

        with patch('apps.events.engage.timezone.now', return_value=NOW):
            sync_feed(feed(item(), item('456', title='Art tour', category='Arts'),
                           item('457', title='Resume review', category='Arts')))
        Event.objects.update(is_career=False)
        import_module('apps.events.migrations.0003_event_is_career').mark_career_events(apps, None)
        self.assertEqual(set(Event.objects.filter(is_career=True).values_list('source_id', flat=True)), {'123', '457'})


class CampusBackfillTests(TestCase):
    def test_migration_places_events_imported_before_the_campus_field(self):
        from importlib import import_module

        from django.apps import apps

        with patch('apps.events.engage.timezone.now', return_value=NOW):
            sync_feed(feed(item('1', location='Kimmel 802'), item('2', location='2 MTC Rm 801'),
                           item('3', location='Zoom'), item('4', location='Bryant Park')))
        Event.objects.update(campus=OTHER)
        import_module('apps.events.migrations.0004_event_campus').set_campuses(apps, None)
        self.assertEqual(dict(Event.objects.values_list('source_id', 'campus')),
                         {'1': WASHINGTON_SQUARE, '2': BROOKLYN, '3': ONLINE, '4': OTHER})


@patch('apps.events.views.timezone.now', return_value=NOW)
class InviteEventTests(TestCase):
    # #25: invite a friend to an NYU event.
    def setUp(self):
        from apps.social.models import FriendRequest

        User = get_user_model()
        self.sam = User.objects.create_user(username='sam', email='sam@nyu.edu', first_name='Sam')
        self.kim = User.objects.create_user(username='kim', email='kim@nyu.edu', first_name='Kim')
        self.stranger = User.objects.create_user(username='lee', email='lee@nyu.edu')
        FriendRequest.objects.create(sender=self.sam, recipient=self.kim).accept()
        with patch('apps.events.engage.timezone.now', return_value=NOW):
            sync_feed(feed(item(), item('789', status='cancelled'),
                           item('888', start='Sun, 15 Nov 2026 12:00:00 GMT', end='Sun, 15 Nov 2026 13:00:00 GMT')))
        self.event = Event.objects.get(source_id='123')
        self.client.force_login(self.sam)

    def invite(self, event=None, **body):
        return self.client.post(f'/api/events/{(event or self.event).pk}/invite/',
                                {'friend_id': self.kim.pk, **body}, content_type='application/json')

    def conversation(self, viewer, friend):
        self.client.force_login(viewer)
        return self.client.get(f'/api/social/messages/{friend.pk}/').json()['messages']

    def test_inviting_a_friend_sends_the_event_as_a_message(self, now):
        from apps.social.models import DirectMessage

        response = self.invite(note='Want to go together?')
        self.assertEqual(response.status_code, 201)
        shared = response.json()['message']['shared_event']
        self.assertEqual(shared['id'], self.event.pk)
        self.assertEqual(shared['title'], 'Career workshop')
        self.assertTrue(shared['available'])
        message = DirectMessage.objects.get()
        self.assertEqual((message.sender, message.recipient, message.body), (self.sam, self.kim, 'Want to go together?'))
        self.assertTrue(message.shares_event)

    def test_the_note_is_optional(self, now):
        response = self.invite()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['message']['body'], '')

    def test_inviting_saves_the_event_to_your_own_calendar_once(self, now):
        from .models import SavedEvent

        self.client.put(f'/api/events/{self.event.pk}/save/')
        self.assertTrue(self.invite().json()['saved'])
        self.invite()
        self.assertEqual(SavedEvent.objects.filter(owner=self.sam, event=self.event).count(), 1)
        self.assertFalse(SavedEvent.objects.filter(owner=self.kim).exists())

    def test_the_friend_sees_the_invite_and_can_save_it_to_their_calendar(self, now):
        self.invite(note='Join me?')
        messages = self.conversation(self.kim, self.sam)
        self.assertEqual(len(messages), 1)
        shared = messages[0]['shared_event']
        self.assertEqual(shared['title'], 'Career workshop')
        self.assertEqual(shared['location'], 'Brooklyn')
        self.assertFalse(shared['is_saved'])
        self.assertFalse(messages[0]['is_mine'])
        self.assertEqual(self.client.put(f'/api/events/{self.event.pk}/save/').json(), {'saved': True})
        self.assertTrue(self.conversation(self.kim, self.sam)[0]['shared_event']['is_saved'])
        # Each person's is_saved is their own.
        self.assertTrue(self.conversation(self.sam, self.kim)[0]['shared_event']['is_saved'])

    def test_an_invite_counts_as_an_unread_message(self, now):
        self.invite()
        self.client.force_login(self.kim)
        self.assertEqual(self.client.get('/api/social/alerts/').json()['unread_messages'], 1)

    def test_only_friends_can_be_invited(self, now):
        from apps.social.models import DirectMessage

        for friend_id in (self.stranger.pk, self.sam.pk, 99999):
            with self.subTest(friend_id=friend_id):
                self.assertEqual(self.invite(friend_id=friend_id).status_code, 404)
        self.kim.is_active = False
        self.kim.save()
        self.assertEqual(self.invite().status_code, 404)
        self.assertFalse(DirectMessage.objects.exists())

    def test_only_upcoming_confirmed_events(self, now):
        from .models import SavedEvent

        for source_id in ('789', '888'):
            with self.subTest(source_id=source_id):
                response = self.invite(Event.objects.get(source_id=source_id))
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()['detail'], 'You can only invite friends to upcoming events.')
        self.assertFalse(SavedEvent.objects.exists())
        self.assertEqual(self.client.post('/api/events/99999/invite/', {'friend_id': self.kim.pk},
                                          content_type='application/json').status_code, 404)

    def test_bad_requests(self, now):
        url = f'/api/events/{self.event.pk}/invite/'
        self.assertEqual(self.client.post(url, 'not json', content_type='application/json').status_code, 400)
        self.assertEqual(self.client.post(url, [1], content_type='application/json').status_code, 400)
        for body, field in (({'friend_id': True}, 'friend_id'), ({'friend_id': ''}, 'friend_id'), ({}, 'friend_id'),
                            ({'friend_id': self.kim.pk, 'note': 5}, 'note'),
                            ({'friend_id': self.kim.pk, 'note': 'x' * 2001}, 'note')):
            with self.subTest(body=body):
                response = self.client.post(url, body, content_type='application/json')
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.json()['errors'])

    def test_sign_in_and_post_are_required(self, now):
        self.assertEqual(self.client.get(f'/api/events/{self.event.pk}/invite/').status_code, 405)
        self.client.logout()
        self.assertEqual(self.invite().status_code, 401)

    def test_a_cancelled_event_still_shows_in_the_conversation_as_cancelled(self, now):
        self.invite()
        Event.objects.filter(pk=self.event.pk).update(status='cancelled')
        shared = self.conversation(self.kim, self.sam)[0]['shared_event']
        self.assertTrue(shared['available'])
        self.assertEqual(shared['status'], 'cancelled')

    def test_an_event_that_no_longer_exists_is_unavailable(self, now):
        self.invite(note='Still keen?')
        self.event.delete()
        message = self.conversation(self.kim, self.sam)[0]
        self.assertEqual(message['shared_event'], {'available': False})
        self.assertEqual(message['body'], 'Still keen?')

    def test_plain_messages_and_shared_posts_have_no_event(self, now):
        self.client.post(f'/api/social/messages/{self.kim.pk}/', {'body': 'Hi'}, content_type='application/json')
        self.assertIsNone(self.conversation(self.sam, self.kim)[0]['shared_event'])


@patch('apps.events.views.timezone.now', return_value=NOW)
class FriendsGoingTests(TestCase):
    # #27: friends who saved an event to their calendar are "going".
    def setUp(self):
        from apps.social.models import FriendRequest

        User = get_user_model()
        def user(name, **extra):
            return User.objects.create_user(username=name, email=f'{name}@nyu.edu', first_name=name.title(), **extra)
        self.me = user('jane')
        self.sam, self.kim, self.lee, self.pat = user('sam'), user('kim'), user('lee'), user('pat')
        self.stranger = user('alex')
        self.sam_friendship = FriendRequest.objects.create(sender=self.me, recipient=self.sam)
        self.sam_friendship.accept()
        FriendRequest.objects.create(sender=self.kim, recipient=self.me).accept()
        FriendRequest.objects.create(sender=self.me, recipient=self.lee).accept()
        FriendRequest.objects.create(sender=self.me, recipient=self.pat)  # still pending
        with patch('apps.events.engage.timezone.now', return_value=NOW):
            sync_feed(feed(item(), item('456', title='Art tour', category='Arts')))
        self.event = Event.objects.get(source_id='123')
        self.art = Event.objects.get(source_id='456')
        self.client.force_login(self.me)

    def save(self, *people, event=None):
        from .models import SavedEvent

        for person in people:
            SavedEvent.objects.create(owner=person, event=event or self.event)

    def detail(self, event=None):
        return self.client.get(f'/api/events/{(event or self.event).pk}/').json()['event']

    def listed(self, **params):
        return {event['title']: event['friends_going_count'] for event in self.client.get('/api/events/', params).json()['events']}

    def test_friends_who_saved_the_event_are_going(self, now):
        self.save(self.sam, self.kim)
        going = self.detail()['friends_going']
        self.assertEqual([friend['first_name'] for friend in going], ['Kim', 'Sam'])
        self.assertEqual(self.detail()['friends_going_count'], 2)
        sam = next(friend for friend in going if friend['first_name'] == 'Sam')
        self.assertEqual(sam['friendship_id'], self.sam_friendship.pk)
        self.assertEqual(sam['id'], self.sam.pk)

    def test_only_accepted_active_friends_count(self, now):
        self.lee.is_active = False
        self.lee.save()
        self.save(self.stranger, self.pat, self.lee, self.sam)
        self.assertEqual([friend['first_name'] for friend in self.detail()['friends_going']], ['Sam'])
        self.assertEqual(self.listed()['Career workshop'], 1)

    def test_you_are_not_listed_as_your_own_friend(self, now):
        self.save(self.me)
        self.assertEqual(self.detail()['friends_going'], [])
        self.assertTrue(self.detail()['is_saved'])

    def test_a_removed_friend_no_longer_counts(self, now):
        self.save(self.sam)
        self.sam_friendship.delete()
        self.assertEqual(self.detail()['friends_going'], [])
        self.assertEqual(self.listed()['Career workshop'], 0)

    def test_friends_who_turned_off_the_setting_are_left_out(self, now):
        self.sam.show_event_attendance = False
        self.sam.save()
        self.save(self.sam, self.kim)
        self.assertEqual([friend['first_name'] for friend in self.detail()['friends_going']], ['Kim'])
        self.assertEqual(self.listed()['Career workshop'], 1)

    def test_friends_privacy_settings_still_apply(self, now):
        self.sam.show_email = False
        self.sam.save()
        self.save(self.sam)
        self.assertIsNone(self.detail()['friends_going'][0]['email'])

    def test_the_list_counts_friends_going_per_event(self, now):
        self.save(self.sam, self.kim)
        self.save(self.lee, event=self.art)
        self.assertEqual(self.listed(), {'Career workshop': 2, 'Art tour': 1})

    def test_friends_going_filter(self, now):
        self.assertEqual(self.listed(friends='true'), {})
        self.save(self.sam, event=self.art)
        self.save(self.stranger)
        self.assertEqual(self.listed(friends='true'), {'Art tour': 1})
        self.assertEqual(self.listed(friends='true', category='Arts'), {'Art tour': 1})
        self.assertEqual(self.listed(friends='true', category=CAREER_CATEGORY), {})

    def test_your_own_save_does_not_make_an_event_a_friends_event(self, now):
        self.save(self.me)
        self.assertEqual(self.listed(friends='true'), {})

    def test_nobody_going(self, now):
        self.assertEqual(self.detail()['friends_going'], [])
        self.assertEqual(self.listed(), {'Career workshop': 0, 'Art tour': 0})


@patch('apps.events.views.timezone.now', return_value=NOW)
class RecommendationTests(TestCase):
    # #33: recommendations from the student's interests and saved events.
    def setUp(self):
        from apps.social.models import FriendRequest

        User = get_user_model()
        self.me = User.objects.create_user(username='jane', email='jane@nyu.edu')
        self.sam = User.objects.create_user(username='sam', email='sam@nyu.edu')
        FriendRequest.objects.create(sender=self.me, recipient=self.sam).accept()
        self.client.force_login(self.me)

        def at(day, hour=23):
            return f'{day} Nov 2026 {hour}:00:00 GMT'

        with patch('apps.events.engage.timezone.now', return_value=NOW):
            sync_feed(feed(
                item('1', title='Career workshop', start='Tue, ' + at(17, 20), end='Tue, ' + at(17)),
                item('2', title='Art tour', category='Arts', start='Wed, ' + at(18), end='Wed, ' + at(18, 23)),
                item('3', title='Gallery night', category='Arts', start='Fri, ' + at(20), end='Fri, ' + at(20, 23)),
                item('4', title='Pickup soccer', category='Athletics', start='Wed, ' + at(18), end='Wed, ' + at(18, 23)),
                item('5', title='Cancelled show', category='Arts', status='cancelled', start='Wed, ' + at(18), end='Wed, ' + at(18, 23)),
                item('6', title='Old exhibit', category='Arts', start='Sun, 15 Nov 2026 12:00:00 GMT', end='Sun, 15 Nov 2026 13:00:00 GMT'),
                item('7', title='Spring concert', category='Music', start='Sat, ' + at(21), end='Sat, ' + at(21, 23)),
            ))
        self.events = {event.title: event for event in Event.objects.all()}

    def interests(self, *names):
        return self.client.put('/api/events/interests/', {'categories': list(names)}, content_type='application/json')

    def recommended(self):
        return self.client.get('/api/events/recommended/').json()

    def titles(self):
        return [event['title'] for event in self.recommended()['recommendations']]

    def save(self, title, owner=None):
        from .models import SavedEvent

        SavedEvent.objects.create(owner=owner or self.me, event=self.events[title])

    def test_sign_in_is_required(self, now):
        self.client.logout()
        self.assertEqual(self.client.get('/api/events/interests/').status_code, 401)
        self.assertEqual(self.interests('Arts').status_code, 401)
        self.assertEqual(self.client.get('/api/events/recommended/').status_code, 401)
        self.assertEqual(self.client.post('/api/events/recommended/').status_code, 405)

    def test_interests_start_empty_and_list_upcoming_categories(self, now):
        body = self.client.get('/api/events/interests/').json()
        self.assertEqual(body['interests'], [])
        self.assertEqual(body['available'], ['Arts', 'Athletics', 'Music', CAREER_CATEGORY])

    def test_saving_interests_replaces_the_list(self, now):
        self.assertEqual(self.interests('Arts', 'Music').json()['interests'], ['Arts', 'Music'])
        self.assertEqual(self.interests('Music', 'Athletics', 'Music').json()['interests'], ['Athletics', 'Music'])
        self.assertEqual(self.client.get('/api/events/interests/').json()['interests'], ['Athletics', 'Music'])
        self.assertEqual(self.interests().json()['interests'], [])

    def test_interests_are_private_to_each_student(self, now):
        self.interests('Arts')
        self.client.force_login(self.sam)
        self.assertEqual(self.client.get('/api/events/interests/').json()['interests'], [])

    def test_bad_interests_are_400_and_change_nothing(self, now):
        from .models import EventCategory

        self.interests('Arts')
        for body in ({'categories': ['Arts', 'Not a category']}, {'categories': 'Arts'}, {'categories': [1]},
                     {'categories': ['Ar\x00ts']}, {}, ['Arts']):
            with self.subTest(body=body):
                response = self.client.put('/api/events/interests/', body, content_type='application/json')
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()['errors']['categories'], ['Choose interests from the list.'])
        self.assertEqual(self.client.put('/api/events/interests/', '{', content_type='application/json').status_code, 400)
        names = [f'Club {number}' for number in range(21)]
        EventCategory.objects.bulk_create(EventCategory(name=name) for name in names)
        response = self.interests(*names)
        self.assertEqual(response.json()['errors']['categories'], ['Choose up to 20 interests.'])
        self.assertEqual(self.interests(*names[:20]).status_code, 200)

    def test_a_picked_category_with_no_upcoming_events_stays_available(self, now):
        from .models import EventCategory

        EventCategory.objects.create(name='Film')
        self.interests('Film')
        self.assertIn('Film', self.client.get('/api/events/interests/').json()['available'])

    def test_no_interests_or_saves_asks_for_interests(self, now):
        self.assertEqual(self.recommended(), {'recommendations': [], 'interests': [], 'needs_interests': True})

    def test_events_in_your_interests_are_recommended_with_a_reason(self, now):
        self.interests('Arts')
        body = self.recommended()
        self.assertEqual([event['title'] for event in body['recommendations']], ['Art tour', 'Gallery night'])
        self.assertEqual(body['recommendations'][0]['reason'], 'Because you’re interested in Arts')
        self.assertEqual(body['recommendations'][0]['matched_interests'], ['Arts'])
        self.assertEqual(body['interests'], ['Arts'])
        self.assertFalse(body['needs_interests'])

    def test_cancelled_past_and_saved_events_are_not_recommended(self, now):
        self.interests('Arts')
        self.save('Art tour')
        self.assertEqual(self.titles(), ['Gallery night'])

    def test_events_matching_more_interests_rank_first(self, now):
        from .models import EventCategory

        self.events['Spring concert'].categories.add(EventCategory.objects.get(name='Arts'))
        self.interests('Arts', 'Music')
        recommendations = self.recommended()['recommendations']
        self.assertEqual([event['title'] for event in recommendations], ['Spring concert', 'Art tour', 'Gallery night'])
        self.assertEqual(recommendations[0]['reason'], 'Because you’re interested in Arts and Music')

    def test_categories_of_saved_events_count_as_interests_too(self, now):
        self.save('Art tour')
        body = self.recommended()
        self.assertEqual([event['title'] for event in body['recommendations']], ['Gallery night'])
        self.assertEqual(body['recommendations'][0]['reason'], 'Similar to events you’ve saved')
        self.assertFalse(body['needs_interests'])
        # Picked interests rank above events that are only similar to saved ones.
        self.interests('Music')
        self.assertEqual(self.titles(), ['Spring concert', 'Gallery night'])

    def test_friends_going_breaks_ties_then_soonest_first(self, now):
        self.interests('Arts', 'Athletics')
        self.assertEqual(self.titles(), ['Art tour', 'Pickup soccer', 'Gallery night'])
        self.save('Gallery night', owner=self.sam)
        recommendations = self.recommended()['recommendations']
        self.assertEqual([event['title'] for event in recommendations], ['Gallery night', 'Art tour', 'Pickup soccer'])
        self.assertEqual(recommendations[0]['friends_going_count'], 1)

    def test_at_most_six_are_recommended(self, now):
        from .models import EventCategory

        arts = EventCategory.objects.get(name='Arts')
        for event in Event.objects.filter(status='confirmed', starts_at__gt=NOW):
            event.categories.add(arts)
        for number in range(10):
            Event.objects.create(source_id=f'extra{number}', source_url='https://engage.nyu.edu/event/x', title=f'Extra {number}',
                                 starts_at=datetime(2026, 11, 25, tzinfo=dt_timezone.utc), ends_at=datetime(2026, 11, 26, tzinfo=dt_timezone.utc),
                                 status='confirmed', last_seen_at=NOW).categories.add(arts)
        self.interests('Arts')
        self.assertEqual(len(self.titles()), 6)

    def test_nothing_matches_gives_an_empty_list_without_asking_again(self, now):
        from .models import EventCategory

        EventCategory.objects.create(name='Film')
        self.interests('Film')
        self.assertEqual(self.recommended(), {'recommendations': [], 'interests': ['Film'], 'needs_interests': False})
