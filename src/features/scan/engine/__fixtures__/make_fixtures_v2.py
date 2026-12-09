"""Regenerates the layout-v2 scan-engine test photos (real planner design) + ground truth.

    venv/bin/python -I src/features/scan/engine/__fixtures__/make_fixtures_v2.py design/print/scan-test-pages.pdf src/features/scan/engine/__fixtures__

Renders each page of the print-test PDF at 200 dpi, draws synthetic pen marks per week.v2.json (filled habit dots,
tick / arrow / slash / cross over the olive bullets, handwritten-ish text on ~half of the lines), then applies a
"bad photo" transform (perspective, shadow gradient, tint, blur, noise, JPEG). Output: v2_<name>.jpg + v2_<name>.expected.json
"""
import json, os, random, sys
import cv2, numpy as np, pymupdf

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), *['..'] * 5))
tpl = json.load(open(os.path.join(ROOT, 'docs/print-scan/templates/week.v2.json')))
pdf, out = sys.argv[1], sys.argv[2]
doc = pymupdf.open(pdf)

# name: page, seed, pen BGR, quad, flip, light, tint BGR, blur, noise, jpeg q, scale
VARIANTS = {
    'clean':  dict(page=0, seed=1, pen=(130, 50, 25), quad=[[.03, .02], [.97, .015], [.975, .985], [.025, .98]], flip=False,
                   light=(0.97, 0.98), tint=(1, 1, 1), blur=0.6, noise=2, q=85, scale=0.85),
    'bad':    dict(page=0, seed=7, pen=(120, 40, 20), quad=[[.14, .06], [1.08, .11], [1.12, 1.12], [.06, 1.07]], flip=False,
                   light=(0.62, 0.85), tint=(1, 1, 1), blur=0.9, noise=6, q=75, scale=0.8),
    'warm':   dict(page=1, seed=3, pen=(40, 40, 40), quad=[[.08, .05], [1.02, .02], [1.05, 1.05], [.03, 1.08]], flip=False,
                   light=(0.7, 0.8), tint=(0.72, 0.88, 1.0), blur=0.8, noise=5, q=75, scale=0.8),
    'tilt20': dict(page=1, seed=5, pen=(110, 35, 15), quad=[[.40, .02], [1.12, .30], [.72, 1.18], [-.02, .86]], flip=False,
                   light=(0.75, 0.80), tint=(0.9, 0.95, 1.0), blur=0.8, noise=5, q=75, scale=0.8),
    'flipped': dict(page=0, seed=11, pen=(40, 40, 40), quad=[[.10, .10], [1.05, .04], [1.10, 1.06], [.05, 1.10]], flip=True,
                    light=(0.55, 0.75), tint=(1, 1, 1), blur=0.8, noise=6, q=75, scale=0.8),
    'may_blank': dict(page=1, seed=13, pen=(40, 40, 40), quad=[[.05, .03], [.96, .02], [.97, .98], [.04, .97]], flip=False,
                      light=(0.75, 0.85), tint=(1, 1, 1), blur=0.6, noise=4, q=80, scale=0.85, blank=True),
}

