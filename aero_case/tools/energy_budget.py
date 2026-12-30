#!/usr/bin/env python3
"""Var i luften försvinner effekten som motståndet kostar?

Ytfälten säger var på kroppen kraften verkar. Det här säger var i flödet energin tar
vägen. Tre storheter, alla delade med 0.5*U^3 så att de får enheten m^2, samma som CdA:

  förlust     -div((p + |U|^2/2) U). Det totaltryck som försvinner i cellen, OAVSETT hur.
              Teleskoperar: summan är exakt det som saknas mellan in- och utlopp. Kartan
              görs av den här.
  turbulens   2 nut |S|^2. Den del turbulensmodellen står för, alltså TKE-produktionen.
  viskös      2 nu |S|^2.

förlust - turbulens - viskös är numerisk dissipation (uppvindsschemat) plus första cellens
väggfunktion. På quick-nätet är det merparten. Då är summan rätt men k-fältet för lågt, och
TKE kan inte användas som förklaring. Andelen är därför måttet på om TKE går att lita på.

k i sig är ingen motståndskarta ens på ett bra nät: k är hög där turbulens HAMNAT.

Budgeten, i markens system (kroppen rör sig genom stillastående luft):

    F_x*U  =  förlust  +  rörelseenergi ut genom utloppet

Dessutom rörelsemängdsbalansen i tvärsnitt bakom kroppen. Den ger motståndet en gång till,
oberoende av ytan.

Vid yaw är allt här längs VINDEN (x), inte färdriktningen. CdA_x skiljer sig då från
rapportens CdA.

Körs av ../Allenergy, som skriver fälten med system/energyDict. Bara numpy, så att den går
i OpenFOAM-bilden. Skriver energy.npz (kartor och summor).

  python3 tools/energy_budget.py <fallkatalog>
"""
import glob, os, re, sys
import numpy as np

NC = {'scalar': 1, 'vector': 3, 'tensor': 9}
DX = 0.02                                   # kartornas rutor [m]
# Slutar före x = 2.5 m, där quick-nätets vakbox tar slut. Cellbytet där ger fläckar i
# förlustkartan som är nät och inte flöde. Summorna räknas över hela domänen ändå.
BOX = dict(x=(-1.4, 2.4), y=(-1.1, 1.1), z=(0.0, 1.8))
PLANES = (1.0, 1.5, 2.0, 3.0)               # tvärsnitt [m], kroppen slutar vid x ~ 0.74
HALF = 0.13                                 # halva snittjockleken: en bascell är 0.25 m


def read_field(path):
    """internalField ur en binär OpenFOAM-fil (LSB, 64-bitars skalärer)."""
    raw = open(path, 'rb').read()
    if b'format      binary' not in raw[:1500] and b'binary' not in raw[:1500]:
        raise SystemExit(f'{path}: väntade binärt format')
    if b'scalar=64' not in raw[:1500]:
        raise SystemExit(f'{path}: väntade scalar=64')
    m = re.search(rb'(?:internalField|value)\s+nonuniform\s+List<(\w+)>\s+(\d+)\s*\(', raw)
    if not m:
        raise SystemExit(f'{path}: hittade inget nonuniform-fält')
    nc, n = NC[m.group(1).decode()], int(m.group(2))
    a = np.frombuffer(raw, '<f8', n*nc, m.end())
    return a.reshape(n, nc) if nc > 1 else a


def load(case):
    procs = sorted(glob.glob(os.path.join(case, 'processor[0-9]*')))
    if not procs:
        raise SystemExit(f'inga processorkataloger under {case}')
    times = [t for t in os.listdir(procs[0]) if re.fullmatch(r'[\d.]+', t) and float(t) > 0]
    t = max(times, key=float)
    get = lambda f: np.concatenate([read_field(os.path.join(p, t, f)) for p in procs])
    return t, {k: get(f) for k, f in dict(U='U', p='p', k='k', nut='nut', V='V', C='C',
                                          G='gradU', D='divPtU').items()}


def nu_uinf(case):
    s = open(os.path.join(case, 'constant', 'transportProperties')).read()
    u = open(os.path.join(case, '0', 'include', 'initialConditions')).read()
    return (float(re.search(r'^\s*nu\s+([\d.eE+-]+);', s, re.M).group(1)),
            float(re.search(r'^\s*Uinlet\s+\(\s*([\d.eE+-]+)', u, re.M).group(1)))


def edges(ax):
    lo, hi = BOX[ax]
    return np.linspace(lo, hi, int(round((hi - lo)/DX)) + 1)


def spread(cx, cy, h, w, ex, ey):
    """Summera w på rutnätet, med varje cell utsmetad över sin egen bredd h.

    Utan utsmetningen hamnar en 6 cm vakcell i EN 2 cm-ruta och kartan blir ett
    rutmönster av nätet i stället för av flödet.
    """
    out = np.zeros((len(ex) - 1, len(ey) - 1))
    n = np.clip(np.ceil(3*h/DX).astype(int), 1, 24)    # tre delpunkter per ruta
    for m in np.unique(n):
        s = n == m
        o = (np.arange(m) + 0.5)/m - 0.5
        for a in o:
            for b in o:
                out += np.histogram2d(cx[s] + a*h[s], cy[s] + b*h[s], (ex, ey),
                                      weights=w[s]/m**2)[0]
    return out


