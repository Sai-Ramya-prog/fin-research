/** Head to head: pick two different companies, then see who is better at what.
 *  No numbers are repeated here (Metrics and Compare show those). The winners come
 *  from the backend's code; the AI only explains them. */
import { useState } from 'react'
import { PageHead } from '../components/PageHead'
import { EmptyState } from '../components/EmptyState'
import { useLoad } from '../components/useLoad'
import { analysed, label, listDocs, type DocItem } from '../api/analysis'
import { compareTwo, type HeadToHead, type HeadToHeadNotes } from '../api/headToHead'

const sameCompany = (x: DocItem | undefined, y: DocItem | undefined) =>
  !!x && !!y && (x.id === y.id || (!!x.company && x.company.trim().toUpperCase() === (y.company ?? '').trim().toUpperCase()))

const option = (d: DocItem) => `${label(d)}${d.fiscal_year ? ` ${d.fiscal_year}` : ''}`

function Notes({ name, notes }: { name: string; notes: HeadToHeadNotes }) {
  if (notes.strengths.length === 0 && notes.watch_outs.length === 0) return null
  return (
    <div className="card">
      <h2>{name}</h2>
      {notes.strengths.length > 0 && (<>
        <div className="h2h-kicker good">Strengths</div>
        <ul className="h2h-list">{notes.strengths.map((s, i) => <li key={i}>{s}</li>)}</ul>
      </>)}
      {notes.watch_outs.length > 0 && (<>
        <div className="h2h-kicker warn">Watch-outs</div>
        <ul className="h2h-list">{notes.watch_outs.map((s, i) => <li key={i}>{s}</li>)}</ul>
      </>)}
    </div>
  )
}

function NoWinner({ w }: { w: 'even' | 'none' }) {
  return <span className={w === 'even' ? 'h2h-even' : 'h2h-none'}>{w === 'even' ? 'Even' : 'No data'}</span>
}

export function HeadToHeadPage() {
  const docs = useLoad(async () => analysed(await listDocs()))
  const [aId, setAId] = useState('')
  const [bId, setBId] = useState('')
  const [result, setResult] = useState<HeadToHead | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const list = docs.data ?? []
  const a = list.find(d => d.id === aId)
  const b = list.find(d => d.id === bId)

  async function run(regenerate = false) {
    if (!a || !b) { setError('Pick a company on each side first.'); return }
    setBusy(true); setError(null)
    try { setResult(await compareTwo(a.id, b.id, regenerate)) }
    catch (e) { setResult(null); setError(e instanceof Error ? e.message : 'Could not compare these two.') }
    finally { setBusy(false) }
  }

  function pick(side: 'a' | 'b', id: string) {
    if (side === 'a') setAId(id); else setBId(id)
    setResult(null); setError(null)
  }

  const head = (
    <PageHead title="Head to head" accent="two companies" eyebrow="Analysis" sample={false}
      blurb="Pick one company on each side. The AI says who is better at what, and why. The numbers stay on the Metrics and Compare pages." />
  )

  if (!docs.data || list.length < 2) {
    return (
      <div className="page">
        {head}
        {docs.data && list.length < 2
          ? <div className="card"><div className="empty"><b>Two analysed reports needed</b>Upload and analyse a second company, then come back to compare them.</div></div>
          : <EmptyState loading={docs.loading} error={docs.error} />}
      </div>
    )
  }

  // A result belongs to the pair it was made for, so it is only shown while that pair is still picked.
  const shown = result && result.a.document_id === aId && result.b.document_id === bId ? result : null
  const nameA = shown?.a.company ?? (a ? label(a) : 'A')
  const nameB = shown?.b.company ?? (b ? label(b) : 'B')

  return (
    <div className="page">
      {head}

      <div className="h2h-pick">
        <label>Company A
          <select className="field" value={aId} onChange={e => pick('a', e.target.value)}>
            <option value="">Choose a company</option>
            {list.map(d => <option key={d.id} value={d.id} disabled={sameCompany(d, b)}>{option(d)}</option>)}
          </select>
        </label>
        <span className="h2h-vs" aria-hidden="true">vs</span>
        <label>Company B
          <select className="field" value={bId} onChange={e => pick('b', e.target.value)}>
            <option value="">Choose a company</option>
            {list.map(d => <option key={d.id} value={d.id} disabled={sameCompany(d, a)}>{option(d)}</option>)}
          </select>
        </label>
        <button className="btn primary" onClick={() => run(false)} disabled={busy}>{busy ? 'Comparing…' : 'Compare'}</button>
      </div>

      {error && <div className="card h2h-msg" role="alert" style={{ color: 'var(--oxblood)' }}>{error}</div>}

      {!shown && !error && !busy && (
        <div className="card"><div className="empty"><b>Choose two companies</b>Then press Compare to see who is better at what.</div></div>
      )}
      {busy && !shown && <div className="card"><div className="empty">Reading both reports…</div></div>}

      {shown && (
        <>
          {shown.notice && <div className="card h2h-msg" role="status">{shown.notice}</div>}

          <div className="card" style={{ marginBottom: 14 }}>
            <div className="h2h-row">
              <h2>Bottom line</h2>
              <div className="h2h-tools">
                {shown.cached && <span className="h2h-chip">saved result</span>}
                {shown.ai && <button className="btn outline sm" onClick={() => run(true)} disabled={busy}>{busy ? 'Working…' : 'Regenerate'}</button>}
                {!shown.ai && <button className="btn outline sm" onClick={() => run(true)} disabled={busy}>Try again</button>}
              </div>
            </div>
            <p className="h2h-bottom">{shown.bottom_line}</p>
          </div>

          <div className="card" style={{ marginBottom: 14 }}>
            <div className="h2h-row">
              <h2>Who is better at what</h2>
              <span className="h2h-tally">{nameA} {shown.tally.a} · {nameB} {shown.tally.b}{shown.tally.even ? ` · even ${shown.tally.even}` : ''}</span>
            </div>
            <div className="table-wrap">
              <table className="h2h-table">
                <thead><tr><th>Area</th><th>Better</th><th>Why</th></tr></thead>
                <tbody>
                  {shown.areas.map(r => (
                    <tr key={r.key}>
                      <td className="area">{r.label}</td>
                      <td>
                        {r.winner === 'a' || r.winner === 'b'
                          ? <span className="h2h-win">{r.winner === 'a' ? nameA : nameB}{r.lead === 'slight' && <small> slightly</small>}</span>
                          : <NoWinner w={r.winner} />}
                      </td>
                      <td className="why">{r.why}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="h2h-notes">
            <Notes name={nameA} notes={shown.a_notes} />
            <Notes name={nameB} notes={shown.b_notes} />
          </div>

          <p className="h2h-foot">Winners are decided by code from verified numbers. {shown.ai ? 'The AI only writes the explanations. ' : ''}This is analysis, not investment advice.</p>
        </>
      )}
    </div>
  )
}
