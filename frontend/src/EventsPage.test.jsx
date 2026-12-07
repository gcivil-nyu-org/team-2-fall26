import { afterEach, describe, expect, test, vi } from 'vitest'
import { act, cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { api } from './api'
import { EventDetailPage, EventsPage } from './EventsPage'

vi.mock('./api', async (original) => ({ ...await original(), api: vi.fn() }))
afterEach(() => { cleanup(); vi.mocked(api).mockReset() })
const event = { id: 1, title: 'Career workshop', host: 'Career Hub', location: 'Brooklyn',
  starts_at: '2026-11-16T23:00:00Z', ends_at: '2026-11-17T01:00:00Z',
  categories: ['Professional & Career Development'], source_url: 'https://engage.nyu.edu/event/123',
  description: '<script>unsafe()</script>', status: 'confirmed' }
const result = { events: [event], count: 1, page: 1, pages: 1, categories: event.categories,
  last_synced_at: '2026-11-16T12:00:00Z', stale: false }
function renderList() { render(<MemoryRouter><EventsPage /></MemoryRouter>) }

test('shows source, Eastern time, details link and refresh time', async () => {
  vi.mocked(api).mockResolvedValue(result)
  renderList()
  expect(await screen.findByRole('heading', { name: 'Career workshop' })).toBeInTheDocument()
  expect(screen.getByText(/6:00 PM EST/)).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'View event' })).toHaveAttribute('href', '/events/1')
  expect(screen.getByText(/Last refreshed/)).toBeInTheDocument()
})

test('applies search, category and career filters, then clears them', async () => {
  const user = userEvent.setup()
  vi.mocked(api).mockResolvedValue(result)
  renderList()
  await screen.findByText('1 event found')
  await user.type(screen.getByLabelText('Search events'), 'resume')
  await user.selectOptions(screen.getByLabelText('Category'), event.categories[0])
  await user.click(screen.getByLabelText('Career development'))
  await user.click(screen.getByRole('button', { name: 'Apply filters' }))
  await waitFor(() => expect(vi.mocked(api).mock.calls.at(-1)[0]).toContain('career=true'))
  const query = new URLSearchParams(vi.mocked(api).mock.calls.at(-1)[0].split('?')[1])
  expect(query.get('q')).toBe('resume')
  expect(query.get('category')).toBe(event.categories[0])
  await user.click(screen.getByRole('button', { name: 'Clear filters' }))
  await waitFor(() => expect(vi.mocked(api).mock.calls.at(-1)[0]).toBe('/events/?'))
})

test('handles failure, retry, and empty uninitialized feed', async () => {
  const user = userEvent.setup()
  vi.mocked(api).mockRejectedValueOnce(new Error('Offline')).mockResolvedValue({ ...result, events: [], count: 0, last_synced_at: null, stale: true })
  renderList()
  expect(await screen.findByRole('alert')).toHaveTextContent('Offline')
  await user.click(screen.getByRole('button', { name: 'Try again' }))
  expect(await screen.findByText('No upcoming events found')).toBeInTheDocument()
  expect(screen.getByText(/Events have not been imported/)).toBeInTheDocument()
})

test('pagination preserves filters', async () => {
  const user = userEvent.setup()
  vi.mocked(api).mockResolvedValue({ ...result, pages: 2, count: 25 })
  render(<MemoryRouter initialEntries={['/events?career=true']}><EventsPage /></MemoryRouter>)
  await screen.findByText('25 events found')
  await user.click(screen.getByRole('button', { name: 'Next' }))
  await waitFor(() => expect(vi.mocked(api).mock.calls.at(-1)[0]).toBe('/events/?career=true&page=2'))
})

