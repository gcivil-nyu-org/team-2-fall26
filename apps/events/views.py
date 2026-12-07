import json
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Exists, IntegerField, OuterRef, Q, Subquery, Value
from django.db.models.functions import Coalesce
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_GET, require_http_methods

from apps.accounts.models import User
from apps.social.models import DirectMessage, FriendRequest
from apps.social.views import _display_name, _message_payload, _user_summary

from .campus import CAMPUS_CHOICES
from .forms import InviteFriendForm
from .models import Event, EventCategory, EventFeedState, EventInterest, SavedEvent

EASTERN = ZoneInfo('America/New_York')


def _friendships(user):
    # #27: the student's accepted friends (both accounts active), as
    # {friend's user id: friendship id}. The friendship id is what the
    # frontend links a friend's profile with.
    return {
        friendship.recipient_id if friendship.sender_id == user.pk else friendship.sender_id: friendship.pk
        for friendship in FriendRequest.objects.accepted().involving(user).only('pk', 'sender_id', 'recipient_id')
    }


def _friends_saves(friend_ids):
    # #27: "going" means a friend saved the event to their calendar, unless
    # they turned off show_event_attendance in their privacy settings.
    return SavedEvent.objects.filter(owner_id__in=friend_ids, owner__show_event_attendance=True)


def _friends_going(event, user):
    friendships = _friendships(user)
    friends = sorted(
        (saved.owner for saved in _friends_saves(friendships).filter(event=event).select_related('owner')),
        key=lambda friend: _display_name(friend).lower(),
    )
    return [{**_user_summary(friend), 'friendship_id': friendships[friend.pk]} for friend in friends]


def payload(event, detail=False):
    result = {
        'is_saved': bool(getattr(event, 'is_saved', False)),
        'id': event.pk, 'title': event.title, 'source_url': event.source_url,
        'starts_at': event.starts_at.isoformat(), 'ends_at': event.ends_at.isoformat(),
        'location': event.location, 'host': event.host, 'status': event.status,
        'categories': [category.name for category in event.categories.all()],
        'is_career': event.is_career,
        'campus': event.campus,
        'campus_label': event.get_campus_display(),
        'friends_going_count': getattr(event, 'friends_going_count', 0),
    }
    if detail:
        result['description'] = event.description
    return result


def _upcoming_events(user, now):
    # Upcoming confirmed events, each marked with whether the student saved it
    # and how many friends are going (#27).
    events = Event.objects.filter(status='confirmed', starts_at__gt=now).annotate(is_saved=Exists(SavedEvent.objects.filter(owner=user, event=OuterRef('pk'))))
    friends_saves = _friends_saves(_friendships(user)).filter(event=OuterRef('pk'))
    events = events.annotate(friends_going_count=Coalesce(
        Subquery(friends_saves.values('event').annotate(count=Count('pk')).values('count'), output_field=IntegerField()),
        Value(0),
    ))
    return events, friends_saves


