#!/usr/bin/env python3
"""Var uppstår motståndet? Kroppsdel för kroppsdel, och var i luften energin försvinner.

field_report delar upp i höjdband. Det räcker för att hitta VAR två positioner skiljer
sig, men ett band på 1050-1200 mm är rygg, axlar, hjälm och händer på en gång. Här bärs
namnet på kroppsdelen med från build_model.py (regions.npz), och varje dels motstånd
delas i tre:

  framsida   tryck på ytor vända mot färdriktningen (övertryck = motstånd, sug = framdrift)
  baksida    tryck på ytor vända bakåt (sug = motstånd). Det är här avlösningen kostar.
  friktion   väggskjuvning

Uppdelningen fram/bak beror på vilket referenstryck som gäller, summan gör det inte.
Referensen är utloppstrycket, p = 0, samma som i Cp-bilderna.

  python3 tools/drag_sources.py <resultatkatalog> [--uinf 12.5] [--png <katalog>]

<resultatkatalog> har en mapp per fall med postProcessing/ (eller fields.tar.gz),
model_info.json, och gärna regions.npz och energy.npz. Saknas de två sista faller den
delen bort och resten står kvar.
"""
import argparse, glob, json, os, re, sys
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from vtp import read_vtp

WHEELS = ('wheel_rear', 'wheel_front')
PARTS = ('rider', 'bike') + WHEELS
TITLES = {'bike': 'cykel (ram, styre, vevar)', 'wheel_rear': 'bakhjul', 'wheel_front': 'framhjul'}
COMP = ('framsida', 'baksida', 'friktion')


def surfaces(d):
    t = sorted(glob.glob(os.path.join(d, 'postProcessing', 'diagSurfaces', '*')),
               key=lambda p: float(os.path.basename(p)))
    if not t:
        return None
    out = {}
    for part in PARTS:
        f = os.path.join(t[-1], f's_{part}.vtp')
        if os.path.exists(f):
            out[part] = read_vtp(f)
    return out if 'rider' in out else None


def force_coeffs(d, part='total'):
    """Motståndet enligt lösaren vid SISTA iterationen, samma ögonblick som ytfälten."""
    f = sorted(glob.glob(os.path.join(d, 'postProcessing', f'CdA_{part}', '*', 'coefficient*.dat'))
               + glob.glob(os.path.join(d, f'CdA_{part}', '*', 'coefficient*.dat')))
    if not f:
        return None
    head = [l for l in open(f[-1]) if l.startswith('#')][-1].lstrip('#').split()
    last = open(f[-1]).read().strip().splitlines()[-1].split()
    return float(last[head.index('Cd')])


def load_case(d, uinf):
    tar = os.path.join(d, 'fields.tar.gz')
    if os.path.exists(tar) and not os.path.isdir(os.path.join(d, 'postProcessing')):
        import subprocess
        subprocess.run(['tar', 'xzf', tar, '-C', d], check=False)
    surf = surfaces(d)
    if surf is None:
        return None
    info = json.load(open(os.path.join(d, 'model_info.json')))
    dd, q = np.array(info['drag_dir']), 0.5*uinf**2
    reg = os.path.join(d, 'regions.npz')
    tree = None
    if os.path.exists(reg):
        from scipy.spatial import cKDTree
        r = np.load(reg)
        tree, lab, names = cKDTree(r['points']), r['label'], [str(n) for n in r['names']]
    rows, fx, torque, local = {}, 0.0, 0.0, []
    for part, (m, fld) in surf.items():
        A, n, c = m.area_faces, m.face_normals, m.triangles_center
        p, tau = np.asarray(fld['p']), -np.asarray(fld['wallShearStress'])   # se field_report
        nd = n @ dd
        press, fric = -p*nd*A/q, (tau @ dd)*A/q
        front = nd < 0
        comp = np.stack([np.where(front, press, 0), np.where(front, 0, press), fric], 1)
        if part == 'rider' and tree is not None:
            idx = lab[tree.query(c)[1]]
            for i, name in enumerate(names):
                s = idx == i
                if s.any():
                    rows[name] = np.append(comp[s].sum(0), A[s].sum())
        else:
            rows[TITLES.get(part, 'ryttare')] = np.append(comp.sum(0), A.sum())
        F = (-p[:, None]*n + tau)*A[:, None]
        fx += F[:, 0].sum()/q
        if part in WHEELS:
            # Hjulytan rör sig med w x r. Lagret levererar det friktionen bromsar bort.
            ax = np.array(info['axle_rear_m' if part == 'wheel_rear' else 'axle_front_m'])
            w = np.array(info['wheel_axis'])*uinf/info['wheel_radius_m']
            torque -= (F*np.cross(w, c - ax)).sum()/(q*uinf)
        local.append((m, comp.sum(1)/A))
    e = os.path.join(d, 'energy.npz')
    return dict(rows=rows, total=sum(v[:3] for v in rows.values()), ref=force_coeffs(d),
                fx=fx, torque=torque, local=local, tagged=tree is not None,
                energy=np.load(e) if os.path.exists(e) else None)