test('cancelled detail is readable and descriptions render as text', async () => {
  vi.mocked(api).mockResolvedValue({ event: { ...event, status: 'cancelled' } })
  const { container } = render(<MemoryRouter initialEntries={['/events/1']}><Routes><Route path="/events/:eventId" element={<EventDetailPage />} /></Routes></MemoryRouter>)
  expect(await screen.findByRole('alert')).toHaveTextContent('cancelled')
  expect(screen.getByText('<script>unsafe()</script>')).toBeInTheDocument()
  expect(container.querySelector('script')).toBeNull()
  expect(screen.getByRole('link', { name: 'View on NYU Engage' })).toHaveAttribute('href', event.source_url)
})


test('refreshes future events when returning to the page', async () => {
  vi.mocked(api).mockResolvedValueOnce(result).mockResolvedValue({ ...result, events: [], count: 0 })
  renderList()
  await screen.findByText('1 event found')
  window.dispatchEvent(new Event('focus'))
  expect(await screen.findByText('No upcoming events found')).toBeInTheDocument()
})


test('saves an upcoming event and confirms it before offering removal', async () => {
  const user = userEvent.setup()
  vi.mocked(api).mockResolvedValueOnce({ ...result, events: [{ ...event, starts_at: '2099-11-16T23:00:00Z', is_saved: false }] })
    .mockResolvedValueOnce({ recommendations: [], interests: [], needs_interests: true }) // #33 recommendations
    .mockResolvedValueOnce({ saved: true }).mockResolvedValueOnce({ saved: false })
  renderList()
  await user.click(await screen.findByRole('button', { name: 'Save to calendar' }))
  expect(api).toHaveBeenLastCalledWith('/events/1/save/', { method: 'PUT' })
  await user.click(await screen.findByRole('button', { name: 'Remove from calendar' }))
  expect(api).toHaveBeenLastCalledWith('/events/1/save/', { method: 'DELETE' })
  expect(await screen.findByRole('button', { name: 'Save to calendar' })).toBeInTheDocument()
})

test('marks career events with a Career badge in the list', async () => {
  vi.mocked(api).mockResolvedValue({ ...result, count: 2, events: [
    { ...event, is_career: true },
    { ...event, id: 2, title: 'Art tour', categories: ['Arts'], is_career: false },
  ] })
  renderList()
  const career = (await screen.findByRole('heading', { name: 'Career workshop' })).closest('article')
  const art = screen.getByRole('heading', { name: 'Art tour' }).closest('article')
  expect(career).toHaveTextContent('Career')
  expect(career.querySelector('.event-career-badge')).not.toBeNull()
  expect(art.querySelector('.event-career-badge')).toBeNull()
})

test('marks a career event on its detail page', async () => {
  vi.mocked(api).mockResolvedValue({ event: { ...event, is_career: true } })
  const { container } = render(<MemoryRouter initialEntries={['/events/1']}><Routes><Route path="/events/:eventId" element={<EventDetailPage />} /></Routes></MemoryRouter>)
  await screen.findByRole('heading', { name: 'Career workshop' })
  expect(container.querySelector('.event-career-badge')).toHaveTextContent('Career')
})

test('explains what the career filter includes', async () => {
  vi.mocked(api).mockResolvedValue(result)
  render(<MemoryRouter initialEntries={['/events?career=true']}><EventsPage /></MemoryRouter>)
  expect(await screen.findByText(/titles mention careers, resumes, internships/)).toBeInTheDocument()
})

test('filters by campus together with the other filters (#26)', async () => {
  const user = userEvent.setup()
  vi.mocked(api).mockResolvedValue(result)
  renderList()
  await screen.findByText('1 event found')
  const campus = screen.getByLabelText('Campus')
  expect([...campus.options].map((option) => option.textContent)).toEqual(['All campuses', 'Washington Square', 'Brooklyn (Tandon)', 'Online', 'Other or not listed'])
  await user.selectOptions(campus, 'brooklyn')
  await user.selectOptions(screen.getByLabelText('Category'), event.categories[0])
  await user.click(screen.getByRole('button', { name: 'Apply filters' }))
  await waitFor(() => expect(vi.mocked(api).mock.calls.at(-1)[0]).toContain('campus=brooklyn'))
  const query = new URLSearchParams(vi.mocked(api).mock.calls.at(-1)[0].split('?')[1])
  expect(query.get('category')).toBe(event.categories[0])
  expect(await screen.findByText(/Campus is worked out from each event’s location/)).toBeInTheDocument()
  expect(screen.getByLabelText('Campus')).toHaveValue('brooklyn')
})

