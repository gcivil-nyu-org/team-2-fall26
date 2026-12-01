import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { ArrowLeft, CalendarDays, MapPin, MessageCircle, Send, Star, Utensils } from 'lucide-react'

import { api, formatDate } from './api'
import { badgeText, refreshAlerts } from './alerts'
import { displayName, initial } from './friends'
import AvatarImage from './AvatarImage'
import { SaveEventButton, isUpcoming } from './EventsPage'

function ErrorNotice({ text, retry }) {
  return <div className="study-notice study-notice--error" role="alert">
    <p>{text}</p>
    {retry && <button className="button button--secondary" type="button" onClick={retry}>Try again</button>}
  </div>
}

// #22: a food post shared into the conversation, with its original content
// and author. Opening it goes to the post's own page.
const SHARED_PREVIEW_LENGTH = 160

function SharedPost({ post }) {
  if (!post.available) {
    return <div className="shared-post shared-post--unavailable"><Utensils size={15} aria-hidden="true" /> This post is no longer available.</div>
  }
  const description = post.description.length > SHARED_PREVIEW_LENGTH
    ? `${post.description.slice(0, SHARED_PREVIEW_LENGTH).trimEnd()}…`
    : post.description
  return <Link className="shared-post" to={`/community/posts/${post.id}`} aria-label={`Open shared post: ${post.place_name}`}>
    <span className="shared-post__kicker"><Utensils size={12} aria-hidden="true" /> Shared food post</span>
    <strong className="shared-post__title">{post.place_name}</strong>
    {(post.cuisine || post.location || post.rating) && <span className="shared-post__meta">
      {post.cuisine && <span>{post.cuisine}</span>}
      {post.location && <span><MapPin size={12} aria-hidden="true" /> {post.location}</span>}
      {post.rating && <span><Star size={12} aria-hidden="true" /> {post.rating}/5</span>}
    </span>}
    <span className="shared-post__description">{description}</span>
    <span className="shared-post__author">
      <span className="avatar"><AvatarImage src={post.author.profile_picture} fallback={initial(post.author)} /></span>
      Posted by {displayName(post.author)}
    </span>
  </Link>
}

// #25: an NYU event a friend invited you to. Saving it puts it on your own
// calendar, so you can both go.
function SharedEvent({ event }) {
  if (!event.available) {
    return <div className="shared-post shared-post--unavailable"><CalendarDays size={15} aria-hidden="true" /> This event is no longer available.</div>
  }
  const upcoming = isUpcoming(event)
  return <div className="shared-post shared-event">
    <span className="shared-post__kicker"><CalendarDays size={12} aria-hidden="true" /> Event invite</span>
    <Link className="shared-post__title" to={`/events/${event.id}`} aria-label={`Open event: ${event.title}`}>{event.title}</Link>
    <span className="shared-post__meta">
      <span>{formatDate(event.starts_at, true)}</span>
      {event.location && <span><MapPin size={12} aria-hidden="true" /> {event.location}</span>}
    </span>
    {event.host && <span className="shared-post__author">Hosted by {event.host}</span>}
    {event.status === 'cancelled' ? <p className="field__error">This event has been cancelled.</p>
      : !upcoming && <p className="shared-post__author">This event has already started.</p>}
    {(upcoming || event.is_saved) && <div className="shared-event__actions"><SaveEventButton key={`${event.id}-${event.is_saved}`} event={event} /></div>}
  </div>
}

