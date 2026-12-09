"""Make the Canva planner PDF scan-ready (layout v2) and generate docs/print-scan/templates/week.v2.json from its geometry.

    python3 -m venv venv && venv/bin/pip install pymupdf qrcode opencv-python-headless numpy
    venv/bin/python -I docs/print-scan/tools/make_print_pdf.py [--src design/canva/planner-print.pdf] [--out-dir design/print]

The Canva export is FLATTENED: every page is one 1749x2481 px (300 dpi) raster, there is no vector content to edit.
So on the week pages the writing lines / day-box borders are recoloured in the raster (colour-selective, antialias
preserving, restricted to the writing area) and the markers, QR and labels are added as real vector graphics.
Everything else (olive bullets, headings, other pages) is left untouched. Outputs:
  design/print/planner-print-scan.pdf              all pages, same order
  design/print/scan-test-pages.pdf                 2 processed week pages (printer test)
  design/print/planner-print-scan-extra-weeks.pdf  the 5 weeks of the app that have no page in the design
  design/print/week.v2.layout.json                 page->week mapping, marker/QR centres, recolour report
  docs/print-scan/templates/week.v2.json
"""
import argparse, datetime as dt, json, os, sys
import cv2, numpy as np, pymupdf, qrcode

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
ap = argparse.ArgumentParser()
ap.add_argument('--src', default=os.path.join(ROOT, 'design/canva/planner-print.pdf'))
ap.add_argument('--out-dir', default=os.path.join(ROOT, 'design/print'))
ap.add_argument('--template', default=os.path.join(ROOT, 'docs/print-scan/templates/week.v2.json'))
args = ap.parse_args()
os.makedirs(args.out_dir, exist_ok=True)

LAYOUT = 2
DROP = (0xB8, 0xC4, 0xE6)            # Lab L ~ 79 (the spec's #b4c0e2 is L 77.7)
DROP_HEX = '#b8c4e6'
PT = 25.4 / 72
MARKER = 6.0                          # mm incl. border
CLEAR = 1.5                           # mm white clear zone around a marker
INSET = 5.0                           # mm from trim
QR_MM = 14.0                          # symbol only (quiet zone = 4 modules, kept free of print)
SUNDAY_2027 = dt.date(2026, 12, 27)

src = pymupdf.open(args.src)
PW_PT, PH_PT = src[0].rect.width, src[0].rect.height
PW, PH = PW_PT * PT, PH_PT * PT      # 147.903 x 210.078 mm
mm = lambda v: v / PT                # mm -> pt


def page_img(doc, i):
    pm = pymupdf.Pixmap(doc, doc[i].get_images(full=True)[0][0])
    if pm.alpha or pm.colorspace.n != 3: pm = pymupdf.Pixmap(pymupdf.csRGB, pm)
    return np.frombuffer(pm.samples, np.uint8).reshape(pm.h, pm.w, 3)[:2481, :1749].copy()


IH, IW = 2481, 1749
SX, SY = IW / PW, IH / PH             # px per mm
bgc = lambda a: np.median(a.reshape(-1, 3), axis=0)
nonbg = lambda a: (np.abs(a.astype(int) - bgc(a).astype(int)).max(axis=2) > 14).astype(np.uint8)

# ---------------------------------------------------------------- 1. week pages
ref = page_img(src, 10)
refm = nonbg(ref)
refd = cv2.dilate(refm, np.ones((7, 7), np.uint8))
week_pages, masks = [], {}
for i in range(len(src)):
    a = page_img(src, i); m = nonbg(a)
    cov = (m & refd).sum() / max(1, m.sum()); rec = (cv2.dilate(m, np.ones((7, 7), np.uint8)) & refm).sum() / refm.sum()
    if cov > .8 and rec > .8: week_pages.append(i); masks[i] = m
assert len(week_pages) == 48, len(week_pages)


