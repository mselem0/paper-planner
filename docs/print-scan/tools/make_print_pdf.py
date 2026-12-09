"""Make the Canva planner PDF scan-ready (layout v2) and generate v2 templates for all writable page types.

    uv run --with pymupdf --with qrcode --with opencv-python-headless --with numpy \
      python3 docs/print-scan/tools/make_print_pdf.py

Fixes & improvements over initial v2:
- Classifies all 159 Canva pages into 9 types (cover + 8 writable/scannable types).
- Merges the 5 missing weeks (2026-12-27, 2027-03-28, 2027-06-27, 2027-08-29, 2027-11-28) as
  [Matrix, Week] pairs directly into planner-print-scan.pdf (169 pages total, preserving odd/even parity).
- Enforces binding-safe margins on the spine side (10.5 mm on week pages to clear OK legend, 12.0 mm on all
  other pages; 12.0 mm on both sides for free notes so odd & even share one template).
- Lightens dark task bullets / habit dots (e.g. May orange L~162 -> L>=202) so empty circles never trigger false
  positives against ink_gray_max=140.
- Uses the actual page background color for marker/QR clear zones (no stark white patches on cream paper).
- Draws ArUco markers and QR codes in pure DeviceCMYK K100 (0, 0, 0, 1) and supports optional --bleed.
- Generates templates for all 8 scannable types: week, matrix, budget, month, quarter, year, review, notes.
"""
import argparse, datetime as dt, json, os
import cv2, numpy as np, pymupdf, qrcode

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
ap = argparse.ArgumentParser()
ap.add_argument('--src', default=os.path.join(ROOT, 'design/canva/planner-print.pdf'))
ap.add_argument('--out-dir', default=os.path.join(ROOT, 'design/print'))
ap.add_argument('--tpl-dir', default=os.path.join(ROOT, 'docs/print-scan/templates'))
ap.add_argument('--bleed', type=float, default=0.0, help='Optional bleed margin in mm on all 4 sides (e.g. 3.0)')
args = ap.parse_args()
os.makedirs(args.out_dir, exist_ok=True)
os.makedirs(args.tpl_dir, exist_ok=True)

LAYOUT = 2
DROP = (0xB8, 0xC4, 0xE6)
DROP_HEX = '#b8c4e6'
PT = 25.4 / 72
MARKER = 6.0
CLEAR = 1.4
BIND_INSET = 12.0
WEEK_BIND_INSET = 10.5  # clears spiral punch holes (3.5..7.5 mm) & OK icon (17.3 mm)
OUTER_INSET = 5.0
SUNDAY_2027 = dt.date(2026, 12, 27)
IW, IH = 1749, 2481

src = pymupdf.open(args.src)
PW_PT, PH_PT = src[0].rect.width, src[0].rect.height
PW, PH = PW_PT * PT, PH_PT * PT  # 147.902 x 210.079 mm
SX, SY = IW / PW, IH / PH
mm = lambda v: v / PT
rd = lambda v, d=2: round(float(v), d)


def page_img(doc, i):
    pm = pymupdf.Pixmap(doc, doc[i].get_images(full=True)[0][0])
    if pm.alpha or pm.colorspace.n != 3:
        pm = pymupdf.Pixmap(pymupdf.csRGB, pm)
    return np.frombuffer(pm.samples, np.uint8).reshape(pm.h, pm.w, 3)[:IH, :IW].copy()


bgc = lambda a: np.median(a.reshape(-1, 3), axis=0)
nonbg = lambda a: (np.abs(a.astype(int) - bgc(a).astype(int)).max(axis=2) > 14).astype(np.uint8)


# ---------------------------------------------------------------- 1. Classify all 159 source pages
def sig(img):
    sm = cv2.resize(img, (80, 112), interpolation=cv2.INTER_AREA)
    bg = np.median(sm.reshape(-1, 3), axis=0).astype(int)
    m = (np.abs(sm.astype(int) - bg).max(axis=2) > 6).astype(np.uint8)
    return cv2.dilate(m, np.ones((3, 3), np.uint8))