def order(cases):
    """Gemensam ordning: störst först i första fallet, så att kolumner går att jämföra."""
    first = next(iter(cases.values()))['rows']
    names = sorted(first, key=lambda k: -first[k][:3].sum())
    return names + sorted({k for c in cases.values() for k in c['rows']} - set(names))


def report(cases):
    print('### Var motståndet uppstår, per kroppsdel\n')
    print('CdA i färdriktningen [m²]. *Framsida* är tryck på framåtvända ytor, *baksida* är '
          'sug på bakåtvända. Stor baksida är för det mesta avlöst flöde bakom just den delen; '
          'tau_w,x-bilden visar om det stämmer.\n')
    for name, c in cases.items():
        tot = c['total'].sum()
        print(f'#### {name}\n')
        print('| del | framsida | baksida | friktion | summa | andel |')
        print('|---|---|---|---|---|---|')
        for k in sorted(c['rows'], key=lambda k: -c['rows'][k][:3].sum()):
            v = c['rows'][k]
            s = v[:3].sum()
            print(f'| {k} | {v[0]:+.4f} | {v[1]:+.4f} | {v[2]:+.4f} | **{s:+.4f}** '
                  f'| {s/tot*100:.0f} % |')
        t = c['total']
        print(f'| **totalt** | {t[0]:+.4f} | {t[1]:+.4f} | {t[2]:+.4f} | **{tot:.4f}** | |\n')
        if c['ref']:
            err = tot/c['ref'] - 1
            flag = '' if abs(err) < 0.02 else ' ⚠ **Över 2 %: lita inte på uppdelningen.**'
            print(f'Kontroll: lösarens egen CdA vid samma iteration är {c["ref"]:.4f} '
                  f'({err*100:+.1f} %).{flag}\n')

    pairs = sorted({n.rsplit('-', 1)[0] for n in cases if n.endswith(('-base', '-tuned'))})
    for p in pairs:
        b, t = cases.get(f'{p}-base'), cases.get(f'{p}-tuned')
        if not (b and t and b['tagged'] and t['tagged']):
            continue
        names = [k for k in order({'b': b, 't': t}) if k in b['rows'] and k in t['rows']]
        names.sort(key=lambda k: -abs((t['rows'][k] - b['rows'][k])[:3].sum()))
        print(f'#### {p}: tuned minus base, per kroppsdel [m²]\n')
        print('| del | framsida | baksida | friktion | Δ |')
        print('|---|---|---|---|---|')
        for k in names:
            v = t['rows'][k] - b['rows'][k]
            print(f'| {k} | {v[0]:+.4f} | {v[1]:+.4f} | {v[2]:+.4f} | **{v[:3].sum():+.4f}** |')
        v = t['total'] - b['total']
        print(f'| **totalt** | {v[0]:+.4f} | {v[1]:+.4f} | {v[2]:+.4f} | **{v.sum():+.4f}** |\n')

    en = {k: c for k, c in cases.items() if c['energy'] is not None}
    if not en:
        return
    print('### Vart energin tar vägen i luften\n')
    print('Allt i m² CdA-ekvivalent, längs vinden. Förlusten är det totaltryck som försvinner; '
          'tillsammans med rörelsen som är kvar vid utloppet ska den bli motståndet.\n')
    print('| fall | motstånd (vind) | förlust i luften | kvar vid utloppet | slutfel | '
          'varav turbulensmodellen | **turbulensens andel** |')
    print('|---|---|---|---|---|---|---|')
    low = False
    open_ = []
    for k, c in en.items():
        e = c['energy']
        loss, ke, turb = (float(e[x]) for x in ('loss', 'ke_out', 'turb'))
        low |= turb/loss < 0.5
        # Slutfel ELLER ett vaksnitt som inte ger samma kraft: då är efterbehandlingen fel.
        pl = e['planes_cda'][:, 0]
        if abs((loss + ke)/c['fx'] - 1) > 0.02 or np.abs(pl/c['fx'] - 1).max() > 0.05:
            open_.append(k)
        print(f"| {k} | {c['fx']:.4f} | {loss:.4f} | {ke:.4f} | "
              f"{((loss + ke)/c['fx'] - 1)*100:+.1f} % | {turb:.4f} | **{turb/loss*100:.0f} %** |")
    if open_:
        print(f'\n> ⚠ **Budgeten går inte ihop för {", ".join(open_)}.** Lita inte på luftdelen '
              'där. Ytdelen ovan påverkas inte.')
    if low:
        print('\n> ⚠ **Turbulensmodellen står för mindre än hälften av förlusten.** Resten är '
              'numerisk dissipation: nätet är för grovt för skjuvskikten. Förlustkartan gäller '
              'ändå, men TKE-nivån är för låg för att förklara motståndet.')
    print('\n| fall | förlust fram till bakhjulets slut (x < 0.74 m) | 0.74–2 m | bakom 2 m |')
    print('|---|---|---|---|')
    for k, c in en.items():
        e = c['energy']
        a, b, z = np.interp([0.74, 2.0], e['cum_x'], e['cum_loss']).tolist() + [e['cum_loss'][-1]]
        print(f'| {k} | {a/z*100:.0f} % | {(b - a)/z*100:.0f} % | {(z - b)/z*100:.0f} % |')
    print('\nOberoende kontroll, motståndet ur rörelsemängdsunderskottet i vaken:\n')
    xs = next(iter(en.values()))['energy']['planes_x']
    print('| fall | ytkrafter längs vinden | ' + ' | '.join(f'x = {x:g} m' for x in xs) + ' |')
    print('|---|---|' + '---|'*len(xs))
    for k, c in en.items():
        print(f"| {k} | {c['fx']:.4f} | "
              + ' | '.join(f'{v:.4f}' for v in c['energy']['planes_cda'][:, 0]) + ' |')