def month_dot(a):
    b = bgc(a).astype(int); f = []
    for k in range(12):
        cx = 154 + 24 + int(round(k * 781 / 11)); p = a[116:133, cx - 8:cx + 9].astype(int)
        f.append(float((np.abs(p - b).max(axis=2) > 8).mean()))
    return int(np.argmax(f)) + 1 if max(f) > .9 and sorted(f)[-2] < .6 else None


# ---------------------------------------------------------------- 2. page -> week mapping (see report)
def iso(d): return d.isoformat()
def week_month(s):  # app rule: month of the Thursday; the first stub week belongs to January
    thu = s + dt.timedelta(days=4)
    return 1 if thu.year < 2027 else 12 if thu.year > 2027 else thu.month
all_weeks = []
s = SUNDAY_2027
while s <= dt.date(2027, 12, 31): all_weeks.append(s); s += dt.timedelta(days=7)
assert len(all_weeks) == 53
mapping, unprinted = {}, []
for m in range(1, 13):
    owned = [w for w in all_weeks if week_month(w) == m]
    pages = week_pages[(m - 1) * 4:(m - 1) * 4 + 4]
    if len(owned) == 5: unprinted.append(owned.pop(0))      # 5-week month: the first week has no page
    for pg, w in zip(pages, owned): mapping[pg] = (iso(w), m)
dot_check = {pg + 1: (month_dot(page_img(src, pg)), mapping[pg][1]) for pg in week_pages}
dot_mismatch = {p: v for p, v in dot_check.items() if v[0] is not None and v[0] != v[1]}

# ---------------------------------------------------------------- 3. geometry of the reference week page (page 11)
a = ref.astype(int); r, g, b = a[..., 0], a[..., 1], a[..., 2]
olive = ((r - b > 40) & (g - b > 40)).astype(np.uint8)
n, lab, st, cen = cv2.connectedComponentsWithStats(olive, connectivity=8)
def comps(wmm, tol=.3, area_min=0):
    out = []
    for s_, c in zip(st[1:], cen[1:]):
        if abs(s_[2] / SX - wmm) < tol and abs(s_[3] / SY - wmm) < tol and s_[4] > area_min: out.append((c[0] / SX, c[1] / SY))
    return out
bullets = sorted([c for c in comps(2.71, .15, 600) if abs(c[0] - 33.7) < .5], key=lambda c: c[1])
habit_dots = sorted([c for c in comps(3.95, .15, 1500) if c[1] > 164 and c[0] > 85], key=lambda c: (round(c[1]), c[0]))
assert len(bullets) == 35, len(bullets)
assert len(habit_dots) == 28, len(habit_dots)
# horizontal writing lines (2 px, blue)
blue = (b - r > 12)
def hlines(x0, x1, y0, y1):
    """y centres (mm) of horizontal blue runs crossing column strip x0..x1 within y0..y1, with their x extent."""
    out = []
    xs = int((x0 + x1) / 2 * SX)
    col = blue[:, xs]
    ys = np.where(col)[0]; ys = ys[(ys > y0 * SY) & (ys < y1 * SY)]
    groups = np.split(ys, np.where(np.diff(ys) > 3)[0] + 1) if len(ys) else []
    for gp in groups:
        yy = int(gp.mean())
        row = blue[yy - 1:yy + 2].any(axis=0)
        xsx = np.where(row)[0]
        # extent of the run containing xs
        lo = xs
        while lo > 0 and row[lo - 1]: lo -= 1
        hi = xs
        while hi < IW - 1 and row[hi + 1]: hi += 1
        out.append((float(np.mean(gp)) / SY, lo / SX, hi / SX))
    return out
task_lines = []
for i, (bx, by) in enumerate(bullets):
    cands = [l for l in hlines(60, 62, by, by + 3) if 0.8 < l[0] - by < 2.6]
    assert cands, ('no line under bullet', i)
    task_lines.append(cands[0])
# right limit of the writing area = the olive double rule (x ~124.2 full days / 68.5 Fri-Sat)
name_lines = []
for k in range(4):
    cy = habit_dots[k * 7][1]
    ls = [l for l in hlines(79, 83, cy - 1.5, cy + 1.5)]
    assert ls, ('habit name line', k)
    name_lines.append(ls[0])