def main():
    case = sys.argv[1] if len(sys.argv) > 1 else '.'
    nu, U0 = nu_uinf(case)
    t, f = load(case)
    U, p, k, V, C = f['U'], f['p'], f['k'], f['V'], f['C']
    G = f['G'].reshape(-1, 3, 3)
    S = 0.5*(G + G.transpose(0, 2, 1))
    S2 = np.einsum('nij,nij->n', S, S)
    h = np.cbrt(V)
    P3 = 0.5*U0**3
    turb = 2*f['nut']*S2*V/P3               # m^2 CdA-ekvivalent per cell
    visc = 2*nu*S2*V/P3
    loss = -f['D']*V/P3

    # Det som lämnar domänen som rörelse. u' är hastigheten i markens system.
    up = U - [U0, 0, 0]
    xmax = C[:, 0].max()
    # Cellagret närmast randen, med tjocklek ur cellvolymen. Jämför inte x exakt:
    # snappy flyttar cellcentrum någon tiondels millimeter även långt från kroppen.
    o = C[:, 0] > xmax - 0.5*h.max()
    dx_out = np.median(h[o])
    flux = (0.5*(up**2).sum(1)*U[:, 0] + p*up[:, 0])[o]*V[o]/dx_out
    ke_out = flux.sum()/P3

    # Rörelsemängd. Referensen är inloppet: trycket där är inte noll (zeroGradient).
    xmin = C[:, 0].min()
    i = C[:, 0] < xmin + 0.5*h.max()
    area = V[i].sum()/np.median(h[i])
    a_out = V[o].sum()/dx_out
    if abs(a_out/area - 1) > 0.02:
        raise SystemExit(f'in- och utloppsskivan har olika area ({area:.3f} och {a_out:.3f} m^2): '
                         'cellagret vid randen är fel utvalt')
    p_in = (p[i]*V[i]).sum()/V[i].sum()
    q = 0.5*U0**2
    ex, ey, ez = edges('x'), edges('y'), edges('z')
    planes, pcda = [], []
    for x0 in PLANES:
        # Andelen av cellen som ligger i skivan, så att skivan väger rätt oavsett cellstorlek.
        half = h/2
        ov = np.clip(np.minimum(C[:, 0] + half, x0 + HALF)
                     - np.maximum(C[:, 0] - half, x0 - HALF), 0, None)
        s = ov > 0
        dA = V[s]*ov[s]/h[s]/(2*HALF)
        # Normera mot domänens verkliga tvärsnitt; snappade celler ger annars någon promille.
        dA *= area/dA.sum()
        d = ((p_in - p[s]) + U[s, 0]*(U0 - U[s, 0]))*dA/q
        # Massbalansen: diskretiseringen gör att flödet genom skivan inte är exakt U0*A.
        d_mass = (U[s, 0]*dA).sum()/(U0*area) - 1
        planes.append(spread(C[s, 1], C[s, 2], h[s], d, ey, ez)/DX**2)
        pcda.append((d.sum(), d_mass))

    Hloss = spread(C[:, 0], C[:, 2], h, loss, ex, ez)/DX**2        # m^2 CdA per m^2 sidovy
    Hturb = spread(C[:, 0], C[:, 2], h, turb, ex, ez)/DX**2
    k0 = (k[i]*V[i]).sum()/V[i].sum()                              # friströmmens egen
    Hk = spread(C[:, 0], C[:, 2], h, (k - k0)*V/q, ex, ez)/DX**2          # integral av k/q över y [m]
    # Kumulativt i x över HELA domänen, inte bara lådan.
    xc = np.linspace(xmin, xmax, 281)
    cum = np.interp(xc, np.sort(C[:, 0]), np.cumsum(loss[np.argsort(C[:, 0])]))

    out = os.path.join(case, 'energy.npz')
    np.savez_compressed(out, time=t, U0=U0, ex=ex, ey=ey, ez=ez, loss_xz=Hloss.astype('f4'),
                        turb_xz=Hturb.astype('f4'),
                        k_xz=Hk.astype('f4'), planes_x=PLANES,
                        planes=np.array(planes, 'f4'), planes_cda=np.array(pcda),
                        cum_x=xc, cum_loss=cum, loss=loss.sum(), turb=turb.sum(), visc=visc.sum(),
                        ke_out=ke_out, cells=len(V))
    print(f'tid {t}, {len(V):,} celler -> {out}')
    print(f'  total förlust        {loss.sum():.4f} m^2')
    print(f'  turbulensproduktion  {turb.sum():.4f} m^2')
    print(f'  viskös dissipation   {visc.sum():.4f} m^2')
    print(f'  rörelseenergi ut     {ke_out:.4f} m^2')
    for x0, (c, m) in zip(PLANES, pcda):
        print(f'  rörelsemängd x={x0:.1f}   {c:.4f} m^2 (massfel {m*100:+.2f} %)')


if __name__ == '__main__':
    main()