# ---------- bilder ----------
INK, SOFT, GRID, SURF = (11, 11, 11), (82, 81, 78), (214, 213, 208), (252, 252, 251)
BARS = {'framsida': '#257de0', 'baksida': '#f47230', 'friktion': '#00b894'}


def fonts():
    from PIL import ImageFont
    base = '/usr/share/fonts/truetype/dejavu/DejaVuSans'
    try:
        return [ImageFont.truetype(base + '.ttf', 22), ImageFont.truetype(base + '-Bold.ttf', 26)]
    except OSError:                       # typsnittet saknas i vissa bilder
        return [ImageFont.load_default(22), ImageFont.load_default(26)]


def bars(name, c, fn):
    """Staplat per del. Drivande bidrag går åt vänster om noll, motstånd åt höger."""
    from PIL import Image, ImageDraw
    f, fb = fonts()
    rows = sorted(c['rows'].items(), key=lambda kv: -kv[1][:3].sum())
    hi = max(np.clip(v[:3], 0, None).sum() for _, v in rows)
    lo = min(np.clip(v[:3], None, 0).sum() for _, v in rows)
    L, W, RH, TOP = 330, 1500, 46, 150
    PR = 130                                     # plats för summan till höger
    sx = lambda v: L + (v - lo)/(hi - lo)*(W - L - PR)
    im = Image.new('RGB', (W, TOP + RH*len(rows) + 70), SURF); dr = ImageDraw.Draw(im)
    dr.text((24, 18), f'Motstånd per kroppsdel · {name}', font=fb, fill=INK)
    dr.text((24, 54), 'CdA-bidrag i färdriktningen [m²]. Siffran är nettosumman.', font=f, fill=SOFT)
    x = 24
    for k in COMP:
        dr.rectangle([x, 98, x + 18, 116], fill=BARS[k])
        lab = {'framsida': 'tryck, framsida', 'baksida': 'tryck, baksida',
               'friktion': 'friktion'}[k]
        dr.text((x + 28, 93), lab, font=f, fill=INK); x += 56 + int(dr.textlength(lab, font=f))
    yb = TOP + RH*len(rows)
    step = 0.005 if hi - lo < 0.045 else 0.01
    for g in np.arange(np.ceil(lo/step), np.floor(hi/step) + 1)*step:
        dr.line([sx(g), TOP - 6, sx(g), yb], fill=SOFT if abs(g) < 1e-9 else GRID)
        s = f'{g:.3f}' if abs(g) > 1e-9 else '0'
        dr.text((sx(g) - dr.textlength(s, font=f)/2, yb + 10), s, font=f, fill=SOFT)
    for i, (k, v) in enumerate(rows):
        y = TOP + i*RH
        dr.text((L - 16 - dr.textlength(k, font=f), y + 8), k, font=f, fill=INK)
        pos = neg = 0.0
        for j, comp in enumerate(COMP):
            a = pos if v[j] >= 0 else neg
            b = a + v[j]
            x0, x1 = sorted((sx(a), sx(b)))
            if x1 - x0 > 2.5:                    # 2 px mellanrum mellan segmenten
                dr.rectangle([x0 + 1, y + 7, x1 - 1, y + 35], fill=BARS[comp])
            if v[j] >= 0: pos = b
            else: neg = b
        dr.text((sx(pos) + 10, y + 8), f'{v[:3].sum():.4f}', font=f, fill=INK)
    im.save(fn)


