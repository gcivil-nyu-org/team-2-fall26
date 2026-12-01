import { useEffect, useState } from 'react'

// A profile photo that never shows as a broken image: if the file is missing or
// can't be loaded (for example after a redeploy wiped local uploads), the
// student's initial is shown instead.
export default function AvatarImage({ src, fallback }) {
  const [failed, setFailed] = useState(false)
  useEffect(() => { setFailed(false) }, [src])
  if (!src || failed) return fallback
  return <img src={src} alt="" onError={() => setFailed(true)} />
}
