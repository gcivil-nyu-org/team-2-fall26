import { afterEach, describe, expect, test, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import { api as realApi } from './api'
import { AppShell, AuthContext } from './App'
import AvatarImage from './AvatarImage'

vi.mock('./api', async (importOriginal) => {
  const actual = await importOriginal()
  return { ...actual, api: vi.fn() }
})

afterEach(() => {
  cleanup()
  vi.mocked(realApi).mockReset()
})

describe('AvatarImage (#175)', () => {
  test('shows the photo when it loads', () => {
    const { container } = render(<span>{<AvatarImage src="/media/a.png" fallback="S" />}</span>)
    expect(container.querySelector('img')).toHaveAttribute('src', '/media/a.png')
    expect(container).not.toHaveTextContent('S')
  })

  test('shows the fallback instead of a broken image when the photo fails to load', () => {
    const { container } = render(<span><AvatarImage src="/media/missing.png" fallback="S" /></span>)
    fireEvent.error(container.querySelector('img'))
    expect(container.querySelector('img')).toBeNull()
    expect(container).toHaveTextContent('S')
  })

  test('shows the fallback when there is no photo at all', () => {
    const { container } = render(<span><AvatarImage src={null} fallback="S" /></span>)
    expect(container.querySelector('img')).toBeNull()
    expect(container).toHaveTextContent('S')
  })

  test('tries a new photo after an earlier one failed', () => {
    const { container, rerender } = render(<span><AvatarImage src="/media/old.png" fallback="S" /></span>)
    fireEvent.error(container.querySelector('img'))
    expect(container.querySelector('img')).toBeNull()
    rerender(<span><AvatarImage src="/media/new.png" fallback="S" /></span>)
    expect(container.querySelector('img')).toHaveAttribute('src', '/media/new.png')
  })

  test('the sidebar falls back to the initial when the uploaded photo returns 404', () => {
    const authValue = {
      session: { loading: false, authenticated: true, user: { first_name: 'Sanchu', email: 's@nyu.edu', profile_picture: '/media/profile-pictures/gone.png' } },
      refresh: vi.fn(), setSession: vi.fn(),
    }
    render(<MemoryRouter><AuthContext.Provider value={authValue}><AppShell>content</AppShell></AuthContext.Provider></MemoryRouter>)
    const link = screen.getByRole('link', { name: /edit your profile/i })
    fireEvent.error(link.querySelector('img'))
    expect(link.querySelector('img')).toBeNull()
    expect(link).toHaveTextContent('S')
  })
})
