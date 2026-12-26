import base64, os
os.makedirs('/home/user/lb/mel', exist_ok=True)

def b64(p):
    return 'data:image/png;base64,' + base64.b64encode(open(p, 'rb').read()).decode()

A, B, Y = b64('/home/user/lb/A.png'), b64('/home/user/lb/B.png'), b64('/home/user/lb/Y.png')
COV = {n: b64(f'/home/user/covers/pokemon-{n}.png') for n in ['x', 'y', 'sun', 'moon', 'ultra-sun', 'ultra-moon', 'omega-ruby', 'alpha-sapphire']}

OWN = {'x','y','moon','ultra-sun','ultra-moon','omega-ruby'}
CSS = '''*{box-sizing:border-box;margin:0;padding:0}
body{width:640px;height:480px;overflow:hidden;font-family:Inter,"Segoe UI",Arial,sans-serif;color:#f4e9ec;
background:radial-gradient(ellipse at 30% 20%,#7a2a3a 0%,#4a1424 45%,#1c0a10 100%);position:relative}
.top{display:flex;align-items:center;gap:10px;padding:14px 20px 0}
.logo{width:26px;height:26px;border-radius:8px;background:linear-gradient(135deg,#f07a90,#c4304e)}
.crumb{font-size:12px;opacity:.6}
h1{font-size:20px}
.count{margin-left:auto;font-size:12px;opacity:.65}
.card{position:absolute;left:58px;right:58px;top:56px;bottom:56px;border-radius:20px;background:rgba(255,255,255,.06);border:1px solid rgba(255,255,255,.12);overflow:hidden;display:flex;flex-direction:column}
.hero{position:relative;height:178px;flex:none;overflow:hidden;display:flex;align-items:center;justify-content:center;gap:52px}
.hero .bg{position:absolute;inset:0;background-size:cover;background-position:center;filter:blur(14px) brightness(.55);transform:scale(1.2)}
.hero img.off{filter:grayscale(1) brightness(.7);opacity:.6}
.hero img{position:relative;height:152px;border-radius:12px;box-shadow:0 8px 22px rgba(0,0,0,.45)}
.hero .l{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);width:44px;height:44px;border-radius:50%;background:#1c0a10;border:1.5px solid #f07a90;display:flex;align-items:center;justify-content:center}
.hero .w{position:absolute;top:50%;height:0;border-top:1.6px dashed #f07a90;opacity:.8}
.body{padding:6px 26px 22px;flex:1;display:flex;flex-direction:column;align-items:flex-start;justify-content:center;text-align:left}
.t{font-size:18px;font-weight:700}
.d{font-size:11.5px;opacity:.78;line-height:1.45;margin-top:5px}
.row{display:flex;flex-direction:column;align-items:center;gap:5px;margin-top:12px;align-self:stretch}
.btn{display:inline-flex;align-items:center;gap:7px;padding:7px 14px 7px 8px;border-radius:14px;font-size:13px;font-weight:700}
.btn img{width:20px;height:20px}
.go{background:#f07a90;color:#1c0a10}
.done{background:rgba(141,226,154,.16);color:#8de29a;border:1.5px solid #8de29a88;padding:7px 14px}
.upd{background:#f3c75c;color:#1c0a10}
.off-btn{background:rgba(255,255,255,.08);color:rgba(255,255,255,.4);border:1.5px solid rgba(255,255,255,.15)}
.off-btn img{filter:grayscale(1);opacity:.4}
.warn{display:inline-flex;align-items:center;gap:6px;font-size:11.5px;color:#f3c75c}
.size{font-size:11.5px;opacity:.65}
.lock{font-size:11px;opacity:.55}
.dots{position:absolute;bottom:62px;left:0;right:0;display:flex;justify-content:center;gap:6px}
.dots i{width:6px;height:6px;border-radius:3px;background:rgba(255,255,255,.3)}.dots i.on{width:18px;background:#f07a90}
.arrow{position:absolute;top:50%;transform:translateY(-50%);width:30px;height:30px;border-radius:50%;background:rgba(0,0,0,.3);border:1px solid rgba(255,255,255,.15);display:flex;align-items:center;justify-content:center}
.foot{position:absolute;bottom:12px;left:0;right:0;display:flex;justify-content:center}
.bar{display:flex;gap:16px;align-items:center;background:rgba(0,0,0,.35);border:1px solid rgba(255,255,255,.1);border-radius:20px;padding:6px 14px;font-size:12px}
.bar span{display:inline-flex;align-items:center;gap:5px}.bar img{width:19px;height:19px}
.dp{position:relative;width:22px;height:22px}.dp i{position:absolute;background:rgb(72,72,84)}
.dp .v{left:7px;top:0;width:8px;height:22px}.dp .h{top:7px;left:0;width:22px;height:8px}
.dp .a{top:8px;left:0;width:6px;height:6px;background:#f0f0f6}.dp .b{top:8px;right:0;width:6px;height:6px;background:#f0f0f6}
'''

