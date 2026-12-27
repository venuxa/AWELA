"""Sube a Instagram las historias sin link que la duena aprobo, a su hora, y avisa cuando toca subir una con link.
Usa solo la API oficial. Necesita el secreto IG_TOKEN. Nada se publica sin aprobacion."""
import datetime, hashlib, json, os, pathlib, re, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
from zoneinfo import ZoneInfo

AQUI = pathlib.Path(__file__).parent; COLA = AQUI / 'cola.json'; DIR = AQUI / 'cola'
API = ['https://graph.facebook.com/v26.0']  # la clave de Unified Login; si no es de esas, se usa graph.instagram.com
REPO = os.environ.get('GITHUB_REPOSITORY', 'usuario/abuela'); DUENA = REPO.split('/')[0]; TOKEN = os.environ.get('IG_TOKEN', '').strip()
AHORA = datetime.datetime.now(ZoneInfo('America/Santiago')); HOY = AHORA.date().isoformat(); HORA = AHORA.strftime('%H:%M')
LINEA = re.compile(r'^(\d{4}-\d\d-\d\d)-([a-z]+) (dato-([a-z]+)-([01])([bc]?)\.jpg) ([0-9a-f]{16}) (\d{4}-\d\d-\d\d) (\d\d:\d\d)$')

RUTA = re.compile(r'^(\d{4}-\d\d-\d\d)-(ruta[a-j]) (cumple-h\d\d?\.jpg) ([0-9a-f]{16}) (\d{4}-\d\d-\d\d) (\d\d:\d\d)$')  # la ruta del cumpleanos, el dia 1
REEL = re.compile(r'^(\d{4}-\d\d-\d\d)-(reel) (reel-0\.mp4) ([0-9a-f]{16}) (\d{4}-\d\d-\d\d) (\d\d:\d\d)$')  # el reel de datos utiles, a las 17:30


def corre(*a, bien=True):
    return subprocess.run(a, cwd=AQUI, check=bien, capture_output=True).stdout


def gh(*a):
    return corre('gh', *a).decode()


def guarda(d, que):
    COLA.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding='utf-8')
    DIR.mkdir(exist_ok=True); (DIR / '.gitkeep').touch()
    corre('git', 'add', '-A', 'cola.json', 'cola')
    if subprocess.run(['git', 'diff', '--cached', '--quiet'], cwd=AQUI).returncode == 0:
        return
    corre('git', 'commit', '-m', que)
    for i in range(5):
        corre('git', 'pull', '--rebase', '-q', bien=False)
        if subprocess.run(['git', 'push', '-q'], cwd=AQUI).returncode == 0:
            return
        time.sleep(3 + i * 3)
    raise SystemExit('No se pudo guardar la fila: mejor no publicar.')


def imagen(nombre, huella):
    """La imagen exacta que se aprobo, aunque la carpeta ya la haya cambiado."""
    ruta = 'hoy/' + nombre; p = AQUI / ruta
    va = [p.read_bytes()] if p.exists() else []
    for c in corre('git', 'log', '-n', '25', '--format=%H', '--', ruta).decode().split():
        va.append(corre('git', 'show', f'{c}:{ruta}', bien=False))
    return next((x for x in va if hashlib.sha256(x).hexdigest()[:16] == huella), None)


def recibe(d):
    man = (AHORA.date() + datetime.timedelta(days=1)).isoformat()
    for q in json.loads(gh('issue', 'list', '--state', 'open', '--author', DUENA, '--limit', '30', '--json', 'number,title,body,author')):
        if not q['title'].startswith('Aprobadas') or q['author']['login'].lower() != DUENA.lower():
            continue
        van, no = 0, 0
        for s in q['body'].splitlines():
            m, r = LINEA.match(s.strip()), RUTA.match(s.strip()) or REEL.match(s.strip())
            if m:
                f, tipo, img, t2, _, x2, huella, f2, h = m.groups()
            elif r:
                f, tipo, img, huella, f2, h = r.groups(); t2, x2 = tipo, ''
            else:
                continue
            ide = f'{f}-{tipo}'
            if t2 in ('casa', 'zapatillas', 'juegos') or (tipo, f) != (t2 + x2, f2) or f not in (HOY, man) or any(y['id'] == ide for y in d['l']):
                no += 1; continue
            b = imagen(img, huella)
            if not b:
                no += 1; continue
            ex = img.rsplit('.', 1)[1]; DIR.mkdir(exist_ok=True); (DIR / f'{ide}-{huella[:8]}.{ex}').write_bytes(b)
            d['l'].append({'id': ide, 'i': f'cola/{ide}-{huella[:8]}.{ex}', 'f': f, 'h': h, 'e': 'lista'}); van += 1
        guarda(d, 'Historias aprobadas')
        txt = f'Quedaron {van} en la fila.' + (f' {no} no entraron porque ya estaban o cambiaron: apruébalas de nuevo en la carpeta.' if no else '') + ('' if TOKEN else ' Falta conectar Instagram, así que todavía no se publican.')
        gh('issue', 'close', str(q['number']), '--comment', txt)


