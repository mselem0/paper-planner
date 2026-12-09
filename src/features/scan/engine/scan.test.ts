// @vitest-environment node
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import sharp from 'sharp'
import { describe, expect, it } from 'vitest'
import { parsePageCode, probeMarkers, resolveTemplate, scanImageData, type ScanCell, type ScanOk } from './index'
import { makeImageData } from './homography'

const DIR = join(__dirname, '__fixtures__')

async function load(name: string): Promise<ImageData> {
  const { data, info } = await sharp(join(DIR, `${name}.jpg`)).ensureAlpha().raw().toBuffer({ resolveWithObject: true })
  return makeImageData(new Uint8ClampedArray(data.buffer, data.byteOffset, data.length), info.width, info.height)
}
const expected = (name: string) =>
  JSON.parse(readFileSync(join(DIR, `${name}.expected.json`), 'utf8')) as { pageId: string; cells: Record<string, boolean | string | null> }

/** value comparison: ground truth for choice-boxes is the picked value, for everything else a boolean. */
const mismatches = (cells: ScanCell[], truth: Record<string, boolean | string | null>) =>
  cells.filter((c) => c.value !== truth[c.id]).map((c) => `${c.id}: want ${truth[c.id]} got ${c.value} ${JSON.stringify(c.ratios ?? c.ratio)}`)

describe('scan engine on simulated photos', () => {
  for (const name of ['clean', 'bad', 'flipped', 'tilt20']) {
    it(`${name}: reads the page code and all 74 cells`, async () => {
      const truth = expected(name)
      const res = scanImageData(await load(name))
      expect(res.ok).toBe(true)
      const ok = res as ScanOk
      expect(ok.pageId).toBe(truth.pageId)
      expect(ok.templateId).toBe('week.v1')
      expect(ok.page).toMatchObject({ layout: 1, type: 'W', key: '2027-01-17' })
      expect(ok.cells).toHaveLength(74)
      expect(Object.keys(truth.cells)).toHaveLength(74)
      expect(mismatches(ok.cells, truth.cells)).toEqual([])
    })
  }

  it('exposes cell metadata, crops and mapsTo paths', async () => {
    const truth = expected('bad')
    const res = scanImageData(await load('bad')) as ScanOk
    const dot = res.byId['habit.0.0']
    expect(dot).toMatchObject({ kind: 'dot', mapsTo: 'weeks[2027-01-17].habits[0].done[0]' })
    expect(dot.confidence).toBeGreaterThan(0.5)
    const lines = res.cells.filter((c) => c.kind === 'text-line')
    expect(lines).toHaveLength(25)
    for (const c of lines) expect(!!c.crop).toBe(truth.cells[c.id] === true)
    const written = lines.find((c) => c.crop)!
    expect(written.crop!.width).toBeGreaterThan(400) // 76 mm at 8 px/mm
    expect(written.needsReview).toBe(true)
    // choice boxes: exactly the 9 groups, never ambiguous on clean ink
    const boxes = res.cells.filter((c) => c.kind === 'choice-boxes')
    expect(boxes).toHaveLength(9)
    expect(boxes.some((b) => b.ambiguous)).toBe(false)
  })

  it('returns the flat page when asked', async () => {
    const res = scanImageData(await load('clean'), { keepFlat: true }) as ScanOk
    expect(res.flat).toMatchObject({ width: 1184, height: 1680 })
  })

  it('reports missing corner markers with their ids', async () => {
    const img = await load('clean')
    const first = scanImageData(img) as ScanOk
    const [cx, cy] = first.markers[0] // paint over marker 0 (top-left)
    const r = Math.round(img.width * 0.03)
    for (let y = Math.round(cy - r); y < cy + r; y++)
      for (let x = Math.round(cx - r); x < cx + r; x++) { const i = (y * img.width + x) * 4; img.data[i] = img.data[i + 1] = img.data[i + 2] = 245 }
    const res = scanImageData(img)
    expect(res).toMatchObject({ ok: false, error: { code: 'markers_missing', missing: [0] } })
  })

  it('fails cleanly on a blank photo and a tiny image', () => {
    const blank = makeImageData(new Uint8ClampedArray(800 * 800 * 4).fill(200), 800, 800)
    expect(scanImageData(blank)).toMatchObject({ ok: false, error: { code: 'markers_missing', missing: [0, 1, 2, 3] } })
    expect(scanImageData(makeImageData(new Uint8ClampedArray(16), 2, 2))).toMatchObject({ ok: false, error: { code: 'bad_image' } })
  })
})

