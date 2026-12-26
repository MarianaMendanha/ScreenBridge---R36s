import random, math
exec(open('banners.py').read().split("for n, f in")[0])
W, H = 880, 300
def town2():
    random.seed(21)
    defs = '''<linearGradient id="sky" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#7cc8ff"/><stop offset=".55" stop-color="#bfe6ff"/><stop offset="1" stop-color="#fff4d6"/></linearGradient>
<linearGradient id="hill1" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#a6e07a"/><stop offset="1" stop-color="#7ac25a"/></linearGradient>
<linearGradient id="hill2" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#8fd66a"/><stop offset="1" stop-color="#5fae4a"/></linearGradient>
<linearGradient id="sea" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#5fd0e8"/><stop offset="1" stop-color="#2a9ad0"/></linearGradient>
<radialGradient id="sun" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="#fff8d0"/><stop offset="1" stop-color="#fff8d0" stop-opacity="0"/></radialGradient>
<filter id="sh" x="-20%" y="-20%" width="140%" height="160%"><feDropShadow dx="0" dy="3" stdDeviation="2.5" flood-color="#2a4a1a" flood-opacity=".28"/></filter>'''
    sun = '<circle cx="760" cy="70" r="110" fill="url(#sun)"/><circle cx="760" cy="70" r="30" fill="#fffbe6"/>'
    clouds = "".join(f'<g fill="#fff" opacity=".95"><ellipse cx="{x}" cy="{y}" rx="44" ry="15"/><ellipse cx="{x+24}" cy="{y-11}" rx="26" ry="15"/><ellipse cx="{x-22}" cy="{y-6}" rx="20" ry="11"/></g>' for x, y in [(480, 46), (620, 82), (300, 30)])
    sea = '<rect x="0" y="118" width="880" height="40" fill="url(#sea)"/>' + "".join(f'<path d="M{x},{128+(x%3)*8} q8,-4 16,0" stroke="#fff" stroke-width="1.6" fill="none" opacity=".7"/>' for x in range(20, 880, 46))
    sand = '<path d="M-10,150 Q220,132 440,146 T890,142 L890,170 L-10,170 Z" fill="#f6e2b0"/>'
    hill1 = '<path d="M-10,168 Q150,138 330,160 T680,150 T890,160 L890,300 L-10,300 Z" fill="url(#hill1)"/>'
    hill2 = '<path d="M-10,206 Q220,180 460,200 T890,196 L890,300 L-10,300 Z" fill="url(#hill2)"/>'
    # grass tufts
    tufts = "".join(f'<path d="M{x},{y} l3,-7 l3,7 l3,-6 l3,6" stroke="#4f9a3a" stroke-width="1.4" fill="none" opacity=".6"/>' for x, y in [(random.uniform(0,860), random.uniform(214,296)) for _ in range(60)])
    # stone path
    stones = "".join(f'<ellipse cx="{440 + 50*math.sin(t/3.2) + (t*1.5)}" cy="{300 - t*10}" rx="{16 - t*0.6:.1f}" ry="{6 - t*0.2:.1f}" fill="#efe0bc" stroke="#d8c49a" stroke-width="1"/>' for t in range(0, 12))
    def house(x, y, wall, roof, s=1, chimney=True):
        ch = f'<rect x="52" y="-4" width="10" height="18" fill="#8a5a3a"/><circle cx="57" cy="-12" r="5" fill="#fff" opacity=".7"/><circle cx="62" cy="-22" r="6" fill="#fff" opacity=".5"/>' if chimney else ''
        return (f'<g transform="translate({x},{y}) scale({s})" filter="url(#sh)">{ch}<rect x="0" y="22" width="76" height="48" rx="8" fill="{wall}"/>'
                f'<path d="M-10,28 Q38,-14 86,28 Z" fill="{roof}"/><path d="M-10,28 Q38,-14 86,28" fill="none" stroke="#0002" stroke-width="2"/>'
                f'<rect x="30" y="42" width="17" height="28" rx="8" fill="#9a6a42"/><circle cx="43" cy="57" r="1.6" fill="#ffd36a"/>'
                f'<rect x="8" y="36" width="15" height="14" rx="4" fill="#cfeeff" stroke="#fff" stroke-width="2"/><rect x="54" y="36" width="15" height="14" rx="4" fill="#cfeeff" stroke="#fff" stroke-width="2"/>'
                f'<rect x="4" y="66" width="22" height="6" rx="3" fill="#ff8aa8"/><rect x="52" y="66" width="22" height="6" rx="3" fill="#ffd36a"/></g>')
    houses = house(120, 120, "#fff4e0", "#ff7a6a", .95) + house(260, 112, "#f2f0ff", "#6a9cff", .85) + house(620, 118, "#fffbe8", "#5ac27a", .9)
    def tree(x, y, s, fruit):
        f = "".join(f'<circle cx="{fx}" cy="{fy}" r="4.5" fill="{fruit}" stroke="#0002" stroke-width="1"/>' for fx, fy in [(-18,-48),(16,-58),(4,-30),(26,-34),(-28,-26)])
        return (f'<g transform="translate({x},{y}) scale({s})" filter="url(#sh)"><rect x="-6" y="-20" width="12" height="32" rx="5" fill="#9a6a42"/>'
                f'<circle cx="0" cy="-46" r="34" fill="#4fae55"/><circle cx="-22" cy="-30" r="22" fill="#5bbb60"/><circle cx="22" cy="-30" r="24" fill="#5bbb60"/><circle cx="-6" cy="-64" r="18" fill="#6fcb6a"/>{f}</g>')
    trees = tree(60, 220, .9, "#ff8a5a") + tree(520, 196, 1.15, "#ff6a6a") + tree(800, 230, .85, "#ffd36a") + tree(360, 250, .7, "#ff8aa8")
    lamp = lambda x, y: f'<g filter="url(#sh)"><rect x="{x}" y="{y}" width="4" height="48" rx="2" fill="#4a4a5a"/><path d="M{x-6},{y} h16 l-3,-12 h-10 z" fill="#4a4a5a"/><rect x="{x-3}" y="{y-11}" width="10" height="9" fill="#fff2b0"/></g>'
    lamps = lamp(410, 188) + lamp(486, 176)
    fence = "".join(f'<rect x="{x}" y="262" width="5" height="24" rx="2" fill="#fff6e0" stroke="#d8c49a" stroke-width=".8"/>' for x in range(600, 880, 22)) + '<rect x="596" y="268" width="290" height="4" rx="2" fill="#fff6e0"/><rect x="596" y="278" width="290" height="4" rx="2" fill="#fff6e0"/>'
    flowers = ""
    for _ in range(80):
        x, y = random.uniform(0, 880), random.uniform(222, 296)
        c = random.choice(["#ff7aa8", "#ffd36a", "#ffffff", "#b07aff", "#ff6a5a", "#7ad0ff"])
        flowers += f'<g transform="translate({x:.0f},{y:.0f})">' + "".join(f'<circle cx="{2.6*math.cos(a)}" cy="{2.6*math.sin(a)}" r="2" fill="{c}"/>' for a in (0, 1.26, 2.51, 3.77, 5.03)) + '<circle r="1.4" fill="#ffcf3a"/></g>'
    butterflies = "".join(f'<g transform="translate({x},{y})"><ellipse cx="-3" cy="0" rx="3.5" ry="2.4" fill="{c}" transform="rotate(-30)"/><ellipse cx="3" cy="0" rx="3.5" ry="2.4" fill="{c}" transform="rotate(30)"/></g>' for x, y, c in [(330, 200, "#ffd36a"), (700, 210, "#ff8aa8"), (560, 150, "#fff")])
    bunting = '<path d="M150,118 Q380,150 640,124" fill="none" stroke="#fff" stroke-width="1.2" opacity=".8"/>' + "".join(f'<path d="M{150+i*30},{118+ (math.sin(i/16*math.pi))*24} l7,0 l-3.5,9 z" fill="{["#ff7a6a","#ffd36a","#6a9cff","#5ac27a"][i%4]}"/>' for i in range(17))
    body = f'<rect width="{W}" height="{H}" fill="url(#sky)"/>{sun}{clouds}{sea}{sand}{hill1}{bunting}{houses}{hill2}{tufts}{stones}{trees}{lamps}{fence}{flowers}{butterflies}{label("Animal Crossing", "3DS · visitar amigos")}'
    return svg(defs, body)
open('/home/user/covers/banner-animal-crossing.svg','w').write(town2())
print('ok')