EXEMPLAR_IDX = {
    'cover': 0, 'notes': 1, 'year': 3, 'quarter': 5,
    'month': 7, 'budget': 8, 'matrix': 9, 'week': 10, 'review': 157,
}
esigs = {k: sig(page_img(src, idx)) for k, idx in EXEMPLAR_IDX.items()}
page_types = []
for i in range(len(src)):
    s = sig(page_img(src, i))
    best_k = max(esigs, key=lambda k: (s & esigs[k]).sum() / max(1, (s | esigs[k]).sum()))
    page_types.append(best_k)

by_type = {}
for i, t in enumerate(page_types):
    by_type.setdefault(t, []).append(i)

assert len(by_type['cover']) == 1
assert len(by_type['week']) == 48
assert len(by_type['matrix']) == 48
assert len(by_type['budget']) == 12
assert len(by_type['month']) == 12
assert len(by_type['quarter']) == 4
assert len(by_type['year']) == 1
assert len(by_type['review']) == 1
assert len(by_type['notes']) == 32
assert sum(len(v) for v in by_type.values()) == 159


# ---------------------------------------------------------------- 2. Build merged 169-page document (insert 5 missing weeks)
def iso(d):
    return d.isoformat()


def week_month(s):
    thu = s + dt.timedelta(days=4)
    return 1 if thu.year < 2027 else 12 if thu.year > 2027 else thu.month


all_weeks = []
s = SUNDAY_2027
while s <= dt.date(2027, 12, 31):
    all_weeks.append(s)
    s += dt.timedelta(days=7)
assert len(all_weeks) == 53

# Map each 5-week month's extra week -> insert [matrix, week] clone right before that month's first week
month_first_week_src = {m: by_type['week'][(m - 1) * 4] for m in range(1, 13)}
insert_before = {}
for m in range(1, 13):
    owned = [w for w in all_weeks if week_month(w) == m]
    if len(owned) == 5:
        first_w_pg = month_first_week_src[m]
        first_m_pg = first_w_pg - 1
        assert page_types[first_m_pg] == 'matrix'
        insert_before[first_m_pg] = (first_m_pg, first_w_pg)

doc = pymupdf.open()
merged_types = []
for i in range(len(src)):
    if i in insert_before:
        m_pg, w_pg = insert_before[i]
        doc.insert_pdf(src, from_page=m_pg, to_page=m_pg)
        doc.insert_pdf(src, from_page=w_pg, to_page=w_pg)
        merged_types.extend(['matrix', 'week'])
    doc.insert_pdf(src, from_page=i, to_page=i)
    merged_types.append(page_types[i])

assert len(doc) == 169
assert merged_types.count('week') == 53
assert merged_types.count('matrix') == 53

# Assign keys to all 168 writable pages
merged_by_type = {}
for i, t in enumerate(merged_types):
    merged_by_type.setdefault(t, []).append(i)

page_keys = {}
for pg, w in zip(merged_by_type['week'], all_weeks):
    page_keys[pg] = ('W', iso(w))
for pg, w in zip(merged_by_type['matrix'], all_weeks):
    page_keys[pg] = ('X', iso(w))
for m, pg in enumerate(merged_by_type['budget'], 1):
    page_keys[pg] = ('B', f'2027-{m:02d}')
for m, pg in enumerate(merged_by_type['month'], 1):
    page_keys[pg] = ('M', f'2027-{m:02d}')
for q, pg in enumerate(merged_by_type['quarter'], 1):
    page_keys[pg] = ('Q', f'Q{q}')
page_keys[merged_by_type['year'][0]] = ('Y', '2027')
page_keys[merged_by_type['review'][0]] = ('R', '2027')
for n, pg in enumerate(merged_by_type['notes'], 1):
    page_keys[pg] = ('N', f'N-{n:02d}')

# Verify odd/even parity (1-based page number: odd = spine left, even = spine right)
for pg in merged_by_type['week']:
    assert (pg + 1) % 2 == 1, f'week page {pg+1} is not odd'
for pg in merged_by_type['matrix']:
    assert (pg + 1) % 2 == 0, f'matrix page {pg+1} is not even'