def heat(H, ex, ez, stops, hi, title, note, unit, fn, body=None):
    """En ruta på kartan blir tre bildpunkter, med linjär interpolation mellan rutorna."""
    from PIL import Image, ImageDraw
    from scipy.ndimage import zoom
    from plot_fields import _ramp
    f, fb = fonts()
    Z = np.clip(zoom(np.asarray(H, float).T[::-1], 8, order=1), 0, None)
    # Rotskala: förlusterna spänner tre tiopotenser, och linjärt syns bara skjuvskiktets kärna.
    t = np.sqrt(np.clip(Z/hi, 0, 1))
    img = _ramp(stops, t.ravel()).reshape(Z.shape + (3,)).astype(np.uint8)
    PAD, TOP, BOT = 24, 128, 110
    W, Hh = Z.shape[1] + 2*PAD, Z.shape[0] + TOP + BOT
    im = Image.new('RGB', (W, Hh), SURF); dr = ImageDraw.Draw(im)
    if body is not None:
        px = ((body[:, 0] - ex[0])/(ex[-1] - ex[0])*Z.shape[1]).astype(int)
        pz = ((ez[-1] - body[:, 1])/(ez[-1] - ez[0])*Z.shape[0]).astype(int)
        ok = (px >= 0) & (px < Z.shape[1]) & (pz >= 0) & (pz < Z.shape[0])
        mask = np.zeros(Z.shape, bool); mask[pz[ok], px[ok]] = True
        from scipy.ndimage import binary_closing, binary_erosion
        mask = binary_closing(mask, iterations=4)
        img[mask & ~binary_erosion(mask, iterations=2)] = INK       # bara siluettens kant
    im.paste(Image.fromarray(img), (PAD, TOP))
    dr.text((PAD, 18), title, font=fb, fill=INK)
    for i, l in enumerate(note):
        dr.text((PAD, 54 + 30*i), l, font=f, fill=SOFT)
    bw = W - 2*PAD
    strip = _ramp(stops, np.linspace(0, 1, bw)).reshape(1, bw, 3).astype(np.uint8).repeat(18, 0)
    y = TOP + Z.shape[0] + 24
    im.paste(Image.fromarray(strip), (PAD, y))
    for fr in (0, .25, .5, .75, 1):
        s = f'{hi*fr**2:.3g}' + (f' {unit}' if fr == 1 else '')
        x = PAD + fr*bw - dr.textlength(s, font=f)*fr
        dr.text((x, y + 24), s, font=f, fill=SOFT)
    im.save(fn)