def pide(ruta, datos=None):
    """Llama a Instagram. La clave va en el encabezado para que no quede en ningun registro."""
    r = urllib.request.Request(API[0] + ruta, data=json.dumps(datos).encode() if datos is not None else None, headers={'Authorization': 'Bearer ' + TOKEN, 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(r, timeout=60) as f:
            return json.loads(f.read())
    except urllib.error.HTTPError as x:
        try:
            m = json.loads(x.read())['error']; m = f'{m.get("code")}: {m.get("message")}'
        except Exception:
            m = f'error {x.code}'
        raise RuntimeError(m.replace(TOKEN, '***')[:200]) from None
    except (urllib.error.URLError, TimeoutError) as x:
        raise RuntimeError('sin respuesta: ' + type(x).__name__) from None


def cuenta():
    """El numero de la cuenta de la Awela. Nunca publica en otra cuenta que tenga la misma clave."""
    l, mal = [], []
    for base, ruta in (('https://graph.facebook.com/v26.0', '/me/assigned_instagram_accounts?fields=id,username'), ('https://graph.instagram.com/v25.0', '/me?fields=user_id,username')):
        API[0] = base
        try:
            q = pide(ruta); l = q['data'] if 'data' in q else [{'id': q['user_id'], 'username': q['username']}]
        except (RuntimeError, KeyError) as x:
            mal.append(str(x)); continue
        for c in l:
            if re.search(r'a(w|bu)ela', c.get('username', ''), re.I):
                return c['id']
        mal.append(f'la clave entra, pero ve {len(l)} cuentas y ninguna es la de la Awela')
    raise RuntimeError(' / '.join(mal))


def avisa(titulo, texto, etiqueta):
    subprocess.run(['gh', 'label', 'create', etiqueta, '--color', 'F4B52E'], cwd=AQUI, capture_output=True)
    gh('issue', 'create', '--title', titulo, '--body', f'@{DUENA} {texto}', '--label', etiqueta)


def sube_reel(yo, p, web):
    """El video se manda entero a Instagram. Si esa via no esta, se le da la direccion publica. El texto viene guardado dentro del video."""
    b = p.read_bytes(); i = b.rfind(b'freeAWELA'); q = json.loads(b[i + 9:].decode())
    if q.get('f') != HOY:
        raise RuntimeError('el reel es de otro dia')
    base = {'media_type': 'REELS', 'caption': q['t'][:2100], 'share_to_feed': True}
    try:
        c = pide(f'/{yo}/media', {**base, 'upload_type': 'resumable'})
        r = urllib.request.Request(c.get('uri') or f'https://rupload.facebook.com/ig-api-upload/v26.0/{c["id"]}', data=b, headers={'Authorization': 'OAuth ' + TOKEN, 'offset': '0', 'file_size': str(len(b)), 'Content-Type': 'application/octet-stream'})
        with urllib.request.urlopen(r, timeout=180) as f:
            if json.loads(f.read()).get('success'):
                return c['id']
    except (RuntimeError, OSError, KeyError, ValueError) as e:
        print('El envio directo no resulto:', type(e).__name__)
    return pide(f'/{yo}/media', {**base, 'video_url': web})['id']


def publica(d):
    for x in d['l']:
        if x['e'] == 'enviando':
            x['e'] = 'revisar'
        elif x['e'] == 'lista' and x['f'] < HOY:
            x['e'] = 'vencida'
    toca = [x for x in d['l'] if x['e'] == 'lista' and x['f'] == HOY and x['h'] <= HORA]
    if not toca or not TOKEN:
        return
    try:
        yo = cuenta()
    except Exception as e:
        if d.get('mal') != HOY:
            d['mal'] = HOY; avisa('La Awela no pudo entrar a Instagram', f'Las historias aprobadas siguen en la fila. Lo más probable es que haya que renovar la clave. Instagram dijo: {e}', 'problema')
        return
    d.pop('mal', None)
    for x in toca:
        try:
            base = f'https://raw.githubusercontent.com/{REPO}/{corre("git", "rev-parse", "HEAD").decode().strip()}/'
            reel = x['i'].endswith('.mp4')
            c = sube_reel(yo, AQUI / x['i'], base + x['i']) if reel else pide(f'/{yo}/media', {'image_url': base + x['i'], 'media_type': 'STORIES'})['id']
            for _ in range(48 if reel else 12):
                e = pide(f'/{c}?fields=status_code').get('status_code')
                if e in ('FINISHED', 'ERROR', 'EXPIRED'):
                    break
                time.sleep(5)
            if e != 'FINISHED':
                raise RuntimeError('Instagram no pudo preparar ' + ('el reel' if reel else 'la imagen'))
            # se anota antes de publicar: si algo se corta, nunca se sube dos veces
            x['e'] = 'enviando'; guarda(d, 'Subiendo una historia')
        except RuntimeError as err:
            x['n'] = x.get('n', 0) + 1
            if x['n'] >= 3:
                x['e'] = 'fallo'; avisa('Una historia no se pudo subir', f'{x["id"]}: {err}', 'problema')
            guarda(d, 'Historia con problema'); continue
        try:
            x['m'] = pide(f'/{yo}/media_publish', {'creation_id': c}).get('id'); x['e'] = 'publicada'
        except Exception as err:
            x['e'] = 'revisar'; avisa('Revisa una historia en Instagram', f'No quedó claro si {x["id"]} se subió. Mírala en la cuenta antes de subirla a mano. {err}', 'problema')
        guarda(d, 'Historia publicada')


def mide(d):
    """Seguidores del dia y cuanta gente vio cada historia, para la pestana Marketing. Si Instagram no lo entrega, no pasa nada."""
    if not TOKEN:
        return
    try:
        n = pide(f'/{cuenta()}?fields=followers_count').get('followers_count')
        if isinstance(n, int):
            d['seg'] = dict(sorted({**d.get('seg', {}), HOY: n}.items())[-120:]); d['segh'] = f'{HOY} {HORA}'
    except Exception as e:
        print('Sin seguidores:', str(e)[:120])
    for x in d['l']:
        if x['e'] == 'publicada' and x.get('m') and x['f'] >= (AHORA.date() - datetime.timedelta(days=1)).isoformat():
            try:
                x['al'] = pide(f'/{x["m"]}/insights?metric=reach')['data'][0]['values'][0]['value']
            except Exception as e:
                print('Sin alcance:', str(e)[:120])
    alc = {f: v for f, v in d.get('alc', {}).items() if f != HOY and not any(x['f'] == f and 'al' in x for x in d['l'])}
    for x in d['l']:
        if 'al' in x:
            alc.setdefault(x['f'], {}).setdefault(x['h'], []).append(x['al'])
    d['alc'] = dict(sorted(alc.items())[-60:])


def con_link(d):
    """Las que llevan link las sube la persona: se le avisa a la hora, con el link listo."""
    p = AQUI / 'hoy' / 'links.json'; q = json.loads(p.read_text(encoding='utf-8')) if p.exists() else {}
    ofs = q.get('l', []) if q.get('f') == HOY else []; ya = d.setdefault('avisos', [])
    for h in ('12:30', '19:30', '21:00'):
        l = [o for o in ofs if o['h'] == h]
        k = f'{HOY} {h}'; tarde = (AHORA - datetime.timedelta(minutes=90)).strftime('%H:%M')
        if not l or k in ya or not (tarde <= h <= HORA):
            continue
        web = f'https://{DUENA}.github.io/{REPO.split("/")[1]}/hoy/'
        avisa('Toca subir una historia con link', 'súbela a mano, con el sticker de enlace. Links de hoy a esta hora:\n\n' + '\n'.join(f'- {o["n"]}, {o["p"]}: {o["u"]}' for o in l) + f'\n\nLa imagen está en {web}', 'con-link')
        ya.append(k)
    d['avisos'] = ya[-6:]


def main():
    d = json.loads(COLA.read_text(encoding='utf-8')) if COLA.exists() else {'l': []}
    d['ig'] = bool(TOKEN)
    h = d.setdefault('hist', {})
    vie = (AHORA.date() - datetime.timedelta(days=3)).isoformat(); d['l'] = [x for x in d['l'] if x['f'] >= vie]; hay = {x['i'] for x in d['l']}
    for p in [*DIR.glob('*.jpg'), *DIR.glob('*.mp4')] if DIR.exists() else []:
        if f'cola/{p.name}' not in hay:
            p.unlink()
    if TOKEN and os.environ.get('GITHUB_EVENT_NAME') == 'workflow_dispatch':
        try:
            print('Cuenta encontrada, cupo:', pide(f'/{cuenta()}/content_publishing_limit?fields=quota_usage,config').get('data'), API[0])
        except RuntimeError as x:
            print('PRUEBA DE CONEXION:', x)
    recibe(d); publica(d); con_link(d); mide(d)
    for f in {x['f'] for x in d['l']}:
        n = sum(x['e'] == 'publicada' for x in d['l'] if x['f'] == f)
        if n:
            h[f] = n
    d['hist'] = dict(sorted(h.items())[-30:])
    guarda(d, 'Fila de historias')
    print({e: sum(x['e'] == e for x in d['l']) for e in {x['e'] for x in d['l']}} or 'Fila vacía', 'Instagram conectado' if TOKEN else 'Sin clave de Instagram')


if __name__ == '__main__':
    main()