# ---------------------------------------------------------------- 3. Week page geometry (for week.v2.json)
ref = page_img(doc, merged_by_type['week'][0])
a = ref.astype(int)
r, g, b = a[..., 0], a[..., 1], a[..., 2]
olive = ((r - b > 40) & (g - b > 40)).astype(np.uint8)
_, _, st, cen = cv2.connectedComponentsWithStats(olive, connectivity=8)


def comps(wmm, tol=.3, area_min=0):
    out = []
    for s_, c in zip(st[1:], cen[1:]):
        if abs(s_[2] / SX - wmm) < tol and abs(s_[3] / SY - wmm) < tol and s_[4] > area_min:
            out.append((c[0] / SX, c[1] / SY))
    return out


bullets = sorted([c for c in comps(2.71, .15, 600) if abs(c[0] - 33.7) < .5], key=lambda c: c[1])
habit_dots = sorted([c for c in comps(3.95, .15, 1500) if c[1] > 164 and c[0] > 85], key=lambda c: (round(c[1]), c[0]))
assert len(bullets) == 35, len(bullets)
assert len(habit_dots) == 28, len(habit_dots)

blue = (b - r > 12)


def hlines(x0, x1, y0, y1):
    out = []
    xs = int((x0 + x1) / 2 * SX)
    ys = np.where(blue[:, xs])[0]
    ys = ys[(ys > y0 * SY) & (ys < y1 * SY)]
    groups = np.split(ys, np.where(np.diff(ys) > 3)[0] + 1) if len(ys) else []
    for gp in groups:
        yy = int(gp.mean())
        row = blue[yy - 1:yy + 2].any(axis=0)
        lo = xs
        while lo > 0 and row[lo - 1]:
            lo -= 1
        hi = xs
        while hi < IW - 1 and row[hi + 1]:
            hi += 1
        out.append((float(np.mean(gp)) / SY, lo / SX, hi / SX))
    return out


task_lines = []
for i, (bx, by) in enumerate(bullets):
    cands = [l for l in hlines(60, 62, by, by + 3) if 0.8 < l[0] - by < 2.6]
    assert cands, ('no line under bullet', i)
    task_lines.append(cands[0])

name_lines = []
for k in range(4):
    cy = habit_dots[k * 7][1]
    ls = [l for l in hlines(79, 83, cy - 1.5, cy + 1.5)]
    assert ls, ('habit name line', k)
    name_lines.append(ls[0])


# ---------------------------------------------------------------- 4. Marker & QR specs per page type
def mk_list(x0, x1, y_top, y_bot):
    coords = [(x0, y_top), (x1, y_top), (x1, y_bot), (x0, y_bot)]
    return [{'id': i, 'x': rd(x, 3), 'y': rd(y, 3), 'size': MARKER, 'center': [rd(x + 3, 3), rd(y + 3, 3)]}
            for i, (x, y) in enumerate(coords)]


# Odd spine left, even spine right; notes uses 12mm on both sides so one template covers all 32 pages
X_ODD_L, X_ODD_R = BIND_INSET, PW - OUTER_INSET - MARKER
X_EVEN_L, X_EVEN_R = OUTER_INSET, PW - BIND_INSET - MARKER
X_SYM_L, X_SYM_R = BIND_INSET, PW - BIND_INSET - MARKER

