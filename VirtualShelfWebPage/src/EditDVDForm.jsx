import { useEffect, useRef, useState } from 'react'

const faces = ['front_face', 'back_face', 'spine']
const labels = { front_face: 'Front cover', back_face: 'Back cover', spine: 'Spine' }

function EditDVDForm({ baseURL, userName, dvd, onUpdated, onOperationError }) {
  // State for available texture sets, chosen texture, and loading status
  const [textureIds, setTextureIds] = useState([])//all available texture sets for DVD
  const [textureId, setTextureId] = useState(dvd.textureSetId)//chosen texture set for this user
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [reload, setReload] = useState(0)//reloads TEXTURES SETS for the currently select DVD
  // Form submission state and refs
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')
  const submittingRef = useRef(false)

  // Load available texture sets for this DVD
  useEffect(() => {
    const controller = new AbortController()
    async function loadTextures() {
      setLoading(true)
      setLoadError('')
      try {
        const response = await fetch(`${baseURL}/api/dvds/${encodeURIComponent(dvd.id)}`, { signal: controller.signal })
        if (!response.ok) throw new Error(`Could not load texture sets (${response.status}).`)
        const data = await response.json()
        if (!controller.signal.aborted) setTextureIds(data.texture_set_ids)
      } catch (requestError) {
        if (!controller.signal.aborted) {//if 
          console.error('Failed to load texture sets:', requestError)
          setLoadError(requestError.message || 'Could not load texture sets.')
        }
      } finally {
        if (!controller.signal.aborted) setLoading(false)
      }
    }
    loadTextures()
    return () => controller.abort()
  }, [baseURL, dvd.id, reload])

  // Submit edited DVD details to the server
  async function submit(event) {
    event.preventDefault()//stops browser from submitting the form/reloading the page
    // Prevent submission if already submitting, still loading textures, encountered load error, or chosen texture is invalid
    if (submittingRef.current || loading || loadError || !textureIds.includes(textureId)) return
    const form = event.currentTarget//get form element
    const data = new FormData(form)
    const title = data.get('title').trim()
    //verifies title is not empty
    if (!title) {
      setError('Enter a title.')
      return
    }
    data.set('title', title)
    // Convert actors and directors to JSON arrays, one per line
    for (const field of ['actors', 'directors']) {
      data.set(field, JSON.stringify(data.get(field).split('\n').map(name => name.trim()).filter(Boolean)))
    }
    // Remove any empty file inputs for faces
    for (const face of faces) {
      if (!data.get(face).name) data.delete(face)
    }
    data.set('texture_set_id', textureId)
    setError('')
    setSuccess('')
    //start submission process
    submittingRef.current = true
    setSubmitting(true)
    try {
      const response = await fetch(
        `${baseURL}/api/dvds/user/${encodeURIComponent(userName)}/${encodeURIComponent(dvd.id)}`,
        { method: 'PATCH', body: data },
      )
      // Check if the response failed
      if (!response.ok) {
        const body = await response.json().catch(() => null)
        throw new Error(typeof body?.detail === 'string' ? body.detail : `Request failed (${response.status}).`)
      }
      // If successful, update local state and notify parent component
      const updated = await response.json()
      onUpdated(updated)//notify parent component of the update
      setTextureId(updated.texture_set_ids[0])
      //reset file inputs for faces
      for (const face of faces) form.elements.namedItem(face).value = ''
      setSuccess(`Saved changes to "${updated.title}".`)
      setReload(value => value + 1)//reload available textures
    } catch (requestError) {//if api call fails
      console.error('Failed to update DVD:', requestError)
      setError(requestError.message || 'Failed to update DVD. Please try again.')
      onOperationError(requestError.message || 'Failed to update DVD.')
    } finally {
      submittingRef.current = false
      setSubmitting(false)
    }
  }

  return (
    <form onSubmit={submit}>
      <p className="add-dvd-hint">Editing {dvd.title}. Details change for everyone using this DVD; texture selection only changes your shelf.</p>
      <label htmlFor="edit-dvd-title">Title</label>
      <input id="edit-dvd-title" name="title" defaultValue={dvd.title} required disabled={submitting} />
      <label htmlFor="edit-dvd-actors">Actors <span>(one per line)</span></label>
      <textarea id="edit-dvd-actors" name="actors" rows="2" defaultValue={dvd.actors.join('\n')} disabled={submitting} />
      <label htmlFor="edit-dvd-directors">Directors <span>(one per line)</span></label>
      <textarea id="edit-dvd-directors" name="directors" rows="2" defaultValue={dvd.directors.join('\n')} disabled={submitting} />
      <label htmlFor="edit-dvd-description">Description</label>
      <textarea id="edit-dvd-description" name="description" rows="3" defaultValue={dvd.desc} disabled={submitting} />
      {loading && <p className="add-dvd-hint" role="status">Loading texture sets…</p>}
      {loadError && <p className="add-dvd-error" role="alert">{loadError}</p>}
      {loadError && <button type="button" onClick={() => setReload(value => value + 1)}>Retry loading textures</button>}
      {/*Show texture set choices after texture loading finishes*/}
      {!loading && !loadError && (
        <fieldset className="dvd-choice-list">
          <legend>Choose a texture set</legend>
          {textureIds.map((id, index) => (
            <label key={id} className="texture-choice">
              <input type="radio" name="texture-choice" value={id} checked={textureId === id} disabled={submitting}
                onChange={() => setTextureId(id)} />
              <span>Texture set {index + 1}{id === dvd.textureSetId ? ' (current)' : ''}
                <span className="texture-previews">
                  {faces.map(face => (
                    <span key={face}>
                      <img src={`${baseURL}/api/textures/${id}/${face}`} alt={`${labels[face]} preview`}
                        onError={(event) => { event.currentTarget.hidden = true; event.currentTarget.nextSibling.hidden = false }} />
                      <span className="texture-preview-error" hidden>Preview unavailable</span>
                      <small>{labels[face]}</small>
                    </span>
                  ))}
                </span>
              </span>
            </label>
          ))}
        </fieldset>
      )}
      <p className="add-dvd-hint">Optionally upload replacements for any sides of the selected set. PNG, JPEG, WebP and GIF are supported.</p>
      {faces.map(face => (
        <div key={face}>
          <label htmlFor={`edit-dvd-${face}`}>{labels[face]}</label>
          <input id={`edit-dvd-${face}`} name={face} type="file" accept=".png,.jpg,.jpeg,.webp,.gif" disabled={submitting} />
        </div>
      ))}
      {error && <p className="add-dvd-error" role="alert">{error}</p>}
      {success && <p className="add-dvd-success" role="status">{success}</p>}
      <button className="add-dvd-submit" type="submit" disabled={submitting || loading || !!loadError || !textureIds.includes(textureId)}>
        {submitting ? 'Saving…' : 'Save changes'}
      </button>
    </form>
  )
}

export default EditDVDForm