describe('page code / template lookup', () => {
  it('parses P27 codes', () => {
    expect(parsePageCode('P27:1:W:2027-01-17')).toMatchObject({ layout: 1, type: 'W', key: '2027-01-17' })
    expect(parsePageCode('P27:1:N:N-07')?.key).toBe('N-07')
    expect(parsePageCode('https://example.com')).toBeNull()
    expect(parsePageCode('P27:x:W:k')).toBeNull()
  })
  it('rejects unknown layouts and page types', () => {
    expect(resolveTemplate(parsePageCode('P27:1:W:2027-01-17')!)?.id).toBe('week.v1')
    expect(resolveTemplate(parsePageCode('P27:2:W:2027-01-17')!)?.id).toBe('week.v2')
    expect(resolveTemplate(parsePageCode('P27:2:X:2027-01-17')!)?.id).toBe('matrix.v2')
    expect(resolveTemplate(parsePageCode('P27:2:B:2027-01')!)?.id).toBe('budget.v2')
    expect(resolveTemplate(parsePageCode('P27:2:M:2027-01')!)?.id).toBe('month.v2')
    expect(resolveTemplate(parsePageCode('P27:2:Q:Q1')!)?.id).toBe('quarter.v2')
    expect(resolveTemplate(parsePageCode('P27:2:Y:2027')!)?.id).toBe('year.v2')
    expect(resolveTemplate(parsePageCode('P27:2:R:2027')!)?.id).toBe('review.v2')
    expect(resolveTemplate(parsePageCode('P27:2:N:N-01')!)?.id).toBe('notes.v2')
    expect(resolveTemplate(parsePageCode('P27:3:W:2027-01-17')!)).toBeNull()
    expect(resolveTemplate(parsePageCode('P27:1:M:2027-01')!)).toBeNull()
  })
})

describe('layout v2 (real planner design) on simulated photos', () => {
  const stats: Record<string, { ok: number; n: number }> = {}
  for (const name of ['v2_clean', 'v2_bad', 'v2_warm', 'v2_tilt20', 'v2_flipped', 'v2_may_blank']) {
    it(`${name}: reads the page code and all 102 cells`, async () => {
      const truth = expected(name)
      const res = scanImageData(await load(name))
      expect(res.ok).toBe(true)
      const ok = res as ScanOk
      expect(ok.pageId).toBe(truth.pageId)
      expect(ok.templateId).toBe('week.v2')
      expect(ok.cells).toHaveLength(102)
      for (const c of ok.cells) {
        const s = (stats[c.kind] ??= { ok: 0, n: 0 })
        s.n++; if (c.value === truth.cells[c.id]) s.ok++
      }
      expect(mismatches(ok.cells, truth.cells)).toEqual([])
    })
  }
  it('maps cells to 5 task rows per day and habits', async () => {
    const res = scanImageData(await load('v2_clean')) as ScanOk
    expect(res.cells.filter((c) => c.kind === 'symbol-circle')).toHaveLength(35)
    expect(res.byId['task.6.4.status'].mapsTo).toMatch(/\.days\[6\]\[4\]\.status$/)
    expect(res.byId['habit.3.6'].mapsTo).toMatch(/habits\[3\]\.done\[6\]$/)
    console.info('v2 accuracy per kind', JSON.stringify(stats))
  })
})

describe('probeMarkers (live preview)', () => {
  it('detects all 4 normalized markers on a clean photo and none on a blank photo', async () => {
    const p = probeMarkers(await load('v2_clean'))
    expect(p.ready).toBe(true)
    expect(p.found).toEqual([0, 1, 2, 3])
    expect(p.missing).toEqual([])
    for (const id of [0, 1, 2, 3] as const) {
      const [x, y] = p.markers[id]!
      expect(x).toBeGreaterThan(0)
      expect(x).toBeLessThan(1)
      expect(y).toBeGreaterThan(0)
      expect(y).toBeLessThan(1)
    }

    const blank = makeImageData(new Uint8ClampedArray(640 * 480 * 4).fill(220), 640, 480)
    const bp = probeMarkers(blank)
    expect(bp.ready).toBe(false)
    expect(bp.found).toEqual([])
    expect(bp.missing).toEqual([0, 1, 2, 3])
  })
})