PAGE_SPECS = {
    'week': {
        'markers': mk_list(WEEK_BIND_INSET, X_ODD_R, 16.0, 199.1),
        'qr': {'x': 88.0, 'y': 10.0, 'size': 14.0, 'label_pos': 'right'},
        'recolor': 'week',
    },
    'matrix': {
        'markers': mk_list(X_EVEN_L, X_EVEN_R, 16.0, 202.0),
        'qr': {'x': 86.0, 'y': 7.0, 'size': 13.0, 'label_pos': 'right'},
        'recolor': 'lines_only',
    },
    'budget': {
        'markers': mk_list(X_ODD_L, X_ODD_R, 16.0, 202.0),
        'qr': {'x': 88.0, 'y': 9.0, 'size': 13.0, 'label_pos': 'right'},
        'recolor': 'lines_only',
    },
    'month': {
        'markers': mk_list(X_EVEN_L, X_EVEN_R, 6.0, 198.0),
        'qr': {'x': 15.0, 'y': 194.5, 'size': 11.5, 'label_pos': 'right'},
        'recolor': 'none',
    },
    'quarter': {
        'markers': mk_list(X_EVEN_L, X_EVEN_R, 16.0, 199.0),
        'qr': {'x': 88.0, 'y': 6.0, 'size': 13.0, 'label_pos': 'right'},
        'recolor': 'lines_only',
    },
    'year': {
        'markers': mk_list(X_EVEN_L, X_EVEN_R, 6.0, 198.0),
        'qr': {'x': 100.0, 'y': 9.0, 'size': 13.0, 'label_pos': 'right'},
        'recolor': 'none',
    },
    'review': {
        'markers': mk_list(X_EVEN_L, X_EVEN_R, 5.0, 199.0),
        'qr': {'x': 108.0, 'y': 5.0, 'size': 13.0, 'label_pos': 'right'},
        'recolor': 'lines_only',
    },
    'notes': {
        'markers': mk_list(X_SYM_L, X_SYM_R, 15.0, 202.0),
        'qr': {'x': 88.0, 'y': 4.5, 'size': 12.0, 'label_pos': 'right'},
        'recolor': 'lines_only',
    },
}


# ---------------------------------------------------------------- 5. Recoloring (writing lines + May dark circles)
def week_masks():
    reg = np.zeros((IH, IW), bool)
    def rect(x0, y0, x1, y1):
        reg[int(y0 * SY):int(y1 * SY), int(x0 * SX):int(x1 * SX)] = True
    rect(12.5, 28.8, 134.5, 149.9)
    rect(12.5, 149.9, 74.5, 197.6)
    for ly, x0, x1 in name_lines:
        reg[int((ly - .6) * SY):int((ly + .6) * SY), int((x0 - .6) * SX):int((x1 + .6) * SX)] = True

    circ = np.zeros((IH, IW), bool)
    for bx, by in bullets:
        x0, y0, x1, y1 = int((bx - 2.2) * SX), int((by - 2.2) * SY), int((bx + 2.2) * SX), int((by + 2.2) * SY)
        circ[y0:y1, x0:x1] = True
    for cx, cy in habit_dots:
        x0, y0, x1, y1 = int((cx - 2.6) * SX), int((cy - 2.6) * SY), int((cx + 2.6) * SX), int((cy + 2.6) * SY)
        circ[y0:y1, x0:x1] = True
    return reg, circ


WEEK_REG, WEEK_CIRC = week_masks()
LINE_L = 121.0
CIRCLE_MIN_L = 202.0


def recolor_image(img, mode):
    if mode == 'none':
        return img, 0, None
    a = img.astype(np.float32)
    bgp = bgc(img).astype(np.float32)
    ri, gi, bi = a[..., 0], a[..., 1], a[..., 2]
    L = .299 * ri + .587 * gi + .114 * bi
    bgL = float(.299 * bgp[0] + .587 * bgp[1] + .114 * bgp[2])

    if mode == 'week':
        isblue = (bi - ri > 10) & WEEK_REG
    else:
        # Restrict to inner writing area (avoid top '2027' header)
        wmask = np.zeros((IH, IW), bool)
        wmask[int(24 * SY):int(202 * SY), int(10 * SX):int(138 * SX)] = True
        isblue = (bi - ri > 14) & wmask

    alpha = np.clip((bgL - L) / max(1.0, bgL - LINE_L), 0, 1)[..., None]
    new_blue = bgp * (1 - alpha) + np.array(DROP, np.float32) * alpha
    out = np.where(isblue[..., None], new_blue, a)

    min_circ_l = None
    if mode == 'week':
        # Lighten any circle pixel whose luma is below CIRCLE_MIN_L (fixes May dark orange bullets)
        cur_L = .299 * out[..., 0] + .587 * out[..., 1] + .114 * out[..., 2]
        dark_c = WEEK_CIRC & (cur_L < CIRCLE_MIN_L) & (np.abs(out - bgp).max(axis=2) > 10)
        if dark_c.any():
            # Blend each pixel toward bgp so its luma reaches CIRCLE_MIN_L
            denom = np.maximum(1.0, bgL - cur_L)
            t = np.clip((CIRCLE_MIN_L - cur_L) / denom, 0, 1)[..., None]
            lightened = out * (1 - t) + bgp * t
            out = np.where(dark_c[..., None], lightened, out)
        # Measure resulting median luma inside bullet/dot centers
        c_vals = []
        for cx, cy in bullets + habit_dots:
            px, py = int(cx * SX), int(cy * SY)
            patch = out[py - 3:py + 4, px - 3:px + 4]
            c_vals.append(float((.299 * patch[..., 0] + .587 * patch[..., 1] + .114 * patch[..., 2]).mean()))
        min_circ_l = round(min(c_vals), 1)

    return np.clip(out + .5, 0, 255).astype(np.uint8), int(isblue.sum()), min_circ_l


