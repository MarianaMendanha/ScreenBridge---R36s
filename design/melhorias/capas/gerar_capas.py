import math, random

W, H = 440, 300

def skyline(seed, base, color, hmin, hmax, wmin=14, wmax=34):
    random.seed(seed)
    x = -10
    pts = [f"M{-10},{H}"]
    while x < W + 10:
        w = random.randint(wmin, wmax)
        h = random.randint(hmin, hmax)
        top = base - h
        roof = random.random()
        pts.append(f"L{x},{top}")
        if roof < 0.25:
            pts.append(f"L{x + w/2},{top - 10}")
        elif roof < 0.4:
            pts.append(f"Q{x + w/2},{top - 14} {x + w},{top}")
        pts.append(f"L{x + w},{top}")
        x += w
    pts.append(f"L{W+10},{H} Z")
    return f'<path d="{" ".join(pts)}" fill="{color}"/>'

def windows(seed, base, color, n=60):
    random.seed(seed)
    out = []
    for _ in range(n):
        x = random.randint(4, W - 8)
        y = random.randint(base - 70, base - 8)
        out.append(f'<rect x="{x}" y="{y}" width="2.4" height="3.2" rx="0.6" fill="{color}"/>')
    return "".join(out)

def tower(cx, base, h, color, line):
    # original lattice spire: tapered body with arches and a needle
    top = base - h
    w = h * 0.34
    body = (f'<path d="M{cx - w/2},{base} C{cx - w*0.28},{base - h*0.35} {cx - w*0.08},{base - h*0.7} {cx - 2.2},{top + h*0.1} '
            f'L{cx + 2.2},{top + h*0.1} C{cx + w*0.08},{base - h*0.7} {cx + w*0.28},{base - h*0.35} {cx + w/2},{base} '
            f'L{cx + w*0.2},{base} Q{cx},{base - h*0.18} {cx - w*0.2},{base} Z" fill="{color}"/>')
    deck1 = f'<rect x="{cx - w*0.3}" y="{base - h*0.3}" width="{w*0.6}" height="3" fill="{color}"/>'
    deck2 = f'<rect x="{cx - w*0.16}" y="{base - h*0.58}" width="{w*0.32}" height="2.4" fill="{color}"/>'
    needle = f'<line x1="{cx}" y1="{top + h*0.1}" x2="{cx}" y2="{top - 8}" stroke="{color}" stroke-width="1.6"/>'
    light = f'<circle cx="{cx}" cy="{top - 9}" r="1.8" fill="{line}"/>'
    lattice = []
    for i in range(1, 9):
        y = base - h * i / 10
        half = (w / 2) * (1 - i / 10) ** 1.6 + 2
        lattice.append(f'<line x1="{cx - half}" y1="{y}" x2="{cx + half}" y2="{y - h/10}" stroke="{line}" stroke-opacity=".35" stroke-width=".6"/>')
        lattice.append(f'<line x1="{cx + half}" y1="{y}" x2="{cx - half}" y2="{y - h/10}" stroke="{line}" stroke-opacity=".35" stroke-width=".6"/>')
    return body + deck1 + deck2 + needle + light + "".join(lattice)

def stars(seed, n, ymax, color="#fff"):
    random.seed(seed)
    return "".join(
        f'<circle cx="{random.uniform(0, W):.1f}" cy="{random.uniform(0, ymax):.1f}" r="{random.choice([0.5,0.7,0.9,1.2])}" fill="{color}" opacity="{random.uniform(.4,1):.2f}"/>'
        for _ in range(n))

def frame(title, letter, accent):
    return f'''
  <rect x="7" y="7" width="{W-14}" height="{H-14}" rx="14" fill="none" stroke="#fff" stroke-opacity=".85" stroke-width="1.6"/>
  <rect x="12" y="12" width="{W-24}" height="{H-24}" rx="10" fill="none" stroke="#fff" stroke-opacity=".25" stroke-width="1"/>
  <text x="24" y="44" font-family="Georgia, 'DejaVu Serif', serif" font-size="15" letter-spacing="3" fill="#fff" opacity=".92">POKÉMON</text>
  <text x="22" y="112" font-family="Georgia, 'DejaVu Serif', serif" font-size="78" font-weight="700" fill="#fff" style="paint-order:stroke" stroke="{accent}" stroke-width="2">{letter}</text>
  <rect x="{W-66}" y="26" width="42" height="20" rx="10" fill="none" stroke="#fff" stroke-opacity=".9" stroke-width="1.2"/>
  <text x="{W-45}" y="40" text-anchor="middle" font-family="'DejaVu Sans', Arial, sans-serif" font-size="11" font-weight="700" fill="#fff">3DS</text>
'''