LINK = '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#f07a90" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/></svg>'
CHECK = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#8de29a" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>'
LEFT = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round"><path d="M15 5l-7 7 7 7"/></svg>'
RIGHT = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round"><path d="M9 5l7 7-7 7"/></svg>'

def page(name, idx, total, left, right, title, desc, action, footer_a, own=None):
    global OWN
    saved = OWN
    if own is not None: OWN = own
    dots = ''.join(f'<i class="{"on" if i == idx else ""}"></i>' for i in range(total))
    html = f'''<!DOCTYPE html><html><head><meta charset="utf-8"><style>{CSS}</style></head><body>
<div class="top"><div class="logo"></div><div><div class="crumb">Sistema</div><h1>Melhorias</h1></div><div class="count">{idx+1} de {total}</div></div>
<div class="arrow" style="left:16px">{LEFT}</div><div class="arrow" style="right:16px">{RIGHT}</div>
<div class="card">
  <div class="hero"><div class="bg" style="background-image:url({COV[left]})"></div>
    <div class="w" style="left:40%;right:40%"></div>
    <img class="{'' if left in OWN else 'off'}" src="{COV[left]}"><img class="{'' if right in OWN else 'off'}" src="{COV[right]}"><div class="l">{LINK}</div></div>
  <div class="body"><div class="t">{title}</div><div class="d">{desc}</div><div class="row">{action}</div></div>
</div>
<div class="dots">{dots}</div>
<div class="foot"><div class="bar"><span><div class="dp"><i class="v"></i><i class="h"></i><i class="a"></i><i class="b"></i></div>trocar</span>{footer_a}<span><img src="{B}">voltar</span></div></div>
</body></html>'''
    open(f'/home/user/lb/mel/{name}.html', 'w').write(html)
    OWN = saved

DESC3DS = ('Troque e batalhe com amigos nos Pokémon de 3DS, cada um no seu console. '
           'Atualiza o emulador de 3DS (Pocket Native 0.7.5), liga o modo sem fio e prepara os jogos que você já tem. '
           'Seus saves e os jogos atuais ficam guardados.')

for l,r in [('x','y'),('sun','moon'),('ultra-sun','ultra-moon'),('omega-ruby','alpha-sapphire')]:
    page(f'par-{l}', 0, 3, l, r, 'Pokémon de 3DS com amigos', DESC3DS, f'<span class="btn go"><img src="{A}">Baixar e preparar</span><span class="size">35 MB · uns 10 min</span>', f'<span><img src="{A}">baixar</span>')
page('1-3ds-para-baixar', 0, 3, 'x', 'y', 'Pokémon de 3DS com amigos', DESC3DS,
     f'<span class="btn go"><img src="{A}">Baixar e preparar</span><span class="size">35 MB · uns 10 min</span>',
     f'<span><img src="{A}">baixar</span>')
page('2-3ds-feito', 0, 3, 'x', 'y', 'Pokémon de 3DS com amigos', DESC3DS,
     f'<span class="btn done">{CHECK}&nbsp;Feito · versão 0.7.5</span><span class="lock">Libera de novo quando sair uma versão nova</span>',
     f'<span><img src="{Y}">desfazer</span>')
page('3-3ds-atualizar', 0, 3, 'sun', 'moon', 'Pokémon de 3DS com amigos', DESC3DS,
     f'<span class="btn upd"><img src="{A}">Atualizar para 0.7.6</span><span class="size">36 MB · instalada: 0.7.5</span>',
     f'<span><img src="{A}">atualizar</span><span><img src="{Y}">desfazer</span>')
print('ok')

WARN = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#f3c75c" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l9.5 17h-19z"/><path d="M12 10v4M12 17.5v.5"/></svg>'
page('4-3ds-sem-jogo', 0, 3, 'x', 'y', 'Pokémon de 3DS com amigos', DESC3DS,
     f'<span class="btn off-btn"><img src="{A}">Baixar e preparar</span><span class="warn">{WARN}Você não tem nenhum desses jogos no console</span>',
     '', own=set())