@require_GET
def events_view(request):
    if not request.user.is_authenticated:
        return JsonResponse({'detail': 'Authentication required.'}, status=401)
    if any('\x00' in request.GET.get(key, '') for key in ('q', 'category')):
        return JsonResponse({'detail': 'Search text cannot contain null characters.'}, status=400)
    now = timezone.now()
    events, friends_saves = _upcoming_events(request.user, now)
    dates = {}
    for key in ('date_from', 'date_to'):
        value = request.GET.get(key, '')
        if value:
            try:
                dates[key] = parse_date(value)
            except ValueError:
                dates[key] = None
            if dates[key] is None or dates[key].year >= 9999:
                return JsonResponse({'detail': 'Enter valid dates in YYYY-MM-DD format.'}, status=400)
    if dates.get('date_from') and dates.get('date_to') and dates['date_from'] > dates['date_to']:
        return JsonResponse({'detail': 'End date must be on or after start date.'}, status=400)
    # Filter future starts by the selected Eastern dates.
    if 'date_from' in dates:
        events = events.filter(starts_at__gte=datetime.combine(dates['date_from'], time.min, EASTERN))
    if 'date_to' in dates:
        events = events.filter(starts_at__lt=datetime.combine(dates['date_to'] + timedelta(days=1), time.min, EASTERN))
    query = request.GET.get('q', '').strip()[:200]
    if query:
        events = events.filter(Q(title__icontains=query) | Q(description__icontains=query)
                               | Q(host__icontains=query) | Q(location__icontains=query))
    if request.GET.get('category'):
        events = events.filter(categories__name=request.GET['category'])
    if request.GET.get('career') == 'true':
        events = events.filter(is_career=True)
    campus = request.GET.get('campus', '')
    if campus:
        if campus not in dict(CAMPUS_CHOICES):
            return JsonResponse({'detail': 'Choose a valid campus.'}, status=400)
        events = events.filter(campus=campus)
    if request.GET.get('friends') == 'true':
        events = events.filter(Exists(friends_saves))
    try:
        page_number = int(request.GET.get('page', '1'))
        if page_number < 1:
            raise ValueError
    except ValueError:
        return JsonResponse({'detail': 'Page must be a positive integer.'}, status=400)
    pages = Paginator(events.distinct().prefetch_related('categories'), 24)
    page = pages.get_page(page_number)
    state = EventFeedState.objects.filter(pk='engage').first()
    synced = state.last_success_at if state else None
    return JsonResponse({
        'events': [payload(event) for event in page],
        'count': pages.count, 'page': page.number, 'pages': pages.num_pages,
        'categories': list(EventCategory.objects.filter(event__status='confirmed', event__starts_at__gt=now)
                           .values_list('name', flat=True).distinct()),
        'last_synced_at': synced.isoformat() if synced else None,
        'stale': not synced or timezone.now() - synced > timedelta(days=1),
        'skipped_count': state.skipped_count if state else 0,
    })


@require_GET
def event_view(request, pk):
    if not request.user.is_authenticated:
        return JsonResponse({'detail': 'Authentication required.'}, status=401)
    event = get_object_or_404(Event.objects.annotate(is_saved=Exists(SavedEvent.objects.filter(owner=request.user, event=OuterRef('pk')))).prefetch_related('categories'), pk=pk)
    friends_going = _friends_going(event, request.user)
    return JsonResponse({'event': {
        **payload(event, detail=True), 'friends_going': friends_going, 'friends_going_count': len(friends_going),
    }})


@require_http_methods(['PUT', 'DELETE'])
def save_event_view(request, pk):
    if not request.user.is_authenticated:
        return JsonResponse({'detail': 'Authentication required.'}, status=401)
    event = get_object_or_404(Event, pk=pk)
    if request.method == 'DELETE':
        SavedEvent.objects.filter(owner=request.user, event=event).delete()
        return JsonResponse({'saved': False})
    if event.status != 'confirmed' or event.starts_at <= timezone.now():
        return JsonResponse({'detail': 'Only upcoming confirmed events can be saved.'}, status=400)
    SavedEvent.objects.get_or_create(owner=request.user, event=event)
    return JsonResponse({'saved': True})


def _is_upcoming(event):
    return event.status == 'confirmed' and event.starts_at > timezone.now()


@require_http_methods(['POST'])
def invite_event_view(request, pk):
    # #25: invite a friend to an upcoming event. The invite arrives as a
    # message in your conversation with them, where they can save the event
    # to their own calendar. Inviting also saves it to yours, since you're
    # going. Only accepted friends can be invited; anyone else is a 404, as
    # for sharing a post (#22).
    if not request.user.is_authenticated:
        return JsonResponse({'detail': 'Authentication required.'}, status=401)
    event = Event.objects.filter(pk=pk).first()
    if event is None:
        return JsonResponse({'detail': 'Event not found.'}, status=404)
    if not _is_upcoming(event):
        return JsonResponse({'detail': 'You can only invite friends to upcoming events.'}, status=400)
    try:
        body = json.loads(request.body or b'{}')
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
    if not isinstance(body, dict):
        return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
    if isinstance(body.get('friend_id'), bool):
        return JsonResponse({'errors': {'friend_id': ['Choose a friend to invite.']}}, status=400)
    if body.get('note') is not None and not isinstance(body['note'], str):
        return JsonResponse({'errors': {'note': ['Enter a valid note.']}}, status=400)
    form = InviteFriendForm(body)
    if not form.is_valid():
        return JsonResponse({'errors': {field: list(errors) for field, errors in form.errors.items()}}, status=400)
    friend = User.objects.filter(is_active=True).exclude(pk=request.user.pk).filter(pk=form.cleaned_data['friend_id']).first()
    if friend is None or not FriendRequest.objects.accepted().between(request.user, friend).exists():
        return JsonResponse({'detail': 'You can only invite your friends.'}, status=404)
    with transaction.atomic():
        message = DirectMessage.objects.create(
            sender=request.user, recipient=friend, body=form.cleaned_data['note'],
            shared_event=event, shares_event=True,
        )
        SavedEvent.objects.get_or_create(owner=request.user, event=event)
    return JsonResponse({'message': _message_payload(message, request.user), 'saved': True}, status=201)


