#!/usr/bin/env python3
"""Bygg en läsbar rapport ur en färdig körning, och ett index över alla körningar.

Varför: siffrorna har hittills bara funnits i jobbloggen och bilderna har jag
genererat och commitat för hand när jag skrivit upp ett resultat. Det gör att
en körning man inte skrev upp är i praktiken borta - artefakterna med rå VTK
försvinner efter 30 dagar. Rapporten läggs därför på en egen gren där den
renderas direkt i GitHubs webbgränssnitt, och historiken blir grenens git-log.

Två lägen:

  build_report.py <results> <ut> --body <fil> ...   bygg en körnings mapp
  build_report.py --index <runs-katalog>            skriv om index.md

Indexet byggs ur varje körnings meta.json, inte ur markdownen. Att läsa tillbaka
sin egen formatering är en felkälla som växer med tiden; en liten datafil vid
sidan av är billigare att hålla korrekt.
"""
import argparse, glob, json, os, re, shutil, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))

# Bilder per fall. Fullständiga uppsättningen (cp_top, tau_mag_side) ligger i
# körningens artefakt i 30 dagar; här tas de som faktiskt läses. tau_x före
# tau_mag eftersom tecknet visar separationslinjen, vilket magnituden inte gör.
KEEP = [('drag_parts.png', 'Motstånd per kroppsdel',
         'Blått är tryck på framsidan, orange sug på baksidan, grönt friktion.'),
        ('drag_local.png', 'Var på ytan det bromsar',
         'Rött bromsar, blått drar framåt. Från sidan, framifrån och bakifrån.'),
        ('loss_map.png', 'Var energin förloras i luften',
         'Medelflödets förlust till turbulens och viskositet, summerad över bredden.'),
        ('tke_map.png', 'Var turbulensen finns (TKE)',
         'Summerad över bredden. Visar var turbulensen hamnar, inte var den skapas.'),
        ('cp_side.png', 'Cp, sidvy', 'Rött är övertryck, blått sug, grått noll.'),
        ('tau_x_side.png', 'Väggskjuvning tau_w,x',
         'Blått är BACKSTRÖMNING, alltså avlöst flöde. Det gråa bandet är separationslinjen.'),
        ('wake.png', 'Vaken i symmetrisnittet',
         'Övre panelen är fart, nedre turbulens. Strimmorna följer flödesriktningen.')]

MAXW = 1100          # bredare än så tillför inget läsbart
COLORS = 256         # paletten tar ytrenderingarna från ~350 till ~125 kB


def shrink(path):
    """Krymp och kvantisera på plats. En körning ska kosta megabyte, inte tiotal."""
    from PIL import Image
    im = Image.open(path)
    if im.width > MAXW:
        im = im.resize((MAXW, round(im.height * MAXW / im.width)), Image.LANCZOS)
    im.convert('P', palette=Image.ADAPTIVE, colors=COLORS).save(path, optimize=True)
    return os.path.getsize(path)


def parse_cda(body):
    """Plocka ut deltat ur rapporten för meta.json.

    Klarar båda rapportformaten: yaw_report ger en rad per vinkel med base, tuned
    och delta, delta_report ger en rad per jämförelse med bara delta och procent.

    Toleransen är med flit: ändras ett format ska indexet tappa detaljer, inte
    falla. Därför returneras det som gick att läsa, utan undantag.
    """
    rows, mode = [], None
    for ln in body.splitlines():
        if ln.startswith('| yaw') and 'base CdA' in ln:
            mode = 'yaw'; continue
        if 'ΔCdA [m²]' in ln and 'Δ %' in ln:
            mode = 'delta'; continue
        if ln.startswith('|---') or not mode:
            continue
        if mode == 'yaw':
            m = re.match(r'\|\s*([+-]?\d+)\s*\|\s*([\d.]+)[^|]*\|\s*([\d.]+)[^|]*\|'
                         r'\s*([+-][\d.]+)', ln)
            if m:
                rows.append(dict(yaw=int(m.group(1)), base=float(m.group(2)),
                                 tuned=float(m.group(3)), delta=float(m.group(4))))
                continue
        else:
            m = re.match(r'\|\s*([^|]+?)\s*\|\s*([+-]?[\d.]+)\s*\|', ln)
            if m and re.search(r'\d', m.group(2)):
                rows.append(dict(label=m.group(1).strip('* '), delta=float(m.group(2))))
                continue
        if rows:
            break
    return rows


