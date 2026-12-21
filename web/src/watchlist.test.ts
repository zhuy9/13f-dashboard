import { expect, it } from 'vitest'
import { reconcile, retiredSymbol, type Watched, type WatchState } from './watchlist'

const item: Watched = { kind: 'stock', id: 'AAA', label: 'AAA', report: {
  period: '2026-03-31', methodologyVersion: 2, fingerprint: 'original', summary: '2 added', sources: ['https://example.test/filing'],
} }
const baseline: WatchState = { version: 1, items: [item], events: [] }
it('starts from a baseline, deduplicates reruns and keeps unavailable reports unchanged', () => {
  expect(reconcile(baseline, [item]).events).toEqual([])
  const next = { ...item, report: { ...item.report, period: '2026-06-30', fingerprint: 'new' } }
  const first = reconcile(baseline, [next])
  expect(first.events[0].change).toBe('New quarterly report')
  expect(reconcile(first, [next])).toEqual(first)
  expect(reconcile(first, [])).toEqual(first)
})
it('labels revisions and methodology recalculations separately from a new report', () => {
  const revision = { ...item, report: { ...item.report, fingerprint: 'corrected' } }
  expect(reconcile(baseline, [revision]).events[0].change).toBe('Revised quarterly report')
  const recalc = { ...revision, report: { ...revision.report, methodologyVersion: 3 } }
  expect(reconcile(baseline, [recalc]).events[0].change).toBe('Methodology recalculation')
})

it('retires old stock IDs only after cutover', () => {
  expect(retiredSymbol('_AAA000000', 'old')).toBe(false)
  expect(retiredSymbol('_AAA000000', 'v2-test')).toBe(true)
  for (const id of ['ABC', '_ISSUER0000000001', '_SEC' + 'A'.repeat(24)]) {
    expect(retiredSymbol(id, 'v2-test')).toBe(false)
  }
})

it('distinguishes the manager identifier transition from subsequent corrections', () => {
  const manager: Watched = { ...item, kind: 'manager' }
  const next = { ...manager, report: { ...item.report, opaqueSymbols: true, fingerprint: 'v2' } }
  const migrated = reconcile({ ...baseline, items: [manager] }, [next])
  expect(migrated.events[0].change).toBe('Security identifiers updated')
  const revised = { ...next, report: { ...next.report, fingerprint: 'correction' } }
  expect(reconcile(migrated, [revised]).events[0].change).toBe('Revised quarterly report')
})