# ---------------------------------------------------------------- 6. PDF vector drawing (CMYK K100 + background-matched clear zone)
aruco = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
K100 = (0.0, 0.0, 0.0, 1.0)  # pure DeviceCMYK black


def rgb_to_cmyk(rgb):
    r, g, b = [v / 255.0 for v in rgb]
    k = 1.0 - max(r, g, b)
    if k >= 0.9999:
        return (0.0, 0.0, 0.0, 1.0)
    c = (1.0 - r - k) / (1.0 - k)
    m = (1.0 - g - k) / (1.0 - k)
    y = (1.0 - b - k) / (1.0 - k)
    return (round(c, 4), round(m, 4), round(y, 4), round(k, 4))


def draw_marker(page, m, bg_cmyk, ox=0.0, oy=0.0):
    x, y = m['x'] + ox, m['y'] + oy
    page.draw_rect(
        pymupdf.Rect(mm(x - CLEAR), mm(y - CLEAR), mm(x + MARKER + CLEAR), mm(y + MARKER + CLEAR)),
        color=None, fill=bg_cmyk,
    )
    bm = aruco.generateImageMarker(m['id'], 6)
    c = MARKER / 6
    sh = page.new_shape()
    for j in range(6):
        i = 0
        while i < 6:
            if bm[j, i] < 128:
                k = i
                while k + 1 < 6 and bm[j, k + 1] < 128:
                    k += 1
                sh.draw_rect(pymupdf.Rect(mm(x + i * c - .02), mm(y + j * c - .02),
                                          mm(x + (k + 1) * c + .02), mm(y + (j + 1) * c + .02)))
                i = k + 1
            else:
                i += 1
    sh.finish(color=None, fill=K100, width=0)
    sh.commit()


def draw_qr(page, qr_spec, payload, bg_cmyk, ox=0.0, oy=0.0):
    qx, qy, qsz = qr_spec['x'] + ox, qr_spec['y'] + oy, qr_spec['size']
    q = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=0, box_size=1)
    q.add_data(payload)
    q.make(fit=True)
    mat = q.get_matrix()
    N = len(mat)
    c = qsz / N
    pad = 4 * c
    page.draw_rect(
        pymupdf.Rect(mm(qx - pad), mm(qy - pad), mm(qx + qsz + pad), mm(qy + qsz + pad)),
        color=None, fill=bg_cmyk,
    )
    sh = page.new_shape()
    for j in range(N):
        i = 0
        while i < N:
            if mat[j][i]:
                k = i
                while k + 1 < N and mat[j][k + 1]:
                    k += 1
                sh.draw_rect(pymupdf.Rect(mm(qx + i * c - .02), mm(qy + j * c - .02),
                                          mm(qx + (k + 1) * c + .02), mm(qy + (j + 1) * c + .02)))
                i = k + 1
            else:
                i += 1
    sh.finish(color=None, fill=K100, width=0)
    sh.commit()
    return N, pad


def range_label(sun):
    e = sun + dt.timedelta(days=6)
    f = lambda d: f"{d.strftime('%b')} {d.day}"
    return f"{f(sun)} - {f(e)}"


# Optional bleed expansion
bleed = args.bleed
if bleed > 0:
    bdoc = pymupdf.open()
    bpt = mm(bleed)
    for i in range(len(doc)):
        np_page = bdoc.new_page(width=PW_PT + 2 * bpt, height=PH_PT + 2 * bpt)
        np_page.show_pdf_page(pymupdf.Rect(bpt, bpt, bpt + PW_PT, bpt + PH_PT), doc, i)
    doc = bdoc

