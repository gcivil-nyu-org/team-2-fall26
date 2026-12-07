import { useEffect, useRef, useState } from 'react'
import { Link, NavLink, useParams, useSearchParams } from 'react-router-dom'
import { ArrowLeft, Briefcase, ExternalLink, MapPin, MessageCircle, Send, Sparkles, UserPlus, Users } from 'lucide-react'
import { api, formatDate } from './api'
import AvatarImage from './AvatarImage'
import { displayName, initial } from './friends'

export function SaveEventButton({ event }) {
  const [saved, setSaved] = useState(event.is_saved)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function toggle() {
    setBusy(true); setError('')
    try { const result = await api(`/events/${event.id}/save/`, { method: saved ? 'DELETE' : 'PUT' }); setSaved(result.saved) }
    catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }
  return <div><button className="button button--secondary" disabled={busy || (!saved && (event.status !== 'confirmed' || Date.parse(event.starts_at) <= Date.now()))} aria-pressed={Boolean(saved)} onClick={toggle}>{saved ? 'Remove from calendar' : 'Save to calendar'}</button>{error && <p role="alert">{error}</p>}</div>
}

// #24: marks career development events in the list and on the event page.
function CareerBadge() {
  return <span className="status-pill event-career-badge"><Briefcase size={12} aria-hidden="true" /> Career</span>
}

// #26: matches apps/events/campus.py. Campus is worked out from each event's
// location text, since Engage has no campus field.
export const CAMPUSES = [
  ['washington-square', 'Washington Square'],
  ['brooklyn', 'Brooklyn (Tandon)'],
  ['online', 'Online'],
  ['other', 'Other or not listed'],
]

export function isUpcoming(event) {
  return event.status === 'confirmed' && Date.parse(event.starts_at) > Date.now()
}

