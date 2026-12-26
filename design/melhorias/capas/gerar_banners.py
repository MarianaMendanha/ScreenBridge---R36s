import math, random
W, H = 880, 300

def svg(defs, body):
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">
<defs><clipPath id="c"><rect width="{W}" height="{H}" rx="22"/></clipPath>{defs}</defs>
<g clip-path="url(#c)">{body}
<rect x="8" y="8" width="{W-16}" height="{H-16}" rx="16" fill="none" stroke="#fff" stroke-opacity=".8" stroke-width="2"/>
</g></svg>'''

def label(text, sub):
    return (f'<text x="34" y="62" font-family="Georgia, \'DejaVu Serif\', serif" font-size="40" font-weight="700" fill="#fff" '
            f'stroke="#0006" stroke-width="2" style="paint-order:stroke">{text}</text>'
            f'<rect x="34" y="78" width="{len(sub)*8.6+24}" height="24" rx="12" fill="none" stroke="#fff" stroke-opacity=".9" stroke-width="1.4"/>'
            f'<text x="46" y="95" font-family="\'DejaVu Sans\', Arial, sans-serif" font-size="13" font-weight="700" fill="#fff">{sub}</text>')

def stardew():
    random.seed(2)
    defs = '''<linearGradient id="sky" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#5ab8ff"/><stop offset=".7" stop-color="#bfe6ff"/><stop offset="1" stop-color="#fff2c8"/></linearGradient>
<linearGradient id="g1" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#7cc95a"/><stop offset="1" stop-color="#3f8f3a"/></linearGradient>'''
    clouds = "".join(f'<g fill="#fff" opacity=".9"><ellipse cx="{x}" cy="{y}" rx="46" ry="16"/><ellipse cx="{x+30}" cy="{y-10}" rx="30" ry="16"/><ellipse cx="{x-28}" cy="{y-4}" rx="24" ry="12"/></g>' for x, y in [(420, 60), (640, 44), (800, 86)])
    hills = '<path d="M-10,190 Q160,120 340,170 T700,150 T900,170 L900,300 L-10,300 Z" fill="#6fb35a"/><path d="M-10,210 Q200,170 420,200 T900,196 L900,300 L-10,300 Z" fill="url(#g1)"/>'
    rows = ""
    for i in range(9):
        y = 226 + i * 9
        rows += f'<path d="M{80 - i*14},{y} L{560 + i*22},{y}" stroke="#5a3a1e" stroke-width="5" stroke-linecap="round" opacity=".55"/>'
        for x in range(90 - i*14, 560 + i*22, 26):
            rows += f'<circle cx="{x + random.randint(-3,3)}" cy="{y - 4}" r="{3 + i*0.25:.1f}" fill="{random.choice(["#2f7a2a","#3f9a35","#e8c13a","#e86a3a"])}"/>'
    barn = '''<g transform="translate(640,150)"><rect x="0" y="30" width="120" height="70" fill="#b8382e"/><path d="M-10,34 L60,-6 L130,34 Z" fill="#8a2a22"/>
<rect x="44" y="56" width="32" height="44" fill="#f4e6c8"/><path d="M44,56 L76,100 M76,56 L44,100" stroke="#b8382e" stroke-width="4"/>
<rect x="16" y="44" width="18" height="14" fill="#f4e6c8"/><rect x="86" y="44" width="18" height="14" fill="#f4e6c8"/></g>
<g transform="translate(780,176)"><rect x="0" y="0" width="26" height="74" rx="13" fill="#9aa4ae"/><path d="M0,10 Q13,-10 26,10" fill="#7a848e"/></g>'''
    house = '<g transform="translate(560,180)"><rect x="0" y="16" width="50" height="40" fill="#e8d2a6"/><path d="M-6,18 L25,-6 L56,18 Z" fill="#6a4a2e"/><rect x="18" y="32" width="14" height="24" fill="#6a4a2e"/></g>'
    fence = "".join(f'<rect x="{x}" y="268" width="6" height="22" fill="#e8d2a6"/>' for x in range(20, 880, 30)) + '<rect x="0" y="274" width="880" height="5" fill="#e8d2a6"/><rect x="0" y="284" width="880" height="4" fill="#e8d2a6"/>'
    sun = '<circle cx="120" cy="150" r="40" fill="#fff2b0" opacity=".9"/>'
    return svg(defs, f'<rect width="{W}" height="{H}" fill="url(#sky)"/>{sun}{clouds}{hills}{rows}{house}{barn}{fence}{label("Stardew Valley", "PC · com amigos")}')

