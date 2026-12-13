import { useEffect, useRef, useState } from 'react'
import './AddDVDMenu.css'
import './AccountMenu.css'

function AccountMenu({ baseURL, userName, onSelect, onDemoSeeded, open, setOpen }) {
  const [accounts, setAccounts] = useState([])
  const [loading, setLoading] = useState(false)
  const [loadError, setLoadError] = useState('')
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')
  const [newUsername, setNewUsername] = useState('')
  const [creating, setCreating] = useState(false)
  const [seeding, setSeeding] = useState(false)
  const [demoError, setDemoError] = useState('')
  const [demoSuccess, setDemoSuccess] = useState('')
  const [reload, setReload] = useState(0)
  const creatingRef = useRef(false)
  const seedingRef = useRef(false)
  const toggleRef = useRef(null)

  useEffect(() => {
    if (!open) return
    //if this menu is open, load accounts
    const controller = new AbortController()
    async function loadAccounts() {
      setLoading(true)
      setLoadError('')
      try {
        const response = await fetch(`${baseURL}/api/accounts/`, { signal: controller.signal })
        //check if the response is ok before parsing JSON
        if (!response.ok) throw new Error(`Could not load accounts (${response.status}).`)
        const data = await response.json()
        //update accounts state if the request was not aborted
        if (!controller.signal.aborted) setAccounts(data)
      } catch (requestError) {
        if (!controller.signal.aborted) {
          console.error('Failed to load accounts:', requestError)
          setLoadError(requestError.message || 'Could not load accounts.')
        }
      } finally {
        //signal loading finished
        if (!controller.signal.aborted) setLoading(false)
      }
    }
    loadAccounts()
    return () => controller.abort()
  }, [open, baseURL, reload])

  function closeMenu() {
    setOpen(false)
    toggleRef.current?.focus()
  }

  async function createAccount(event) {
    event.preventDefault()
    //if an account is already being created, do nothing
    if (creatingRef.current || seedingRef.current) return
    //trim and validate the new username before proceeding
    const username = newUsername.trim()
    //username must be 1-64 characters, letters, numbers, underscores, or hyphens
    if (!/^[A-Za-z0-9_-]{1,64}$/.test(username)) {
      setError('Use 1-64 letters, numbers, underscores, or hyphens.')
      return
    }

    creatingRef.current = true
    setCreating(true)
    setError('')
    setSuccess('')
    setDemoError('')
    setDemoSuccess('')
    //send request to create a new account
    try {
      const response = await fetch(`${baseURL}/api/accounts/`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username }),
      })
      if (!response.ok) {
        const body = await response.json().catch(() => null)
        throw new Error(typeof body?.detail === 'string' ? body.detail : `Request failed (${response.status}).`)
      }
      const account = await response.json()
      //update accounts state with the newly created account, ensuring no new account duplicates
      setAccounts(previous => [...previous.filter(item => item.username !== account.username), account])
      if (loadError) setReload(value => value + 1)
      onSelect(account.username)//select the newly created account 
      setNewUsername('')
      setSuccess(`Created and selected "${account.username}".`)
    } catch (requestError) {
      console.error('Failed to create account:', requestError)
      setError(requestError.message || 'Could not create account.')
    } finally {
      creatingRef.current = false
      setCreating(false)
    }
  }
  //
  async function seedDemo() {
    //if a demo is already being seeded, do nothing
    if (seedingRef.current || creatingRef.current) return
    seedingRef.current = true
    setSeeding(true)
    setDemoError('')
    setDemoSuccess('')
    setError('')
    setSuccess('')
    //send request to seed demo data
    try {
      const response = await fetch(`${baseURL}/api/demo/seed`, { method: 'POST' })
      if (!response.ok) {
        if (response.status === 404) {
          throw new Error('Demo seeding is unavailable. Enable ENABLE_DEMO_SEED=1 and restart the API.')
        }
        const body = await response.json().catch(() => null)
        throw new Error(typeof body?.detail === 'string' ? body.detail : `Request failed (${response.status}).`)
      }
      const result = await response.json()
      //update accounts state with the newly created demoAccount, ensuring no new account duplicates
      setAccounts(previous => [...previous.filter(item => item.username !== result.username), { username: result.username }])
      setReload(value => value + 1)
      onDemoSeeded(result.username)
      setDemoSuccess(`Demo ready. Added ${result.added_to_shelf} of ${result.snapshot_dvds} demo DVDs; selected "${result.username}".`)
    } catch (requestError) {
      console.error('Failed to populate demo data:', requestError)
      setDemoError(requestError.message || 'Could not populate demo data.')
    } finally {
      seedingRef.current = false
      setSeeding(false)
    }
  }

  return (
    <div className="add-dvd-menu account-menu">
      <button ref={toggleRef} type="button" className="add-dvd-toggle account-toggle"
        aria-label={open ? 'Close account menu' : 'Open account menu'} aria-expanded={open}
        aria-controls="account-panel" onClick={() => setOpen(!open)}>
        <span aria-hidden="true">👤</span>
      </button>
      {open && (
        <section id="account-panel" className="add-dvd-panel account-panel" aria-labelledby="account-heading"
          onKeyDown={(event) => { if (event.key === 'Escape') closeMenu() }}>
          <div className="add-dvd-heading">
            <div>
              <h2 id="account-heading">Accounts</h2>
              <p>Current account: {userName}</p>
            </div>
            <button type="button" className="add-dvd-close" onClick={closeMenu} aria-label="Close account menu">×</button>
          </div>
          <p className="add-dvd-hint">Accounts are not password-protected. Anyone with access can select any account. This page was created to debug for future real account functionality.</p>
          <label htmlFor="account-select">Choose an account</label>
          <select id="account-select" value={accounts.some(account => account.username === userName) ? userName : ''}
            disabled={loading || creating || seeding || !!loadError}
            onChange={(event) => { if (event.target.value) { onSelect(event.target.value); setSuccess(''); setError(''); setDemoSuccess(''); setDemoError('') } }}>
            <option value="" disabled>{loading ? 'Loading accounts...' : 'Select an account'}</option>
            {accounts.map(account => <option key={account.username} value={account.username}>{account.username}</option>)}
          </select>
          {loadError && <p className="add-dvd-error" role="alert">{loadError}</p>}
          {loadError && <button type="button" onClick={() => setReload(value => value + 1)}>Retry loading accounts</button>}
          {!loading && !loadError && accounts.length === 0 && <p className="add-dvd-hint">No accounts yet. Create one below.</p>}
          <form onSubmit={createAccount}>
            <label htmlFor="new-account-name">Create a new account</label>
            <input id="new-account-name" value={newUsername} onChange={(event) => setNewUsername(event.target.value)}
              placeholder="Username" maxLength={64} required />
            <p className="add-dvd-hint">Use letters, numbers, underscores, or hyphens. Names are case-sensitive.</p>
            {error && <p className="add-dvd-error" role="alert">{error}</p>}
            {success && <p className="add-dvd-success" role="status">{success}</p>}
            <button type="submit" className="add-dvd-submit" disabled={creating || loading || seeding}>
              {creating ? 'Creating account...' : 'Create and select account'}
            </button>
          </form>
          <div className="account-demo">
            <h3>Demo data</h3>
            <p className="add-dvd-hint">Populate the demo DVDs and select demoUser. Existing accounts and shelf selections are preserved.</p>
            <button type="button" className="add-dvd-submit" onClick={seedDemo} disabled={seeding || creating}>
              {seeding ? 'Populating demo data...' : 'Populate demo data'}
            </button>
            {demoError && <p className="add-dvd-error" role="alert">{demoError}</p>}
            {demoSuccess && <p className="add-dvd-success" role="status">{demoSuccess}</p>}
          </div>
        </section>
      )}
    </div>
  )
}

export default AccountMenu