// #25: invite a friend to an event. The invite is sent as a message in your
// conversation with them, and the event is saved to your calendar too.
function InvitePanel({ event, onInvited, onClose }) {
  const [friends, setFriends] = useState(null)
  const [loadError, setLoadError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [friendId, setFriendId] = useState('')
  const [note, setNote] = useState('')
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const [invited, setInvited] = useState(null)

  useEffect(() => {
    let active = true
    setFriends(null)
    setLoadError('')
    api('/social/friends/').then((result) => { if (active) setFriends(result.friends) })
      .catch((err) => { if (active) setLoadError(err.message) })
    return () => { active = false }
  }, [attempt])

  async function invite(submitEvent) {
    submitEvent.preventDefault()
    if (!friendId || sending) return
    setSending(true)
    setError('')
    try {
      await api(`/events/${event.id}/invite/`, { method: 'POST', body: { friend_id: Number(friendId), note: note.trim() } })
      setInvited(friends.find((friend) => String(friend.id) === friendId))
      onInvited()
    } catch (err) {
      setError(err.errors?.friend_id?.[0] || err.errors?.note?.[0] || err.message)
    } finally {
      setSending(false)
    }
  }

  return <section className="event-invite" aria-label={`Invite a friend to ${event.title}`}>
    {loadError ? <LoadError error={loadError} retry={() => setAttempt((value) => value + 1)} />
      : friends === null ? <p role="status">Loading your friends…</p>
        : invited ? <div className="study-notice study-notice--success" role="status">
          <p>Invited {displayName(invited)}. The event is also on your calendar.</p>
          <div className="event-invite__actions">
            <Link className="button button--soft button--small" to={`/messages/${invited.id}`}>Open conversation</Link>
            <button type="button" className="button button--secondary button--small" onClick={onClose}>Done</button>
          </div>
        </div>
          : !friends.length ? <div className="event-invite__empty">
            <p>Add a friend to invite them to events.</p>
            <div className="event-invite__actions">
              <Link className="button button--soft button--small" to="/friends">Find friends</Link>
              <button type="button" className="button button--secondary button--small" onClick={onClose}>Cancel</button>
            </div>
          </div>
            : <form onSubmit={invite}>
              <label className="field">
                <span className="field__label">Invite</span>
                <select value={friendId} disabled={sending} onChange={(changeEvent) => { setFriendId(changeEvent.target.value); setError('') }}>
                  <option value="">Choose a friend</option>
                  {friends.map((friend) => <option key={friend.id} value={friend.id}>{displayName(friend)}</option>)}
                </select>
              </label>
              <label className="field">
                <span className="field__label">Note<small>Optional</small></span>
                <textarea value={note} rows={2} maxLength={2000} disabled={sending} placeholder="Want to go together?"
                  onChange={(changeEvent) => { setNote(changeEvent.target.value); setError('') }} />
              </label>
              <p className="event-feed-note">We’ll send this as a message and add the event to your calendar.</p>
              {error && <p className="field__error" role="alert">{error}</p>}
              <div className="event-invite__actions">
                <button className="button button--primary button--small" type="submit" disabled={!friendId || sending}><Send size={14} /> {sending ? 'Sending…' : 'Send invite'}</button>
                <button type="button" className="button button--secondary button--small" onClick={onClose} disabled={sending}>Cancel</button>
              </div>
            </form>}
  </section>
}

// #27: friends who saved an event to their calendar.
function friendsGoingText(count) {
  return `${count} ${count === 1 ? 'friend' : 'friends'} going`
}

function FriendsGoing({ friends }) {
  return <section className="event-friends" aria-labelledby="event-friends-heading">
    <h2 id="event-friends-heading"><Users size={16} aria-hidden="true" /> Friends going</h2>
    {friends.length ? <ul>
      {friends.map((friend) => <li key={friend.id}>
        <span className="avatar"><AvatarImage src={friend.profile_picture} fallback={initial(friend)} /></span>
        <Link to={`/friends/${friend.friendship_id}`}>{displayName(friend)}</Link>
        <Link className="text-link event-friends__message" to={`/messages/${friend.id}`} aria-label={`Message ${displayName(friend)}`}><MessageCircle size={14} aria-hidden="true" /> Message</Link>
      </li>)}
    </ul> : <p>None of your friends have saved this event yet.</p>}
    <p className="event-feed-note">Friends show here when they save the event to their calendar. You can hide your own saved events from friends in Privacy settings.</p>
  </section>
}

function LoadError({ error, retry }) {
  return <div className="study-notice study-notice--error" role="alert"><p>{error}</p><button className="button button--secondary" onClick={retry}>Try again</button></div>
}

// #33: pick the Engage categories you're interested in. Matches
// MAX_INTERESTS in apps/events/views.py.
const MAX_INTERESTS = 20

function InterestsEditor({ onSaved, onClose }) {
  const [options, setOptions] = useState(null)
  const [chosen, setChosen] = useState([])
  const [loadError, setLoadError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    setOptions(null)
    setLoadError('')
    api('/events/interests/').then((result) => { if (active) { setOptions(result.available); setChosen(result.interests) } })
      .catch((err) => { if (active) setLoadError(err.message) })
    return () => { active = false }
  }, [attempt])

  function toggle(name) {
    setError('')
    setChosen((current) => current.includes(name) ? current.filter((value) => value !== name) : [...current, name])
  }

  async function save(submitEvent) {
    submitEvent.preventDefault()
    setSaving(true)
    setError('')
    try {
      await api('/events/interests/', { method: 'PUT', body: { categories: chosen } })
      onSaved()
    } catch (err) {
      setError(err.errors?.categories?.[0] || err.message)
      setSaving(false)
    }
  }

  if (loadError) return <LoadError error={loadError} retry={() => setAttempt((value) => value + 1)} />
  if (options === null) return <p role="status">Loading interests…</p>
  return <form className="event-interests" onSubmit={save}>
    <fieldset disabled={saving}>
      <legend>Your interests</legend>
      {options.length ? <div className="event-interests__options">
        {options.map((name) => <label className="event-career" key={name}>
          <input type="checkbox" checked={chosen.includes(name)} disabled={!chosen.includes(name) && chosen.length >= MAX_INTERESTS} onChange={() => toggle(name)} /> {name}
        </label>)}
      </div> : <p>No event categories yet. Check back once events have been imported.</p>}
    </fieldset>
    <p className="event-feed-note">Choose up to {MAX_INTERESTS}. Categories come from NYU Engage. We recommend upcoming events in these categories, and events like ones you’ve saved.</p>
    {error && <p className="field__error" role="alert">{error}</p>}
    <div className="event-invite__actions">
      <button className="button button--primary button--small" type="submit" disabled={saving}>{saving ? 'Saving…' : 'Save interests'}</button>
      <button className="button button--secondary button--small" type="button" onClick={onClose} disabled={saving}>Cancel</button>
    </div>
  </form>
}