def dragons():
    random.seed(5)
    defs = '''<linearGradient id="sky" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#140c2a"/><stop offset=".6" stop-color="#3a1e4e"/><stop offset="1" stop-color="#b8563a"/></linearGradient>
<radialGradient id="moon" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="#fff2d0"/><stop offset="1" stop-color="#fff2d0" stop-opacity="0"/></radialGradient>'''
    stars = "".join(f'<circle cx="{random.uniform(0,W):.0f}" cy="{random.uniform(0,150):.0f}" r="{random.choice([.6,.9,1.2])}" fill="#fff" opacity="{random.uniform(.4,1):.2f}"/>' for _ in range(90))
    moon = '<circle cx="700" cy="80" r="90" fill="url(#moon)" opacity=".5"/><circle cx="700" cy="80" r="34" fill="#fff2d0"/>'
    far = '<path d="M-10,220 L80,170 L150,200 L240,140 L330,196 L420,160 L520,210 L620,170 L720,200 L820,160 L900,190 L900,300 L-10,300 Z" fill="#2a1638"/>'
    c = '#120a1c'
    castle = f'''<g fill="{c}"><path d="M330,260 L330,150 L350,150 L350,138 L362,138 L362,150 L378,150 L378,138 L390,138 L390,150 L410,150 L410,260 Z"/>
<path d="M410,260 L410,120 L424,120 L424,106 L436,106 L436,120 L450,120 L450,106 L462,106 L462,120 L476,120 L476,260 Z"/>
<path d="M443,106 L443,60 L438,60 L443,40 L448,60 L443,60" stroke="{c}" stroke-width="3"/>
<path d="M476,260 L476,160 L496,160 L496,148 L508,148 L508,160 L524,160 L524,148 L536,148 L536,160 L556,160 L556,260 Z"/>
<path d="M300,260 L300,190 L330,190 L330,260 Z M556,260 L556,196 L590,196 L590,260 Z"/></g>
<path d="M443,40 L470,48 L443,56 Z" fill="#c43a3a"/>
<g fill="#ffcf6a">{''.join(f'<rect x="{x}" y="{y}" width="6" height="10" rx="3"/>' for x, y in [(364,190),(436,150),(436,190),(452,170),(512,190),(420,220)])}</g>
<path d="M425,260 L425,230 Q443,210 461,230 L461,260 Z" fill="#ffb04a" opacity=".85"/>'''
    ground = '<path d="M-10,300 L-10,250 Q200,236 440,256 T900,246 L900,300 Z" fill="#0a0612"/>'
    torches = "".join(f'<rect x="{x}" y="232" width="4" height="26" fill="#3a2410"/><ellipse cx="{x+2}" cy="228" rx="6" ry="10" fill="#ffb04a"/><ellipse cx="{x+2}" cy="230" rx="3" ry="5" fill="#fff2b0"/>' for x in (230, 640))
    return svg(defs, f'<rect width="{W}" height="{H}" fill="url(#sky)"/>{stars}{moon}{far}{castle}{ground}{torches}{label("Dragon&apos;s Crown", "Vita · com amigos")}')