def fmt_cda(cda):
    """En rads sammanfattning av deltat till indexet, oavsett format."""
    out = []
    for c in cda:
        if 'yaw' in c:
            out.append(f"{c['yaw']:+d}°: {c['delta']:+.4f}")
        else:
            out.append(f"{c['label']}: {c['delta']:+.4f}")
    return ' · '.join(out) or '–'


def build(a):
    os.makedirs(a.out, exist_ok=True)
    body = open(a.body, encoding='utf-8').read() if a.body else ''
    cases = sorted(d for d in glob.glob(os.path.join(a.results, '*')) if os.path.isdir(d))
    made, total, had_data, failed = {}, 0, 0, False
    # Alla fall i ett anrop: färggränserna ska vara gemensamma mellan dem.
    r = subprocess.run([sys.executable, 'tools/drag_sources.py', os.path.abspath(a.results),
                        '--uinf', str(a.uinf), '--png', os.path.abspath(a.out)],
                       cwd=HERE + '/..', capture_output=True, text=True)
    if r.returncode:
        print(f'drag_sources föll:\n{r.stderr[-800:]}', file=sys.stderr)
    for d in cases:
        case = os.path.basename(d)
        # field_report har redan packat upp fields.tar.gz i fallets katalog. Finns
        # ingen postProcessing har fältdatan inte skrivits och fallet hoppas över
        # hellre än att fälla hela rapporten.
        if not os.path.isdir(os.path.join(d, 'postProcessing')):
            print(f'{case}: ingen fältdata, hoppas över', file=sys.stderr); continue
        cd = os.path.join(a.out, case); os.makedirs(cd, exist_ok=True)
        run = lambda *c: subprocess.run(c, cwd=HERE + '/..', check=False,
                                        capture_output=True, text=True)
        r1 = run(sys.executable, 'tools/plot_fields.py', d, cd, '--uinf', str(a.uinf),
                 '--tag', case)
        r2 = run(sys.executable, 'tools/plot_wake.py', d, os.path.join(cd, 'wake.png'),
                 '--uinf', str(a.uinf))
        for r, who in ((r1, 'plot_fields'), (r2, 'plot_wake')):
            if r.returncode:
                print(f'{case}: {who} föll:\n{r.stderr[-800:]}', file=sys.stderr)
        got = []
        for fn, title, note in KEEP:
            p = os.path.join(cd, fn)
            if os.path.exists(p):
                total += shrink(p); got.append((fn, title, note))
        for junk in glob.glob(os.path.join(cd, '*.png')):
            if os.path.basename(junk) not in {k[0] for k in got}:
                os.remove(junk)
        made[case] = got
        had_data += 1
        print(f'{case}: {len(got)} bilder')

    # Tyst noll ar det farliga utfallet. Steget kors med continue-on-error sa att en
    # trasig rapport inte faller en lyckad CFD-korning, vilket betyder att ett gront
    # jobb INTE bevisar att bilderna blev till. Forsta rokestet gick igenom med noll
    # bilder eftersom scipy saknades, och det syntes bara djupt i loggen. Darfor ar
    # "fanns faltdata men ingen bild blev till" nu ett fel med exitkod, sa det dyker
    # upp som en varningsannotering i granssnittet i stallet for att forsvinna.
    if had_data and total == 0:
        print(f'INGEN bild kunde byggas for nagot av {had_data} fall med faltdata - '
              f'se traceback ovan (saknat bibliotek?)', file=sys.stderr)
        failed = True

    meta = dict(run_id=a.run_id, mesh=a.mesh, fit=a.fit, angles=a.angles,
                speed=a.uinf, commit=a.commit, date=a.date, slug=a.slug,
                cda=parse_cda(body), cases=sorted(made))
    # 3D-visarens datapaket. Ligger i samma rapportmapp sa att en korning bar bade
    # bilderna och det interaktiva; visaren hamtar det fran results-grenen.
    # Faller den ska rapporten anda sta kvar, darfor fangas felet har.
    r = subprocess.run([sys.executable, 'tools/export_viewer.py', a.results,
                        os.path.join(a.out, 'viewer'), '--uinf', str(a.uinf)],
                       cwd=HERE + '/..', capture_output=True, text=True)
    print(r.stdout.strip() or r.stderr.strip()[-600:])
    if r.returncode:
        print('visardata kunde inte byggas - rapporten star kvar utan den',
              file=sys.stderr)

    json.dump(meta, open(os.path.join(a.out, 'meta.json'), 'w'), indent=1)

    with open(os.path.join(a.out, 'README.md'), 'w', encoding='utf-8') as f:
        f.write(f'# {a.date} · {a.mesh} · yaw {a.angles}\n\n')
        f.write(f'`{a.fit}` vid {a.uinf} m/s. Commit [`{a.commit[:7]}`]'
                f'(https://github.com/{a.repo}/commit/{a.commit}) · '
                f'[körningen](https://github.com/{a.repo}/actions/runs/{a.run_id})\n\n')
        f.write(body.split('\n', 1)[1] if body.startswith('## ') else body)
        f.write('\n\n---\n\n## Bilder\n\n')
        f.write('Rå VTK för ParaView ligger i körningens artefakter i 30 dagar. '
                'Den fullständiga bilduppsättningen (topvy, skjuvningsmagnitud) '
                'finns där; nedan är de som faktiskt läses.\n')
        for case in sorted(made):
            f.write(f'\n### {case}\n')
            for fn, title, note in made[case]:
                f.write(f'\n**{title}**  \n{note}\n\n![{title}]({case}/{fn})\n')
    print(f'rapport klar, bilder {total/1e6:.1f} MB')
    if failed:
        sys.exit(1)