// #33: upcoming events picked for you from your interests and the events
// you've saved, each with the reason it was picked.
function Recommendations() {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [editing, setEditing] = useState(false)

  useEffect(() => {
    let active = true
    setError('')
    api('/events/recommended/').then((result) => { if (active) setData(result) })
      .catch((err) => { if (active) setError(err.message) })
    return () => { active = false }
  }, [attempt])

  if (!error && !Array.isArray(data?.recommendations)) return null
  const interests = data?.interests || []
  return <section className="panel event-recommendations" aria-labelledby="event-recommendations-heading">
    <div className="event-recommendations__header">
      <h2 id="event-recommendations-heading"><Sparkles size={18} aria-hidden="true" /> Recommended for you</h2>
      {!editing && data && <button className="button button--secondary button--small" type="button" onClick={() => setEditing(true)}>{interests.length ? 'Edit interests' : 'Choose interests'}</button>}
    </div>
    {editing ? <InterestsEditor onSaved={() => { setEditing(false); setAttempt((value) => value + 1) }} onClose={() => setEditing(false)} />
      : error ? <LoadError error={error} retry={() => setAttempt((value) => value + 1)} />
        : <>
          {interests.length > 0 && <p className="event-feed-note">Your interests: {interests.join(' · ')}</p>}
          {data.recommendations.length ? <ul className="event-recommendations__list">
            {data.recommendations.map((event) => <li key={event.id}>
              <p className="kicker">{formatDate(event.starts_at, true)}</p>
              <h3><NavLink to={`/events/${event.id}`}>{event.title}</NavLink></h3>
              <p className="event-recommendations__reason">{event.reason}</p>
              {event.friends_going_count > 0 && <p className="event-friends-count"><Users size={14} aria-hidden="true" /> {friendsGoingText(event.friends_going_count)}</p>}
            </li>)}
          </ul> : <p>{data.needs_interests ? 'Pick a few interests to get event recommendations.' : 'No upcoming events match your interests right now. Try adding a few more.'}</p>}
        </>}
  </section>
}

