/** Company analytics: charts for one company, picked from the analysed reports.
 *  Latest year is compared with the previous year. Only verified numbers are plotted.
 *  Colours are CSS variables (src/index.css), so light and dark themes both work. */
import { useState } from 'react'
import { Bar, BarChart, CartesianGrid, Cell, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { fmtAmount, getFlags, latestYear, pretty, type Flag, type Metric } from '../api/analysis'
import { useLoad } from './useLoad'

export interface AnalyticsCompany {
  docId: string
  company: string
  rows: Metric[]
}

type Severity = Flag['severity']
const SEVERITY: Severity[] = ['High', 'Medium', 'Low']
const SEV_COLOUR: Record<Severity, string> = { High: 'var(--oxblood)', Medium: 'var(--brass)', Low: 'var(--info)' }

const LATEST = 'var(--teal)'
const PREVIOUS = 'var(--bar)'

const TICK = { fill: 'var(--muted)', fontSize: 12 }
const TOOLTIP = {
  contentStyle: { background: 'var(--card)', border: '1px solid var(--line)', borderRadius: 10, color: 'var(--ink)', fontSize: 13 },
  labelStyle: { color: 'var(--ink)', fontWeight: 600 },
  itemStyle: { color: 'var(--ink-2)' },
  cursor: { fill: 'var(--chip)' },
}

const compact = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 })

/** A verified number for one metric and year, or null. */
function val(rows: Metric[], name: string, year: number | null): number | null {
  if (year === null) return null
  const r = rows.find(m => m.name === name && m.year === year && m.status === 'verified')
  return r && r.value !== null ? r.value : null
}

function previousYear(rows: Metric[], latest: number | null): number | null {
  if (latest === null) return null
  const ys = rows.map(r => r.year).filter((y): y is number => y !== null && y < latest)
  return ys.length ? Math.max(...ys) : null
}

function unitOf(rows: Metric[], name: string): string {
  return rows.find(r => r.name === name)?.unit ?? ''
}

interface Pair { name: string; previous: number | null; latest: number | null }

function pairs(rows: Metric[], names: string[], prev: number | null, last: number | null): Pair[] {
  return names
    .map(n => ({ name: pretty(n), previous: val(rows, n, prev), latest: val(rows, n, last) }))
    .filter(p => p.previous !== null || p.latest !== null)
}

function Legend({ items }: { items: { label: string; colour: string }[] }) {
  return (
    <div className="an-legend">
      {items.map(i => <span key={i.label}><i style={{ background: i.colour }} />{i.label}</span>)}
    </div>
  )
}

function YearBars({ title, sub, data, prev, last, format, aria }: {
  title: string; sub?: string; data: Pair[]; prev: number | null; last: number | null
  format: (v: number) => string; aria: string
}) {
  const legend = [
    ...(prev !== null ? [{ label: String(prev), colour: PREVIOUS }] : []),
    ...(last !== null ? [{ label: String(last), colour: LATEST }] : []),
  ]
  return (
    <div className="card">
      <h2>{title}</h2>
      {sub && <p className="sub">{sub}</p>}
      {data.length === 0 ? (
        <div className="an-empty">Not reported in this document.</div>
      ) : (
        <>
          <Legend items={legend} />
          <div role="img" aria-label={aria}>
            <ResponsiveContainer width="100%" height={210}>
              <BarChart data={data} margin={{ top: 6, right: 4, left: 0, bottom: 0 }}>
                <CartesianGrid stroke="var(--line)" vertical={false} />
                <XAxis dataKey="name" tick={TICK} axisLine={{ stroke: 'var(--line)' }} tickLine={false} />
                <YAxis tick={TICK} axisLine={false} tickLine={false} width={46} tickFormatter={v => compact.format(Number(v))} />
                <Tooltip {...TOOLTIP} formatter={(v) => format(Number(v))} />
                {prev !== null && <Bar dataKey="previous" name={String(prev)} fill={PREVIOUS} radius={[4, 4, 0, 0]} maxBarSize={28} />}
                {last !== null && <Bar dataKey="latest" name={String(last)} fill={LATEST} radius={[4, 4, 0, 0]} maxBarSize={28} />}
              </BarChart>
            </ResponsiveContainer>
          </div>
        </>
      )}
    </div>
  )
}

interface Slice { name: string; value: number; colour: string }

function Donut({ title, slices, centre, empty, aria, format }: {
  title: string; slices: Slice[]; centre?: string; empty: string; aria: string; format: (v: number) => string
}) {
  const total = slices.reduce((s, x) => s + x.value, 0)
  return (
    <div className="card">
      <h2>{title}</h2>
      {total <= 0 ? (
        <div className="an-empty">{empty}</div>
      ) : (
        <>
          <Legend items={slices.map(s => ({ label: `${s.name} ${format(s.value)}`, colour: s.colour }))} />
          <div className="an-donut" role="img" aria-label={aria}>
            <ResponsiveContainer width="100%" height={150}>
              <PieChart>
                <Pie data={slices} dataKey="value" nameKey="name" innerRadius="62%" outerRadius="92%" stroke="var(--card)" strokeWidth={2} startAngle={90} endAngle={-270}>
                  {slices.map(s => <Cell key={s.name} fill={s.colour} />)}
                </Pie>
                <Tooltip {...TOOLTIP} formatter={(v) => format(Number(v))} />
              </PieChart>
            </ResponsiveContainer>
            {centre && <div className="an-centre">{centre}</div>}
          </div>
        </>
      )}
    </div>
  )
}