def svg(defs, body):
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">
<defs><clipPath id="c"><rect width="{W}" height="{H}" rx="18"/></clipPath>{defs}</defs>
<g clip-path="url(#c)">{body}</g></svg>'''

def city_cover(name, letter, sky, sun, far, mid, near, water, accent, win, night=False):
    base = H - 64
    defs = f'''
<linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">{"".join(f'<stop offset="{o}" stop-color="{c}"/>' for o, c in sky)}</linearGradient>
<radialGradient id="sun" cx="0.5" cy="0.5" r="0.5"><stop offset="0" stop-color="{sun[0]}"/><stop offset=".35" stop-color="{sun[1]}" stop-opacity=".9"/><stop offset="1" stop-color="{sun[1]}" stop-opacity="0"/></radialGradient>
<linearGradient id="water" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{water[0]}"/><stop offset="1" stop-color="{water[1]}"/></linearGradient>'''
    sx, sy = sun[2], sun[3]
    body = f'''
<rect width="{W}" height="{H}" fill="url(#sky)"/>
{stars(3, 50, 150) if night else ""}
<circle cx="{sx}" cy="{sy}" r="90" fill="url(#sun)"/>
<circle cx="{sx}" cy="{sy}" r="{sun[4]}" fill="{sun[0]}"/>
<path d="M-10,150 Q60,128 120,142 T260,132 T320,140" fill="none" stroke="#fff" stroke-opacity=".35" stroke-width="1.2"/>
<path d="M-10,176 Q90,160 170,170 T320,162" fill="none" stroke="#fff" stroke-opacity=".22" stroke-width="1"/>
{skyline(11, base - 4, far, 30, 62, 10, 24)}
{tower(int(W*0.7), base - 2, 140, mid, win)}
{skyline(7, base, mid, 14, 44)}
<clipPath id="bld">{skyline(7, base, mid, 14, 44)}</clipPath>
<g clip-path="url(#bld)">{windows(5, base, win, 140)}</g>
{skyline(19, base + 6, near, 6, 22, 18, 40)}
<rect y="{base + 6}" width="{W}" height="{H - base}" fill="url(#water)"/>
<g opacity=".55">
  <line x1="{sx - 26}" y1="{base + 16}" x2="{sx + 26}" y2="{base + 16}" stroke="{sun[0]}" stroke-width="2"/>
  <line x1="{sx - 16}" y1="{base + 24}" x2="{sx + 16}" y2="{base + 24}" stroke="{sun[0]}" stroke-width="1.6"/>
  <line x1="{sx - 8}" y1="{base + 32}" x2="{sx + 8}" y2="{base + 32}" stroke="{sun[0]}" stroke-width="1.2"/>
  <line x1="{int(W*0.7) - 3}" y1="{base + 14}" x2="{int(W*0.7) + 3}" y2="{base + 14}" stroke="{win}" stroke-width="1.2"/>
</g>
{frame(name, letter, accent)}'''
    return svg(defs, body)

covers = {
    "pokemon-x": city_cover(
        "Pokémon X", "X",
        sky=[(0, "#0b3f8a"), (.55, "#2f7fd6"), (1, "#a9dcff")],
        sun=("#ffffff", "#d8f1ff", 150, 120, 16),
        far="#5d93cf", mid="#1d4f93", near="#0d2f61", water=("#1a5aa6", "#082552"),
        accent="#0b3f8a", win="#cfeaff"),
    "pokemon-y": city_cover(
        "Pokémon Y", "Y",
        sky=[(0, "#4a0f2e"), (.45, "#c8323b"), (.8, "#ff8a3d"), (1, "#ffd08a")],
        sun=("#fff3c4", "#ffb25c", 170, 190, 24),
        far="#b2465a", mid="#5e1a33", near="#350c1f", water=("#7a2338", "#2a0815"),
        accent="#8f1d2c", win="#ffd9a0"),
}