# #33: event recommendations based on the student's interests.
MAX_INTERESTS = 20
RECOMMENDATION_COUNT = 6


def _interest_names(user):
    return list(EventCategory.objects.filter(interested__owner=user).order_by('name').values_list('name', flat=True))


def _join_names(names):
    names = list(names)
    return names[0] if len(names) == 1 else f'{", ".join(names[:-1])} and {names[-1]}'


@require_http_methods(['GET', 'PUT'])
def interests_view(request):
    # The categories a student picked as interests, and the ones they can
    # pick from: categories on upcoming events, plus any already picked.
    if not request.user.is_authenticated:
        return JsonResponse({'detail': 'Authentication required.'}, status=401)
    if request.method == 'PUT':
        try:
            body = json.loads(request.body or b'{}')
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
        names = body.get('categories') if isinstance(body, dict) else None
        if not isinstance(names, list) or not all(isinstance(name, str) and '\x00' not in name for name in names):
            return JsonResponse({'errors': {'categories': ['Choose interests from the list.']}}, status=400)
        names = set(names)
        if len(names) > MAX_INTERESTS:
            return JsonResponse({'errors': {'categories': [f'Choose up to {MAX_INTERESTS} interests.']}}, status=400)
        categories = list(EventCategory.objects.filter(name__in=names))
        if len(categories) != len(names):
            return JsonResponse({'errors': {'categories': ['Choose interests from the list.']}}, status=400)
        with transaction.atomic():
            EventInterest.objects.filter(owner=request.user).exclude(category__in=categories).delete()
            for category in categories:
                EventInterest.objects.get_or_create(owner=request.user, category=category)
    interests = _interest_names(request.user)
    available = set(EventCategory.objects.filter(event__status='confirmed', event__starts_at__gt=timezone.now())
                    .values_list('name', flat=True))
    return JsonResponse({'interests': interests, 'available': sorted(available | set(interests))})


@require_GET
def recommended_events_view(request):
    # Upcoming events the student hasn't saved yet, ranked by how many of
    # their categories the student picked as interests, then by categories of
    # events they've saved before, then by friends going, then soonest first.
    if not request.user.is_authenticated:
        return JsonResponse({'detail': 'Authentication required.'}, status=401)
    interests = set(EventInterest.objects.filter(owner=request.user).values_list('category_id', flat=True))
    saved = set(EventCategory.objects.filter(event__saves__owner=request.user).values_list('pk', flat=True))
    has_saves = SavedEvent.objects.filter(owner=request.user).exists()
    recommendations = []
    if interests or saved:
        events, _ = _upcoming_events(request.user, timezone.now())
        candidates = (events.filter(is_saved=False, categories__in=interests | saved)
                      .distinct().prefetch_related('categories'))
        ranked = []
        for event in candidates:
            categories = list(event.categories.all())
            matched = sorted(category.name for category in categories if category.pk in interests)
            similar = sum(1 for category in categories if category.pk in saved and category.pk not in interests)
            ranked.append(((-len(matched), -similar, -event.friends_going_count, event.starts_at, event.pk), event, matched))
        ranked.sort(key=lambda entry: entry[0])
        for _, event, matched in ranked[:RECOMMENDATION_COUNT]:
            reason = f'Because you’re interested in {_join_names(matched)}' if matched else 'Similar to events you’ve saved'
            recommendations.append({**payload(event), 'reason': reason, 'matched_interests': matched})
    return JsonResponse({
        'recommendations': recommendations,
        'interests': _interest_names(request.user),
        'needs_interests': not interests and not has_saves,
    })