def render(name, v):
    random.seed(v['seed']); np.random.seed(v['seed'])
    pm = doc[v['page']].get_pixmap(dpi=200)
    page = cv2.cvtColor(np.frombuffer(pm.samples, np.uint8).reshape(pm.h, pm.w, 3).copy(), cv2.COLOR_RGB2BGR)
    H, W = page.shape[:2]
    s = W / tpl['page_size_mm'][0]
    key = ['2027-01-17', '2027-05-09'][v['page']]
    PEN = v['pen']; P = lambda x, y: (int(x * s), int(y * s))
    th = lambda mmw: max(2, int(mmw * s))
    blank = v.get('blank', False)
    expect = {}
    for f in tpl['fields']:
        k = f['kind']
        if k == 'dot':
            on = False if blank else (random.random() < 0.45)
            expect[f['id']] = on
            if on:  # scribbled fill, not always perfect
                c = P(f['cx'] + random.uniform(-.3, .3), f['cy'] + random.uniform(-.3, .3))
                cv2.circle(page, c, int(f['r'] * s * random.uniform(.6, .85)), PEN, -1, cv2.LINE_AA)
        elif k == 'symbol-circle':
            val = None if blank else random.choice([None, 'ok', 'delay', 'stuck', 'cancel'])
            expect[f['id']] = val is not None
            cx, cy, r = f['cx'] + random.uniform(-.3, .3), f['cy'] + random.uniform(-.3, .3), 1.5
            w = th(.4)
            if val == 'ok':
                cv2.polylines(page, [np.int32([P(cx - r * .8, cy), P(cx - r * .2, cy + r * .8), P(cx + r * 1.0, cy - r * .9)])], False, PEN, w, cv2.LINE_AA)
            elif val == 'delay':
                cv2.arrowedLine(page, P(cx - r, cy), P(cx + r, cy), PEN, w, cv2.LINE_AA, tipLength=.45)
            elif val == 'stuck':
                cv2.line(page, P(cx + r * .8, cy - r * .9), P(cx - r * .8, cy + r * .9), PEN, w, cv2.LINE_AA)
            elif val == 'cancel':
                cv2.line(page, P(cx - r * .8, cy - r * .8), P(cx + r * .8, cy + r * .8), PEN, w, cv2.LINE_AA)
                cv2.line(page, P(cx + r * .8, cy - r * .8), P(cx - r * .8, cy + r * .8), PEN, w, cv2.LINE_AA)
        else:  # text-line
            on = False if blank else (random.random() < 0.5)
            expect[f['id']] = on
            if on:
                txt = random.choice(['Call bank', 'Gym 6pm', 'Read 10 pg', 'Math ch.3', 'Buy milk'])
                if f['w'] < 15: txt = random.choice(['Gym', 'Read', 'Water'])
                cv2.putText(page, txt, P(f['x'] + .6, f['y'] + f['h'] - .2), cv2.FONT_HERSHEY_SCRIPT_SIMPLEX,
                            (2.6 if f['w'] > 15 else 1.4) * s / 22, PEN, th(.3), cv2.LINE_AA)
    if v['flip']: page = cv2.rotate(page, cv2.ROTATE_180)
    out_w, out_h = int(W * 1.25), int(H * 1.2)
    src = np.float32([[0, 0], [W, 0], [W, H], [0, H]])
    dst = np.float32([[W * a, H * b] for a, b in v['quad']])
    photo = cv2.warpPerspective(page, cv2.getPerspectiveTransform(src, dst), (out_w, out_h), borderValue=(70, 80, 95))
    yy, xx = np.mgrid[0:out_h, 0:out_w]
    lx, ly = v['light']
    light = (lx + (1 - lx) * (xx / out_w)) * (ly + (1 - ly) * (yy / out_h))
    photo = np.clip(photo * light[..., None] * np.array(v['tint'])[None, None, :], 0, 255).astype(np.uint8)
    photo = cv2.GaussianBlur(photo, (3, 3), v['blur'])
    photo = np.clip(photo + np.random.normal(0, v['noise'], photo.shape), 0, 255).astype(np.uint8)
    photo = cv2.resize(photo, None, fx=v['scale'], fy=v['scale'], interpolation=cv2.INTER_AREA)
    cv2.imwrite(os.path.join(out, f'v2_{name}.jpg'), photo, [cv2.IMWRITE_JPEG_QUALITY, v['q']])
    json.dump({'pageId': f"P27:2:W:{key}", 'cells': expect}, open(os.path.join(out, f'v2_{name}.expected.json'), 'w'), indent=0)

for n, v in VARIANTS.items():
    render(n, v); print('wrote', n)
