import { afterEach, describe, expect, test, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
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