# ---------------------------------------------------------------- 4. markers + QR (collision-checked on the union of all week pages)
union = np.zeros((IH, IW), np.uint8)
for m_ in masks.values(): union |= m_
def clear(x, y, w, h, pad):
    x0, y0 = max(0, int((x - pad) * SX)), max(0, int((y - pad) * SY))
    x1, y1 = min(IW, int((x + w + pad) * SX) + 1), min(IH, int((y + h + pad) * SY) + 1)
    return union[y0:y1, x0:x1].sum() == 0
mk_xy = {0: (INSET, INSET), 1: (PW - INSET - MARKER, INSET), 2: (PW - INSET - MARKER, PH - INSET - MARKER), 3: (INSET, PH - INSET - MARKER)}
markers, shifted = [], {}
for mid in range(4):
    x, y = mk_xy[mid]
    y0 = y
    while not clear(x, y, MARKER, MARKER, CLEAR + .2):
        y += .5 if mid in (0, 1) else -.5       # top markers slide down, bottom markers slide up
        assert abs(y - y0) < 30, ('marker cannot be placed', mid)
    if y != y0: shifted[mid] = (round(y0, 2), round(y, 2))
    markers.append({'id': mid, 'x': round(x, 3), 'y': round(y, 3), 'size': MARKER, 'center': [round(x + 3, 3), round(y + 3, 3)]})

QUIET = QR_MM / 25 * 4                # 4 modules (version 2 = 25 modules)
def qr_rect():
    best = None
    for qy in np.arange(10, 24, .5):   # free band between header and the first day box
        for qx in np.arange(88, 112, .5):
            if clear(qx, qy, QR_MM, QR_MM, QUIET + .2): best = (round(float(qx), 2), round(float(qy), 2)); break
        if best: break
    assert best, 'no free QR slot'
    return best
QX, QY = qr_rect()
LABEL_X = QX + QR_MM + QUIET + .5

# ---------------------------------------------------------------- 5. recolour
AREA = lambda: None
def region_mask():
    m = np.zeros((IH, IW), bool)
    def rect(x0, y0, x1, y1): m[int(y0 * SY):int(y1 * SY), int(x0 * SX):int(x1 * SX)] = True
    rect(12.5, 28.8, 134.5, 149.9)               # Sun..Thu boxes
    rect(12.5, 149.9, 74.5, 197.6)               # Fri / Sat boxes
    for (ly, x0, x1) in name_lines: rect(x0 - .6, ly - .6, x1 + .6, ly + .6)   # habit name lines
    return m
REG = region_mask()
LINE_L = 121.0                                    # luma of the darkest line pixels
def recolor(img):
    a = img.astype(np.float32); bgp = bgc(img).astype(np.float32)
    ri, gi, bi = a[..., 0], a[..., 1], a[..., 2]
    isblue = (bi - ri > 10) & REG
    L = .299 * ri + .587 * gi + .114 * bi
    bgL = .299 * bgp[0] + .587 * bgp[1] + .114 * bgp[2]
    alpha = np.clip((bgL - L) / (bgL - LINE_L), 0, 1)[..., None]
    new = bgp * (1 - alpha) + np.array(DROP, np.float32) * alpha
    out = np.where(isblue[..., None], new, a)
    return np.clip(out + .5, 0, 255).astype(np.uint8), int(isblue.sum())


# ---------------------------------------------------------------- 6. PDF building
aruco = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
def draw_marker(page, m):
    x, y = m['x'], m['y']
    page.draw_rect(pymupdf.Rect(mm(x - CLEAR), mm(y - CLEAR), mm(x + MARKER + CLEAR), mm(y + MARKER + CLEAR)), color=None, fill=(1, 1, 1))
    bm = aruco.generateImageMarker(m['id'], 6)    # 6x6 cells incl. border; 0 = black
    c = MARKER / 6
    sh = page.new_shape()
    for j in range(6):
        i = 0
        while i < 6:
            if bm[j, i] < 128:
                k = i
                while k + 1 < 6 and bm[j, k + 1] < 128: k += 1
                sh.draw_rect(pymupdf.Rect(mm(x + i * c - .02), mm(y + j * c - .02), mm(x + (k + 1) * c + .02), mm(y + (j + 1) * c + .02)))
                i = k + 1
            else: i += 1
    sh.finish(color=None, fill=(0, 0, 0), width=0); sh.commit()

