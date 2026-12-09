/**
 * Template registry. The JSON files live in docs/print-scan/templates/ (the single source shared with the
 * print design and the Python reference tools) and are imported from there, not copied.
 */
import week1 from '../../../../docs/print-scan/templates/week.v1.json'
import week2 from '../../../../docs/print-scan/templates/week.v2.json'
import matrix2 from '../../../../docs/print-scan/templates/matrix.v2.json'
import budget2 from '../../../../docs/print-scan/templates/budget.v2.json'
import month2 from '../../../../docs/print-scan/templates/month.v2.json'
import quarter2 from '../../../../docs/print-scan/templates/quarter.v2.json'
import year2 from '../../../../docs/print-scan/templates/year.v2.json'
import review2 from '../../../../docs/print-scan/templates/review.v2.json'
import notes2 from '../../../../docs/print-scan/templates/notes.v2.json'
import type { PageCode, PageTemplate } from './types'

/** QR page-type letter -> template page_type (SPEC §4). */
const TYPE_NAMES: Record<string, string> = {
  W: 'week',
  X: 'matrix',
  B: 'budget',
  M: 'month',
  Q: 'quarter',
  Y: 'year',
  R: 'review',
  N: 'notes',
}

const TEMPLATES: Record<string, PageTemplate> = {
  'week.v1': week1 as unknown as PageTemplate,
  'week.v2': week2 as unknown as PageTemplate,
  'matrix.v2': matrix2 as unknown as PageTemplate,
  'budget.v2': budget2 as unknown as PageTemplate,
  'month.v2': month2 as unknown as PageTemplate,
  'quarter.v2': quarter2 as unknown as PageTemplate,
  'year.v2': year2 as unknown as PageTemplate,
  'review.v2': review2 as unknown as PageTemplate,
  'notes.v2': notes2 as unknown as PageTemplate,
}

/** Parse `P27:<layout>:<type>:<key>`; null when it is not one of ours. The key may itself contain ':'. */
export function parsePageCode(raw: string): PageCode | null {
  const [product, layout, type, ...rest] = raw.trim().split(':')
  const key = rest.join(':')
  if (product !== 'P27' || !/^\d+$/.test(layout ?? '') || !type || !key) return null
  return { raw: raw.trim(), product: 'P27', layout: Number(layout), type, key }
}

export const templateId = (code: PageCode): string | null => {
  const name = TYPE_NAMES[code.type]
  return name ? `${name}.v${code.layout}` : null
}

export function resolveTemplate(code: PageCode): { id: string; template: PageTemplate } | null {
  const id = templateId(code)
  const template = id ? TEMPLATES[id] : undefined
  return id && template ? { id, template } : null
}

/** All registered templates (used to locate the QR before the page type is known). */
export const allTemplates = (): { id: string; template: PageTemplate }[] =>
  Object.entries(TEMPLATES).map(([id, template]) => ({ id, template }))