if __name__ == "__main__":
    for k, v in covers.items():
        open(f"/home/user/covers/{k}.svg", "w").write(v)
    print("ok")

def palm(x, base, h, lean, color):
    tx, ty = x + lean, base - h
    trunk = f'<path d="M{x-3},{base} Q{x + lean*0.3},{base - h*0.5} {tx-1.5},{ty} L{tx+1.5},{ty} Q{x + lean*0.3 + 4},{base - h*0.5} {x+3},{base} Z" fill="{color}"/>'
    leaves = []
    for ang, ln in [(-160, 34), (-120, 30), (-60, 30), (-20, 34), (-95, 24), (10, 26), (-190, 26)]:
        a = math.radians(ang)
        ex, ey = tx + ln * math.cos(a), ty + ln * math.sin(a) + 10
        cx_, cy_ = tx + ln * 0.5 * math.cos(a), ty + ln * 0.5 * math.sin(a) - 6
        leaves.append(f'<path d="M{tx},{ty} Q{cx_},{cy_} {ex},{ey} Q{cx_+2},{cy_+6} {tx},{ty+2} Z" fill="{color}"/>')
    return trunk + "".join(leaves)

def beach_cover(letter, sky, orb, sea, sand, near, accent, night=False, prism=None, prefix=""):
    defs = f'''
<linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">{"".join(f'<stop offset="{o}" stop-color="{c}"/>' for o, c in sky)}</linearGradient>
<radialGradient id="glow" cx="0.5" cy="0.5" r="0.5"><stop offset="0" stop-color="{orb[1]}" stop-opacity=".9"/><stop offset="1" stop-color="{orb[1]}" stop-opacity="0"/></radialGradient>
<linearGradient id="sea" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{sea[0]}"/><stop offset="1" stop-color="{sea[1]}"/></linearGradient>
<linearGradient id="prism" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#ff6ad5"/><stop offset=".33" stop-color="#ffd36a"/><stop offset=".66" stop-color="#6affc8"/><stop offset="1" stop-color="#6aa8ff"/></linearGradient>'''
    hz = H - 112
    ox, oy, r = W*0.55, hz - 18, 40
    orbshape = f'<circle cx="{ox}" cy="{oy}" r="{r}" fill="{orb[0]}"/>'
    if night:
        orbshape += f'<circle cx="{ox-14}" cy="{oy-10}" r="8" fill="#000" opacity=".06"/><circle cx="{ox+16}" cy="{oy+8}" r="11" fill="#000" opacity=".05"/><circle cx="{ox+6}" cy="{oy-22}" r="5" fill="#000" opacity=".06"/>'
    else:
        rays = "".join(
            f'<line x1="{ox + (r+8)*math.cos(math.radians(a)):.1f}" y1="{oy + (r+8)*math.sin(math.radians(a)):.1f}" x2="{ox + (r+22)*math.cos(math.radians(a)):.1f}" y2="{oy + (r+22)*math.sin(math.radians(a)):.1f}" stroke="{orb[0]}" stroke-width="2.4" stroke-linecap="round" opacity=".8"/>'
            for a in range(180, 361, 20))
        orbshape = rays + orbshape
    prismlayer = ""
    if prism:
        prismlayer = f'''<g opacity=".75"><path d="M{ox},40 L{ox+40},112 L{ox-40},112 Z" fill="none" stroke="url(#prism)" stroke-width="2"/>
<path d="M{ox},112 L{ox-90},{hz} M{ox},112 L{ox-40},{hz} M{ox},112 L{ox+40},{hz} M{ox},112 L{ox+90},{hz}" stroke="url(#prism)" stroke-width="1.2" opacity=".7"/></g>'''
    body = f'''
<rect width="{W}" height="{H}" fill="url(#sky)"/>
{stars(9, 70, 190) if night else ""}
{prismlayer}
<circle cx="{ox}" cy="{oy}" r="{r*2.1}" fill="url(#glow)"/>
<g clip-path="url(#above)">{orbshape}</g>
<clipPath id="above"><rect width="{W}" height="{hz}"/></clipPath>
<path d="M-10,{hz} L40,{hz-18} L70,{hz-8} L95,{hz-24} L140,{hz} Z M{W-150},{hz} L{W-110},{hz-14} L{W-80},{hz} Z" fill="{near}" opacity=".55"/>
<rect y="{hz}" width="{W}" height="{H-hz}" fill="url(#sea)"/>
<g stroke="{orb[0]}" stroke-linecap="round" opacity=".7">
  <line x1="{ox-34}" y1="{hz+8}" x2="{ox+34}" y2="{hz+8}" stroke-width="2.2"/>
  <line x1="{ox-24}" y1="{hz+17}" x2="{ox+24}" y2="{hz+17}" stroke-width="1.8"/>
  <line x1="{ox-14}" y1="{hz+26}" x2="{ox+14}" y2="{hz+26}" stroke-width="1.4"/>
  <line x1="{ox-6}" y1="{hz+34}" x2="{ox+6}" y2="{hz+34}" stroke-width="1"/>
</g>
<path d="M-10,{H} L-10,{hz+58} Q80,{hz+40} 170,{hz+62} T340,{hz+70} T{W+10},{hz+66} L{W+10},{H} Z" fill="{sand}"/>
<path d="M-10,{hz+58} Q80,{hz+40} 170,{hz+62} T340,{hz+70} T{W+10},{hz+66}" fill="none" stroke="#fff" stroke-opacity=".6" stroke-width="1.4"/>
{palm(W-60, H-6, 110, -26, near)}
{palm(W-26, H-2, 88, -10, near)}
{palm(30, H-4, 80, 14, near)}
{frame("", letter, accent)}'''
    s = svg(defs, body)
    serif = "Georgia, 'DejaVu Serif', serif"
    if prefix:
        s = s.replace('font-size="78" font-weight="700"', 'font-size="22" font-weight="700" letter-spacing="6"').replace('y="112"', 'y="80"', 1).replace(f'>{letter}</text>', f'>ULTRA</text><text x="22" y="132" font-family="{serif}" font-size="52" font-weight="700" fill="#fff" stroke="{accent}" stroke-width="2" style="paint-order:stroke">{letter}</text>', 1)
    else:
        s = s.replace('font-size="78" font-weight="700"', 'font-size="56" font-weight="700"').replace('y="112"', 'y="104"', 1)
    return s