def draw_qr(page, payload):
    q = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=0, box_size=1)
    q.add_data(payload); q.make(fit=True)
    mat = q.get_matrix(); N = len(mat); c = QR_MM / N
    pad = 4 * c
    page.draw_rect(pymupdf.Rect(mm(QX - pad), mm(QY - pad), mm(QX + QR_MM + pad), mm(QY + QR_MM + pad)), color=None, fill=(1, 1, 1))
    sh = page.new_shape()
    for j in range(N):
        i = 0
        while i < N:
            if mat[j][i]:
                k = i
                while k + 1 < N and mat[j][k + 1]: k += 1
                sh.draw_rect(pymupdf.Rect(mm(QX + i * c - .02), mm(QY + j * c - .02), mm(QX + (k + 1) * c + .02), mm(QY + (j + 1) * c + .02)))
                i = k + 1
            else: i += 1
    sh.finish(color=None, fill=(0, 0, 0), width=0); sh.commit()
    return N

def range_label(sun):
    e = sun + dt.timedelta(days=6)
    f = lambda d: f"{d.strftime('%b')} {d.day}"
    return f"{f(sun)} - {f(e)}"

def process(doc, pno, sunday):
    page = doc[pno]
    xref = page.get_images(full=True)[0][0]
    img = pymupdf.Pixmap(doc, xref)
    if img.alpha or img.colorspace.n != 3: img = pymupdf.Pixmap(pymupdf.csRGB, img)
    arr = np.frombuffer(img.samples, np.uint8).reshape(img.h, img.w, 3)
    new, npx = recolor(arr[:IH, :IW].copy())
    full = arr.copy(); full[:IH, :IW] = new
    page.replace_image(xref, pixmap=pymupdf.Pixmap(pymupdf.csRGB, img.w, img.h, full.tobytes(), False))
    for m in markers: draw_marker(page, m)
    payload = f'P27:{LAYOUT}:W:{iso(sunday)}'
    n_mod = draw_qr(page, payload)
    gray = (.45, .45, .45)
    page.insert_text((mm(LABEL_X), mm(QY + 9.0)), payload, fontsize=5, fontname='helv', color=gray)
    page.insert_text((mm(LABEL_X), mm(QY + 13.0)), range_label(sunday), fontsize=6.5, fontname='helv', color=gray)
    return npx, n_mod

out = pymupdf.open(args.src)
npx_total = 0
for pg, (w, m) in mapping.items():
    npx, n_mod = process(out, pg, dt.date.fromisoformat(w)); npx_total += npx
out_pdf = os.path.join(args.out_dir, 'planner-print-scan.pdf')
out.save(out_pdf, garbage=3, deflate=True)

# test pages: the 2027-01-17 week + 2027-04-18
def extract(doc, pages, path):
    t = pymupdf.open()
    for p in pages: t.insert_pdf(doc, from_page=p, to_page=p)
    t.save(path, garbage=3, deflate=True)
by_week = {w: pg for pg, (w, m) in mapping.items()}
extract(pymupdf.open(out_pdf), [by_week['2027-01-17'], by_week['2027-04-18']], os.path.join(args.out_dir, 'scan-test-pages.pdf'))

# extra weeks: clone the first week page of that month for the 5 weeks without a page
ex = pymupdf.open(); exsrc = pymupdf.open(args.src)
for w in unprinted:
    m = week_month(w); first = week_pages[(m - 1) * 4]
    ex.insert_pdf(exsrc, from_page=first, to_page=first)
    process(ex, len(ex) - 1, w)