def stadium():
    random.seed(9)
    defs = '''<linearGradient id="sky" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#0a1840"/><stop offset="1" stop-color="#2a4aa0"/></linearGradient>
<radialGradient id="beam" cx=".5" cy="0" r="1"><stop offset="0" stop-color="#fff" stop-opacity=".35"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></radialGradient>'''
    beams = "".join(f'<path d="M{x},40 L{x-120},300 L{x+120},300 Z" fill="url(#beam)"/>' for x in (300, 580))
    lights = "".join(f'<g><rect x="{x-3}" y="40" width="6" height="120" fill="#1a2a5a"/><rect x="{x-22}" y="22" width="44" height="22" rx="4" fill="#dfe8ff"/>' + "".join(f'<circle cx="{x-14+i*9}" cy="33" r="3" fill="#fff"/>' for i in range(4)) + '</g>' for x in (300, 580))
    crowd = "".join(f'<circle cx="{random.uniform(0,W):.0f}" cy="{random.uniform(150,200):.0f}" r="2.2" fill="{random.choice(["#ff6a6a","#ffd36a","#6ad0ff","#fff","#9aff8a"])}" opacity=".7"/>' for _ in range(260))
    bowl = '<path d="M-10,140 Q440,110 890,140 L890,210 L-10,210 Z" fill="#1a2a5a"/>'
    field = '<path d="M-10,300 L-10,215 Q440,196 890,215 L890,300 Z" fill="#3f9a4a"/><ellipse cx="440" cy="252" rx="300" ry="34" fill="none" stroke="#fff" stroke-opacity=".7" stroke-width="3"/><line x1="440" y1="218" x2="440" y2="286" stroke="#fff" stroke-opacity=".7" stroke-width="3"/><circle cx="440" cy="252" r="16" fill="none" stroke="#fff" stroke-opacity=".7" stroke-width="3"/>'
    # handheld -> cable -> big cartridge slot (generic)
    gb = '''<g transform="translate(700,196)"><rect x="0" y="0" width="58" height="88" rx="8" fill="#d8d4cc" stroke="#fff" stroke-width="2"/><rect x="8" y="8" width="42" height="34" rx="3" fill="#7a9a5a"/>
<path d="M12,58 h12 M18,52 v12" stroke="#333" stroke-width="4"/><circle cx="40" cy="62" r="4" fill="#9a2a5a"/><circle cx="48" cy="56" r="4" fill="#9a2a5a"/></g>
<g transform="translate(790,210)"><rect x="0" y="10" width="64" height="56" rx="6" fill="#4a4a5a" stroke="#fff" stroke-width="2"/><rect x="10" y="0" width="44" height="16" rx="3" fill="#6a6a7a"/><rect x="14" y="28" width="36" height="26" rx="3" fill="#2a2a3a"/></g>
<path d="M729,196 Q760,170 812,210" fill="none" stroke="#ffd36a" stroke-width="3" stroke-dasharray="6 5"/>'''
    return svg(defs, f'<rect width="{W}" height="{H}" fill="url(#sky)"/>{beams}{bowl}{crowd}{field}{lights}{gb}{label("Pokémon Stadium", "N64 · Transfer Pak")}')

for n, f in [("stardew", stardew), ("dragons-crown", dragons), ("pokemon-stadium", stadium)]:
    open(f"/home/user/covers/banner-{n}.svg", "w").write(f())
print("ok")