test('shows each event’s campus, but not "Other" (#26)', async () => {
  vi.mocked(api).mockResolvedValue({ ...result, count: 2, events: [
    { ...event, campus: 'washington-square', campus_label: 'Washington Square' },
    { ...event, id: 2, title: 'Museum trip', location: 'The Met', campus: 'other', campus_label: 'Other or not listed' },
  ] })
  renderList()
  const kimmel = (await screen.findByRole('heading', { name: 'Career workshop' })).closest('article')
  const museum = screen.getByRole('heading', { name: 'Museum trip' }).closest('article')
  expect(kimmel).toHaveTextContent('Washington Square')
  expect(museum).not.toHaveTextContent('Other or not listed')
})

test('the event page shows the campus (#26)', async () => {
  vi.mocked(api).mockResolvedValue({ event: { ...event, campus: 'brooklyn', campus_label: 'Brooklyn (Tandon)' } })
  render(<MemoryRouter initialEntries={['/events/1']}><Routes><Route path="/events/:eventId" element={<EventDetailPage />} /></Routes></MemoryRouter>)
  expect(await screen.findByText('Brooklyn (Tandon)')).toBeInTheDocument()
})

describe('inviting a friend to an event (#25)', () => {
  const upcoming = { ...event, starts_at: new Date(Date.now() + 86_400_000).toISOString(), ends_at: new Date(Date.now() + 90_000_000).toISOString(), is_saved: false }
  const kim = { id: 4, email: 'kim@nyu.edu', first_name: 'Kim', last_name: '' }

  function renderDetail(detail, friends = [kim]) {
    vi.mocked(api).mockImplementation(async (path) => {
      if (path === '/social/friends/') return { friends }
      if (path.endsWith('/invite/')) return { message: { id: 1 }, saved: true }
      return { event: detail }
    })
    return render(<MemoryRouter initialEntries={['/events/1']}><Routes>
      <Route path="/events/:eventId" element={<EventDetailPage />} />
    </Routes></MemoryRouter>)
  }

  test('sends the invite with a note and saves the event to your calendar', async () => {
    const user = userEvent.setup()
    renderDetail(upcoming)
    await user.click(await screen.findByRole('button', { name: 'Invite a friend' }))
    await user.selectOptions(await screen.findByLabelText('Invite'), '4')
    await user.type(screen.getByLabelText(/Note/), 'Want to go?')
    await user.click(screen.getByRole('button', { name: 'Send invite' }))
    expect(vi.mocked(api)).toHaveBeenCalledWith('/events/1/invite/', { method: 'POST', body: { friend_id: 4, note: 'Want to go?' } })
    expect(await screen.findByText('Invited Kim. The event is also on your calendar.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open conversation' })).toHaveAttribute('href', '/messages/4')
    expect(screen.getByRole('button', { name: 'Remove from calendar' })).toBeInTheDocument()
  })

  test('shows the error when the invite fails', async () => {
    const user = userEvent.setup()
    renderDetail(upcoming)
    vi.mocked(api).mockImplementation(async (path) => {
      if (path === '/social/friends/') return { friends: [kim] }
      if (path.endsWith('/invite/')) throw Object.assign(new Error('Bad'), { errors: { friend_id: ['Choose a friend to invite.'] } })
      return { event: upcoming }
    })
    await user.click(await screen.findByRole('button', { name: 'Invite a friend' }))
    await user.selectOptions(await screen.findByLabelText('Invite'), '4')
    await user.click(screen.getByRole('button', { name: 'Send invite' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Choose a friend to invite.')
  })

  test('points you to Friends when you have none', async () => {
    const user = userEvent.setup()
    renderDetail(upcoming, [])
    await user.click(await screen.findByRole('button', { name: 'Invite a friend' }))
    expect(await screen.findByText('Add a friend to invite them to events.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Find friends' })).toHaveAttribute('href', '/friends')
  })

  test('is not offered for cancelled or past events', async () => {
    renderDetail({ ...upcoming, status: 'cancelled' })
    await screen.findByRole('heading', { name: 'Career workshop' })
    expect(screen.queryByRole('button', { name: 'Invite a friend' })).not.toBeInTheDocument()
    cleanup()
    renderDetail({ ...upcoming, starts_at: '2026-01-01T15:00:00Z' })
    await screen.findByRole('heading', { name: 'Career workshop' })
    expect(screen.queryByRole('button', { name: 'Invite a friend' })).not.toBeInTheDocument()
  })
})

describe('friends going to an event (#27)', () => {
  const sam = { id: 2, friendship_id: 11, first_name: 'Sam', last_name: 'Lee', email: 'sam@nyu.edu', profile_picture: null }
  const kim = { id: 3, friendship_id: 12, first_name: 'Kim', last_name: '', email: null, profile_picture: null }

  function renderDetail(detail) {
    vi.mocked(api).mockResolvedValue({ event: detail })
    return render(<MemoryRouter initialEntries={['/events/1']}><Routes><Route path="/events/:eventId" element={<EventDetailPage />} /></Routes></MemoryRouter>)
  }

  test('the event page lists friends going, with links to their profile and a message', async () => {
    renderDetail({ ...event, friends_going: [kim, sam], friends_going_count: 2 })
    const section = (await screen.findByRole('heading', { name: 'Friends going' })).closest('section')
    expect(section).toHaveTextContent('Kim')
    expect(screen.getByRole('link', { name: 'Sam Lee' })).toHaveAttribute('href', '/friends/11')
    expect(screen.getByRole('link', { name: 'Message Sam Lee' })).toHaveAttribute('href', '/messages/2')
  })

  test('says when no friends are going', async () => {
    renderDetail({ ...event, friends_going: [], friends_going_count: 0 })
    expect(await screen.findByText('None of your friends have saved this event yet.')).toBeInTheDocument()
  })

  test('cards show how many friends are going, only when some are', async () => {
    vi.mocked(api).mockResolvedValue({ ...result, count: 3, events: [
      { ...event, friends_going_count: 2 },
      { ...event, id: 2, title: 'Art tour', friends_going_count: 1 },
      { ...event, id: 3, title: 'Quiet event', friends_going_count: 0 },
    ] })
    renderList()
    const card = (title) => screen.getByRole('heading', { name: title }).closest('article')
    await screen.findByRole('heading', { name: 'Career workshop' })
    expect(card('Career workshop')).toHaveTextContent('2 friends going')
    expect(card('Art tour')).toHaveTextContent('1 friend going')
    expect(card('Quiet event')).not.toHaveTextContent('going')
  })

  test('the Friends going filter is sent with the others', async () => {
    const user = userEvent.setup()
    vi.mocked(api).mockResolvedValue(result)
    renderList()
    await screen.findByText('1 event found')
    await user.click(screen.getByLabelText('Friends going'))
    await user.click(screen.getByRole('button', { name: 'Apply filters' }))
    await waitFor(() => expect(vi.mocked(api).mock.calls.at(-1)[0]).toContain('friends=true'))
    expect(screen.getByLabelText('Friends going')).toBeChecked()
  })
})


describe('event browsing regressions (#192, #194)', () => {
  // Recommendation requests are independent of list refreshes.
  function mockList(handler) {
    vi.mocked(api).mockImplementation((path) => path === '/events/recommended/'
      ? Promise.resolve({ recommendations: [], interests: [], needs_interests: true })
      : handler(path))
  }
  const listCalls = () => vi.mocked(api).mock.calls.filter(([path]) => path.startsWith('/events/?'))

  test.each(['focus', 'timer'])('keeps cards mounted during a pending %s refresh and after failure', async (trigger) => {
    let refreshCallback
    const setInterval = window.setInterval.bind(window)
    if (trigger === 'timer') vi.spyOn(window, 'setInterval').mockImplementation((callback, delay, ...args) => {
      if (delay === 60_000) { refreshCallback = callback; return 123 }
      return setInterval(callback, delay, ...args)
    })
    let rejectRefresh
    let requests = 0
    mockList(() => ++requests === 1 ? Promise.resolve(result) : new Promise((_, reject) => { rejectRefresh = reject }))
    try {
      renderList()
      const card = (await screen.findByRole('heading', { name: 'Career workshop' })).closest('article')
      act(() => {
        if (trigger === 'timer') refreshCallback()
        else window.dispatchEvent(new Event('focus'))
      })
      await waitFor(() => expect(listCalls()).toHaveLength(2))
      expect(screen.queryByText('Loading events…')).not.toBeInTheDocument()
      expect(screen.getByRole('heading', { name: 'Career workshop' }).closest('article')).toBe(card)
      await act(async () => rejectRefresh(new Error('Offline')))
      expect(await screen.findByRole('alert')).toHaveTextContent('Offline')
      expect(screen.getByRole('heading', { name: 'Career workshop' }).closest('article')).toBe(card)
    } finally { vi.restoreAllMocks() }
  })

  test('shows loading for changed filters and ignores an obsolete refresh response', async () => {
    let finishRefresh, finishFiltered
    let requests = 0
    mockList(() => {
      requests += 1
      if (requests === 1) return Promise.resolve(result)
      return new Promise(resolve => {
        if (requests === 2) finishRefresh = resolve
        else finishFiltered = resolve
      })
    })
    renderList()
    await screen.findByText('1 event found')
    act(() => window.dispatchEvent(new Event('focus')))
    await waitFor(() => expect(listCalls()).toHaveLength(2))
    const user = userEvent.setup()
    await user.type(screen.getByLabelText('Search events'), 'art')
    await user.click(screen.getByRole('button', { name: 'Apply filters' }))
    expect(await screen.findByText('Loading events…')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Career workshop' })).not.toBeInTheDocument()
    await act(async () => finishFiltered({ ...result, events: [], count: 0 }))
    await screen.findByText('No upcoming events found')
    await act(async () => finishRefresh(result))
    expect(screen.queryByRole('heading', { name: 'Career workshop' })).not.toBeInTheDocument()
  })

  test.each(['/events', '/events?q=applied&career=true'])('clears all draft fields before Apply on %s', async (route) => {
    mockList(() => Promise.resolve(result))
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={[route]}><EventsPage /></MemoryRouter>)
    await screen.findByText('1 event found')
    await user.clear(screen.getByLabelText('Search events'))
    await user.type(screen.getByLabelText('Search events'), 'Career')
    await user.type(screen.getByLabelText('From date'), '2026-12-01')
    await user.type(screen.getByLabelText('Through date'), '2026-12-31')
    await user.selectOptions(screen.getByLabelText('Category'), event.categories[0])
    await user.selectOptions(screen.getByLabelText('Campus'), 'brooklyn')
    if (!screen.getByLabelText('Career development').checked) await user.click(screen.getByLabelText('Career development'))
    await user.click(screen.getByLabelText('Friends going'))
    await user.click(screen.getByRole('button', { name: 'Clear filters' }))
    for (const label of ['Search events', 'From date', 'Through date', 'Category', 'Campus']) {
      expect(screen.getByLabelText(label)).toHaveValue('')
    }
    expect(screen.getByLabelText('Career development')).not.toBeChecked()
    expect(screen.getByLabelText('Friends going')).not.toBeChecked()
    await user.click(screen.getByRole('button', { name: 'Apply filters' }))
    expect(listCalls().at(-1)[0]).toBe('/events/?')
  })
})
describe('recommended events (#33)', () => {
  const art = { ...event, id: 2, title: 'Art tour', categories: ['Arts'], friends_going_count: 1, reason: 'Because you’re interested in Arts', matched_interests: ['Arts'] }

  function renderWith({ recommended, interests = { interests: ['Arts'], available: ['Arts', 'Music'] }, save }) {
    vi.mocked(api).mockImplementation(async (path, options) => {
      if (path === '/events/recommended/') return typeof recommended === 'function' ? recommended() : recommended
      if (path === '/events/interests/') return options?.method === 'PUT' ? save(options.body) : interests
      return result
    })
    renderList()
  }
  const section = async () => (await screen.findByRole('heading', { name: 'Recommended for you' })).closest('section')

  test('shows recommended events with why each was picked', async () => {
    renderWith({ recommended: { recommendations: [art], interests: ['Arts'], needs_interests: false } })
    const box = await section()
    expect(box).toHaveTextContent('Your interests: Arts')
    expect(box).toHaveTextContent('Because you’re interested in Arts')
    expect(box).toHaveTextContent('1 friend going')
    expect(screen.getByRole('link', { name: 'Art tour' })).toHaveAttribute('href', '/events/2')
    expect(screen.getByRole('button', { name: 'Edit interests' })).toBeInTheDocument()
  })

  test('asks you to choose interests when it has nothing to go on', async () => {
    renderWith({ recommended: { recommendations: [], interests: [], needs_interests: true } })
    expect(await section()).toHaveTextContent('Pick a few interests to get event recommendations.')
    expect(screen.getByRole('button', { name: 'Choose interests' })).toBeInTheDocument()
  })

  test('says when nothing matches your interests', async () => {
    renderWith({ recommended: { recommendations: [], interests: ['Music'], needs_interests: false } })
    expect(await section()).toHaveTextContent('No upcoming events match your interests right now.')
  })

  test('choosing interests saves them and refreshes the recommendations', async () => {
    const user = userEvent.setup()
    let picked = []
    const save = vi.fn((body) => { picked = body.categories; return { interests: picked, available: ['Arts', 'Music'] } })
    renderWith({
      interests: { interests: [], available: ['Arts', 'Music'] },
      recommended: () => picked.length
        ? { recommendations: [art], interests: picked, needs_interests: false }
        : { recommendations: [], interests: [], needs_interests: true },
      save,
    })
    await user.click(await screen.findByRole('button', { name: 'Choose interests' }))
    await user.click(await screen.findByLabelText('Arts'))
    await user.click(screen.getByRole('button', { name: 'Save interests' }))
    expect(save).toHaveBeenCalledWith({ categories: ['Arts'] })
    expect(await screen.findByRole('link', { name: 'Art tour' })).toBeInTheDocument()
    expect(await section()).toHaveTextContent('Your interests: Arts')
  })

  test('shows the error when saving fails, and Cancel keeps the old interests', async () => {
    const user = userEvent.setup()
    const save = () => { throw Object.assign(new Error('Bad request'), { errors: { categories: ['Choose interests from the list.'] } }) }
    renderWith({ recommended: { recommendations: [art], interests: ['Arts'], needs_interests: false }, save })
    await user.click(await screen.findByRole('button', { name: 'Edit interests' }))
    expect(await screen.findByLabelText('Arts')).toBeChecked()
    await user.click(screen.getByLabelText('Music'))
    await user.click(screen.getByRole('button', { name: 'Save interests' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Choose interests from the list.')
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(await section()).toHaveTextContent('Your interests: Arts')
  })

  test('a failed load can be retried', async () => {
    const user = userEvent.setup()
    let calls = 0
    renderWith({ recommended: () => { calls += 1; if (calls === 1) throw new Error('Offline'); return { recommendations: [art], interests: ['Arts'], needs_interests: false } } })
    expect(await screen.findByRole('alert')).toHaveTextContent('Offline')
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('link', { name: 'Art tour' })).toBeInTheDocument()
  })
})