ex.save(os.path.join(args.out_dir, 'planner-print-scan-extra-weeks.pdf'), garbage=3, deflate=True)

# ---------------------------------------------------------------- 7. template (v1 schema)
KEY = '2027-01-17'                                 # sample key: the engine takes the week from the QR, the date inside maps_to is ignored
rd = lambda v, d=2: round(float(v), d)
fields = []
for i, (bx, by) in enumerate(bullets):
    d, k = divmod(i, 5)
    ly, lx0, lx1 = task_lines[i]
    right = 68.0 if d >= 5 else 123.6               # stop before the olive double rule
    x0 = 37.0
    fields.append({'id': f'task.{d}.{k}', 'kind': 'text-line', 'x': x0, 'y': rd(ly - 3.9), 'w': rd(right - x0), 'h': 3.5,
                   'maps_to': f'weeks[{KEY}].days[{d}][{k}].text'})
    fields.append({'id': f'task.{d}.{k}.status', 'kind': 'symbol-circle', 'cx': rd(bx), 'cy': rd(by), 'r': 2.9, 'min_ratio': 0.05,
                   'symbols': ['ok', 'delay', 'stuck', 'cancel'], 'maps_to': f'weeks[{KEY}].days[{d}][{k}].status'})
for h in range(4):
    ly, lx0, lx1 = name_lines[h]
    fields.append({'id': f'habit.{h}.name', 'kind': 'text-line', 'x': rd(lx0 + .3), 'y': rd(ly - 3.9), 'w': rd(lx1 - lx0 - .6), 'h': 3.5,
                   'maps_to': f'weeks[{KEY}].habits[{h}].name'})
    for dd in range(7):
        cx, cy = habit_dots[h * 7 + dd]
        fields.append({'id': f'habit.{h}.{dd}', 'kind': 'dot', 'cx': rd(cx), 'cy': rd(cy), 'r': 2.0,
                       'maps_to': f'weeks[{KEY}].habits[{h}].done[{dd}]'})
tpl = {
    'schema': 'p27-scan-template/1', 'product': 'P27', 'layout_version': LAYOUT, 'page_type': 'week',
    'page_size_mm': [rd(PW, 3), rd(PH, 3)], 'units': 'mm', 'origin': 'page top-left', 'dropout_color': DROP_HEX,
    'markers': {'dictionary': 'DICT_4X4_50', 'items': markers},
    'qr': {'x': QX, 'y': QY, 'size': QR_MM, 'payload': f'P27:{LAYOUT}:W:{KEY}', 'ecc': 'M', 'modules': 25},
    'fields': fields,
    'thresholds': {'dot_filled_min_ratio': 0.18, 'box_filled_min_ratio': 0.22, 'ink_gray_max': 140},
}
json.dump(tpl, open(args.template, 'w'), indent=1, ensure_ascii=False)
json.dump({
    'page_size_mm': [PW, PH], 'week_pages_1based': {str(pg + 1): {'week': w, 'month': m} for pg, (w, m) in mapping.items()},
    'unprinted_weeks': [iso(w) for w in unprinted], 'month_dot_mismatch': dot_mismatch,
    'markers': markers, 'marker_shifted_from_default': shifted, 'qr': {'x': QX, 'y': QY, 'size_mm': QR_MM, 'quiet_mm': round(QUIET, 2)},
    'recolored_pixels_total': npx_total, 'drop_color': DROP_HEX,
}, open(os.path.join(args.out_dir, 'week.v2.layout.json'), 'w'), indent=1)
kinds = {}
for f in fields: kinds[f['kind']] = kinds.get(f['kind'], 0) + 1
print('weeks pages', len(week_pages), 'mapping first/last', min(mapping.values()), max(mapping.values()))
print('unprinted', [iso(w) for w in unprinted], 'dot mismatch', dot_mismatch)
print('markers', [(m['id'], m['center']) for m in markers], 'shifted', shifted)
print('qr', QX, QY, 'label x', LABEL_X, 'cells', kinds)