npx_total = 0
week_circle_lumas = {}
qr_modules = {}

for pg in range(len(doc)):
    ptype = merged_types[pg]
    if ptype == 'cover':
        continue
    spec = PAGE_SPECS[ptype]
    code_type, key = page_keys[pg]
    page = doc[pg]
    xref = page.get_images(full=True)[0][0]
    img = pymupdf.Pixmap(doc, xref)
    if img.alpha or img.colorspace.n != 3:
        img = pymupdf.Pixmap(pymupdf.csRGB, img)
    arr = np.frombuffer(img.samples, np.uint8).reshape(img.h, img.w, 3)

    new_arr, npx, min_c_l = recolor_image(arr[:IH, :IW].copy(), spec['recolor'])
    npx_total += npx
    if min_c_l is not None:
        week_circle_lumas[pg + 1] = {'week': key, 'min_circle_luma': min_c_l}

    if spec['recolor'] != 'none':
        full = arr.copy()
        full[:IH, :IW] = new_arr
        page.replace_image(xref, pixmap=pymupdf.Pixmap(pymupdf.csRGB, img.w, img.h, full.tobytes(), False))

    # For full-bleed colored pages (month, year), use soft cream clear zone; otherwise match page paper bg
    if ptype in ('month', 'year'):
        bg_cmyk = rgb_to_cmyk((254, 253, 248))
    else:
        bg_cmyk = rgb_to_cmyk(bgc(arr[:IH, :IW]))

    for m in spec['markers']:
        draw_marker(page, m, bg_cmyk, ox=bleed, oy=bleed)

    payload = f'P27:{LAYOUT}:{code_type}:{key}'
    n_mod, pad = draw_qr(page, spec['qr'], payload, bg_cmyk, ox=bleed, oy=bleed)
    qr_modules[ptype] = n_mod

    # Small human-readable code next to QR (on cream-bg pages; on month/year put inside quiet-zone pill or skip overlap)
    if ptype not in ('month', 'year'):
        qx, qy, qsz = spec['qr']['x'] + bleed, spec['qr']['y'] + bleed, spec['qr']['size']
        lx = qx + qsz + pad + 0.5
        gray_cmyk = (0.0, 0.0, 0.0, 0.55)
        if lx + 20 < PW + bleed:
            page.insert_text((mm(lx), mm(qy + qsz * 0.62)), payload, fontsize=4.8, fontname='helv', color=gray_cmyk)
            if ptype == 'week':
                sun = dt.date.fromisoformat(key)
                page.insert_text((mm(lx), mm(qy + qsz * 0.90)), range_label(sun), fontsize=6.2, fontname='helv', color=gray_cmyk)

out_pdf = os.path.join(args.out_dir, 'planner-print-scan.pdf')
doc.save(out_pdf, garbage=3, deflate=True)


# ---------------------------------------------------------------- 7. Test pages PDF (Jan, May [darkest], Matrix, Budget)
def extract(src_doc, pages, path):
    t = pymupdf.open()
    for p in pages:
        t.insert_pdf(src_doc, from_page=p, to_page=p)
    t.save(path, garbage=3, deflate=True)


by_week = {page_keys[pg][1]: pg for pg in merged_by_type['week']}
by_month_b = {page_keys[pg][1]: pg for pg in merged_by_type['budget']}
test_pages = [by_week['2027-01-17'], by_week['2027-05-09'], by_week['2027-01-17'] - 1, by_month_b['2027-01']]
extract(pymupdf.open(out_pdf), test_pages, os.path.join(args.out_dir, 'scan-test-pages.pdf'))


