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