def town(autumn=False, sub="3DS · visitar amigos"):
    random.seed(12)
    defs = '''<linearGradient id="sky" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#8fd4ff"/><stop offset="1" stop-color="#e6f7ff"/></linearGradient>'''
    clouds = "".join(f'<g fill="#fff"><ellipse cx="{x}" cy="{y}" rx="40" ry="14"/><ellipse cx="{x+26}" cy="{y-9}" rx="26" ry="14"/></g>' for x, y in [(470, 50), (700, 70), (820, 40)])
    ground = '<path d="M-10,140 Q440,120 890,140 L890,300 L-10,300 Z" fill="#8ed46a"/><path d="M-10,180 Q440,160 890,180 L890,300 L-10,300 Z" fill="#7cc65a"/>'
    river = '<path d="M600,300 Q640,230 720,200 T900,170 L900,196 Q800,214 750,230 T650,300 Z" fill="#6ac8f0"/><path d="M690,220 l20,-6 M760,204 l18,-4 M640,270 l14,-8" stroke="#fff" stroke-width="2" opacity=".7"/>'
    bridge = '<path d="M684,248 Q716,226 748,236" fill="none" stroke="#b8865a" stroke-width="10" stroke-linecap="round"/>'
    path = '<path d="M440,300 Q420,240 440,200 Q470,170 520,160" fill="none" stroke="#f0dca8" stroke-width="34" stroke-linecap="round"/>'
    def house(x, y, wall, roof, s=1):
        return f'<g transform="translate({x},{y}) scale({s})"><rect x="0" y="20" width="70" height="46" rx="4" fill="{wall}"/><path d="M-8,24 L35,-8 L78,24 Z" fill="{roof}"/><rect x="28" y="38" width="16" height="28" rx="6" fill="#8a5a3a"/><rect x="8" y="32" width="14" height="12" rx="2" fill="#bfe8ff"/><rect x="50" y="32" width="14" height="12" rx="2" fill="#bfe8ff"/></g>'
    houses = house(150, 110, "#fff2d8", "#e86a5a", .9) + house(270, 96, "#f4f0ff", "#5a8ae8", .8) + house(560, 92, "#fff8e0", "#4ab86a", .8)
    tree = '''<g transform="translate(500,64)"><rect x="-8" y="70" width="16" height="70" rx="4" fill="#8a5a3a"/>
<circle cx="0" cy="40" r="52" fill="#3f9a4a"/><circle cx="-36" cy="64" r="34" fill="#4aa856"/><circle cx="38" cy="62" r="36" fill="#4aa856"/><circle cx="0" cy="12" r="30" fill="#55b862"/>
<circle cx="-20" cy="40" r="5" fill="#ff7a6a"/><circle cx="22" cy="30" r="5" fill="#ff7a6a"/><circle cx="8" cy="66" r="5" fill="#ff7a6a"/></g>'''
    lamps = "".join(f'<g><rect x="{x}" y="150" width="4" height="54" fill="#3a3a4a"/><circle cx="{x+2}" cy="148" r="8" fill="#fff2b0" stroke="#3a3a4a" stroke-width="2"/></g>' for x in (420, 600))
    flowers = "".join(f'<circle cx="{random.uniform(0,W):.0f}" cy="{random.uniform(200,295):.0f}" r="{random.uniform(3,5):.1f}" fill="{random.choice(["#ff7aa8","#ffd36a","#fff","#b07aff","#ff6a5a"])}"/>' for _ in range(70))
    bushes = "".join(f'<ellipse cx="{x}" cy="{y}" rx="26" ry="16" fill="#3f9a4a"/>' for x, y in [(90, 196), (230, 186), (610, 180), (820, 210)])
    body = f'<rect width="{W}" height="{H}" fill="url(#sky)"/>{clouds}{ground}{river}{bridge}{path}{houses}{bushes}{tree}{lamps}{flowers}{label("Animal Crossing", sub)}'
    if autumn:
        for a, b in [("#8ed46a","#d8b45a"),("#7cc65a","#c9a04a"),("#3f9a4a","#d0602a"),("#4aa856","#e07a2a"),("#55b862","#f0a03a"),("#8fd4ff","#ffcf9a"),("#e6f7ff","#fff2dc")]:
            body = body.replace(a, b)
    return svg(defs.replace("#8fd4ff","#ffcf9a").replace("#e6f7ff","#fff2dc") if autumn else defs, body)

open("/home/user/covers/banner-animal-crossing.svg", "w").write(town())
open("/home/user/covers/banner-animal-crossing-gc.svg", "w").write(town(True, "GameCube · viajar"))
print("ok-town")
