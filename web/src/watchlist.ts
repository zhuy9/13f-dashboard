export type WatchKind = 'stock' | 'manager'
export interface ReportSnapshot {
  period: string
  methodologyVersion: number
  opaqueSymbols?: boolean
  fingerprint: string
  summary: string
  sources: string[]
}
export interface Watched {
  kind: WatchKind
  id: string
  label: string
  report: ReportSnapshot
}
export interface WatchEvent extends Watched {
  change: 'Security identifiers updated' | 'New quarterly report' | 'Revised quarterly report' | 'Methodology recalculation'
}

export interface WatchState {
  version: 1
  items: Watched[]
  events: WatchEvent[]
  error?: string
}

/** Identifies one reported change, for dedupe and as a render key. */
export const eventId = (e: Watched) => `${e.kind}:${e.id}:${e.report.fingerprint}`

export function retiredSymbol(id: string, datasetId?: string): boolean {
  return !!datasetId?.startsWith('v2-') && id.startsWith('_') &&
    !/^_SEC[A-F0-9]{24}$/.test(id) && !/^_ISSUER[0-9-]{10,20}$/.test(id)
}

export function reconcile(state: WatchState, reports: Watched[]): WatchState {
  const events = [...state.events]
  const items = state.items.map(item => {
    const next = reports.find(r => r.kind === item.kind && r.id === item.id)
    if (!next || next.report.period < item.report.period || next.report.methodologyVersion < item.report.methodologyVersion) return item
    if (next.report.fingerprint === item.report.fingerprint) return next
    // Old fingerprints cannot distinguish an identifier change from a simultaneous correction.
    const migrated = item.kind === 'manager' && item.report.opaqueSymbols === undefined && next.report.opaqueSymbols &&
      item.report.summary === next.report.summary && JSON.stringify(item.report.sources) === JSON.stringify(next.report.sources)
    const change = next.report.methodologyVersion !== item.report.methodologyVersion ? 'Methodology recalculation'
      : next.report.period !== item.report.period ? 'New quarterly report'
      : migrated ? 'Security identifiers updated' : 'Revised quarterly report'
    if (!events.some(e => eventId(e) === eventId(next))) events.unshift({ ...next, change })
    return next
  })
  return { ...state, items, events }
}
