import { afterEach, describe, expect, test, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import { api as realApi } from './api'
import { AppShell, AuthContext } from './App'
import AnnouncementBanner from './AnnouncementBanner'

vi.mock('./api', async (importOriginal) => {
  const actual = await importOriginal()
  return { ...actual, api: vi.fn() }
})

afterEach(() => {
  cleanup()
  vi.mocked(realApi).mockReset()
})

function mockAnnouncement(announcement) {
  vi.mocked(realApi).mockImplementation(async (path) => {
    if (path === '/announcement/') return { announcement }
    return {}
  })
}

describe('announcement banner (#55)', () => {
  test('shows nothing when there is no announcement', async () => {
    mockAnnouncement(null)
    render(<AnnouncementBanner refreshKey="/dashboard" />)
    await waitFor(() => expect(realApi).toHaveBeenCalledWith('/announcement/'))
    expect(screen.queryByRole('status', { name: 'Announcement' })).not.toBeInTheDocument()
  })

  test('shows the message an administrator set', async () => {
    mockAnnouncement({ message: 'Finals week: the library is open 24 hours.', level: 'info' })
    render(<AnnouncementBanner refreshKey="/dashboard" />)
    const banner = await screen.findByRole('status', { name: 'Announcement' })
    expect(banner).toHaveTextContent('Finals week: the library is open 24 hours.')
    expect(banner).not.toHaveClass('study-notice--warning')
  })

  test('a warning looks different from information', async () => {
    mockAnnouncement({ message: 'Maintenance tonight at 10pm.', level: 'warning' })
    render(<AnnouncementBanner refreshKey="/dashboard" />)
    expect(await screen.findByRole('status', { name: 'Announcement' })).toHaveClass('study-notice--warning')
  })

  test('shows the message as plain text, never as markup', async () => {
    mockAnnouncement({ message: '<b>bold</b> <img src=x onerror=alert(1)>', level: 'info' })
    const { container } = render(<AnnouncementBanner refreshKey="/dashboard" />)
    const banner = await screen.findByRole('status', { name: 'Announcement' })
    expect(banner).toHaveTextContent('<b>bold</b>')
    expect(container.querySelector('b')).toBeNull()
    expect(container.querySelector('img')).toBeNull()
  })

  test('looks again when the page changes, so a removed announcement goes away', async () => {
    mockAnnouncement({ message: 'Heads up', level: 'info' })
    const { rerender } = render(<AnnouncementBanner refreshKey="/dashboard" />)
    expect(await screen.findByRole('status', { name: 'Announcement' })).toBeInTheDocument()
    mockAnnouncement(null)
    rerender(<AnnouncementBanner refreshKey="/courses" />)
    await waitFor(() => expect(screen.queryByRole('status', { name: 'Announcement' })).not.toBeInTheDocument())
  })

  test('keeps showing the last announcement when a refresh fails', async () => {
    mockAnnouncement({ message: 'Heads up', level: 'info' })
    const { rerender } = render(<AnnouncementBanner refreshKey="/dashboard" />)
    expect(await screen.findByRole('status', { name: 'Announcement' })).toBeInTheDocument()
    vi.mocked(realApi).mockRejectedValue(new Error('Network down.'))
    rerender(<AnnouncementBanner refreshKey="/courses" />)
    await waitFor(() => expect(realApi).toHaveBeenCalledTimes(2))
    expect(screen.getByRole('status', { name: 'Announcement' })).toHaveTextContent('Heads up')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  test('shows nothing, and no error, when it cannot be loaded at all', async () => {
    vi.mocked(realApi).mockRejectedValue(new Error('Network down.'))
    render(<AnnouncementBanner refreshKey="/dashboard" />)
    await waitFor(() => expect(realApi).toHaveBeenCalled())
    expect(screen.queryByRole('status', { name: 'Announcement' })).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  test('an announcement with no message shows nothing', async () => {
    mockAnnouncement({ message: '', level: 'info' })
    render(<AnnouncementBanner refreshKey="/dashboard" />)
    await waitFor(() => expect(realApi).toHaveBeenCalled())
    expect(screen.queryByRole('status', { name: 'Announcement' })).not.toBeInTheDocument()
  })

  test('appears above the page content on every page of the app', async () => {
    mockAnnouncement({ message: 'Welcome back', level: 'info' })
    const session = { loading: false, authenticated: true, user: { first_name: 'Sanchu', email: 'sanchu@nyu.edu', profile_picture: null } }
    render(<MemoryRouter><AuthContext.Provider value={{ session, setSession: vi.fn() }}><AppShell><p>Page content</p></AppShell></AuthContext.Provider></MemoryRouter>)
    const banner = await screen.findByRole('status', { name: 'Announcement' })
    expect(banner.compareDocumentPosition(screen.getByText('Page content')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })
})