export function MessagesPage() {
  const [friends, setFriends] = useState(null)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let active = true
    setFriends(null)
    setError('')
    api('/social/friends/')
      .then((data) => { if (active) setFriends(data.friends) })
      .catch((err) => { if (active) setError(err.message) })
    return () => { active = false }
  }, [attempt])

  return <>
    <header className="page-header">
      <div><p className="kicker">Connect</p><h1>Messages</h1><p className="page-header__subtitle">Start or continue a private conversation with a friend.</p></div>
    </header>
    {error ? <ErrorNotice text={error} retry={() => setAttempt((n) => n + 1)} /> : friends === null ? <p role="status">Loading conversations…</p> : (
      <section className="panel panel--stacked" aria-label="Your conversations">
        <div className="panel__header"><div><p className="kicker">Your contacts</p><h2>Conversations</h2></div><span className="count-pill">{friends.length}</span></div>
        {friends.length ? <div className="friend-list">
          {friends.map((friend) => <Link key={friend.id} className="friend-row friend-row--conversation" to={`/messages/${friend.id}`} aria-label={`Open conversation with ${displayName(friend)}`}>
            <span className="avatar"><AvatarImage src={friend.profile_picture} fallback={initial(friend)} /></span>
            <span className="friend-row__copy"><strong>{displayName(friend)}</strong>{friend.email && displayName(friend) !== friend.email && <small>{friend.email}</small>}</span>
            {friend.unread_messages > 0 && <span className="unread-pill" aria-label={`${friend.unread_messages} unread`}>{badgeText(friend.unread_messages)}</span>}
            <MessageCircle size={18} aria-hidden="true" />
          </Link>)}
        </div> : <div className="empty-state"><span><MessageCircle size={22} /></span><h3>No conversations yet</h3><p>Add a friend to start messaging.</p><Link className="button button--soft" to="/friends">Find friends</Link></div>}
      </section>
    )}
  </>
}

export function ConversationPage() {
  const { userId } = useParams()
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [draft, setDraft] = useState('')
  const [sending, setSending] = useState(false)
  const [sendError, setSendError] = useState('')

  useEffect(() => {
    let active = true
    setLoading(true)
    setError('')
    setData(null)
    setDraft('')
    setSendError('')
    api(`/social/messages/${userId}/`)
      .then((result) => {
        if (!active) return
        setData(result)
        // Opening a conversation reads it, so the sidebar count drops.
        refreshAlerts()
      })
      .catch((err) => { if (active) setError(err.status === 404 ? 'This conversation is not available. You can only message current friends.' : err.message) })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [userId, attempt])

  async function sendMessage(event) {
    event.preventDefault()
    const body = draft.trim()
    if (!body || sending) return
    setSending(true)
    setSendError('')
    try {
      const result = await api(`/social/messages/${userId}/`, { method: 'POST', body: { body } })
      setData((current) => current ? { ...current, messages: [...current.messages, result.message] } : current)
      setDraft('')
    } catch (err) {
      setSendError(err.errors?.body?.[0] || err.message)
    } finally {
      setSending(false)
    }
  }

  return <>
    <Link className="back-link" to="/messages"><ArrowLeft size={16} /> Back to messages</Link>
    {loading ? <p role="status">Loading conversation…</p>
      : error ? <ErrorNotice text={error} retry={() => setAttempt((n) => n + 1)} />
        : data && <>
          <header className="page-header"><div><p className="kicker">Private conversation</p><h1>{displayName(data.friend)}</h1>{data.friend.email && displayName(data.friend) !== data.friend.email && <p className="page-header__subtitle">{data.friend.email}</p>}</div></header>
          <section className="panel conversation" aria-label={`Conversation with ${displayName(data.friend)}`}>
            <div className="conversation__history" role="log" aria-label="Message history" aria-live="polite">
              {data.messages.length ? data.messages.map((message) => <article key={message.id} className={`conversation__message ${message.is_mine ? 'conversation__message--mine' : ''}`}>
                <strong>{message.is_mine ? 'You' : message.sender_name}</strong>
                {message.shared_post && <SharedPost post={message.shared_post} />}
                {message.shared_event && <SharedEvent event={message.shared_event} />}
                {message.body && <p>{message.body}</p>}
                <time dateTime={message.created_at}>{formatDate(message.created_at, true)}</time>
              </article>) : <div className="empty-state"><span><MessageCircle size={22} /></span><h3>No messages yet</h3><p>Say hello to start your conversation.</p></div>}
            </div>
            <form className="conversation__compose" onSubmit={sendMessage}>
              <label htmlFor="conversation-draft">Your message</label>
              <textarea id="conversation-draft" value={draft} rows={3} maxLength={2000} placeholder="Write a message…" disabled={sending}
                onChange={(event) => { setDraft(event.target.value); setSendError('') }} />
              {sendError && <p role="alert" className="field__error">{sendError}</p>}
              <button className="button button--primary" type="submit" disabled={!draft.trim() || sending}><Send size={16} /> {sending ? 'Sending…' : 'Send message'}</button>
            </form>
          </section>
        </>}
  </>
}