def smooth(H, s=1.5):
    """Divergensen i en enskild cell är brusig, med båda tecknen; summan över grannar är det
    inte. 3 cm utjämning behåller summan och lämnar skjuvskikten synliga."""
    from scipy.ndimage import gaussian_filter
    return gaussian_filter(np.asarray(H, float), s)


def pictures(cases, out):
    import trimesh
    from PIL import Image
    from plot_fields import render, diverging, _BLUE
    from plot_wake import _ORANGE
    en = [c['energy'] for c in cases.values() if c['energy'] is not None]
    # Gemensamma gränser, annars betyder samma färg olika saker i olika fall.
    ph = max((np.percentile(smooth(e['loss_xz']), 99.7) for e in en), default=1)
    kh = max((np.percentile(smooth(e['k_xz']), 99.7) for e in en), default=1)
    for name, c in cases.items():
        d = os.path.join(out, name); os.makedirs(d, exist_ok=True)
        if c['tagged']:
            bars(name, c, os.path.join(d, 'drag_parts.png'))
        mesh = trimesh.util.concatenate([m for m, _ in c['local']])
        val = np.concatenate([v for _, v in c['local']])
        tick = {'map': lambda t: (t*2 - 1), 'marks': [(0, '-1.0'), (0.5, '0'), (1, '+1.0')]}
        ims = []
        # render() ser kroppen från +x, alltså bakifrån. Framifrån är samma mesh vriden 180.
        turned = mesh.copy(); turned.apply_transform(np.diag([-1., -1., 1., 1.]))
        for tag, me, view, w in (('sida', mesh, 'side', 1000), ('framifran', turned, 'front', 330),
                                 ('bakifran', mesh, 'front', 330)):
            p = os.path.join(d, f'_{tag}.png')
            render(me, val, lambda v: diverging(v, 1.0), f'lokalt motstand · {tag} · {name}'
                   if view == 'side' else tag, '', p, view=view, W=w, n=2_500_000,
                   note='rott = bromsar, blatt = drar framat, per ytenhet / q'
                   if view == 'side' else None, ticks=tick)
            ims.append(Image.open(p).convert('RGB')); os.remove(p)
        H = max(i.height for i in ims)
        sheet = Image.new('RGB', (sum(i.width for i in ims), H), SURF)
        x = 0
        for i in ims:
            sheet.paste(i, (x, H - i.height)); x += i.width
        sheet.save(os.path.join(d, 'drag_local.png'))
        e = c['energy']
        if e is not None:
            v = mesh.triangles_center
            pts = trimesh.sample.sample_surface(mesh, 400_000, seed=0)[0][:, [0, 2]]
            heat(smooth(e['loss_xz']), e['ex'], e['ez'], _BLUE, ph,
                 f'Var energin förloras · {name}',
                 ['Totaltryck som försvinner ur flödet, summerat över bredden.',
                  'Mörkt = här betalas motståndet. Grått = inget, eller fylls på av omblandning. Rotskala.'],
                 'm² CdA per m² bild', os.path.join(d, 'loss_map.png'), pts)
            heat(smooth(e['k_xz']), e['ex'], e['ez'], _ORANGE, kh,
                 f'Var turbulensen finns (TKE) · {name}',
                 ['k / q∞ utöver friströmmens, summerad över bredden. Visar var turbulensen HAMNAR,',
                  'inte var den skapas: den förs nedströms. Rotskala.'],
                 'm', os.path.join(d, 'tke_map.png'), pts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('results')
    ap.add_argument('--uinf', type=float, default=12.5)
    ap.add_argument('--png', default='', help='skriv bilder hit, en mapp per fall')
    a = ap.parse_args()
    cases = {}
    for d in sorted(glob.glob(os.path.join(a.results, '*'))):
        if os.path.isdir(d):
            c = load_case(d, a.uinf)
            if c:
                cases[os.path.basename(d)] = c
    if not cases:
        print('*Ingen fältdata i artefakterna - hoppar över motståndskällorna.*')
        return
    if a.png:
        pictures(cases, a.png)
        for c in cases:
            print(f'{c}: {len(os.listdir(os.path.join(a.png, c)))} bilder')
    else:
        report(cases)


if __name__ == '__main__':
    main()