export function CompanyAnalytics({ companies }: { companies: AnalyticsCompany[] }) {
  const [pick, setPick] = useState(0)
  const co = companies[Math.min(pick, companies.length - 1)]
  const flags = useLoad(() => getFlags(co.docId), [co.docId])

  const { rows } = co
  const last = latestYear(rows)
  const prev = previousYear(rows, last)

  const amountUnit = unitOf(rows, 'net_profit') || unitOf(rows, 'revenue')
  const amount = (v: number) => (amountUnit ? `${fmtAmount(v, amountUnit)} ${amountUnit}` : fmtAmount(v, null))
  const pct = (v: number) => `${v.toFixed(1)}%`

  const kpi = (name: string) => val(rows, name, last)
  const growth = kpi('revenue_growth_pct')
  const margin = kpi('net_margin_pct')
  const de = kpi('debt_to_equity')
  const cr = kpi('current_ratio')

  const assets = val(rows, 'total_assets', last)
  const equity = val(rows, 'total_equity', last)
  const liabilities = val(rows, 'total_liabilities', last) ?? (assets !== null && equity !== null ? assets - equity : null)
  const funding: Slice[] = equity !== null && liabilities !== null && equity > 0 && liabilities > 0
    ? [{ name: 'Equity', value: equity, colour: 'var(--teal)' }, { name: 'Liabilities', value: liabilities, colour: 'var(--brass)' }]
    : []
  const fundingTotal = funding.reduce((s, x) => s + x.value, 0)

  const counts = SEVERITY.map(s => ({ s, n: (flags.data ?? []).filter(f => f.severity === s).length }))
  const flagSlices: Slice[] = counts.filter(c => c.n > 0).map(c => ({ name: c.s, value: c.n, colour: SEV_COLOUR[c.s] }))
  const flagTotal = counts.reduce((s, c) => s + c.n, 0)

  return (
    <section aria-label="Company analytics">
      <div className="an-head">
        <div>
          <h2>Company analytics</h2>
          <p className="sub">
            {last !== null && prev !== null ? `${last} compared with ${prev}.` : last !== null ? `${last} only. No earlier year in this report.` : 'No year found.'}
            {' '}Only verified numbers are plotted.
          </p>
        </div>
        <label className="an-pick">
          Company
          <select className="field" value={Math.min(pick, companies.length - 1)} onChange={e => setPick(Number(e.target.value))}>
            {companies.map((c, i) => <option key={c.docId} value={i}>{c.company}</option>)}
          </select>
        </label>
      </div>

      <div className="an-kpis">
        <div className="an-kpi"><div className="label">Revenue growth</div><div className="value">{growth === null ? '—' : `${growth > 0 ? '+' : ''}${growth.toFixed(1)}%`}</div></div>
        <div className="an-kpi"><div className="label">Net margin</div><div className="value">{margin === null ? '—' : `${margin.toFixed(1)}%`}</div></div>
        <div className="an-kpi"><div className="label">Debt to equity</div><div className="value">{de === null ? '—' : `${de.toFixed(2)}x`}</div></div>
        <div className="an-kpi"><div className="label">Current ratio</div><div className="value">{cr === null ? '—' : cr.toFixed(2)}</div></div>
        <div className="an-kpi"><div className="label">Red flags</div><div className="value">{flags.data ? flagTotal : '—'}</div></div>
      </div>

      <div className="an-grid">
        <YearBars title="Revenue and net profit" sub={amountUnit || undefined} prev={prev} last={last}
          data={pairs(rows, ['revenue', 'net_profit'], prev, last)} format={amount}
          aria="Bars comparing revenue and net profit in the latest and previous year" />
        <YearBars title="Margins" sub="percent of revenue" prev={prev} last={last}
          data={pairs(rows, ['gross_margin_pct', 'operating_margin_pct', 'net_margin_pct'], prev, last)} format={pct}
          aria="Bars comparing gross, operating and net margin in the latest and previous year" />
        <YearBars title="Cash flow vs profit" sub={amountUnit || undefined} prev={prev} last={last}
          data={pairs(rows, ['operating_cash_flow', 'net_profit', 'free_cash_flow'], prev, last)} format={amount}
          aria="Bars comparing operating cash flow, net profit and free cash flow in the latest and previous year" />
        <div className="an-pair">
          <Donut title="Funding mix" slices={funding} empty="Needs total assets and equity."
            format={v => `${Math.round((v / (fundingTotal || 1)) * 100)}%`}
            aria={funding.length ? `Donut: equity ${Math.round((funding[0].value / fundingTotal) * 100)} percent, liabilities ${Math.round((funding[1].value / fundingTotal) * 100)} percent of total assets` : 'No funding data'} />
          <Donut title="Red flags" slices={flagSlices} centre={flagTotal ? String(flagTotal) : undefined}
            empty={flags.loading ? 'Loading…' : flags.error ? 'Could not load flags.' : 'No red flags found.'}
            format={v => String(v)}
            aria={`Donut of red flags by severity: ${counts.map(c => `${c.n} ${c.s.toLowerCase()}`).join(', ')}`} />
        </div>
      </div>
    </section>
  )
}