def volcano_cover(letter, accent):
    defs = '''<linearGradient id="sky" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2a0710"/><stop offset=".55" stop-color="#8a1720"/><stop offset="1" stop-color="#ff6a2a"/></linearGradient>
<linearGradient id="lava" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ffd36a"/><stop offset="1" stop-color="#ff3d1f"/></linearGradient>
<radialGradient id="glow" cx="0.5" cy="0.5" r="0.5"><stop offset="0" stop-color="#ffb04a" stop-opacity=".9"/><stop offset="1" stop-color="#ff5a2a" stop-opacity="0"/></radialGradient>'''
    random.seed(4)
    embers = "".join(f'<circle cx="{random.uniform(90,230):.1f}" cy="{random.uniform(60,170):.1f}" r="{random.uniform(.8,2):.1f}" fill="#ffcf6a" opacity="{random.uniform(.4,1):.2f}"/>' for _ in range(40))
    smoke = "".join(f'<circle cx="{160 + 14*math.sin(i):.1f}" cy="{150 - i*16}" r="{14 + i*3}" fill="#3a0c12" opacity="{.5 - i*.05:.2f}"/>' for i in range(7))
    body = f'''<rect width="{W}" height="{H}" fill="url(#sky)"/><g transform="translate(110,-40)">
{smoke}
<circle cx="160" cy="176" r="80" fill="url(#glow)"/>
{embers}
<path d="M-10,{H} L60,250 L120,186 L140,176 L180,176 L200,190 L262,240 L320,262 L320,{H} Z" fill="#2a0a0e"/>
<path d="M140,176 L180,176 L172,196 L186,232 L170,262 L178,{H} L150,{H} L156,262 L142,226 L152,198 Z" fill="url(#lava)"/>
</g><path d="M-10,{H} L-10,200 L60,260 L110,{H} Z" fill="#2a0a0e"/><path d="M-10,{H} L60,262 L160,272 L260,256 L340,266 L450,250 L450,{H} Z" fill="#14050a"/>
{frame("", letter, accent)}'''
    s = svg(defs, body)
    return s.replace('font-size="78" font-weight="700"', 'font-size="40" font-weight="700"').replace(f'>{letter}</text>', '>OMEGA</text><text x="24" y="146" font-family="Georgia, \'DejaVu Serif\', serif" font-size="40" font-weight="700" fill="#fff" stroke="' + accent + '" stroke-width="1.5" style="paint-order:stroke">RUBY</text>', 1)