export function EventsPage() {
  const [params, setParams] = useSearchParams()
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [filterReset, setFilterReset] = useState(0)
  const loadedQuery = useRef(null)
  // #33: recommendations load once the event list first loads.
  const [ready, setReady] = useState(false)
  const query = params.toString()
  useEffect(() => {
    const refresh = () => setAttempt((value) => value + 1)
    const timer = window.setInterval(refresh, 60_000)
    window.addEventListener('focus', refresh)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener('focus', refresh)
    }
  }, [])
  useEffect(() => {
    let active = true
    // Polls and focus refreshes keep the current cards mounted. A new query
    // still gets a loading state rather than showing the previous results.
    setLoading(loadedQuery.current !== query)
    setError('')
    api(`/events/?${query}`).then((result) => {
      if (active) { loadedQuery.current = query; setData(result); setReady(true) }
    })
      .catch((err) => { if (active) setError(err.message) })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [query, attempt])

  function filter(event) {
    event.preventDefault()
    const values = new FormData(event.currentTarget)
    setParams(new URLSearchParams([...values.entries()].filter(([, value]) => value)))
  }
  function page(number) {
    const next = new URLSearchParams(params)
    next.set('page', number)
    setParams(next)
  }

  return <>
    <header className="page-header"><div><p className="kicker">Around NYU</p><h1>Discover events</h1><p className="page-header__subtitle">Find something worth making time for.</p></div></header>
    {ready && <Recommendations />}
    <form className="event-filters panel" onSubmit={filter} key={`${query}-${filterReset}`} aria-label="Filter events">
      <label className="field"><span className="field__label">Search events</span><input name="q" defaultValue={params.get('q') || ''} maxLength={200} placeholder="Title, description, host, or location" /></label>
      <label className="field"><span className="field__label">From date</span><input name="date_from" type="date" defaultValue={params.get('date_from') || ''} /></label>
      <label className="field"><span className="field__label">Through date</span><input name="date_to" type="date" defaultValue={params.get('date_to') || ''} /></label>
      <label className="field"><span className="field__label">Category</span><select name="category" defaultValue={params.get('category') || ''}><option value="">All categories</option>{[...new Set([...(data?.categories || []), ...(params.get('category') ? [params.get('category')] : [])])].map((category) => <option key={category}>{category}</option>)}</select></label>
      <label className="field"><span className="field__label">Campus</span><select name="campus" defaultValue={params.get('campus') || ''}><option value="">All campuses</option>{CAMPUSES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
      <label className="event-career"><input type="checkbox" name="career" value="true" defaultChecked={params.get('career') === 'true'} /> Career development</label>
      <label className="event-career"><input type="checkbox" name="friends" value="true" defaultChecked={params.get('friends') === 'true'} /> Friends going</label>
      <button className="button button--primary">Apply filters</button>
      <button className="button button--secondary" type="button" onClick={() => { setParams({}); setFilterReset((value) => value + 1) }}>Clear filters</button>
    </form>
    {loading && <p role="status">Loading events…</p>}
    {error && <LoadError error={error} retry={() => setAttempt((value) => value + 1)} />}
    {!loading && loadedQuery.current === query && data && <>
      <p className="event-feed-note">{data.last_synced_at ? `Last refreshed ${formatDate(data.last_synced_at, true)}. ` : 'Events have not been imported yet. '}{data.stale && data.last_synced_at && 'This list may be out of date. '}The public feed covers a limited date range; check Engage for more events.</p>
      {params.get('campus') && <p className="event-feed-note">Campus is worked out from each event’s location on Engage, so a few events may be missing or listed under Other or not listed.</p>}
      {params.get('career') === 'true' && <p className="event-feed-note">Showing events tagged Professional &amp; Career Development or Professional Networking on Engage, plus events whose titles mention careers, resumes, internships, networking, info sessions, job fairs, LinkedIn or coffee chats. Some career events may still be missed.</p>}
      <p role="status">{data.count} {data.count === 1 ? 'event' : 'events'} found</p>
      <p className="event-feed-note">Only events that haven’t started yet are shown, soonest first.</p>
      {!data.events.length && <div className="empty-state panel"><h3>No upcoming events found</h3><p>Try different filters or check NYU Engage.</p></div>}
      <section className="event-grid" aria-label="NYU events">{data.events.map((event) => <article className="panel event-card" key={event.id}>
        <p className="kicker">{formatDate(event.starts_at, true)}</p>
        {event.is_career && <CareerBadge />}
        <h2><NavLink to={`/events/${event.id}`}>{event.title}</NavLink></h2>
        <p>Ends {formatDate(event.ends_at, true)}</p>
        <SaveEventButton key={`${event.id}-${event.is_saved}`} event={event} />
        <p>{event.host || 'NYU Engage'}</p>
        <p className="event-location"><MapPin size={15} aria-hidden="true" />{event.location || 'See Engage for location'}{event.campus && event.campus !== 'other' && <span className="event-campus"> · {event.campus_label}</span>}</p>
        <p className="event-categories">{event.categories.join(' · ')}</p>
        {event.friends_going_count > 0 && <p className="event-friends-count"><Users size={14} aria-hidden="true" /> {friendsGoingText(event.friends_going_count)}</p>}
        <NavLink className="text-link" to={`/events/${event.id}`}>View event</NavLink>
      </article>)}</section>
      {data.pages > 1 && <nav className="event-pagination" aria-label="Events pages"><button className="button button--secondary" disabled={data.page <= 1} onClick={() => page(data.page - 1)}>Previous</button><span>Page {data.page} of {data.pages}</span><button className="button button--secondary" disabled={data.page >= data.pages} onClick={() => page(data.page + 1)}>Next</button></nav>}
    </>}
  </>
}

export function EventDetailPage() {
  const { eventId } = useParams()
  const [event, setEvent] = useState(null)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [inviting, setInviting] = useState(false)
  useEffect(() => {
    let active = true
    setEvent(null)
    setInviting(false)
    setError('')
    api(`/events/${eventId}/`).then((result) => { if (active) setEvent(result.event) })
      .catch((err) => { if (active) setError(err.status === 404 ? 'This event could not be found.' : err.message) })
    return () => { active = false }
  }, [eventId, attempt])
  return <>
    <NavLink className="back-link" to="/events"><ArrowLeft size={16} /> All events</NavLink>
    {error ? <LoadError error={error} retry={() => setAttempt((value) => value + 1)} /> : !event ? <p role="status">Loading event…</p> : <article className="panel event-detail">
      <p className="kicker">NYU Engage</p>{event.is_career && <CareerBadge />}<h1>{event.title}</h1>
      {event.status === 'cancelled' && <p className="study-notice study-notice--error" role="alert">This event has been cancelled.</p>}
      <p><strong>Starts:</strong> {formatDate(event.starts_at, true)}</p><p><strong>Ends:</strong> {formatDate(event.ends_at, true)}</p>
      <p><strong>Location:</strong> {event.location || 'See Engage for location'}</p>{event.campus && event.campus !== 'other' && <p><strong>Campus:</strong> {event.campus_label}</p>}<p><strong>Host:</strong> {event.host || 'NYU Engage'}</p>
      <p className="event-categories">{event.categories.join(' · ')}</p>
      {event.friends_going && <FriendsGoing friends={event.friends_going} />}
      <SaveEventButton key={`${event.id}-${event.is_saved}`} event={event} />
      {isUpcoming(event) && (inviting
        ? <InvitePanel event={event} onInvited={() => setEvent((current) => ({ ...current, is_saved: true }))} onClose={() => setInviting(false)} />
        : <button type="button" className="button button--secondary event-invite__toggle" onClick={() => setInviting(true)}><UserPlus size={16} /> Invite a friend</button>)}
      <NavLink to="/calendar">View personal calendar</NavLink>
      <div className="event-description">{event.description || 'See the original event for details.'}</div>
      <a className="button button--primary" href={event.source_url} target="_blank" rel="noreferrer">View on NYU Engage <ExternalLink size={16} /></a>
      <p className="event-feed-note">Check Engage for current details and registration. Viewing this event does not RSVP.</p>
    </article>}
  </>
}