def index(runs):
    # Länken och sorteringen tas ur MAPPNAMNET, inte ur meta.json. Mappen är det som
    # faktiskt finns; meta.json är beskrivande data som kan ha byggts med fel slug och
    # då pekade indexet på någon annans rapport. Mappnamnet börjar med datumet, så det
    # duger också som sorteringsnyckel. meta.json används bara för kolumnernas innehåll.
    metas = []
    for m in sorted(glob.glob(os.path.join(runs, '*', 'meta.json')), reverse=True):
        d = os.path.basename(os.path.dirname(m))
        try:
            meta = json.load(open(m))
        except Exception as e:
            print(f'{d}: oläsbar meta.json ({e}), tar med den ändå', file=sys.stderr)
            meta = {}
        if meta.get('slug') and meta['slug'] != d:
            print(f'{d}: meta.json säger slug={meta["slug"]!r}, använder mappnamnet',
                  file=sys.stderr)
        meta['slug'] = d
        meta['date'] = d[:10]        # mappen bar datumet, inte meta.json
        metas.append(meta)
    with open(os.path.join(runs, 'README.md'), 'w', encoding='utf-8') as f:
        f.write('# Körningar\n\nNyast först. Varje rad länkar till körningens '
                'rapport med tabeller och bilder.\n\n')
        f.write('| datum | nät | vinklar | ΔCdA | rapport |\n|---|---|---|---|---|\n')
        for m in metas:
            f.write(f"| {m.get('date','?')} | `{m.get('mesh','?')}` | "
                    f"{m.get('angles','?')} | {fmt_cda(m.get('cda', []))} | "
                    f"[öppna]({m.get('slug','.')}/) |\n")
        f.write(f'\n{len(metas)} körningar.\n')
    # Samma lista som maskinläsbar fil. 3D-visaren hämtar den för att fylla sin
    # körningsväljare; att låta den parsa markdowntabellen vore att göra
    # presentationen till ett API.
    json.dump([dict(slug=m['slug'], date=m['date'], mesh=m.get('mesh', '?'),
                    angles=m.get('angles', '?'), cda=m.get('cda', []),
                    viewer=os.path.isdir(os.path.join(runs, m['slug'], 'viewer')))
               for m in metas],
              open(os.path.join(runs, 'runs.json'), 'w'), indent=1)
    print(f'index: {len(metas)} körningar')


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('results', nargs='?'); ap.add_argument('out', nargs='?')
    ap.add_argument('--index'); ap.add_argument('--body')
    ap.add_argument('--uinf', type=float, default=12.5)
    for k in ('run-id', 'mesh', 'fit', 'angles', 'commit', 'date', 'slug', 'repo'):
        ap.add_argument(f'--{k}', default='')
    a = ap.parse_args()
    if a.index:
        index(a.index)
    else:
        if not (a.results and a.out):
            ap.error('ange <results> <ut>, eller --index')
        build(a)
