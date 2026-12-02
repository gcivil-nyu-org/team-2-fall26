import { useEffect, useState } from 'react'
import { Info, TriangleAlert } from 'lucide-react'

import { api } from './api'

// #55: the announcement an administrator set in the platform settings. It is
// looked up again on every page change, so a new or removed announcement shows
// without signing in again. A failed lookup just leaves the banner as it was.
export default function AnnouncementBanner({ refreshKey }) {
  const [announcement, setAnnouncement] = useState(null)

  useEffect(() => {
    let active = true
    async function load() {
      try {
        const data = await api('/announcement/')
        if (active) setAnnouncement(data?.announcement || null)
      } catch {
        // Keep showing what we had.
      }
    }
    load()
    return () => { active = false }
  }, [refreshKey])

  if (!announcement?.message) return null
  const warning = announcement.level === 'warning'
  const Icon = warning ? TriangleAlert : Info
  return <div className={`study-notice announcement-banner ${warning ? 'study-notice--warning' : 'study-notice--reminder'}`} role="status" aria-label="Announcement">
    <Icon size={18} aria-hidden="true" />
    <p>{announcement.message}</p>
  </div>
}