# ---------------------------------------------------------------- 8. Generate templates for all 8 scannable types
def base_tpl(ptype, code_type, sample_key, fields):
    spec = PAGE_SPECS[ptype]
    q = spec['qr']
    return {
        'schema': 'p27-scan-template/1',
        'product': 'P27',
        'layout_version': LAYOUT,
        'page_type': ptype,
        'page_size_mm': [rd(PW, 3), rd(PH, 3)],
        'units': 'mm',
        'origin': 'page top-left',
        'dropout_color': DROP_HEX,
        'markers': {'dictionary': 'DICT_4X4_50', 'items': spec['markers']},
        'qr': {
            'x': q['x'], 'y': q['y'], 'size': q['size'],
            'payload': f'P27:{LAYOUT}:{code_type}:{sample_key}',
            'ecc': 'M', 'modules': qr_modules[ptype],
        },
        'fields': fields,
        'thresholds': {'dot_filled_min_ratio': 0.18, 'box_filled_min_ratio': 0.22, 'ink_gray_max': 140},
    }


KEY = '2027-01-17'
week_fields = []
for i, (bx, by) in enumerate(bullets):
    d, k = divmod(i, 5)
    ly, lx0, lx1 = task_lines[i]
    right = 68.0 if d >= 5 else 123.6
    x0 = 37.0
    week_fields.append({'id': f'task.{d}.{k}', 'kind': 'text-line', 'x': x0, 'y': rd(ly - 3.9), 'w': rd(right - x0), 'h': 3.5,
                        'maps_to': f'weeks[{KEY}].days[{d}][{k}].text'})
    week_fields.append({'id': f'task.{d}.{k}.status', 'kind': 'symbol-circle', 'cx': rd(bx), 'cy': rd(by), 'r': 2.9, 'min_ratio': 0.05,
                        'symbols': ['ok', 'delay', 'stuck', 'cancel'], 'maps_to': f'weeks[{KEY}].days[{d}][{k}].status'})
for h in range(4):
    ly, lx0, lx1 = name_lines[h]
    week_fields.append({'id': f'habit.{h}.name', 'kind': 'text-line', 'x': rd(lx0 + .3), 'y': rd(ly - 3.9), 'w': rd(lx1 - lx0 - .6), 'h': 3.5,
                        'maps_to': f'weeks[{KEY}].habits[{h}].name'})
    for dd in range(7):
        cx, cy = habit_dots[h * 7 + dd]
        week_fields.append({'id': f'habit.{h}.{dd}', 'kind': 'dot', 'cx': rd(cx), 'cy': rd(cy), 'r': 2.0,
                            'maps_to': f'weeks[{KEY}].habits[{h}].done[{dd}]'})

TYPE_SAMPLES = [
    ('week', 'W', '2027-01-17', week_fields),
    ('matrix', 'X', '2027-01-17', []),
    ('budget', 'B', '2027-01', []),
    ('month', 'M', '2027-01', []),
    ('quarter', 'Q', 'Q1', []),
    ('year', 'Y', '2027', []),
    ('review', 'R', '2027', []),
    ('notes', 'N', 'N-01', []),
]
for ptype, ctype, skey, flds in TYPE_SAMPLES:
    json.dump(base_tpl(ptype, ctype, skey, flds), open(os.path.join(args.tpl_dir, f'{ptype}.v2.json'), 'w'),
              indent=1, ensure_ascii=False)

json.dump({
    'page_size_mm': [PW, PH],
    'total_pages': len(doc),
    'scannable_pages': len(page_keys),
    'bleed_mm': bleed,
    'unprinted_weeks': [],
    'merged_extra_weeks': [iso(all_weeks[i]) for i, pg in enumerate(merged_by_type['week'])
                           if iso(all_weeks[i]) in ('2026-12-27', '2027-03-28', '2027-06-27', '2027-08-29', '2027-11-28')],
    'counts_by_type': {k: len(v) for k, v in merged_by_type.items()},
    'week_pages_1based': {str(pg + 1): {'week': page_keys[pg][1]} for pg in merged_by_type['week']},
    'week_circle_min_luma_after': week_circle_lumas,
    'recolored_pixels_total': npx_total,
    'drop_color': DROP_HEX,
}, open(os.path.join(args.out_dir, 'week.v2.layout.json'), 'w'), indent=1)

print('Done! pages:', len(doc), 'scannable:', len(page_keys),
      'min_circle_luma:', min(v['min_circle_luma'] for v in week_circle_lumas.values()))