def ocean_cover(accent):
    defs = '''<linearGradient id="sky" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#7fd3ff"/><stop offset=".3" stop-color="#1f74c9"/><stop offset="1" stop-color="#03122e"/></linearGradient>'''
    random.seed(8)
    bubbles = "".join(f'<circle cx="{random.uniform(20,W-20):.1f}" cy="{random.uniform(110,H-20):.1f}" r="{random.uniform(1.5,5):.1f}" fill="none" stroke="#bfeaff" stroke-width=".9" opacity="{random.uniform(.3,.9):.2f}"/>' for _ in range(36))
    rays = "".join(f'<path d="M{x},0 L{x+22},0 L{x+70},{H} L{x+30},{H} Z" fill="#dff5ff" opacity=".07"/>' for x in (20, 100, 180, 260, 340))
    kelp = ""
    for i, x in enumerate((24, 46, 330, 372, 404)):
        h = 80 + (i % 3) * 26
        kelp += f'<path d="M{x},{H} C{x-12},{H-h*0.3} {x+12},{H-h*0.6} {x-4},{H-h}" fill="none" stroke="#0b5a52" stroke-width="5" stroke-linecap="round"/>'
    body = f'''<rect width="{W}" height="{H}" fill="url(#sky)"/>
{rays}
<path d="M-10,60 Q40,52 80,60 T160,58 T240,62 T320,58 T450,60" fill="none" stroke="#fff" stroke-opacity=".5" stroke-width="1.2"/>
{bubbles}
{kelp}
<path d="M-10,{H} L-10,{H-26} Q80,{H-40} 160,{H-28} T320,{H-32} T450,{H-26} L450,{H} Z" fill="#051a33"/>
<path d="M180,{H} L200,{H-38} L220,{H} Z M250,{H} L266,{H-30} L282,{H} Z" fill="#0b2c55"/>
{frame("", "S", accent)}'''
    s = svg(defs, body)
    return s.replace('font-size="78" font-weight="700"', 'font-size="40" font-weight="700"').replace('>S</text>', '>ALPHA</text><text x="24" y="146" font-family="Georgia, \'DejaVu Serif\', serif" font-size="40" font-weight="700" fill="#fff" stroke="' + accent + '" stroke-width="1.5" style="paint-order:stroke">SAPPHIRE</text>', 1)

covers.update({
    "pokemon-sun": beach_cover("SUN", [(0,"#ff9a3c"),(.6,"#ffc56b"),(1,"#ffe9b0")], ("#fff6d6","#ffd36a"), ("#1fb5c9","#0a5f86"), "#f4d9a0", "#7a3b12", "#c2561a"),
    "pokemon-moon": beach_cover("MOON", [(0,"#0a0c2e"),(.6,"#2a2a6e"),(1,"#5a4aa0")], ("#eef0ff","#9aa8ff"), ("#1c2a6e","#060a26"), "#3e3a6a", "#0c0a24", "#3a2f8f", night=True),
    "pokemon-ultra-sun": beach_cover("SUN", [(0,"#ff6a2a"),(.6,"#ffae4a"),(1,"#ffe0a0")], ("#fff6d6","#ffd36a"), ("#1fb5c9","#0a5f86"), "#f4d9a0", "#6a2a0a", "#c2461a", prism=True, prefix="ULTRA "),
    "pokemon-ultra-moon": beach_cover("MOON", [(0,"#120626"),(.6,"#3a1a6e"),(1,"#7a3aa0")], ("#f0eaff","#c09aff"), ("#2a1a6e","#0a0626"), "#3e2a6a", "#0c0620", "#5a2a9f", night=True, prism=True, prefix="ULTRA "),
    "pokemon-omega-ruby": volcano_cover("R", "#8a1720"),
    "pokemon-alpha-sapphire": ocean_cover("#0b3f8a"),
})

if __name__ == "__main__":
    for k, v in covers.items():
        open(f"/home/user/covers/{k}.svg", "w").write(v)
    print("ok2")
