"""Awela Datitos: busca ofertas, dibuja las boletas y arma la pagina del dia.

  python abuela.py            busca 3 ofertas nuevas en AliExpress y rehace todo
  python abuela.py formulario agrega la oferta de Mercado Libre que llego por el formulario

Claves (secretos de GitHub): ALI_KEY, ALI_SECRET, ALI_TRACKING, GEMINI_KEY
"""
import base64, datetime, hashlib, html, json, math, os, pathlib, re, sys, time, urllib.parse, urllib.request, urllib.robotparser
from zoneinfo import ZoneInfo

AQUI = pathlib.Path(__file__).parent
DATOS = AQUI / 'datos.json'
HOY = os.environ.get('FECHA') or datetime.datetime.now(ZoneInfo('America/Santiago')).date().isoformat()
POR_DIA = 3
MIN_DESC, MAX_DESC = 20, 75      # descuentos mas altos suelen ser precios "antes" inflados
MIN_NOTA, MIN_VENTAS = 92, 50
IVA = 1.19
# Que se busca cada dia (rota). En ingles porque AliExpress responde mejor.
BUSQUEDAS = ['kitchen organizer', 'table lamp', 'bathroom storage', 'bedding set', 'cushion cover', 'closet organizer',
             'wall shelf', 'curtain', 'led night light', 'laundry basket', 'vase decoration', 'coffee mug set',
             'shoe rack', 'blanket throw', 'wall clock', 'food storage container', 'rug living room', 'drawer organizer']


def pedir(url, datos=None, espera=40):
    r = urllib.request.Request(url, data=datos, headers={'User-Agent': 'Mozilla/5.0 (awela-datitos)'})
    with urllib.request.urlopen(r, timeout=espera) as f:
        return f.read(), f.headers.get('Content-Type', '')


# ---------------------------------------------------------------- AliExpress
def ali(metodo, **extra):
    clave, secreto = os.environ['ALI_KEY'], os.environ['ALI_SECRET']
    p = {'app_key': clave, 'method': metodo, 'format': 'json', 'v': '2.0', 'sign_method': 'md5',
         'timestamp': str(int(time.time() * 1000)), **{k: str(v) for k, v in extra.items()}}
    p['sign'] = hashlib.md5((secreto + ''.join(k + p[k] for k in sorted(p)) + secreto).encode()).hexdigest().upper()
    crudo, _ = pedir('https://api-sg.aliexpress.com/sync', urllib.parse.urlencode(p).encode())
    d = json.loads(crudo)
    if 'error_response' in d:
        e = d['error_response']
        raise RuntimeError(f"AliExpress rechazo el pedido: {e.get('code')} {e.get('msg')} {e.get('sub_msg', '')}")
    r = next(iter(d.values())).get('resp_result', {})
    if int(r.get('resp_code', 0)) != 200:
        print('  AliExpress sin resultados:', r.get('resp_code'), r.get('resp_msg'))
        return []
    return ((r.get('result') or {}).get('products') or {}).get('product') or []


def dolar():
    d = json.loads(pedir('https://mindicador.cl/api/dolar')[0])
    v = float(d['serie'][0]['valor'])
    if not 400 < v < 2500:
        raise RuntimeError(f'Valor del dolar raro: {v}')
    return v


def num(x):
    m = re.search(r'\d+(?:\.\d+)?', str(x or ''))
    return float(m.group()) if m else 0


def a_oferta(p, usd):
    """Pasa un producto de AliExpress a oferta. None si no cumple."""
    ahora, antes = num(p.get('target_sale_price')), num(p.get('target_original_price'))
    if not (ahora and antes and p.get('promotion_link') and p.get('product_main_image_url')):
        return None
    desc = (1 - ahora / antes) * 100
    if not MIN_DESC <= desc <= MAX_DESC or ahora > 480:
        return None
    if num(p.get('evaluate_rate')) < MIN_NOTA or num(p.get('lastest_volume')) < MIN_VENTAS:
        return None
    clp = lambda v: int(math.ceil(v * usd * IVA / 100) * 100)
    return {'id': 'ali-' + str(p['product_id']), 'tienda': 'AliExpress', 'nombre': str(p['product_title']).strip(),
            'antes': clp(antes), 'ahora': clp(ahora), 'aprox': True, 'link': p['promotion_link'],
            'foto': p['product_main_image_url'], 'fecha': HOY}


def buscar_ali(vistos):
    usd = dolar()
    dia = datetime.date.fromisoformat(HOY).toordinal()
    salen = []
    for i in range(len(BUSQUEDAS)):
        if len(salen) >= POR_DIA:
            break
        q = BUSQUEDAS[(dia * POR_DIA + i) % len(BUSQUEDAS)]
        ops = dict(keywords=q, page_size=50, page_no=1, target_currency='USD', target_language='ES', ship_to_country='CL',
                   tracking_id=os.environ['ALI_TRACKING'], sort='LAST_VOLUME_DESC')
        ps = ali('aliexpress.affiliate.hotproduct.query', **ops) or ali('aliexpress.affiliate.product.query', **ops)
        buenas = [o for o in (a_oferta(p, usd) for p in ps) if o and o['id'] not in vistos]
        print(f'  {q}: {len(ps)} productos, {len(buenas)} sirven')
        if buenas:
            salen.append(buenas[0])
            vistos.add(buenas[0]['id'])
        time.sleep(1)
    return salen


# ---------------------------------------------------------------- Formulario de Mercado Libre
def pesos(s):
    d = re.sub(r'\D', '', re.sub(r'[.,]\d{1,2}$', '', s.strip()))
    if not d:
        raise ValueError(f'No entendi el precio "{s}"')
    return int(d)


def leer_formulario():
    ev = json.loads(pathlib.Path(os.environ['GITHUB_EVENT_PATH']).read_text())
    if ev['issue']['user']['login'] != ev['repository']['owner']['login']:
        raise ValueError('Solo quien es dueno del repositorio puede agregar ofertas')
    partes = re.split(r'^### (.+?)\s*$', ev['issue']['body'] or '', flags=re.M)
    c = {k.strip().lower(): v.strip() for k, v in zip(partes[1::2], partes[2::2])}
    link = re.search(r'https://[^\s)>"]+', c['link de afiliado'])
    foto = re.search(r'https://[^\s)>"]+', c['foto'])
    if not link or not foto:
        raise ValueError('Falta el link o la foto')
    host = urllib.parse.urlparse(link.group()).hostname or ''
    if not re.search(r'(^|\.)(mercadolibre\.(cl|com)|meli\.la)$', host):
        raise ValueError('El link no es de Mercado Libre')
    if urllib.parse.urlparse(foto.group()).hostname not in ('github.com', 'user-images.githubusercontent.com'):
        raise ValueError('Sube la foto al formulario en vez de pegar un link')
    antes, ahora = pesos(c['precio antes']), pesos(c['precio ahora'])
    if ahora >= antes:
        raise ValueError('El precio de ahora tiene que ser menor que el de antes')
    return {'id': f"ml-{ev['issue']['number']}", 'tienda': 'Mercado Libre', 'nombre': c['producto'], 'antes': antes,
            'ahora': ahora, 'aprox': False, 'link': link.group(), 'foto': foto.group(), 'fecha': HOY}


# ---------------------------------------------------------------- Dibujo
INK, RJ, GO, CR, TE, TO, ABRIGO = '#1B1B1F', '#C3132E', '#F4B52E', '#FFF9EC', '#17806F', '#0F5F52', '#552F20'
ROSA, ROSA2 = '#F4A3BF', '#EB86AA'
ABUELA = """<path d="M80 1250 C70 1000 110 850 250 780 C310 750 370 730 420 712 L580 712 C630 730 690 750 750 780 C890 850 930 1000 920 1250Z" fill="#552F20" stroke="#24102B" stroke-width="14" stroke-linecap="round" stroke-linejoin="round" /><path d="M428 560 L424 730 C450 790 550 790 576 730 L572 560Z" fill="#DFA483" stroke="#24102B" stroke-width="14" stroke-linecap="round" stroke-linejoin="round" /><path d="M356 402 C320 384 306 430 324 462 C334 480 350 480 360 470Z" fill="#F3C6A6" stroke="#24102B" stroke-width="12" stroke-linecap="round" stroke-linejoin="round" /><path d="M644 402 C680 384 694 430 676 462 C666 480 650 480 640 470Z" fill="#F3C6A6" stroke="#24102B" stroke-width="12" stroke-linecap="round" stroke-linejoin="round" /><path d="M352 340 C340 450 354 540 404 590 C446 640 554 640 596 590 C646 540 660 450 648 340 C630 220 570 190 480 190 C420 190 370 220 352 340Z" fill="#F3C6A6" stroke="#24102B" stroke-width="14" stroke-linecap="round" stroke-linejoin="round" /><path d="M307 406 A51 51 0 0 1 255 330 A48 48 0 0 1 254 244 A51 51 0 0 1 301 167 A58 58 0 0 1 390 113 A63 63 0 0 1 500 94 A63 63 0 0 1 610 113 A58 58 0 0 1 699 167 A51 51 0 0 1 746 244 A48 48 0 0 1 745 330 A51 51 0 0 1 693 406 C690 452 660 446 652 420 C660 380 656 338 640 300 C612 306 584 292 572 268 C540 290 492 284 470 256 C442 286 398 296 362 300 C344 338 340 380 348 420 C340 446 312 452 307 406Z" fill="#DAD6DE" stroke="#24102B" stroke-width="14" stroke-linecap="round" stroke-linejoin="round" /><path d="M470 256 C440 200 372 190 330 236 C306 266 304 300 318 326" fill="none" stroke="#24102B" stroke-width="11" stroke-linecap="round" stroke-linejoin="round" /><path d="M470 256 C470 190 540 150 604 176 C650 196 672 236 664 276" fill="none" stroke="#24102B" stroke-width="11" stroke-linecap="round" stroke-linejoin="round" /><path d="M572 268 C576 236 612 226 636 246" fill="none" stroke="#24102B" stroke-width="11" stroke-linecap="round" stroke-linejoin="round" /><path d="M400 226 C372 232 350 254 346 280" fill="none" stroke="#9C95A6" stroke-width="10" stroke-linecap="round" stroke-linejoin="round" /><path d="M510 226 C530 196 574 190 606 208" fill="none" stroke="#9C95A6" stroke-width="10" stroke-linecap="round" stroke-linejoin="round" /><path d="M300 214 C326 168 378 144 424 152" fill="none" stroke="#9C95A6" stroke-width="10" stroke-linecap="round" stroke-linejoin="round" /><path d="M470 134 C540 112 620 126 664 166" fill="none" stroke="#9C95A6" stroke-width="10" stroke-linecap="round" stroke-linejoin="round" /><path d="M706 230 C722 262 724 300 712 334" fill="none" stroke="#9C95A6" stroke-width="10" stroke-linecap="round" stroke-linejoin="round" /><path d="M282 290 C276 322 282 352 296 378" fill="none" stroke="#9C95A6" stroke-width="10" stroke-linecap="round" stroke-linejoin="round" /><path d="M688 316 C696 344 692 372 682 396" fill="none" stroke="#9C95A6" stroke-width="10" stroke-linecap="round" stroke-linejoin="round" /><path d="M440 178 C456 160 478 150 500 148" fill="none" stroke="#D8B36A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M520 250 C536 222 566 216 590 226" fill="none" stroke="#D8B36A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M322 392 C312 366 312 350 316 340" fill="none" stroke="#D8B36A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M690 196 C704 208 712 220 716 232" fill="none" stroke="#D8B36A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M336 372 L352 392 M664 372 L648 392" fill="none" stroke="#FFF4E3" stroke-width="16" stroke-linecap="round" stroke-linejoin="round" /><path d="M352 372 C390 354 456 358 484 374 C492 430 474 486 420 486 C368 486 346 440 352 372Z" fill="#24102B" stroke="#FFF4E3" stroke-width="18" stroke-linecap="round" stroke-linejoin="round" /><path d="M648 372 C610 354 544 358 516 374 C508 430 526 486 580 486 C632 486 654 440 648 372Z" fill="#24102B" stroke="#FFF4E3" stroke-width="18" stroke-linecap="round" stroke-linejoin="round" /><path d="M484 386 Q500 376 516 386" fill="none" stroke="#FFF4E3" stroke-width="16" stroke-linecap="round" stroke-linejoin="round" /><path d="M376 396 L404 382 M384 424 L436 388" fill="none" stroke="#8C7BA0" stroke-width="11" stroke-linecap="round" stroke-linejoin="round" /><path d="M548 396 L576 382 M556 424 L608 388" fill="none" stroke="#8C7BA0" stroke-width="11" stroke-linecap="round" stroke-linejoin="round" /><path d="M343 363 C390 342 460 346 492 364 M657 363 C610 342 540 346 508 364" fill="none" stroke="#24102B" stroke-width="6" stroke-linecap="round" stroke-linejoin="round" /><path d="M392 326 Q424 306 456 318 M546 312 Q584 292 618 322" fill="none" stroke="#24102B" stroke-width="12" stroke-linecap="round" stroke-linejoin="round" /><path d="M506 470 Q524 508 498 518 Q490 520 484 514" fill="none" stroke="#24102B" stroke-width="11" stroke-linecap="round" stroke-linejoin="round" /><path d="M438 548 Q470 550 488 542 Q500 549 512 542 Q530 550 562 548 Q542 590 500 590 Q458 590 438 548Z" fill="#D2203C" stroke="#24102B" stroke-width="8" stroke-linecap="round" stroke-linejoin="round" /><path d="M432 543 Q500 580 568 543" fill="none" stroke="#24102B" stroke-width="7" stroke-linecap="round" stroke-linejoin="round" /><path d="M424 526 Q408 542 412 564" fill="none" stroke="#BF7C5C" stroke-width="6" stroke-linecap="round" stroke-linejoin="round" /><path d="M576 526 Q592 542 588 564" fill="none" stroke="#BF7C5C" stroke-width="6" stroke-linecap="round" stroke-linejoin="round" /><path d="M378 502 Q388 510 402 510" fill="none" stroke="#BF7C5C" stroke-width="6" stroke-linecap="round" stroke-linejoin="round" /><path d="M622 498 Q612 508 598 508" fill="none" stroke="#BF7C5C" stroke-width="6" stroke-linecap="round" stroke-linejoin="round" /><path d="M328 480 V540" fill="none" stroke="#24102B" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><circle cx="328" cy="474" r="13" fill="#F4B52E" stroke="#24102B" stroke-width="9"/><circle cx="328" cy="508" r="10" fill="#F4B52E" stroke="#24102B" stroke-width="8"/><path d="M328 528 C336 548 352 562 352 582 C352 614 304 614 304 582 C304 562 320 548 328 528Z" fill="#FFF4E3" stroke="#24102B" stroke-width="10" stroke-linecap="round" stroke-linejoin="round" /><path d="M672 480 V540" fill="none" stroke="#24102B" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><circle cx="672" cy="474" r="13" fill="#F4B52E" stroke="#24102B" stroke-width="9"/><circle cx="672" cy="508" r="10" fill="#F4B52E" stroke="#24102B" stroke-width="8"/><path d="M672 528 C680 548 696 562 696 582 C696 614 648 614 648 582 C648 562 664 548 672 528Z" fill="#FFF4E3" stroke="#24102B" stroke-width="10" stroke-linecap="round" stroke-linejoin="round" /><path d="M400 690 L500 1108 L600 690 C566 742 434 742 400 690Z" fill="#2447C8" stroke="#24102B" stroke-width="14" stroke-linecap="round" stroke-linejoin="round" /><path d="M500 900 V1040" fill="none" stroke="#17308F" stroke-width="8" stroke-linecap="round" stroke-linejoin="round" /><circle cx="416" cy="694" r="17" fill="#F4B52E" stroke="#24102B" stroke-width="8"/><circle cx="437" cy="732" r="17" fill="#F4B52E" stroke="#24102B" stroke-width="8"/><circle cx="458" cy="758" r="17" fill="#F4B52E" stroke="#24102B" stroke-width="8"/><circle cx="479" cy="775" r="17" fill="#F4B52E" stroke="#24102B" stroke-width="8"/><circle cx="500" cy="780" r="17" fill="#F4B52E" stroke="#24102B" stroke-width="8"/><circle cx="521" cy="775" r="17" fill="#F4B52E" stroke="#24102B" stroke-width="8"/><circle cx="542" cy="758" r="17" fill="#F4B52E" stroke="#24102B" stroke-width="8"/><circle cx="563" cy="732" r="17" fill="#F4B52E" stroke="#24102B" stroke-width="8"/><circle cx="584" cy="694" r="17" fill="#F4B52E" stroke="#24102B" stroke-width="8"/><circle cx="456" cy="812" r="17" fill="#1FA396" stroke="#24102B" stroke-width="9"/><circle cx="450.9" cy="806.9" r="4" fill="#FFF4E3"/><circle cx="544" cy="812" r="17" fill="#1FA396" stroke="#24102B" stroke-width="9"/><circle cx="538.9" cy="806.9" r="4" fill="#FFF4E3"/><circle cx="500" cy="824" r="20" fill="#1FA396" stroke="#24102B" stroke-width="9"/><circle cx="494.0" cy="818.0" r="4" fill="#FFF4E3"/><circle cx="500" cy="880" r="24" fill="#1FA396" stroke="#24102B" stroke-width="9"/><circle cx="492.8" cy="872.8" r="4" fill="#FFF4E3"/><path d="M596 654 Q624 675 647 660 L645 639 Q668 676 694 664 L696 636 Q713 667 741 664 L748 644 Q754 687 783 688 L797 663 Q799 698 825 706 L840 691 Q827 732 852 744 L875 727 Q859 758 878 777 L899 770 Q865 797 879 821 L908 820 Q877 831 881 852 L901 858 Q860 856 859 880 L883 895 Q849 891 840 914 L854 930 Q813 915 800 940 L816 964 Q782 953 763 975 L772 995 Q732 973 711 996 L721 1023 Q688 1008 663 1028 L668 1049 Q631 1023 605 1044 L612 1072 Q580 1053 553 1070 L555 1092 Q522 1062 496 1080 L500 1108 L500 1108 L504 1072 L510 1034 L518 993 L526 952 L536 909 L546 866 L556 823 L567 779 L577 736 L587 695 L596 654Z" fill="#A66A40" stroke="#24102B" stroke-width="14" stroke-linecap="round" stroke-linejoin="round" /><path d="M650 676 Q672 680 678 694" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M720 690 Q746 694 752 708" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M796 726 Q822 730 828 746" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M616 730 Q635 736 640 762" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M688 748 Q712 753 718 774" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M764 780 Q790 784 796 802" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M844 800 Q865 804 870 818" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M600 810 Q619 816 624 842" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M664 824 Q688 830 694 852" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M738 850 Q764 855 770 874" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M816 868 Q838 872 844 886" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M580 890 Q598 896 602 922" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M644 906 Q668 911 674 932" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M716 926 Q740 930 746 946" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M558 970 Q574 976 578 1000" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M624 984 Q645 988 650 1006" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M534 1040 Q550 1044 554 1060" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M404 654 Q376 675 353 660 L355 639 Q332 676 306 664 L304 636 Q287 667 259 664 L252 644 Q246 687 217 688 L203 663 Q201 698 175 706 L160 691 Q173 732 148 744 L125 727 Q141 758 122 777 L101 770 Q135 797 121 821 L92 820 Q123 831 119 852 L99 858 Q140 856 141 880 L117 895 Q151 891 160 914 L146 930 Q187 915 200 940 L184 964 Q218 953 237 975 L228 995 Q268 973 289 996 L279 1023 Q312 1008 337 1028 L332 1049 Q369 1023 395 1044 L388 1072 Q420 1053 447 1070 L445 1092 Q478 1062 504 1080 L500 1108 L500 1108 L496 1072 L490 1034 L482 993 L474 952 L464 909 L454 866 L444 823 L433 779 L423 736 L413 695 L404 654Z" fill="#A66A40" stroke="#24102B" stroke-width="14" stroke-linecap="round" stroke-linejoin="round" /><path d="M350 676 Q328 680 322 694" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M280 690 Q254 694 248 708" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M204 726 Q178 730 172 746" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M384 730 Q365 736 360 762" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M312 748 Q288 753 282 774" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M236 780 Q210 784 204 802" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M156 800 Q135 804 130 818" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M400 810 Q381 816 376 842" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M336 824 Q312 830 306 852" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M262 850 Q236 855 230 874" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M184 868 Q162 872 156 886" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M420 890 Q402 896 398 922" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M356 906 Q332 911 326 932" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M284 926 Q260 930 254 946" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M442 970 Q426 976 422 1000" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M376 984 Q355 988 350 1006" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><path d="M466 1040 Q450 1044 446 1060" fill="none" stroke="#74432A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" /><g transform="translate(700 800) rotate(10) scale(.9)"><path d="M0 0 L54 44 V128 Q54 144 38 144 H-38 Q-54 144 -54 128 V44Z" fill="#F4B52E" stroke="#24102B" stroke-width="16" stroke-linecap="round" stroke-linejoin="round" /><circle cx="0" cy="42" r="10" fill="#24102B"/><path d="M22 70 L-22 122" fill="none" stroke="#24102B" stroke-width="12" stroke-linecap="round" stroke-linejoin="round" /><circle cx="-22" cy="80" r="11" fill="none" stroke="#24102B" stroke-width="10"/><circle cx="22" cy="114" r="11" fill="none" stroke="#24102B" stroke-width="10"/></g>"""
LETRA = "@import url('https://fonts.googleapis.com/css2?family=Space+Mono:wght@400;700&display=block');"
MONO = "'Space Mono', monospace"
clp = lambda v: '$' + f'{v:,}'.replace(',', '.')


def t(s, x, y, z, c=INK, a='start', ancho=None, negrita=True):
    lim = f' textLength="{ancho}" lengthAdjust="spacingAndGlyphs"' if ancho else ''
    return f'<text x="{x:.0f}" y="{y:.0f}" font-size="{z:.0f}" fill="{c}" font-family="{MONO}" text-anchor="{a}" font-weight="{700 if negrita else 400}"{lim}>{html.escape(str(s))}</text>'


def flor(x, y, d):
    return (f'<g transform="translate({x} {y})" fill="{d}">' + ''.join(f'<ellipse cy="-22" rx="13" ry="20" transform="rotate({a})"/>' for a in range(0, 360, 72))
            + f'<path d="M-4 34 C-6 60 4 74 0 96 M0 62 C-26 60 -34 46 -36 34 M0 76 C24 72 34 60 36 48" stroke="{d}" stroke-width="8" fill="none" stroke-linecap="round"/></g>')


def fondo(W, H, c=ROSA, d=ROSA2):
    o = f'<rect width="{W}" height="{H}" fill="{c}"/>'
    for i in range(0, W // 180 + 1, 2):
        o += f'<rect x="{i*180}" width="180" height="{H}" fill="{d}" opacity=".35"/>'
    return o + ''.join(flor(i * 180 + 90, j * 220 + (110 if i % 2 else 0), d) for i in range(W // 180 + 1) for j in range(H // 220 + 2))


def sello(x, y, w):
    o = f'<svg x="{x}" y="{y}" width="{w}" height="{w}" viewBox="0 0 1000 1000">'
    for q, f in ((62, INK), (48, CR)):
        o += ''.join(f'<circle cx="{500+430*math.cos(math.tau*i/24):.0f}" cy="{500+430*math.sin(math.tau*i/24):.0f}" r="{q}" fill="{f}"/>' for i in range(24)) + f'<circle cx="500" cy="500" r="440" fill="{f}"/>'
    return o + f'<circle cx="500" cy="500" r="392" fill="{GO}" stroke="{RJ}" stroke-width="22"/><clipPath id="s"><circle cx="500" cy="500" r="381"/></clipPath><g clip-path="url(#s)"><g transform="translate(108 100) scale(.8)"><g transform="translate(74 14) scale(.85)">{ABUELA}</g></g></g></svg>'


def papel(x0, x1, y0, y1):
    k = round((x1 - x0) / 40); z = (x1 - x0) / k; d = f'M{x0} {y0} '
    for i in range(k):
        d += f'L{x0+(i+.5)*z:.0f} {y0-24} L{x0+(i+1)*z:.0f} {y0} '
    d += f'L{x1} {y1} '
    for i in range(k):
        d += f'L{x1-(i+.5)*z:.0f} {y1+24} L{x1-(i+1)*z:.0f} {y1} '
    return f'<path d="{d}Z" opacity=".25" transform="translate(14 18)"/><path d="{d}Z" fill="#FFFEFA"/>'


raya = lambda a, b, y: f'<path d="M{a} {y} H{b}" stroke="{INK}" stroke-width="5" stroke-dasharray="16 12"/>'


def renglones(s, n, maximo=2):
    """Corta el nombre en palabras enteras: hasta `maximo` renglones de `n` letras."""
    sale, act = [], ''
    for p in re.sub(r'\s+', ' ', s).strip().upper().split(' '):
        if len(act) + len(p) + bool(act) <= n:
            act = (act + ' ' + p).strip()
        else:
            if act:
                sale.append(act)
            act = p[:n]
            if len(sale) == maximo:
                break
    if act and len(sale) < maximo:
        sale.append(act)
    while sale and re.search(r'(^| )(DE|DEL|LA|EL|LOS|LAS|PARA|CON|Y|EN|A|POR|SIN|UN|UNA|O),?$', sale[-1]):
        sale[-1] = sale[-1].rsplit(' ', 1)[0] if ' ' in sale[-1] else ''
        if not sale[-1]:
            sale.pop()
    return [r.rstrip(' ,.-') for r in sale] or ['OFERTA']


def boleta(of, x0, x1, y0, alto_foto):
    a, b = x0 + 42, x1 - 42; y = y0 + 50; c = (a + b) / 2
    noms = renglones(of['nombre'], int((b - a) / 27))
    fh = alto_foto - 52 * (len(noms) - 1)
    o = papel(x0, x1, y0, y0 + 50 + alto_foto + 490)
    o += f'<rect x="{a}" y="{y}" width="{b-a}" height="{fh}" fill="#fff"/><image href="{of["_foto"]}" x="{a}" y="{y}" width="{b-a}" height="{fh}" preserveAspectRatio="xMidYMid {"meet" if of.get("entera", True) else "slice"}"/><rect x="{a}" y="{y}" width="{b-a}" height="{fh}" fill="none" stroke="#E4DFD6" stroke-width="4"/>'
    y += fh
    for i, r in enumerate(noms):
        o += t(r, a, y + 68 + i * 52, 44)
    y += 52 * (len(noms) - 1)
    pc = round((1 - of['ahora'] / of['antes']) * 100)
    o += t('ANTES', a, y + 136, 40) + t(clp(of['antes']), b, y + 136, 40, a='end')
    o += t(f'DESCUENTO {pc}%', a, y + 192, 40, '#D21F4B') + t('-' + clp(of['antes'] - of['ahora']), b, y + 192, 40, '#D21F4B', 'end')
    tot = clp(of['ahora'])
    o += raya(a, b, y + 222) + t('TOTAL APROX.' if of['aprox'] else 'TOTAL', a, y + 280, 44)
    o += t(tot, c, y + 410, min(152, (b - a) / len(tot) / .6), a='middle')
    pie = of['tienda'] + (' · con IVA, sin envío' if of['aprox'] else '')
    return o + t('Publicidad · link de afiliado', a, y + 446, 25, negrita=False) + t(pie, a, y + 478, 25, negrita=False)


def living(H, x, y, k):
    e = f'stroke="{INK}" stroke-width="12" stroke-linejoin="round"'; X = lambda v: x + k * v; Y = lambda v: y + k * v
    o = f'<path d="M{X(60)} {H+20} V{Y(420)} C{X(40)} {Y(250)} {X(150)} {Y(200)} {X(250)} {Y(190)} Q{X(500)} {Y(110)} {X(750)} {Y(190)} C{X(850)} {Y(200)} {X(960)} {Y(250)} {X(940)} {Y(420)} V{H+20}Z" fill="{TE}" {e}/>'
    o += ''.join(f'<circle cx="{X(u)}" cy="{Y(v)}" r="{13*k}" fill="{TO}"/>' for u, v in ((150, 330), (850, 330), (120, 480), (880, 480), (230, 250), (770, 250)))
    o += f'<svg x="{x}" y="{y}" width="{1000*k}" height="{1000*k}" viewBox="0 0 1000 1000" overflow="visible"><g transform="translate(74 14) scale(.85)">{ABUELA}</g></svg>'
    o += f'<rect x="{X(142)}" y="{Y(990)}" width="{k*714}" height="{H}" fill="{ABRIGO}" {e}/><rect x="{X(142)+7}" y="{Y(970)}" width="{k*714-14}" height="{60*k}" fill="{ABRIGO}"/>'
    for s in (-1, 1):
        cx, w, yy = X(500 + s * 430), 190 * k, Y(860)
        o += f'<path d="M{cx-w/2} {H+20} V{yy+w/2} A{w/2} {w/2} 0 0 1 {cx+w/2} {yy+w/2} V{H+20}Z" fill="{TE}" {e}/><circle cx="{cx}" cy="{yy+w/2}" r="{w*.24}" fill="{TO}"/>'
    return o


def letrero(y, lineas, abajo, g):
    z, w = 112, 780; h = 150 + len(lineas) * z * 1.12; x0 = 150
    o = f'<g transform="rotate({g} 540 {y+h/2})">' + papel(x0, x0 + w, y, y + h)
    o += ''.join(t(s, 540, y + 40 + z * (.85 + i * 1.12), z, a='middle') for i, s in enumerate(lineas))
    return o + raya(x0 + 42, x0 + w - 42, y + h - 92) + t(abajo, 540, y + h - 34, 42, '#D21F4B', 'middle') + '</g>'


historia = lambda of: (1080, 1920, fondo(1080, 1920) + boleta(of, 110, 970, 250, 740) + sello(770, 180, 280))
lamina = lambda of: (1080, 1350, fondo(1080, 1350) + boleta(of, 150, 930, 90, 600) + sello(770, 30, 270))
portada = lambda: (1080, 1350, fondo(1080, 1350) + living(1350, 140, 20, .8) + letrero(870, ['DATOS', 'DE HOY'], 'para la casa', -3))
cierre = lambda: (1080, 1350, fondo(1080, 1350) + living(1350, 140, 20, .8) + letrero(870, ['GUARDE', 'EL DATO'], 'para la casa', 3))


def foto(url):
    datos, tipo = pedir(url)
    tipo = tipo.split(';')[0]
    if not tipo.startswith('image/'):
        tipo = {b'\xff\xd8': 'image/jpeg', b'\x89P': 'image/png', b'RI': 'image/webp'}.get(datos[:2], '')
    if not tipo:
        raise ValueError('El archivo de la foto no es una imagen')
    return f'data:{tipo};base64,' + base64.b64encode(datos).decode()


def fotografiar(trabajos):
    from playwright.sync_api import sync_playwright
    letra = LETRA
    with sync_playwright() as pw:
        nav = pw.chromium.launch(); pag = nav.new_page()
        for destino, (w, h, dib) in trabajos:
            pag.set_viewport_size({'width': w, 'height': h})
            pag.set_content(f'<meta charset="utf-8"><style>{letra} body{{margin:0}}</style><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" style="display:block">{dib}</svg>')
            ok = pag.evaluate("async()=>{const a=await document.fonts.load('700 40px \"Space Mono\"');await document.fonts.load('400 40px \"Space Mono\"');await Promise.all([...document.querySelectorAll('image')].map(i=>{const m=new Image();m.src=i.getAttribute('href');return m.decode()}));return a.length}")
            if not ok:
                raise RuntimeError('No cargo la letra Space Mono')
            destino.parent.mkdir(parents=True, exist_ok=True)
            pag.screenshot(path=str(destino), type='jpeg', quality=92)
            print('  lista', destino.relative_to(AQUI))
        nav.close()


# ---------------------------------------------------------------- Pagina para el celular
# ---------------------------------------------------------------- Carpeta del dia: todo listo para subir
# Meli no puede entrar sola a Mercado Libre: deja las busquedas del dia segun la epoca del ano en Chile
TEMPORADA = {
    'verano': ['ventilador de pie', 'toldo para patio', 'cortina blackout', 'set de sábanas de algodón', 'mesa plegable', 'jarro con dispensador', 'silla de terraza', 'mosquitero para ventana', 'luces solares jardín', 'cooler', 'organizador de refrigerador', 'fundas de cojín'],
    'otono': ['frazada polar', 'deshumedecedor', 'alfombra de living', 'hervidor eléctrico', 'zapatero', 'cubrecama', 'lámpara de velador', 'organizador de clóset', 'olla de hierro', 'burlete para puerta', 'canasto de ropa', 'termo'],
    'invierno': ['calefactor eléctrico', 'calientacamas', 'plumón', 'deshumedecedor', 'cortina térmica', 'olla a presión', 'secador de ropa plegable', 'alfombra de baño', 'frazada con chiporro', 'hervidor eléctrico', 'pantuflas', 'humidificador'],
    'primavera': ['maceteros', 'manguera extensible', 'repisa flotante', 'plumón delgado', 'aspiradora', 'organizador de cocina', 'cortina de lino', 'mesa de terraza', 'set de toallas', 'cajas organizadoras', 'espejo decorativo', 'parrilla']}


def ideas_meli():
    f = datetime.date.fromisoformat(HOY)
    l = TEMPORADA[('verano', 'otono', 'invierno', 'primavera')[f.month % 12 // 3]]
    i = f.toordinal() * 4 % len(l)
    z = ('zapatillas running mujer', 'zapatillas urbanas hombre', 'zapatillas niños', 'zapatillas urbanas mujer', 'zapatillas running hombre')[f.toordinal() % 5]
    return [{'q': q, 'u': 'https://listado.mercadolibre.cl/' + urllib.parse.quote(q.replace(' ', '-'))} for q in (l + l)[i:i + 4] + [z]]


# Descuentos confirmados a mano en beneficios.json. Lo vencido no se muestra.
DIAS = ['Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo']


TIPOS = {'casa': 'Para la casa', 'zapatillas': 'Zapatillas', 'juegos': 'Juegos', 'rata': 'Dato rata', 'bencina': 'Bencina', 'cine': 'Cine', 'comida': 'Comida', 'super': 'Supermercado', 'farmacia': 'Farmacia', 'cupones': 'Cupones'}
JUEGOS, PRODUCTOS = [], {}


def beneficios(f):
    """Lo que vale ese día, por tipo. Los juegos cambian solos, por eso solo salen los de hoy."""
    p = AQUI / 'beneficios.json'
    b = json.loads(p.read_text(encoding='utf-8')) if p.exists() else {}
    if f.isoformat() == HOY:
        b['juegos'] = JUEGOS
        b.update(PRODUCTOS)
    return {k: [{**x, 'rev': b.get('revisado', HOY)} for x in b.get(k, []) if f.weekday() in x['dias'] and x['hasta'] >= f.isoformat()][:3] for k in TIPOS}


# Juegos muy bien evaluados: se avisa solo cuando bajan de verdad
CLASICOS = {'620': 'Portal 2', '413150': 'Stardew Valley', '367520': 'Hollow Knight', '292030': 'The Witcher 3', '105600': 'Terraria', '1145360': 'Hades', '550': 'Left 4 Dead 2', '1174180': 'Red Dead Redemption 2', '268910': 'Cuphead', '504230': 'Celeste', '391540': 'Undertale', '588650': 'Dead Cells', '646570': 'Slay the Spire', '632470': 'Disco Elysium', '1057090': 'Ori and the Will of the Wisps', '304430': 'INSIDE', '48000': 'LIMBO', '264710': 'Subnautica', '753640': 'Outer Wilds', '1794680': 'Vampire Survivors', '2379780': 'Balatro', '8870': 'BioShock Infinite', '205100': 'Dishonored', '379720': 'DOOM', '22380': 'Fallout New Vegas', '489830': 'Skyrim Special Edition', '219740': "Don't Starve", '1237970': 'Titanfall 2', '1426210': 'It Takes Two', '814380': 'Sekiro', '1328670': 'Mass Effect Legendary', '203160': 'Tomb Raider', '412020': 'Metro Exodus', '307690': 'Sleeping Dogs', '4000': "Garry's Mod", '1091500': 'Cyberpunk 2077'}


def nota_steam(app):
    for u in (f'https://store.steampowered.com/appreviews/{app}?json=1&language=all&purchase_type=all&num_per_page=1', f'https://store.steampowered.com/appreviewhistogram/{app}?l=english'):
        c = b''
        try:
            c = pedir(u)[0]; d = json.loads(c.decode('utf-8-sig')); s = d.get('query_summary')
            if s and s.get('total_reviews'):
                return nota_juego(round(100 * s['total_positive'] / s['total_reviews']), s['total_reviews'])
            r = (d.get('results') or {}).get('rollups') or []; a, b = sum(x['recommendations_up'] for x in r), sum(x['recommendations_down'] for x in r)
            if a + b:
                return nota_juego(round(100 * a / (a + b)), a + b)
        except Exception as x:
            print('  sin nota para', app, type(x).__name__, x, c[:90])
    return {}


def nota_epic(titulo):
    try:
        for g in json.loads(pedir('https://store.steampowered.com/api/storesearch/?cc=cl&l=spanish&term=' + urllib.parse.quote(titulo))[0])['items']:
            if g['name'].lower() == titulo.lower():
                return nota_steam(g['id'])
    except Exception as x:
        print('  sin nota para', titulo, type(x).__name__)
    return {}


def nota_juego(pct, votos, meta=0):
    """Que tan recomendado es, con las opiniones de quienes lo jugaron."""
    p = int(pct or 0); v = int(votos or 0)
    if not p or v < 200:
        return {}
    return {'nota5': p / 20, 'dice': ('Muy recomendado' if p >= 92 else 'Recomendado' if p >= 80 else 'Gusta a medias' if p >= 65 else 'Con dudas') + f': {p} de 100', 'votos': (f'{round(v / 1000)} mil' if v >= 1000 else str(v)) + ' opiniones' + (f', la crítica le puso {int(meta)}' if int(meta or 0) else '')}


TIENDAS = {'zapatillas': [('Blockstore', 'https://www.blockstore.cl', '/collections/outlet-mujer', 'apatilla'), ('Blockstore', 'https://www.blockstore.cl', '/collections/outlet-hombre', 'apatilla'), ('Blockstore', 'https://www.blockstore.cl', '/collections/ninos-outlet', 'apatilla')],
           'casa': [('Kitchen House', 'https://kitchenhouse.cl', '', '')]}


def nombre_corto(s, n=40):
    s = re.sub(r'(\d),(\d)', r'\1.\2', s).replace(',', ' '); o = ''
    for p in s.split():
        if len(o) + len(p) + 1 > n:
            break
        o += ' ' + p
    return re.sub(r'(\s+(de|con|para|y|en|[\d.]+|unisex))+$', '', o.strip(), flags=re.I)


def buscar_productos():
    """Productos con precio de antes y de ahora, del catalogo publico de cada tienda y solo si su robots.txt lo permite."""
    r = {}; n = datetime.date.fromisoformat(HOY).toordinal()
    for tipo, l in TIENDAS.items():
        r[tipo] = []
        for tienda, base, ruta, pide in l:
            try:
                rb = urllib.robotparser.RobotFileParser(); rb.parse(pedir(base + '/robots.txt')[0].decode('utf-8', 'replace').splitlines())
                u = base + ruta + '/products.json?limit=250'
                if not rb.can_fetch('awela-datitos', u):
                    print('  ', tienda, 'no permite leer su catalogo'); continue
                c = []
                for p in json.loads(pedir(u)[0])['products']:
                    v = [x for x in p['variants'] if x.get('available') and float(x.get('compare_at_price') or 0) > float(x['price']) > 0]
                    if not v or pide not in p['title']:
                        continue
                    v = min(v, key=lambda x: float(x['price'])); a, h = round(float(v['compare_at_price'])), round(float(v['price'])); pct = round(100 - h / a * 100)
                    if 30 <= pct <= 80 and 2990 <= h <= 90000:
                        t_ = re.sub(r'\s+', ' ', re.sub(r'[Zz]apatillas?|\b\w*\d{5,}\w*\b|[()|]', ' ', p['title'])).strip(' -,')
                        c.append({'dias': list(range(7)), 'monto': clp(h), 'antes': clp(a), 'pct': pct, 'quien': tienda, 'donde': nombre_corto(t_), 'nota': 'Revise tallas y despacho' if tipo == 'zapatillas' else 'Revise stock y despacho', 'hasta': HOY, 'sf': 1, 'u': f'{base}/products/{p["handle"]}', 'img': ((v.get('featured_image') or (p.get('images') or [{}])[0]) or {}).get('src', '')})
                c = list({x['donde']: x for x in c}.values()); c.sort(key=lambda x: (not re.search(r'(?i)puma|adidas|converse|vans|new balance|nike|fila|reebok|skechers', x['donde']) if tipo == 'zapatillas' else 0, -x['pct'])); c = c[:18]
                k = 1 if len(l) > 1 else 3
                r[tipo] += [c[(n * k + i) % len(c)] for i in range(min(k, len(c)))]
            except Exception as x:
                print('  ', tienda, 'no respondio:', type(x).__name__, x)
        print('  productos', tipo + ':', ', '.join(f'{x["donde"]} {x["monto"]}' for x in r[tipo]) or 'ninguno')
    return r


def buscar_juegos():
    """Lo gratis de Epic y lo barato y bien evaluado de Steam. Si una tienda no responde, se sigue con la otra."""
    l = []; ahora = datetime.datetime.now(datetime.timezone.utc)
    try:
        d = json.loads(pedir('https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions?locale=es-ES&country=CL&allowCountries=CL')[0])
        for g in d['data']['Catalog']['searchStore']['elements']:
            for o in [o for b in ((g.get('promotions') or {}).get('promotionalOffers') or []) for o in b['promotionalOffers']]:
                a, z = (datetime.datetime.fromisoformat(o[k].replace('Z', '+00:00')) for k in ('startDate', 'endDate'))
                if o['discountSetting']['discountPercentage'] == 0 and a <= ahora < z and len(l) < 2:
                    c = z.astimezone(ZoneInfo('America/Santiago'))
                    l.append({'dias': list(range(7)), 'monto': 'GRATIS', 'quien': 'Epic Games Store', 'donde': g['title'][:40], 'nota': f'Hasta el {c.day}/{c.month} a las {c:%H:%M}', 'hasta': c.date().isoformat(), 'u': 'https://store.epicgames.com/es-ES/free-games', **nota_epic(g['title'])})
    except Exception as x:
        print('  Epic no respondio:', type(x).__name__, x)
    try:
        ids = list(CLASICOS); d = {}
        for i in range(0, len(ids), 20):
            d.update(json.loads(pedir('https://store.steampowered.com/api/appdetails?cc=cl&filters=price_overview&appids=' + ','.join(ids[i:i + 20]))[0]) or {})
        c = {k: v['data']['price_overview'] for k, v in d.items() if v.get('success') and isinstance(v.get('data'), dict) and v['data'].get('price_overview')}
        c = [(k, p) for k, p in c.items() if p['currency'] == 'CLP' and p['discount_percent'] >= 60 and p['final'] <= 700000]; c.sort(key=lambda z: ids.index(z[0]))
        n = datetime.date.fromisoformat(HOY).toordinal() * 2
        for k, p in [c[(n + i) % len(c)] for i in range(min(3 - len(l), len(c)))]:
            l.append({'dias': list(range(7)), 'monto': clp(p['final'] // 100), 'antes': clp(p['initial'] // 100), 'pct': p['discount_percent'], 'quien': 'Steam', 'donde': CLASICOS[k], 'nota': '', **nota_steam(k), 'hasta': HOY, 'sf': 1, 'u': f'https://store.steampowered.com/app/{k}/'})
    except Exception as x:
        print('  Steam no respondio:', type(x).__name__, x)
    print('  juegos:', ', '.join(f'{x["donde"]} {x["monto"]}' for x in l) or 'ninguno')
    return l


# Dibujos propios para que cada dato se entienda de lejos. Lienzo de 200 x 200.
ICO = {
    'bencina': '<rect x="34" y="28" width="92" height="150" rx="12" fill="#D21F4B"/><rect x="50" y="46" width="60" height="42" rx="6" fill="#FFF6E6"/><path d="M126 72h20q14 0 14 14v56q0 14 12 14t12-14V74l-26-28" fill="none"/><path d="M22 178h116" fill="none"/><path d="M80 104q20 24 20 38a20 20 0 0 1-40 0q0-14 20-38Z" fill="#F6C65B"/>',
    'casa': '<path d="M36 86h128v66q0 28-28 28H64q-28 0-28-28Z" fill="#D21F4B"/><rect x="24" y="68" width="152" height="22" rx="11" fill="#F6C65B"/><path d="M58 68q4-28 42-28t42 28Z" fill="#FFF6E6"/><circle cx="100" cy="32" r="10" fill="#17806F"/><path d="M36 104H16v22h20M164 104h20v22h-20" fill="none"/><path d="M62 112v36" fill="none"/>',
    'cine': '<path d="M48 84h104l-14 98H62Z" fill="#FFF6E6"/><path d="M69 84l7 98h20l-3-98ZM107 84l-3 98h20l7-98Z" fill="#D21F4B"/><path d="M44 84q-14-26 14-34 6-26 34-20 22-20 40 4 28 0 24 28 12 12-2 22Z" fill="#F6C65B"/><path d="M76 58q8 10 20 2M118 52q-4 12 10 16" fill="none"/>',
    'comida': '<path d="M30 92q0-58 70-58t70 58Z" fill="#E59A3C"/><path d="M26 104q12 16 24 0t24 0 24 0 24 0 24 0 28 0v14H26Z" fill="#4DA35E"/><rect x="28" y="118" width="144" height="24" rx="12" fill="#7A3B22"/><path d="M30 146h140q0 26-26 26H56q-26 0-26-26Z" fill="#E59A3C"/><path d="M70 60l8 6M102 52l8 6M130 66l8 6" fill="none"/>',
    'super': '<path d="M16 40h24l22 92h92" fill="none"/><path d="M46 62h132l-16 56H60Z" fill="#17806F"/><path d="M80 64l6 52M110 64v52M142 64l-6 52" fill="none" stroke-width="6"/><circle cx="76" cy="160" r="14" fill="#F6C65B"/><circle cx="142" cy="160" r="14" fill="#F6C65B"/><circle cx="92" cy="44" r="18" fill="#D21F4B"/><path d="M116 60q2-36 28-34 16 4 10 34Z" fill="#F6C65B"/>',
    'farmacia': '<rect x="40" y="58" width="82" height="122" rx="14" fill="#FFF6E6"/><rect x="50" y="28" width="62" height="32" rx="8" fill="#D21F4B"/><path d="M71 92h20v18h18v20H91v18H71v-18H53v-20h18Z" fill="#17806F"/><g transform="rotate(38 148 136)"><rect x="126" y="92" width="44" height="90" rx="22" fill="#FFF6E6"/><path d="M126 137h44v23a22 22 0 0 1-44 0Z" fill="#F0743E"/></g>',
    'cupones': '<g transform="rotate(-12 100 100)"><path d="M14 62h172v24a16 16 0 0 0 0 32v24H14v-24a16 16 0 0 0 0-32Z" fill="#D21F4B"/><path d="M66 66v74" fill="none" stroke-dasharray="10 9"/><circle cx="100" cy="86" r="10" fill="#FFF6E6"/><circle cx="142" cy="118" r="10" fill="#FFF6E6"/><path d="M146 80l-50 44" fill="none"/></g>',
    'rata': '<path d="M150 146q44-6 34-44" fill="none"/><path d="M22 150q-4-70 66-76 66-4 74 76Z" fill="#A9A3B8"/><circle cx="58" cy="72" r="24" fill="#A9A3B8"/><circle cx="58" cy="72" r="11" fill="#F39AB8"/><circle cx="104" cy="66" r="20" fill="#A9A3B8"/><circle cx="104" cy="66" r="9" fill="#F39AB8"/><circle cx="50" cy="112" r="6" fill="#1a171d"/><circle cx="18" cy="130" r="9" fill="#D21F4B"/><path d="M34 134l-20 12M38 140l-14 18" fill="none" stroke-width="5"/><path d="M94 166l40-44h44v44Z" fill="#F6C65B"/><circle cx="150" cy="146" r="7" fill="#FFF6E6"/><circle cx="126" cy="154" r="5" fill="#FFF6E6"/>',
    'juegos': '<path d="M52 60h96q32 0 38 54 4 46-22 46-14 0-28-28H64q-14 28-28 28-26 0-22-46 6-54 38-54Z" fill="#4A62E0"/><path d="M52 84h14v14h14v14H66v14H52v-14H38V98h14Z" fill="#FFF6E6"/><circle cx="138" cy="88" r="9" fill="#F6C65B"/><circle cx="156" cy="106" r="9" fill="#D21F4B"/><circle cx="120" cy="106" r="9" fill="#5CC48B"/>',
    'zapatillas': '<path d="M16 72q22 14 46-8l58 44q14 10 44 14 24 4 24 28H16Z" fill="#2F9FB5"/><path d="M10 148h180q0 22-20 22H28q-18 0-18-22Z" fill="#FFF6E6"/><path d="M80 82l-14 18M98 96l-14 18M116 108l-14 18" fill="none"/><path d="M16 96q24 10 22 52H16Z" fill="#D21F4B"/>',
    'dona': '<circle cx="100" cy="102" r="78" fill="#E59A3C"/><path d="M100 30q70 4 68 74-10 22-28 10-14 26-38 12-26 18-40-10-24 6-30-18 2-64 68-68Z" fill="#F39AB8"/><circle cx="100" cy="96" r="24" fill="#FFF6E6"/><path d="M62 66l10 8M132 60l-8 10M142 92l-12-2M60 100l10-4" fill="none"/>',
    'pan': '<g fill="#E8B25A"><rect x="26" y="40" width="34" height="128" rx="17" transform="rotate(-14 43 104)"/><rect x="82" y="30" width="34" height="138" rx="17"/><rect x="138" y="40" width="34" height="128" rx="17" transform="rotate(14 155 104)"/></g><path d="M92 58l14 8M92 90l14 8M92 122l14 8M34 70l14 6M34 110l14 6M150 70l14-4M150 110l14-4" fill="none" stroke-width="5"/>',
    'papas': '<path d="M52 92L44 28h22l4 50V18h22v60l8-64h22l-6 64 18-54 18 6-14 62Z" fill="#F6C65B"/><path d="M40 78q60 34 120 0l-16 104H56Z" fill="#D21F4B"/>',
    'vaso': '<path d="M48 60h104l-14 122H62Z" fill="#F39AB8"/><rect x="38" y="44" width="124" height="22" rx="10" fill="#FFF6E6"/><path d="M104 44l14-34h28" fill="none"/><circle cx="84" cy="150" r="9" fill="#4a2c1d"/><circle cx="110" cy="158" r="9" fill="#4a2c1d"/><circle cx="104" cy="132" r="9" fill="#4a2c1d"/>',
    'patin': '<path d="M52 24h50v54l62 26q14 6 14 34H52Z" fill="#FFF6E6"/><path d="M102 48H82M102 66H82" fill="none"/><path d="M52 24h50v18H52Z" fill="#D21F4B"/><path d="M72 138v24M150 138v24M36 166h140q14 0 14-14" fill="none"/>',
    'salto': '<circle cx="100" cy="36" r="20" fill="#E59A3C"/><path d="M100 58v44M100 70L58 44M100 70l42-26M100 102l-30 26M100 102l30 26" fill="none" stroke-width="14"/><ellipse cx="100" cy="158" rx="82" ry="18" fill="#2F9FB5"/><path d="M34 166v18M166 166v18" fill="none"/>',
    'pata': '<path d="M100 96q34 0 48 36t-24 42q-12 0-24-6-12 6-24 6-38-6-24-42t48-36Z" fill="#B87848"/><ellipse cx="42" cy="88" rx="17" ry="24" fill="#B87848"/><ellipse cx="78" cy="52" rx="17" ry="26" fill="#B87848"/><ellipse cx="122" cy="52" rx="17" ry="26" fill="#B87848"/><ellipse cx="158" cy="88" rx="17" ry="24" fill="#B87848"/>',
    'cafe': '<path d="M50 62h100l-12 120H62Z" fill="#FFF6E6"/><path d="M54 96h92l-6 48H60Z" fill="#17806F"/><rect x="40" y="38" width="120" height="26" rx="10" fill="#7A3B22"/><path d="M84 24q-10-8 0-18M112 24q-10-8 0-18" fill="none"/>',
    'helado': '<path d="M48 96h104l-16 86H64Z" fill="#F6C65B"/><path d="M44 96q-6-26 24-30-4-26 32-52 6 24 26 34 14 8 8 20 28 4 22 28Z" fill="#FFF6E6"/><path d="M78 74q22 14 50-2" fill="none"/>',
    'completo': '<path d="M20 92q80-36 160 0 10 60-30 66H50q-40-6-30-66Z" fill="#E59A3C"/><rect x="8" y="80" width="184" height="36" rx="18" fill="#B5432A"/><path d="M26 96q12-18 24 0t24 0 24 0 24 0 24 0 24 0" fill="none" stroke="#F6C65B" stroke-width="12"/>',
    'rueda': '<path d="M100 92L58 184h84Z" fill="#F6C65B"/><circle cx="100" cy="88" r="66" fill="none"/><path d="M100 22v132M34 88h132M53 41l94 94M147 41l-94 94" fill="none" stroke-width="6"/><g><circle cx="100" cy="22" r="13" fill="#D21F4B"/><circle cx="166" cy="88" r="13" fill="#17806F"/><circle cx="34" cy="88" r="13" fill="#4A62E0"/><circle cx="147" cy="41" r="13" fill="#F0743E"/><circle cx="53" cy="41" r="13" fill="#F39AB8"/><circle cx="147" cy="135" r="13" fill="#F39AB8"/><circle cx="53" cy="135" r="13" fill="#F0743E"/></g>',
    'entrada': '<g transform="rotate(-10 100 100)"><path d="M16 60h168v26a14 14 0 0 0 0 28v26H16v-26a14 14 0 0 0 0-28Z" fill="#F6C65B"/><path d="M140 64v72" fill="none" stroke-dasharray="9 8"/><path d="M78 74l8 18 20 2-15 13 5 19-18-10-18 10 5-19-15-13 20-2Z" fill="#D21F4B"/></g>'}


def icono(k, x, y, w):
    return f'<svg x="{x:.0f}" y="{y:.0f}" width="{w}" height="{w}" viewBox="-8 -8 216 216"><g stroke="#1a171d" stroke-width="8" stroke-linejoin="round" stroke-linecap="round">{ICO.get(k, ICO["cupones"])}</g></svg>'


def estrellas(n, cx, y, r, ide):
    o = ''
    for i in range(5):
        x = cx + (i - 2) * r * 2.35; q = ' '.join(f'{x + (r if j % 2 == 0 else r * .44) * math.sin(math.pi * j / 5):.1f},{y - (r if j % 2 == 0 else r * .44) * math.cos(math.pi * j / 5):.1f}' for j in range(10)); w = max(0, min(1, n - i)) * 2 * r
        o += f'<polygon points="{q}" fill="#E9E1D3"/><clipPath id="{ide}{i}"><rect x="{x - r:.0f}" y="{y - r:.0f}" width="{w:.0f}" height="{2 * r}"/></clipPath><polygon points="{q}" fill="#F0A400" clip-path="url(#{ide}{i})"/>'
    return o


def foto(url):
    """La foto de la tienda, lista para meter en la imagen. Si no baja, queda el dibujo."""
    if not url:
        return ''
    try:
        c, m = pedir(url + ('&' if '?' in url else '?') + 'width=1000')
        if c[:3] == b'\xff\xd8\xff' or c[:4] == b'\x89PNG' or c[8:12] == b'WEBP':
            return f'data:{"image/jpeg" if c[:1] == b"\xff" else "image/png" if c[:1] == b"\x89" else "image/webp"};base64,' + base64.b64encode(c).decode()
        print('  foto con formato raro:', m)
    except Exception as x:
        print('  no bajo la foto:', type(x).__name__, x)
    return ''


def dato(tipo, f, l):
    """Un solo dato por imagen: dibujo, nombre y numero. Lo demas va en la carpeta."""
    x = l[0]; m = x['donde'].split(',')[0]; W = 860; cabe = lambda s, z, w=W: min(z, w / max(1, len(s)) / .62); c = lambda s, y, z, k=INK, n=True: t(s, 540, y, cabe(s, z), k, 'middle', negrita=n)
    g = re.search(r'\$[\d.]+|\d+%|\d+x\d+|GRATIS', x['monto']); a, n, d = (x['monto'][:g.start()].strip(' ,'), g[0], x['monto'][g.end():].strip(' ,')) if g else ('', '', x['monto'])
    y0, y1 = 640, 1560 + (60 if x.get('img') else 0) + (90 if x.get('cupon') else 170 if x.get('nota5') else 0)
    o = fondo(1080, 1920, '#F6C65B', '#EDB53C') + papel(70, 1010, y0, y1)
    im = foto(x.get('img'))
    if im:
        o += f'<clipPath id="fo"><rect x="170" y="110" width="740" height="670" rx="44"/></clipPath><rect x="170" y="110" width="740" height="670" rx="44" fill="#fff"/><image href="{im}" x="170" y="110" width="740" height="670" preserveAspectRatio="xMidYMid meet" clip-path="url(#fo)"/><rect x="170" y="110" width="740" height="670" rx="44" fill="none" stroke="#D21F4B" stroke-width="14"/>'
    else:
        o += f'<circle cx="540" cy="450" r="290" fill="#FFF6E6" stroke="#D21F4B" stroke-width="14"/>' + icono(tipo, 540 - 205, 450 - 205, 410)
    ls = parte_texto(m.upper(), 13)[:2]; y = y0 + 250 - (40 if len(ls) > 1 and not x.get('img') else 0); z = min(cabe(s, 120) for s in ls)
    for s in ls:
        o += t(s, 540, y, z, '#D21F4B', 'middle'); y += z * .98
    y -= z * .98
    if x.get('antes'):
        y += 78; s = 'antes ' + x['antes']; z = 54; w = len(x['antes']) * z * .6; o += t(s, 540, y, z, '#5b4b52', 'middle', negrita=False) + f'<path d="M{540 + len(s) * z * .3 - w - 6:.0f} {y - 16}h{w + 12:.0f}" stroke="#D21F4B" stroke-width="8"/>'
    if n:
        if a:
            y += 74; o += c(a, y, 54)
        q = cabe(n, 270); y += q * .82 + 34; o += t(n, 540, y, q, INK, 'middle')
        if d:
            y += 84; o += c(d, y, 66)
    else:
        for s in parte_texto(d, 12):
            y += 120; o += c(s, y, 110)
    if x.get('nota5'):
        y += 86; o += estrellas(x['nota5'], 540, y, 42, 'e'); y += 100; o += c(x['dice'].split(':')[0], y, 52)
    if x.get('cupon'):
        y += 118; k = x['cupon']; z = min(64, 700 / len(k) / .62); w = len(k) * z * .62 + 60
        o += f'<rect x="{540 - w / 2:.0f}" y="{y - 74}" width="{w:.0f}" height="100" rx="14" fill="#FFE9A8" stroke="#1a171d" stroke-width="5" stroke-dasharray="14 11"/>' + t(k, 540, y, z, INK, 'middle'); y += 20
    o += raya(130, 950, y1 - 170) + c(x['quien'], y1 - 96, 50)
    p = lambda s: f'{int(s[8:])}/{int(s[5:7])}'
    pie = f'Visto el {p(HOY if tipo == "juegos" else x["rev"])}. Mire las condiciones.' if x.get('sf') else ('Hoy' if tipo == 'juegos' and x['hasta'] == HOY else f'{DIAS[f.weekday()]} {f.day}/{f.month}. Vale hasta el {p(x["hasta"])}')
    if tipo == 'juegos' and n == 'GRATIS':
        pie = x['nota']
    return (1080, 1920, o + c(pie, y1 - 42, 34, '#5b4b52', False) + (f'<g transform="rotate(-10 215 300)"><circle cx="215" cy="300" r="135" fill="#D21F4B" stroke="#1a171d" stroke-width="8"/>' + t(f'-{x["pct"]}%', 215, 328, 88, '#FFF6E6', 'middle') + '</g>' if x.get('pct') else '') + sello(790 if im else 770, 60 if im else 120, 250))


ARRANQUE = [
    ('Qué va a ver aquí', ['DATOS', 'PARA LA', 'CASA'], 'qué va a ver aquí',
     [('OFERTAS DE HOGAR', 'Cosas útiles para la cocina, el dormitorio y el baño, con el precio de antes y el de ahora.'),
      ('EL LINK', 'Va en la historia del mismo día. Si ya no está, pídalo por mensaje.'),
      ('SIN LETRA CHICA', 'Los links son de afiliado. Si compra por ahí, la cuenta gana una comisión. Por eso dice Publicidad.')],
     'Datos para la casa, con el precio de antes y el de ahora.\n\nEl link va en la historia del mismo día. ¿Qué anda buscando para su casa? Escríbalo en los comentarios y se busca.\n\nLos links son de afiliado: si compra por ahí, la cuenta gana una comisión.\n\n#hogar #ofertaschile #datos'),
    ('¿Es oferta?', ['¿ES', 'OFERTA?'], 'cuatro cosas que mirar',
     [('EL TOTAL', 'Sume el envío y los impuestos antes de comparar.'),
      ('OTRA TIENDA', 'Busque el mismo modelo en dos tiendas más. El precio de antes puede estar inflado.'),
      ('LAS NOTAS', 'Mire cuánta gente opinó, no solo las estrellas. Las fotos de compradores ayudan.'),
      ('LA DEVOLUCIÓN', 'Revise cuántos días tiene y quién paga el envío de vuelta.')],
     'Cuatro cosas que mirar antes de creerle a un descuento.\n\nGuárdelo para la próxima compra. ¿Cuál se le olvida siempre?\n\n#hogar #ofertaschile #ahorro'),
    ('Mida antes', ['MIDA', 'ANTES'], 'de comprar para la casa',
     [('ORGANIZADOR', 'Mida ancho, alto y fondo del mueble. Reste dos centímetros para que entre bien.'),
      ('CORTINAS', 'Mida la barra, no la ventana. La tela tiene que ser más ancha que la barra para que haga pliegues.'),
      ('ALFOMBRA', 'Marque el tamaño en el piso con cinta antes de pedirla.'),
      ('LÁMPARA', 'Revise qué ampolleta usa y si el enchufe sirve en Chile.')],
     'Lo que conviene medir antes de comprar para la casa.\n\nMándeselo a quien compra al ojo.\n\n#hogar #decohogar #datos')]


KIT_ML = r'''// ---- Oferta de Mercado Libre: link + captura. La IA lee la captura y la boleta se dibuja aqui mismo.
const KM='awela-ml',HOYML=document.body.dataset.hoy,q$=i=>document.getElementById(i);let OM=[];try{OM=(JSON.parse(localStorage.getItem(KM))||[]).filter(o=>o.f===HOYML)}catch{}
const guardaOM=()=>{try{localStorage.setItem(KM,JSON.stringify(OM))}catch{q$('mla').textContent='El teléfono no tiene espacio para guardarla. Guarda la imagen ahora.'}},plata=v=>'$'+String(v).replace(/\B(?=(\d{3})+(?!\d))/g,'.'),img=u=>new Promise((s,n)=>{const i=new Image;i.onload=()=>s(i);i.onerror=()=>n(Error('No pude abrir la imagen.'));i.src=u});
let letras;const carga=()=>letras||(letras=Promise.all([['700','space-mono-bold'],['400','space-mono']].map(([w,f])=>new FontFace('SM','url(hoy/'+f+'.ttf)',{weight:w}).load().then(x=>document.fonts.add(x)))));
function corta(s,n,m=2){const o=[];let a='';for(const p of s.replace(/\s+/g,' ').trim().toUpperCase().split(' ')){if((a+' '+p).trim().length<=n)a=(a+' '+p).trim();else{if(a)o.push(a);a=p.slice(0,n);if(o.length===m)break}}if(a&&o.length<m)o.push(a);while(o.length&&/(^| )(DE|DEL|LA|EL|LOS|LAS|PARA|CON|Y|EN|A|POR|SIN|UN|UNA|O),?$/.test(o.at(-1))){const k=o.pop().split(' ').slice(0,-1).join(' ');if(k)o.push(k)}return o.length?o:['OFERTA']}
async function boleta(o){await carga();const[fo,se,ph]=await Promise.all([img('hoy/base-historia.jpg'),img('hoy/base-sello.png'),img(o.foto)]),c=document.createElement('canvas');c.width=1080;c.height=1920;const g=c.getContext('2d');g.drawImage(fo,0,0,1080,1920);const x0=110,x1=970,y0=250,al=740,a=x0+42,b=x1-42,y1=y0+50+al+490,k=Math.round((x1-x0)/40),z=(x1-x0)/k;
 const pa=()=>{g.beginPath();g.moveTo(x0,y0);for(let i=0;i<k;i++){g.lineTo(x0+(i+.5)*z,y0-24);g.lineTo(x0+(i+1)*z,y0)}g.lineTo(x1,y1);for(let i=0;i<k;i++){g.lineTo(x1-(i+.5)*z,y1+24);g.lineTo(x1-(i+1)*z,y1)}g.closePath()};g.save();g.translate(14,18);g.fillStyle='rgba(0,0,0,.25)';pa();g.fill();g.restore();g.fillStyle='#FFFEFA';pa();g.fill();
 const t=(s,x,y,s_,f='#1B1B1F',al_='left',w=700)=>{g.font=`${w} ${s_}px SM`;g.fillStyle=f;g.textAlign=al_;g.fillText(s,x,y)},no=corta(o.n,Math.floor((b-a)/27)),fh=al-52*(no.length-1);let y=y0+50;g.fillStyle='#fff';g.fillRect(a,y,b-a,fh);const r=Math.min((b-a)/ph.width,fh/ph.height),w=ph.width*r,h=ph.height*r;g.drawImage(ph,a+(b-a-w)/2,y+(fh-h)/2,w,h);g.strokeStyle='#E4DFD6';g.lineWidth=4;g.strokeRect(a,y,b-a,fh);y+=fh;
 no.forEach((s,i)=>t(s,a,y+68+i*52,44));y+=52*(no.length-1);t('ANTES',a,y+136,40);t(plata(o.antes),b,y+136,40,undefined,'right');t('DESCUENTO '+Math.round((1-o.ahora/o.antes)*100)+'%',a,y+192,40,'#D21F4B');t('-'+plata(o.antes-o.ahora),b,y+192,40,'#D21F4B','right');g.setLineDash([16,12]);g.strokeStyle='#1B1B1F';g.lineWidth=5;g.beginPath();g.moveTo(a,y+222);g.lineTo(b,y+222);g.stroke();g.setLineDash([]);
 t('TOTAL',a,y+280,44);const to=plata(o.ahora);t(to,(a+b)/2,y+410,Math.min(152,(b-a)/to.length/.6),undefined,'center');t('Publicidad · link de afiliado',a,y+446,25,undefined,'left',400);t('Mercado Libre',a,y+478,25,undefined,'left',400);g.drawImage(se,770,180,280,280);return c}
const aFile=async(o)=>{const c=await boleta(o);return new File([await new Promise(s=>c.toBlob(s,'image/jpeg',.92))],'oferta-'+o.id+'.jpg',{type:'image/jpeg'})};
async function pintaML(){const l=q$('mll');l.replaceChildren();for(const o of OM){const a=document.createElement('article'),i=document.createElement('img'),d=document.createElement('div'),h=document.createElement('h3'),p=document.createElement('p'),bt=(t,c,f)=>{const b=document.createElement('button');b.className=c;b.textContent=t;b.onclick=f;return b};i.alt='Boleta: '+o.n;h.textContent=o.n;p.textContent='Mercado Libre, '+plata(o.ahora);const gu=bt('Guardar imagen','g',()=>{});const cp=bt('Copiar link','',()=>{});cp.dataset.c=o.link;d.append(h,p,gu,cp,bt('Quitar','',()=>{OM=OM.filter(x=>x!==o);guardaOM();pintaML()}));a.append(i,d);l.append(a);try{const f=await aFile(o);i.src=URL.createObjectURL(f);gu.fs=[f];gu.dataset.f='x'}catch(e){p.textContent=e.message}}}
const achica=async(f,max)=>{const u=URL.createObjectURL(f),i=await img(u),r=Math.min(1,max/Math.max(i.width,i.height)),c=document.createElement('canvas');c.width=Math.round(i.width*r);c.height=Math.round(i.height*r);c.getContext('2d').drawImage(i,0,0,c.width,c.height);URL.revokeObjectURL(u);return c};
let cap=null,fotoML='';const dice=t=>q$('mla').textContent=t;
async function lee_ml(){const f=q$('mlf').files[0];if(!f)return;dice('Leyendo la captura.');q$('mle').hidden=false;try{cap=await achica(f,1600);fotoML='';ponFoto([0,0,1000,1000]);let k='';try{k=JSON.parse(localStorage.getItem('panel-ia')||'""')}catch{k=localStorage.getItem('panel-ia')||''}if(!k){dice('Para que la lea sola, conecta la IA en la oficina. Por ahora llena los datos a mano.');return}
  let x=null,er='';for(const m of['gemini-3.5-flash-lite','gemini-3.1-flash-lite']){let r;try{r=await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${m}:generateContent`,{method:'POST',headers:{'content-type':'application/json','x-goog-api-key':k},body:JSON.stringify({contents:[{role:'user',parts:[{inlineData:{mimeType:'image/jpeg',data:cap.toDataURL('image/jpeg',.85).split(',')[1]}},{text:'Es una captura de un producto en Mercado Libre Chile. Responde solo JSON: {"producto":"nombre corto y claro, máximo 8 palabras, sin marca repetida ni códigos","antes":precio tachado en pesos como número entero, o null si no se ve,"ahora":precio actual en pesos como número entero, o null si no se ve,"foto":[ymin,xmin,ymax,xmax] del recuadro de la foto principal del producto, de 0 a 1000}. No uses el valor de las cuotas ni inventes números que no se ven.'}]}],generationConfig:{responseMimeType:'application/json'}}),signal:AbortSignal.timeout(60000)})}catch{er='No hay conexión con la IA.';continue}if(r.ok){x=JSON.parse((await r.json()).candidates?.[0]?.content?.parts?.map(p=>p.text||'').join('')||'{}');break}er=r.status===429?'Se acabó el cupo gratis por ahora.':'La IA no pudo leerla.'}
  if(!x){dice(er+' Llena los datos a mano.');return}q$('mln').value=String(x.producto||'').slice(0,80);q$('mlv').value=x.antes>0?Math.round(x.antes):'';q$('mlw').value=x.ahora>0?Math.round(x.ahora):'';if(Array.isArray(x.foto)&&x.foto.length===4)ponFoto(x.foto.map(Number));dice(x.antes&&x.ahora?'Revisa que los precios estén bien y arma la boleta.':'Faltó un precio en la captura. Complétalo a mano.')}catch(e){dice(e instanceof SyntaxError?'La IA respondió algo raro. Llena los datos a mano.':e.message)}}
function ponFoto(b){const[a,l,c,d]=b.map(v=>Math.min(1000,Math.max(0,v)));const W=cap.width,H=cap.height,ok=c-a>40&&d-l>40,x=ok?l/1000*W:0,y=ok?a/1000*H:0,w=ok?(d-l)/1000*W:W,h=ok?(c-a)/1000*H:H,r=Math.min(1,900/Math.max(w,h)),k=document.createElement('canvas');k.width=w*r;k.height=h*r;k.getContext('2d').drawImage(cap,x,y,w,h,0,0,k.width,k.height);fotoML=k.toDataURL('image/jpeg',.85);q$('mli').src=fotoML}
q$('mlf').onchange=lee_ml;q$('mlo').onchange=async e=>{const f=e.target.files[0];if(!f)return;try{const c=await achica(f,900);fotoML=c.toDataURL('image/jpeg',.85);q$('mli').src=fotoML}catch(x){dice(x.message)}};
q$('mlform').onsubmit=async e=>{e.preventDefault();const num=i=>+q$(i).value.replace(/\D/g,''),o={id:Date.now(),f:HOYML,n:q$('mln').value.trim(),antes:num('mlv'),ahora:num('mlw'),link:q$('mlk').value.trim(),foto:fotoML};let u;try{u=new URL(o.link)}catch{}if(!u||u.protocol!=='https:'||!/(^|\.)(mercadolibre\.(cl|com)|meli\.la)$/.test(u.hostname))return dice('Ese no parece un link de Mercado Libre. Copia tu link de afiliado completo.');if(!o.foto)return dice('Falta la captura.');if(!o.n)return dice('Falta el nombre del producto.');if(!(o.ahora>0&&o.antes>o.ahora))return dice('El precio de ahora tiene que ser menor que el de antes. Si no tiene descuento, mejor elige otro.');OM.push(o);guardaOM();e.target.reset();fotoML='';cap=null;q$('mle').hidden=true;dice('Lista. Tu boleta está más abajo.');await pintaML();q$('mll').scrollIntoView({block:'center'})};
pintaML();if(location.hash==='#ml')setTimeout(()=>q$('ml').scrollIntoView(),50);
'''


def parte_texto(s, n):
    sale, act = [], ''
    for p in s.split():
        if act and len(act) + 1 + len(p) > n:
            sale.append(act); act = p
        else:
            act = (act + ' ' + p).strip()
    return sale + [act]


def consejo(n, titulo, texto):
    ti, tx = parte_texto(titulo, 13), parte_texto(texto, 21)
    alto = 300 + len(ti) * 100 + len(tx) * 76; y0 = (1350 - alto) / 2 + 40; y = y0 + 150
    o = fondo(1080, 1350) + papel(130, 950, y0, y0 + alto) + t(str(n), 185, y, 120, '#D21F4B')
    for s in ti:
        y += 112; o += t(s, 185, y, 84)
    o += raya(185, 895, y + 42); y += 60
    for s in tx:
        y += 76; o += t(s, 185, y, 55, negrita=False)
    return (1080, 1350, o + sello(745, y0 - 110, 250))


DIBUJO = {'casa': '<path d="M330 450 L540 270 L750 450 V800 H330Z" fill="#fff"/><path d="M250 520 L540 270 L830 520" fill="none"/><path d="M470 800 V620 H610 V800" fill="#17806F"/>',
          'cocina': '<path d="M300 480 H780 V720 Q780 800 700 800 H380 Q300 800 300 720Z" fill="#C3132E"/><path d="M260 480 H820 M450 480 Q450 390 540 390 Q630 390 630 480 M300 580 H220 M780 580 H860" fill="none"/>',
          'dudas': '<path d="M250 330 H830 V690 H560 L430 820 V690 H250Z" fill="#fff"/><path d="M470 470 Q470 400 540 400 Q610 400 610 465 Q610 510 540 535 V565 M540 625 V632" fill="none"/>'}
destacada = lambda k: (1080, 1920, f'<rect width="1080" height="1920" fill="{GO}"/><g transform="translate(0 420)" stroke="{INK}" stroke-width="30" stroke-linejoin="round" stroke-linecap="round">{DIBUJO[k]}</g>')
FIJAS = ('base-', 'oficina-', 'arranque-', 'destacada-', 'perfil')


def fijas():
    """Laminas que no cambian. Se hacen una vez: python abuela.py fijas"""
    tr = []
    for i, (_, lineas, abajo, cons, _) in enumerate(ARRANQUE, 1):
        serie = [(1080, 1350, fondo(1080, 1350) + living(1350, 140, 20 if len(lineas) < 3 else -40, .8) + letrero(870 if len(lineas) < 3 else 790, lineas, abajo, -3))] + [consejo(n, *c) for n, c in enumerate(cons, 1)] + [cierre()]
        tr += [(AQUI / f'hoy/arranque-{i}-{j}.jpg', s) for j, s in enumerate(serie, 1)]
    tr.append((AQUI / 'hoy/base-historia.jpg', (1080, 1920, fondo(1080, 1920))))
    fotografiar(tr + [(AQUI / f'hoy/destacada-{k}.jpg', destacada(k)) for k in DIBUJO])


def cumple():
    p = AQUI / 'cumple.json'
    return json.loads(p.read_text(encoding='utf-8')) if p.exists() else {}


def ruta_cumple():
    """Carrusel de la ruta del cumpleanos. Se redibuja solo cuando cambia cumple.json."""
    c = cumple()
    if not c:
        return []
    s = [(1080, 1350, fondo(1080, 1350) + living(1350, 140, -40, .8) + letrero(790, ['RUTA DEL', 'CUMPLE', str(c['anio'])], 'cosas gratis en su día', -3))]
    for tit, l in c['paradas']:
        z = min(92, 900 / len(tit) / .62); o = fondo(1080, 1350) + papel(60, 1020, 70, 240) + t(tit, 540, 182, z, '#D21F4B', 'middle')
        for i, (n, g, d, k) in enumerate(l):
            x, y = 60 + i % 2 * 490, 300 + i // 2 * 505; w = 470
            if len(l) == 3 and i == 2:
                x = 305
            o += f'<rect x="{x}" y="{y}" width="{w}" height="475" rx="34" fill="#FFFEFA" stroke="#1a171d" stroke-width="7"/>' + icono(k, x + w / 2 - 120, y + 26, 240)
            o += t(n.upper(), x + w / 2, y + 336, min(56, (w - 50) / len(n) / .62), '#D21F4B', 'middle') + t(g, x + w / 2, y + 402, min(46, (w - 40) / len(g) / .62), INK, 'middle') + t('con carnet' if tit.startswith('CON') or tit == 'PARA SALIR' else 'con inscripción', x + w / 2, y + 446, 28, '#5b4b52', 'middle', negrita=False)
        s.append((1080, 1350, o))
    return [(AQUI / f'hoy/cumple-{j}.jpg', x) for j, x in enumerate(s + [cierre()], 1)]


USUARIOS = ['aweladatitos', 'awela.datitos', 'aweladatitos.cl']
NOMBRE = 'Awela Datitos | Ofertas hogar'
BIO = 'Soy la Marta, la Awela Datitos\nDatos para la casa, todos los días\nEl link va en la historia\nPublicidad: links de afiliado'
assert len(BIO) <= 150 and len(NOMBRE) <= 64
PLAN = [('Día 1', ['Crea la cuenta con un correo aparte y complétala con la pestaña Perfil.', 'Sube la primera publicación para partir.']),
        ('Día 2', ['Sube la segunda publicación.', 'Historia con caja de preguntas: ¿Qué anda buscando para la casa?']),
        ('Día 3', ['Sube la tercera publicación.', 'Pasa las respuestas de ayer a Meli, para que busque eso.']),
        ('Día 4', ['Inscríbete en los afiliados de Mercado Libre: piden una red social activa y pública.', 'Primera oferta en historia, con el sticker de enlace.']),
        ('Días 5 a 7', ['De 2 a 4 historias al día, una con encuesta: ¿Lo compraría? Sí o no.', 'Responde todos los mensajes el mismo día.', 'Comparte cada publicación nueva en tus historias.']),
        ('Días 8 a 10', ['Un carrusel de ofertas día por medio, y el dato de bencina todas las mañanas.', 'Comenta con algo útil en cinco cuentas chilenas de hogar, sin pegar links.']),
        ('Días 11 a 13', ['Prueba un reel corto: tres boletas, dos segundos cada una, con el precio al final.', 'Prueba dos horarios distintos y anota cuál tuvo más toques en el enlace.']),
        ('Día 14', ['Mira toques en el enlace, mensajes y guardados. Lo que más funcionó se repite; lo que nadie tocó, se saca.'])]


def pagina(ofs, laminas):
    f0 = datetime.date.fromisoformat(HOY); f1 = f0 + datetime.timedelta(days=1); bh, bm = beneficios(f0), beneficios(f1)
    v = int(time.time()); e = html.escape
    copia = lambda txt, que, c='': f'<button class="{c}" data-c="{e(que)}">{e(txt)}</button>'
    bajar = lambda src, nombre: f'<button class="g" data-f="{e(src)}" data-n="{e(nombre)}">Guardar imagen</button>'
    todas = lambda l, n: f'<button class="g" data-t="{e(json.dumps(l))}" data-n="{e(n)}">Guardar las {len(l)} imágenes</button>'
    tic = lambda k, txt: f'<label class="tic"><input type="checkbox" data-k="{e(k)}"><span>{e(txt)}</span></label>'
    fila = lambda l, n: '<div class="fila">' + ''.join(f'<img src="{x}" alt="{e(n)}, lámina {i}" loading="lazy">' for i, x in enumerate(l, 1)) + '</div>'
    hist = ''.join(f'<article><img src="{o["img"]}?{v}" alt="{e(o["nombre"])}" loading="lazy"><div><h3>{e(o["nombre"][:70])}</h3><p>{e(o["tienda"])}, {clp(o["ahora"])}</p>{bajar(o["img"] + f"?{v}", o["id"] + ".jpg")}{copia("Copiar link", o["link"])}{tic(HOY + o["id"], "Subida")}</div></article>' for o in ofs)
    texto = 'Datos de hoy para la casa\n\n' + '\n'.join(f'· {renglones(o["nombre"], 30, 2)[0].capitalize()}: {clp(o["ahora"])}' for o in ofs) + '\n\n¿Cuál le sirve? El link está en las historias de hoy.\n\nPublicidad: contiene links de afiliado. Los precios pueden cambiar.\n#ofertaschile #hogar #datos'
    ver = lambda tipo, n: '<details><summary>Ver condiciones</summary>' + ''.join('<p><b>' + e(x['donde']) + ':</b> ' + e('. '.join(filter(None, (x['monto'] + ', ' + x['quien'], x['nota'], x.get('dice', '') and x['dice'] + ', ' + x['votos'], 'Cupón ' + x['cupon'] if x.get('cupon') else '')))) + '. ' + (f'<a href="{e(x["u"])}" target="_blank" rel="noopener">Revisar</a>' if x.get('u') else '') + '</p>' for x in (bh if n == 0 else bm)[tipo]) + '</details>'
    otras = lambda tipo, n: (lambda l: '<details><summary>Otros ' + str(len(l)) + ' de ' + ('hoy' if n == 0 else 'mañana') + '</summary>' + fila([f'hoy/dato-{tipo}-{n}{s}.jpg?{v}' for s in l], TIPOS[tipo]) + todas([f'hoy/dato-{tipo}-{n}{s}.jpg?{v}' for s in l], tipo) + '</details>' if l else '')(['bc'[i] for i in range(len((bh if n == 0 else bm)[tipo]) - 1)])
    dat = lambda tipo, n: f'<article><img src="hoy/dato-{tipo}-{n}.jpg?{v}" alt="Dato de {tipo}" loading="lazy"><div><h3>{TIPOS[tipo]}, {"hoy" if n == 0 else "mañana"}</h3><p>Sin link: se puede dejar programada.</p>{bajar(f"hoy/dato-{tipo}-{n}.jpg?{v}", f"{tipo}-{f0 if n == 0 else f1}.jpg")}{otras(tipo, n)}{ver(tipo, n)}{tic(f"{f0 if n == 0 else f1}{tipo}", "Subida")}</div></article>'
    ofe = lambda o: f'<article><img src="{o["img"]}?{v}" alt="{e(o["nombre"])}" loading="lazy"><div><h3>{e(o["nombre"][:70])}</h3><p>{e(o["tienda"])}, {clp(o["ahora"])}</p>{bajar(o["img"] + f"?{v}", o["id"] + ".jpg")}{copia("Copiar link", o["link"])}{tic(HOY + o["id"], "Subida")}</div></article>'
    nada = lambda s: f'<p class="av">{s}</p>'
    vence = '<p class="av">La lista de descuentos venció y hay que revisarla de nuevo. Beni no publica datos viejos.</p>'
    m = (len(ofs) + 1) // 2
    prod = [k for k in ('casa', 'zapatillas', 'juegos') if bh[k]]; r0 = f0.toordinal() % len(prod) if prod else 0; prod = prod[r0:] + prod[:r0]
    hoy = '<h2>8:00, para partir el día</h2>' + (dat('bencina', 0) if bh['bencina'] else vence)
    hoy += '<h2>12:30, los productos del día</h2>' + (''.join(ofe(o) for o in ofs[:m]) + (dat(prod[0], 0) if prod else '') or nada('Todavía no hay productos de hoy. Carga una oferta de Mercado Libre aquí abajo, o sube una de las publicaciones para partir.'))
    hoy += '<h2>19:30, saliendo de la pega</h2>' + (dat(prod[1], 0) if len(prod) > 1 else '') + (dat('cine', 0) if bh['cine'] else vence)
    hoy += '<h2>21:00, la hora más fuerte</h2>' + ''.join(ofe(o) for o in ofs[m:]) + ''.join(dat(k, 0) for k in prod[2:]) + (dat('rata', 0) if bh['rata'] else '') + f'<p>Una historia con encuesta o caja de preguntas.</p>{copia("Copiar la pregunta", "¿Qué dato le sirve más? Cosas para la casa, zapatillas o juegos")}'
    ex = [k for k in ('comida', 'cupones', 'super', 'farmacia') if bh[k]]
    if ex:
        hoy += '<details class="mas"><summary>Descuentos con tarjeta, por si falta algo</summary>' + ''.join(dat(k, 0) for k in ex) + '</details>'
    if laminas:
        hoy += f'<h2>Carrusel del día</h2>{fila([f"{l}?{v}" for l in laminas], "Carrusel")}{todas([f"{l}?{v}" for l in laminas], "carrusel")}{copia("Copiar el texto", texto)}{tic(HOY + "car", "Subido")}'
    if bm['bencina'] or bm['cine']:
        hoy += '<h2>Deja listo mañana</h2><p>Estas dos no llevan link. Las programas esta noche en Meta Business Suite y se suben solas.</p>' + ''.join(dat(k, 1) for k in ('bencina', 'cine') if bm[k])
    hoy += '<details><summary>Cómo subir y programar</summary><ul><li>Con link: sube la imagen, toca Stickers, Enlace, pega el link y escribe Ver precio. Hazlo a mano a la hora: los programas no siempre dejan poner ese sticker.</li><li>Sin link: en Meta Business Suite, Crear historia, elige la imagen, Programar.</li><li>Los horarios son para partir. Los estudios no coinciden entre sí, así que después de dos semanas mira en tus estadísticas a qué hora se conecta tu gente y usa eso.</li></ul></details>'
    ml = ('<section id="ml"><h2>Agregar oferta de Mercado Libre</h2><p>Pega tu link de afiliado y una captura de pantalla donde se vean la foto y los dos precios. Lo demás se llena solo.</p><form id="mlform"><label>Tu link de afiliado<input id="mlk" type="url" required placeholder="https://meli.la/..."></label><label>Captura del producto<input id="mlf" type="file" accept="image/*"></label><div id="mle" hidden><img id="mli" alt="Foto que va en la boleta" class="mli"><label>Producto<input id="mln" maxlength="80"></label><div class="dosc"><label>Precio antes<input id="mlv" inputmode="numeric"></label><label>Precio ahora<input id="mlw" inputmode="numeric"></label></div><label>Usar otra foto<input id="mlo" type="file" accept="image/*"></label></div><button class="g">Armar la boleta</button></form><p id="mla" role="status"></p><div id="mll"></div></section>')
    meli = '<h2>Lo que Meli te dejó para buscar</h2><p>Abre una, elige un producto con descuento, copia tu link de afiliado y saca una captura. Con eso se arma la boleta, más abajo.</p><div class="lk">' + ''.join(f'<a href="{x["u"]}" target="_blank" rel="noopener">{e(x["q"].capitalize())}</a>' for x in ideas_meli()) + '</div>' + ml
    parte = '<h2>Publicaciones para partir</h2><p>Para que el perfil no se vea vacío, una por día. La ruta del cumpleaños sirve todo el año.</p>'
    for i, (nom, _, _, cons, txt) in enumerate(ARRANQUE, 1):
        l = [f'hoy/arranque-{i}-{j}.jpg' for j in range(1, len(cons) + 3)]
        parte += f'<section class="pub"><h3>{i}. {e(nom)}</h3>{fila(l, nom)}{todas(l, "arranque-" + str(i))}{copia("Copiar el texto", txt)}{tic("arr" + str(i), "Ya la subí")}</section>'
    cu = cumple()
    if cu:
        l = [f'hoy/cumple-{j}.jpg?{v}' for j in range(1, len(cu['paradas']) + 3)]
        txt = f'Ruta del cumpleaños {cu["anio"]}: regalos por estar de cumpleaños en Chile.\n\n' + '\n\n'.join(tit.capitalize() + '\n' + '\n'.join(f'· {n}: {g.lower()}. {d}.' for n, g, d, _ in p) for tit, p in cu['paradas']) + f'\n\nRevisado el {cu["revisado"][8:]}/{cu["revisado"][5:7]}/{cu["revisado"][:4]}. Las marcas pueden cambiarlo: confirme antes de ir y lleve su carnet.\n\nMándeselo a quien esté de cumpleaños. ¿Falta alguno? Escríbalo aquí.\n\n#cumpleaños #gratis #chile'
        parte += f'<section class="pub" id="cumple"><h3>Ruta del cumpleaños {cu["anio"]}</h3>{fila(l, "Ruta del cumpleaños")}{todas(l, "cumple")}{copia("Copiar el texto", txt)}<details><summary>De dónde salió</summary>{"<br>".join(f"<a href=\"{e(b)}\" target=\"_blank\" rel=\"noopener\">{e(a)}</a>" for a, b in cu["fuentes"])}</details>{tic("cumple" + cu["revisado"], "Ya la subí")}</section>'
    perfil = (f'<h2>Foto y nombre</h2><article><img src="hoy/perfil.jpg" alt="Foto de perfil"><div>{bajar("hoy/perfil.jpg", "perfil.jpg")}{copia("Copiar el nombre", NOMBRE)}</div></article>'
              f'<p>Usuario, en este orden, el primero que esté libre:</p><div class="lk">{"".join(copia(u, u) for u in USUARIOS)}</div>'
              f'<h2>Presentación</h2><p class="bio">{e(BIO)}</p>{copia("Copiar la presentación", BIO, "g")}'
              '<h2>Ajustes</h2><ul><li>Cambia a cuenta profesional, tipo Creador. Categoría: Creador digital, y desactiva que se muestre.</li><li>Cuenta pública.</li><li>No conectes Facebook por ahora.</li></ul>'
              '<h2>Para que nadie sepa que es tuya</h2><ul><li>Usa un correo que no tenga tu nombre.</li><li>No dejes que Instagram suba tus contactos.</li><li>En Configuración, busca las sugerencias de cuentas similares y desactívalas.</li><li>No la sigas desde tu cuenta personal, ni la dejes seguirte.</li><li>Para cobrar, las tiendas sí van a tener tus datos. Eso no se ve en la cuenta.</li></ul>'
              '<h2>Destacadas</h2><p>Guarda cada portada y ponla como tapa.</p><div class="tres">' + ''.join(f'<figure><img src="hoy/destacada-{k}.jpg" alt="Portada {n}" loading="lazy"><figcaption>{n}</figcaption>{bajar(f"hoy/destacada-{k}.jpg", f"destacada-{k}.jpg")}</figure>' for k, n in (('casa', 'Hogar'), ('cocina', 'Cocina'), ('dudas', 'Dudas'))) + '</div>')
    plan = ('<h2>Cada día, unos 20 minutos</h2><ol><li>Abre esta carpeta y sube lo que diga Hoy.</li><li>Responde mensajes y comentarios.</li><li>Pregunta algo en una historia. Lo que pidan, se lo pasas a Meli.</li></ol><h2>Los primeros 14 días</h2>'
            + ''.join(f'<section class="pub"><h3>{d}</h3>{"".join(tic(f"plan{i}-{j}", x) for j, x in enumerate(l))}</section>' for i, (d, l) in enumerate(PLAN))
            + '<h2>Lo que no conviene</h2><ul><li>Comprar seguidores: no compran nada y hacen que te muestren menos.</li><li>Llenar de links los comentarios de otras cuentas.</li><li>Publicar sin decir Publicidad cuando el link te paga.</li><li>Prometer que un precio dura. Pueden cambiar en horas.</li></ul>')
    return f'''<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<base href="../"><title>La carpeta de la Awela</title><style>
body{{margin:0 auto;max-width:680px;padding:12px 16px 80px;font:17px/1.5 system-ui,sans-serif;background:#FFF4F7;color:{INK}}}h1{{font-size:28px;line-height:1.15;margin:4px 0}}h2{{font-size:21px;line-height:1.2;margin:32px 0 6px}}h3{{font-size:17px;margin:0;line-height:1.3}}p{{margin:4px 0 12px;color:#5b4b52}}a{{color:{TO}}}li{{margin:0 0 8px}}ul,ol{{padding-left:22px}}
article{{display:grid;grid-template-columns:40% 1fr;gap:16px;padding:16px 0;border-top:2px solid #F1C9D7}}img{{width:100%;border-radius:12px;display:block}}
button,.bt,.lk a{{display:block;box-sizing:border-box;width:100%;min-height:48px;margin:0 0 10px;padding:11px;border:2px solid {TE};border-radius:12px;background:#fff;color:{TO};font:600 16px system-ui,sans-serif;text-align:center;text-decoration:none;cursor:pointer}}button.g,.bt{{background:{TE};color:#fff}}:focus-visible{{outline:3px solid #B4531A;outline-offset:2px}}
nav{{position:sticky;top:0;z-index:2;display:flex;gap:6px;background:#FFF4F7;padding:8px 0}}nav button{{margin:0}}nav button[aria-selected=true]{{background:{INK};border-color:{INK};color:#fff}}.fila{{display:flex;gap:10px;overflow-x:auto;padding:4px 0 12px}}.fila img{{flex:0 0 160px;width:160px;height:200px;object-fit:cover}}
.lk{{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:0 8px}}.tic{{display:flex;gap:12px;align-items:flex-start;min-height:44px;padding:8px 0;cursor:pointer}}.tic input{{width:24px;height:24px;flex:none;margin:0;accent-color:{TE}}}.tic input:checked+span{{color:#5b4b52;text-decoration:line-through}}.pub{{padding:16px 0;border-top:2px solid #F1C9D7}}.bio{{white-space:pre-line;background:#fff;border-radius:12px;padding:14px;color:{INK}}}.av{{background:#fff;border-radius:12px;padding:14px;color:{INK}}}.tres{{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}}figure{{margin:0}}figure img{{aspect-ratio:1;object-fit:cover;border-radius:50%}}figcaption{{text-align:center;margin:6px 0;font-weight:600}}figure button{{font-size:14px;padding:8px 4px}}form,form>div,label{{display:grid;gap:8px;min-width:0}}form{{gap:14px}}label{{font-weight:600;font-size:15px}}label.tic{{font-weight:400;font-size:17px}}input:not([type=checkbox]){{width:100%;box-sizing:border-box;min-height:48px;padding:10px 12px;border:2px solid #E3B6C6;border-radius:12px;background:#fff;color:{INK};font:16px system-ui,sans-serif}}.mli{{max-width:220px;margin:auto}}.dosc{{grid-template-columns:1fr 1fr}}summary{{min-height:44px;display:flex;align-items:center;color:{TO};font-weight:600;cursor:pointer}}#mll article:first-child{{margin-top:8px}}.emb>p:first-child,.emb nav,.emb h1{{display:none}}.emb main>h2:first-child,.emb main>section:first-child h2{{margin-top:14px}}[hidden]{{display:none!important}}</style></head><body data-hoy="{HOY}">
<p><a href="./" style="display:inline-block;padding:10px 0">Volver a la oficina</a></p><h1>La carpeta de la Awela</h1><p>Datos del {HOY[8:]}/{HOY[5:7]}. Todo listo para copiar y subir.</p>
<nav role="tablist"><button role="tab" data-p="hoy">Hoy</button><button role="tab" data-p="perfil">Perfil</button><button role="tab" data-p="plan">Público</button></nav>
<main id="p-hoy">{hoy}{meli}{parte}</main><main id="p-perfil" hidden>{perfil}</main><main id="p-plan" hidden>{plan}</main>
<script>
const K='carpeta-awela',lee=()=>{{try{{return JSON.parse(localStorage.getItem(K))||{{}}}}catch{{return {{}}}}}};let S=lee();
document.querySelectorAll('[data-k]').forEach(c=>{{c.checked=!!S[c.dataset.k];c.onchange=()=>{{S[c.dataset.k]=c.checked;try{{localStorage.setItem(K,JSON.stringify(S))}}catch{{}}}}}});
const ir=p=>{{for(const b of document.querySelectorAll('[role=tab]'))b.setAttribute('aria-selected',b.dataset.p===p);for(const m of document.querySelectorAll('main'))m.hidden=m.id!=='p-'+p}};ir(['perfil','plan'].includes(location.hash.slice(1))?location.hash.slice(1):'hoy');
addEventListener('hashchange',()=>{{const h=location.hash.slice(1);ir(['perfil','plan'].includes(h)?h:'hoy');if(h==='ml')document.getElementById('ml').scrollIntoView()}});if(self!==top){{document.body.classList.add('emb');document.addEventListener('click',e=>{{if(e.target.closest('a[href="./"]')){{e.preventDefault();top.document.getElementById('pcx')?.click()}}}})}}
const avisa=(b,t)=>{{const a=b.dataset.a||(b.dataset.a=b.textContent);b.textContent=t;setTimeout(()=>b.textContent=a,1800)}},trae=async(u,n)=>new File([await (await fetch(u)).blob()],n,{{type:'image/jpeg'}});
const guarda=async(b,fs)=>{{if(matchMedia('(pointer:coarse)').matches&&navigator.canShare&&navigator.canShare({{files:fs}}))await navigator.share({{files:fs}});else for(const f of fs){{const a=document.createElement('a');a.href=URL.createObjectURL(f);a.download=f.name;a.click();await new Promise(s=>setTimeout(s,250))}}avisa(b,'Listo')}};
document.addEventListener('click',async ev=>{{const b=ev.target.closest('button');if(!b)return;if(b.dataset.p){{ir(b.dataset.p);scrollTo(0,0);return}}
 if(b.dataset.c!=null){{try{{await navigator.clipboard.writeText(b.dataset.c);avisa(b,'Copiado')}}catch(_){{prompt('Copia esto:',b.dataset.c)}}return}}
 try{{if(b.fs)return await guarda(b,b.fs);const l=b.dataset.t?JSON.parse(b.dataset.t):[b.dataset.f];const fs=await Promise.all(l.map((u,i)=>trae(u,b.dataset.t?b.dataset.n+'-'+(i+1)+'.jpg':b.dataset.n)));b.fs=fs;await guarda(b,fs)}}
 catch(x){{if(x.name==='NotAllowedError')avisa(b,'Toca de nuevo para guardar');else if(x.name!=='AbortError')avisa(b,'No se pudo, prueba de nuevo')}}}});
</script><script>
''' + KIT_ML + '''</script></body></html>'''


TEMAS = {'mkt': 'productos más vendidos tendencia ventas online Chile', 'ideas': 'emprendimiento aplicación Chile',
         'pegas': 'pymes necesitan aplicación digital Chile', 'awela': 'ofertas hogar Chile tiendas'}


def buscar_pistas():
    """Titulares recientes por tema, con su link, para que el equipo recomiende sobre cosas que existen."""
    import xml.etree.ElementTree as ET
    sale = {}
    for quien, tema in TEMAS.items():
        try:
            crudo = pedir('https://news.google.com/rss/search?' + urllib.parse.urlencode({'q': tema + ' when:14d', 'hl': 'es-419', 'gl': 'CL', 'ceid': 'CL:es-419'}))[0]
            if b'<!ENTITY' in crudo[:3000]:
                raise ValueError('xml raro')
            l = [{'t': ' '.join((i.findtext('title') or '').split())[:160], 'u': i.findtext('link') or ''} for i in ET.fromstring(crudo).iter('item')]
            sale[quien] = [x for x in l if x['t'] and x['u'].startswith('https://')][:8]
        except Exception as x:
            print('  Sin pistas de', quien, type(x).__name__)
        time.sleep(1)
    apps = []
    for lista, que in (('top-paid', 'Aplicación de pago'), ('top-free', 'Aplicación gratis')):
        for sitio in ('rss.marketingtools.apple.com', 'rss.applemarketingtools.com'):
            try:
                d = json.loads(pedir(f'https://{sitio}/api/v2/cl/apps/{lista}/10/apps.json')[0])
                apps += [{'t': f"{que} n° {n} en Chile: {str(a['name'])[:90]}", 'u': a['url']} for n, a in enumerate(d['feed']['results'][:6], 1) if str(a.get('url', '')).startswith('https://')]
                break
            except Exception as x:
                print('  Sin ranking', lista, sitio, type(x).__name__)
    if apps:
        sale['pegas'] = sale.get('pegas', [])[:5] + apps
    return sale


def pedir_ia(orden, texto):
    cuerpo = json.dumps({'systemInstruction': {'parts': [{'text': orden}]}, 'contents': [{'role': 'user', 'parts': [{'text': texto}]}],
                         'generationConfig': {'responseMimeType': 'application/json'}}).encode()
    for modelo in ('gemini-3.5-flash-lite', 'gemini-3.1-flash-lite'):
        try:
            r = urllib.request.Request(f'https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent', data=cuerpo,
                                       headers={'Content-Type': 'application/json', 'x-goog-api-key': os.environ['GEMINI_KEY'].strip()})
            with urllib.request.urlopen(r, timeout=90) as f:
                return json.loads(json.loads(f.read())['candidates'][0]['content']['parts'][0]['text'])
        except Exception as x:
            print('  IA:', modelo, 'fallo:', type(x).__name__, getattr(x, 'code', ''))
    return {}


def buscar_reportes(pistas, previos):
    """Un reporte corto de Marketing y Mercado, solo con las pistas encontradas."""
    quienes = [q for q in ('mkt', 'pegas') if pistas.get(q)]
    if not quienes:
        return []
    orden = ('Eres un equipo chico que ayuda a una persona en Chile con dos proyectos: una cuenta de Instagram de ofertas para la casa con un personaje dibujado, y una oficina virtual donde nacen aplicaciones chicas. '
             'mkt es Marketing y pegas estudia el mercado: saca de las pistas una necesidad que se repite y que aplicacion chica la resolveria. mkt dice que se esta vendiendo y como aprovecharlo. Cada uno deja un reporte sin que se lo pidan. '
             'Responde solo JSON: {"reportes":[{"de":"mkt","titulo":"maximo 9 palabras","texto":"que encontraste en las pistas y que recomiendas, en maximo 70 palabras","hacer":"un paso concreto para hoy","fuentes":[numeros de las pistas usadas]}]}. '
             'Las pistas son solo titulares: no des por hecho lo que no dicen, y no inventes cifras ni prometas ingresos. Escribe en espanol chileno simple, con tildes, sin markdown y sin asumir si la persona es hombre o mujer.')
    texto = 'Pistas: ' + json.dumps({q: [f'{i}. {x["t"]}' for i, x in enumerate(pistas[q], 1)] for q in quienes}, ensure_ascii=False) + '\nNo repitas: ' + json.dumps([x['t'] for x in previos[:12]], ensure_ascii=False)
    ahora = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    sale = []
    d = pedir_ia(orden, texto)
    for x in (d.get('reportes') or []) if isinstance(d, dict) else []:
        if isinstance(x, dict) and x.get('de') in quienes and x.get('titulo') and x.get('texto'):
            l = pistas[x['de']]
            f = [l[n - 1] for n in x.get('fuentes') or [] if isinstance(n, int) and 0 < n <= len(l)][:3]
            sale.append({'id': f"{x['de']}-{ahora}", 'de': x['de'], 'f': ahora, 't': str(x['titulo'])[:120], 'x': str(x['texto'])[:900], 'h': str(x.get('hacer') or '')[:300], 's': f})
    return sale[:3]


def buscar_ideas(previas):
    """Pide 3 ideas nuevas a Gemini, partiendo por lo que se esta buscando hoy en Chile."""
    senales = []
    for url in ('https://trends.google.com/trending/rss?geo=CL', 'https://news.google.com/rss?hl=es-419&gl=CL&ceid=CL:es-419'):
        try:
            xml = pedir(url)[0].decode('utf-8', 'replace')
            senales += [html.unescape(x)[:140] for x in re.findall(r'<item>.*?<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>', xml, re.S)][:15]
        except Exception as x:
            print('  Sin senales de', urllib.parse.urlparse(url).hostname, type(x).__name__)
    orden = ('Buscas ideas de aplicaciones y proyectos utiles para gente en Chile: simples, baratos de mantener y que se puedan hacer como una pagina '
             'web sin servidor. Usa las busquedas y titulares solo como pista de que le preocupa a la gente. Nada de politica, tragedias, apuestas ni personas con nombre. '
             'No prometas ingresos ni inventes cifras. Escribe en espanol chileno simple, con tildes, sin asumir si la persona es hombre o mujer. '
             'Responde solo JSON: {"ideas":[{"t":"maximo 7 palabras","d":"que problema resuelve, para quien y como podria dar plata, en maximo 40 palabras"}]}. '
             'Entrega 3 ideas distintas entre si.')
    texto = 'Pistas de hoy: ' + json.dumps(senales, ensure_ascii=False) + '\nNo repitas: ' + json.dumps([i['t'] for i in previas], ensure_ascii=False)
    cuerpo = json.dumps({'systemInstruction': {'parts': [{'text': orden}]}, 'contents': [{'role': 'user', 'parts': [{'text': texto}]}],
                         'generationConfig': {'responseMimeType': 'application/json'}}).encode()
    for modelo in ('gemini-3.5-flash-lite', 'gemini-3.1-flash-lite'):
        try:
            r = urllib.request.Request(f'https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent', data=cuerpo,
                                       headers={'Content-Type': 'application/json', 'x-goog-api-key': os.environ['GEMINI_KEY'].strip()})
            with urllib.request.urlopen(r, timeout=90) as f:
                sale = json.loads(json.loads(f.read())['candidates'][0]['content']['parts'][0]['text'])['ideas']
            ya = {i['t'].lower() for i in previas}
            return [{'t': str(i['t'])[:90], 'd': str(i['d'])[:400], 'o': f'Encontrada el {HOY[8:]}/{HOY[5:7]}', 'f': HOY}
                    for i in sale if i.get('t') and i.get('d') and str(i['t']).lower() not in ya][:3]
        except Exception as x:
            print('  Ideas:', modelo, 'fallo:', type(x).__name__, getattr(x, 'code', ''))
    return []


RUTINA = r'''<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="robots" content="noindex"><meta name="theme-color" content="#121417"><meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-status-bar-style" content="black-translucent"><meta name="apple-mobile-web-app-title" content="Mi rutina"><title>Mi rutina</title><style>
:root{color-scheme:dark;--f:#121417;--c:#1D2125;--c2:#2A2F35;--t:#F4F6F7;--s:#A3ABB3;--l:#363C43;--v:#FFB454;--vt:#2A1700;--e:#3A2C17;--mal:#FF8A7A}
*{box-sizing:border-box}[hidden]{display:none!important}html{background:var(--f)}body{margin:0 auto;max-width:640px;padding:calc(14px + env(safe-area-inset-top)) 16px 200px;font:17px/1.45 system-ui,sans-serif;background:var(--f);color:var(--t)}h1,h2,h3{font-family:"Avenir Next Condensed","Roboto Condensed","Arial Narrow",system-ui,sans-serif;font-weight:700;line-height:1.15;margin:0}h1{font-size:30px;margin:6px 0 4px}h2{font-size:23px;margin:30px 0 12px}h3{font:600 17px/1.3 system-ui,sans-serif}p{margin:0 0 10px}.s{color:var(--s);font-size:15px}
button,a.b{display:inline-flex;align-items:center;justify-content:center;gap:8px;min-height:48px;padding:10px 16px;border-radius:24px;border:1px solid var(--l);background:var(--c);color:var(--t);font:600 16px system-ui,sans-serif;text-decoration:none;cursor:pointer}button:disabled{opacity:.5}button.p{background:var(--v);border-color:var(--v);color:var(--vt);width:100%;min-height:58px;border-radius:29px;font-size:18px}button.x{border:0;background:none;color:var(--s)}button.mal{color:var(--mal)}:focus-visible{outline:3px solid var(--v);outline-offset:2px}button svg{width:22px;height:22px;flex:none}
#n{position:fixed;z-index:5;left:0;right:0;bottom:0;padding:26px 16px calc(12px + env(safe-area-inset-bottom));background:linear-gradient(transparent,var(--f) 34%);display:flex;flex-direction:column;align-items:center;gap:10px}#n>*{width:100%;max-width:608px}.nav{display:flex;gap:10px}.nav div{flex:1;display:flex;background:var(--c);border:1px solid var(--l);border-radius:32px;padding:4px}.nav div button{flex:1;flex-direction:column;gap:2px;border:0;background:none;color:var(--s);font-size:13px;min-height:54px;padding:4px;border-radius:28px}.nav div button[aria-current=page]{color:var(--v);background:var(--c2)}.nav>button{width:64px;height:64px;border-radius:50%;padding:0;color:var(--v);background:var(--e);border-color:#6b5228}
.des{display:flex;align-items:center;gap:8px;background:var(--c2);border-radius:24px;padding:8px 8px 8px 18px}.des b{flex:1;font-size:24px;font-variant-numeric:tabular-nums}.des button{padding:8px 12px;min-height:44px}
.tira{display:flex;gap:8px;overflow-x:auto;margin:0 -16px;padding:2px 16px 6px;scrollbar-width:none}.tira>*{flex:none}.tira button[aria-pressed=true]{background:var(--e);border-color:var(--v);color:var(--v)}
.mus{display:flex;align-items:center;gap:12px;margin-right:12px}.mus canvas{width:78px;height:78px;border-radius:18px;background:var(--c)}
.cab{display:flex;align-items:center;justify-content:space-between;gap:12px}.cab h2{margin:26px 0 8px}
.ej{display:flex;align-items:center;gap:6px;border-bottom:1px solid var(--c2)}.ej>button.fila{flex:1;min-width:0;justify-content:flex-start;text-align:left;border:0;background:none;padding:10px 0;gap:14px;border-radius:12px;font-weight:400}.fila canvas{width:92px;height:84px;flex:none;border-radius:16px;background:var(--c)}.fila span{min-width:0}.fila b{display:block;font-weight:600;overflow-wrap:anywhere}.fila i{font-style:normal;color:var(--s);font-size:15px}.ej.ok b::after{content:" ✓";color:var(--v)}.ej .r{width:48px;padding:0;border:0;background:none;color:var(--s)}
dialog{border:0;padding:0;margin:0 auto;color:var(--t);background:var(--f);width:100%;max-width:640px}dialog::backdrop{background:#000a}#hoja{height:100dvh;max-height:none;margin:auto;overflow:auto;padding:calc(12px + env(safe-area-inset-top)) 16px 130px}#mini{position:fixed;inset:auto 0 0;max-height:86dvh;overflow:auto;border-radius:28px 28px 0 0;background:var(--c);padding:18px 16px calc(24px + env(safe-area-inset-bottom))}
.top{display:flex;justify-content:space-between;align-items:center;margin-bottom:12px}.red{width:52px;height:52px;padding:0;border-radius:50%}.red.si{background:var(--v);color:var(--vt);border-color:var(--v)}
.dem{position:relative;border-radius:26px;background:var(--c);overflow:hidden}.dem canvas{display:block;width:100%;aspect-ratio:1/.82}.dem .pie{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:0 16px 16px}.dem h2{margin:0;font-size:22px}.dem .pie button{min-height:44px;padding:8px 14px;font-size:15px;flex:none}
.tres{display:grid;grid-template-columns:1.25fr 1fr .8fr;gap:8px;margin:12px 0 20px}.tres button{padding:8px 6px;font-size:15px}
.ser{display:grid;grid-template-columns:52px 1fr 1fr 52px;gap:8px;align-items:center;margin-bottom:8px}.ser.kab{color:var(--s);font-size:14px;margin-bottom:6px;text-align:center}.ser>b{display:grid;place-items:center;height:52px;border-radius:50%;background:var(--c2)}.ser input{height:52px;text-align:center;border-radius:20px;padding:4px}.ser button{padding:0;height:52px;width:52px;border-radius:50%}.ser.ok button{background:var(--v);border-color:var(--v);color:var(--vt)}.ser.ok input{color:var(--s)}.ser.cal{padding-bottom:12px;border-bottom:1px solid var(--l);margin-bottom:12px}
label{display:grid;gap:6px;font-size:15px;font-weight:600}input,textarea{width:100%;min-height:48px;padding:10px 14px;border:1px solid var(--l);border-radius:16px;background:var(--c2);color:var(--t);font:600 17px system-ui,sans-serif}textarea{min-height:110px;font-weight:400}
.men{border-radius:22px;background:var(--c2);overflow:hidden;margin:0 0 12px}.men>*{display:flex;justify-content:space-between;align-items:center;width:100%;min-height:58px;padding:8px 18px;border:0;border-bottom:1px solid var(--l);border-radius:0;background:none;font-weight:500;font-size:17px}.men>:last-child{border:0}.dos{display:inline-flex;background:var(--f);border-radius:22px;padding:3px}.dos button{min-height:44px;border:0;background:none;padding:4px 16px}.dos button[aria-pressed=true]{background:var(--l)}
.tar{background:var(--c);border-radius:24px;padding:16px}.sem{display:grid;grid-template-columns:repeat(7,1fr);gap:6px;text-align:center;font-size:14px;color:var(--s)}.sem b{display:grid;place-items:center;aspect-ratio:1;border-radius:50%;background:var(--c2);color:var(--t);margin-top:4px}.sem b.h{background:var(--v);color:var(--vt)}svg.rad{display:block;width:100%;max-width:440px;margin:auto}.rad text{fill:var(--s);font:600 14px system-ui;text-anchor:middle}.rad .nu{fill:var(--v);font-size:20px;font-weight:700}
.op{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 22px;border:0;padding:0}.op legend{font-weight:600;margin-bottom:10px;padding:0}.op button[aria-pressed=true]{background:var(--e);border-color:var(--v);color:var(--v)}#av{position:fixed;z-index:9;left:50%;bottom:calc(180px + env(safe-area-inset-bottom));width:max-content;transform:translateX(-50%);background:var(--t);color:var(--f);border-radius:20px;padding:10px 16px;font-weight:600;font-size:15px;max-width:90vw}ol{padding-left:22px;margin:8px 0}
#mini{border-top:1px solid var(--l);clip-path:inset(0 round 28px 28px 0 0)}
.calm{display:grid;grid-template-columns:repeat(7,1fr);gap:6px;text-align:center}.calm b{display:grid;place-items:center;aspect-ratio:1;border-radius:50%;font-weight:600;border:2px solid transparent}.calm .toca,.leye .toca{border-color:var(--v)}.calm .si,.leye .si{background:#2fa36b;color:#fff}.calm .no,.leye .no{background:#d9534f33;color:inherit}.calm .hoy{outline:2px solid currentColor;outline-offset:2px}.leye{display:flex;flex-wrap:wrap;gap:6px 8px;align-items:center;margin:10px 0 0}.leye i{width:16px;height:16px;border-radius:50%;border:2px solid transparent;margin-left:6px;box-sizing:border-box}
</style></head><body><main id="m"></main><div id="n"></div><dialog id="hoja" aria-label="Ejercicio"></dialog><dialog id="mini" aria-label="Opciones"></dialog><script>
// [nombre, zona, lugares (c casa, m mancuernas, g gimnasio), tipo r/s, cantidad, consejo, ancla, pose A, pose B, extra, segundos por ciclo]
// pose: [tronco, muslo, pierna, brazo, antebrazo] o con los dos lados [tronco, muslo, pierna, muslo2, pierna2, brazo, antebrazo, brazo2, antebrazo2]
const E={
marcha:['Marcha en el lugar','cardio','cmg','s',60,'Sube las rodillas hasta donde te acomode y mueve los brazos.','c',[2,82,-4,-4,-6,-35,40,30,95],[2,-4,-6,82,-4,30,95,-35,40],0,1.1],
trote:['Trote suave en el lugar','cardio','cmg','s',45,'Pisa suave, con la punta del pie. Si te cuesta hablar, baja el ritmo.','c',[7,62,-38,-12,-55,-45,45,35,115],[7,-12,-55,62,-38,35,115,-45,45],0,.7],
sentadilla:['Sentadilla','piernas','cmg','r',12,'Lleva la cadera hacia atrás, como si te sentaras, con los talones en el suelo.','p',[2,2,-2,12,14],[38,82,-27,84,88],0,3],
copa:['Sentadilla con mancuerna','piernas','mg','r',10,'Mancuerna pegada al pecho y espalda larga.','p',[2,2,-2,28,140],[30,82,-26,30,140],'m',3],
estocada:['Estocada hacia atrás','piernas','cmg','r',10,'Da el paso atrás y baja derecho. Las repeticiones son por pierna.','p',[2,2,-2,2,-2,8,14,8,14],[4,74,-6,-14,-84,8,40,8,40],0,3],
estocadam:['Estocada con mancuernas','piernas','mg','r',8,'Brazos sueltos al costado. Las repeticiones son por pierna.','p',[2,2,-2,2,-2,0,2,0,2],[4,74,-6,-14,-84,0,2,0,2],'m',3],
pesomuerto:['Peso muerto','piernas','mg','r',10,'Cadera atrás, espalda larga y el peso cerca de las piernas.','p',[3,2,-2,3,3],[72,14,-12,2,2],'m',3.4],
puente:['Puente de glúteos','piernas','cmg','r',14,'Aprieta los glúteos arriba un segundo y baja lento.','p',[-90,152,16,90,90],[-116,112,20,84,84],0,2.8],
flexion:['Flexión de brazos','empuje','cmg','r',8,'Cuerpo en una sola línea. Si cuesta mucho, hazla con rodillas apoyadas.','p',[65,-65,-65,0,0],[84,-84,-84,-72,74],0,2.8],
flexionr:['Flexión con rodillas','empuje','cmg','r',10,'Desde las rodillas hasta la cabeza, una línea recta.','p',[53,-53,-98,0,0],[80,-80,-100,-70,74],0,2.8],
fondos:['Fondos en silla','empuje','cmg','r',8,'La silla firme contra la pared. Baja solo hasta donde el hombro no moleste.','m',[2,70,18,-14,-2],[4,96,10,-68,14],'silla',2.8],
hombro:['Press de hombros','empuje','mg','r',10,'Aprieta el abdomen y no arquees la espalda.','p',[0,2,-2,42,168],[0,2,-2,172,178],'m',2.8],
banca:['Press en banca','empuje','g','r',10,'Pies firmes en el suelo. Con peso alto, pide que alguien te acompañe.','c',[-90,72,4,178,180],[-90,72,4,34,206],'banca',3],
frontal:['Elevación frontal','empuje','mg','r',10,'Peso liviano y sin balancear el cuerpo.','p',[0,2,-2,4,6],[0,2,-2,88,90],'m',2.8],
remo:['Remo inclinado','tirón','mg','r',10,'Lleva los codos hacia atrás y junta las escápulas.','p',[58,16,-14,0,2],[58,16,-14,-58,8],'m',2.6],
curl:['Curl de bíceps','tirón','mg','r',12,'Codos quietos al costado del cuerpo.','p',[0,2,-2,0,6],[0,2,-2,4,148],'m',2.6],
dominada:['Dominada','tirón','g','r',6,'Si todavía no sale, usa una banda o la máquina asistida.','b',[2,2,-42,180,180],[-8,10,-45,38,172],'barra',3],
superman:['Superman','tirón','cmg','r',12,'Sube poco, mirando al suelo, y baja con control.','c',[90,-90,-90,92,92],[74,-103,-106,106,108],0,2.8],
perro:['Pájaro y perro','core','cmg','r',10,'Estira brazo y pierna contrarios sin mover la cadera.','p2',[74,0,-90,0,-90,0,0,0,0],[74,-92,-94,0,-90,0,0,94,96],0,3],
plancha:['Plancha','core','cmg','s',30,'Abdomen apretado y cadera a la altura de los hombros. Respira.','p',[77,-77,-77,0,90],[76,-76,-76,0,90],0,3],
escalador:['Escalador','core','cmg','s',30,'Lleva las rodillas al pecho por turnos, a tu ritmo.','m',[65,38,-68,-65,-65,0,0,0,0],[65,-65,-65,38,-68,0,0,0,0],0,1.1],
bicho:['Bicho muerto','core','cmg','r',10,'La espalda baja no se despega del suelo.','c',[-90,178,92,178,92,180,180,180,180],[-90,104,98,178,92,180,180,250,254],0,3],
abdominal:['Abdominal corto','core','cmg','r',12,'Sube solo los hombros, sin tirar del cuello.','p',[-90,150,18,118,122],[-64,150,18,104,106],0,2.6],
pierna:['Estiramiento de piernas','estirar','cmg','s',40,'Sentado, inclínate desde la cadera hasta sentir un tirón suave.','c',[4,90,90,62,66],[46,90,90,76,80],0,5],
lateral:['Elevación lateral','empuje','mg','r',12,'Sube hasta la altura de los hombros, sin balancearte.','p',[0,2,-2,4,6],[0,2,-2,4,6],'m',2.8,[8,84],1,1.15],
posterior:['Vuelo posterior','tirón','mg','r',12,'Espalda larga e inclinada. Abre los brazos y junta las escápulas.','p',[60,16,-14,0,2],[60,16,-14,0,2],'m',2.8,[6,80],1,1],
flexioni:['Flexión inclinada en silla','empuje','cmg','r',10,'La silla firme contra la pared. Cuerpo en una sola línea.','p',[45,-45,-45,0,0],[66,-66,-66,-72,74],'sillap',2.8],
pisom:['Press en el suelo con mancuernas','empuje','mg','r',10,'De espaldas y con las rodillas dobladas. Baja hasta que el codo toque el suelo.','c',[-90,152,16,178,180],[-90,152,16,92,178],'m',2.8,[14,40]],
triceps:['Extensión de tríceps en el suelo','empuje','mg','r',12,'El codo queda quieto apuntando al techo. Baja lento hacia la frente.','c',[-90,152,16,180,180],[-90,152,16,186,262],'m',2.8],
martillo:['Curl martillo alterno','tirón','mg','r',10,'Palmas mirándose. Las repeticiones son por brazo.','p',[0,2,-2,2,-2,0,6,4,140],[0,2,-2,2,-2,4,140,0,6],'m',3.2],
cadera:['Estiramiento de cadera','estirar','cmg','s',40,'Rodilla atrás en el suelo. Cambia de lado a la mitad.','p',[0,72,-8,-30,-92,172,178,172,178],[-6,80,-12,-40,-92,186,192,186,192],0,5]};
const K='mi-rutina-v1',$=i=>document.getElementById(i),lee=()=>{try{return JSON.parse(localStorage.getItem(K))}catch{return null}};
let D=lee()||{},v='hoy',J=null,edi=-1;D.op=Object.assign({l:'c',d:3,t:25,n:1},D.op);D.hist=Array.isArray(D.hist)?D.hist:[];D.kg=D.kg||{};D.dias=(Array.isArray(D.dias)?D.dias:[]).map(d=>({n:String(d.n),ej:(d.ej||[]).filter(e=>E[e.id])})).filter(d=>d.ej.length);D.prox=D.prox||0;
const guarda=()=>{try{localStorage.setItem(K,JSON.stringify(D))}catch{}},hoy=(d=new Date)=>new Intl.DateTimeFormat('sv-SE',{timeZone:'America/Santiago'}).format(d);
const el=(t,p={},...h)=>{const e=Object.assign(document.createElement(t),p);e.append(...h.flat().filter(x=>x!=null&&x!==false));return e},bt=(t,c,f)=>el('button',{className:c,textContent:t,onclick:f});
function arma(){const o=D.op,ne=o.t<=15?4:o.t<=25?6:8,s=o.t<=15?2:3,f=[.7,1,1.25][o.n],z=(n,q)=>{const l=Object.keys(E).filter(k=>E[k][1]===n&&E[k][2].includes(o.l)&&!(o.n===0&&['dominada','flexion','escalador','trote'].includes(k))&&!(o.n>0&&['flexionr','flexioni'].includes(k))),m=o.l==='c'?l:[...l.filter(k=>!E[k][2].includes('c')),...l.filter(k=>E[k][2].includes('c'))];return m[q%m.length]};
 D.dias=[...Array(o.d)].map((_,i)=>{const p=[z('cardio',i),z('piernas',i*2),z('empuje',i),z('tirón',i),z('core',i),z('estirar',i)],x=ne===4?[p[0],p[1],i%2?p[3]:p[2],p[4]]:ne===6?p:[p[0],p[1],p[2],p[3],z('piernas',i*2+1),z('empuje',i+1),p[4],p[5]];
  return{n:'Día '+(i+1),ej:[...new Set(x)].map(k=>({id:k,s:['cardio','estirar'].includes(E[k][1])?1:s,c:E[k][3]==='s'?Math.round(E[k][4]*f/5)*5:Math.max(5,Math.round(E[k][4]*f))}))}});D.prox=0;guarda()}
// ---- persona dibujada, con articulaciones
const L=[54,45,44,31,29],G=Math.PI/180,mix=(a,b,k)=>a.map((x,i)=>x+(b[i]-x)*k),ancho=p=>p.length===5?[p[0],p[1],p[2],p[1],p[2],p[3],p[4],p[3],p[4]]:p;
const seg=(p,a,l)=>[p[0]+Math.sin(a*G)*l,p[1]+Math.cos(a*G)*l];
function huesos(p){const h=[0,0],s=seg(h,180-p[0],L[0]),r=seg(h,p[1],L[1]),t=seg(r,p[2],L[2]),r2=seg(h,p[3],L[1]),t2=seg(r2,p[4],L[2]),c=seg(s,p[5],L[3]),m=seg(c,p[6],L[4]),c2=seg(s,p[7],L[3]),m2=seg(c2,p[8],L[4]);return{h,s,r,t,r2,t2,c,m,c2,m2}}
const caja=e=>e.cj||(e.cj=(()=>{let a=1e9,b=-1e9,y=1e9;for(let i=0;i<=4;i++){const q=situa(e,i/4);for(const k in q)if(Array.isArray(q[k])){a=Math.min(a,q[k][0]);b=Math.max(b,q[k][0]);y=Math.min(y,q[k][1])}const c=cab(q);a=Math.min(a,c[0]);b=Math.max(b,c[0]);y=Math.min(y,c[1])}return[a-22,b+22,y-24]})());
const cab=q=>{let a=Math.atan2(q.s[0]-q.h[0],-(q.s[1]-q.h[1]));if(a<-1.4)a=-1.4;return[q.s[0]+Math.sin(a)*23,q.s[1]-Math.cos(a)*23,a]};
function situa(e,k){const q=huesos(mix(ancho(e[7]),ancho(e[8]),k)),an=e[6],piso=Math.max(q.h[1]+(e[9]==='banca'?0:9),q.s[1]+7,q.r[1]+5,q.r2[1]+5,q.t[1]+5,q.t2[1]+5,/^silla/.test(e[9])?-1e9:q.m[1]+3,/^silla/.test(e[9])?-1e9:q.m2[1]+3),u=an==='m'?q.m:an==='p2'?q.t2:an==='p'?q.t:an==='b'?q.m:[0,0],dy=an==='b'?-180-q.m[1]:e[9]==='silla'?-44-q.m[1]:-piso;for(const n in q)q[n]=[q[n][0]-u[0],q[n][1]+dy];return q}
function dibuja(cv,id,t){const e=E[id],r=cv.getBoundingClientRect(),w=r.width,h=r.height,z=Math.min(3,devicePixelRatio||1);if(!w)return;if(cv.width!==Math.round(w*z)){cv.width=Math.round(w*z);cv.height=Math.round(h*z)}const c=cv.getContext('2d'),[a,b,y]=caja(e),k=Math.min((w*.86)/(b-a),(h*.8)/-y,2.4);c.setTransform(k*z,0,0,k*z,(w/2-(a+b)/2*k)*z,h*.9*z);c.clearRect(-900,-900,1800,1800);
 const q=situa(e,.5-.5*Math.cos(t/e[10]*Math.PI*2)),li=(f,g,...p)=>{c.strokeStyle=f;c.lineWidth=g;c.lineCap=c.lineJoin='round';c.beginPath();p.forEach((x,i)=>i?c.lineTo(...x):c.moveTo(...x));c.stroke()},bo=(x,y,r,f)=>{c.fillStyle=f;c.beginPath();c.arc(x,y,r,0,7);c.fill()},PI='#E8B08C',P2='#C98C68',RO='#2F9E8F',R2='#227A6E',PA='#3A3F6B',A2='#2A2E52',ZA='#FFFFFF';
 c.fillStyle='rgba(60,30,20,.16)';c.beginPath();c.ellipse((a+b)/2,2,(b-a)*.42,6,0,0,7);c.fill();
 if(e[9]==='silla'){li('#A86B45',7,[q.m[0]-34,-41],[q.m[0]+6,-41]);li('#8A5636',5,[q.m[0]-31,-38],[q.m[0]-31,0]);li('#8A5636',5,[q.m[0]+3,-38],[q.m[0]+3,0]);li('#A86B45',6,[q.m[0]-33,-41],[q.m[0]-38,-92])}
 if(e[9]==='banca'){li('#444A72',11,[-74,3-0+q.h[1]+9],[12,q.h[1]+12]);li('#6A7096',6,[-60,q.h[1]+14],[-60,0]);li('#6A7096',6,[0,q.h[1]+14],[0,0])}
 if(e[9]==='barra'){li('#6A7096',7,[-46,-181],[46,-181])}
 const pie=(p,r,f)=>{const g=Math.atan2(p[0]-r[0],p[1]-r[1]),d=Math.abs(g)>.95&&p[1]>-14?[p[0]+(g<0?-1:1)*2,p[1]+3]:0;d&&Math.abs(g)>1.2?li(f,9,p,[p[0]+Math.sin(g)*4,p[1]+1]):li(f,9,[p[0]-Math.cos(g)*1,p[1]+Math.sin(g)*1],[p[0]+Math.cos(g)*13,p[1]-Math.sin(g)*13])},man=(m,peso)=>{if(peso){li('#3B3F58',5,[m[0]-10,m[1]+2],[m[0]+10,m[1]+2]);li('#23263A',10,[m[0]-11,m[1]-2],[m[0]-11,m[1]+6]);li('#23263A',10,[m[0]+11,m[1]-2],[m[0]+11,m[1]+6])}};
 // lado de atras
 li(P2,11,q.s,q.c2);li(P2,9,q.c2,q.m2);li(R2,14,q.s,mitad(q.s,q.c2,.55));bo(...q.m2,5.5,P2);li(A2,18,q.h,q.r2);li(A2,14,q.r2,mitad(q.r2,q.t2,.86));pie(q.t2,q.r2,'#D9D3E4');
 // tronco, cuello y cabeza
 const H=cab(q),g=H[2];li(PI,10,q.s,[q.s[0]+Math.sin(g)*13,q.s[1]-Math.cos(g)*13]);li(RO,25,mitad(q.s,q.h,.12),mitad(q.s,q.h,.62));li(RO,22,mitad(q.s,q.h,.6),mitad(q.s,q.h,.86));li(PA,22,mitad(q.s,q.h,.93),q.h);
 c.save();c.translate(H[0],H[1]);c.rotate(g);bo(-12,-7,7,'#4A2B22');bo(-17,-3,5,'#4A2B22');c.fillStyle='#4A2B22';c.beginPath();c.ellipse(-2,-4,15,15,0,0,7);c.fill();c.fillStyle=PI;c.beginPath();c.ellipse(2.5,1,11.5,13.5,0,0,7);c.fill();c.beginPath();c.ellipse(13,2.5,3,2.3,0,0,7);c.fill();c.fillStyle='#4A2B22';c.beginPath();c.ellipse(-1,-10,13,6.5,-.12,0,7);c.fill();bo(-4,2.5,3.2,PI);c.fillStyle='#fff';c.beginPath();c.ellipse(7.5,-.5,2.6,2.9,0,0,7);c.fill();const ab=(t%3.6)>.14;ab?bo(8.3,-.3,1.7,'#2B1A18'):li('#2B1A18',1.2,[5.6,0],[10,0]);li('#4A2B22',1.7,[5,-5.6],[10,-6]);li('#B5533F',1.6,[6.5,7.6],[8.8,8.6],[11,7.2]);c.fillStyle='rgba(226,100,80,.3)';c.beginPath();c.arc(4,5,2.8,0,7);c.fill();c.restore();
 // lado de adelante
 li(PA,19,q.h,q.r);li(PA,15,q.r,mitad(q.r,q.t,.86));pie(q.t,q.r,ZA);li(PI,12,q.s,q.c);if(e[9]==='banca'){bo(q.m[0],q.m[1],17,'#23263A');bo(q.m[0],q.m[1],11,'#4A5078')}li(PI,10,q.c,q.m);li(RO,15.5,q.s,mitad(q.s,q.c,.58));man(q.m,e[9]==='m');bo(...q.m,6,PI)}
const mitad=(a,b,k)=>[a[0]+(b[0]-a[0])*k,a[1]+(b[1]-a[1])*k],quieto=matchMedia('(prefers-reduced-motion:reduce)').matches;
const mono=(id,c)=>{const x=el('canvas',{className:c||''});x.dataset.id=id;x.setAttribute('role','img');x.setAttribute('aria-label','Cómo se hace: '+E[id][0]);return x};
// ---- personaje 3D propio: cuerpo por perfiles, con los músculos pintados por zona
let T3=null,R3=null,ES=null,CA=null,CU=null;const COL={piel:[.80,.55,.41],ropa:[.13,.36,.40],pant:[.16,.18,.26],zap:[.88,.88,.92],pelo:[.17,.09,.07],mus:[1,.22,.09]};
async function carga3(){for(const u of['https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.module.min.js','https://cdnjs.cloudflare.com/ajax/libs/three.js/0.160.0/three.module.min.js'])try{T3=await import(u);break}catch{}
 if(!T3)return;try{R3=new T3.WebGLRenderer({antialias:true,alpha:true,preserveDrawingBuffer:true})}catch{T3=null;return}
 ES=new T3.Scene;CA=new T3.PerspectiveCamera(24,1,1,4000);ES.add(new T3.HemisphereLight('#fff4e6','#3b4658',1.5));const k=new T3.DirectionalLight('#fff',2.6);k.position.set(200,420,300);ES.add(k);const b=new T3.DirectionalLight('#8fd0ff',1.5);b.position.set(-260,160,-260);ES.add(b);CU=cuerpo();ES.add(CU.g);MIN.clear();ultM='';document.querySelectorAll('canvas').forEach(c=>c.dataset.l='')}
const lerp=(t,y)=>{for(let i=1;i<t.length;i++)if(y<=t[i][0]){const a=t[i-1],b=t[i],k=(y-a[0])/(b[0]-a[0]||1),s=k*k*(3-2*k);return a.map((v,j)=>v+(b[j]-v)*s)}return t.at(-1)};
// perfil: [altura 0..1, adelante, atrás, lado]; zona(y, ángulo 0=adelante, z) devuelve nombre de músculo o color
function pieza(L,per,color,zona){const N=36,M=28,p=[],i=[],zs=[];for(let a=0;a<=M;a++){const y=a/M,[,f,b,l]=lerp(per,y);for(let k=0;k<=N;k++){const t=k/N*Math.PI*2,c=Math.cos(t),s=Math.sin(t);p.push((c>0?f:b)*c,y*L,l*s);zs.push([y,t>Math.PI?t-Math.PI*2:t])}}for(let a=0;a<M;a++)for(let k=0;k<N;k++){const q=a*(N+1)+k;i.push(q,q+N+1,q+1,q+1,q+N+1,q+N+2)}
 const g=new T3.BufferGeometry;g.setAttribute('position',new T3.Float32BufferAttribute(p,3));g.setIndex(i);g.computeVertexNormals();const n=g.attributes.normal;for(let a=0;a<=M;a++){const x=a*(N+1),z=x+N;for(const h of['X','Y','Z']){const v=(n['get'+h](x)+n['get'+h](z))/2;n['set'+h](x,v);n['set'+h](z,v)}}g.setAttribute('color',new T3.Float32BufferAttribute(new Float32Array(p.length),3));const m=new T3.Mesh(g,new T3.MeshStandardMaterial({vertexColors:true,roughness:.62,side:T3.DoubleSide}));m.matrixAutoUpdate=true;
 m.pinta=on=>{const c=g.attributes.color;zs.forEach(([y,t],j)=>{const base=color(y,t),z=zona?.(y,t);let w=0;if(z)for(const[k,v]of Object.entries(z))if(on.has(k))w=Math.max(w,v);c.setXYZ(j,...base.map((v,h)=>(v+(COL.mus[h]-v)*w)**1.6))});c.needsUpdate=true};m.pinta(new Set);return m}
const su=(d,a=.16)=>Math.max(0,Math.min(1,.5+d/a)),zo=(y,a,b,t,c,w)=>su(y-a,.07)*su(b-y,.07)*su(w-Math.abs(Math.atan2(Math.sin(t-c),Math.cos(t-c))),.3);
function cuerpo(){const g=new T3.Group,q={},on=(n,m)=>(g.add(m),q[n]=m),P=()=>COL.piel,bola=(r,c,x=1,y=1,z=1)=>{const m=new T3.Mesh(new T3.SphereGeometry(r,20,16),new T3.MeshStandardMaterial({color:new T3.Color(...c.map(v=>v**1.6)),roughness:.65}));m.scale.set(x,y,z);return m};
 // tronco: de la cadera a los hombros
 on('tr',pieza(L[0]+12,[[0,1,1,1],[.03,11,13,15],[.12,13,15.5,18],[.24,11.5,11.5,15.6],[.38,11,10,14],[.55,13,12,16.5],[.7,15,13.5,19.5],[.8,14,13,21],[.87,11,11.5,19],[.93,7,8,11],[1,5.4,5.8,5.6]],(y,t)=>y<.2?COL.pant:y<.86-.05*Math.cos(t)&&!(y>.8&&Math.abs(Math.sin(t))>.93)?COL.ropa:COL.piel,(y,t)=>({pec:zo(y,.6,.82,t,0,1.05)*(1-.55*zo(y,.5,.9,t,0,.07)),abd:zo(y,.2,.57,t,0,.75),esp:Math.max(zo(y,.42,.84,t,Math.PI,1.15),zo(y,.2,.45,t,Math.PI,.5)),glu:zo(y,.02,.2,t,Math.PI,1.2),tra:zo(y,.8,.96,t,Math.PI,1.7)})));
 for(const s of[1,2]){on('mu'+s,pieza(L[1],[[0,7.2,7,7.4],[.08,8,7.6,8],[.25,9,8.6,8.6],[.55,11.6,10.6,10.6],[.8,12.2,12.4,11.8],[.94,11,13,11.4],[1,8,10,9]],y=>y>.42?COL.pant:COL.piel,(y,t)=>({cua:zo(y,.16,.9,t,0,1.15),isq:zo(y,.12,.82,t,Math.PI,1.05),glu:zo(y,.8,1.1,t,Math.PI,1.2)})));
  on('pi'+s,pieza(L[2],[[0,4.4,5,4.4],[.12,4.4,5,4.6],[.35,5.6,7.4,6],[.65,6.7,10.6,7.8],[.85,7,8.6,7.6],[1,7.2,7,7.4]],y=>y<.17?COL.zap:COL.piel,(y,t)=>({pan:zo(y,.38,.93,t,Math.PI,1.2)})));
  on('br'+s,pieza(L[3],[[0,5,5,4.8],[.12,5.2,5.4,5],[.45,7.2,6.8,6],[.7,7.2,7.4,6.8],[.88,8.4,8.4,8],[1,6.5,6.5,6.5]],y=>y>.66?COL.ropa:COL.piel,(y,t)=>({bic:zo(y,.14,.7,t,0,1.2),tri:zo(y,.14,.72,t,Math.PI,1.2),hom:su(y-.62,.1)})));
  on('an'+s,pieza(L[4],[[0,3.2,3.2,2.7],[.2,3.4,3.4,3],[.6,5,5.2,4.7],[.85,5.6,5.6,5],[1,5,5,4.8]],P,(y,t)=>({bic:0})));
  const h=on('ho'+s,bola(8.4,COL.ropa,1,.95,.9));h.zona='hom';q['ro'+s]=on('ro'+s,bola(7.3,COL.piel));on('co'+s,bola(5,COL.piel));
  const pie=new T3.Group,z=bola(6,COL.zap,1.75,.82,.95);z.position.set(5.5,-1.5,0);const su_=bola(6,[.95,.62,.25],1.85,.34,1);su_.position.set(5.6,-4.6,0);pie.add(z,su_);on('pe'+s,pie);
  const ma=new T3.Group,pa=bola(4.4,COL.piel,.85,1.15,.6);pa.position.y=-3;ma.add(pa);for(let i=0;i<4;i++){const d=bola(1.55,COL.piel,1,2.7,1);d.position.set(-2.6+i*1.75,-8.6+Math.abs(i-1.5)*.7,0);ma.add(d)}const pu=bola(1.7,COL.piel,1,2.2,1);pu.position.set(3.4,-4.4,2);pu.rotation.z=.5;ma.add(pu);on('ma'+s,ma);
  const pe=new T3.Group,mt=new T3.MeshStandardMaterial({color:'#59616b',metalness:.6,roughness:.35}),ne=new T3.MeshStandardMaterial({color:'#22262c',roughness:.5}),ci=(r,l,m,z)=>{const o=new T3.Mesh(new T3.CylinderGeometry(r,r,l,24),m);o.rotation.x=Math.PI/2;o.position.z=z;pe.add(o)};ci(1.6,22,mt,0);for(const z of[-10,10]){ci(6.6,5,ne,z);ci(5.2,3,ne,z+Math.sign(z)*3.6)}pe.position.y=-5;ma.add(pe);ma.pesa=pe}
 // cabeza
 const c=new T3.Group,cr=bola(12,COL.piel,.95,1.12,.84),pel=new T3.Mesh(new T3.SphereGeometry(12.9,28,20,0,Math.PI*2,0,Math.PI*.56),new T3.MeshStandardMaterial({color:'#2b1812',roughness:.85}));pel.scale.set(.98,1.13,.9);pel.rotation.z=.5;pel.position.set(-.7,.6,0);const mo=bola(5.6,COL.pelo);mo.position.set(-12.5,8,0);const na=bola(1.9,COL.piel,1.1,1.25,.8);na.position.set(11.6,-1,0);c.add(cr,pel,mo,na);for(const z of[-1,1]){const o=bola(2.4,COL.piel,.7,1.25,.6);o.position.set(-.5,-1,z*10);const j=bola(1.35,[.12,.06,.05],.6,1.15,1);j.position.set(10.3,1.6,z*3.9);const ce=bola(1.2,COL.pelo,.5,.35,1.9);ce.position.set(10.3,4.8,z*4);c.add(o,j,ce)}const bo=bola(1.1,[.68,.28,.24],.5,.5,2.4);bo.position.set(10,-6.4,0);c.add(bo);on('cz',c);
 // cosas
 const made=new T3.MeshStandardMaterial({color:'#8a6344',roughness:.7}),osc=new T3.MeshStandardMaterial({color:'#3b4149',roughness:.6}),X=(w,h,d,x,y,z,m,o)=>{const b=new T3.Mesh(new T3.BoxGeometry(w,h,d),m);b.position.set(x,y,z);o.add(b)},si=new T3.Group;X(42,4,42,0,42,0,made,si);for(const[x,z]of[[-18,-18],[18,-18],[-18,18],[18,18]])X(4,42,4,x,21,z,made,si);X(4,50,4,-19,68,-18,made,si);X(4,50,4,-19,68,18,made,si);for(const y of[62,76,90])X(3,6,40,-19,y,0,made,si);on('silla',si);
 const ba=new T3.Group;X(96,7,28,0,-3.5,0,osc,ba);on('banca',ba);const bq=new T3.Group;for(const[x,z]of[[-40,-10],[-40,10],[34,-10],[34,10]])X(5,1,5,x,.5,z,osc,bq);on('patas',bq);const br=new T3.Mesh(new T3.CylinderGeometry(2.2,2.2,150,16),new T3.MeshStandardMaterial({color:'#8c96a1',metalness:.7,roughness:.3}));br.rotation.x=Math.PI/2;on('barra',br);const di=new T3.Group;for(const z of[-62,-56,56,62]){const d=new T3.Mesh(new T3.CylinderGeometry(19,19,4.5,32),osc);d.rotation.x=Math.PI/2;d.position.z=z;di.add(d)}on('discos',di);
 const so=new T3.Mesh(new T3.CircleGeometry(1,48),new T3.ShaderMaterial({transparent:true,depthWrite:false,vertexShader:'varying vec2 v;void main(){v=uv;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}',fragmentShader:'varying vec2 v;void main(){float d=length(v-.5)*2.;gl_FragColor=vec4(0.,0.,0.,.5*smoothstep(1.,.1,d));}'}));so.rotation.x=-Math.PI/2;on('som',so);return{g,q}}
function pone(id,k){const e=E[id],s=situa(e,k),q=CU.q,ab=e[11]?(e[11][0]+(e[11][1]-e[11][0])*k)*G:.1,V=(p,z)=>new T3.Vector3(p[0],-p[1],z),Z=new T3.Vector3(0,0,1),une=(m,a,b,lat=0)=>{const y=a.clone().sub(b).normalize(),x=y.clone().cross(Z).normalize(),z=x.clone().cross(y);m.position.copy(b);m.quaternion.setFromRotationMatrix(new T3.Matrix4().makeBasis(x,y,z))};
 const h=V(s.h,0),so=V(s.s,0),d=so.clone().sub(h).normalize();une(q.tr,so.clone().addScaledVector(d,12),h.clone().addScaledVector(d,-3));
 for(const[n,sg,r,t,c,m]of[[1,1,s.r,s.t,s.c,s.m],[2,-1,s.r2,s.t2,s.c2,s.m2]]){const H=V(s.h,sg*9.5),K=V(r,sg*11),A=V(t,sg*11.5);une(q['mu'+n],H,K);une(q['pi'+n],K,A);q['ro'+n].position.copy(K);
  const S=V(s.s,sg*19.5).addScaledVector(d,-3),tl=(a,b,l)=>new T3.Vector3((b[0]-a[0])/l,-(b[1]-a[1])/l,0),u=tl(s.s,c,L[3]),f=tl(c,m,L[4]),ap=(v,x)=>v.clone().multiplyScalar(Math.cos(x)).add(new T3.Vector3(0,0,sg*Math.sin(x))),C=S.clone().addScaledVector(ap(u,ab),L[3]),M=C.clone().addScaledVector(ap(f,e[11]?ab:.02),L[4]);une(q['br'+n],S,C);une(q['an'+n],C,M);q['ho'+n].position.copy(S);q['co'+n].position.copy(C);
  const ma=q['ma'+n];une(ma,C,M);ma.pesa.visible=e[9]==='m';const apo=M.y<9||e[9]==='silla'||e[9]==='sillap';if(apo){ma.position.y+=1.5;ma.rotation.set(0,0,Math.PI/2);ma.position.x-=0}
  const pie=q['pe'+n];pie.position.copy(A);const a=Math.atan2(t[0]-r[0],t[1]-r[1]),ac=Math.abs(a)>1.2&&-t[1]<18;pie.rotation.set(0,0,a>.5&&!ac?a:ac?(a<0?-Math.PI/2+.25:Math.PI/2):a<-.5?Math.max(-1.35,a):0)}
 const c=cab(s);q.cz.position.set(c[0]+2,-c[1]+3,0);q.cz.rotation.set(0,0,-c[2]);
 q.silla.visible=e[9]==='silla'||e[9]==='sillap';if(q.silla.visible){q.silla.position.set(s.m[0]+(e[9]==='silla'?-10:10),0,0);q.silla.rotation.y=e[9]==='silla'?0:Math.PI}q.banca.visible=q.patas.visible=e[9]==='banca'||e[9]==='bancam';if(q.banca.visible){const y=-s.h[1]-12;q.banca.position.set(-32,y,0);q.patas.position.set(-32,0,0);q.patas.scale.y=Math.max(1,y-7)}
 if(e[9]==='bancam')q.ma1.pesa.visible=q.ma2.pesa.visible=true;q.barra.visible=e[9]==='barra'||e[9]==='banca';q.discos.visible=e[9]==='banca';if(q.barra.visible){q.barra.position.set(s.m[0],-s.m[1]+(e[9]==='barra'?2:5),0);q.discos.position.copy(q.barra.position)}
 const[a,b]=caja(e);q.som.position.set((a+b)/2,-.6,0);q.som.scale.set((b-a)*.56,38,1);const pi=Math.min(-s.t[1],-s.t2[1])}
let ultM='';function pintaM(l){const k=l.join();if(k===ultM)return;ultM=k;const on=new Set(l);if(on.has('hom'))on.add('hom');for(const m of Object.values(CU.q)){m.pinta?.(on);if(m.zona)m.material.color.setRGB(...(on.has(m.zona)?COL.mus:COL.ropa).map(v=>v**1.6))}}
const MIN=new Map;// dibuja en un lienzo: ejercicio (id) o músculo (m:zona)
function pinta3(cv,id,t){const r=cv.getBoundingClientRect(),z=Math.min(2,devicePixelRatio||1),w=Math.round(r.width*z),h=Math.round(r.height*z);if(!w||!h)return;const x=id+w+'x'+h;let im=t==null&&MIN.get(x);if(cv.width!==w||cv.height!==h){cv.width=w;cv.height=h}const g=cv.getContext('2d');if(!im){R3.setSize(w,h,false);CA.aspect=w/h;let c,az,al,W,H;
  if(id.startsWith('m:')){const m=id.slice(2),at=['esp','glu','isq','tra'].includes(m);pone('_pie',0);pintaM(m==='bra'?['bic','tri']:m==='pie'?['cua','isq','glu','pan']:[m]);CU.q.som.visible=false;const pi=m==='pie';c=[0,pi?62:122,0];az=at?-1.25:1.2;al=.05;W=pi?96:66;H=W}
  else{const e=E[id],[a,b,y]=caja(e);pone(id,t==null?(e[12]??1):.5-.5*Math.cos(t/e[10]*Math.PI*2));pintaM(MUS[id]||[]);CU.q.som.visible=true;c=[(a+b)/2,-y/2-2,0];az=e[13]??.62;al=.2;W=(b-a)*Math.cos(az)+52;H=-y+14}
  const T=Math.tan(CA.fov/2*G),ds=Math.max(H/2/T,W/2/T/CA.aspect)*1.06+30;CA.position.set(c[0]+Math.sin(az)*Math.cos(al)*ds,c[1]+Math.sin(al)*ds,c[2]+Math.cos(az)*Math.cos(al)*ds);CA.lookAt(...c);CA.updateProjectionMatrix();R3.render(ES,CA);im=R3.domElement;if(t==null){const o=document.createElement('canvas');o.width=w;o.height=h;o.getContext('2d').drawImage(im,0,0);MIN.set(x,o);im=o}}g.clearRect(0,0,w,h);g.drawImage(im,0,0,w,h)}
// ---- Calendario de entrenamiento, compartido por la oficina y Mi rutina
const diasE=x=>{const o=x?.op||{};return Array.isArray(o.w)&&o.w.length?o.w:({2:[0,3],3:[0,2,4],4:[0,1,3,4],5:[0,1,2,3,4]})[o.d]||[0,2,4]},ymdE=(a,m,d)=>a+'-'+String(m).padStart(2,'0')+'-'+String(d).padStart(2,'0');
function calE(x,k,h){const[a,m]=k.split('-').map(Number),w=diasE(x),H=new Set((x?.hist||[]).map(z=>z.f)),ini=x?.op?.ini||[...H].sort()[0]||h,n=new Date(a,m,0).getDate(),v=(new Date(a,m-1,1).getDay()+6)%7,l=Array(v).fill(null);for(let d=1;d<=n;d++){const f=ymdE(a,m,d),t=!!x?.dias?.length&&w.includes((v+d-1)%7),si=H.has(f);l.push({d,f,hoy:f===h,e:si?'si':t?f<h?(f>=ini?'no':''):'toca':''})}return l}
function proxE(x,h,n=3){const s=[],D=x?.dias||[];if(!D.length)return s;const w=diasE(x),H=new Set((x.hist||[]).map(z=>z.f)),d=new Date(h+'T12:00');for(let i=0,j=x.prox||0;i<28&&s.length<n;i++){const f=ymdE(d.getFullYear(),d.getMonth()+1,d.getDate());if(w.includes((d.getDay()+6)%7)&&!H.has(f))s.push({f,n:D[j++%D.length].n});d.setDate(d.getDate()+1)}return s}
const NOME={si:'hecho',no:'no lo hice',toca:'te toca','':'libre'};
const calDom=(x,k,h)=>el('div',{className:'calm'},...[...'LMMJVSD'].map(t=>el('span',{className:'s',textContent:t})),...calE(x,k,h).map(z=>{if(!z)return el('i');const b=el('b',{textContent:z.d,className:z.e+(z.hoy?' hoy':'')});b.setAttribute('aria-label',z.d+', '+NOME[z.e]);return b})),leyE=()=>el('p',{className:'s leye'},el('i',{className:'si'}),'Hecho ',el('i',{className:'toca'}),'Te toca ',el('i',{className:'no'}),'No lo hice'),cuandoE=z=>new Date(z.f+'T12:00').toLocaleDateString('es-CL',{weekday:'long',day:'numeric',month:'long'})+': '+z.n;
const MUS={sentadilla:['cua','glu'],copa:['cua','glu'],estocada:['cua','glu'],estocadam:['cua','glu'],pesomuerto:['isq','glu','esp'],puente:['glu','isq'],flexion:['pec','tri','hom'],flexionr:['pec','tri'],flexioni:['pec','tri','hom'],fondos:['tri','pec'],hombro:['hom','tri'],banca:['pec','tri'],pisom:['pec','tri'],frontal:['hom'],lateral:['hom'],posterior:['hom','esp'],triceps:['tri'],remo:['esp','bic'],curl:['bic'],martillo:['bic'],dominada:['esp','bic'],superman:['esp','glu'],perro:['abd','esp'],plancha:['abd'],escalador:['abd','cua'],bicho:['abd'],abdominal:['abd'],marcha:['cua'],trote:['cua','pan'],pierna:['isq'],cadera:['cua']},GRU={pec:'Pecho',esp:'Espalda',tra:'Espalda',hom:'Hombros',bic:'Brazos',tri:'Brazos',abd:'Abdomen',cua:'Piernas',isq:'Piernas',glu:'Piernas',pan:'Piernas'},FIG={Pecho:'pec',Espalda:'esp',Hombros:'hom',Brazos:'bra',Abdomen:'abd',Piernas:'pie'},grupos=id=>[...new Set((MUS[id]||[]).map(m=>GRU[m]))];
const ZON=[['empuje','Empujar'],['tirón','Tirar'],['piernas','Piernas'],['core','Abdomen y centro'],['cardio','Entrar en calor'],['estirar','Estirar']];
Object.defineProperty(E,'_pie',{value:['','_','','r',1,'','p',[0,2,-2,4,6],[0,2,-2,4,6],0,3,[13,13]]});
const KP='panel-ia',AN='mi-rutina-antes';let vd=Math.min(D.vd??D.prox??0,Math.max(0,D.dias.length-1)),ab=-1,como=false,per=30,ocup=false;v='ent';D.nota=D.nota||{};D.op={des:60,lb:false,...D.op};if(D.dias.length&&!D.op.ini){D.op.ini=hoy();guarda()}let mesC=hoy().slice(0,7);if(D.J&&(Date.now()-D.J.ini>216e5||!D.dias[D.J.d]))fuera();
function fuera(){for(const d of D.dias)for(const e of d.ej){delete e.h;delete e.hc}D.J=null;guarda()}
const I=(d,f)=>`<svg viewBox="0 0 24 24" fill="${f?'currentColor':'none'}" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${d}"/></svg>`,IC={pesa:I('M3 9v6M6 6v12M18 6v12M21 9v6M6 12h12'),bar:I('M5 20v-6M12 20V9M19 20V4'),yo:I('M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8M4 21c0-4 4-6 8-6s8 2 8 6'),ch:I('M12 3l2.2 6.8L21 12l-6.8 2.2L12 21l-2.2-6.8L3 12l6.8-2.2z',1),x:I('M6 6l12 12M18 6L6 18'),ok:I('M5 13l5 5L20 7'),mas:I('M12 5v14M5 12h14'),pun:I('M5 12h.01M12 12h.01M19 12h.01'),cam:I('M4 8h15l-4-4M20 16H5l4 4'),his:I('M12 7v5l3 2M4 12a8 8 0 1 0 3-6L4 8M4 3v5h5'),ver:I('M8 5l11 7-11 7z',1)};
const bi=(ic,t,c,f)=>{const b=bt('',c,f);b.innerHTML=IC[ic];if(t&&!/red|\br\b/.test(c))b.append(t);else b.setAttribute('aria-label',t);return b},pre=(b,s)=>(b.setAttribute('aria-pressed',!!s),b);
const lb=()=>D.op.lb,uni=()=>lb()?'lb':'kg',ve=k=>lb()?Math.round(k*2.20462*2)/2:+(+k).toFixed(2),aKg=x=>lb()?+(x/2.20462).toFixed(3):x,num=x=>String(x).replace('.',',');
const seg_=e=>E[e.id][3]==='s',filas=e=>e.r?.length?e.r:Array.from({length:e.s||1},()=>[e.c,D.kg[e.id]||0]),fija=(e,r)=>{e.r=r.map(x=>[x[0],x[1]]);e.s=r.length;e.c=r[0][0];const k=Math.max(...r.map(x=>x[1]));if(k)D.kg[e.id]=k;else delete D.kg[e.id];guarda()},resu=e=>{const r=filas(e),k=Math.max(...r.map(x=>x[1])),c=r.every(x=>x[0]===r[0][0])?r[0][0]:Math.min(...r.map(x=>x[0]))+' a '+Math.max(...r.map(x=>x[0]));return r.length+' × '+c+(seg_(e)?' seg':'')+(k?' • '+num(ve(k))+' '+uni():'')},hecho=e=>filas(e).every((_,i)=>e.h?.[i]);
const dur=d=>Math.max(5,Math.round(d.ej.reduce((t,e)=>t+filas(e).reduce((a,r)=>a+(seg_(e)?r[0]:r[0]*3)+(D.op.des&&e.s>1?D.op.des:15),0),0)/60)),dia=()=>D.dias[vd];
let ta;function avisa(t){let a=$('av');if(!a){a=el('div',{id:'av'});a.setAttribute('role','status')}($('hoja').open?$('hoja'):document.body).append(a);a.textContent=t;clearTimeout(ta);ta=setTimeout(()=>a.remove(),3200)}
// ---- dibujos
let listo=false;Promise.race([carga3().catch(()=>{T3=null}),new Promise(s=>setTimeout(s,7000))]).then(()=>listo=true);
let u=0;(function gira(n){if(n-u>30){u=n;const top=$('mini').open?$('mini'):$('hoja').open?$('hoja'):document;if(listo)for(const c of top.querySelectorAll('canvas')){const an=c.classList.contains('an')&&!quieto,id=c.dataset.id;if(!an&&c.dataset.l===id)continue;const r=c.getBoundingClientRect();if(!r.width||r.bottom<-60||r.top>innerHeight+60)continue;const t=an?n/1000*(como?.55:1):null;if(R3&&T3)pinta3(c,id,t);else if(!id.startsWith('m:'))dibuja(c,id,t??E[id][10]/2);c.dataset.l=an?'':id}reloj()}requestAnimationFrame(gira)})(0);
const fig=(m,t)=>{const c=el('canvas');c.dataset.id='m:'+m;c.setAttribute('role','img');c.setAttribute('aria-label','Zona: '+t);return c};
// ---- vistas
function ir(x){v=x;pinta();scrollTo(0,0)}
function barra(){const J=D.J;if(!J||!(J.des||J.tm))return null;return el('div',{className:'des'},el('b',{},el('span',{className:'s',textContent:J.tm?'Aguanta ':'Descansa '}),el('span',{className:'re'})),J.des?bt('+15 s','',()=>{J.des+=15000;guarda();reloj()}):null,bt(J.tm?'Terminé':'Saltar','',()=>{if(J.tm)finSerie();else{J.des=0;guarda();todo()}}))}
const todo=()=>{pinta();if($('hoja').open)hoja()};
function pinta(){const m=$('m'),n=$('n');n.replaceChildren();if(!D.dias.length){m.replaceChildren(...opciones(1));return}
 const b=barra();if(b)n.append(b);if(v==='ent'&&dia()?.ej.length)n.append(D.J?bt('Seguir entrenando','p',()=>{vd=D.J.d;const i=dia().ej.findIndex(e=>!hecho(e));abre(i<0?0:i)}):bt('Iniciar entrenamiento','p',()=>{parte();abre(0)}));
 n.append(el('nav',{className:'nav'},el('div',{},[['ent','pesa','Entreno'],['pro','bar','Progreso'],['per','yo','Perfil']].map(([k,i,t])=>{const x=bi(i,t,'',()=>ir(k));if(k===v)x.setAttribute('aria-current','page');return x})),bi('ch','Pedirle un cambio al entrenador','red',entrenador)));
 m.replaceChildren(...(v==='pro'?progreso():v==='per'?opciones():entreno()))}
function entreno(){if(D.J)vd=D.J.d;const d=dia(),sem=lunes(),g=[...new Set(d.ej.flatMap(e=>grupos(e.id)))];
 return[el('div',{className:'cab'},el('h1',{textContent:'Mi rutina'}),bi('pun','Opciones del día','red',menuDia)),el('div',{className:'tira',style:'margin-top:10px'},bi('mas','Agregar un día','red',()=>{if(D.J)return avisa('Termina el entrenamiento primero.');if(D.dias.length>6)return avisa('Ya tienes siete días.');D.dias.push({n:'Día '+(D.dias.length+1),ej:[]});vd=D.dias.length-1;guarda();pinta()}),D.dias.map((x,i)=>pre(bt(x.n+(D.hist.some(h=>h.f>=sem&&h.n===x.n)?' ✓':''),'',()=>{if(D.J&&i!==D.J.d)return avisa('Termina el entrenamiento primero.');vd=D.vd=i;guarda();pinta()}),i===vd))),
 g.length?el('h2',{textContent:'Músculos de hoy'}):null,g.length?el('div',{className:'tira'},g.map(x=>el('div',{className:'mus'},fig(FIG[x],x),x))):null,
 el('div',{className:'cab'},el('h2',{textContent:d.ej.length===1?'1 ejercicio':d.ej.length+' ejercicios'}),d.ej.length?el('span',{className:'s',style:'margin-top:16px',textContent:'unos '+dur(d)+' min'}):null),
 ...d.ej.map((e,i)=>el('div',{className:'ej'+(hecho(e)?' ok':'')},el('button',{className:'fila',onclick(){abre(i)}},mono(e.id),el('span',{},el('b',{textContent:E[e.id][0]}),el('i',{textContent:resu(e)}))),bi('pun','Más opciones de '+E[e.id][0],'r',()=>{ab=i;menu()}))),
 el('div',{style:'margin-top:16px'},bi('mas','Agregar ejercicio','',()=>elige('Agregar ejercicio',id=>{d.ej.push({id,s:3,c:E[id][4]});guarda();pinta()}))),D.J?bt('Terminar entrenamiento','x',termina):null].filter(Boolean)}
const lunes=()=>{const n=new Date(hoy()+'T12:00');n.setDate(n.getDate()-(n.getDay()+6)%7);return hoy(n)};
// ---- hoja del ejercicio
function abre(i){ab=i;como=false;hoja();const h=$('hoja');if(!h.open)h.showModal();h.scrollTop=0}
function hoja(){const d=dia(),e=d.ej[ab];if(!e){$('hoja').close();return}const q=E[e.id],r=filas(e),h=$('hoja'),y=h.scrollTop;
 const c=mono(e.id,'an'),nx=d.ej.findIndex((x,i)=>i>ab&&!hecho(x)),n2=nx<0?d.ej.findIndex((x,i)=>i!==ab&&!hecho(x)):nx,fila=(x,i,cal)=>{const on=cal?e.hc:e.h?.[i],inp=(j,t)=>{const z=el('input',{inputMode:'decimal',value:num(j?ve(x[1]):x[0]),onfocus(){this.select()},onchange(){let w=parseFloat(this.value.replace(',','.'));if(!(w>=0))w=0;const o=[...x];if(j)o[1]=Math.min(600,aKg(w));else o[0]=Math.min(900,Math.max(1,Math.round(w)));if(cal){e.cal=o;x=o;guarda()}else{const rr=filas(e).map(a=>[...a]);rr[i]=o;for(let k=i+1;k<rr.length;k++)if(!e.h?.[k]&&rr[k][j]===x[j])rr[k][j]=o[j];fija(e,rr);hoja()}this.value=num(j?ve(o[1]):o[0])}});z.setAttribute('aria-label',t);return z},no=cal?'calentamiento':'serie '+(i+1),b=bi(q[3]==='s'&&!on&&!cal?'ver':'ok',on?'Desmarcar '+no:q[3]==='s'&&!cal?'Partir '+no:'Marcar '+no,'red',()=>marca(cal?-1:i));b.setAttribute('aria-pressed',!!on);return el('div',{className:'ser'+(on?' ok':'')+(cal?' cal':'')},el('b',{textContent:cal?'C':i+1}),inp(0,(q[3]==='s'?'Segundos, ':'Repeticiones, ')+no),inp(1,'Peso en '+uni()+', '+no),b)};
 const pie=el('div',{id:'n',style:'position:fixed'},barra(),D.J?(n2>=0?bt('Siguiente: '+E[d.ej[n2].id][0],hecho(e)?'p':'',()=>abre(n2)):bt('Terminar entrenamiento','p',termina)):bt('Iniciar entrenamiento','p',()=>{parte();hoja()}));
 h.replaceChildren(...[el('div',{className:'top'},bi('x','Cerrar','red',()=>h.close()),el('span',{className:'s',textContent:(ab+1)+' de '+d.ej.length}),bi('ok','Listo, volver','red si',()=>h.close())),el('div',{className:'dem'},c,el('div',{className:'pie'},el('h2',{textContent:q[0]}),bi('ver',como?'Ocultar':'Cómo hacerlo','',()=>{como=!como;hoja()}))),
 como?el('div',{className:'tar',style:'margin-top:10px'},el('p',{textContent:q[5]}),el('p',{className:'s',textContent:(grupos(e.id).length?'Trabaja: '+grupos(e.id).join(', ').toLowerCase()+'. ':'')+(q[3]==='r'?'Baja lento, respira y para si algo te duele.':'Respira parejo y para si algo te duele.'),style:'margin:0'})):null,
 el('div',{className:'tres'},bi('cam','Reemplazar','',()=>elige('Reemplazar',id=>{d.ej[ab]={id,s:r.length,c:E[id][4]};guarda();todo()},q[1])),bi('his','Historial','',()=>historial(e.id)),bi('pun','Más','',menu)),D.nota[e.id]?el('p',{className:'tar',textContent:D.nota[e.id]}):null,
 el('div',{className:'ser kab'},el('span',{textContent:'Serie'}),el('span',{textContent:q[3]==='s'?'Segundos':'Reps'}),el('span',{textContent:'Peso ('+uni()+')'}),el('span')),e.cal?fila(e.cal,0,1):null,r.map((x,i)=>fila(x,i)),el('div',{className:'fi',style:'display:flex;gap:8px;margin-top:12px'},bi('mas','Agregar serie','',()=>{if(r.length<12){fija(e,[...r,[...r.at(-1)]]);hoja()}}),r.length>1?bt('Quitar la última','x',()=>{fija(e,r.slice(0,-1));if(e.h)e.h.length=Math.min(e.h.length,r.length-1);guarda();hoja()}):null),pie].flat().filter(Boolean));h.scrollTop=y}
function parte(){if(D.J)return;fuera();D.J={d:vd,ini:Date.now(),des:0,tm:0};guarda();despierta()}
function marca(i){parte();despierta();const e=dia().ej[ab],J=D.J;if(i<0){e.hc=!e.hc;J.des=0}else{e.h=e.h||[];if(e.h[i]){e.h[i]=false;J.des=0}else if(seg_(e)&&!J.tm){J.des=0;J.tm=Date.now()+filas(e)[i][0]*1000;J.te=ab;J.ts=i}else return J.tm?finSerie():(e.h[i]=true,J.des=descansa(),guarda(),todo())}guarda();todo()}
const descansa=()=>D.op.des&&dia().ej.some(e=>!hecho(e))?Date.now()+D.op.des*1000:0;
function finSerie(){const J=D.J,e=D.dias[J.d].ej[J.te];J.tm=0;if(e){e.h=e.h||[];e.h[J.ts]=true}J.des=descansa();guarda();todo()}
function reloj(){const J=D.J,f=J&&(J.tm||J.des);if(!f)return;const s=Math.max(0,Math.ceil((f-Date.now())/1000)),t=Math.floor(s/60)+':'+String(s%60).padStart(2,'0');document.querySelectorAll('.re').forEach(x=>{if(x.textContent!==t)x.textContent=t});if(!s){pito();if(J.tm)finSerie();else{J.des=0;guarda();todo()}}}
let bl=null,au=null;const despierta=async()=>{try{au=au||new AudioContext;au.resume?.();if(!bl||bl.released)bl=await navigator.wakeLock?.request('screen')}catch{}},pito=()=>{try{const o=au.createOscillator(),g=au.createGain();o.frequency.value=820;g.gain.value=.12;o.connect(g).connect(au.destination);o.start();o.stop(au.currentTime+.25)}catch{}try{navigator.vibrate?.(200)}catch{}};document.addEventListener('visibilitychange',()=>{if(D.J&&!document.hidden)despierta()});
function termina(){const J=D.J,d=D.dias[J.d],x=d.ej.map(e=>({id:e.id,x:filas(e).filter((_,i)=>e.h?.[i])})).filter(e=>e.x.length),fa=d.ej.reduce((t,e)=>t+filas(e).filter((_,i)=>!e.h?.[i]).length,0),fin=()=>{const m=Math.max(1,Math.round((Date.now()-J.ini)/6e4));if(x.length){D.hist.push({f:hoy(),n:d.n,m,ej:x});D.hist=D.hist.slice(-400);D.prox=(J.d+1)%D.dias.length;vd=D.vd=D.prox}fuera();try{bl?.release()}catch{}$('mini').close();$('hoja').close();v=x.length?'pro':'ent';pinta();scrollTo(0,0);avisa(x.length?'Entrenamiento guardado.':'No quedó nada marcado, así que no se guardó.')};
 if(!fa)return fin();mini('¿Terminar ahora?',el('p',{textContent:x.length?`${fa===1?'Te falta 1 serie':'Te faltan '+fa+' series'}. Se guarda lo que marcaste.`:'Todavía no marcas ninguna serie.'}),bt('Terminar','p',fin),bt('Seguir entrenando','x',()=>$('mini').close()))}
// ---- menús
function mini(t,...h){const m=$('mini');m.replaceChildren(el('div',{className:'top'},el('h2',{textContent:t,style:'margin:0'}),bi('x','Cerrar','red',()=>m.close())),...h.flat().filter(Boolean));if(!m.open)m.showModal();m.scrollTop=0}
const op=(t,f,c='')=>el('button',{className:c,textContent:t,onclick:f}),dos=(a,s,f)=>el('span',{className:'dos'},a.map(([k,t])=>pre(bt(t,'',()=>f(k)),k===s)));
function menu(){const d=dia(),e=d.ej[ab],m=$('mini'),ci=()=>{m.close();todo()},mv=n=>{const j=ab+n;if(j<0||j>=d.ej.length)return;[d.ej[ab],d.ej[j]]=[d.ej[j],d.ej[ab]];ab=j;if(D.J)D.J.tm=0;guarda();ci()};
 mini(E[e.id][0],el('div',{className:'men'},[op(D.nota[e.id]?'Cambiar la nota':'Agregar nota',()=>{const t=el('textarea',{value:D.nota[e.id]||'',maxLength:400,placeholder:'Por ejemplo: usar la silla de la cocina'});t.setAttribute('aria-label','Nota');mini('Nota',t,el('div',{style:'height:12px'}),bt('Guardar','p',()=>{const x=t.value.trim();if(x)D.nota[e.id]=x;else delete D.nota[e.id];guarda();ci()}))}),op(e.cal?'Quitar calentamiento':'Agregar serie de calentamiento',()=>{if(e.cal){delete e.cal;delete e.hc}else{const r=filas(e)[0];e.cal=[r[0],+(r[1]/2).toFixed(2)]}guarda();ci()}),op('Agregar ejercicio después',()=>elige('Agregar ejercicio',id=>{d.ej.splice(ab+1,0,{id,s:3,c:E[id][4]});guarda();todo()})),el('div',{},'Peso en',dos([[false,'kg'],[true,'lb']],lb(),k=>{D.op.lb=k;guarda();todo();menu()})),op('Descanso: '+(D.op.des?D.op.des+' segundos':'apagado'),()=>mini('Descanso entre series',el('div',{className:'men'},[0,30,45,60,90,120,180].map(s=>op((s?s+' segundos':'Apagado')+(s===D.op.des?' ✓':''),()=>{D.op.des=s;guarda();ci()}))))),ab?op('Subir en la lista',()=>mv(-1)):null,ab<d.ej.length-1?op('Bajar en la lista',()=>mv(1)):null].filter(Boolean)),el('div',{className:'men'},op('Quitar ejercicio',()=>{const x=d.ej.splice(ab,1)[0];if(D.J)D.J.tm=0;guarda();$('hoja').close();m.close();pinta();avisa(E[x.id][0]+' salió de la rutina.')},'mal')))}
function menuDia(){const d=dia(),i=el('input',{value:d.n,maxLength:24});if(D.J)return avisa('Termina el entrenamiento primero.');mini('Este día',el('label',{},'Nombre',i),el('div',{style:'height:12px'}),bt('Guardar nombre','p',()=>{d.n=i.value.trim()||d.n;guarda();$('mini').close();pinta()}),el('div',{style:'height:12px'}),D.dias.length>1?el('div',{className:'men'},op('Quitar este día','',''),''):null);const q=$('mini').querySelector('.men button');if(q){q.className='mal';q.onclick=()=>{if(!q.dataset.s){q.dataset.s=1;q.textContent='¿Seguro? Toca de nuevo para quitarlo';return}D.dias.splice(vd,1);vd=0;D.vd=0;D.prox%=D.dias.length;guarda();$('mini').close();pinta()}}}
function elige(t,f,z0){const l=el('div'),b=el('input',{placeholder:'Buscar',type:'search',oninput:()=>li()}),nor=x=>x.normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase(),li=()=>l.replaceChildren(...[...ZON].sort((a,c)=>(c[0]===z0)-(a[0]===z0)).flatMap(([z,n])=>{const k=Object.keys(E).filter(i=>E[i][1]===z&&nor(E[i][0]).includes(nor(b.value)));return k.length?[el('h3',{textContent:n,style:'margin:18px 0 4px'}),...k.map(i=>el('div',{className:'ej'},el('button',{className:'fila',onclick(){$('mini').close();f(i)}},mono(i),el('span',{},el('b',{textContent:E[i][0]}),el('i',{textContent:(grupos(i).join(', ')||n)+(E[i][2].includes('c')?'':E[i][2].includes('m')?', con mancuernas':', gimnasio')})))))]:[]}),l.childNodes.length?'':'');b.setAttribute('aria-label','Buscar ejercicio');li();mini(t,b,l)}
const fec=f=>new Date(f+'T12:00').toLocaleDateString('es-CL',{weekday:'short',day:'numeric',month:'short'}),veces=id=>D.hist.flatMap(h=>(h.ej||[]).filter(e=>e.id===id).map(e=>({f:h.f,x:e.x}))),txs=(id,x)=>x.map(r=>r[0]+(E[id][3]==='s'?' s':'')+(r[1]?' × '+num(ve(r[1]))+' '+uni():'')).join(', ');
function historial(id){const l=veces(id),k=Math.max(0,...l.flatMap(h=>h.x.map(r=>r[1]))),c=Math.max(0,...l.flatMap(h=>h.x.map(r=>r[0])));mini(E[id][0],l.length?[el('p',{textContent:'Tu mejor marca: '+(k?num(ve(k))+' '+uni():c+(E[id][3]==='s'?' segundos':' repeticiones'))}),el('div',{className:'men'},l.slice(-20).reverse().map(h=>el('div',{},el('span',{className:'s',textContent:fec(h.f)}),el('span',{style:'text-align:right',textContent:txs(id,h.x)}))))]:el('p',{className:'s',textContent:'Todavía no lo haces. Cuando marques tus series, aquí queda cuánto hiciste y con qué peso.'}))}
// ---- progreso
const muevC=n=>{const[a,m]=mesC.split('-').map(Number),d=new Date(a,m-1+n,1);mesC=ymdE(d.getFullYear(),d.getMonth()+1,1).slice(0,7);pinta()};
function progreso(){const n=new Date(hoy()+'T12:00'),H=new Set(D.hist.map(x=>x.f)),lu=new Date(lunes()+'T12:00'),se=[...'LMMJVSD'].map((x,i)=>{const d=new Date(lu);d.setDate(lu.getDate()+i);const h=H.has(hoy(d));return el('div',{},x,el('b',{className:h?'h':'',textContent:d.getDate(),title:h?'Entrenaste':''}))}),de=new Date(n);de.setDate(n.getDate()-per+1);const l=D.hist.filter(x=>x.f>=hoy(de)),G6=['Hombros','Abdomen','Brazos','Pecho','Piernas','Espalda'],cu=Object.fromEntries(G6.map(g=>[g,0])),ej={};for(const h of l)for(const e of h.ej||[]){if(!E[e.id])continue;for(const g of grupos(e.id))cu[g]+=e.x.length;const o=ej[e.id]=ej[e.id]||{s:0,k:0,c:0};o.s+=e.x.length;for(const r of e.x){o.k=Math.max(o.k,r[1]);o.c=Math.max(o.c,r[0])}}
 const mx=Math.max(4,...Object.values(cu)),P=(i,r)=>{const a=(-60+i*60)*G;return[200+Math.cos(a)*r,165+Math.sin(a)*r]},pt=G6.map((g,i)=>P(i,cu[g]/mx*92).map(z=>z.toFixed(1)).join()),rad=`<svg class="rad" viewBox="0 0 400 330" role="img" aria-label="Series por grupo muscular: ${G6.map(g=>g+' '+cu[g]).join(', ')}">${[1,2,3,4].map(i=>`<circle cx="200" cy="165" r="${i*23}" fill="none" stroke="#363C43"/>`).join('')}${G6.map((_,i)=>{const[x,y]=P(i,92);return`<path d="M200 165L${x} ${y}" stroke="#363C43"/>`}).join('')}<polygon points="${pt.join(' ')}" fill="#FFB454" fill-opacity=".28" stroke="#FFB454" stroke-width="2.5" stroke-linejoin="round"/>${G6.map((g,i)=>{const[x,y]=P(i,i%3===1?150:128);return`<text x="${x}" y="${y-(i<1||i>4?12:4)}">${g}</text><text class="nu" x="${x}" y="${y+(i<1||i>4?10:18)}">${cu[g]}</text>`}).join('')}</svg>`,sv=el('div',{className:'tar'});sv.innerHTML=rad;const ks=Object.keys(ej).sort((a,b)=>ej[b].s-ej[a].s),mi=l.reduce((t,x)=>t+x.m,0);
 return[el('h1',{textContent:'Progreso'}),el('div',{className:'tar',style:'margin-top:12px'},el('div',{className:'top'},bt('‹','red',()=>muevC(-1)),el('b',{textContent:new Date(mesC+'-15T12:00').toLocaleDateString('es-CL',{month:'long',year:'numeric'})}),bt('›','red',()=>muevC(1))),calDom(D,mesC,hoy()),leyE()),el('h2',{textContent:'Lo que viene'}),...proxE(D,hoy(),4).map(z=>el('p',{textContent:cuandoE(z)[0].toUpperCase()+cuandoE(z).slice(1)})),bt('Cambiar mis días','',()=>ir('per')),el('div',{className:'tira',style:'margin-top:18px'},[[7,'7 días'],[30,'30 días'],[90,'90 días']].map(([k,t])=>pre(bt(t,'',()=>{per=k;pinta()}),k===per))),el('p',{style:'margin-top:8px',textContent:l.length?l.length+(l.length===1?' entrenamiento, ':' entrenamientos, ')+mi+(mi===1?' minuto.':' minutos.'):'Todavía no hay entrenamientos en este período.'}),el('h2',{textContent:'Por grupo muscular'}),el('p',{className:'s',textContent:'Series que hiciste de cada zona.'}),sv,ks.length?el('h2',{textContent:'Por ejercicio'}):null,...ks.map(k=>el('div',{className:'ej'},el('button',{className:'fila',onclick(){historial(k)}},mono(k),el('span',{},el('b',{textContent:E[k][0]}),el('i',{textContent:ej[k].s+(ej[k].s===1?' serie':' series')+', máximo '+(ej[k].k?num(ve(ej[k].k))+' '+uni():ej[k].c+(E[k][3]==='s'?' segundos':' reps'))}))))),D.hist.length?el('h2',{textContent:'Últimos entrenamientos'}):null,D.hist.length?el('div',{className:'men'},D.hist.slice(-8).reverse().map(x=>el('div',{},el('span',{textContent:x.n}),el('span',{className:'s',textContent:fec(x.f)+', '+x.m+' min'})))):null].filter(Boolean)}
// ---- perfil
function opciones(ini){const g=(t,k,l,f)=>el('fieldset',{className:'op'},el('legend',{textContent:t}),l.map(([x,n])=>pre(bt(n,'',()=>{D.op[k]=x;if(k==='d')delete D.op.w;guarda();pinta()}),D.op[k]===x)));
 return[el('h1',{textContent:ini?'Armemos tu rutina':'Perfil'}),el('p',{className:'s',style:'margin-bottom:20px',textContent:ini?'Elige y te la dejo lista. Después puedes cambiar lo que quieras.':'Lo que elijas aquí se usa para armar tu rutina.'}),g('¿Dónde entrenas?','l',[['c','En casa'],['m','Con mancuernas'],['g','Gimnasio']]),g('¿Cuántos días a la semana?','d',[[2,'2'],[3,'3'],[4,'4'],[5,'5']]),el('fieldset',{className:'op'},el('legend',{textContent:'¿Qué días te tocan?'}),['Lun','Mar','Mié','Jue','Vie','Sáb','Dom'].map((n,i)=>pre(bt(n,'',()=>{const w=diasE(D);D.op.w=w.includes(i)?w.filter(x=>x!==i):[...w,i].sort();if(!D.op.w.length)D.op.w=[i];guarda();pinta()}),diasE(D).includes(i)))),g('¿Cuánto rato?','t',[[15,'15 min'],[25,'25 min'],[40,'40 min']]),g('¿Cómo estás hoy?','n',[[0,'Partiendo'],[1,'Más o menos'],[2,'Con ritmo']]),bt(ini?'Armar mi rutina':'Armar una rutina nueva','p',()=>{if(D.J)return avisa('Termina el entrenamiento primero.');antes();arma();D.op.ini=D.op.ini||hoy();vd=D.vd=0;guarda();ir('ent')}),lee_(AN)?.dias?.length?bt('Volver a la rutina anterior','x',vuelve):null,ini?null:el('div',{style:'height:26px'}),ini?null:g('Peso en','lb',[[false,'Kilos'],[true,'Libras']]),ini?null:g('Descanso entre series','des',[[0,'Apagado'],[30,'30 s'],[60,'60 s'],[90,'90 s'],[120,'120 s']]),el('p',{className:'s',style:'margin-top:14px',textContent:'Si tienes una lesión, una operación reciente o una condición de salud, consulta antes con un profesional. Si algo duele, para. Todo se guarda solo en este teléfono.'}),el('a',{className:'b',href:'../',textContent:'Volver a la oficina'})].filter(Boolean)}
const lee_=k=>{try{return JSON.parse(localStorage.getItem(k))}catch{return null}},antes=()=>{if(D.dias.length)try{localStorage.setItem(AN,JSON.stringify({dias:D.dias}))}catch{}};
function vuelve(){const a=lee_(AN);if(!a?.dias?.length||D.J)return;const y=D.dias;D.dias=a.dias.map(d=>({n:String(d.n),ej:(d.ej||[]).filter(e=>E[e.id])})).filter(d=>d.ej.length);try{localStorage.setItem(AN,JSON.stringify({dias:y}))}catch{}vd=D.vd=D.prox=0;guarda();$('mini').close();ir('ent');avisa('Volvió la rutina anterior.')}
// ---- entrenador con IA: usa la misma clave del panel
function entrenador(){let k='';try{k=localStorage.getItem(KP)||'';if(k[0]==='"')k=JSON.parse(k)}catch{}
 if(!k)return mini('Entrenador',el('p',{textContent:'Para pedirle cambios, conecta la IA en la oficina. Es la misma clave para todos.'}),el('a',{className:'b',href:'../',textContent:'Ir a la oficina'}));
 const t=el('textarea',{placeholder:'Por ejemplo: hoy tengo 15 minutos y me duele la rodilla',maxLength:400}),r=el('p',{style:'margin-top:14px'}),b=bt('Pedir','p',async()=>{const q=t.value.trim();if(!q||ocup)return;ocup=true;b.disabled=true;r.textContent='El entrenador está pensando.';
  try{const x=await pide(k,q);let c=false;if(Array.isArray(x.dias)&&!D.J){const lim=(v,a,z)=>Math.min(z,Math.max(a,Math.round(+v)||a)),ds=x.dias.slice(0,7).map((d,i)=>({n:String(d.n||'Día '+(i+1)).slice(0,24),ej:(d.ej||[]).filter(e=>Object.keys(E).includes(e?.id)).slice(0,10).map(e=>({id:e.id,s:lim(e.s,1,6),c:lim(e.c,3,300)}))})).filter(d=>d.ej.length);if(ds.length){antes();D.dias=ds;vd=D.vd=D.prox=0;guarda();c=true;v='ent';pinta()}}r.replaceChildren(String(x.nota||'Listo.')+' ',c?bt('Deshacer','',vuelve):'')}catch(e){r.textContent=e instanceof SyntaxError?'Respondió algo raro. Prueba de nuevo.':e.message}ocup=false;b.disabled=false});t.setAttribute('aria-label','Qué le pides al entrenador');mini('Entrenador',t,el('div',{style:'height:12px'}),b,r)}
async function pide(k,q){let ul='Prueba en un rato.';for(const m of['gemini-3.5-flash-lite','gemini-3.1-flash-lite']){let r;try{r=await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${m}:generateContent`,{method:'POST',headers:{'content-type':'application/json','x-goog-api-key':k},body:JSON.stringify({systemInstruction:{parts:[{text:'Eres entrenador físico, chileno, cercano y breve. Respondes solo JSON: {"nota":"respuesta en máximo 60 palabras, sin markdown","dias":null o la rutina completa cambiada [{"n":"nombre corto","ej":[{"id":"...","s":series,"c":cantidad}]}]}. Manda dias solo si piden un cambio. No asumas si la persona es hombre o mujer. No diagnosticas ni tratas: si hay dolor, lesión, embarazo, operación o enfermedad, dilo, propone algo suave y manda a consultar con un profesional; si hay dolor en el pecho, desmayo o falta de aire, que pare y busque atención de urgencia. No das dietas ni metas de peso. Usa solo estos id: '+Object.keys(E).map(i=>i+' = '+E[i][0]+' ('+E[i][1]+', '+(E[i][3]==='s'?'segundos':'repeticiones')+', '+(E[i][2].includes('c')?'casa':E[i][2].includes('m')?'mancuernas':'gimnasio')+')').join('; ')+'. Rutina actual: '+JSON.stringify(D.dias.map(d=>({n:d.n,ej:d.ej.map(e=>({id:e.id,s:e.s,c:e.c}))})))+'. Entrena: '+({c:'en casa',m:'con mancuernas',g:'en gimnasio'}[D.op.l])}]},contents:[{role:'user',parts:[{text:q}]}],generationConfig:{responseMimeType:'application/json'}}),signal:AbortSignal.timeout(60000)})}catch{throw Error('No hay conexión con la IA. Prueba de nuevo.')}
  if(r.ok)return JSON.parse((await r.json()).candidates?.[0]?.content?.parts?.map(p=>p.text||'').join('')||'');ul=r.status===429?'Se acabó el cupo gratis por ahora. Prueba en un rato.':'La IA falló. Revisa la clave en la oficina o prueba en un rato.'}throw Error(ul)}
$('hoja').addEventListener('close',()=>{ab=-1;pinta()});for(const i of['hoja','mini'])$(i).addEventListener('click',e=>{if(e.target===$(i)&&i==='mini')$(i).close()});
pinta();

if(self!==top)document.addEventListener('click',e=>{if(e.target.closest('a[href="../"]')){e.preventDefault();for(const i of['pcx','tabx']){const b=top.document.getElementById(i);if(b?.closest('dialog')?.open)b.click()}}});
</script></body></html>
'''


PANEL = r'''<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<link rel="apple-touch-icon" href="hoy/oficina-icono.jpg"><meta name="apple-mobile-web-app-title" content="Oficina"><title>Oficina</title><style>
:root{color-scheme:light dark;--f:#F5F3EE;--c:#fff;--t:#1C2422;--s:#5C6865;--l:#DCD8CE;--v:#146B5D;--vt:#fff;--ok:#14734F;--mal:#B3261E;--am:#8A5A00}
@media(prefers-color-scheme:dark){:root{--f:#121816;--c:#1B2421;--t:#EEF2F0;--s:#A3B0AC;--l:#31403B;--v:#5CC9B2;--vt:#08251F;--ok:#6BD3A4;--mal:#FF9B92;--am:#F0C060}}
*{box-sizing:border-box}body{margin:0 auto;max-width:980px;padding:24px 16px 72px;font:16px/1.5 system-ui,sans-serif;background:var(--f);color:var(--t)}
h1{font-size:30px;margin:0 0 4px;letter-spacing:-.02em}h2{font-size:21px;margin:40px 0 14px}h3{font-size:18px;margin:0}p{margin:0}.s{color:var(--s);font-size:15px}
.g{display:grid;gap:14px;grid-template-columns:repeat(auto-fill,minmax(270px,1fr))}
.k{background:var(--c);border:1px solid var(--l);border-radius:14px;padding:18px;display:flex;flex-direction:column;gap:8px}.k .b{margin-top:auto;padding-top:8px;display:grid;gap:8px}
a.z,button{display:flex;align-items:center;justify-content:center;min-height:46px;padding:10px 14px;border-radius:10px;border:1px solid var(--v);background:transparent;color:var(--v);font:600 15px system-ui,sans-serif;text-decoration:none;text-align:center;cursor:pointer}
a.p,button.p{background:var(--v);color:var(--vt)}button.x{min-height:44px;border:0;color:var(--s);font-weight:500;padding:4px 8px}:focus-visible{outline:3px solid var(--am);outline-offset:2px}
.ok{color:var(--ok)}.mal{color:var(--mal)}.am{color:var(--am)}
.r{display:grid;grid-template-columns:repeat(3,1fr);border:1px solid var(--l);border-radius:14px;background:var(--c)}.r div{padding:14px 16px;min-width:0}.r div+div{border-left:1px solid var(--l)}.r b{display:block;font-size:clamp(17px,4.6vw,26px);font-variant-numeric:tabular-nums}
form{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));align-items:end}label{display:grid;gap:4px;font-size:14px;font-weight:600}input,select{width:100%;min-height:46px;padding:10px 12px;border:1px solid var(--l);border-radius:10px;background:var(--c);color:var(--t);font:16px system-ui,sans-serif}
details{background:var(--c);border:1px solid var(--l);border-radius:14px;margin-top:14px;padding:0 18px}summary{min-height:50px;display:flex;align-items:center;cursor:pointer;font-weight:600;color:var(--v)}details form{padding:4px 0 18px}
ul{list-style:none;margin:14px 0 0;padding:0}li{display:grid;grid-template-columns:1fr auto auto;gap:10px;align-items:center;padding:8px 0;border-top:1px solid var(--l)}li span{min-width:0;overflow-wrap:anywhere}li b{font-variant-numeric:tabular-nums;white-space:nowrap}
.d{display:flex;flex-wrap:wrap;gap:10px;margin-top:14px}
.o{position:relative;margin:18px 0 12px;border-radius:16px;overflow:hidden;background:#DDE9E4;border:1px solid var(--l)}@media(prefers-color-scheme:dark){.o{background:#1A2733}}canvas{display:block;width:100%}
.eti{position:absolute;transform:translate(-50%,-78%);width:27%;height:29%;min-height:0;padding:0;border:0;background:none;align-items:flex-end}.eti span{max-width:100%;padding:2px 8px;border-radius:7px;background:#1B2421;color:#fff;font-size:clamp(11px,1.7vw,14px);line-height:1.35;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.eti[aria-pressed=true] span{background:#F4B52E;color:#1B1B1F}.lib span{background:#fff;color:#0F5F52}#sel{max-width:460px}.dato{display:grid;gap:10px;padding:14px 0;border-block:1px solid var(--l)}.ap{font-size:20px;font-weight:700}
.sed{display:grid;grid-template-columns:1fr 1fr;gap:4px;margin:18px 0 0;padding:4px;border:1px solid var(--l);border-radius:14px;background:var(--c);max-width:460px}.sed button{border:0;color:var(--s)}.sed button[aria-pressed=true]{background:var(--v);color:var(--vt)}#taller{display:none}.enT #taller{display:block}.enT .cen{display:none!important}#casa:not(.full) #bs{display:none}
textarea{width:100%;padding:10px 12px;border:1px solid var(--l);border-radius:10px;background:var(--c);color:var(--t);font:16px/1.45 system-ui,sans-serif;resize:vertical}#fi{margin:14px 0 8px}#lt .k details{margin:0;border:0;padding:0}
dialog{width:min(100%,560px);height:min(94dvh,860px);max-width:none;max-height:none;margin:auto;padding:12px;border:1px solid var(--l);border-radius:16px;background:var(--c);color:var(--t)}dialog[open]{display:flex;flex-direction:column;gap:8px}dialog::backdrop{background:#0b1026c0}.cab{display:flex;justify-content:space-between;align-items:center;gap:12px}#apv{flex:1;min-height:0}#apv iframe{width:100%;height:100%;border:1px solid var(--l);border-radius:10px;background:#fff}
#casa{margin:18px 0 14px}#casa .o{margin:0 0 12px}#tres{position:relative}#ofi3{width:100%;height:min(72vh,620px);touch-action:pan-y;cursor:grab}#etiq3{position:absolute;inset:0;overflow:hidden;pointer-events:none}
.pil{position:absolute;left:0;top:0;pointer-events:auto;min-height:28px;gap:6px;padding:3px 10px;border:0;border-radius:99px;background:#fffffff2;color:#1a2044;font-size:13px;white-space:nowrap;box-shadow:0 2px 8px #0005}.pil::after{content:"";position:absolute;inset:-9px -4px}.pil i{width:8px;height:8px;border-radius:9px;background:#8d9ad6}.pil[data-e=ok] i{background:#1fae6c}.pil[data-e=corre] i{background:#f0a400}.pil[data-e=mal]{background:#c3132e;color:#fff}.pil[data-e=mal] i{background:#fff}.pil em{font-style:normal;font-weight:800}.pil em:empty{display:none}.pil[aria-pressed=true]{background:#ffd34d;color:#1a2044}.pil.va{background:#ffffff30;color:#fff;font-weight:500}#casa:not(.no) .pil.va{background:#1a204499}
.ba,.zo{position:absolute;display:flex;gap:8px;left:12px;top:12px;flex-wrap:wrap}.zo{left:auto;right:12px;top:auto;bottom:12px;flex-direction:column}.ba button,.zo button{min-height:44px;border:0;background:#1a2044d9;color:#fff;font-size:14px}.zo button{width:44px;padding:0;font-size:22px}
#casa.full{position:fixed;inset:0;z-index:9;margin:0;background:#141936}#casa.full .o{height:100%;margin:0;border:0;border-radius:0}#casa.full #tres,#casa.full #ofi3{height:100%}#casa.full #ofi3{touch-action:none}#casa.full #sel{position:absolute;right:12px;bottom:12px;left:12px;max-width:none;max-height:52%;overflow:auto;margin:0}#casa.full #sel>.s{display:none}#casa.full .zo{bottom:auto;top:72px}@media(min-width:800px){#casa.full #sel{left:auto;width:380px;top:12px;bottom:auto;max-height:calc(100% - 24px)}#casa.full .zo{right:auto;left:12px}}
.pil.mini{font-size:10.5px;min-height:18px;padding:1px 6px;gap:4px}.pil.mini i{width:6px;height:6px}.tip{display:flex;gap:6px;overflow-x:auto;margin:14px 0 12px;padding-bottom:4px}.tip button{flex:0 0 auto;min-height:44px;padding:6px 14px;font-size:14px}.tip button[aria-pressed=true]{background:var(--v);color:var(--vt)}.nots{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:14px;padding:16px;background:#efe4d2;border:6px solid #8a5a3c;border-radius:10px;max-height:640px;overflow:auto}.nots>.s{color:#6b4d3a;grid-column:1/-1}.pos{color:#2a1f1a;transform:rotate(var(--g));box-shadow:2px 4px 8px #0003;border-radius:3px}.pos .cab_{display:flex;flex-direction:column;align-items:flex-start;justify-content:flex-start;gap:6px;width:100%;min-height:132px;padding:12px;border:0;color:inherit;text-align:left;font:inherit;line-height:1.3}.pos .cab_ .s{color:#5b4635;font-size:13px}.pos .cab_ .s:last-child{margin-top:auto}.pos.ab{grid-column:1/-1}.pos.ab .cab_{min-height:0}.pos>p{padding:0 12px 10px}.pos .fil{flex-wrap:wrap;padding:0 12px 12px;gap:8px}.pos .fil button{border-color:#2a1f1a;color:#2a1f1a;font-size:14px}.li{padding:6px 0}#chd>div{padding-bottom:14px}.dich{position:absolute;left:0;top:0;max-width:min(230px,62vw);padding:8px 12px;border-radius:14px 14px 14px 3px;background:#fff;color:#1a2044;font-size:14px;line-height:1.35;box-shadow:0 4px 16px #0006;pointer-events:none}.pasos{display:grid;gap:8px}.barra{height:8px;border-radius:8px;background:var(--l);overflow:hidden}.barra i{display:block;height:100%;background:var(--v)}.tar_{display:flex;gap:12px;align-items:flex-start;padding:10px 0;min-height:44px;font-weight:400;cursor:pointer}.tar_ input{width:24px;height:24px;min-height:0;flex:none;margin:0;accent-color:var(--v)}.tar_ b{font-weight:600}.dentro{display:grid;gap:12px;padding:0 12px 14px;color:var(--t);background:var(--c);margin:0 8px 8px;border-radius:10px;padding-top:12px}.pos .dentro button{font-size:15px}.pos .dentro .lin button{color:var(--v)}.calm{display:grid;grid-template-columns:repeat(7,1fr);gap:6px;text-align:center}.calm b{display:grid;place-items:center;aspect-ratio:1;border-radius:50%;font-weight:600;border:2px solid transparent}.calm .toca,.leye .toca{border-color:var(--v)}.calm .si,.leye .si{background:#2fa36b;color:#fff}.calm .no,.leye .no{background:#d9534f33;color:inherit}.calm .hoy{outline:2px solid currentColor;outline-offset:2px}.leye{display:flex;flex-wrap:wrap;gap:6px 8px;align-items:center;margin:10px 0 0}.leye i{width:16px;height:16px;border-radius:50%;border:2px solid transparent;margin-left:6px;box-sizing:border-box}#ayu{position:absolute;left:50%;bottom:14px;transform:translateX(-50%);margin:0;max-width:min(560px,calc(100% - 140px));padding:8px 14px;border-radius:12px;background:#1a2044e0;color:#fff;font-size:14px;line-height:1.35;text-align:center;pointer-events:none;transition:opacity .5s}#ayu.fue{opacity:0}#ayu .de_,#casa:not(.full) #ayu .de_{display:none}@media(pointer:coarse){#ayu .ra_{display:none}#ayu .de_{display:inline}#casa:not(.full) #ayu{display:none}}#ofi3:active{cursor:grabbing}#casa.full #ofi3{outline:0!important}#ofi3:focus-visible{outline:3px solid #ffd34d;outline-offset:-3px}#yoD{display:grid;gap:12px;grid-template-columns:minmax(0,1fr)}#yoD h3,#pcc .tj h3{margin:0}#yoD>h3,#yoD>.cab{margin-top:14px}#yoA:empty{display:none}.tjs{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px}.tj{display:flex;flex-direction:column;gap:6px;max-width:none}.tj p{margin:0}.tj h3{font-size:20px;line-height:1.25}.tj .fil{margin-top:auto;padding-top:8px;flex-wrap:wrap;gap:8px}.eqy{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:8px}.eqy button{display:flex;align-items:center;gap:10px;justify-content:flex-start;text-align:left;padding:8px 12px;font-weight:400}.eqy button>span{display:grid;min-width:0}.eqy .s{font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.eqy i{flex:none;width:10px;height:10px;border-radius:50%;background:#8d9ad6}.eqy i.ok{background:#35c27f}.eqy i.corre{background:#ffb454}.eqy i.mal{background:#ff7b70}.opr{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px}.opr button{display:grid;gap:2px;text-align:left;justify-items:start;padding:12px 14px;font-weight:400}.opr span{font-size:14px;opacity:.85}#pcc .chat .el b{display:block}#ruL{gap:12px}.figy{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:20px;align-items:start}.figy canvas{width:100%;border-radius:16px;background:#141936}.figy p{margin:0 0 6px}#pcc .mue{width:48px;height:48px;min-height:48px;padding:0;border-radius:50%;border:3px solid #333d6b}#pcc .mue[aria-pressed=true]{border-color:#fff;box-shadow:0 0 0 3px var(--v)}@media(max-width:700px){.figy{grid-template-columns:1fr}.figy canvas{width:min(100%,280px);margin:auto}}#tabl{overflow:hidden!important;width:min(620px,100vw - 12px)!important;height:auto;max-height:none!important}.marco{flex:none;height:min(860px,calc(100dvh - 24px));min-height:0!important;overflow:hidden;padding:0!important}#tabc{overflow:auto;min-height:0;padding:24px 20px;overscroll-behavior:contain;background:var(--f)}#tabc.web{padding:0;overflow:hidden;display:block}#tabc.web iframe{display:block;width:100%;height:100%;border:0}.marco .cie{right:12px;top:12px;background:var(--c)}#tabp{flex:none;padding:10px 12px;margin:0;border-top:1px solid var(--l);background:var(--c)}#tabp[hidden]{display:none}.esm{display:grid;grid-template-columns:repeat(6,1fr);gap:8px;text-align:center}.esm>div{display:grid;justify-items:center;gap:2px}.esm b{font-size:13px;white-space:nowrap}.ba_{display:flex;gap:3px;align-items:flex-end;height:150px;width:100%;justify-content:center;border-bottom:1px solid var(--l)}.ba_ i{width:42%;max-width:22px;border-radius:5px 5px 0 0;min-height:2px}.ba_ .in,.leye .in{background:#9db4ff!important}.ba_ .ga,.leye .ga{background:var(--v)!important}.calm{max-width:340px}#pcc{--f:#1d2750}#pcc textarea{min-height:88px}.opr button{justify-content:start;align-content:center}#tabp{grid-template-columns:repeat(3,1fr)!important}#tabc>iframe{padding:0!important}#tabc.web{background:#121417;padding-top:60px!important}#casa>#sel,#casa.full>#sel{display:none!important}.mon_:focus,.marco:focus{outline:0}#pc{border:0;padding:0;background:none;width:min(1080px,100vw - 12px);max-width:none;max-height:calc(100dvh - 20px);margin:auto;overflow:visible;color:#e8ecff}#pc::backdrop{background:rgba(10,14,34,.5)}.mon_{border:12px solid #20242c;border-radius:18px;background:#0e1428;display:flex;flex-direction:column;height:min(860px,calc(100dvh - 44px));overflow:hidden}.pcb{display:flex;align-items:center;gap:7px;background:#1a2140;padding:6px 8px 6px 14px;min-height:52px}.pcb i{width:11px;height:11px;border-radius:50%;background:#ff6b5e}.pcb i:nth-child(2){background:#ffd166}.pcb i:nth-child(3){background:#6be3a4}.pcb b{flex:1;margin-left:8px;min-width:0}.pcb .cie{position:static;color:#e8ecff;border-color:#48527f;background:none}.pie_{width:150px;height:16px;margin:auto;background:#20242c;border-radius:0 0 12px 12px}#pcc{flex:1;min-height:0;--c:#161e3c;--l:#333d6b;--t:#e8ecff;--s:#aab3dd;--v:#7de0c3;--vt:#08251f;--ok:#6be3a4;--mal:#ff9b92;--am:#ffd166;display:grid;grid-template-columns:minmax(0,1fr);gap:12px;padding:18px;overflow:auto;align-content:start}#pcc.web{padding:0;display:block;overflow:hidden}#pcc.web iframe{display:block;width:100%;height:100%;border:0;background:#fff}.pts{display:flex;gap:4px;overflow-x:auto;background:#1a2140;padding:0 10px;scrollbar-width:none}.pts button{flex:0 0 auto;border:0;border-radius:10px 10px 0 0;background:none;color:#aab3dd;min-height:46px;padding:8px 16px;font-size:15px}.pts button[aria-selected=true]{background:#0e1428;color:#fff}.pts .va::before{content:;display:inline-block;width:9px;height:9px;border-radius:50%;background:#6be3a4;margin-right:7px}#pcc #taller,#pcc #sel{display:block!important;margin:0;max-width:none;width:auto}#pcc #sel .k{border:0;padding:0;background:none;max-width:none}#pcc #taller>h2:first-child{margin-top:0}#pcc .arr,#pcc .abj{display:grid;gap:10px}.vista.dos_{display:grid;grid-template-columns:1fr 1fr;gap:12px}.vista .pct{height:min(48dvh,460px);max-height:none;margin:0}.pre_{width:100%;height:min(48dvh,460px);border:0;border-radius:12px;background:#fff}@media(max-width:700px){.mon_{border-width:7px}.vista.dos_{grid-template-columns:1fr}.vista.dos_ .pct,.pre_{height:32dvh}#pcc{padding:14px}}#pcc .arr p,#pcc .abj h3{margin:0}#pcc h3{margin-top:10px}#pcc button{background:var(--c);color:var(--t);border-color:var(--l)}#pcc button.p,#pcc button[aria-pressed=true]{background:var(--v);color:var(--vt)}#pcc .pos button{background:none;color:inherit}#pcc .pos .dentro button{background:var(--c);color:var(--t)}#pcc .pos .dentro button.p{background:var(--v);color:var(--vt)}#pcc #taller h3{margin-top:26px}#pcc details{margin:0}#pcc details .tx{padding-bottom:12px}.pce{display:flex;gap:10px;align-items:center;font-weight:600}.pce i{width:12px;height:12px;border-radius:50%;background:#8d9ad6;flex:none}.pce.va i{background:#6be3a4;animation:lat 1s infinite alternate}@keyframes lat{to{opacity:.35}}.pct{margin:0;white-space:pre-wrap;overflow-wrap:anywhere;font:16px/1.5 system-ui,sans-serif;background:#080d1e;border:1px solid #333d6b;border-radius:12px;padding:14px;min-height:120px;max-height:42dvh;overflow:auto}.pct.cod{font:13px/1.5 ui-monospace,Menlo,Consolas,monospace;color:#9df0cf}.cur{display:inline-block;width:9px;height:1.05em;background:#7de0c3;vertical-align:-2px;margin-left:3px;animation:lat .5s infinite alternate}@media(prefers-reduced-motion:reduce){.cur,.pce i{animation:none!important}}#vent{border:1px solid var(--l);padding:22px 20px;width:min(660px,100vw - 20px);max-width:none;max-height:min(86dvh,900px);margin:auto;border-radius:24px;overflow:auto;color:var(--t);background:var(--f);box-shadow:0 20px 60px #0008}#vent::backdrop{background:rgba(10,14,34,.45)}#vent .cie{position:sticky;display:block;top:0;right:0;margin:-6px -4px -38px auto;background:var(--c)}#venc .k{max-width:none}#venc #sel h3{font-size:22px;padding-right:52px}#venc #taller>h2{padding-right:52px}#taller h3{scroll-margin-top:12px}#venc>*{display:block!important;max-width:none!important;width:auto!important;margin-top:0!important}#venc #sel .k{border:0;padding:0;background:none}#venc h2:first-child{margin-top:4px}#tabl{border:0;padding:0;background:none;width:min(560px,100vw - 16px);max-width:none;max-height:calc(100dvh - 24px);margin:auto;border-radius:34px;overflow:auto;color:var(--t)}#tabl::backdrop{background:#0009}.marco{position:relative;background:var(--f);border:12px solid #16181c;border-radius:34px;padding:22px 18px 18px;min-height:min(640px,calc(100dvh - 60px));display:flex;flex-direction:column}#tabc{display:grid;gap:14px;align-content:start;flex:1;min-width:0}#tabc>*{min-width:0}#tabc h3{margin:12px 0 0}#tabc p{margin:0}.cie{position:absolute;right:10px;top:10px;z-index:2;width:44px;height:44px;min-height:44px;padding:0;border-radius:50%}#tabc>:first-child{padding-right:52px}.apps{display:grid;grid-template-columns:repeat(auto-fill,minmax(92px,1fr));gap:18px 10px;margin:10px 0}.ap_{display:grid;justify-items:center;gap:8px;border:0;background:none;padding:6px 2px;min-height:0;color:var(--t);font-weight:500;font-size:14px;line-height:1.25;text-align:center;text-decoration:none;white-space:normal;overflow-wrap:anywhere}.ap_ i{display:grid;place-items:center;font-style:normal;width:68px;height:68px;border-radius:18px;color:#fff;font:700 30px system-ui,sans-serif}.tot{display:grid;grid-template-columns:1fr 1fr;gap:8px}.tot>div{background:var(--c);border:1px solid var(--l);border-radius:14px;padding:12px 14px;display:grid}.tot b{font-size:21px;font-variant-numeric:tabular-nums}.fg{display:grid;gap:12px;grid-template-columns:minmax(0,1fr)}.mon{font-size:30px!important;font-weight:700;text-align:center;min-height:64px}.sel2{display:grid;grid-template-columns:1fr 1fr;gap:6px}.sel2.tr{grid-template-columns:1fr 1fr 1fr}.cats{display:flex;flex-wrap:wrap;gap:8px}.cats button{min-height:44px;padding:8px 14px;font-size:15px}.sel2 button[aria-pressed=true],.cats button[aria-pressed=true],.pes button[aria-pressed=true]{background:var(--v);color:var(--vt);border-color:var(--v)}.dosg{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px}.mv{display:grid;grid-template-columns:minmax(0,1fr) auto auto;gap:10px;align-items:center;padding:10px 0;border-top:1px solid var(--l)}.mv>div{display:grid}.mv .s,.mv span.ok{font-size:14px}.cat{display:grid;grid-template-columns:1fr auto;gap:4px 12px}.cat .barra{grid-column:1/-1}.gra{font-size:44px;font-weight:800;line-height:1.1;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}.mes{display:flex;justify-content:space-between;gap:12px;align-items:center;min-height:52px}.mes>span:last-child{text-align:right}.mes .s{display:block}.pes{position:sticky;bottom:0;display:grid;grid-template-columns:1fr 1fr;gap:8px;background:var(--f);padding:12px 0 2px;margin-top:14px}.pes[hidden]{display:none}.pes button{min-height:52px}.fal{display:grid;gap:4px;padding:12px 0;border-top:1px solid var(--l)}.fal a{color:var(--v);min-height:44px;display:inline-flex;align-items:center;margin-right:14px}.fal button{justify-self:start}.bot{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:8px}.bot button{font-size:14px;padding:8px 10px}.acc{display:grid;gap:12px}.rep{gap:6px}.rep.nu{border-color:var(--v);border-width:2px}.rep a{color:var(--v)}.rep .fil{margin-top:auto;flex-wrap:wrap}#sel .rep{background:var(--f)}.pil em.n{background:#c3132e;color:#fff;border-radius:9px;min-width:17px;padding:0 5px;font-size:11px;line-height:17px;text-align:center}.mic{width:100%;border-color:var(--v)}.mic.on{background:#c3132e;border-color:#c3132e;color:#fff}.mi{margin-top:8px}.fil{display:flex;gap:4px}.lin{grid-template-columns:1fr auto}.gr{margin-top:6px}.chat{display:grid;gap:10px}.tx{white-space:pre-wrap;overflow-wrap:anywhere}.yo{justify-self:end;background:var(--v);color:var(--vt);padding:8px 12px;border-radius:12px;max-width:88%}.el{background:var(--f);padding:10px 12px;border-radius:12px}#ent:not(:empty){margin-top:12px}#dia a{color:var(--v)}button:disabled{opacity:.55}[hidden]{display:none!important}
</style></head><body>
<h1>Oficina</h1><p class="s" id="hoy"></p>
<div class="sed" role="group" aria-label="Qué parte ver"><button id="sc" aria-pressed="true">Toda la oficina</button><button id="st" aria-pressed="false">Equipo de proyectos</button></div>
<div id="casa"><div class="o"><canvas id="ofi" role="img" aria-label="Oficina vista desde arriba, con una persona por proyecto"></canvas><div id="etiq"></div>
<div id="tres" hidden><canvas id="ofi3" role="img"></canvas><div id="etiq3"></div><div class="ba"><button id="bg">Vista general</button><button id="bn">Ver de día</button><button id="bs">Ver proyectos</button><button id="bf">Pantalla completa</button></div><p id="ayu"><span class="ra_">Arrastra para moverte. También sirven las flechas o W A S D. Gira con Q y E, y acércate con la ruedita.</span><span class="de_">Arrastra con un dedo para moverte. Con dos te acercas y giras.</span></p><div class="zo"><button id="zm" aria-label="Acercar">+</button><button id="zn" aria-label="Alejar">−</button><button id="zi" aria-label="Girar a la izquierda">↺</button><button id="zd" aria-label="Girar a la derecha">↻</button></div></div></div>
<div id="sel"></div></div>
<form id="ft" class="lin gr"><input name="q" maxlength="1000" aria-label="Pídele algo a la oficina" placeholder="Pídele algo a la oficina"><button class="p">Enviar</button></form><div id="ftm" class="mi"></div><p class="s" id="ave" role="status"></p><div class="g" id="ent"></div>
<div class="d" style="margin:14px 0 0"><button id="tabb" class="p">Anotar un gasto</button><button id="taba">Abrir la tablet</button></div>
<section id="reps"><h2 id="rti">Reportes</h2><p class="s">El equipo revisa sus temas y te deja novedades sin que les preguntes.</p><div class="d" style="margin:0 0 14px"><button id="rh" class="p">Pónganme al día</button><button id="ro">Escuchar los nuevos</button><button id="ra">Pausar automáticos</button></div><p class="s" id="rav" role="status"></p><div class="g" id="rl"></div><button id="rm" class="x">Ver todos</button></section>
<details id="dia"><summary id="sia">Conectar la IA</summary><form id="fk"><label>Tu clave de Google (Gemini)<input name="k" type="password" autocomplete="off" required placeholder="Pégala aquí"></label><button class="p">Guardar clave</button><button type="button" id="qk" class="x">Quitar clave y conversaciones</button></form><p class="s" style="padding-bottom:16px">La clave se guarda solo en este navegador y no va en las copias. Lo que les pidas, y los datos que necesiten para responder, se envían a Google. Sácala en <a href="https://aistudio.google.com/apikey" target="_blank" rel="noopener noreferrer">aistudio.google.com/apikey</a>.</p></details>
<section id="taller"><h2>Equipo de proyectos</h2><p class="s">Tú pones la idea. La Jefa coordina, el equipo la trabaja y tú decides si se hace.</p>
<form id="fi"><label style="grid-column:1/-1">¿Qué idea tienes? La Jefa la pasa por todo el equipo<textarea name="q" rows="3" maxlength="1500" required placeholder="Una aplicación para…"></textarea></label><button class="p">Que todo el equipo la trabaje</button></form><div id="fim" class="mi"></div><p class="s am" id="avt" role="status"></p>
<h3 id="panelN" style="margin:28px 0 6px">Cómo va el proceso</h3><p class="s" style="margin-bottom:10px">Dales una idea y se juntan en la mesa. Cada paso deja su resumen, y al final queda la propuesta para que decidas.</p><p class="s am" id="cav" role="status"></p><details id="chd" open><summary>Lo que están conversando</summary><div id="chl"></div></details><div class="tip" id="ntf" role="group" aria-label="Tipo de post-it"></div><div class="nots" id="not"></div><form id="fc" class="lin" style="margin:14px 0 26px" hidden><input name="q" maxlength="400" aria-label="Ponles un tema para conversar" placeholder="Ponles un tema para conversar"><button id="cvb" class="p">Conversar</button></form>
<h3 style="margin:0 0 8px">Proyectos en marcha</h3>
<div class="g" id="lt"></div>
<h2>Ideas nuevas</h2><p class="s" id="fid"></p><div class="d" style="margin-bottom:14px"><button id="bbi">Buscar ideas ahora</button><button id="bco">Que busquen una y la trabajen</button></div><div class="g" id="lid"></div></section>
<dialog id="vent" aria-label="Detalle"><button id="venx" class="cie" aria-label="Cerrar">✕</button><div id="venc"></div></dialog>
<dialog id="pc" aria-labelledby="pcn"><div class="mon_" tabindex="-1" autofocus><div class="pcb"><i></i><i></i><i></i><b id="pcn"></b><button id="pcx" class="cie" aria-label="Cerrar">✕</button></div><div id="pct" class="pts" role="tablist"></div><div id="pcc"></div></div><div class="pie_"></div></dialog>
<dialog id="tabl" aria-label="Tablet"><div class="marco" tabindex="-1" autofocus><button id="tabx" class="cie" aria-label="Cerrar la tablet">✕</button><div id="tabc"></div><div id="tabp" class="pes" hidden></div></div></dialog>
<dialog id="app" aria-labelledby="apn"><div class="cab"><h3 id="apn"></h3><button id="apx">Cerrar</button></div><p class="s">Lo que anotes queda guardado en este navegador.</p><div id="apv"></div></dialog>
<div class="cen"><h2>Novedades</h2><ul id="nov"><li><span class="s">Revisando qué ha pasado.</span></li></ul>
<h2>Proyectos</h2><div class="g" id="proy"></div>
<details id="dp"><summary>Agregar un proyecto</summary><form id="fp">
<label>Nombre<input name="n" required maxlength="40"></label>
<label>Tipo<select name="t"><option>Página de Instagram</option><option>Página web</option><option>Inversión</option><option>Idea</option></select></label>
<label>Link (si tiene)<input name="u" type="url" placeholder="https://"></label>
<label>Nota<input name="d" maxlength="120"></label><button class="p">Agregar</button></form></details>
<h2>Plata</h2><div class="r"><div><span class="s">Puesto</span><b id="tg"></b></div><div><span class="s">Ganado</span><b id="ti"></b></div><div><span class="s">Resultado</span><b id="tr"></b></div></div>
<details id="dm"><summary>Anotar un movimiento</summary><form id="fm">
<label>Proyecto<select name="p"></select></label>
<label>Qué fue<select name="t"><option value="g">Puse plata</option><option value="i">Gané plata</option></select></label>
<label>Monto en pesos<input name="m" inputmode="numeric" required placeholder="15000"></label>
<label>Fecha<input name="f" type="date" required></label>
<label>Detalle<input name="d" maxlength="80" placeholder="Comisión, dominio, publicidad"></label><button class="p">Anotar</button></form></details>
<ul id="mov"></ul>
</div>
<h2>En tu iPhone</h2><p class="s">Deja la oficina en la pantalla de inicio como widget.</p><a class="z" href="hoy/widget.html">Poner el widget</a>
<h2>Respaldo</h2><p class="s">Tus proyectos, tu plata, tu rutina y lo del Taller se guardan solo en este navegador. Nadie más los ve, pero tampoco aparecen en otro equipo. Guarda una copia de vez en cuando.</p>
<div class="d"><button id="gu">Guardar copia</button><button id="ca">Cargar copia</button><input id="ar" type="file" accept="application/json,.json" hidden></div><p class="s" id="av" role="status"></p>
<script>
const U=@@USUARIO@@,REPO=@@REPO@@,N=@@OFERTAS@@,HOY=@@HOY@@,CL='panel-v1';
const $=i=>document.getElementById(i),pesos=v=>(v<0?'-$':'$')+Math.abs(v).toLocaleString('es-CL');
const el=(t,p={},...h)=>{const e=Object.assign(document.createElement(t),p);e.append(...h.flat().filter(x=>x!=null));return e};
const dia=new Intl.DateTimeFormat('sv-SE',{timeZone:'America/Santiago'}).format(new Date());
const web=u=>{try{const x=new URL(u);return x.protocol==='https:'?x.href:''}catch{return''}};
const limpio=x=>({proy:(Array.isArray(x?.proy)?x.proy:[]).filter(p=>p&&p.id&&p.n).map(p=>({id:String(p.id),n:String(p.n),t:String(p.t||''),u:web(p.u),d:String(p.d||'')})),
 mov:(Array.isArray(x?.mov)?x.mov:[]).filter(m=>m&&m.id&&m.m>0&&/^\d{4}-\d\d-\d\d$/.test(m.f)).map(m=>({id:String(m.id),p:String(m.p),t:m.t==='i'?'i':'g',m:Math.round(+m.m),f:m.f,d:String(m.d||'')}))});
let D;try{D=limpio(JSON.parse(localStorage.getItem(CL)))}catch{D=limpio()}
const guarda=()=>{try{localStorage.setItem(CL,JSON.stringify(D))}catch{$('av').textContent='Este navegador no deja guardar. Usa "Guardar copia".'}pinta()};
const FIJOS=[{id:'awela',n:'Awela Datitos',t:'Ofertas para Instagram',repo:REPO,wf:'abuela.yml',est:HOY===dia?(N?N+(N===1?' oferta':' ofertas')+' de hoy':'Sin ofertas de hoy todavía'):'Sin ofertas de hoy todavía',
  l:[['Abrir mi carpeta de hoy','hoy/',1],['Cómo llenar el perfil','hoy/#perfil'],['Cómo conseguir público','hoy/#plan'],['Agregar oferta de Mercado Libre','hoy/#ml']]},
 {id:'previa',n:'Previa',t:'Análisis de partidos',repo:U+'/previa',wf:'actualizar.yml',est:'Se actualiza dos veces al día',l:[['Abrir Previa','/previa/',1]]}];
const nombre=id=>TODOS().find(p=>p.id===id)?.n||'Proyecto borrado';
const saldo=id=>D.mov.filter(m=>m.p===id).reduce((s,m)=>s+(m.t==='i'?m.m:-m.m),0);
const corr={},dec=(v,n)=>v.toFixed(n).replace('.',',');
// ---- El mejor dato: se lo preguntamos a Previa, que ya sabe calcularlo
// ---- Trabajadores de IA (Gemini). La clave vive solo en este navegador.
const EQUIPO=[{id:'ali',n:'Ali',t:'Busca ofertas en AliExpress',fijo:1,d:'Le pasa a la Awela lo mejor que encuentra cada día.'},{id:'meli',n:'Meli',t:'Ordena las ideas de Mercado Libre',fijo:1,d:'Te dice qué buscar, y si le pegas varios productos elige los mejores.'},{id:'beni',n:'Beni',t:'Descuentos de cada día',fijo:1,d:'Productos para la casa, zapatillas y juegos con su precio, bencina, cine y lo más rata del día.'},{id:'yo',n:'Mi oficina',t:'Tu escritorio',fijo:1,d:'Aquí recibes todo y te reúnes con las jefas.'}],
 TALLER=[{id:'jefa',n:'Jefa',t:'Coordina a todo el equipo',fijo:1,ta:1,d:'Junta lo que encontró cada uno, decide qué conviene y arma el plan.'},{id:'ideas',n:'Ideas',t:'Busca ideas nuevas',fijo:1,ta:1,d:'Busca ideas cuatro veces al día, y cuando se lo pidas.'},{id:'diseno',n:'Diseño',t:'Diseño web y pantallas',fijo:1,ta:1,d:'Pídele cómo se vería algo o cómo hacerlo más simple.'},{id:'codigo',n:'Código',t:'Construye las aplicaciones',fijo:1,ta:1,d:'Pregúntale si algo se puede hacer y qué costaría.'},{id:'datos',n:'Datos',t:'Te dice si algo funciona',fijo:1,ta:1,d:'Compara la plata que entra y sale, y te dice si conviene seguir, cambiar o parar un proyecto.'},{id:'pegas',n:'Mercado',t:'Qué está pidiendo la gente',fijo:1,ta:1,d:'Mira qué se descarga, qué se busca y qué piden en Workana, y saca ideas de proyectos.'},{id:'mkt',n:'Marketing',t:'Qué se vende y cómo',fijo:1,ta:1,d:'Elige la idea con más salida, a quién vendérsela y cómo llegar a esa gente.'}];
const TODOS=()=>[...FIJOS,...EQUIPO,...TALLER,...D.proy],LISTA=@@LISTA@@,KIA='panel-ia',KCH='panel-chat';
const lee=(k,d)=>{try{return JSON.parse(localStorage.getItem(k))??d}catch{return d}},pon=(k,v)=>{try{localStorage.setItem(k,JSON.stringify(v))}catch{}};
let clave=lee(KIA,''),chat=lee(KCH,{}),piensa=new Set(),fallo={},entregas=[],mandando=false,borr={};
const ROL={awela:'Te llamas Marta y te dicen la Awela Datitos. Eres la encargada de las ofertas para la casa. Señora chilena, viuda, cómoda, que tuvo un almacén y sabe cuánto valen las cosas. Ayudas a elegir ofertas y a escribir los textos con que se publican. También ves el Instagram de la cuenta, que es anónima y usa un personaje dibujado: historias, carruseles y textos cortos que no suenen a robot. Toda publicación con link de afiliado tiene que decir Publicidad. No vendes: pasas el dato.',
 previa:'Eres el analista de partidos de Previa. Explicas los datos que calculó Previa. Nunca dices que una apuesta es segura, siempre dices desde qué cuota conviene y no animas a apostar más plata ni a recuperar pérdidas. Tú no apuestas: decide y apuesta la persona.',
 ali:'Eres Ali, ayudante de la Awela Datitos. Revisas las ofertas de AliExpress para la casa y le recomiendas cuáles publicar: miras el descuento, que el precio tenga sentido y que sea útil en Chile. Avisas que el precio es aproximado y sin envío, y que el plazo puede ser largo.',
 meli:'Eres Meli, ayudante de la Awela Datitos. Ordenas las ideas de Mercado Libre. No puedes entrar a Mercado Libre: propones qué buscar según la época y lo que pide la gente, y si te pegan productos los ordenas del mejor al peor, con el descuento calculado, y descartas los dudosos. El link de afiliado lo genera la persona en la Central de Afiliados.',
 beni:'Eres Beni, ayudante de la Awela Datitos. Ves los descuentos del día en Chile: bencina, cine, telefonía y tarjetas. Usas solo la lista confirmada que te entregan: también comida, supermercado, farmacia, cupones, juegos de computador, zapatillas y los datos más rata. Nunca agregas un descuento, banco, monto o fecha que no esté ahí, y si te preguntan por otro dices que hay que confirmarlo en la página del banco o la empresa. Siempre recuerdas revisar topes y condiciones.',
 cuentas:'Eres quien lleva las cuentas. Revisas los movimientos anotados, sumas con cuidado y dices en simple qué proyecto gana o pierde. No recomiendas inversiones específicas: das información para que la persona decida.'};
async function contexto(id){return await contexto_(id)+pTxt(id)}
async function contexto_(id){const h='Hoy es '+new Date().toLocaleString('es-CL',{weekday:'long',day:'numeric',month:'long',year:'numeric',hour:'2-digit',minute:'2-digit',timeZone:'America/Santiago'})+'.';
 if(id==='beni')return h+' Descuentos confirmados para hoy: '+JSON.stringify(Object.fromEntries(Object.keys(TIPB).map(k=>[TIPB[k],(BENI[k]||[]).map(({dias,rev,u,sf,nota5,...x})=>x)]).filter(z=>z[1].length)))+'.';
 if(['awela','ali','meli'].includes(id))return h+(HOY===dia&&LISTA.length?' Ofertas de hoy: '+JSON.stringify(LISTA):' Hoy todavía no hay ofertas cargadas.');
 if(id==='previa'){if(dato.e!=='listo')await buscaDato();return h+(dato.e==='listo'&&dato.o.length?' Mejores datos según Previa: '+JSON.stringify(dato.o.map(x=>({partido:x.a+' vs '+x.b,cuando:x.f,liga:x.t,apuesta:x.ap,probabilidad:Math.round(x.q*100)+'%',conviene_si_paga_mas_de:dec(1/x.q,2)})))+(dato.n?` Datos parecidos acertaron ${dato.a} de ${dato.n}.`:''):' No hay datos de partidos disponibles ahora.')}
 if(id==='cuentas')return h+' Movimientos: '+(D.mov.length?JSON.stringify(D.mov.slice(-150).map(m=>({proyecto:nombre(m.p),tipo:m.t==='i'?'ganancia':'gasto',pesos:m.m,fecha:m.f,detalle:m.d}))):'no hay ninguno anotado.');
 if(id==='datos'){const s=TODOS().filter(p=>D.mov.some(m=>m.p===p.id)).map(p=>({proyecto:p.n,puesto:D.mov.filter(m=>m.p===p.id&&m.t==='g').reduce((a,m)=>a+m.m,0),ganado:D.mov.filter(m=>m.p===p.id&&m.t==='i').reduce((a,m)=>a+m.m,0)}));if(dato.e!=='listo')await buscaDato();const r=lee('mi-rutina-v1',null);return h+' Plata por proyecto, en pesos: '+JSON.stringify(s)+'. Ofertas de hoy en Awela: '+(HOY===dia?LISTA.length:0)+'. Previa: '+(dato.n?`datos parecidos acertaron ${dato.a} de ${dato.n}`:'sin datos ahora')+'. Corridas automáticas recientes: '+JSON.stringify(Object.values(nov).flat().map(x=>({p:x.p,ok:x.s==='ok',f:x.f})))+'. Entrenamientos anotados: '+(r?.hist?.length||0)+'. Taller: '+W.p.length+' proyectos, '+W.p.filter(p=>p.html).length+' construidos. No hay datos de seguidores ni ventas de Instagram: si hacen falta, pídelos.'}
 if(id==='pegas')return h+' Proyectos que ya existen: '+[...FIJOS,...D.proy].map(p=>p.n).concat(W.p.map(p=>p.n)).join(', ')+'.';
 if(TALLER.some(q=>q.id===id))return h+(id==='jefa'?' Últimos reportes del equipo: '+JSON.stringify(todosR().filter(q=>q.de!=='jefa').slice(0,10).map(q=>({de:nombre(q.de),reporte:q.t+'. '+q.x})))+'.':'')+' Proyectos del Taller: '+(W.p.length?JSON.stringify(W.p.slice(0,8).map(p=>({nombre:p.n,plan:p.plan,construida:!!p.html}))):'ninguno todavía')+'. Ideas en la lista: '+JSON.stringify([PROPIA,...W.i,...IDEAS].slice(0,10).map(q=>q.t))+'. Otros proyectos de la persona: '+[...FIJOS,...D.proy].map(p=>p.n+' ('+p.t+')').join(', ')+'.';
 const p=D.proy.find(q=>q.id===id);return h+' Proyecto: '+JSON.stringify({nombre:p?.n,tipo:p?.t,nota:p?.d,link:p?.u})}
async function gemini(sis,turnos,json,max=1400){const q_=quienEs(sis),reg=parteLog(q_);try{const x=await gemini_(sis,turnos,json,max,q_,reg);finLog(q_,reg,x);return x}catch(e){finLog(q_,reg,e.message,1);throw e}}
async function gemini_(sis,turnos,json,max,q_,reg){let ult='';for(const m of['gemini-3.5-flash-lite','gemini-3.1-flash-lite']){let r;
  try{r=await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${m}:streamGenerateContent?alt=sse`,{method:'POST',headers:{'content-type':'application/json','x-goog-api-key':clave},body:JSON.stringify({systemInstruction:{parts:[{text:sis}]},contents:turnos,generationConfig:json?{responseMimeType:'application/json'}:{maxOutputTokens:max}}),signal:AbortSignal.timeout(max>9000?240000:60000)})}catch{throw Error('No hay conexión con la IA. Prueba de nuevo.')}
  if(r.ok){let x;try{x=(await leeVivo(r,q_,reg)).trim()}catch(e){throw Error(/cortó/.test(e.message)?e.message:'Se cortó la conexión con la IA. Prueba de nuevo.')}if(x)return x;throw Error('La IA no contestó. Prueba con otras palabras.')}
  const e=await r.json().catch(()=>({}));if([400,401,403].includes(r.status)&&/key|permission|credential/i.test(e.error?.message||''))throw Error('Google no aceptó la clave. Revísala en "Conectar la IA".');
  if(r.status===429){ult='Se acabó el cupo gratis por ahora. Prueba en un rato.';continue}ult='La IA falló ('+r.status+'). Prueba en un rato.'}
 throw Error(ult)}
async function pideA(id,q,voz){const p=TODOS().find(x=>x.id===id);if(!p||piensa.has(id))return null;const hist=chat[id]||[];piensa.add(id);haceD[id]=q;delete fallo[id];chat[id]=[...hist,{r:'user',x:q}];pinta();let out=null;
 try{const sis=(ROL[id]||`Eres quien está a cargo del proyecto "${p.n}". Ayudas a planificarlo y a dar el próximo paso.`)+' Hablas español chileno, cercano y breve: máximo 150 palabras, salvo que te pidan más. No asumas si la persona es hombre o mujer. Escribe texto simple, sin asteriscos ni markdown. Usa solo los datos que te entregan: no inventes precios, cuotas, resultados ni links, y si falta algo, dilo. No puedes publicar, comprar ni apostar: entregas el trabajo listo para que lo use la persona.\n\n'+await contexto(id);
  out=(await gemini(sis,chat[id].slice(-9).map(m=>({role:m.r,parts:[{text:m.x}]})).filter((m,i)=>i||m.role==='user'))).replace(/\*\*/g,'');chat[id]=[...chat[id],{r:'model',x:out}].slice(-16);if(voz)lee_(id,out)}
 catch(e){chat[id]=hist;fallo[id]=e.message;borr[id]=q}
 piensa.delete(id);pon(KCH,chat);pinta();return out}
async function pideTodos(q,voz){if(mandando||tarea)return;const ss=sede;mandando=true;entregas=[];$('ave').textContent='Repartiendo el trabajo.';if(ss==='c')Ofi3.reunion?.(true,'t');Ofi3.reunion?.(true,ss);
 try{const l=TODOS().filter(p=>p.id!=='yo'&&(sede!=='t'||p.ta)).map(p=>({id:p.id,nombre:p.n,hace:p.t+(p.d?'. '+p.d:'')}));let x;try{x=JSON.parse(await gemini('Repartes trabajo en una oficina. Responde solo JSON: {"tareas":[{"id":"...","pide":"..."}]}. Elige entre 1 y 3 personas, solo las que hagan falta. Personas: '+JSON.stringify(l),[{role:'user',parts:[{text:q}]}],1)).tareas}catch(e){if(e instanceof SyntaxError)x=null;else throw e}
  x=(Array.isArray(x)?x:[]).filter((t,i,a)=>t&&l.some(p=>p.id===t.id)&&a.findIndex(z=>z.id===t.id)===i).slice(0,3);if(!x.length)x=[{id:ss==='t'?'jefa':'awela',pide:q}];
  $('ave').textContent='Trabajando: '+x.map(t=>nombre(t.id)).join(', ')+'.';Ofi3.reunion?.(false,ss);Ofi3.reunion?.(false,'t');
  await Promise.all(x.map(async t=>{const r=await pideA(t.id,String(t.pide||q),voz);entregas.push({id:t.id,x:r||fallo[t.id]||'Está ocupado con otra cosa.',mal:!r});verEntregas()}));$('ave').textContent='Listo.'}
 catch(e){$('ave').textContent=e.message}Ofi3.reunion?.(false,ss);Ofi3.reunion?.(false,'t');mandando=false}
const copia=t=>el('button',{className:'x',textContent:'Copiar',onclick(){navigator.clipboard.writeText(t).then(()=>this.textContent='Copiado',()=>this.textContent='No se pudo copiar')}});
function verEntregas(){$('ent').replaceChildren(...entregas.map(e=>el('div',{className:'k'},el('h3',{textContent:nombre(e.id)}),el('p',{className:'tx'+(e.mal?' mal':''),textContent:e.x}),e.mal?null:copia(e.x))))}
function vChat(p){const c=el('div',{className:'chat'}),l=(chat[p.id]||[]).slice(-6),oc=piensa.has(p.id);
 if(!clave){c.append(el('button',{className:'p',textContent:'Conectar la IA para hablarle',onclick(){$('dia').open=true;muestra('dia');$('fk').k.focus({preventScroll:true})}}));return c}
 l.forEach(m=>c.append(el('p',{className:'tx '+(m.r==='user'?'yo':'el'),textContent:m.x})));if(l.length&&l.at(-1).r==='model')c.append(el('div',{className:'fil'},copia(l.at(-1).x),el('button',{className:'x',textContent:'Escuchar',onclick(){calla();lee_(p.id,l.at(-1).x)}})));
 if(oc)c.append(el('p',{className:'am',role:'status',textContent:'Trabajando en eso.'}));if(fallo[p.id])c.append(el('p',{className:'mal',role:'alert',textContent:fallo[p.id]}));
 const av=el('p',{className:'s'});av.setAttribute('role','status');const i=el('input',{placeholder:'Pídele algo a '+p.n,maxLength:1000,value:borr[p.id]||'',oninput(){borr[p.id]=this.value}});i.setAttribute('aria-label','Pídele algo a '+p.n);
 c.append(el('form',{className:'lin',onsubmit(e){e.preventDefault();const q=i.value.trim();if(!q||oc)return;borr[p.id]='';i.blur();pideA(p.id,q)}},i,el('button',{className:'p',disabled:oc,textContent:'Pedir'})),oc?'':micro(t=>{av.textContent=t},t=>pideA(p.id,t,1)),av);return c}
// ---- Equipo de proyectos: una jefa y su equipo
const IDEAS=@@IDEAS@@,KTA='panel-taller';let sede='c',tarea='',W=(x=>({p:(Array.isArray(x?.p)?x.p:[]).filter(q=>q&&q.id&&q.n),i:Array.isArray(x?.i)?x.i:[],no:Array.isArray(x?.no)?x.no:[]}))(lee(KTA,null));
const PROPIA={t:'Llevar mis cuentas y ahorrar',d:'Una aplicación para anotar en qué gasto, ver cuánto me queda y juntar plata para una meta.',o:'Tu idea'};
Object.assign(ROL,{jefa:'Eres la jefa de proyectos del Taller. Tomas ideas sueltas y las conviertes en proyectos chicos que se puedan terminar. Eres directa: si una idea es muy grande, ya existe gratis o no se ve cómo daría plata, lo dices y propones una versión más simple. Coordinas a todo el equipo: Mercado encuentra necesidades, Ideas propone, Marketing elige lo que tiene salida, Datos dice cómo comprobarlo, Diseño y Código lo construyen. Lees lo que reportó cada uno, decides y dices quién hace qué.',
 ideas:'Eres quien busca ideas en el Taller. Propones aplicaciones y proyectos útiles para gente en Chile, simples de hacer y baratos de mantener. Para cada idea dices qué problema resuelve, para quién es y cómo podría dar plata, sin prometer ingresos.',
 diseno:'Eres quien hace el diseño web en el Taller. Defines pantallas, textos y cómo se usa cada cosa desde el celular, siempre con lo mínimo necesario.',
 codigo:'Eres quien programa en el Taller. Haces aplicaciones chicas de una sola página que funcionan sin servidor. Explicas en simple, sin tecnicismos, qué se puede hacer así y qué necesitaría un servidor o pagar algo.',
 datos:'Eres quien dice con números si un proyecto funciona. Miras solo los números que te entregan, sumas con cuidado y terminas con una recomendación: seguir, cambiar o parar. Antes de construir algo, propones una prueba barata y qué número tendría que dar para seguir. Si hay pocos datos, lo dices y pides los que faltan.',
 mkt:'Eres quien ve el marketing. Eliges entre varias ideas la que tiene mejor salida, dices a quién se le vende, por qué pagaría y cómo llegar a esa gente gratis o con poca plata. También ayudas a mejorar la idea para que sea más fácil de vender. Eres realista: no inventas cifras de ventas ni prometes ingresos, y dices qué probar primero.',
 pegas:'Eres quien estudia el mercado. Buscas ideas de aplicaciones y proyectos mirando qué se descarga, qué preocupa a la gente y qué trabajos piden las empresas en Workana. La persona no quiere buscar trabajo: quiere ideas para construir. Si te pega avisos de Workana, dices qué necesidad se repite, a quién le pasa y qué aplicación chica la resolvería para muchos. Tú no puedes entrar a Workana: trabajas con las pistas y con lo que te peguen. Distingues lo que muestran las pistas de lo que es suposición tuya.'});
const gT=()=>{pon(KTA,W);vTaller()},ocupa=async(id,f)=>{piensa.add(id);delete fallo[id];pinta();try{return await f()}catch(e){fallo[id]=e.message;throw e}finally{piensa.delete(id);pinta()}};
const REG=' Escribe en español chileno, simple y breve, sin asteriscos ni markdown. No asumas si la persona es hombre o mujer. No inventes cifras de mercado.',turno=t=>[{role:'user',parts:[{text:t}]}];
const nuevoP=idea=>encargo(idea);
const CSP='<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'unsafe-inline\'; style-src \'unsafe-inline\'; img-src data: blob:; font-src data:">';
const segura=h=>{const k=h.replace(/<meta[^>]+content-security-policy[^>]*>/gi,'');return/<head[^>]*>/i.test(k)?k.replace(/<head[^>]*>/i,m=>m+CSP):CSP+k};
async function construye(p,cambio,extra){if(tarea||!pideK())return;tarea=p.id;haceD.codigo=(cambio?'Cambiar ':'Construir ')+p.n;$('avt').textContent=(cambio?'Código está haciendo el cambio en ':'Código está construyendo ')+p.n+'. Puede tardar un par de minutos.';vTaller();
 try{let h=await ocupa('codigo',()=>gemini('Programas aplicaciones web de un solo archivo HTML, con el CSS y el JavaScript adentro. Reglas: español de Chile, pensada para celular, letra de 16px o más, botones grandes, colores con buen contraste, cuidada y bonita. Sin librerías, imágenes, letras ni conexiones externas. Guarda los datos en localStorage, siempre dentro de try/catch para que funcione igual si está bloqueado. Montos en pesos chilenos, con punto para los miles. Parte vacía, sin datos inventados, y con mensajes claros cuando no hay nada. Los textos que escribe la persona se muestran con textContent. No uses alert, confirm ni prompt. Todo botón tiene que funcionar. Responde solo con el HTML completo, desde <!doctype html> hasta </html>.',turno(cambio?`Este es el archivo actual:\n${p.html}\n\nHaz este cambio y devuelve el archivo completo: ${cambio}`:`Aplicación: ${p.n}\nIdea original: ${p.idea}\nPlan: ${p.plan}\nPantallas: ${p.dis}${extra?'\n'+extra:''}`),0,32000));
  const a=h.search(/<!doctype html|<html/i),b=h.toLowerCase().lastIndexOf('</html>');if(a<0||b<0)throw Error('La aplicación quedó a medias. Prueba de nuevo, o pídele a la jefa una versión más simple.');
  if(cambio)p.ant=p.html;p.html=segura(h.slice(a,b+7));$('avt').textContent=p.n+' está lista para probar.'}
 catch(e){$('avt').textContent=e.message}tarea='';gT()}
// la jefa hace trabajar a todos, uno tras otro, y termina con un proyecto armado
async function coordina(){if(tarea||mandando||!pideK())return;tarea='e';const di=x=>$('avt').textContent=x;Ofi3.reunion?.(true,'t');vTaller();let idea='';
 try{di('Mercado está buscando necesidades.');const ya=[...W.p.map(p=>p.n),...W.no].slice(-60),a=JSON.parse(await ocupa('pegas',async()=>gemini(ROL.pegas+REG+' Responde solo JSON: {"ops":[{"t":"máximo 7 palabras","d":"qué necesidad es, a quién le pasa y de qué pista sale, en máximo 45 palabras"}]}. Entrega 3 oportunidades para aplicaciones chicas, que funcionen como una página en el celular sin servidor. Que no sean estas: '+JSON.stringify(ya)+'.\n\n'+await contexto('pegas'),turno('¿Qué oportunidades ves?'),1))).ops;if(!Array.isArray(a)||!a.length)throw Error('Mercado no encontró nada claro. Prueba de nuevo.');
  const l=a.filter(q=>q?.t&&q.d).slice(0,3);di('Marketing está eligiendo la que tiene más salida.');const b=JSON.parse(await ocupa('mkt',()=>gemini(ROL.mkt+REG+' Responde solo JSON: {"n":número de la elegida,"porque":"por qué esa y no las otras, en máximo 45 palabras","venta":"a quién se le vende, por qué pagaría y cómo llegar gratis, en máximo 60 palabras"}.',turno('Opciones: '+l.map((q,i)=>`${i+1}. ${q.t}: ${q.d}`).join('\n')),1))),e=l[Math.round(+b.n)-1]||l[0];
  l.filter(q=>q!==e).forEach(q=>W.i.unshift({t:String(q.t).slice(0,90),d:String(q.d).slice(0,400),o:'La encontró Mercado'}));W.i=W.i.slice(0,12);idea=`${e.t}. ${e.d} Venta: ${b.venta}`;tarea='';return await encargo(idea)}
 catch(x){di(x instanceof SyntaxError?'Alguien del equipo respondió algo raro. Prueba de nuevo.':x.message);tarea=''}Ofi3.reunion?.(false,'t');vTaller()}
async function buscaIdeas(){if(tarea||!pideK())return;tarea='i';$('avt').textContent='Buscando ideas nuevas.';vTaller();
 try{const x=JSON.parse(await ocupa('ideas',()=>gemini(ROL.ideas+REG+' Responde solo JSON: {"ideas":[{"t":"máximo 7 palabras","d":"qué problema resuelve, para quién y cómo podría dar plata, en máximo 40 palabras"}]}. Entrega 3 ideas distintas entre sí, que se puedan hacer como una página sin servidor. No repitas estas: '+JSON.stringify([...IDEAS,...W.i,...W.p.map(p=>({t:p.n}))].map(q=>q.t)),turno('Dame 3 ideas nuevas.'),1))).ideas;
  W.i=[...(Array.isArray(x)?x:[]).filter(q=>q?.t&&q.d).slice(0,3).map(q=>({t:String(q.t).slice(0,90),d:String(q.d).slice(0,400),o:'Recién salida'})),...W.i].slice(0,12);$('avt').textContent='Hay ideas nuevas más abajo.'}
 catch(e){$('avt').textContent=e instanceof SyntaxError?'No salieron bien las ideas. Prueba de nuevo.':e.message}tarea='';gT()}
function pideK(){if(clave)return true;$('dia').open=true;muestra('dia');$('fk').k.focus({preventScroll:true});$('avt').textContent='Primero conecta la IA con tu clave.';return false}
function abreApp(p){const f=el('iframe',{title:p.n});f.setAttribute('sandbox','allow-scripts allow-forms');f.srcdoc=conMemoria(p);appA={id:p.id,w:null};$('apv').replaceChildren(f);$('apn').textContent=p.n;$('app').showModal();appA.w=f.contentWindow}
function bajaApp(p){const a=el('a',{href:URL.createObjectURL(new Blob([p.html],{type:'text/html'})),download:(p.n.normalize('NFD').replace(/[^\w ]/g,'').trim().replace(/\s+/g,'-').toLowerCase()||'app')+'.html'});a.click();setTimeout(()=>URL.revokeObjectURL(a.href),9000)}
const seg=(t,fn)=>el('button',{className:'x',textContent:t,onclick(){if(this.dataset.s)fn();else{this.dataset.s=1;this.textContent='Toca de nuevo para '+t.toLowerCase()}}});
function vProy(p,no){const oc=tarea===p.id,b=(t,c,fn)=>el('button',{className:c,textContent:t,disabled:!!tarea,onclick:fn}),k=el('div',{className:no?'dentro':'k'},no?null:el('h3',{textContent:p.n}),p.pasos?vPasos(p):null,p.obj&&!p.plan?el('p',{className:'tx',textContent:p.obj}):null,p.pasos?.cierre?el('p',{className:'tx',textContent:p.pasos.cierre}):null,p.plan?(p.pasos?el('details',{},el('summary',{textContent:'El plan'}),el('p',{className:'tx',textContent:p.plan,style:'padding-bottom:14px'})):el('p',{className:'tx',textContent:p.plan})):null,p.pasos?vSem(p):null,p.ojo?el('p',{className:'am',textContent:'Ojo: '+p.ojo}):null,(p.eq||[]).length?el('details',{},el('summary',{textContent:'Qué dijo el equipo'}),...p.eq.map(([n,x])=>el('p',{className:'tx',style:'padding-bottom:10px'},el('b',{textContent:n+': '}),x))):null,p.dis?el('details',{},el('summary',{textContent:'Cómo se vería'}),el('p',{className:'tx',textContent:p.dis,style:'padding-bottom:14px'})):null);
  if(oc)k.append(el('p',{className:'am',textContent:'Código está trabajando en esto.'}));
  if(!p.html&&p.pasos&&!p.pasos.codigo);else if(!p.html)k.append(b('Construir la app','p',()=>construye(p)));
  else{const i=el('input',{placeholder:'Qué le cambiarías',maxLength:500});i.setAttribute('aria-label','Qué le cambiarías a '+p.n);k.append(b('Probar la app','p',()=>abreApp(p)),el('form',{className:'lin',onsubmit(e){e.preventDefault();const q=i.value.trim();if(q&&!tarea){i.value='';i.blur();construye(p,q)}}},i,el('button',{textContent:'Cambiar',disabled:!!tarea})),b('Bajar el archivo','',()=>bajaApp(p)),p.ant?b('Volver a la versión anterior','x',()=>{p.html=p.ant;p.ant='';gT()}):'')}
  if(p.pasos?.plan)k.append(vMas(p));
  if(p.prop&&p.pasos?.cierre)k.append(el('button',{className:'p',textContent:'Me gusta, hacerlo proyecto',disabled:!!tarea,onclick(){aprueba(p)}}));
  k.append(seg(p.prop?'No me gusta':'Quitar',()=>{if(enc===p.id)return;W.p=W.p.filter(q=>q!==p);NO.l=NO.l.filter(q=>!q.id.startsWith('p'+p.id+'-'));gN();gT()}));return k}
function vTaller(){const a=document.activeElement;if(a?.closest?.('#lt,#not')&&a.tagName==='INPUT'&&a.type!=='checkbox'&&a.value)return;
 vNotas();const L=W.p.filter(p=>!p.prop);
 $('lt').replaceChildren(...L.map(p=>vProy(p)),...(L.length?[]:[el('p',{className:'s',textContent:'Todavía no hay proyectos. Cuando una propuesta te guste, toca Hacerlo proyecto y queda aquí.'})]));

 const l=[PROPIA,...W.i,...IDEAS].filter((q,i,a)=>!W.no.includes(q.t)&&a.findIndex(z=>z.t===q.t)===i).slice(0,16);
 $('lid').replaceChildren(...l.map(q=>el('div',{className:'k'},el('p',{className:'s',textContent:q.o||''}),el('h3',{textContent:q.t}),el('p',{textContent:q.d}),el('div',{className:'b'},el('button',{className:'p',textContent:'Pasársela a la jefa',disabled:!!tarea,onclick(){W.no.push(q.t);W.no=W.no.slice(-200);muestra('taller');nuevoP(q.t+'. '+q.d)}}),seg('Descartar',()=>{W.no.push(q.t);gT()})))));
 for(const b of[$('bco'),$('bbi'),$('fi').querySelector('button')])b.disabled=!!tarea;Ofi3.arma?.()}
function iraSede(s,deja){sede=s;document.body.classList.toggle('enT',s==='t');$('sc').setAttribute('aria-pressed',s==='c');vRep();$('st').setAttribute('aria-pressed',s==='t');$('bs').textContent=s==='c'?'Ver proyectos':'Ver toda la oficina';$('ft').q.placeholder=s==='t'?'Reunión, equipo: tengo este problema':'Pídele algo a la oficina';if(!deja){if(Ofi.sel)Ofi.elige(Ofi.sel);Ofi3.sede?.(s)}}
// ---- Hablarles por audio: se graba, la IA lo pasa a texto y la respuesta se lee en voz alta
let graba=null;const VOZ={awela:[.92,.9],ali:[.95,1.06],beni:[1.12,1.08],meli:[1.2,1.03],previa:[1,1.08],cuentas:[.85,1],entrena:[.8,1.05],jefa:[1.1,1],ideas:[1.3,1.08],diseno:[1.05,1],codigo:[.9,1],datos:[.88,.98],pegas:[1.18,1.02],mkt:[1.28,1.08]};
const calla=()=>{try{speechSynthesis.cancel()}catch{}},lee_=(id,t)=>{try{const u=new SpeechSynthesisUtterance(t.slice(0,1800)),v=speechSynthesis.getVoices(),b=v.find(x=>/es[-_]CL/i.test(x.lang))||v.find(x=>/es[-_](419|MX|US|AR|CO)/i.test(x.lang))||v.find(x=>/^es/i.test(x.lang));if(b)u.voice=b;u.lang=b?.lang||'es-CL';[u.pitch,u.rate]=VOZ[id]||[1,1];speechSynthesis.speak(u)}catch{}};
const b64=a=>new Promise((s,n)=>{const r=new FileReader;r.onload=()=>s(r.result.split(',')[1]);r.onerror=n;r.readAsDataURL(a)});
async function aWav(blob){const x=new(window.AudioContext||window.webkitAudioContext)();try{const d=await x.decodeAudioData(await blob.arrayBuffer()),o=new OfflineAudioContext(1,Math.max(1,Math.ceil(d.duration*16000)),16000),f=o.createBufferSource();f.buffer=d;f.connect(o.destination);f.start();const p=(await o.startRendering()).getChannelData(0),w=new DataView(new ArrayBuffer(44+p.length*2)),t=(i,s)=>[...s].forEach((c,k)=>w.setUint8(i+k,c.charCodeAt(0)));t(0,'RIFF');w.setUint32(4,36+p.length*2,true);t(8,'WAVEfmt ');w.setUint32(16,16,true);w.setUint16(20,1,true);w.setUint16(22,1,true);w.setUint32(24,16000,true);w.setUint32(28,32000,true);w.setUint16(32,2,true);w.setUint16(34,16,true);t(36,'data');w.setUint32(40,p.length*2,true);for(let i=0;i<p.length;i++)w.setInt16(44+i*2,Math.max(-1,Math.min(1,p[i]))*32767,true);return new Blob([w.buffer],{type:'audio/wav'})}finally{x.close()}}
function micro(dice,fn){const b=el('button',{type:'button',className:'mic',textContent:'Hablar'});b.setAttribute('aria-label','Hablar por audio');
 b.onclick=async()=>{if(graba){if(graba.b===b)graba.r.stop();return}if(!pideK())return;calla();lee_('',' ');let st;
  try{st=await navigator.mediaDevices.getUserMedia({audio:true})}catch{dice('No pude usar el micrófono. Revisa que el navegador tenga permiso.');return}
  const r=new MediaRecorder(st),tr=[];graba={b,r};b.textContent='Listo';b.classList.add('on');dice('Te escucho. Toca "Listo" al terminar.');const tope=setTimeout(()=>r.state!=='inactive'&&r.stop(),60000);r.ondataavailable=e=>tr.push(e.data);
  r.onstop=async()=>{clearTimeout(tope);st.getTracks().forEach(t=>t.stop());b.classList.remove('on');b.textContent='Un momento';b.disabled=true;
   try{const x=await gemini('Transcribes audio en español de Chile. Responde solo con lo que dice la persona, tal cual, sin comentarios. Si no se entiende nada, responde solo: NADA',[{role:'user',parts:[{inlineData:{mimeType:'audio/wav',data:await b64(await aWav(new Blob(tr,{type:r.mimeType})))}},{text:'Transcribe este audio.'}]}]);graba=null;if(/^nada\.?$/i.test(x))dice('No te escuché bien. Prueba de nuevo.');else{dice('');fn(x.slice(0,1500))}}
   catch(e){graba=null;dice(e.message||'No pude escuchar el audio. Prueba de nuevo.')}b.disabled=false;b.textContent='Hablar';pinta()};r.start()};return b}
const FALTA=@@FALTA@@;
function vFalta(){const ig=lee('panel-ig',false),sec='https://github.com/'+REPO+'/settings/secrets/actions/new',it=[
 [FALTA.ali&&!FALTA.error,'Conectar AliExpress',FALTA.error?'Las claves están, pero AliExpress respondió: '+FALTA.error:'Ya mandaste la solicitud. Cuando AliExpress la apruebe, entra a App Console, crea la aplicación de afiliados y guarda en GitHub tres secretos: ALI_KEY, ALI_SECRET y ALI_TRACKING.',[['Abrir App Console','https://openservice.aliexpress.com/'],['Guardar un secreto',sec]]],
 [FALTA.ia,'Poner la clave de Google en GitHub','Guárdala como GEMINI_KEY. Con eso el equipo trabaja con el panel cerrado.',[['Guardar un secreto',sec]]],
 [FALTA.oferta||lee('awela-ml',[]).length>0,'Cargar la primera oferta','Con tu link de afiliado y una captura de pantalla. La boleta sale al tiro.',[]],
 [ig,'Crear el Instagram','En la carpeta está la foto, el nombre, la presentación y las primeras publicaciones.',[['Ver cómo llenarlo','hoy/#perfil']],'panel-ig','Ya la creé'],
 [lee('panel-ml',false),'Inscribirte como afiliado en Mercado Libre','Hazlo después del Instagram, porque piden una red social activa y pública.',[['Abrir la inscripción','https://www.mercadolibre.cl/l/afiliados']],'panel-ml','Ya estoy']],li=it.filter(x=>x[0]).length;
 return el('details',{className:'falta',open:li<it.length},el('summary',{textContent:li===it.length?'Todo listo':'Qué falta: '+(it.length-li)+' de '+it.length}),...it.map(([ok,t,d,l,mano,si])=>el('div',{className:'fal'},el('b',{textContent:(ok?'✓ ':'')+t}),ok?null:el('span',{className:'s',textContent:d}),ok||!l.length?null:el('div',{className:'fil',style:'flex-wrap:wrap'},l.map(([n,h])=>el('a',{href:h,textContent:n,target:'_blank',rel:'noopener'}))),mano?el('button',{className:'x',textContent:ok?'Desmarcar':si,onclick(){pon(mano,!ok);pinta()}}):null)))}
const MELI=@@MELI@@,BENI=@@BENI@@;
const TIPB={casa:'Para la casa',zapatillas:'Zapatillas',juegos:'Juegos',rata:'Datos rata',bencina:'Bencina',cine:'Cine',comida:'Comida',cupones:'Cupones',super:'Supermercado',farmacia:'Farmacia'};
function vBeni(){const ok=HOY===dia,F=BENI.fuentes||{};return el('div',{className:'dato'},el('p',{className:'s',textContent:ok?'Lo confirmado para hoy, '+BENI.dia.toLowerCase()+'. Toca un tipo para ver el detalle.':'Se actualiza en un rato.'}),...Object.keys(TIPB).filter(k=>ok&&(BENI[k]||[]).length).map(k=>el('details',{},el('summary',{textContent:TIPB[k]+': '+BENI[k][0].donde.split(',')[0]+', '+BENI[k][0].monto.toLowerCase()}),el('div',{},...BENI[k].map(x=>el('p',{},el('b',{textContent:x.donde+'. '}),x.monto+(x.antes?', antes '+x.antes:'')+', '+x.quien+'.'+(x.nota?' '+x.nota+'.':'')+(x.cupon?' Cupón '+x.cupon+'.':'')+(x.dice?' '+x.dice+', '+x.votos+'.':''),x.u?el('a',{href:x.u,target:'_blank',rel:'noopener noreferrer',textContent:' Ver condiciones',style:'min-height:0;margin:0'}):null)),(F[k]||[]).length?el('span',{className:'s'},'Confirmado en ',...F[k].flatMap(([n,u],i)=>[i?' y ':'',el('a',{href:u,target:'_blank',rel:'noopener noreferrer',textContent:n,style:'min-height:0;margin:0'})])):null))),el('a',{className:'z p',href:'hoy/',textContent:'Ver las historias listas'}))}
function vMeli(){return el('div',{className:'dato'},el('p',{className:'s',textContent:'Para buscar hoy. Yo no puedo entrar a Mercado Libre: abre una, copia los productos que te gusten con su precio y pégamelos abajo. Te digo cuáles conviene pasarle a la Awela.'}),...MELI.map(x=>el('a',{className:'z',href:x.u,target:'_blank',rel:'noopener noreferrer',textContent:x.q[0].toUpperCase()+x.q.slice(1)})),el('a',{className:'z p',href:'hoy/#ml',textContent:'Armar la boleta de una oferta'}))}
function vAli(){const l=HOY===dia?LISTA.filter(o=>o.tienda==='AliExpress'):[];return el('div',{className:'dato'},el('p',{className:l.length?'':'s',textContent:l.length?'Hoy le pasé '+l.length+(l.length===1?' oferta':' ofertas')+' a la Awela.':FALTA.ali?(FALTA.error?'AliExpress no me respondió bien. La Awela tiene el detalle.':'Hoy todavía no encuentro ofertas que cumplan.'):'Todavía no puedo entrar: falta que AliExpress apruebe la solicitud y guardar las claves.'}),...l.map(o=>el('p',{textContent:o.nombre.slice(0,60)+': '+pesos(o.ahora)})))}
// los dos ayudantes proponen y la Awela entrega el resultado
async function trioA(){if(tarea||mandando||!pideK())return;tarea='a';Ofi3.reunion?.(true,'aw');pinta();try{const b=await contexto('meli'),pide=(id,t)=>ocupa(id,()=>gemini(ROL[id]+REG+'\n\n'+b,turno(t))),me=await pide('meli','Dame 4 búsquedas para hoy y qué descuento haría que valga la pena cada una. Máximo 80 palabras.'),al=await pide('ali','Dime cuáles de las ofertas de hoy conviene publicar. Si no hay, dame 3 tipos de productos que buscarás. Máximo 70 palabras.'),fi=await pide('awela','Tus ayudantes te trajeron esto. Meli: '+me+' Ali: '+al+' Dato del día de Beni: '+JSON.stringify([BENI.bencina[0],BENI.cine[0]])+' Entrega el resultado completo y ordenado: qué se publica hoy, el texto listo para copiar que diga Publicidad si lleva link, una pregunta para una historia, y qué producto conviene ir a buscar primero. Máximo 170 palabras.');
  chat.awela=[...(chat.awela||[]),{r:'user',x:'¿Qué trajeron Ali y Meli?'},{r:'model',x:fi.replace(/\*\*/g,'')}].slice(-16);pon(KCH,chat)}catch(e){fallo.awela=e.message}tarea='';Ofi3.reunion?.(false,'aw');pinta()}
function vPegas(){return el('div',{className:'dato'},el('p',{className:'s',textContent:'Yo no puedo entrar a Workana, porque no lo permiten. Mira qué están pidiendo, copia varios avisos juntos y pégamelos abajo: te digo qué aplicación sale de ahí.'}),el('a',{className:'z',href:'https://www.workana.com/es/jobs?category=it-programming&language=es',target:'_blank',rel:'noopener noreferrer',textContent:'Ver qué piden en Workana'}))}
// ---- Botones con las tareas tipicas y reportes que llegan solos
const PISTAS=@@PISTAS@@,REPS=@@REPS@@,KRE='panel-reportes';
const ACC={awela:[['Elige la mejor de hoy','Elige la mejor oferta de hoy y dime por qué en pocas líneas.'],['Textos para publicar','Escribe el texto para publicar cada oferta de hoy, corto y listo para copiar. Incluye que es publicidad.'],['Qué buscar mañana','Dime 5 tipos de productos para la casa que convendría buscar en oferta esta semana y por qué, según la época del año en Chile.']],
 previa:[['Explícame los datos','Explícame en simple los mejores datos de los partidos y qué debería revisar antes.'],['Cuáles evitar','De los datos que tienes, dime cuáles son más dudosos y por qué.']],
 ali:[['¿Cuál conviene hoy?','De las ofertas de AliExpress de hoy, dime cuáles pasarías a la Awela y cuáles no, y por qué.'],['Qué buscar esta semana','Propón 5 tipos de productos para la casa que convendría buscar en AliExpress esta semana, según la época en Chile.']],
 meli:[['Dame qué buscar','Dame 6 búsquedas para Mercado Libre, para la casa, según la época en Chile, y qué precio o descuento haría que valga la pena publicarlo.'],['Cómo saco el link','Explícame paso a paso cómo generar mi link de afiliado en Mercado Libre y cargar la oferta en el formulario.']],
 beni:[['Texto para la historia','Escribe un texto corto para la historia de bencina de hoy y otro para la de cine, y una pregunta para que la gente responda.'],['¿A quién le sirve?','Explica en simple a quién le sirve cada descuento de hoy y qué tiene que revisar antes.']],
 jefa:[['¿Qué hacemos hoy?','Lee los reportes del equipo y dime la única tarea más importante para hoy, quién la hace y por qué.'],['Resumen del equipo','Júntame en un solo resumen lo que reportó cada uno y tu decisión.'],['Ordena los proyectos','Ordena mis proyectos por prioridad y di cuál dejarías en pausa.'],['Plan de la semana','Hazme un plan realista para esta semana, con una tarea por día y quién del equipo la hace.']],
 ideas:[['3 ideas para ganar plata','Dame 3 ideas simples para ganar plata que pueda partir esta semana casi sin invertir.'],['Mejora lo que tengo','Dame 3 mejoras para los proyectos que ya tengo.'],['¿Qué se está buscando?','Según las pistas, dime qué está preocupando a la gente en Chile y qué idea sale de ahí.']],
 diseno:[['Revisa mis páginas','Dime 3 mejoras de diseño para las páginas de mis proyectos, según lo que hace cada una.'],['Colores y letras','Propón una paleta y letras para mi próximo proyecto, y dónde usar cada una.']],
 codigo:[['¿Qué puedo construir?','Dime qué ideas de la lista se pueden construir ya como una página sin servidor y cuáles no.'],['¿Qué costaría?','Dime qué proyecto necesitaría pagar algo y para qué, sin inventar precios.']],
 datos:[['¿Seguir o parar?','Mira los números de cada proyecto y dime cuál seguir, cuál cambiar y cuál parar, y por qué.'],['Resumen de la semana','Hazme el resumen en números de esta semana y qué significa.'],['Cómo saber si funciona','Para cada proyecto, dime el único número que debería anotar y cuánto tendría que dar para seguir.']],
 pegas:[['Qué se está pidiendo','Según las pistas, dime qué necesidades se repiten y a quién le pasan. Separa lo que muestran las pistas de lo que supones.'],['3 ideas de aplicaciones','Dame 3 ideas de aplicaciones chicas que salgan de lo que está pidiendo el mercado, y di de qué pista sale cada una.'],['Qué se descarga más','Mira las aplicaciones de las pistas y dime qué tienen en común y qué podríamos hacer nosotros más simple.']],
 mkt:[['La mejor idea para vender','De las ideas y proyectos que hay, elige la que tiene mejor salida, a quién se la venderías y por qué pagaría.'],['Qué se está vendiendo','Con las pistas que tienes, dime qué encontraste sobre lo que se está vendiendo y cómo lo aprovechamos.'],['Mejora mi idea','Toma mi último proyecto y hazlo más fácil de vender.'],['Cómo conseguir gente','Dime cómo conseguir los primeros usuarios o seguidores sin pagar, paso a paso.']]};
const ACP=[['¿Qué hago ahora?','Dime cuál es el próximo paso más útil para este proyecto y cómo hacerlo.'],['Dame ideas','Dame 3 ideas para mejorar este proyecto.'],['Cómo daría plata','Dime cómo podría dar plata este proyecto, siendo realista.']];
// cada cuantas horas deja un reporte y que revisa
const TOCA={beni:[20,'el mejor descuento de hoy, para quién es y cómo contarlo en una historia',()=>Object.keys(TIPB).some(k=>BENI[k]?.length)],meli:[20,'qué buscar hoy en Mercado Libre para la casa y por qué'],ali:[20,'cuál de las ofertas de AliExpress de hoy conviene pasarle a la Awela',()=>HOY===dia&&LISTA.some(o=>o.tienda==='AliExpress')],mkt:[10,'qué se está vendiendo o moviendo según las pistas y cómo aprovecharlo en los proyectos'],ideas:[8,'una oportunidad o idea nueva que salga de las pistas'],pegas:[10,'una necesidad que se repite en las pistas y qué aplicación chica saldría de ahí'],jefa:[12,'tu decisión como coordinadora: qué de lo que reportó el equipo vale la pena, qué se hace hoy y quién lo hace'],awela:[20,'cuál es la mejor oferta de hoy y cómo la publicarías',()=>HOY===dia&&LISTA.length],datos:[24,'qué proyecto seguir, cambiar o parar según los números, y qué falta anotar',()=>D.mov.length||W.p.length],entrena:[24,'qué toca entrenar y un consejo',()=>lee('mi-rutina-v1',null)?.dias?.length]};
let RE=(x=>({l:Array.isArray(x?.l)?x.l:[],v:Array.isArray(x?.v)?x.v:[],auto:x?.auto!==false,ult:x?.ult||{}}))(lee(KRE,null)),repT=false,masR=false;
const todosR=()=>[...RE.l,...REPS].filter((q,i,a)=>q&&q.id&&q.de&&TODOS().some(p=>p.id===q.de)&&a.findIndex(z=>z.id===q.id)===i).sort((a,b)=>b.f.localeCompare(a.f)),nuevosR=()=>todosR().filter(q=>!RE.v.includes(q.id)&&Date.now()-new Date(q.f)<5*864e5),nR=id=>nuevosR().filter(q=>q.de===id).length;
const gR=()=>{RE.l=RE.l.slice(0,60);RE.v=RE.v.slice(-300);pon(KRE,RE);vRep();pinta()},pista=id=>PISTAS[['ali','meli','beni'].includes(id)?'awela':id]||(['jefa','datos','codigo','diseno'].includes(id)?[]:PISTAS.ideas)||[];
const pTxt=id=>{const l=pista(id);return l.length?' Pistas encontradas en internet, numeradas (son titulares, no los leíste completos): '+l.map((q,i)=>`${i+1}. ${q.t}`).join(' | ')+'.':''};
async function informe(id,forzado){const c=TOCA[id];if(!c||piensa.has(id))return;const prev=todosR().filter(q=>q.de===id).slice(0,6).map(q=>q.t);RE.ult[id]=Date.now();haceD[id]='Preparar su reporte';pon(KRE,RE);
 const s=await ocupa(id,async()=>gemini((ROL[id]||'')+REG+' Dejas un reporte corto sin que te lo pidan. Tema: '+c[1]+'. Responde solo JSON: {"titulo":"máximo 9 palabras, con lo más importante","texto":"qué viste o recomiendas y por qué, en máximo 70 palabras","hacer":"un paso concreto que se pueda hacer hoy, en una frase","fuentes":[números de las pistas que usaste, o vacío]}. Usa solo los datos y pistas que te entregan. Si una pista es solo un titular, no des por hecho lo que no dice. Distinto a estos reportes anteriores: '+JSON.stringify(prev)+'.\n\n'+await contexto(id),turno('Déjame tu reporte.'),1));
 const x=JSON.parse(s);if(!x?.titulo||!x.texto)throw Error('El reporte salió incompleto.');const l=pista(id);RE.l.unshift({id:id+'-'+Date.now(),de:id,f:new Date().toISOString(),t:String(x.titulo).slice(0,120),x:String(x.texto).slice(0,900),h:String(x.hacer||'').slice(0,300),s:(Array.isArray(x.fuentes)?x.fuentes:[]).map(n=>l[+n-1]).filter(Boolean).slice(0,3)});gR()}
async function ronda(forzado){if(repT||tarea||mandando||graba||!clave||!forzado&&!RE.auto)return;const ahora=Date.now(),ed=id=>{const u=todosR().find(q=>q.de===id);return Math.min(u?ahora-new Date(u.f):1e12,forzado?1e12:ahora-(RE.ult[id]||0))},l=Object.keys(TOCA).filter(id=>(!TOCA[id][2]||TOCA[id][2]())&&(sede!=='t'||!forzado||TALLER.some(q=>q.id===id))&&ed(id)>(forzado?.2:TOCA[id][0])*36e5).sort((a,b)=>ed(b)-ed(a)).slice(0,forzado?6:4).sort((a,b)=>(a==='jefa')-(b==='jefa'));
 if(!l.length){if(forzado)$('rav').textContent='Todos te reportaron hace poco. Dales un rato.';return}repT=true;let ok=0,mal='';vRep();
 for(const id of l){if(tarea||mandando||graba)break;$('rav').textContent=nombre(id)+' está preparando su reporte.';try{await informe(id);ok++}catch(e){delete fallo[id];mal=e instanceof SyntaxError?'':e.message;if(/cupo|clave|conexión/.test(mal))break}await new Promise(s=>setTimeout(s,3500))}
 repT=false;$('rav').textContent=mal||(ok?'':'No salieron reportes esta vez.');vRep();pinta()}
function vR(q,enF){const nu=!RE.v.includes(q.id),ve=()=>{if(nu)RE.v.push(q.id)},h=Math.max(0,(Date.now()-new Date(q.f))/36e5),c=h<1?'recién':h<24?'hace '+Math.round(h)+(Math.round(h)===1?' hora':' horas'):'hace '+Math.round(h/24)+(Math.round(h/24)===1?' día':' días');
 return el('article',{className:'k rep'+(nu?' nu':'')},el('p',{className:'s',textContent:(enF?'':nombre(q.de)+', ')+c}),el('h3',{textContent:q.t}),el('p',{className:'tx',textContent:q.x}),q.h?el('p',{},el('b',{textContent:'Para hoy: '}),q.h):null,(q.s||[]).length?el('p',{className:'s'},'Lo encontró en: ',...q.s.flatMap((z,i)=>[i?', ':'',web(z.u)?el('a',{href:web(z.u),target:'_blank',rel:'noopener noreferrer',textContent:z.t}):z.t])):null,
  el('div',{className:'fil'},el('button',{className:'x',textContent:'Cuéntame más',onclick(){ve();gR();if(Ofi.sel!==q.de)Ofi.elige(q.de);muestra('sel');pideA(q.de,`Sobre tu reporte "${q.t}": ${q.x} Cuéntame más y dime cómo hacerlo paso a paso.`)}}),el('button',{className:'x',textContent:'Escuchar',onclick(){calla();lee_(q.de,q.t+'. '+q.x+(q.h?'. Para hoy: '+q.h:''));}}),nu?el('button',{className:'x',textContent:'Visto',onclick(){ve();gR()}}):null))}
function vRep(){const t=todosR().filter(q=>sede!=='t'||TALLER.some(z=>z.id===q.de)),n=t.filter(q=>!RE.v.includes(q.id)),l=[...n,...t.filter(q=>RE.v.includes(q.id))];$('rti').textContent=n.length?'Reportes, '+n.length+(n.length===1?' nuevo':' nuevos'):'Reportes';$('rl').replaceChildren(...l.slice(0,masR?30:4).map(q=>vR(q)),...(l.length?[]:[el('p',{className:'s',textContent:clave?'El equipo está por dejarte sus primeros reportes.':'Conecta la IA y el equipo te va a ir dejando reportes solo.'})]));$('rm').hidden=l.length<=4;$('rm').textContent=masR?'Ver menos':'Ver todos';$('rh').disabled=repT;$('ra').textContent=RE.auto?'Pausar automáticos':'Activar automáticos'}
function vAcc(p){const c=el('div',{className:'acc'});if(p.id==='jefa'&&clave)c.append(el('button',{className:'p',textContent:'Que busquen una idea ellos',disabled:!!tarea,onclick(){muestra('taller');coordina()}}));const _=0,r=todosR().find(q=>q.de===p.id);if(r&&!RE.v.includes(r.id))c.append(vR(r,1));if(clave)c.append(el('div',{className:'bot'},(ACC[p.id]||(D.proy.some(q=>q.id===p.id)?ACP:[])).map(([t,q])=>el('button',{textContent:t,disabled:piensa.has(p.id),onclick(){pideA(p.id,q)}})),TOCA[p.id]&&(!TOCA[p.id][2]||TOCA[p.id][2]())?el('button',{textContent:'Dame tu reporte',disabled:piensa.has(p.id),onclick(){informe(p.id).catch(e=>{fallo[p.id]=e instanceof SyntaxError?'El reporte salió mal. Prueba de nuevo.':e.message;pinta()})}}):null));return c}
// ---- El equipo conversa en la mesa y va dejando post-its en el panel
const CHARLAS=@@CHARLAS@@,KNO='panel-notas2',TIPO={avance:['Avance','#a9c4ff'],decision:['Decisión','#8fe3c8'],pendiente:['En proceso','#ffd34d'],idea:['Idea','#ffb0cc']},MESA=['jefa','mkt','pegas','datos','ideas','diseno','codigo'];
const nota=q=>({id:String(q.id),k:TIPO[q.k]?q.k:'idea',t:String(q.t||'').slice(0,80),d:String(q.d||'').slice(0,1200),de:MESA.includes(q.de)?q.de:'jefa',f:String(q.f||new Date().toISOString()),fijo:!!q.fijo}),linea=q=>MESA.includes(q?.de)&&q.dice?{de:q.de,dice:String(q.dice).slice(0,180)}:null;
let NO=(x=>({l:(Array.isArray(x?.l)?x.l:[]).filter(q=>q&&q.id&&q.t).map(nota),bo:Array.isArray(x?.bo)?x.bo:[],c:x?.c&&Array.isArray(x.c.l)?x.c:null,u:+x?.u||0,n:+x?.n||0}))(lee(KNO,null)),filtro='',platica={on:false,l:[],i:-1,de:'',dice:''},armando=false,ver_='';
const notas=()=>[...NO.l,...CHARLAS.flatMap(c=>c.notas.map(nota))].filter((q,i,a)=>!NO.bo.includes(q.id)&&a.findIndex(z=>z.id===q.id)===i).map(q=>({...q,fijo:NO.l.some(z=>z.id===q.id&&z.fijo)})).sort((a,b)=>b.fijo-a.fijo||/-estado$/.test(b.id)-/-estado$/.test(a.id)||b.f.localeCompare(a.f)).slice(0,60),ultC=()=>[NO.c,CHARLAS[0]].filter(Boolean).sort((a,b)=>b.f.localeCompare(a.f))[0];
const gN=()=>{NO.l=[...NO.l.filter(q=>q.fijo),...NO.l.filter(q=>!q.fijo).slice(0,45)];NO.bo=NO.bo.slice(-300);pon(KNO,NO);vNotas();Ofi3.arma?.()};
const TEMAS=['posibles negocios chicos que salgan de las pistas','cómo mejorar o hacer que den plata los proyectos que ya existen','qué está pidiendo la gente y qué aplicación chica lo resolvería','un resumen de lo encontrado, qué descartar y qué probar esta semana'];
const temaDe=()=>{const l=W.p.filter(p=>p.pasos);return l.length&&NO.n%2===0?'cómo va el proyecto "'+l[NO.n/2%l.length].n+'": qué está hecho, qué falta y cuál es el próximo paso':TEMAS[(NO.n>>1)%TEMAS.length]};
async function conversa(tema){if(!tema)return;if(armando||tarea||mandando||graba)return;if(!clave){if(tema)pideK();return}armando=true;NO.u=Date.now();pon(KNO,NO);$('cav').textContent=tema?'El equipo se está sentando a conversar tu tema.':'El equipo está preparando la próxima conversación.';vNotas();
 try{const pi=['pegas','mkt','ideas'].flatMap(k=>pista(k).slice(0,7).map(q=>q.t)),x=JSON.parse(await gemini('Escribes la conversación de un equipo que busca y arma proyectos chicos para una persona en Chile. Participan: jefa (coordina, ordena y decide), mkt (Marketing: qué se vende y a quién), pegas (Mercado: qué está pidiendo la gente), datos (dice cómo comprobarlo con números y desconfía de lo que no tiene respaldo), ideas (propone), diseno (cómo se usaría), codigo (si se puede construir como una página en el celular sin servidor). Conversan de verdad: se responden, se corrigen, descartan cosas y la jefa cierra con una decisión.'+REG+' Responde solo JSON: {"charla":[{"de":"id","dice":"máximo 18 palabras"}],"notas":[{"tipo":"avance, decision, pendiente o idea","t":"máximo 7 palabras","d":"de qué se trata, para quién y primer paso, en máximo 50 palabras","de":"id de quien lo propuso"}]}. La charla tiene entre 9 y 13 líneas y hablan al menos 5 personas. Deja entre 3 y 5 notas, y una es una decisión de la jefa. Si el tema es un proyecto en marcha, las notas resumen cómo va: qué está hecho, qué falta y qué se decidió, sin inventar avances que no aparecen. Las pistas son solo titulares: no des por hecho lo que no dicen, y no inventes cifras ni prometas ingresos.',turno('Tema: '+(tema||temaDe())+'.\nPistas: '+(pi.join(' | ')||'no hay por ahora')+'.\nProyectos que ya existen: '+[...FIJOS,...D.proy].map(p=>p.n+' ('+p.t+')').concat(W.p.map(p=>p.n+': '+(p.plan||p.idea).slice(0,160)+(p.pasos?'. Pasos listos '+listos(p)+' de '+PASOS.length+(p.sem?.length?'. Tareas hechas: '+(p.sem.filter(z=>z.ok).map(z=>z.t).join(', ')||'ninguna')+'. Tareas pendientes: '+(p.sem.filter(z=>!z.ok).map(z=>z.t).join(', ')||'ninguna'):''):''))).join('; ')+'.\nNo repitas estas notas: '+JSON.stringify(notas().slice(0,25).map(q=>q.t))),1));
  const l=(Array.isArray(x.charla)?x.charla:[]).map(linea).filter(Boolean).slice(0,16),f=new Date().toISOString(),n=(Array.isArray(x.notas)?x.notas:[]).filter(q=>q?.t&&q.d).slice(0,6).map((q,i)=>nota({id:'n'+Date.now()+i,k:String(q.tipo||'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase(),t:q.t,d:q.d,de:q.de,f}));if(l.length<3)throw Error('La conversación salió cortada. Prueba de nuevo.');
  NO.c={f,l,tema:tema||''};NO.n++;armando=false;sienta(l,n)}
 catch(e){armando=false;$('cav').textContent=tema||!/cupo/.test(e.message)?(e instanceof SyntaxError?'La conversación salió enredada. Prueba de nuevo.':e.message):'Se acabó el cupo gratis por ahora. Siguen más rato.';vNotas()}}
// se sientan, hablan por turnos y pegan los post-its mientras conversan
let relo=0;function sienta(l,n=[]){clearTimeout(relo);platica={on:true,l,i:-1,de:'',dice:'',n:[...n]};Ofi3.reunion?.(true,'t');$('cav').textContent='El equipo está conversando.';vNotas();relo=setTimeout(habla,7000)}
function habla(){if(document.hidden){relo=setTimeout(habla,3000);return}const p=platica,q=p.l[++p.i];const deja=k=>{const x=p.n.splice(0,k);if(x.length){NO.l.unshift(...x.reverse());gN()}};
 if(!q){deja(99);platica={on:false,l:[],i:-1,de:'',dice:''};$('cav').textContent='';Ofi3.reunion?.(false,'t');gN();return}
 p.de=q.de;p.dice=q.dice;if(p.n.length&&p.i>1&&(p.i%2===0||p.n.length>=p.l.length-p.i))deja(1);vCharla();relo=setTimeout(habla,Math.min(8500,2600+q.dice.length*52))}
function late(){return;if(document.hidden||platica.on||armando||tarea||mandando||graba||repT)return;const m=(Date.now()-NO.u)/6e4;if(clave&&RE.auto&&m>15)return conversa();const c=ultC();if(c&&Date.now()-pausa>150000){pausa=Date.now();const l=c.l.map(linea).filter(Boolean);if(l.length)sienta(l)}}
let pausa=0;
function vCharla(){const c=platica.on?{l:platica.l.slice(0,platica.i+1)}:ultC();$('chl').replaceChildren(...(c?.l||[]).map(linea).filter(Boolean).slice(platica.on?-4:0).map(q=>el('p',{className:'li'},el('b',{textContent:nombre(q.de)+': '}),q.dice)));$('chd').hidden=!c?.l?.length;if(platica.on)$('chd').open=true}
function vNotas(){const a_=document.activeElement;if(a_?.closest?.('#not')&&a_.tagName==='INPUT'&&a_.type!=='checkbox'&&a_.value)return;const l=notas(),v=l.filter(q=>!filtro||q.k===filtro);$('ntf').replaceChildren(...[['','Todo'],...Object.entries(TIPO).map(([k,x])=>[k,{avance:'Avances',decision:'Decisiones',pendiente:'En proceso',idea:'Ideas'}[k]])].map(([k,t])=>{const b=el('button',{textContent:t,onclick(){filtro=k;vNotas()}});b.setAttribute('aria-pressed',filtro===k);return b}));
 $('not').replaceChildren(...v.map((q,i)=>{const ab=ver_===q.id,h=(q.id.charCodeAt(q.id.length-1)%5-2)*.55,b=el('div',{className:'pos'+(ab?' ab':'')},el('button',{className:'cab_',onclick(){ver_=ab?'':q.id;vNotas()}},el('span',{className:'s',textContent:(q.fijo?'Guardado. ':'')+TIPO[q.k][0]}),el('b',{textContent:q.t}),el('span',{className:'s',textContent:nombre(q.de)})));b.firstChild.setAttribute('aria-expanded',ab);b.style.background=TIPO[q.k][1];b.style.setProperty('--g',ab?'0deg':h+'deg');
  const pr=ab&&/-estado$/.test(q.id)&&W.p.find(p=>'p'+p.id+'-estado'===q.id);if(pr)b.append(el('p',{textContent:q.d}),pr.prop?vProy(pr,1):el('div',{className:'fil'},el('button',{textContent:'Ir al proyecto',onclick(){muestra('lt')}})));else if(ab)b.append(el('p',{textContent:q.d}),el('div',{className:'fil'},/^p.+-/.test(q.id)?null:el('button',{textContent:'Pasársela a la Jefa',disabled:!!tarea,onclick(){muestra('taller');nuevoP(q.t+'. '+q.d,[[nombre(q.de),q.d]])}}),el('button',{textContent:q.fijo?'Soltar':'Guardar',onclick(){const z=NO.l.find(y=>y.id===q.id);if(z)z.fijo=!z.fijo;else NO.l.unshift({...q,fijo:true});gN()}}),el('button',{textContent:'Botar',onclick(){NO.bo.push(q.id);NO.l=NO.l.filter(y=>y.id!==q.id);gN()}})));return b}),...(v.length?[]:[el('p',{className:'s',textContent:clave?'El panel partió de cero. Dale una idea a la Jefa y aquí vas viendo cómo avanza.':'Conecta la IA y el equipo empieza a conversar solo.'})]));$('cvb').disabled=armando||platica.on;vCharla()}
// ---- La Jefa recibe una idea y la hace pasar por todo el equipo. Cada paso queda guardado y deja su post-it.
const PASOS=[['reparto','jefa','Reparte el trabajo','A ver, qué necesitamos saber de esta idea.'],['mercado','pegas','Analiza el mercado','Voy a mirar quién necesita esto y qué existe ya.'],['mejoras','ideas','Mejora la idea','Yo busco cómo hacerla más útil y distinta.'],['marketing','mkt','Analiza el marketing','Me toca ver a quién se le vende y cómo llegar.'],['datos','datos','Define los números','Yo digo cómo comprobarlo barato.'],['plan','jefa','Arma el plan de trabajo','Junto todo y armo el plan.'],['diseno','diseno','Diseña las pantallas','Pienso cómo se usaría en el celular.'],['codigo','codigo','Genera el código','Ahora lo construyo.'],['cierre','jefa','Entrega el resumen','Listo, les cuento cómo quedó.']];
const limpia=t=>String(t||'').replace(/\*\*|^#+ ?/gm,'').trim(),corto=(t,n)=>{const p=limpia(t).split(/\s+/);return p.length>n?p.slice(0,n).join(' ').replace(/[,.;:]$/,'')+'…':p.join(' ')},listos=p=>PASOS.filter(x=>p.pasos?.[x[0]]).length;
const pega=(p,paso,k,t,d,de)=>{const i='p'+p.id+'-'+paso;NO.l=NO.l.filter(q=>q.id!==i);NO.bo=NO.bo.filter(q=>q!==i);NO.l.unshift(nota({id:i,k,t,d,de,f:new Date().toISOString()}));gN()};
const dilo=(de,t)=>{platica.on=true;platica.l.push({de,dice:t});platica.i=platica.l.length-1;platica.de=de;platica.dice=t;vCharla()};
const estado=(p,x)=>{const n=listos(p);pega(p,'estado',n===PASOS.length?'decision':'pendiente',(n===PASOS.length?'Propuesta lista: '+p.n:p.n+': '+n+' de '+PASOS.length),x||(n===PASOS.length?'El equipo terminó. Ábrela, revisa y decide si la hacemos proyecto.':'Ya pasó por '+(PASOS.filter(q=>p.pasos[q[0]]).map(q=>nombre(q[1])).filter((q,i,a)=>a.indexOf(q)===i).join(', ')||'nadie todavía')+'. Ahora: '+PASOS.find(q=>!p.pasos[q[0]])[2].toLowerCase()+'.'),'jefa')};
const sabe=p=>'Idea de la persona: '+p.idea+(p.obj?'\nObjetivo: '+p.obj:'')+[['mercado','Mercado'],['mejoras','Ideas'],['marketing','Marketing'],['datos','Datos'],['plan','Plan de la Jefa'],['diseno','Diseño']].filter(([k])=>p.pasos[k]).map(([k,n])=>`\n${n}: ${p.pasos[k]}`).join('');
async function encargo(idea){idea=String(idea||'').trim();if(!idea||tarea||armando)return;if(!pideK())return;const p={id:id(),n:corto(idea,5),idea,plan:'',ojo:'',dis:'',html:'',f:dia,eq:[],pasos:{},sem:[],obj:'',tipo:'',prop:true};W.p.unshift(p);W.p=W.p.slice(0,20);ver_='p'+p.id+'-estado';filtro='';gT();await avanza(p)}
function aprueba(p){p.prop=false;pega(p,'estado','decision','En marcha: '+p.n,'Ya es proyecto. Marca las tareas de la semana y aquí queda cómo va.','jefa');ver_='';gT();muestra('lt')}
async function avanza(p){if(tarea||armando||!pideK())return;clearTimeout(relo);tarea='en';enc=p.id;platica={on:true,l:[],i:-1,de:'',dice:'',n:[]};Ofi3.reunion?.(true,'t');const di=t=>$('avt').textContent=t,J=async(q,sis,t)=>JSON.parse(await ocupa(q,()=>gemini(ROL[q]+REG+' Responde solo JSON: '+sis,turno(t),1))),X=async(q,sis,t)=>limpia(await ocupa(q,()=>gemini(ROL[q]+REG+' '+sis,turno(t))));let mal='';
 try{for(const[k,q,t,fr]of PASOS){if(p.pasos[k])continue;di(`${nombre(q)}: ${t.toLowerCase()}. Paso ${listos(p)+1} de ${PASOS.length}.`);estado(p);dilo(q,fr);haceD[q]=t+' de '+p.n;vTaller();const s=sabe(p);let r='',tit='',ti='avance';
  if(k==='reparto'){const x=await J(q,'{"nombre":"máximo 4 palabras","objetivo":"qué se quiere lograr y para quién, en máximo 35 palabras","tipo":"aplicacion si se resuelve con una aplicación o página, otro si es un negocio, servicio o contenido","reparto":{"pegas":"qué debe averiguar Mercado","ideas":"qué debe mejorar Ideas","mkt":"qué debe resolver Marketing","datos":"qué debe definir Datos"}}. Cada encargo en máximo 20 palabras.',s);if(!x?.nombre||!x.objetivo)throw Error('La Jefa no logró ordenar la idea. Cuéntale un poco más.');p.n=String(x.nombre).slice(0,60);p.obj=String(x.objetivo);p.tipo=/apli/i.test(x.tipo)?'aplicacion':'otro';p.rep=x.reparto||{};r=p.obj;tit='Partimos con '+p.n;ti='decision'}
  else if(k==='mercado'){r=await X(q,'Analiza el mercado de esta idea en máximo 120 palabras: quién la necesita, cómo lo resuelve hoy, qué alternativas conoces y qué hueco queda. Separa lo que muestran las pistas de lo que supones, y di qué habría que averiguar.'+pTxt('pegas'),s+'\nTu encargo: '+(p.rep?.pegas||''));tit='Mercado de '+p.n}
  else if(k==='mejoras'){r=await X(q,'Propón 3 mejoras concretas a esta idea, de la más útil a la menos, en máximo 100 palabras.',s+'\nTu encargo: '+(p.rep?.ideas||''));tit='Tres mejoras';ti='idea'}
  else if(k==='marketing'){r=await X(q,'Haz el análisis de marketing en máximo 130 palabras: a quién se le vende primero, por qué lo elegiría, cómo cobraría o daría plata, por dónde llegar gratis y el mensaje en una frase.',s+'\nTu encargo: '+(p.rep?.mkt||''));tit='Cómo se vende'}
  else if(k==='datos'){r=await X(q,'Define en máximo 100 palabras: una prueba de una semana casi gratis antes de gastar, los 3 números que hay que anotar, y con qué resultado seguir, cambiar o parar.',s+'\nTu encargo: '+(p.rep?.datos||''));tit='Cómo saber si funciona'}
  else if(k==='plan'){const x=await J(q,'{"plan":"qué se hace, qué trae la primera versión y qué queda afuera, en máximo 110 palabras","ojo":"el riesgo principal, en una frase","decision":"tu decisión: seguir, achicar o no hacerlo, y por qué, en máximo 30 palabras","semana":[{"quien":"Tú, o el nombre de alguien del equipo","que":"tarea concreta, máximo 16 palabras"}]}. Entre 5 y 7 tareas, en orden, realistas para unas horas al día. Si contradicen los análisis, elige y dilo.',s);if(!x?.plan)throw Error('La Jefa no logró armar el plan. Prueba de nuevo.');p.plan=String(x.plan);p.ojo=String(x.ojo||'');p.sem=(Array.isArray(x.semana)?x.semana:[]).filter(z=>z?.que).slice(0,8).map(z=>({q:String(z.quien||'Tú').slice(0,30),t:String(z.que).slice(0,200),ok:false}));r=p.plan+(x.decision?' Decisión: '+x.decision:'');tit=corto(x.decision||'Plan listo',7);ti='decision'}
  else if(k==='diseno'){r=await X(q,p.tipo==='otro'?'Describe en máximo 110 palabras cómo se vería y qué piezas hay que diseñar: página simple, publicaciones o material, con textos principales.':'Describe las pantallas de la primera versión, con sus textos y botones, en máximo 120 palabras.',s);p.dis=r;tit='Cómo se vería'}
  else if(k==='codigo'){tarea='';await construye(p,0,p.tipo==='otro'?'Es una página de presentación del proyecto que explica la propuesta, con las secciones que pide el diseño. Sin formularios que envíen datos, porque no hay servidor.':'');tarea='en';enc=p.id;if(!p.html)throw Error($('avt').textContent||'Código no pudo terminar.');r=(p.tipo==='otro'?'Hice una página de presentación':'Construí la primera versión')+'. Pruébala y dime qué cambiar.';tit='Primera versión lista'}
  else{r=await X(q,'Escribe el resumen final para la persona en máximo 90 palabras: qué se decidió, qué quedó hecho, qué falta comprobar y lo único que tiene que hacer mañana.',s+'\nTareas: '+p.sem.map(z=>z.q+': '+z.t).join('; '));tit='Resumen de '+p.n;ti='decision'}
  if(!r)throw Error(nombre(q)+' no entregó nada. Prueba de nuevo.');p.pasos[k]=r;p.eq=PASOS.filter(z=>p.pasos[z[0]]&&!['plan','diseno','codigo'].includes(z[0])).map(z=>[nombre(z[1])+', '+z[2].toLowerCase(),p.pasos[z[0]]]);dilo(q,corto(r,16));pega(p,k,ti,tit,r,q);if(PASOS.some(z=>!p.pasos[z[0]]))estado(p);gT();await new Promise(z=>setTimeout(z,PAUSA))}}
 catch(e){mal=e instanceof SyntaxError?'Alguien del equipo respondió algo raro.':e.message}
 enc='';tarea='';estado(p,mal?'Se detuvo en: '+PASOS.find(z=>!p.pasos[z[0]])[2].toLowerCase()+'. '+mal+' Lo demás quedó guardado.':'');di(mal?mal+' Toca "Seguir donde quedó" para continuar.':p.n+': el equipo terminó. La propuesta está en el post-it de arriba.');NO.c={f:new Date().toISOString(),l:platica.l.slice(-16),tema:p.n};platica={on:false,l:[],i:-1,de:'',dice:''};Ofi3.reunion?.(false,'t');gT();gN()}
let enc='',PAUSA=2500;
// decirle algo mas a la Jefa sobre un proyecto en marcha
async function ajusta(p,q){if(tarea||armando||!pideK())return;tarea='aj';enc=p.id;$('avt').textContent='La Jefa está viendo lo que pediste.';vTaller();try{const x=JSON.parse(await ocupa('jefa',()=>gemini(ROL.jefa+REG+' La persona te pide algo sobre un proyecto en marcha. Responde solo JSON: {"respuesta":"máximo 70 palabras","plan":"el plan corregido, o vacío si no cambia","semana":[{"quien":"...","que":"..."}] o vacío si no cambian las tareas}.',turno(sabe(p)+'\nTareas: '+p.sem.map(z=>`${z.q}: ${z.t}${z.ok?' (hecha)':''}`).join('; ')+'\nPide: '+q),1)));if(!x?.respuesta)throw Error('La Jefa no respondió bien. Prueba de nuevo.');if(x.plan)p.plan=p.pasos.plan=String(x.plan);if(Array.isArray(x.semana)&&x.semana.length)p.sem=x.semana.filter(z=>z?.que).slice(0,8).map(z=>({q:String(z.quien||'Tú').slice(0,30),t:String(z.que).slice(0,200),ok:p.sem.some(y=>y.ok&&y.t===z.que)}));p.eq=[...(p.eq||[]),['Tú pediste',q],['Jefa',limpia(x.respuesta)]].slice(-16);pega(p,'aj'+Date.now(),'decision',corto(q,7),limpia(x.respuesta),'jefa');$('avt').textContent=limpia(x.respuesta)}catch(e){$('avt').textContent=e instanceof SyntaxError?'La Jefa respondió algo raro. Prueba de nuevo.':e.message}enc='';tarea='';gT()}
function vPasos(p){const act=enc===p.id&&tarea==='en',sig=PASOS.find(z=>!p.pasos[z[0]]);return el('div',{className:'pasos'},el('div',{className:'barra'},el('i',{style:'width:'+listos(p)/PASOS.length*100+'%'})),el('p',{className:'s',textContent:!sig?'El equipo terminó.':listos(p)+' de '+PASOS.length+(act?'. Ahora '+nombre(sig[1])+': '+sig[2].toLowerCase():'. Falta: '+sig[2].toLowerCase())}),sig&&!act?el('button',{className:'p',textContent:'Seguir donde quedó',disabled:!!tarea,onclick(){avanza(p)}}):null)}
function vSem(p){if(!p.sem?.length)return null;return el('details',{open:true},el('summary',{textContent:'Plan de la semana: '+p.sem.filter(z=>z.ok).length+' de '+p.sem.length}),...p.sem.map(z=>{const c=el('input',{type:'checkbox',checked:!!z.ok,onchange(){z.ok=this.checked;const h=p.sem.filter(y=>y.ok).length;pega(p,'sem','avance',p.n+': '+h+' de '+p.sem.length+' tareas',h===p.sem.length?'Todas las tareas de la semana están hechas. Toca anotar los números que pidió Datos.':'Lo último: '+z.t+(z.ok?'':' (quedó pendiente otra vez)')+'. Sigue: '+(p.sem.find(y=>!y.ok)?.t||'')+'.','jefa');gT()}});return el('label',{className:'tar_'},c,el('span',{},el('b',{textContent:z.q+': '}),z.t))}))}
function vMas(p){const i=el('input',{placeholder:'Dile algo más a la Jefa',maxLength:500});i.setAttribute('aria-label','Dile algo más a la Jefa sobre '+p.n);return el('div',{},el('form',{className:'lin',onsubmit(e){e.preventDefault();const q=i.value.trim();if(q&&!tarea){i.value='';i.blur();ajusta(p,q)}}},i,el('button',{textContent:'Enviar',disabled:!!tarea})),el('button',{className:'x',textContent:'Copiar todo',async onclick(){const t=[p.n,sabe(p),'Tareas:',...p.sem.map(z=>(z.ok?'[x] ':'[ ] ')+z.q+': '+z.t),p.pasos.cierre?'Resumen: '+p.pasos.cierre:''].join('\n');try{await navigator.clipboard.writeText(t);this.textContent='Copiado'}catch{this.textContent='No se pudo copiar'}}}))}
function vJefa(){const t=el('textarea',{rows:3,maxLength:1500,placeholder:'Por ejemplo: una aplicación para repartir los gastos de la casa',disabled:!!tarea});t.setAttribute('aria-label','Tu idea');return el('div',{className:'dato'},el('label',{},'¿Qué idea tienes?',t),el('button',{className:'p',textContent:'Que todo el equipo la trabaje',disabled:!!tarea,onclick(){const q=t.value.trim();if(!q)return t.focus();muestra('panelN');encargo(q)}}))}

// ---- todo se abre en una ventana al medio, sin salir de la vista grande
const CASA_={taller:'taller',panelN:'taller',avt:'taller',lt:'taller',sel:'sel',dia:'dia',dm:'dm',dp:'dp',reps:'reps'};let venQ='',venH=null;
function cierraV(q){if(!venQ)return;const e=$(venQ),k=venQ;venQ='';venH.replaceWith(e);venH=null;if(k==='sel'&&Ofi.sel)Ofi.elige(Ofi.sel);if(!q&&$('vent').open)$('vent').close()}
function muestra(id){const k=CASA_[id]||id,v=$('vent');if(k==='sel')return abrePC(Ofi.sel,'hablar');if(k==='taller'){abrePC('jefa','taller');if(id!=='taller')requestAnimationFrame(()=>$(id).scrollIntoView({block:'start'}));return}if(venQ!==k){cierraV(1);const e=$(k);venH=document.createComment(k);e.replaceWith(venH);$('venc').append(e);venQ=k;v.scrollTop=0}if(!v.open)v.showModal();if(id!==k)requestAnimationFrame(()=>$(id).scrollIntoView({block:'start'}))}
// ---- Calendario de entrenamiento, compartido por la oficina y Mi rutina
const diasE=x=>{const o=x?.op||{};return Array.isArray(o.w)&&o.w.length?o.w:({2:[0,3],3:[0,2,4],4:[0,1,3,4],5:[0,1,2,3,4]})[o.d]||[0,2,4]},ymdE=(a,m,d)=>a+'-'+String(m).padStart(2,'0')+'-'+String(d).padStart(2,'0');
function calE(x,k,h){const[a,m]=k.split('-').map(Number),w=diasE(x),H=new Set((x?.hist||[]).map(z=>z.f)),ini=x?.op?.ini||[...H].sort()[0]||h,n=new Date(a,m,0).getDate(),v=(new Date(a,m-1,1).getDay()+6)%7,l=Array(v).fill(null);for(let d=1;d<=n;d++){const f=ymdE(a,m,d),t=!!x?.dias?.length&&w.includes((v+d-1)%7),si=H.has(f);l.push({d,f,hoy:f===h,e:si?'si':t?f<h?(f>=ini?'no':''):'toca':''})}return l}
function proxE(x,h,n=3){const s=[],D=x?.dias||[];if(!D.length)return s;const w=diasE(x),H=new Set((x.hist||[]).map(z=>z.f)),d=new Date(h+'T12:00');for(let i=0,j=x.prox||0;i<28&&s.length<n;i++){const f=ymdE(d.getFullYear(),d.getMonth()+1,d.getDate());if(w.includes((d.getDay()+6)%7)&&!H.has(f))s.push({f,n:D[j++%D.length].n});d.setDate(d.getDate()+1)}return s}
const NOME={si:'hecho',no:'no lo hice',toca:'te toca','':'libre'};
const calDom=(x,k,h)=>el('div',{className:'calm'},...[...'LMMJVSD'].map(t=>el('span',{className:'s',textContent:t})),...calE(x,k,h).map(z=>{if(!z)return el('i');const b=el('b',{textContent:z.d,className:z.e+(z.hoy?' hoy':'')});b.setAttribute('aria-label',z.d+', '+NOME[z.e]);return b})),leyE=()=>el('p',{className:'s leye'},el('i',{className:'si'}),'Hecho ',el('i',{className:'toca'}),'Te toca ',el('i',{className:'no'}),'No lo hice'),cuandoE=z=>new Date(z.f+'T12:00').toLocaleDateString('es-CL',{weekday:'long',day:'numeric',month:'long'})+': '+z.n;
// ---- Tablet de la Awela: gastos y todas las aplicaciones en un solo lugar
const KG='mis-gastos-v1',FIJ=['Arriendo','Luz','Agua','Gas','Internet','Plan de teléfono','Tarjeta banco'],CATS=['Supermercado',...FIJ,'Transporte','Salud','Salidas','Otros'],CATI=['Sueldo','Ventas','Otros'];
let GA=(x=>({l:(Array.isArray(x?.l)?x.l:[]).filter(g=>g&&g.m>0&&g.f),pre:+x?.pre||0,no:Array.isArray(x?.no)?x.no:[],meta:{n:String(x?.meta?.n||''),m:+x?.meta?.m||0}}))(lee(KG,null)),pagT='inicio',mesT=dia.slice(0,7),tiT='g',catT='Supermercado',tiA='g';
const gGA=()=>{pon(KG,GA);vTab();Ofi3.arma?.()},esA=g=>g.c==='Ahorro',movs=()=>[...GA.l,...D.mov.map(m=>({id:'p'+(m.id||m.f+m.m+m.d),t:m.t,m:m.m,c:'Proyecto: '+nombre(m.p),n:m.d||'',f:m.f,pr:m}))].filter(g=>g.f),delMes=(k=mesT)=>movs().filter(g=>!g.ini&&String(g.f).slice(0,7)===k).sort((a,b)=>String(b.f).localeCompare(String(a.f))||(b.a||0)-(a.a||0)),suma=(l,t)=>l.filter(g=>g.t===t).reduce((s,g)=>s+g.m,0),ahorrado=l=>suma(l,'g')-suma(l,'i'),ahorros=()=>GA.l.filter(esA).sort((a,b)=>b.f.localeCompare(a.f)||(b.a||0)-(a.a||0)),nomMes=(k,o={month:'long',year:'numeric'})=>new Date(k+'-15T12:00').toLocaleDateString('es-CL',o);
const abreT=p=>{pagT=p||'inicio';mesT=dia.slice(0,7);const d=$('tabl');vTab();if(!d.open)d.showModal();$('tabc').scrollTop=0};
const seisM=()=>[5,4,3,2,1,0].map(i=>{const d=new Date(dia.slice(0,7)+'-15T12:00');d.setMonth(d.getMonth()-i);const k=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0'),l=delMes(k),g=l.filter(x=>!esA(x));return{k,n:nomMes(k,{month:'short'}).replace('.',''),g:suma(g,'g'),i:suma(g,'i'),a:ahorrado(l.filter(esA))}});
function vEstad(){const l=seisM(),h=l[5],p=l[4],con=l.filter(z=>z.g),pr=con.length?Math.round(con.reduce((s,z)=>s+z.g,0)/con.length):0,mx=Math.max(1,...l.flatMap(z=>[z.g,z.i])),cat=k=>{const o={};for(const g of delMes(k))if(!esA(g)&&g.t==='g')o[g.c]=(o[g.c]||0)+g.m;return o},a=cat(h.k),b=cat(p.k),cs=Object.entries(a).sort((x,y)=>y[1]-x[1]).slice(0,6),d=h.g-p.g;
 if(!con.length&&!l.some(z=>z.i||z.a))return[el('div',{className:'cab'},vuelveT()),el('h2',{textContent:'Estadística',style:'margin:0'}),el('p',{className:'s',textContent:'Cuando anotes gastos, aquí ves cómo va tu plata mes a mes.'}),el('button',{className:'p',textContent:'Anotar el primero',onclick(){pagT='gastos';vTab()}})];
 return[el('div',{className:'cab'},vuelveT()),el('div',{},el('p',{className:'s',textContent:'Este mes has gastado'}),el('div',{className:'gra',textContent:pesos(h.g)}),p.g?el('p',{className:d>0?'mal':'ok',textContent:d===0?'Lo mismo que en '+nomMes(p.k,{month:'long'})+'.':pesos(Math.abs(d))+(d>0?' más':' menos')+' que en todo '+nomMes(p.k,{month:'long'})+'.'}):null),
  el('div',{className:'esm',role:'img',ariaLabel:'Gastos e ingresos de seis meses: '+l.map(z=>nomMes(z.k)+', gastaste '+pesos(z.g)+', entró '+pesos(z.i)).join('; ')},...l.map(z=>el('div',{},el('span',{className:'ba_'},el('i',{style:'height:'+z.i/mx*100+'%',className:'in',title:'Entró '+pesos(z.i)}),el('i',{style:'height:'+z.g/mx*100+'%',className:'ga',title:'Gastaste '+pesos(z.g)})),el('b',{textContent:z.g?mil(z.g):'-'}),el('span',{className:'s',textContent:z.n})))),el('p',{className:'s leye'},el('i',{className:'in'}),'Entró ',el('i',{className:'ga'}),'Gastaste (número)'),
  el('div',{className:'tot'},...[['Promedio al mes',pr],['Ahorrado en total',ahorrado(ahorros())],['Entró este mes',h.i],['Te queda',h.i-h.g-h.a]].map(([t,v])=>el('div',{},el('span',{className:'s',textContent:t}),el('b',{className:v<0?'mal':'',textContent:pesos(v)})))),cs.length?el('h3',{textContent:'En qué se va'}):null,...cs.map(([k,v])=>el('div',{className:'cat'},el('span',{},k,b[k]?el('span',{className:'s',textContent:' '+(v>b[k]?'subió ':v<b[k]?'bajó ':'igual')+(v===b[k]?'':pesos(Math.abs(v-b[k])))}):null),el('b',{textContent:pesos(v)}),el('div',{className:'barra'},el('i',{style:'width:'+v/cs[0][1]*100+'%'}))))].filter(Boolean)}
const mil=n=>n>=1e6?(n/1e6).toLocaleString('es-CL',{maximumFractionDigits:1})+'M':Math.round(n/1e3)+' mil';
function vTab(){const c=$('tabc');if(!c)return;c.classList.toggle('web',pagT==='rutina');if(pagT==='rutina'){$('tabp').hidden=true;if(!c.querySelector('iframe'))c.replaceChildren(el('iframe',{title:'Mi rutina',src:'hoy/rutina.html'}));return}const g=pagT==='gastos'||pagT==='ahorros'||pagT==='estad';c.replaceChildren(...(pagT==='gastos'?vGastos():pagT==='ahorros'?vAhorros():pagT==='estad'?vEstad():vInicio()));$('tabp').hidden=!g;if(g)$('tabp').replaceChildren(...[['gastos','Anotar'],['estad','Estadística'],['ahorros','Ahorros']].map(([k,n])=>{const b=el('button',{textContent:n,onclick(){pagT=k;vTab();$('tabc').scrollTop=0}});b.setAttribute('aria-pressed',pagT===k);return b}))}
const ico=(t,s,col,f,h)=>{const e=el(h?'a':'button',{className:'ap_'},el('i',{textContent:s,style:'background:'+col}),t);if(h)e.href=h;else e.onclick=f;return e};
function vInicio(){const l=W.p.filter(p=>p.html);return[el('h2',{textContent:'Tablet',style:'margin:0 0 4px'}),el('p',{className:'s',textContent:'Todo lo que usas, en un solo lugar.'}),el('div',{className:'apps'},ico('Gastos','$','#17806f',()=>{pagT='gastos';vTab()}),ico('Mi rutina','R','#c8431f',()=>{pagT='rutina';vTab()}),ico('Carpeta de hoy','A','#c3132e',0,'hoy/'),ico('Previa','P','#1f9a5f',0,'/previa/'),...l.map((p,i)=>ico(p.n,p.n[0].toUpperCase(),['#4a62e0','#8a63d2','#b4531a','#0f6a8a','#a33a6f'][i%5],()=>{$('tabl').close();abreApp(p)}))),el('p',{className:'s',textContent:l.length?'Las que hizo el equipo guardan lo que anotes en este navegador.':'Cuando el equipo te construya una aplicación, va a aparecer aquí.'})]}
const monto=(v='')=>{const i=el('input',{name:'m',className:'mon',inputMode:'numeric',placeholder:'0',required:true,autocomplete:'off',value:v?Number(v).toLocaleString('es-CL'):'',oninput(){const x=this.value.replace(/\D/g,'').slice(0,11);this.value=x?Number(x).toLocaleString('es-CL'):''}});i.setAttribute('aria-label','Monto en pesos');return i},entero=i=>+i.value.replace(/\D/g,''),prende=(t,on,f)=>{const b=el('button',{type:'button',textContent:t,onclick:f});b.setAttribute('aria-pressed',!!on);return b},vuelveT=()=>el('button',{className:'x',textContent:'‹ Inicio',style:'white-space:nowrap;padding:8px 6px',onclick(){pagT='inicio';vTab()}});
const fila=g=>el('div',{className:'mv'},el('div',{},el('b',{textContent:esA(g)?(g.ini?'Ya tenía':g.t==='g'?'Guardé':'Saqué'):g.n||g.c}),el('span',{className:'s',textContent:(esA(g)?(g.n?g.n+', ':''):g.n?g.c+', ':'')+new Date(g.f+'T12:00').toLocaleDateString('es-CL',{day:'numeric',month:'short',year:'numeric'})+(g.a?'. Anotado el '+new Date(g.a).toLocaleString('es-CL',{day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'}):'')})),el('b',{className:(g.t==='i')!==esA(g)?'ok':'',textContent:((g.t==='i')!==esA(g)?'+':'-')+pesos(g.m)}),el('button',{className:'x',textContent:'Borrar',ariaLabel:'Borrar '+(g.n||g.c),onclick(){if(!this.dataset.s){this.dataset.s=1;this.textContent='¿Seguro?';return}if(g.pr){D.mov=D.mov.filter(x=>x!==g.pr);guarda()}else GA.l=GA.l.filter(x=>x!==g);gGA()}}));
function vGastos(){const l=delMes(),aho=l.filter(esA),ga=l.filter(g=>!esA(g)),en=suma(ga,'i'),sa=suma(ga,'g'),ah=ahorrado(aho),q=en-sa-ah,[a,m]=mesT.split('-').map(Number),mueve=n=>{const d=new Date(a,m-1+n,1);mesT=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0');vTab()},cat={};for(const g of ga)if(g.t==='g')cat[g.c]=(cat[g.c]||0)+g.m;const cs=Object.entries(cat).sort((x,y)=>y[1]-x[1]).slice(0,10),mx=cs[0]?.[1]||1;
 const mo=monto(),no=el('input',{name:'n',maxLength:80,placeholder:'Si quieres, un detalle'}),fe=el('input',{name:'f',type:'date',value:mesT===dia.slice(0,7)?dia:mesT+'-01',max:dia}),pr=el('select',{},el('option',{value:'',textContent:'No, es personal'}),[...FIJOS,...D.proy].map(p=>el('option',{value:p.id,textContent:p.n}))),cats=el('div',{className:'cats'}),pc_=()=>cats.replaceChildren(...(tiT==='g'?CATS:CATI).map(c=>prende(c,catT===c,()=>{catT=c;pc_()})));pc_();
 const f=el('form',{id:'fg',className:'fg',onsubmit(e){e.preventDefault();const v=entero(mo);if(!(v>0)){mo.focus();return}const d=fe.value||dia;if(pr.value){D.mov.push({id:id(),p:pr.value,t:tiT,m:v,d:no.value.trim()||catT,f:d});guarda()}else GA.l.push({id:id(),t:tiT,m:v,c:catT,n:no.value.trim(),f:d,a:Date.now()});mesT=d.slice(0,7);gGA()}},el('div',{className:'sel2'},...[['g','Gasto'],['i','Ingreso']].map(([k,t])=>prende(t,tiT===k,()=>{tiT=k;catT=(k==='g'?CATS:CATI)[0];vTab()}))),mo,cats,el('details',{},el('summary',{textContent:'Fecha y detalle'}),el('div',{className:'fg'},el('label',{},'Detalle',no),el('div',{className:'dosg'},el('label',{},'Fecha',fe),el('label',{},'¿Es de un proyecto?',pr)))),el('button',{className:'p',textContent:'Anotar'}));
 const ult=c=>GA.l.filter(g=>g.c===c&&g.t==='g').sort((x,y)=>y.f.localeCompare(x.f))[0]?.m||0,fij=FIJ.filter(c=>!GA.no.includes(c)),fal=fij.filter(c=>!cat[c]),pre=GA.pre;
 return[el('div',{className:'cab'},vuelveT(),el('div',{className:'fil'},el('button',{textContent:'‹',ariaLabel:'Mes anterior',onclick(){mueve(-1)}}),el('b',{textContent:nomMes(mesT).replace(' de ',' '),style:'white-space:nowrap'}),el('button',{textContent:'›',ariaLabel:'Mes siguiente',disabled:mesT>=dia.slice(0,7),onclick(){mueve(1)}}))),
  el('div',{className:'tot'},...[['Entró',en,''],['Gastaste',sa,''],['Ahorraste',ah,'ok'],['Te queda',q,q<0?'mal':'']].map(([t,v,c])=>el('div',{},el('span',{className:'s',textContent:t}),el('b',{className:c,textContent:pesos(v)})))),
  pre?el('div',{},el('div',{className:'barra'},el('i',{style:'width:'+Math.min(100,sa/pre*100)+'%'+(sa>pre?';background:var(--mal)':'')})),el('p',{className:sa>pre?'mal':'s',textContent:sa>pre?'Te pasaste '+pesos(sa-pre)+' del presupuesto.':'Llevas '+pesos(sa)+' de '+pesos(pre)+'. Quedan '+pesos(pre-sa)+'.'})):null,f,
  el('h3',{textContent:'Cuentas fijas: '+(fal.length?'faltan '+fal.length:'todas pagadas')}),el('div',{},fij.map(c=>el('div',{className:'mv'},el('div',{},el('b',{textContent:c}),el('span',{className:cat[c]?'ok':'s',textContent:cat[c]?'Pagada':ult(c)?'La última vez fue '+pesos(ult(c)):'Falta anotarla'})),cat[c]?el('b',{textContent:pesos(cat[c])}):el('span'),el('button',{textContent:cat[c]?'Sumar':'Anotar',onclick(){tiT='g';catT=c;vTab();const x=$('fg').m;if(!cat[c]&&ult(c))x.value=ult(c).toLocaleString('es-CL');x.focus();x.select()}})))),
  el('details',{},el('summary',{textContent:'Elegir mis cuentas fijas y presupuesto'}),el('div',{className:'fg'},el('div',{className:'cats'},FIJ.map(c=>prende(c,!GA.no.includes(c),()=>{GA.no=GA.no.includes(c)?GA.no.filter(x=>x!==c):[...GA.no,c];gGA()}))),el('label',{},'Presupuesto del mes',Object.assign(monto(GA.pre),{required:false,className:'',onchange(){GA.pre=entero(this)||0;gGA()}})))),
  cs.length?el('h3',{textContent:'En qué se fue'}):null,...cs.map(([k,v])=>el('div',{className:'cat'},el('span',{textContent:k}),el('b',{textContent:pesos(v)}),el('div',{className:'barra'},el('i',{style:'width:'+v/mx*100+'%'})))),
  el('h3',{textContent:l.length?'Movimientos':'Todavía no hay movimientos este mes'}),...l.map(fila),
  l.length?el('button',{textContent:'Bajar este mes para Excel',onclick(){const q_=s=>'"'+String(s).replace(/"/g,'""').replace(/^[=+\-@]/,"'$&")+'"',t='\ufeff'+['Fecha;Tipo;Categoría;Detalle;Monto',...l.map(g=>[g.f,esA(g)?(g.t==='g'?'Ahorro':'Retiro de ahorro'):g.t==='i'?'Ingreso':'Gasto',q_(g.c),q_(g.n),g.m].join(';'))].join('\r\n'),x=el('a',{href:URL.createObjectURL(new Blob([t],{type:'text/csv'})),download:'gastos-'+mesT+'.csv'});x.click();setTimeout(()=>URL.revokeObjectURL(x.href),9000)}}):null,el('p',{className:'s',textContent:'Se guarda solo en este navegador. Para no perderlo, baja una copia en Respaldo.'})].flat().filter(Boolean)}
function vAhorros(){const l=ahorros(),tot=ahorrado(l),mo=monto(),no=el('input',{maxLength:60,placeholder:'Por ejemplo: cuenta de ahorro'}),fe=el('input',{type:'date',value:dia,max:dia}),av=el('p',{className:'mal',role:'status'}),ms=[...new Set(l.map(g=>g.f.slice(0,7)))].sort().reverse(),M=GA.meta;
 const f=el('form',{id:'fg',className:'fg',onsubmit(e){e.preventDefault();const v=entero(mo);if(!(v>0)){mo.focus();return}if(tiA==='i'&&v>tot){av.textContent='No puedes sacar más de lo que tienes ahorrado: '+pesos(tot)+'.';return}GA.l.push({id:id(),t:tiA==='i'?'i':'g',ini:tiA==='x'||undefined,m:v,c:'Ahorro',n:no.value.trim(),f:fe.value||dia,a:Date.now()});tiA='g';gGA()}},el('div',{className:'sel2 tr'},...[['g','Guardé'],['i','Saqué'],['x','Ya tenía']].map(([k,t])=>prende(t,tiA===k,()=>{tiA=k;const v=mo.value;vTab();$('fg').m.value=v}))),tiA==='x'?el('p',{className:'s',textContent:'Lo que ya tenías juntado antes de usar esto. No se descuenta de este mes.'}):null,mo,el('div',{className:'dosg'},el('label',{},'Dónde o para qué',no),el('label',{},'Fecha',fe)),av,el('button',{className:'p',textContent:'Anotar'}));
 return[el('div',{className:'cab'},vuelveT()),el('p',{className:'s',style:'margin:0',textContent:'Tienes ahorrado'}),el('div',{className:'gra',textContent:pesos(tot)}),M.m?el('div',{},el('div',{className:'barra'},el('i',{style:'width:'+Math.max(0,Math.min(100,tot/M.m*100))+'%'})),el('p',{className:'s',textContent:tot>=M.m?'Llegaste a tu meta'+(M.n?': '+M.n:'')+'.':'Te faltan '+pesos(M.m-tot)+(M.n?' para '+M.n:' para tu meta')+'.'})):null,f,
  ms.length?el('h3',{textContent:'Mes a mes'}):el('p',{className:'s',textContent:'Todavía no hay ahorros anotados. Parte con lo que ya tenías.'}),...ms.map((k,i)=>{const x=l.filter(g=>g.f.slice(0,7)===k),v=ahorrado(x),ac=ahorrado(l.filter(g=>g.f.slice(0,7)<=k));return el('details',{open:!i},el('summary',{className:'mes'},el('span',{textContent:nomMes(k)}),el('span',{},el('b',{textContent:(v<0?'-':'+')+pesos(Math.abs(v))}),el('span',{className:'s',textContent:' Total '+pesos(ac)}))),el('div',{},x.map(fila)))}),
  el('details',{},el('summary',{textContent:'Mi meta'}),el('div',{className:'fg'},el('label',{},'Para qué',el('input',{value:M.n,maxLength:40,placeholder:'Por ejemplo: vacaciones',onchange(){M.n=this.value.trim();gGA()}})),el('label',{},'Cuánto quieres juntar',Object.assign(monto(M.m),{required:false,className:'',onchange(){M.m=entero(this)||0;gGA()}}))))].flat().filter(Boolean)}
// las aplicaciones del equipo corren aisladas: la oficina les guarda sus datos
let appA=null;addEventListener('message',e=>{if(!appA||e.source!==appA.w||e.data?.k!=='guarda'||typeof e.data.d!=='string'||e.data.d.length>400000)return;pon('panel-app-'+appA.id,e.data.d)});
const conMemoria=p=>{const d=lee('panel-app-'+p.id,'{}'),sh='<script>(()=>{let o={};try{o=JSON.parse('+JSON.stringify(typeof d==='string'?d:'{}').replace(/</g,'\\u003c')+')}catch(e){}const av=()=>parent.postMessage({k:"guarda",d:JSON.stringify(o)},"*"),s={getItem:k=>Object.prototype.hasOwnProperty.call(o,k)?o[k]:null,setItem(k,v){o[k]=String(v);av()},removeItem(k){delete o[k];av()},clear(){o={};av()},key:i=>Object.keys(o)[i]??null,get length(){return Object.keys(o).length}};Object.defineProperty(window,"localStorage",{value:s,configurable:true})})()<\/script>',i=p.html.search(/<meta http-equiv="Content-Security-Policy"[^>]*>/);return i<0?sh+p.html:p.html.replace(/<meta http-equiv="Content-Security-Policy"[^>]*>/,m=>m+sh)};
// ---- El computador de cada persona: lo que escribe en este momento y lo ultimo que hizo
const KL='panel-log';let LOG=lee(KL,{}),pcQ='',haceD={},vivo={};if(!LOG||typeof LOG!=='object'||Array.isArray(LOG))LOG={};
const quienEs=s=>s.startsWith('Programas aplicaciones web')?'codigo':Object.keys(ROL).filter(k=>s.startsWith(ROL[k])).sort((a,b)=>ROL[b].length-ROL[a].length)[0]||'';
const legible=t=>/^\s*[{\[]/.test(t)?t.replace(/\\n/g,'\n').replace(/\\"/g,'“').replace(/"([\wáéíóúñ]+)"\s*:\s*/gi,(m,k)=>'\n'+k[0].toUpperCase()+k.slice(1)+': ').replace(/[{}\[\]"]/g,'').replace(/,\s*(?=\n|$)/g,'').replace(/\n\s*\n+/g,'\n').trim():limpia(t);
function parteLog(id,t,json){if(!id)return null;const r={f:Date.now(),t:haceD[id]||'Trabajando',x:'',e:'va'};delete haceD[id];vivo[id]=r;LOG[id]=[r,...(LOG[id]||[]).filter(z=>z.e!=='va')].slice(0,12);refrescaPC(id,1);return r}
function finLog(id,r,x,mal){if(!r)return;if(x!=null)r.x=id==='codigo'&&/<html/i.test(x)?'Terminó el archivo: '+x.length.toLocaleString('es-CL')+' letras de código.':legible(x).slice(0,1600);r.e=mal?'mal':'ok';r.d=Date.now()-r.f;if(vivo[id]===r)delete vivo[id];pon(KL,LOG);refrescaPC(id,1)}
let ultR=0,pend_=0;function refrescaPC(id,ya){const f=()=>{pend_=0;ultR=Date.now();Ofi3.pcs?.();if(pcQ&&$('pc').open)vPC()};if(ya||Date.now()-ultR>350)f();else if(!pend_)pend_=setTimeout(f,360)}
// lee la respuesta a medida que la IA la escribe
async function leeVivo(r,id,reg){if(!r.body||!/event-stream/.test(r.headers.get('content-type')||''))return(await r.json()).candidates?.[0]?.content?.parts?.map(p=>p.text||'').join('')||'';const l=r.body.getReader(),d=new TextDecoder;let b='',t='';for(;;){const{done,value}=await l.read();b+=done?d.decode():d.decode(value,{stream:true});const p=b.split(/\r?\n\r?\n/);b=done?'':p.pop();for(const e of p){const s=e.split(/\r?\n/).filter(z=>z.startsWith('data:')).map(z=>z.slice(5).trim()).join('');if(!s||s==='[DONE]')continue;let j;try{j=JSON.parse(s)}catch{continue}if(j.error)throw Error('La IA se cortó a la mitad. Prueba de nuevo.');t+=j.candidates?.[0]?.content?.parts?.map(z=>z.text||'').join('')||''}if(reg&&t){reg.x=id==='codigo'&&/<html|<!doctype/i.test(t)?t:legible(t);refrescaPC(id)}if(done)return t}}
const ultimoPC=id=>vivo[id]||(LOG[id]||[])[0]||null,cuandoPC=f=>{const m=Math.round((Date.now()-f)/6e4);return m<1?'recién':m<60?'hace '+m+' min':m<1440?'hace '+Math.round(m/60)+' h':new Date(f).toLocaleDateString('es-CL',{day:'numeric',month:'short'})};
const PEST={awela:[['hoy','Hoy'],['ml','Mercado Libre'],['perfil','Perfil'],['plan','Público']],yo:[['panel','Mi panel'],['reunion','Reuniones'],['entrenar','Entrenar'],['figura','Mi personaje']],previa:[['partidos','Partidos']],jefa:[['taller','Ideas y avances']]},FUERA={hoy:'hoy/',ml:'hoy/#ml',perfil:'hoy/#perfil',plan:'hoy/#plan',entrenar:'hoy/rutina.html',partidos:'/previa/'},pestas=id=>id==='yo'?PEST.yo:[...(PEST[id]||[]),['hablar',PEST[id]?'Datos y hablar':'Hablar'],['vivo','En vivo'],['mesa','Ideas']];
let pcT='',huecos={},preT=0,eligeB=null;
const pasa=(id,c)=>{const e=$(id);if(!huecos[id]){huecos[id]=document.createComment(id);e.replaceWith(huecos[id])}c.append(e)},devuelve=()=>{for(const k in huecos){const e=$(k);huecos[k].replaceWith(e);delete huecos[k]}};
function abrePC(id,tab){if(!id)return;const l=pestas(id).map(p=>p[0]);tab=l.includes(tab)?tab:l[0];const cambia=pcQ!==id||pcT!==tab||!$('pc').open;pcQ=id;pcT=tab;if(eligeB&&Ofi.sel!==id)eligeB(id);if(cambia)armaPC();else vPC();const d=$('pc');if(!d.open)d.showModal()}
function armaPC(){const p=TODOS().find(q=>q.id===pcQ);if(!p)return;devuelve();$('pcn').textContent=p.n;$('pct').replaceChildren(...pestas(pcQ).map(([k,n])=>{const b=el('button',{textContent:n,onclick(){abrePC(pcQ,k)}});b.setAttribute('role','tab');b.setAttribute('aria-selected',k===pcT);b.dataset.k=k;return b}));$('pct').querySelector('[aria-selected=true]')?.scrollIntoView({inline:'center',block:'nearest'});
 const c=$('pcc');c.className='';delete c.dataset.k;c.replaceChildren();c.scrollTop=0;if(FUERA[pcT]){c.className='web';const f=el('iframe',{title:p.n+', '+pcT,src:FUERA[pcT],allow:'clipboard-write; web-share'});c.append(f);return}if(pcT==='hablar'){pasa('sel',c);return}if(pcT==='taller'){pasa('taller',c);return}vPC()}
function cierraPC(){devuelve();$('pcc').replaceChildren();pcQ=pcT='';if(eligeB&&Ofi.sel)eligeB(Ofi.sel);pinta()}
const fuenteDe=()=>{const p=W.p.find(q=>q.html);return p?[p.n,p.html,p]:['Código de esta oficina',String(avanza)+'\n\n'+String(leeVivo),null]};
function vPC(){const id=pcQ,v=vivo[id];if(!id)return;if(id==='yo')return vYo();$('pct').querySelector('[data-k=vivo]')?.classList.toggle('va',!!v);if(pcT!=='vivo'&&pcT!=='mesa')return;const c=$('pcc'),l=(LOG[id]||[]).filter(r=>r.e!=='va'),fj=corr[id],ab=[...c.querySelectorAll('details[open]')].map(d=>d.dataset.f);
 if(pcT==='mesa'){const m=[...notas().filter(q=>q.de===id).map(q=>[q.t,q.d,q.f]),...todosR().filter(q=>q.de===id).map(q=>[q.t,q.x+(q.h?'\n\nPara hoy: '+q.h:''),q.f]),...(id==='ideas'?[...W.i,...IDEAS].map(q=>[q.t,q.d,'']):[])].filter((q,i,a)=>a.findIndex(z=>z[0]===q[0])===i).slice(0,20);c.replaceChildren(...(m.length?m.map(([t,d,f])=>det('i'+t,t,d,ab,f?cuandoPC(+new Date(f)):'')):[el('p',{className:'s',textContent:'Todavía no tiene ideas ni reportes en su mesa.'})]),clave&&TOCA[id]&&(!TOCA[id][2]||TOCA[id][2]())?el('button',{textContent:'Pedirle un reporte ahora',disabled:!!v||piensa.has(id),onclick(){informe(id).catch(()=>{});abrePC(id,'vivo')}}):'');return}
 const cod=id==='codigo',[cn,cs]=cod?fuenteDe():[],esc=cod&&v&&/<html|<!doctype/i.test(v.x);let tx=c.querySelector('.pct');const baja=!tx||tx.scrollHeight-tx.scrollTop-tx.clientHeight<60;let pv=c.querySelector('.pre_');if(!tx)tx=el('pre',{className:'pct'});tx.className='pct'+(cod&&(esc||!v)?' cod':'');const s=v?(v.x||'Pensando'):cod?cs.slice(0,12000):l[0]?.x||'Todavía no hace nada en este navegador. Pídele algo en Hablar.';tx.textContent=v&&s.length>6000?'…'+s.slice(-6000):s;if(v)tx.append(el('i',{className:'cur'}));
 const html=cod?(esc?v.x:!v?fuenteDe()[2]?.html:''):'';if(html){if(!pv){pv=el('iframe',{className:'pre_',title:'La página que se está armando'});pv.setAttribute('sandbox','');pv.srcdoc=segura(html);preT=Date.now()}else if(v&&Date.now()-preT>1500){preT=Date.now();pv.srcdoc=segura(html)}}else pv=null;
 const caj=c.querySelector('.vista')||el('div',{className:'vista'});if(tx.parentNode!==caj)caj.append(tx);if(pv&&pv.parentNode!==caj)caj.append(pv);if(!pv)caj.querySelector('.pre_')?.remove();caj.classList.toggle('dos_',!!pv);
 const cab=el('div',{className:'arr'},el('p',{className:'pce '+(v?'va':'')},el('i'),v?'Trabajando ahora: '+v.t:'En pausa. '+(l[0]?'Lo último fue '+cuandoPC(l[0].f)+': '+l[0].t:'')),cod&&!v?el('p',{className:'s',textContent:W.p.some(q=>q.html)?'Este es el código de '+cn+', lo último que construyó.':'Mientras no construye nada, muestra código de esta misma oficina.'}):null,fj?el('p',{className:fj[0],textContent:'En GitHub: '+fj[1]}):null),pie=el('div',{className:'abj'},l.length?el('h3',{textContent:'Lo que ha hecho'}):null,...l.map(r=>det('l'+r.f,(r.e==='mal'?'No le resultó: ':'')+r.t,r.x||'Sin texto.',ab,cuandoPC(r.f))));
 if(caj.parentNode===c){c.querySelector('.arr').replaceWith(cab);c.querySelector('.abj').replaceWith(pie)}else c.replaceChildren(cab,caj,pie);if(v&&baja)tx.scrollTop=tx.scrollHeight}
const det=(k,t,d,ab,s)=>{const e=el('details',{open:ab.includes(k)},el('summary',{},el('span',{},t,s?el('span',{className:'s',textContent:' '+s}):null)),el('p',{className:'tx',textContent:d}));e.dataset.f=k;return e};

// los enlaces a la carpeta, la rutina y Previa se abren en el computador de quien corresponde
document.addEventListener('click',e=>{const a=e.target.closest?.('a[href]');if(!a||e.ctrlKey||e.metaKey||e.shiftKey||a.target==='_blank')return;const h=a.getAttribute('href'),m={'hoy/':['awela','hoy'],'hoy/#ml':['awela','ml'],'hoy/#perfil':['awela','perfil'],'hoy/#plan':['awela','plan'],'hoy/rutina.html':['yo','entrenar'],'/previa/':['previa','partidos']}[h];if(m){e.preventDefault();abrePC(...m)}else if(h.startsWith('/previa/#')){e.preventDefault();abrePC('previa','partidos');const f=$('pcc').querySelector('iframe');if(f)f.src=h}});

// ---- La oficina de la persona: panel con todo, reuniones con las jefas y su personaje
const KYO='panel-yo',KRU='panel-reuniones',YOP={piel:['#f6d3b3','#f2c6a0','#d9a074','#a86f4a','#6f452d'],pelo:['#2b1e1a','#5a2f22','#8a5a34','#d9a24a','#c1502e','#b9b4c4'],ropa:['#1f2f4d','#12453a','#6b1f33','#2b2b33','#8a6420','#4a62e0'],es:[['rizado','Rizado'],['corto','Corto'],['largo','Largo'],['mono','Con moño']]};
let YO=(x=>({piel:YOP.piel.includes(x?.piel)?x.piel:YOP.piel[2],pelo:YOP.pelo.includes(x?.pelo)?x.pelo:YOP.pelo[0],ropa:YOP.ropa.includes(x?.ropa)?x.ropa:YOP.ropa[0],es:YOP.es.some(q=>q[0]===x?.es)?x.es:'rizado',le:!!x?.le}))(lee(KYO,null)),ruH={on:false,de:'',dice:''},ruQ='',ruE='',ruB='',ruN={con:'jefa',tipo:'explora'},ruT=0;
const CONQ={jefa:['La Jefa','Ideas y proyectos nuevos',['jefa']],awela:['La Awela','Awela Datitos',['awela']],ambas:['Las dos','Todo junto',['jefa','awela']]},TIPR={
 explora:['Explorar una idea','Abran la idea: qué problema resuelve, para quién y 3 caminos bien distintos que se podrían tomar.','¿Qué idea quieres explorar?'],
 lluvia:['Lluvia de ideas','Propongan ideas concretas y distintas entre sí, también alguna arriesgada, y digan cuál probarían primero.','¿Sobre qué quieres ideas?'],
 avance:['Ver cómo vamos','Cuenten qué está hecho, qué está trabado y qué falta, solo con los datos entregados.','¿Algo que quieras revisar en especial?'],
 decide:['Tomar una decisión','Pongan las opciones sobre la mesa con lo bueno y lo malo de cada una, y recomienden una.','¿Qué hay que decidir?'],
 semana:['Planear la semana','Armen un plan corto y realista para la semana, con quién hace qué.','¿Qué te importa más esta semana?'],
 problema:['Resolver un problema','Busquen la causa, no solo el síntoma, y propongan la salida más simple.','¿Qué está pasando?']};
let RUS=(Array.isArray(lee(KRU,[]))?lee(KRU,[]):[]).filter(q=>q&&q.id&&CONQ[q.con]&&TIPR[q.tipo]&&Array.isArray(q.l)).slice(0,30);
const gRU=()=>{RUS=RUS.slice(0,30);pon(KRU,RUS);vYo()},ruA=()=>RUS.find(q=>q.id===ruQ&&!q.fin)||null,acuerdos=()=>RUS.flatMap(q=>(q.ac||[]).map(a=>({a,q})));
const hoyE=()=>{const x=lee('mi-rutina-v1',null),n=proxE(x,dia,1)[0];return{x,n,hoy:n?.f===dia,ya:(x?.hist||[]).some(z=>z.f===dia)}};
function resumYo(){const e=hoyE(),k=delMes(dia.slice(0,7)),n=nuevosR().length,d=W.p.filter(p=>p.prop&&listos(p)===PASOS.length).length,a=acuerdos().filter(z=>!z.a.ok).length;return[['Ejercicio',e.ya?'Listo por hoy':e.hoy?'Hoy: '+e.n.n:e.n?new Date(e.n.f+'T12:00').toLocaleDateString('es-CL',{weekday:'long',day:'numeric'}):'Arma tu rutina','#ff9a4d'],['Gastos del mes',k.length?pesos(suma(k.filter(x=>!esA(x)),'g')):'Sin anotar','#35c27f'],['Tu equipo',d?d+(d===1?' propuesta por decidir':' propuestas por decidir'):n?n+(n===1?' reporte nuevo':' reportes nuevos'):'Todo al día','#8fb6ff'],['Reuniones',ruA()?'Hay una abierta':a?a+(a===1?' acuerdo pendiente':' acuerdos pendientes'):'Convoca una','#ffd166']]}
const tarj=(t,x,s,...b)=>el('article',{className:'k tj'},el('p',{className:'s',textContent:t}),el('h3',{textContent:x}),s?el('p',{textContent:s}):null,el('div',{className:'fil'},...b)),bo=(t,f,p)=>el('button',{textContent:t,className:p?'p':'',onclick:f});
function vYo(){if(pcQ!=='yo')return;const c=$('pcc');if(pcT==='panel')vPanelY(c);else if(pcT==='reunion')vReu(c);else if(pcT==='figura')vFig(c)}
function vPanelY(c){let d=c.querySelector('#yoD');if(!d){const i=el('input',{maxLength:1000,placeholder:'Pídele algo a la oficina'}),av=el('p',{className:'s',id:'yoA'});i.setAttribute('aria-label','Pídele algo a la oficina');av.setAttribute('role','status');d=el('div',{id:'yoD'});
  c.replaceChildren(el('form',{className:'lin',onsubmit(e){e.preventDefault();const q=i.value.trim();if(!q||mandando)return;if(!pideK())return;i.value='';i.blur();pideTodos(q)}},i,el('button',{className:'p',textContent:'Enviar'})),av,d)}
 $('yoA').textContent=$('ave').textContent;const e=hoyE(),k=delMes(dia.slice(0,7)),ga=k.filter(x=>!esA(x)),fal=FIJ.filter(z=>!GA.no.includes(z)&&!ga.some(g=>g.t==='g'&&g.c===z)),pp=W.p.filter(p=>p.prop&&listos(p)===PASOS.length),en=W.p.filter(p=>!pp.includes(p)).slice(0,4),nr=nuevosR().slice(0,6),ac=acuerdos().filter(z=>!z.a.ok).slice(0,8),h=HOY===dia,b=h?BENI.bencina[0]:null,ab=[...d.querySelectorAll('details[open]')].map(z=>z.dataset.f);
 d.replaceChildren(...[...entregas.map(z=>el('article',{className:'k'},el('h3',{textContent:nombre(z.id)}),el('p',{className:'tx'+(z.mal?' mal':''),textContent:z.x}))),
  el('div',{className:'tjs'},tarj('Ejercicio',e.ya?'Ya entrenaste hoy':e.hoy?'Hoy te toca '+e.n.n:e.n?'Te toca el '+cuandoE(e.n).split(':')[0]:'Arma tu rutina',e.n&&!e.hoy?e.n.n:'',bo(e.hoy&&!e.ya?'Empezar':'Abrir mi rutina',()=>abrePC('yo','entrenar'),1)),
   tarj('Plata',ga.length?'Llevas '+pesos(suma(ga,'g')):'Sin gastos este mes',fal.length?'Falta anotar: '+fal.slice(0,3).join(', ').toLowerCase()+(fal.length>3?' y '+(fal.length-3)+' más':''):'Las cuentas fijas están anotadas.',bo('Anotar gasto',()=>abreT('gastos'),1),bo('Ahorros',()=>abreT('ahorros'))),
   tarj('Awela Datitos',LISTA.length&&h?LISTA.length+(LISTA.length===1?' oferta lista':' ofertas listas'):'Datos de hoy',[...['casa','zapatillas','juegos'].map(z=>h&&BENI[z]?.[0]).filter(Boolean).slice(0,2).map(z=>z.donde+' a '+z.monto.toLowerCase()),b?'Bencina: '+b.monto.toLowerCase()+' con '+b.quien:''].filter(Boolean).join('. ')||'Los datos de hoy se actualizan en un rato.',bo('Abrir su carpeta',()=>abrePC('awela','hoy'),1),bo('Reunirme',()=>{ruN={con:'awela',tipo:'lluvia'};ruQ='';abrePC('yo','reunion')})),
   tarj('Previa',dato.e==='listo'&&dato.o[dato.i]?dato.o[dato.i].a+' vs '+dato.o[dato.i].b:'Partidos',dato.e==='listo'&&dato.o[dato.i]?dato.o[dato.i].ap+', '+Math.round(dato.o[dato.i].q*100)+'%':'',bo('Ver partidos',()=>abrePC('previa','partidos'),1))),
  pp.length?el('h3',{textContent:'Esperan tu decisión'}):null,...pp.map(p=>tarj('Propuesta',p.n,corto(p.plan||p.idea,28),bo('Verla y decidir',()=>abrePC('jefa','taller'),1))),
  ac.length?el('h3',{textContent:'Acuerdos de tus reuniones'}):null,...ac.map(({a,q})=>casA(a,q)),
  el('div',{className:'cab'},el('h3',{textContent:nr.length?'Te informaron':'Reportes'}),bo(repT?'Preparando':'Pónganme al día',()=>{if(pideK()){ronda(true);vYo()}})),$('rav').textContent?el('p',{className:'s',textContent:$('rav').textContent}):null,...(nr.length?nr.map(q=>vR(q)):[el('p',{className:'s',textContent:clave?'No hay reportes nuevos.':'Conecta la IA y el equipo te informa aquí.'}),clave?null:bo('Conectar la IA',()=>pideK(),1)]),
  en.length?el('h3',{textContent:'Proyectos'}):null,...en.map(p=>el('div',{className:'mv'},el('div',{},el('b',{textContent:p.n}),el('span',{className:'s',textContent:p.prop?listos(p)+' de '+PASOS.length+' pasos':p.sem?.length?p.sem.filter(z=>z.ok).length+' de '+p.sem.length+' tareas':'En marcha'})),el('span'),bo('Abrir',()=>abrePC('jefa','taller')))),
  el('h3',{textContent:'Tu equipo ahora'}),el('div',{className:'eqy'},...TODOS().filter(p=>p.id!=='yo').map(p=>{const z=Ofi.estado(p.id);return el('button',{onclick(){abrePC(p.id)}},el('i',{className:z}),el('span',{},el('b',{textContent:p.n}),el('span',{className:'s',textContent:vivo[p.id]?vivo[p.id].t:z==='mal'?'Tuvo un problema':z==='corre'?'Trabajando':'Disponible'})))}))].filter(Boolean));d.querySelectorAll('details').forEach(z=>{if(ab.includes(z.dataset.f))z.open=true})}
const casA=(a,q)=>{const c=el('input',{type:'checkbox',checked:!!a.ok,onchange(){a.ok=this.checked;gRU();Ofi3.pcs?.()}});return el('label',{className:'tar_'},c,el('span',{},el('b',{textContent:a.q+': '}),a.t))};
const CTXR=async q=>{const l=CONQ[q.con][2];return(await Promise.all(l.map(async i=>nombre(i)+': '+await contexto(i)))).join('\n\n')+(l.includes('jefa')?'\n\nProyectos: '+(W.p.length?JSON.stringify(W.p.slice(0,8).map(p=>({nombre:p.n,idea:p.idea,plan:String(p.plan||'').slice(0,300),estado:p.prop?'propuesta '+listos(p)+' de '+PASOS.length:'en marcha',tareas:(p.sem||[]).map(z=>z.t+(z.ok?' (hecha)':''))}))):'ninguno todavía')+'.':'')+(RUS.filter(z=>z.fin&&z.con===q.con).slice(0,3).map(z=>'\nReunión anterior ('+z.f.slice(0,10)+'): '+z.res).join(''))},ACTA=q=>q.l.map(z=>(z.de==='yo'?'Persona':nombre(z.de))+': '+z.x).join('\n');
const rolR=q=>{const l=CONQ[q.con][2];return ROL[l[0]]+(l[1]?'\n\nTambién participa la Awela Datitos: '+ROL.awela:'')+REG+' Estás en una reunión en la oficina de la persona, que es quien manda y decide. Participan: '+l.map(nombre).join(' y ')+'. Tipo de reunión: '+TIPR[q.tipo][0]+'. '+TIPR[q.tipo][1]};
function ruDi(l){clearTimeout(ruT);const s=[...l],f=()=>{const z=s.shift();ruH=z?{on:true,de:z.de,dice:corto(z.x,22)}:{on:false,de:'',dice:''};if(z)ruT=setTimeout(f,7000)};f()}
async function ruPide(q,t){if(ruE||!pideK())return;if(t){q.l.push({de:'yo',x:t});ruB=''}ruE='Pensando';gRU();try{const l=CONQ[q.con][2],x=JSON.parse(await gemini(rolR(q)+' Responde solo JSON: {"turnos":[{"de":"'+l.join('" o "')+'","dice":"máximo 75 palabras, concreto"}]}. '+(l.length>1?'Hablan las dos, cada una desde lo suyo, y se responden entre ellas: 2 o 3 turnos.':'Un solo turno.')+' Lo último que se dice es una pregunta corta para que la persona siga explorando. No repitas lo ya dicho. Usa solo los datos entregados; si falta algo, dilo.\n\n'+await CTXR(q),turno((q.tema?'Tema: '+q.tema:'Sin tema fijo.')+'\n\nHasta ahora:\n'+(ACTA(q)||'Recién empieza.')),1)),n=(Array.isArray(x?.turnos)?x.turnos:[]).filter(z=>z?.dice).slice(0,4).map(z=>({de:l.includes(z.de)?z.de:l[0],x:limpia(z.dice).slice(0,900)}));if(!n.length)throw Error('No quedó clara la respuesta. Prueba de nuevo.');if(!RUS.includes(q)||q.fin)return;q.l.push(...n);q.l=q.l.slice(-60);q.mal='';ruDi(n)}
 catch(e){q.mal=e instanceof SyntaxError?'No quedó clara la respuesta. Prueba de nuevo.':e.message}finally{ruE='';gRU()}}
function ruAbre(tema){if(ruE||!pideK())return;const q={id:id(),con:ruN.con,tipo:ruN.tipo,tema:tema.trim(),l:[],f:new Date().toISOString(),fin:false,res:'',ac:[]};RUS.unshift(q);ruQ=q.id;ruB='';Ofi3.reunion?.(CONQ[q.con][2],'yo');ruPide(q)}
async function ruCierra(q){if(ruE)return;if(!q.l.some(z=>z.de!=='yo')){RUS=RUS.filter(z=>z!==q);return ruSale()}if(!pideK())return;ruE='Anotando los acuerdos';gRU();try{const x=JSON.parse(await gemini(rolR(q)+' La reunión terminó y dejas el acta. Responde solo JSON: {"resumen":"qué se conversó y qué se decidió, máximo 80 palabras","acuerdos":[{"quien":"Tú, o el nombre de quien lo hace","que":"tarea concreta"}],"idea":"si salió una idea que valga la pena pasar al equipo completo, descríbela en 2 frases; si no, vacío"}. Máximo 5 acuerdos, solo cosas que salieron en la reunión.',turno((q.tema?'Tema: '+q.tema+'\n\n':'')+ACTA(q)),1));if(!x?.resumen)throw Error('No pude armar el acta. Prueba de nuevo.');q.res=limpia(x.resumen).slice(0,900);q.ac=(Array.isArray(x.acuerdos)?x.acuerdos:[]).filter(z=>z?.que).slice(0,5).map(z=>({q:String(z.quien||'Tú').slice(0,30),t:limpia(z.que).slice(0,200),ok:false}));q.idea=limpia(x.idea||'').slice(0,600);q.fin=true;q.mal='';ruE='';ruSale(q.id)}catch(e){q.mal=e instanceof SyntaxError?'No pude armar el acta. Prueba de nuevo.':e.message}finally{ruE='';gRU();Ofi3.pcs?.()}}
function ruSale(k=''){ruQ=k;clearTimeout(ruT);ruH={on:false,de:'',dice:''};Ofi3.reunion?.(false,'yo');gRU()}
function vActa(q){return el('article',{className:'k'},el('p',{className:'s',textContent:CONQ[q.con][0]+', '+new Date(q.f).toLocaleDateString('es-CL',{day:'numeric',month:'long'})}),el('h3',{textContent:q.tema?corto(q.tema,12):TIPR[q.tipo][0]}),el('p',{className:'tx',textContent:q.res}),...(q.ac||[]).map(a=>casA(a,q)),el('div',{className:'fil'},q.idea?el('button',{className:'p',disabled:!!tarea||!!q.pas,textContent:q.pas?'El equipo ya la recibió':'Que el equipo trabaje la idea',onclick(){if(!pideK())return;q.pas=1;gRU();encargo(q.idea);abrePC('jefa','taller')}}):null,copia('Reunión: '+(q.tema||TIPR[q.tipo][0])+'\n'+q.res+'\n'+(q.ac||[]).map(a=>'- '+a.q+': '+a.t).join('\n')),el('button',{className:'x',textContent:'Borrar',onclick(){if(!this.dataset.s){this.dataset.s=1;this.textContent='¿Seguro?';return}RUS=RUS.filter(z=>z!==q);gRU()}})),q.idea?el('p',{className:'s',textContent:'Idea que salió: '+q.idea}):null)}
function vReu(c){const q=ruA(),k=q?'r'+q.id:'n';if(q){let d=c.querySelector('#ruL');if(c.dataset.k!==k||!d){c.dataset.k=k;const i=el('textarea',{rows:2,maxLength:1500,placeholder:'Di lo que piensas o pregunta',value:ruB,oninput(){ruB=this.value},onkeydown(e){if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();this.form.requestSubmit()}}}),av=el('p',{className:'s'});i.setAttribute('aria-label','Tu parte en la reunión');av.setAttribute('role','status');d=el('div',{id:'ruL',className:'chat'});
   const sig=t=>()=>ruPide(q,t);c.replaceChildren(el('div',{className:'cab'},el('div',{},el('h3',{style:'margin:0',textContent:'Reunión con '+(q.con==='ambas'?'la Jefa y la Awela':CONQ[q.con][0].toLowerCase().replace('jefa','Jefa').replace('awela','Awela'))}),el('p',{className:'s',style:'margin:0',textContent:TIPR[q.tipo][0]+(q.tema?': '+q.tema:'')}))),d,el('div',{className:'cats',id:'ruS'},...[['Otro camino','Exploremos un camino totalmente distinto a lo que se ha dicho.'],['Más concreto','Bajémoslo a algo concreto que se pueda probar esta semana.'],['¿Qué puede fallar?','Díganme sin adornos qué puede salir mal y cómo evitarlo.'],['¿Cómo da plata?','¿Cómo podría dar plata esto, siendo realistas?']].map(([t,x])=>bo(t,sig(x)))),el('form',{className:'lin',onsubmit(e){e.preventDefault();const t=i.value.trim();if(!t||ruE)return;i.value='';ruPide(q,t)}},i,el('button',{className:'p',textContent:'Decir'})),micro(t=>{av.textContent=t},t=>{ruPide(q,t)}),av,el('div',{className:'fil',id:'ruF',style:'flex-wrap:wrap'}))}
  d.replaceChildren(...[...q.l.map(z=>el('div',{className:'tx '+(z.de==='yo'?'yo':'el')},z.de==='yo'?null:el('b',{textContent:nombre(z.de)+'\n'}),z.x)),ruE?el('p',{className:'am',role:'status',textContent:ruE+'.'}):null,q.mal?el('div',{},el('p',{className:'mal',role:'alert',textContent:q.mal}),ruE?null:bo('Intentar de nuevo',()=>ruPide(q))):null].filter(Boolean));c.querySelectorAll('#ruS button,form .p').forEach(b=>b.disabled=!!ruE);
  $('ruF').replaceChildren(...[el('button',{textContent:'Terminar y anotar acuerdos',disabled:!!ruE,onclick(){ruCierra(q)}}),q.l.some(z=>z.de!=='yo')?el('button',{className:'x',textContent:'Escuchar lo último',onclick(){calla();const n=q.l.findLastIndex(z=>z.de==='yo');q.l.slice(n+1).forEach(z=>lee_(z.de,z.x))}}):null].filter(Boolean));d.lastElementChild?.scrollIntoView({block:'nearest'});return}
 const ed=document.activeElement;if(c.dataset.k===k&&c.contains(ed)&&ed.tagName==='TEXTAREA')return;c.dataset.k=k;const t=el('textarea',{rows:3,maxLength:1500,value:ruB,oninput(){ruB=this.value},placeholder:TIPR[ruN.tipo][2]}),av=el('p',{className:'s'}),re=RUS.filter(z=>z.fin),ab=RUS.filter(z=>!z.fin);t.setAttribute('aria-label','Tema de la reunión');av.setAttribute('role','status');const ops=(l,a,f)=>el('div',{className:'opr'},...l.map(([v,n,s])=>{const b=el('button',{onclick(){f(v);vYo()}},el('b',{textContent:n}),s?el('span',{textContent:s}):null);b.setAttribute('aria-pressed',a===v);return b}));
 c.replaceChildren(...[...ab.map(z=>el('div',{className:'mv'},el('div',{},el('b',{textContent:'Reunión abierta'}),el('span',{className:'s',textContent:CONQ[z.con][0]+': '+(z.tema||TIPR[z.tipo][0])})),el('span'),bo('Volver a entrar',()=>{ruQ=z.id;Ofi3.reunion?.(CONQ[z.con][2],'yo');vYo()}))),re[0]&&ruQ===re.find(z=>z.id===ruQ)?.id?vActa(re.find(z=>z.id===ruQ)):null,
  el('h3',{textContent:'¿Con quién?'}),ops(Object.entries(CONQ).map(([v,x])=>[v,x[0],x[1]]),ruN.con,v=>ruN.con=v),el('h3',{textContent:'¿Para qué?'}),ops(Object.entries(TIPR).map(([v,x])=>[v,x[0]]),ruN.tipo,v=>ruN.tipo=v),el('h3',{textContent:'Tema'}),t,micro(x=>{av.textContent=x},x=>{ruB=x;t.value=x}),av,el('button',{className:'p',textContent:'Empezar la reunión',onclick(){ruAbre(t.value)}}),
  re.filter(z=>z.id!==ruQ).length?el('h3',{textContent:'Reuniones anteriores'}):null,...re.filter(z=>z.id!==ruQ).slice(0,12).map(vActa)].filter(Boolean))}
function vFig(c){if(c.querySelector('#yoF'))return;const k=el('canvas',{id:'yoF',width:520,height:520}),d=el('div',{className:'fg'}),g=()=>{pon(KYO,YO);Ofi3.viste?.();Ofi3.foto?.(k);op()},mu=(t,p,l)=>el('div',{},el('p',{className:'s',textContent:t}),el('div',{className:'cats'},...l.map((v,i)=>{const b=el('button',{className:'mue',style:'background:'+v+'!important',onclick(){YO[p]=v;g()}});b.setAttribute('aria-label',t+' '+(i+1));b.setAttribute('aria-pressed',YO[p]===v);return b}))),op=()=>d.replaceChildren(mu('Piel','piel',YOP.piel),el('div',{},el('p',{className:'s',textContent:'Peinado'}),el('div',{className:'cats'},...YOP.es.map(([v,n])=>prende(n,YO.es===v,()=>{YO.es=v;g()})))),mu('Color de pelo','pelo',YOP.pelo),mu('Ropa','ropa',YOP.ropa),el('div',{className:'cats'},prende('Con lentes',YO.le,()=>{YO.le=!YO.le;g()})));k.setAttribute('role','img');k.setAttribute('aria-label','Así se ve tu personaje');c.replaceChildren(el('div',{className:'figy'},k,d));op();requestAnimationFrame(()=>Ofi3.foto?.(k))}
let dato={e:''};
const PIDE=`(()=>{const man=new Date();man.setDate(man.getDate()+1);let o=[],d='';
for(const x of [dia(),dia(man)]){d=x;dsel=x;const r=delDia();if(dsel!==x)continue;
 for(const g of r.o){if(!(new Date(g.p.fecha)>new Date()))continue;const c=xCuotas(g.id),M=xmerc(xpro(g.R,mercDe(g.p)),g.p.a,g.p.b).filter(m=>m[0]!=='Doble oportunidad').map(m=>({ap:m[2],q:m[3],c:num(c[m[1]])||0}));
  const b=M.filter(m=>m.c>1&&m.q*m.c-1>.02&&m.q*m.c-1<=.1).sort((x,y)=>y.q*y.c-x.q*x.c)[0],e=b||M.filter(m=>m.q>=.58&&m.q<.75).sort((x,y)=>y.q-x.q)[0];
  if(e)o.push({id:g.id,a:g.p.a,b:g.p.b,f:g.p.fecha,t:g.p.torneo||'',ap:e.ap,q:e.q,c:e.c,v:b?1:0})}
 if(o.length)break}
o.sort((x,y)=>y.v-x.v||y.q-x.q);const H=historial()[1];return JSON.stringify({d,o:o.slice(0,8),n:H.n,a:H.a})})()`;
async function buscaDato(){dato={e:'busca'};pinta();let f;try{f=el('iframe',{src:'/previa/',title:'Previa',tabIndex:-1});f.style.cssText='position:absolute;width:1px;height:1px;border:0;opacity:0;pointer-events:none';f.setAttribute('aria-hidden','true');document.body.append(f);
 await new Promise((s,n)=>{f.onload=s;setTimeout(n,20000)});const w=f.contentWindow;for(let i=0;w.eval('modo')!=='listo';i++){if(i>80)throw 0;await new Promise(s=>setTimeout(s,250))}
 await new Promise(s=>setTimeout(s,900));dato={e:'listo',i:0,...JSON.parse(w.eval(PIDE))}}catch(x){dato={e:'error'}}f?.remove();pinta()}
function vDato(){const c=el('div',{className:'dato'}),bt=(t,p,fn)=>el('button',{className:p?'p':'',textContent:t,onclick:fn});
 if(!dato.e)c.append(bt('Buscar el mejor dato',1,buscaDato));
 else if(dato.e==='busca')c.append(el('p',{className:'am',textContent:'Revisando los partidos, dame unos segundos.'}));
 else if(dato.e==='error')c.append(el('p',{className:'mal',textContent:'No pude leer Previa.'}),bt('Probar de nuevo',1,buscaDato));
 else if(!dato.o.length)c.append(el('p',{textContent:'No encontré un dato que valga la pena para hoy ni mañana.'}),bt('Buscar de nuevo',0,buscaDato));
 else{const x=dato.o[dato.i],min=1/x.q,ver=el('p',{role:'status'}),q=el('input',{inputMode:'decimal',placeholder:dec(min+.1,2),value:x.c?dec(x.c,2):''}),
   cal=()=>{const k=parseFloat(q.value.replace(',','.'));x.c=k>1?k:0;const v=x.q*k-1;[ver.className,ver.textContent]=!(k>1)?['s','Escribe cuánto paga Xperto para saber si conviene.']:v>.1?['am','Paga demasiado bien. Desconfía y revisa las bajas antes.']:v>.02?['ok','Buen precio, según Previa.']:v<-.02?['mal','Mal precio. Mejor déjala pasar.']:['s','Precio justo, sin ventaja.']};q.oninput=cal;cal();
  c.append(el('p',{className:'s',textContent:new Date(x.f).toLocaleString('es-CL',{weekday:'long',hour:'2-digit',minute:'2-digit',hour12:false})+(x.t?'. '+x.t:'')}),el('p',{textContent:x.a+' vs '+x.b}),el('p',{className:'ap',textContent:x.ap+(/: (más|menos) de [\d,]+$/.test(x.ap)?' goles':'')}),
   el('p',{textContent:`Previa le da ${Math.round(x.q*100)}%. Solo conviene si paga más de ${dec(min,2)}.`}),el('label',{},'¿Cuánto paga Xperto?',q),ver,
   dato.n?el('p',{className:'s',textContent:`Datos parecidos acertaron ${dato.a} de ${dato.n} en partidos ya jugados. Ninguno es seguro.`}):null,
   el('a',{className:'z p',href:'https://xperto.polla.cl/',target:'_blank',rel:'noopener noreferrer',textContent:'Abrir Xperto y apostar yo'}),el('a',{className:'z',href:'/previa/#partido-'+x.id,textContent:'Ver el análisis completo'}),
   bt('Anotar lo que aposté',0,()=>{const f=$('fm');f.p.value='previa';f.t.value='g';f.d.value=(x.ap+', '+x.a+' vs '+x.b).slice(0,80);$('dm').open=true;muestra('dm');f.m.focus({preventScroll:true})}));
  if(dato.o.length>1)c.append(bt(`Ver otro dato (${dato.i+1} de ${dato.o.length})`,0,()=>{dato.i=(dato.i+1)%dato.o.length;pinta()}))}
 return c}
function tarjeta(p,ofi){const b=el('div',{className:'b'}),n=D.mov.some(m=>m.p===p.id);
  if(p.id==='awela')b.append(vFalta());if(p.l)p.l.forEach(([t,h,f])=>b.append(el('a',{className:'z'+(f?' p':''),href:h,textContent:t})));else if(p.u)b.append(el('a',{className:'z p',href:p.u,textContent:'Abrir',rel:'noopener'}));
  if(p.fijo);else if(p.repo)b.append(el('a',{className:'z',href:`https://github.com/${p.repo}/actions/workflows/${p.wf}`,textContent:'Actualizar ahora en GitHub'}));
  else b.append(el('button',{className:'x',textContent:'Quitar',onclick(){if(this.dataset.s){D.proy=D.proy.filter(q=>q.id!==p.id);guarda()}else{this.dataset.s=1;this.textContent='Toca de nuevo para quitar'}}}));
  const c=corr[p.id];return el('div',{className:'k'},el('h3',{textContent:p.n}),el('p',{className:'s',textContent:p.t}),p.est||p.d?el('p',{textContent:p.est||p.d}):null,p.repo?el('p',{className:c?c[0]:'s',textContent:c?c[1]:'Revisando la última corrida'}):null,n?el('p',{textContent:'Resultado: '+pesos(saldo(p.id))}):null,p.id==='jefa'&&ofi?vJefa():p.id==='pegas'&&ofi?vPegas():p.id==='meli'&&ofi?vMeli():p.id==='ali'&&ofi?vAli():p.id==='beni'&&ofi?vBeni():p.id==='awela'&&ofi&&clave?el('button',{className:'p',textContent:'Que Ali y Meli traigan ideas',disabled:!!tarea,onclick:trioA}):null,ofi?vAcc(p):null,ofi?vChat(p):null,p.id==='previa'&&ofi?vDato():null,b.childNodes.length?b:null)}
function pinta(){
 $('proy').replaceChildren(...[...FIJOS,...D.proy].map(tarjeta));Ofi.arma();Ofi3.arma?.();vYo();
 const sel=$('fm').p,v=sel.value;sel.replaceChildren(...[...FIJOS,...D.proy].map(p=>el('option',{value:p.id,textContent:p.n})));if([...sel.options].some(o=>o.value===v))sel.value=v;
 const s=t=>D.mov.filter(m=>m.t===t).reduce((a,m)=>a+m.m,0),g=s('g'),i=s('i');$('tg').textContent=pesos(g);$('ti').textContent=pesos(i);$('tr').textContent=pesos(i-g);$('tr').className=i-g<0?'mal':i-g>0?'ok':'';
 $('mov').replaceChildren(...[...D.mov].sort((a,b)=>b.f.localeCompare(a.f)).map(m=>el('li',{},el('span',{},nombre(m.p)+(m.d?': '+m.d:''),el('br'),el('span',{className:'s',textContent:m.f.split('-').reverse().join('/')})),el('b',{className:m.t==='i'?'ok':'',textContent:(m.t==='i'?'+':'-')+pesos(m.m)}),el('button',{className:'x',textContent:'Borrar',onclick(){if(this.dataset.s){D.mov=D.mov.filter(q=>q.id!==m.id);guarda()}else{this.dataset.s=1;this.textContent='¿Seguro?'}}}))));
}
// ---- Oficina en vista isometrica: cada escritorio es un proyecto
const Ofi=(()=>{
const cv=$('ofi'),c=cv.getContext('2d'),cap=$('etiq'),quieto=matchMedia('(prefers-reduced-motion:reduce)');
let W,H,GX,GY,ox,oy,K=1,gente=[],libres=[],t0=performance.now(),camina=null,prox=7,sel=null;const MU=74;
const P=(x,y,z=0)=>[ox+(x-y)*24,oy+(x+y)*12-z];
const poli=(f,...p)=>{c.fillStyle=f;c.beginPath();p.forEach((q,i)=>i?c.lineTo(...q):c.moveTo(...q));c.closePath();c.fill()};
const caja=(x,y,w,d,z,h,a,b,e)=>{poli(b,P(x,y+d,z),P(x+w,y+d,z),P(x+w,y+d,z+h),P(x,y+d,z+h));poli(e,P(x+w,y,z),P(x+w,y+d,z),P(x+w,y+d,z+h),P(x+w,y,z+h));poli(a,P(x,y,z+h),P(x+w,y,z+h),P(x+w,y+d,z+h),P(x,y+d,z+h))};
const rr=(x,y,w,h,r,f)=>{c.fillStyle=f;c.beginPath();c.roundRect(x,y,w,h,r);c.fill()};
const bola=(x,y,r,f)=>{c.fillStyle=f;c.beginPath();c.arc(x,y,r,0,7);c.fill()};
const linea=(f,w,...p)=>{c.strokeStyle=f;c.lineWidth=w;c.lineCap=c.lineJoin='round';c.beginPath();p.forEach((q,i)=>i?c.lineTo(...q):c.moveTo(...q));c.stroke()};
const sombra=(x,y,a,b)=>{c.fillStyle='rgba(20,16,40,.18)';c.beginPath();c.ellipse(x,y,a,b,0,0,7);c.fill()};
const PIEL=['#F2C6A0','#D9A074','#A86F4A','#F0BC95'],ROPA=['#D9573F','#3E7CB1','#8A5BB5','#D99A2B','#3F8F6B','#C2517F'],PELO=['#2B1E1A','#6B3F22','#C98F3C','#1F2430','#8C3B22'];
const semilla=s=>[...s].reduce((a,x)=>(a*31+x.charCodeAt(0))>>>0,7);
function arma(){
 const todos=TODOS(),n=Math.max(6,Math.ceil((todos.length+1)/3)*3),filas=n/3;
 GX=9.4;GY=2.2+filas*3;W=Math.round((GX+GY)*24+40);ox=GY*24+20;oy=MU+14;H=Math.round((GX+GY)*12+oy+26);
 const antes=new Map(gente.map(g=>[g.id,g]));gente=[];libres=[];
 for(let i=0;i<n;i++){const x=(i%3)*3.05+.3,y=2.3+Math.floor(i/3)*3,p=todos[i];if(!p){libres.push({x,y});continue}
  const s=semilla(p.id),v=antes.get(p.id);
  gente.push({id:p.id,p,x,y,px:v&&v.x===x&&v.y===y?v.px:x+1.05,py:v&&v.x===x&&v.y===y?v.py:y+.55,f:(s%100)/10,tipo:p.id==='awela'?'awela':p.id==='previa'?'previa':'otro',piel:PIEL[s%4],ropa:ROPA[(s>>3)%6],pelo:PELO[(s>>5)%5],largo:(s>>7)%2})}
 if(camina&&!gente.includes(camina.g)){camina=null;gente.forEach(g=>{g.px=g.x+1.05;g.py=g.y+.55})}
 cap.replaceChildren(...gente.map(g=>{const b=el('button',{className:'eti',onclick(){elige(g.id)}},el('span',{textContent:g.p.n}));b.setAttribute('aria-label',g.p.n+': '+estado(g)[1]);b.setAttribute('aria-pressed',sel===g.id);const q=P(g.x+1.1,g.y+1.1);b.style.left=q[0]/W*100+'%';b.style.top=(q[1]+20)/H*100+'%';return b}),
  ...libres.slice(0,1).map(l=>{const q=P(l.x+1.1,l.y+1.1),b=el('button',{className:'eti lib',onclick(){$('dp').open=true;muestra('dp');$('fp').n.focus({preventScroll:true})}},el('span',{textContent:'+ Contratar'}));b.setAttribute('aria-label','Agregar un proyecto en este escritorio');b.style.left=q[0]/W*100+'%';b.style.top=(q[1]+20)/H*100+'%';return b}));
 cv.style.aspectRatio=W+'/'+H;mide()}
function mide(){const a=cv.clientWidth||W;K=Math.min(4,Math.max(1,a*(devicePixelRatio||1)/W));cv.width=Math.round(W*K);cv.height=Math.round(H*K);dibuja((performance.now()-t0)/1000)}
const EST={corre:'está trabajando ahora mismo',ok:'todo en orden',mal:'la última corrida falló',nada:'tranquilo, sin conexión automática',duda:'no pude ver cómo va'};
function estado(g){const k=corr[g.id];const e=piensa.has(g.id)||g.id==='previa'&&dato.e==='busca'?'corre':fallo[g.id]?'mal':!g.p.repo?'nada':!k?'duda':k[0]==='am'?'corre':k[0]==='ok'?'ok':k[0]==='mal'?'mal':'duda';return[e,EST[e]]}
function elige(id){sel=sel===id?null:id;[...cap.children].forEach((b,i)=>gente[i]&&b.setAttribute('aria-pressed',gente[i].id===sel));muestra()}
function muestra(){if(graba||$('sel').contains(document.activeElement)&&document.activeElement.tagName==='INPUT')return;const p=TODOS().find(q=>q.id===sel);$('sel').replaceChildren(p?tarjeta(p,1):el('p',{className:'s',textContent:'Toca a alguien para ver en qué está.'}))}

function persona(x,y,g,pose,t,sent){
 const m=g.tipo,tic=pose==='tecla'?Math.sin(t*22)*.6:pose==='mal'?Math.sin(t*9)*1.1:Math.sin(t*2+g.f)*.5;
 if(!sent){sombra(x,y,11,5);const p=pose==='anda'?Math.sin(t*10)*3:0;rr(x-7,y-12-Math.max(0,p),6,12,2,'#2E3446');rr(x+1,y-12-Math.max(0,-p),6,12,2,'#2E3446');rr(x-8,y-3-Math.max(0,p),7,4,2,'#1B1B1F');rr(x+1,y-3-Math.max(0,-p),7,4,2,'#1B1B1F')}
 y+=pose==='mal'?tic*.4+2:tic*.4;if(pose==='mal')x+=tic*.5;
 const cu=m==='awela'?'#5F3524':m==='previa'?'#1F8A5B':g.ropa;
 rr(x-10,y-31,20,20,6,cu);
 if(m==='previa'){for(const k of[-6,0,6])rr(x+k-1.5,y-30,3,18,1,'#F3F7F4')}
 if(m==='awela'){rr(x-3,y-30,6,17,1,'#2447C8');for(let i=0;i<9;i++){const a=i/8*Math.PI;bola(x-Math.cos(a)*11,y-29+Math.sin(a)*7,4,i%2?'#B0744A':'#A06640')}for(const k of[-4,0,4])bola(x+k,y-27+(k?0:2),1.7,'#F4B52E')}
 rr(x-3.5,y-35,7,6,2,g.piel);
 const hy=y-42+(pose==='mal'?2:0);
 if(m==='awela')for(const[a,b,r]of[[-9,-1,6],[9,-1,6],[-8,-8,6],[8,-8,6],[0,-12,7],[-4,-11,6],[4,-11,6]])bola(x+a,hy+b,r,'#CFCAD8');
 else if(g.largo&&m==='otro')rr(x-10,hy-9,20,22,8,g.pelo);
 if(g.largo&&m==='otro')rr(x-5,hy+5,10,9,3,g.piel);
 rr(x-8,hy-8,16,17,7,m==='awela'?'#F2C6A0':g.piel);
 if(m==='awela'){for(const[a,b,r]of[[-5,-9,4.5],[1,-10,5],[6,-8,4]])bola(x+a,hy+b,r,'#E6E2EC');rr(x-9,hy-4,8.5,7,2.5,'#FFF4E3');rr(x+.5,hy-4,8.5,7,2.5,'#FFF4E3');rr(x-7.5,hy-2.5,5.5,4.5,2,'#24102B');rr(x+2,hy-2.5,5.5,4.5,2,'#24102B');rr(x-3,hy+5,6,2,1,'#D2203C');bola(x-9,hy+7,1.7,'#fff');bola(x+9,hy+7,1.7,'#fff')}
 else{c.fillStyle=m==='previa'?'#2B1E1A':g.pelo;c.beginPath();c.roundRect(x-9,hy-11,18,9,[7,7,3,3]);c.fill();const gui=!quieto.matches&&(t+g.f)%4.3<.13;if(!gui){rr(x-5,hy-1,2.4,3.4,1,'#1B1B1F');rr(x+2.6,hy-1,2.4,3.4,1,'#1B1B1F')}else{rr(x-5.5,hy+.5,3.5,1,0,'#1B1B1F');rr(x+2,hy+.5,3.5,1,0,'#1B1B1F')}
  if(pose==='mal')c.beginPath(),c.arc(x,hy+7,2.4,Math.PI,0),c.strokeStyle='#7A3A2A',c.lineWidth=1.2,c.stroke();else rr(x-2,hy+4.5,4,1.3,.6,'#9C5240');
  if(m==='previa'){c.strokeStyle='#22283A';c.lineWidth=2;c.beginPath();c.arc(x,hy-3,10,Math.PI,0);c.stroke();rr(x-11.5,hy-4,4,8,2,'#F4B52E');rr(x+7.5,hy-4,4,8,2,'#F4B52E')}}
 if(pose==='mal'){linea(cu,5,[x-9,y-26],[x-15,y-33],[x-10,hy-3]);linea(cu,5,[x+9,y-26],[x+15,y-33],[x+10,hy-3]);bola(x-9,hy-4,3,g.piel);bola(x+9,hy-4,3,g.piel)}
 else if(pose==='cafe'){const u=Math.max(0,Math.sin(t*1.6))*9;linea(cu,5,[x+9,y-26],[x+13,y-20-u*.5],[x+7,y-22-u]);rr(x+2,y-28-u,7,7,2,'#fff');bola(x+8,y-22-u,2.8,g.piel);linea(cu,5,[x-9,y-26],[x-11,y-16])}
 else if(!sent){const s=pose==='anda'?Math.sin(t*10)*3:0;linea(cu,5,[x-9,y-26],[x-12,y-15+s]);linea(cu,5,[x+9,y-26],[x+12,y-15-s]);bola(x-12,y-13+s,2.6,g.piel);bola(x+12,y-13-s,2.6,g.piel)}
}
function manos(x,y,g,pose,t){if(pose!=='tecla'&&pose!=='calma')return;const v=pose==='tecla'?24:5,a=Math.max(0,Math.sin(t*v))*3,b=Math.max(0,Math.sin(t*v+2.4))*3,cu=g.tipo==='awela'?'#5F3524':g.tipo==='previa'?'#1F8A5B':g.ropa,dx=pose==='tecla'?0:Math.sin(t*.7+g.f);
 linea(cu,5,[x-9,y-25],[x-11,y-17],[x-6+dx,y-12-a]);linea(cu,5,[x+9,y-25],[x+12,y-17],[x+6+dx,y-10-b]);bola(x-5+dx,y-11-a,2.8,g.piel);bola(x+6+dx,y-9-b,2.8,g.piel)}
function globo(x,y,e,g,t){
 const ic=(t+g.f*3)%14<3.2;if(e==='ok'&&!ic||e==='nada'&&!ic||e==='duda')return;y+=Math.sin(t*3)*1.2;
 rr(x-12,y-20,24,19,8,e==='mal'?'#C3132E':'#fff');poli(e==='mal'?'#C3132E':'#fff',[x-3,y-2],[x+4,y-2],[x,y+4]);
 if(e==='mal'){rr(x-1.7,y-17,3.4,8,1.5,'#fff');bola(x,y-5.5,1.9,'#fff')}
 else if(e==='corre')for(let i=0;i<3;i++)bola(x-6+i*6,y-10.5-Math.max(0,Math.sin(t*7-i))*3,2.1,'#17806F');
 else if(g.tipo==='previa'){bola(x,y-10.5,6.5,'#1B1B1F');bola(x,y-10.5,5.5,'#fff');bola(x,y-10.5,2,'#1B1B1F');for(let i=0;i<5;i++)bola(x+Math.cos(i*1.257-1.57)*5,y-10.5+Math.sin(i*1.257-1.57)*5,1.1,'#1B1B1F')}
 else if(g.tipo==='awela'){poli('#F4B52E',[x-8,y-10.5],[x-3,y-16],[x+8,y-16],[x+8,y-5],[x-3,y-5]);linea('#1B1B1F',1.4,[x-1,y-7],[x+5,y-14]);bola(x,y-13,1.4,'#1B1B1F');bola(x+4.5,y-8,1.4,'#1B1B1F')}
 else{bola(x,y-12,4.5,'#F4B52E');rr(x-2,y-8,4,3.5,1,'#8A8F98')}}
function mesa(o,g,e,t){const{x,y}=o;
 for(const[a,b]of[[.1,1.15],[2,1.15],[.1,1.95],[2,1.95]])caja(x+a,y+b-.05,.1,.1,0,17,'#5b3a24','#5b3a24','#4a2e1c');
 caja(x+1.45,y+1.15,.6,.8,2,15,'#A8703F','#9A6437','#7E4F2A');
 caja(x,y+1.05,2.2,1,17,3,g?'#D49B62':'#C9B9A6','#A66F3E','#8A5830');
 const q=P(x+1.6,y+1.45,20);if(!g){caja(x+.5,y+1.25,.7,.5,20,7,'#D8C3A0','#BFA680','#A68D68');return}
 const luz=e==='mal'?(Math.sin(t*6)>0?'#FF6B5E':'#8E2A24'):e==='corre'?'#7BF0D2':'#9CCBFF';
 // pantalla de costado, mirando a quien trabaja
 const a=P(x+.35,y+1.55,20);rr(a[0]-6,a[1]-3,12,4,2,'#3A4152');rr(a[0]-1.5,a[1]-9,3,8,1,'#3A4152');
 poli('#2A3040',[a[0]-13,a[1]-27],[a[0]+9,a[1]-16],[a[0]+9,a[1]+1],[a[0]-13,a[1]-10]);poli(luz,[a[0]+9,a[1]-16],[a[0]+11,a[1]-17],[a[0]+11,a[1]],[a[0]+9,a[1]+1]);bola(a[0]-2,a[1]-13,2.4,g.tipo==='awela'?'#F4B52E':g.tipo==='previa'?'#fff':g.ropa);
 const k=P(x+1.05,y+1.35,20);poli('#E9ECF2',[k[0]-12,k[1]],[k[0],k[1]-5],[k[0]+13,k[1]+1],[k[0]+1,k[1]+6]);
 if(g.tipo==='previa'){bola(q[0]+4,q[1],5.5,'#1B1B1F');bola(q[0]+4,q[1],4.7,'#fff');bola(q[0]+4,q[1]+.4,1.8,'#1B1B1F')}
 else if(g.tipo==='awela'){poli('#FFFEFA',[q[0]-4,q[1]-1],[q[0]+4,q[1]-5],[q[0]+15,q[1]+1],[q[0]+7,q[1]+5]);linea('#D21F4B',1.2,[q[0]+2,q[1]],[q[0]+7,q[1]+2]);rr(q[0]+10,q[1]-13,11,11,2,'#2447C8');c.strokeStyle='#17308F';c.lineWidth=2;c.beginPath();c.arc(q[0]+15.5,q[1]-13,3.5,Math.PI,0);c.stroke();bola(q[0]+15.5,q[1]-8,1.6,'#F4B52E')}
 else{rr(q[0],q[1]-6,7,8,2,g.ropa);rr(q[0]+9,q[1]-4,9,4,1,'#fff')}}
function pared(){const h=new Date(new Date().toLocaleString('en-US',{timeZone:'America/Santiago'})),hr=h.getHours()+h.getMinutes()/60,noche=hr<6.5||hr>=20.8,tarde=hr>=18.5&&!noche;
 poli('#E8DCC8',P(0,0),P(GX,0),P(GX,0,MU),P(0,0,MU));poli('#D8C8AF',P(0,0),P(0,GY),P(0,GY,MU),P(0,0,MU));
 poli('#2F7566',P(0,0),P(GX,0),P(GX,0,20),P(0,0,20));poli('#276356',P(0,0),P(0,GY),P(0,GY,20),P(0,0,20));
 poli('#F7F1E5',P(0,0,20),P(GX,0,20),P(GX,0,22.5),P(0,0,22.5));poli('#E7DCC7',P(0,0,20),P(0,GY,20),P(0,GY,22.5),P(0,0,22.5));
 poli('#B9A88C',P(0,0,MU),P(GX,0,MU),P(GX,-.15,MU+2),P(-.15,-.15,MU+2),P(-.15,GY,MU+2),P(0,GY,MU));
 const cielo=noche?'#1C2550':tarde?'#F2A36B':'#8FD0F2';
 for(let y=1.2;y+1.8<GY;y+=3){poli('#FFFDF6',P(0,y,30),P(0,y+1.9,30),P(0,y+1.9,64),P(0,y,64));poli(cielo,P(0,y+.12,33),P(0,y+1.78,33),P(0,y+1.78,61),P(0,y+.12,61));
  poli(noche?'#121938':tarde?'#A85F6E':'#6C9BB8',P(0,y+.12,33),P(0,y+1.78,33),P(0,y+1.78,40),P(0,y+1.3,47),P(0,y+.9,42),P(0,y+.5,50),P(0,y+.12,43));poli('#FFFDF6',P(0,y+.88,33),P(0,y+1.02,33),P(0,y+1.02,61),P(0,y+.88,61))}
 // pizarra con el estado de cada uno
 const n=gente.length,b=3.4,an=2.7;poli('#5b3a24',P(b-.08,0,32),P(b+an+.08,0,32),P(b+an+.08,0,66),P(b-.08,0,66));poli('#21473D',P(b,0,34),P(b+an,0,34),P(b+an,0,64),P(b,0,64));
 gente.slice(0,8).forEach((g,i)=>{const e=estado(g)[0],q=P(b+.3+(i%2)*1.25,0,58-Math.floor(i/2)*6.5);bola(q[0],q[1],2.2,{ok:'#6BE3A4',corre:'#FFD166',mal:'#FF6B5E'}[e]||'#8FA8A0');const u=P(b+.5+(i%2)*1.25,0,58-Math.floor(i/2)*6.5),v=P(b+1.15+(i%2)*1.25,0,58-Math.floor(i/2)*6.5);linea('#CFE3DB',1.6,u,v)});
 const r=P(7.4,0,54);bola(...r,8.5,'#5b3a24');bola(...r,7,'#fff');const am=(hr%12)/12*6.283-1.571,mm=h.getMinutes()/60*6.283-1.571;linea('#1B1B1F',1.8,r,[r[0]+Math.cos(am)*3.4,r[1]+Math.sin(am)*3.4]);linea('#1B1B1F',1.2,r,[r[0]+Math.cos(mm)*5.4,r[1]+Math.sin(mm)*5.4]);
 return noche}
function piso(){for(let i=0;i<GX;i++)for(let j=0;j<GY;j++){const a=Math.min(i+1,GX),b=Math.min(j+1,GY);poli((i+j)%2?'#C9AE8B':'#D2B997',P(i,j),P(a,j),P(a,b),P(i,b))}
 poli('#8E6E4C',P(0,GY),P(GX,GY),P(GX,GY,-7),P(0,GY,-7));poli('#775A3C',P(GX,0),P(GX,GY),P(GX,GY,-7),P(GX,0,-7))}
function cosas(t){return[
 {k:.9,d(){caja(.35,.12,1.5,.7,0,20,'#EDE6DA','#C2B8A6','#A69B88');caja(.5,.2,.6,.5,20,15,'#C3463C','#9E352D','#7E2822');const q=P(.95,.7,24);rr(q[0]-3,q[1]-4,6,5,1,'#fff');for(let i=0;i<2;i++){const u=(t*.6+i*.5)%1;c.globalAlpha=(1-u)*.5;bola(q[0]+Math.sin(u*6+i)*2,q[1]-8-u*14,1.6+u*2,'#fff')}c.globalAlpha=1;const v=P(1.5,.55,20);for(let i=0;i<3;i++)rr(v[0]-4+i*5,v[1]-5+i*1.5,4,5,1,['#fff','#F4B52E','#8FD0F2'][i])}},
 {k:2.5,d(){const q=P(2.4,.45);sombra(...q,9,4.5);rr(q[0]-7,q[1]-22,14,21,3,'#F1F4F7');rr(q[0]-6,q[1]-38,12,17,5,'#7CC4F0');rr(q[0]-4,q[1]-35,3,10,1.5,'#BFE6FB');rr(q[0]-1.5,q[1]-17,3,3,1,'#3E7CB1')}},
 {k:8.2,d(){caja(6.1,.12,1.9,.45,0,42,'#9A6437','#8A5830','#6E4424');for(let e=0;e<3;e++)for(let i=0;i<8;i++){const x=6.2+i*.21,h=8+(i*7+e*3)%4;poli(ROPA[(i+e*2)%6],P(x,.58,4+e*13),P(x+.17,.58,4+e*13),P(x+.17,.58,4+e*13+h),P(x,.58,4+e*13+h))}}},
 {k:GX+.2,d(){planta(GX-.55,.6,t)}},{k:GY,d(){planta(.5,GY-.6,t)}}]}
function planta(x,y,t){const q=P(x,y);sombra(...q,10,5);poli('#C46A45',[q[0]-7,q[1]-13],[q[0]+7,q[1]-13],[q[0]+5,q[1]],[q[0]-5,q[1]]);for(let i=0;i<7;i++){const a=-1.57+(i-3)*.42+Math.sin(t+i)*.03;linea(i%2?'#2F8A55':'#3FA968',4.5,[q[0],q[1]-13],[q[0]+Math.cos(a)*15,q[1]-15+Math.sin(a)*19])}}
function gato(t){const q=P(4.7,GY-.55);sombra(q[0],q[1],13,5);c.fillStyle='#E08A3C';c.beginPath();c.ellipse(q[0],q[1]-5,11,6+Math.sin(t*1.8)*.5,0,0,7);c.fill();bola(q[0]-9,q[1]-7,5,'#E08A3C');poli('#E08A3C',[q[0]-13,q[1]-10],[q[0]-12,q[1]-15],[q[0]-8.5,q[1]-11]);poli('#E08A3C',[q[0]-9,q[1]-11],[q[0]-5.5,q[1]-15],[q[0]-5,q[1]-9]);linea('#B9661F',1.4,[q[0]-1,q[1]-10],[q[0],q[1]-6]);linea('#B9661F',1.4,[q[0]+4,q[1]-9.5],[q[0]+5,q[1]-6]);linea('#E08A3C',3.4,[q[0]+9,q[1]-4],[q[0]+15,q[1]-5+Math.sin(t*1.3)*2.5],[q[0]+17,q[1]-9+Math.sin(t*1.3)*3]);linea('#6b3510',1,[q[0]-12,q[1]-7],[q[0]-10.5,q[1]-6.5])}
function ruta(g){const a=g.x+2.62;return[[g.x+1.05,g.y+.55],[a,g.y+.55],[a,1.45],[1.35,1.45]]}
function mueve(dt,t){
 if(!camina){prox-=dt;if(prox<0){const l=gente.filter(g=>['ok','nada'].includes(estado(g)[0]));prox=9+Math.random()*12;if(l.length){const g=l[Math.floor(Math.random()*l.length)];camina={g,r:ruta(g),i:1,s:0,v:0}}}return}
 const m=camina,g=m.g;if(m.s>0){m.s-=dt;if(m.s<=0){m.r=m.r.slice().reverse();m.i=1;m.v=1}return}
 const[a,b]=m.r[m.i],dx=a-g.px,dy=b-g.py,d=Math.hypot(dx,dy),p=dt*1.7;if(d<=p){g.px=a;g.py=b;if(++m.i>=m.r.length){if(m.v)camina=null;else m.s=5}}else{g.px+=dx/d*p;g.py+=dy/d*p}}
function dibuja(t){
 c.setTransform(K,0,0,K,0,0);c.clearRect(0,0,W,H);const noche=pared();piso();
 // alfombra
 poli('#B8574A',P(2.6,GY-1.05),P(6.6,GY-1.05),P(6.6,GY-.12),P(2.6,GY-.12));poli('#E3A08F',P(2.75,GY-.95),P(6.45,GY-.95),P(6.45,GY-.22),P(2.75,GY-.22));poli('#C96E5F',P(2.95,GY-.85),P(6.25,GY-.85),P(6.25,GY-.32),P(2.95,GY-.32));
 const L=cosas(t);L.push({k:4.7+GY-.5,d(){gato(t)}});
 for(const o of[...gente,...libres]){const g=o.id?o:null,e=g?estado(g)[0]:'',fuera=g&&camina&&camina.g===g,s=P(o.x+1.05,o.y+.55);
  L.push({k:o.x+o.y+1.35,d(){sombra(s[0],s[1]+2,12,6);rr(s[0]-1.5,s[1]-11,3,11,1,'#3A4152');rr(s[0]-11,s[1]-31,22,22,6,g?'#39435C':'#8D94A3');rr(s[0]-10,s[1]-13,20,5,2.5,g?'#2B3348':'#7B8292')}});
  if(g&&!fuera){const pose=e==='corre'?'tecla':e==='mal'?'mal':(t+g.f*2)%17<4.5?'cafe':'calma';L.push({k:o.x+o.y+1.6,d(){persona(s[0],s[1]-2,g,pose,t,true)}},{k:o.x+o.y+2.7,d(){manos(s[0],s[1]-2,g,pose,t)}},{k:99,d(){globo(s[0],s[1]-60,e,g,t)}})}
  L.push({k:o.x+o.y+2.65,d(){mesa(o,g,e,t)}});if(g&&sel===g.id)L.push({k:-1,d(){const a=.12;poli('#F4B52E88',P(o.x-a,o.y-.1),P(o.x+2.2+a,o.y-.1),P(o.x+2.2+a,o.y+2.3),P(o.x-a,o.y+2.3))}})}
 if(camina){const g=camina.g,q=P(g.px,g.py);L.push({k:g.px+g.py,d(){persona(q[0],q[1],g,camina.s>0?'cafe':'anda',t,false)}})}
 L.sort((a,b)=>a.k-b.k).forEach(o=>o.d());
 if(noche){c.save();c.globalCompositeOperation='multiply';c.fillStyle='#8C93C4';c.globalAlpha=.75;c.beginPath();[P(-.15,-.15,MU+2),P(GX,-.15,MU+2),P(GX,0,-7),P(GX,GY,-7),P(0,GY,-7),P(-.15,GY,MU+2)].forEach((q,i)=>i?c.lineTo(...q):c.moveTo(...q));c.fill();c.globalCompositeOperation='lighter';c.globalAlpha=1;
  for(const g of gente){const e=estado(g)[0],q=P(g.x+.8,g.y+1.2,24),r=c.createRadialGradient(...q,2,...q,46);r.addColorStop(0,e==='mal'?'rgba(255,90,70,.34)':e==='corre'?'rgba(110,240,200,.36)':'rgba(255,205,130,.34)');r.addColorStop(1,'rgba(0,0,0,0)');c.fillStyle=r;c.fillRect(q[0]-46,q[1]-46,92,92)}c.restore()}
}
let fin=false,ult=0,ve=true;new IntersectionObserver(e=>ve=e[0].isIntersecting).observe(cv);
function ciclo(n){if(fin)return;requestAnimationFrame(ciclo);if(!ve||document.hidden||quieto.matches||n-ult<32)return;const dt=Math.min(.1,(n-ult)/1000);ult=n;const t=(n-t0)/1000;mueve(dt,t);dibuja(t)}
new ResizeObserver(mide).observe(cv);requestAnimationFrame(ciclo);
return{estado:x=>estado({id:x,p:TODOS().find(q=>q.id===x)||{}})[0],elige,get sel(){return sel},para(){fin=true},arma(){if(sel&&!TODOS().some(p=>p.id===sel))sel=null;arma();muestra()},prueba(x){prox=x}}})();
// ---- Oficina 3D
let Ofi3={};
(async()=>{let T;for(const u of['https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.module.min.js','https://cdnjs.cloudflare.com/ajax/libs/three.js/0.160.0/three.module.min.js'])try{T=await import(u);break}catch{}
if(!T)return;const caja=$('casa'),cv=$('ofi3'),et=$('etiq3'),quieto=matchMedia('(prefers-reduced-motion:reduce)').matches;let R;
try{R=new T.WebGLRenderer({canvas:cv,antialias:true,powerPreference:'low-power'})}catch{return}
const V=(x,y,z)=>new T.Vector3(x,y,z),sc=new T.Scene(),cam=new T.PerspectiveCamera(30,1,1,220);R.shadowMap.enabled=true;R.shadowMap.type=T.PCFSoftShadowMap;
const ce=new T.Group(),tl=new T.Group();sc.add(ce,tl);let dest=ce;let TAB=null;const mats={},M=(c,o={})=>mats[c+JSON.stringify(o)]||=new T.MeshLambertMaterial({color:c,...o}),LUZ=[];
const mete=(g,m,x,y,z,p=dest,s=1)=>{const o=new T.Mesh(g,typeof m==='string'?M(m):m);o.position.set(x,y,z);o.castShadow=!!s;o.receiveShadow=true;p.add(o);return o};
const B=(w,h,d,m,x,y,z,p,s)=>mete(new T.BoxGeometry(w,h,d),m,x,y+h/2,z,p,s),C=(a,b,h,m,x,y,z,p,s,n=20)=>mete(new T.CylinderGeometry(a,b,h,n),m,x,y+h/2,z,p,s),S=(r,m,x,y,z,p,s,n=18)=>mete(new T.SphereGeometry(r,n,Math.round(n*.7)),m,x,y,z,p,s);
const brillo=c=>new T.MeshBasicMaterial({color:c}),tex=(w,h,f,rx=0,ry=0)=>{const k=document.createElement('canvas');k.width=w;k.height=h;f(k.getContext('2d'),w,h);const t=new T.CanvasTexture(k);t.colorSpace=T.SRGBColorSpace;t.anisotropy=4;if(rx){t.wrapS=t.wrapT=T.RepeatWrapping;t.repeat.set(rx,ry)}return t};
const suelo=(w,d,t,x,z,y=.02)=>mete(new T.BoxGeometry(w,.04,d),new T.MeshLambertMaterial({map:t}),x,y,z,dest,0);
const tablas=(a,b)=>(c,w,h)=>{c.fillStyle=a;c.fillRect(0,0,w,h);for(let i=0;i<4;i++){c.fillStyle=i%2?b:a;c.fillRect(0,i*h/4,w,h/4);c.fillStyle='rgba(0,0,0,.16)';c.fillRect(0,i*h/4,w,2);c.fillRect((i*97)%w,i*h/4,2,h/4)}};
// base y pisos
B(26.05,.5,21,'#232a52',-1.475,-.5,0,dest,0);suelo(25.05,20,tex(256,256,(c,w,h)=>{c.fillStyle='#8c8fae';c.fillRect(0,0,w,h);c.strokeStyle='#7d80a1';c.lineWidth=3;c.strokeRect(0,0,w,h)},16,10),-1.475,0,0);
suelo(8,6.6,tex(256,256,(c,w,h)=>{c.fillStyle='#b98579';c.fillRect(0,0,w,h);c.fillStyle='#c4938700';for(const[x,y]of[[64,64],[192,192]]){for(let i=0;i<5;i++){c.fillStyle='#d9a79b';c.beginPath();c.arc(x+Math.cos(i*1.257)*17,y+Math.sin(i*1.257)*17,12,0,7);c.fill()}c.fillStyle='#f0c36a';c.beginPath();c.arc(x,y,9,0,7);c.fill()}},4,3.3),-9.7,-6.4);
suelo(8,6.9,tex(512,440,(c,w,h)=>{for(let i=0;i<8;i++){c.fillStyle=i%2?'#3a8f58':'#33824f';c.fillRect(i*w/8,0,w/8,h)}c.strokeStyle='#e8fff0';c.lineWidth=5;c.strokeRect(18,18,w-36,h-36);c.beginPath();c.moveTo(w/2,18);c.lineTo(w/2,h-18);c.stroke();c.beginPath();c.arc(w/2,h/2,62,0,7);c.stroke();c.strokeRect(18,h/2-85,75,170);c.strokeRect(w-93,h/2-85,75,170)}),-9.7,6.1);
suelo(7.25,5.45,tex(256,256,(c,w,h)=>{c.fillStyle='#b98579';c.fillRect(0,0,w,h);for(const[x,y]of[[64,64],[192,192]]){for(let i=0;i<5;i++){c.fillStyle='#d9a79b';c.beginPath();c.arc(x+Math.cos(i*1.257)*17,y+Math.sin(i*1.257)*17,12,0,7);c.fill()}c.fillStyle='#f0c36a';c.beginPath();c.arc(x,y,9,0,7);c.fill()}},3.6,2.7),-2.08,-6.97);suelo(6.3,5.6,tex(256,256,tablas('#a67c5b','#9c7352'),3,3),7.8,.8);suelo(6.3,4.7,tex(256,256,(c,w,h)=>{c.fillStyle='#3f8a5c';c.fillRect(0,0,w,h);for(let i=0;i<240;i++){c.fillStyle=i%2?'#4a9a68':'#377d52';c.fillRect((i*53)%w,(i*97)%h,7,7)}},3,2),7.8,6.6);suelo(9.25,5.8,tex(256,256,(c,w,h)=>{c.fillStyle='#5b3826';c.fillRect(0,0,w,h);const L=64,A=16;for(let y=-1;y<9;y++)for(let x=-1;x<5;x++){for(const k of[0,1]){c.save();c.translate(x*64+k*32+(y%2)*0,y*32);c.rotate(k?-.785:.785);c.fillStyle=['#6b432d','#613c28','#754a32','#573523'][(x*3+y*5+k*2+40)%4];c.fillRect(0,0,L*.72,A);c.strokeStyle='#3d2417';c.lineWidth=1.4;c.strokeRect(0,0,L*.72,A);c.restore()}}},3.4,2.2),6.33,-6.8);
// paredes de atras con ventanas a la ciudad y la cordillera
const PA='#d9dcf0';B(25.2,3.3,.3,PA,-1.55,0,-10.1);B(.3,3.3,20,PA,-14.1,0,0);B(25.2,.5,.34,'#2c4bc4',-1.55,0,-10.08,dest,0);B(.34,.5,20,'#2c4bc4',-14.08,0,0,dest,0);B(25.5,.12,.45,'#f4f5ff',-1.55,3.3,-10.1);B(.45,.12,20.2,'#f4f5ff',-14.1,3.3,0);
const vis=n=>tex(320,170,(c,w,h)=>{const g=c.createLinearGradient(0,0,0,h);n?(g.addColorStop(0,'#0c1238'),g.addColorStop(1,'#33306e')):(g.addColorStop(0,'#7cc6f2'),g.addColorStop(1,'#dff2fb'));c.fillStyle=g;c.fillRect(0,0,w,h);c.fillStyle=n?'#4a5291':'#8aa6bf';c.beginPath();c.moveTo(0,110);[[40,60],[75,88],[120,38],[165,82],[215,48],[260,86],[300,58],[320,80]].forEach(p=>c.lineTo(...p));c.lineTo(w,h);c.lineTo(0,h);c.fill();c.fillStyle=n?'#c9d2ff':'#fff';for(const[x,y]of[[40,60],[120,38],[215,48],[300,58]]){c.beginPath();c.moveTo(x,y);c.lineTo(x+13,y+14);c.lineTo(x+4,y+11);c.lineTo(x-4,y+16);c.lineTo(x-12,y+13);c.fill()}for(let i=0;i<13;i++){const a=34+(i*37)%46,x=i*25;c.fillStyle=n?'#161b40':'#6b7fa0';c.fillRect(x,h-a,21,a);for(let y=h-a+6;y<h-4;y+=9)for(let k=3;k<18;k+=6){if((x+y*3+k*7)%5<2){c.fillStyle=n?'#ffd37a':'#d6e6f2';c.fillRect(x+k,y,3,4)}}}});
const vN=vis(1),vD=vis(0),mV=new T.MeshBasicMaterial({map:vN});const ventana=(x,z,g)=>{const o=new T.Group();o.position.set(x,1.05,z);o.rotation.y=g;dest.add(o);B(3,1.7,.08,'#20264d',0,-.05,0,o,0);const m=mete(new T.PlaneGeometry(2.8,1.5),mV,0,.8,.06,o,0);m.receiveShadow=false;B(.06,1.5,.05,'#20264d',0,.05,.07,o,0)};
for(const x of[-11.5])ventana(x,-9.92,0);for(const z of[-6.5,0,6.2])ventana(-13.92,z,Math.PI/2);
// zonas: vidrio bajo y borde de neon
const vid=new T.MeshLambertMaterial({color:'#b9c8ff',transparent:true,opacity:.13,depthWrite:false}),MC='#4b5280';
const vidrio=(x1,z1,x2,z2,h=1.5)=>{const L=Math.hypot(x2-x1,z2-z1),o=new T.Group();o.position.set((x1+x2)/2,0,(z1+z2)/2);o.rotation.y=-Math.atan2(z2-z1,x2-x1);dest.add(o);const m=B(L,h,.04,vid,0,0,0,o,0);m.receiveShadow=false;B(L,.05,.07,MC,0,h,0,o,0);const n=Math.max(1,Math.round(L/2));for(let i=0;i<=n;i++)B(.05,h,.05,MC,-L/2+i*L/n,0,0,o,0)};
const neon=(x,z,w,d,c)=>{const m=brillo(c);for(const s of[-1,1]){B(w,.05,.08,m,x,.04,z+s*d/2,dest,0);B(.08,.05,d,m,x+s*w/2,.04,z,dest,0)}};
{const m=brillo('#ff8fb4'),P=[[-13.7,-9.7],[1.55,-9.7],[1.55,-4.25],[-5.7,-4.25],[-5.7,-3.1],[-13.7,-3.1]];P.forEach((a,i)=>{const b=P[(i+1)%6];B(Math.abs(b[0]-a[0])||.08,.05,Math.abs(b[1]-a[1])||.08,m,(a[0]+b[0])/2,.04,(a[1]+b[1])/2,dest,0)})}neon(-9.7,6.1,8,6.9,'#7dffb0');neon(7.8,.8,6.3,5.6,'#ffb066');neon(7.8,6.6,6.3,4.7,'#7dffb0');neon(6.33,-6.8,9.25,5.8,'#f0c36a');
vidrio(-5.7,-4.25,-5.7,-3.1);vidrio(-13.7,-3.1,-8,-3.1);vidrio(-13.7,2.65,-5.7,2.65,1);vidrio(-5.7,2.65,-5.7,4.3,1);vidrio(-5.7,6.2,-5.7,9.55,1);vidrio(-4.4,-4.25,-1.8,-4.25);vidrio(.4,-4.25,1.5,-4.25);vidrio(4.7,-2.1,4.7,1);vidrio(4.7,4.2,4.7,9.5);
// muebles
const planta=(x,z,k=1)=>{const o=new T.Group();o.position.set(x,0,z);o.scale.setScalar(k);dest.add(o);C(.24,.18,.36,'#e9e6f2',0,0,0,o);[[0,.75,0,.32],[.14,1.05,.05,.25],[-.12,1.25,-.03,.2]].forEach(([a,b,c,r],i)=>S(r,i%2?'#4d9a78':'#3d8567',a,b,c,o,1,9))};
const lampara=(x,z,y=2.1,c='#ffdc9a',f=9)=>{C(.012,.012,.7,'#aab2e6',x,y+.25,z,dest,0,6);C(.1,.34,.28,'#ffc24b',x,y,z,dest,0,18);C(.3,.3,.03,brillo('#fff0c8'),x,y-.03,z,dest,0,18);const m=new T.Mesh(new T.CircleGeometry(1.5,28),new T.MeshBasicMaterial({map:halo,transparent:true,color:c,depthWrite:false,blending:T.AdditiveBlending}));m.rotation.x=-Math.PI/2;m.position.set(x,.075,z);dest.add(m);LUZ.push(m)};
const halo=tex(128,128,(c,w)=>{const g=c.createRadialGradient(w/2,w/2,2,w/2,w/2,w/2);g.addColorStop(0,'rgba(255,255,255,.75)');g.addColorStop(1,'rgba(255,255,255,0)');c.fillStyle=g;c.fillRect(0,0,w,w)});
const silla=(x,z,g,c='#2c4bc4')=>{const o=new T.Group();o.position.set(x,0,z);o.rotation.y=g;dest.add(o);C(.26,.3,.05,'#1b2040',0,.03,0,o,1,10);C(.04,.04,.4,'#1b2040',0,.06,0,o,0,8);B(.56,.09,.54,c,0,.45,0,o);B(.54,.55,.08,c,0,.56,-.28,o);return o};
const fuego=[];
function escritorio(x,z,c,usado){const o=new T.Group();o.position.set(x,0,z);dest.add(o);const t=usado?'#f3efe8':'#aeb0c9';B(2.1,.08,.95,t,0,.72,0,o);for(const a of[-.98,.98])B(.07,.72,.85,'#2a3160',a,0,0,o);B(1.9,.4,.05,usado?c:'#8286aa',0,.3,.42,o);
 if(!usado){B(.55,.32,.4,'#c9a77c',.2,.8,0,o);B(.56,.03,.1,'#e6d2b0',.2,1.12,0,o,0);return o}
 const p=new T.Group();p.position.set(-.5,.8,.12);p.rotation.y=.5;o.add(p);C(.14,.16,.03,'#2a3160',0,0,0,p,0,12);B(.05,.2,.05,'#2a3160',0,.02,0,p,0);B(.86,.5,.05,'#1d2348',0,.18,0,p);const m=brillo('#8fd0ff');mete(new T.PlaneGeometry(.78,.42),m,0,.43,-.03,p,0).rotation.y=Math.PI;{const k=document.createElement('canvas');k.width=300;k.height=172;const tx=new T.CanvasTexture(k);tx.colorSpace=T.SRGBColorSpace;const q=mete(new T.PlaneGeometry(.8,.44),new T.MeshBasicMaterial({map:tx}),0,.43,.03,p,0);q.receiveShadow=false;o.userData.scr={k,tx,q,c,s:''}};
 B(.55,.03,.2,'#fff',.1,.8,-.24,o,0);C(.02,.02,.42,'#2a3160',.85,.8,.15,o,0,6);C(.07,.15,.14,c,.85,1.18,.15,o,0,12);S(.055,brillo('#fff0c8'),.85,1.19,.15,o,0,8);const h=new T.Mesh(new T.PlaneGeometry(1.9,.9),new T.MeshBasicMaterial({map:halo,transparent:true,color:'#ffd48a',depthWrite:false,blending:T.AdditiveBlending}));h.rotation.x=-Math.PI/2;h.position.set(.25,.812,0);o.add(h);LUZ.push(h);o.userData.pan=m;return o}
// zona Awela
const est=(x,z,g,f)=>{const o=new T.Group();o.position.set(x,0,z);o.rotation.y=g;dest.add(o);B(2.6,2,.08,'#6b4632',0,0,-.2,o);for(const a of[-1.3,1.3])B(.07,2,.45,'#7d533b',a,0,0,o);for(let i=0;i<4;i++){B(2.6,.06,.45,'#8d6045',0,i*.62+.08,0,o);if(i<3)f(o,i*.62+.14)}return o};
const CO=['#e2566f','#ffc24b','#3aa99b','#5a78f0','#f39ab8','#fff3df'];est(-12.2,-9.45,0,(o,y)=>{for(let i=0;i<6;i++){const h=.22+((i*5)%3)*.08;i%2?C(.13,.13,h,CO[(i+Math.round(y*7))%6],-1.05+i*.42,y,.03,o,0,12):B(.3,h,.28,CO[(i+Math.round(y*7))%6],-1.05+i*.42,y,.03,o,0)}});
est(-9.2,-9.45,0,(o,y)=>{for(let i=0;i<5;i++)B(.34,.3-(i%2)*.08,.3,CO[(i*2+Math.round(y*5))%6],-.95+i*.47,y,.03,o,0)});
{const o=new T.Group();o.position.set(-12.4,0,-4.6);o.rotation.y=.9;dest.add(o);B(1.5,.45,1.1,'#1f8a7a',0,.12,0,o);B(1.5,1.1,.28,'#1f8a7a',0,.4,-.5,o);for(const a of[-.8,.8])B(.28,.8,1.15,'#1a7466',a,.1,0,o);B(.7,.4,.18,'#ffc24b',0,.6,-.28,o)}
C(.5,.5,.06,'#8d6045',-10.9,.5,-4.2);C(.05,.2,.5,'#8d6045',-10.9,0,-4.2);C(.09,.07,.12,'#fff',-10.9,.56,-4.2,dest,0,12);
// zona Previa: arco y pelota
{const o=new T.Group();o.position.set(-13,0,6.1);o.rotation.y=Math.PI/2;dest.add(o);for(const a of[-1.2,1.2])C(.05,.05,1.5,'#fff',a,0,0,o,1,8);const t=C(.05,.05,2.45,'#fff',0,0,0,o,1,8);t.rotation.z=Math.PI/2;t.position.set(0,1.5,0);const red=new T.Mesh(new T.PlaneGeometry(2.4,1.65,12,8),new T.MeshBasicMaterial({color:'#dfe6ff',wireframe:true,transparent:true,opacity:.35}));red.position.set(0,.72,-.35);red.rotation.x=.45;o.add(red)}
const pelota=new T.Group();dest.add(pelota);S(.2,'#fff',0,0,0,pelota,1,14);for(const[a,b,c]of[[0,1,0],[0,-1,0],[1,.3,0],[-1,.3,0],[0,.3,1],[0,.3,-1]]){const v=V(a,b,c).normalize().multiplyScalar(.155);S(.07,'#1d2348',v.x,v.y,v.z,pelota,0,8)}
// reuniones
// cafeteria y sillones
{const d_=dest,g_=new T.Group();g_.position.set(0.2,0,7.7);d_.add(g_);dest=g_;
B(4.2,1,.8,'#5d3f2f',7.4,0,-8.9);B(4.4,.08,1,'#f3efe8',7.4,1,-8.9);B(.8,.7,.55,'#d2443f',6.2,1.08,-9);C(.2,.16,.4,'#ffd9a0',8.7,1.08,-8.9,dest,1,12);for(let i=0;i<4;i++)C(.08,.06,.12,['#fff','#ffc24b','#5a78f0','#f39ab8'][i],7+i*.3,1.08,-8.75,dest,0,10);
for(const[x,z,g,w]of[[10.15,-6.5,-Math.PI/2,2.6]]){const o=new T.Group();o.position.set(x,0,z);o.rotation.y=g;dest.add(o);B(w,.42,.95,'#6d76b8',0,.08,0,o);B(w,.8,.25,'#5f68a8',0,.3,-.42,o);for(const s of[-1,1])B(.24,.65,.95,'#5f68a8',s*w/2,.08,0,o)}
B(.8,.08,1.2,'#a8703f',8.8,.4,-6.5);C(.06,.06,.4,'#2a3160',8.8,0,-6.5);for(const[x,z]of[[7.7,-5.6],[8.7,-5.15]]){const m=S(.42,'#f0743e',x,.28,z);m.scale.y=.68}
dest=d_}
// tu oficina
const DX=-2.95,luz_=new T.Group();luz_.position.x=DX;dest.add(luz_);const vuelta=dest;dest=luz_;
const ORO='#d8a84a',NOG='#4a2c1d',VER='#12453a',CUE='#a4562b',MAR=new T.MeshLambertMaterial({map:tex(256,256,(c,w,h)=>{c.fillStyle='#f4f1ec';c.fillRect(0,0,w,h);for(let i=0;i<9;i++){c.strokeStyle=i%3?'#d3cdc4':'#c9a96a';c.lineWidth=i%3?2.4:1.2;c.beginPath();let x=(i*71)%w,y=0;c.moveTo(x,y);while(y<h){x+=((i*37+y*13)%41)-18;y+=22;c.lineTo(x,y)}c.stroke()}})}),peces=[];
const sillon=(x,z,g,w)=>{const o=new T.Group();o.position.set(x,0,z);o.rotation.y=g;dest.add(o);B(w,.3,.95,CUE,0,.14,0,o);for(let i=0,n=Math.max(1,Math.round(w/.95));i<n;i++)B(w/n-.05,.14,.8,'#b9683a',-w/2+(i+.5)*w/n,.42,.06,o);B(w,.72,.24,CUE,0,.32,-.42,o);for(let i=0;i<Math.round(w*4);i++)for(const y of[.68,.88])S(.022,'#7d3d1b',-w/2+.12+i*.25,y,-.295,o,0,6);for(const a of[-1,1]){B(.22,.58,.95,CUE,a*(w/2+.06),.1,0,o);const m=C(.13,.13,.95,'#b9683a',a*(w/2+.06),0,0,o,1,14);m.rotation.x=1.57;m.position.y=.7;for(const b of[-.38,.38])C(.035,.025,.14,ORO,a*(w/2),0,b,o,0,8)}return o};
{const X=9.28;
 // muro con paneles, luz y ventanal
 B(9.2,3.1,.08,VER,X,0,-9.9,dest,0);for(let i=0;i<=8;i++)B(.035,2.9,.05,ORO,4.75+i*1.132,.1,-9.84,dest,0);B(9.2,.05,.07,brillo('#ffe2a0'),X,3.02,-9.82,dest,0);B(9.2,.14,.07,ORO,X,0,-9.83,dest,0);
 {const o=new T.Group();o.position.set(11.95,1.02,-9.78);dest.add(o);B(3.5,1.94,.06,ORO,0,-.07,0,o,0);const m=mete(new T.PlaneGeometry(3.32,1.8),mV,0,.9,.045,o,0);m.receiveShadow=false;for(const a of[-.56,.56])B(.04,1.8,.03,ORO,a,0,.06,o,0)}
 // vidrio con marco dorado y entrada
 const vi=(x1,z1,x2,z2)=>{const L=Math.hypot(x2-x1,z2-z1),o=new T.Group();o.position.set((x1+x2)/2,0,(z1+z2)/2);o.rotation.y=-Math.atan2(z2-z1,x2-x1);dest.add(o);B(L,1.25,.04,vid,0,.12,0,o,0).receiveShadow=false;B(L,.12,.12,NOG,0,0,0,o,0);B(L,.05,.08,ORO,0,1.37,0,o,0);const n=Math.max(1,Math.round(L/1.5));for(let i=0;i<=n;i++)B(.05,1.4,.06,ORO,-L/2+i*L/n,0,0,o,0)};vi(4.68,-9.7,4.68,-3.9);vi(4.68,-3.9,6.3,-3.9);vi(8.1,-3.9,13.88,-3.9);
 for(const a of[6.2,8.2]){B(.34,.7,.34,MAR,a,0,-3.9);B(.38,.04,.38,ORO,a,.7,-3.9,dest,0);S(.24,'#2f7a55',a,.92,-3.9,dest,1,12)}
 // living para reuniones
 {const m=C(1.95,1.95,.02,'#efe3cf',6.75,.04,-7.1,dest,0,44);m.scale.z=.92;const q=mete(new T.RingGeometry(1.68,1.76,48),brillo('#c9973f'),6.75,.068,-7.1,dest,0);q.rotation.x=-1.57;q.scale.y=.92}
 sillon(5.35,-7.1,Math.PI/2,2.3);sillon(8.35,-7.1,-Math.PI/2,.95);
 {const m=C(.58,.58,.06,MAR,6.8,.42,-7.1,dest,1,32);C(.6,.6,.025,ORO,6.8,.4,-7.1,dest,0,32);for(let i=0;i<3;i++)C(.025,.025,.4,ORO,6.8+Math.cos(i*2.1)*.38,0,-7.1+Math.sin(i*2.1)*.38,dest,0,8);B(.34,.04,.24,'#17323a',6.65,.48,-7,dest,0);for(const[a,b]of[[7,-7.35],[6.95,-6.85]])C(.055,.045,.09,'#fff',a,.48,b,dest,0,12)}
 // alfombra del escritorio
 B(4,.02,2.9,ORO,10.95,.04,-6.75,dest,0);B(3.86,.02,2.76,'#1c5546',10.95,.05,-6.75,dest,0);
 // mueble bajo la ventana con premios y cafetera
 B(3.4,.72,.5,NOG,11.95,.06,-9.45);B(3.5,.05,.56,MAR,11.95,.78,-9.45);for(let i=0;i<4;i++){B(.8,.56,.02,'#5d3926',10.68+i*.85,.14,-9.19,dest,0);B(.22,.025,.03,ORO,10.68+i*.85,.42,-9.17,dest,0)}
 for(const[a,k]of[[10.6,1],[11,.75]]){C(.09*k,.13*k,.06,NOG,a,.83,-9.45,dest,0,12);C(.02,.05*k,.2*k,ORO,a,.88,-9.45,dest,0,10);C(.13*k,.05*k,.2*k,ORO,a,.88+.18*k,-9.45,dest,0,14)}
 {const m=S(.2,'#2d6d8f',11.75,1.1,-9.45,dest,1,16);C(.1,.12,.06,ORO,11.75,.83,-9.45,dest,0,14);const a=mete(new T.TorusGeometry(.225,.012,8,28),ORO,11.75,1.1,-9.45,dest,0)}B(.4,.4,.34,'#22252d',12.55,.83,-9.45);B(.3,.05,.02,brillo('#ffdf9a'),12.55,1.12,-9.27,dest,0);for(const a of[12.95,13.12,13.29])C(.045,.045,.26,['#7a3b1c','#c98a3a','#2f5e4c'][Math.round((a-12.95)/.17)],a,.83,-9.45,dest,0,10);
 // acuario
 B(.62,.42,2.5,NOG,13.45,0,-7.35);B(.62,.04,2.5,ORO,13.45,.42,-7.35,dest,0);const ag=B(.52,.62,2.36,new T.MeshLambertMaterial({color:'#3fb5e6',emissive:'#1475a8',emissiveIntensity:.8,transparent:true,opacity:.42,depthWrite:false}),13.45,.46,-7.35,dest,0);B(.5,.05,2.34,'#e8d3a2',13.45,.47,-7.35,dest,0);for(const a of[-.29,.29])B(.04,.04,2.5,ORO,13.45+a,1.08,-7.35,dest,0);for(const b of[-1.23,1.23]){B(.62,.04,.04,ORO,13.45,1.08,-7.35+b,dest,0);for(const a of[-.29,.29])B(.035,.64,.035,ORO,13.45+a,.46,-7.35+b,dest,0)}for(let i=0;i<5;i++)C(.02,.03,.2+i%3*.09,'#3fa868',13.35+i%2*.18,.5,-8.3+i*.48,dest,0,6);
 for(let i=0;i<6;i++){const o=new T.Group();dest.add(o);const k=['#ff8a3c','#ffd34d','#ff5f7a'][i%3],m=S(.06,k,0,0,0,o,0,10);m.scale.set(.55,.8,1.35);const c=mete(new T.ConeGeometry(.045,.07,8),k,0,0,-.1,o,0);c.rotation.x=1.57;peces.push(o)}
 // lampara de anillos
 for(const[q,y]of[[.62,2.75],[.38,2.52]]){const m=mete(new T.TorusGeometry(q,.03,8,48),ORO,8.9,y,-5.1,dest,0);m.rotation.x=1.57;for(let i=0;i<Math.round(q*15);i++){const a=i/Math.round(q*15)*6.283;S(.05,brillo('#fff0c8'),8.9+Math.cos(a)*q,y-.05,-5.1+Math.sin(a)*q,dest,0,8)}}for(let i=0;i<3;i++)C(.008,.008,.75,ORO,8.9+Math.cos(i*2.1)*.38,2.52,-5.1+Math.sin(i*2.1)*.38,dest,0,5);
 for(const[x,z]of[[6.8,-7.1],[11,-6]]){const m=new T.Mesh(new T.CircleGeometry(2,28),new T.MeshBasicMaterial({map:halo,transparent:true,color:'#8a6a3a',depthWrite:false,blending:T.AdditiveBlending}));m.rotation.x=-Math.PI/2;m.position.set(x,.085,z);dest.add(m);LUZ.push(m)}
}
dest=vuelta;
// escritorio y silla de la persona
function escYo(x,z){const o=new T.Group();o.position.set(x,0,z);dest.add(o);B(3.5,.09,1.25,NOG,0,.72,0,o);B(3.54,.03,1.29,ORO,0,.7,0,o,0);B(1.5,.015,.7,VER,0,.81,-.2,o,0);for(const a of[-1.4,1.4])B(.62,.7,1.05,NOG,a,0,0,o);B(2.3,.56,.06,VER,0,.14,.46,o);for(const a of[-1.02,-.34,.34,1.02])B(.025,.56,.02,ORO,a,.14,.5,o,0);for(const a of[-1.4,1.4]){B(.5,.56,.02,VER,a,.08,.535,o,0);B(.03,.16,.03,ORO,a,.3,.55,o,0)}B(3.4,.05,.03,ORO,0,.02,.54,o,0);
 const p=new T.Group();p.position.set(-.85,.81,.1);p.rotation.y=.16;o.add(p);B(.5,.02,.24,ORO,0,0,0,p,0);B(.06,.2,.05,ORO,0,.02,-.02,p,0);B(1.36,.8,.05,'#14171d',0,.16,0,p);const pan=brillo('#8fd0ff');mete(new T.PlaneGeometry(1.26,.7),pan,0,.56,-.03,p,0).rotation.y=Math.PI;const k=document.createElement('canvas');k.width=600;k.height=344;const tx=new T.CanvasTexture(k);tx.colorSpace=T.SRGBColorSpace;const q=mete(new T.PlaneGeometry(1.28,.72),new T.MeshBasicMaterial({map:tx}),0,.56,.03,p,0);q.receiveShadow=false;o.userData.scr={k,tx,q,c:'#8a6420',s:''};o.userData.pan=pan;
 B(.6,.03,.2,'#fff',0,.82,-.32,o,0);B(.5,.1,.08,ORO,.1,.81,.45,o,0);C(.09,.11,.03,ORO,1.5,.81,.2,o,0,14);C(.014,.014,.42,ORO,1.5,.82,.2,o,0,6);S(.13,brillo('#ffe9b8'),1.5,1.3,.2,o,0,14).scale.y=.7;return o}
function sillaYo(x,z){const o=new T.Group();o.position.set(x,0,z);dest.add(o);C(.3,.34,.05,ORO,0,.03,0,o,1,12);C(.045,.045,.36,ORO,0,.07,0,o,0,8);B(.66,.13,.62,CUE,0,.42,0,o);B(.66,.98,.13,CUE,0,.52,-.33,o);B(.56,.2,.16,'#b9683a',0,1.28,-.32,o);for(const a of[-.36,.36]){B(.07,.05,.46,ORO,a,.72,-.04,o);B(.05,.26,.05,ORO,a,.48,.1,o,0)}return o}

// patio
suelo(7.6,5.5,tex(256,256,(c,w,h)=>{c.fillStyle='#3f8a5c';c.fillRect(0,0,w,h);for(let i=0;i<240;i++){c.fillStyle=i%2?'#4a9a68':'#377d52';c.fillRect((i*53)%w,(i*97)%h,7,7)}},3,2),-.4,.1,.03);
C(.16,.24,1.4,'#7d533b',-2.6,0,-1);[[0,2,0,1],[.7,1.7,.2,.65],[-.6,1.8,.3,.7],[.1,2.6,-.1,.7]].forEach(([a,b,c,r],i)=>S(r,i%2?'#3f9a66':'#368a59',-2.6+a,b,-1+c,dest,1,10));
C(1.15,1.25,.35,'#c9cdea',1.3,0,-.3,dest,1,28);const agua=C(1,1,.03,new T.MeshLambertMaterial({color:'#58b8ff',emissive:'#1a5fa8'}),1.3,.34,-.3,dest,0,28);C(.12,.2,.8,'#c9cdea',1.3,.3,-.3);C(.45,.15,.14,'#c9cdea',1.3,1,-.3);const gotas=[...Array(14)].map((_,i)=>S(.055,brillo('#bfe6ff'),0,0,0,dest,0,6));
const banco=(x,z)=>{B(1.7,.08,.5,'#a8703f',x,.42,z);for(const a of[-.7,.7])B(.08,.42,.45,'#2a3160',x+a,0,z);B(1.7,.4,.07,'#a8703f',x,.62,z-.25)};banco(-1.2,2.1);for(const[x,z,k]of[[10.3,8.2,.7],[5.3,5,.6]]){C(.14*k,.2*k,1.2*k,'#7d533b',x,0,z);S(.95*k,'#3f9a66',x,1.75*k,z);S(.6*k,'#368a59',x+.5*k,1.4*k,z+.25)}B(2.9,.09,1.6,'#2f6fb0',7.8,.76,6.6);B(.03,.16,1.7,'#fff',7.8,.85,6.6);for(const a of[-1.2,1.2])for(const b of[-.6,.6])B(.08,.76,.08,'#2a3160',7.8+a,0,6.6+b);
// La Central: holograma
B(7,.12,4.8,'#101738',-.6,0,6.9,dest,0);{const g=new T.GridHelper(1,14,'#2fd6e6','#1c5f86');g.scale.set(7,1,4.8);g.position.set(-.6,.13,6.9);dest.add(g)}neon(-.6,6.9,7,4.8,'#38f0ff');C(1.1,1.35,.3,'#1a2456',-.6,.12,6.9,dest,1,32);const aro=(r,y)=>{const m=new T.Mesh(new T.TorusGeometry(r,.035,8,48),brillo('#5ff5ff'));m.rotation.x=Math.PI/2;m.position.set(-.6,y,6.9);dest.add(m);return m},aros=[aro(1.05,.45),aro(1.6,.16),aro(.85,1)];
const holo=new T.Group();holo.position.set(-.6,1.75,6.9);dest.add(holo);holo.add(new T.Mesh(new T.IcosahedronGeometry(.75,1),new T.MeshBasicMaterial({color:'#6ff7ff',wireframe:true,transparent:true,opacity:.75})),new T.Mesh(new T.IcosahedronGeometry(.42,0),new T.MeshBasicMaterial({color:'#bffcff',transparent:true,opacity:.55})));{const m=new T.Mesh(new T.CylinderGeometry(.9,1.05,1.6,32,1,true),new T.MeshBasicMaterial({color:'#38f0ff',transparent:true,opacity:.09,side:2,depthWrite:false}));m.position.set(-.6,1.2,6.9);dest.add(m)}
for(const x of[-3.6,2.4]){B(.5,1.5,.9,'#141c46',x,.12,6.9);for(let i=0;i<5;i++)B(.52,.04,.6,brillo(i%2?'#38f0ff':'#7a8cff'),x,.4+i*.25,6.9,dest,0)}
[[-13.2,-9.3],[-6.3,-9.2],[-6.4,-3.8,.8],[-13.2,1.7],[10.5,4.8,.8],[-6.3,9.1],[-13.2,9.1],[4,9.2,.9],[2.9,2.3,.8],[-4.6,-2.4,.7]].forEach(p=>planta(...p));
for(const[x,z]of[[-10.9,-4.4],[-.6,-6.8],[9,1.2],[-1.2,2.4],[7.8,6.6],[-3.4,-6.3]])lampara(x,z,z===2.4?2.6:2.1);
// pantallas en la pared
const pant=(x,y,z,w,h,g,px=512)=>{const k=document.createElement('canvas');k.width=px;k.height=Math.round(px*h/w);const t=new T.CanvasTexture(k);t.colorSpace=T.SRGBColorSpace;const o=new T.Group();o.position.set(x,y,z);o.rotation.y=g;dest.add(o);B(w+.14,h+.14,.08,'#161c40',0,-h/2-.07,0,o,0);const pl=mete(new T.PlaneGeometry(w,h),new T.MeshBasicMaterial({map:t}),0,0,.06,o,0);if(px>999)TAB=pl;const fn=f=>{const c=k.getContext('2d');c.fillStyle='#152059';c.fillRect(0,0,k.width,k.height);f(c,k.width,k.height);t.needsUpdate=true};fn.m=pl;return fn};
const pEst=pant(-1.5,1.95,-9.9,5.4,2,0),kiosko=(X,Z,g,col)=>{const o=new T.Group();o.position.set(X,0,Z);o.rotation.y=g;dest.add(o);C(.3,.34,.05,'#1b1e26',0,0,0,o,1,28);C(.31,.31,.012,brillo(col),0,.05,0,o,0,28);const po=B(.13,1,.07,'#d5d8de',0,.05,-.04,o);po.rotation.x=.06;const t=new T.Group();t.position.set(0,1.22,.05);t.rotation.x=-.62;o.add(t);
 const W=.74,H=.98,q=.075,f=(w,h,q)=>{const s=new T.Shape(),x=-w/2,y=-h/2;s.moveTo(x+q,y);s.lineTo(x+w-q,y);s.quadraticCurveTo(x+w,y,x+w,y+q);s.lineTo(x+w,y+h-q);s.quadraticCurveTo(x+w,y+h,x+w-q,y+h);s.lineTo(x+q,y+h);s.quadraticCurveTo(x,y+h,x,y+h-q);s.lineTo(x,y+q);s.quadraticCurveTo(x,y,x+q,y);return s};
 mete(new T.ExtrudeGeometry(f(W,H,q),{depth:.035,bevelEnabled:true,bevelSize:.012,bevelThickness:.012,bevelSegments:2}),'#c9ccd4',0,0,-.05,t);mete(new T.ShapeGeometry(f(W-.01,H-.01,q-.005)),new T.MeshBasicMaterial({color:'#0b0d12'}),0,0,-.0015,t,0);S(.009,'#3b4770',0,H/2-.02,.002,t,0,8);B(.12,.16,.06,'#8b909c',0,-.2,-.1,t,0);
 const k=document.createElement('canvas');k.width=600;k.height=816;const x=new T.CanvasTexture(k);x.colorSpace=T.SRGBColorSpace;x.anisotropy=8;const pl=mete(new T.PlaneGeometry(W-.07,H-.075),new T.MeshBasicMaterial({map:x}),0,0,.001,t,0);let u='';const fn=(c,f)=>{if(c===u)return;u=c;f(k.getContext('2d'),600,816);x.needsUpdate=true};fn.m=pl;fn.g=o;return fn},pTab=kiosko(9.35,-4.75,.12,'#35c27f'),pRut=kiosko(10.45,-4.75,.12,'#ff9a4d'),pEnt=pant(4.4,2.02,-9.76,4.6,1.99,0,900),pPre=pant(-13.9,2.05,3.1,2.7,1.6,Math.PI/2);
const letra=(c,s,x,y,z,f='#fff',a='left',m=0)=>{c.fillStyle=f;c.font=`700 ${z}px system-ui,sans-serif`;c.textAlign=a;m?c.fillText(s,x,y,m):c.fillText(s,x,y)};
// ---- segundo edificio: el Taller
const X0=-1.1,Z0=17.2;dest=tl;tl.position.set(X0,0,Z0);
B(23.3,.5,14.6,'#232a52',-1.75,-.5,.3,dest,0);suelo(22.6,14.3,tex(256,256,(c,w,h)=>{c.fillStyle='#8c8fae';c.fillRect(0,0,w,h);c.strokeStyle='#7d80a1';c.lineWidth=3;c.strokeRect(0,0,w,h)},15,7),-1.75,.1,-.01);suelo(22.4,14,tex(256,256,tablas('#a9805f','#9e7656'),8,5),-1.7,0,0);
B(.3,3.3,14.4,PA,-13,0,.2);B(.34,.5,14.4,'#2c4bc4',-12.98,0,.2,dest,0);B(.45,.12,14.5,'#f4f5ff',-13,3.3,.2);

neon(-1.7,0,22,13.6,'#ffb347');vidrio(-12.7,-6.9,.6,-6.9,1);vidrio(3.6,-6.9,9.4,-6.9,1);vidrio(9.4,-6.9,9.4,6.9,1);
const pTal=pant(-12.8,1.85,-.2,12.4,2.55,Math.PI/2,2048);
// mesa de prototipos con telefonos y la ampolleta gigante
{const m=C(1.45,1.45,.09,'#f3efe8',.4,.74,1.1,dest,1,36);m.scale.x=1.32;for(let i=0;i<8;i++){const a=-Math.PI/2+i*Math.PI/4,x=.4+Math.cos(a)*2.55,z=1.1+Math.sin(a)*2.05;silla(x,z-0,Math.atan2(.4-x,1.1-z),['#ffc24b','#ff7ab0','#2f9b5b','#8a63d2','#f0743e','#2fb3a6','#4a62e0','#e2566f'][i])}C(.35,.7,.8,'#4a3040',.4,0,1.1);for(const[x,z,g,k]of[[-.5,.8,.3,'#7de0c3'],[1.3,.9,-.4,'#ff8fb4'],[.9,1.7,.8,'#8fb6ff'],[-.3,1.6,-.7,'#ffd34d']]){const t=new T.Group();t.position.set(x,.84,z);t.rotation.y=g;dest.add(t);B(.3,.04,.56,'#1d2348',0,0,0,t);B(.26,.02,.48,brillo(k),0,.035,0,t,0)}}
const amp=new T.Group();amp.position.set(.4,2.75,1.1);dest.add(amp);S(.62,new T.MeshLambertMaterial({color:'#ffe9a8',emissive:'#ffc94d',emissiveIntensity:.75,transparent:true,opacity:.82}),0,0,0,amp,0,24);C(.3,.3,.1,'#cfd3ea',0,.5,0,amp,0);C(.26,.26,.1,'#aeb3d0',0,.62,0,amp,0);C(.22,.22,.1,'#cfd3ea',0,.74,0,amp,0);{const m=new T.Mesh(new T.TorusKnotGeometry(.17,.022,60,6),brillo('#ff8a1f'));amp.add(m)}C(.015,.015,1.2,'#cfd3ea',0,.84,0,amp,0,6);
// telescopio, cohete, carro de cafe y pufs
{const g=new T.Group();g.position.set(-9.2,0,4.4);g.rotation.y=.8;dest.add(g);for(const a of[0,2.1,4.2]){const m=C(.03,.03,1.2,'#7d533b',Math.cos(a)*.25,0,Math.sin(a)*.25,g,1,6);m.rotation.set(Math.sin(a)*-.4,0,Math.cos(a)*.4)}const t=C(.12,.17,1.3,'#3f63d8',0,.75,0,g,1,14);t.rotation.x=.95}
{const g=new T.Group();g.position.set(8.6,0,4.7);dest.add(g);C(.34,.42,1.3,'#f4f5ff',0,.35,0,g,1,18);mete(new T.ConeGeometry(.34,.7,18),'#e2566f',0,2,0,g);S(.14,brillo('#8fd0ff'),0,1.2,.35,g,0,12);for(let i=0;i<3;i++){const f=new T.Group();f.rotation.y=i*2.09;g.add(f);B(.08,.6,.4,'#e2566f',0,.1,.5,f)}}
B(1.5,.9,.7,'#1f8a7a',8.2,0,-.6);B(1.7,.06,.85,'#f3efe8',8.2,.9,-.6);B(.55,.55,.45,'#d2443f',8.4,.96,-.6);for(let i=0;i<3;i++)C(.07,.05,.11,CO[i*2],7.65+i*.2,.96,-.4,dest,0,10);
for(const[x,z,k]of[[-7.6,-.6,'#f0743e'],[-7.9,.9,'#3aa99b']]){const m=S(.48,k,x,.32,z);m.scale.y=.68}
[[-12.2,-6.4],[-12.2,6.3],[2.3,-6.4,.8],[-3.6,-6.4,.8]].forEach(p=>planta(...p));for(const[x,z]of[[-5,-3.4],[4.2,-3.4],[-5.6,3.6],[6.2,3.6],[-9.6,-3.4]])lampara(x+1.7,z+.9,2.3);
{const g=new T.Group();g.position.set(-2.6,0,-5.9);dest.add(g);B(1.3,.3,.5,'#2a1f45',0,0,0,g);[.5,.85,.65,1.15,1.45].forEach((h,i)=>B(.16,h,.16,brillo(['#8a63d2','#a98bff','#7de0c3','#ffd34d','#ff8fb4'][i]),-.48+i*.24,.3,0,g,0))}
dest=sc;
// luces
const hemi=new T.HemisphereLight('#aab4ff','#3a2f55',1),sol=new T.DirectionalLight('#fff',1);sol.position.set(13,24,20);sol.target.position.set(4,0,7);sol.castShadow=true;sol.shadow.mapSize.set(2048,2048);Object.assign(sol.shadow.camera,{left:-27,right:27,top:24,bottom:-24,near:1,far:70});sol.shadow.bias=-.0006;sol.shadow.normalBias=.03;sc.add(hemi,sol,sol.target);
const calida=[[-10,2.4,-6],[-.6,2.4,-6.8],[6.3,2.5,-6.4],[7.8,2.4,1.6],[-9.7,2.4,6]].map(([x,y,z])=>{const l=new T.PointLight('#ffc98a',14,8.5,1.6);l.position.set(x,y,z);sc.add(l);return l}),lh=new T.PointLight('#38f0ff',12,6.5,1.6);lh.position.set(-.6,1.8,6.9);sc.add(lh);
for(const[x,z]of[[-6.4,13.6],[2.6,13.6],[-5.2,20.6],[4.6,20.4]]){const l=new T.PointLight('#ffc98a',16,9.5,1.6);l.position.set(x,2.5,z);sc.add(l);calida.push(l)}
let noche=lee('panel-noche',true);function luz(){sc.background=new T.Color(noche?'#141936':'#cfe0ee');hemi.color.set(noche?'#aab4ff':'#ffffff');hemi.groundColor.set(noche?'#3a2f55':'#c9bfae');hemi.intensity=noche?1.05:2;sol.color.set(noche?'#a9b6ff':'#fff3dc');sol.intensity=noche?1.15:2.2;calida.forEach(l=>l.intensity=noche?14:0);lh.intensity=noche?12:3;LUZ.forEach(m=>m.material.opacity=noche?.5:.12);mV.map=noche?vN:vD;$('bn').textContent=noche?'Ver de día':'Ver de noche';caja.classList.toggle('no',noche)}
// personas
const ASP={beni:['#a86f4a','#3aa99b','#2b1e1a'],ali:['#d9a074','#f0743e','#1f2430'],meli:['#f6d3b3','#ffc24b','#5a2f22'],jefa:['#d9a074','#e0a21b','#2b1e1a'],ideas:['#a86f4a','#f0743e','#1f2430'],diseno:['#f6d3b3','#2fb3a6','#4a62e0'],codigo:['#f2c6a0','#454d86','#7a452a'],datos:['#e6b48c','#8a63d2','#1f2430'],pegas:['#d9a074','#2f9b5b','#5a2f22'],mkt:['#f6d3b3','#ff7ab0','#d9a24a'],entrena:['#c98d62','#b6e03c','#2b1e1a']};
const hab=()=>ruH.on?ruH:platica;let ultN='',ultE='';const PI=['#f2c6a0','#d9a074','#a86f4a','#f6d3b3'],RO=['#f0743e','#5a78f0','#b06be0','#e2566f','#3aa99b','#ffc24b'],PE=['#2b1e1a','#7a452a','#d9a24a','#1f2430','#c1502e'],hs=s=>[...s].reduce((a,x)=>(a*31+x.charCodeAt(0))>>>0,7);
function monito(id){const s=hs(id),Y=id==='yo'&&YO,aw=id==='awela',pr=id==='previa',fe=aw||Y&&(Y.es==='largo'||Y.es==='mono')||['meli','jefa','ideas','pegas','mkt'].includes(id)||!ASP[id]&&!pr&&id!=='cuentas'&&!Y&&s>>7&1,g=new T.Group(),k=new T.Group();sc.add(g);g.add(k);
 const AS=Y?[Y.piel,Y.ropa,Y.pelo]:ASP[id],piel=AS?AS[0]:aw?'#f2c6a0':pr?PI[1]:id==='redes'?PI[3]:PI[s%4],ropa=AS?AS[1]:aw?'#6a3b28':pr?'#1f9a5f':id==='redes'?'#e2568f':id==='cuentas'?'#3f63d8':RO[s%6],pelo=AS?AS[2]:pr?PE[0]:id==='redes'?PE[4]:id==='cuentas'?PE[3]:PE[(s>>4)%5],pant=aw?'#2b2140':id==='entrena'?'#20263f':id==='jefa'?'#2b2f52':'#38406f',zap=aw?'#7a1f2f':id==='jefa'?'#e2566f':'#f4f5ff',corta=pr||id==='entrena'||id==='ideas';
 const cap=(r,l,m,x,y,z,p,sh=1)=>mete(new T.CapsuleGeometry(r,l,5,14),m,x,y,z,p,sh),E=(r,m,x,y,z,a,b,d,p,sh=0)=>{const o=S(r,m,x,y,z,p,sh,20);o.scale.set(a,b,d);return o};
 // tronco con hombros y cintura
 E(.2,pant,0,.7,0,fe?1.02:.94,.72,.74,k,1);const to=mete(new T.CylinderGeometry(fe?.185:.215,fe?.155:.18,.4,20),ropa,0,.93,0,k);to.scale.z=.68;E(fe?.187:.217,ropa,0,1.13,0,1,.42,.7,k,1);C(.062,.07,.13,piel,0,1.17,.005,k,0,12);
 const pier=x=>{const p=new T.Group();p.position.set(x,.7,0);k.add(p);cap(.088,.2,pant,0,-.15,0,p);const q=new T.Group();q.position.y=-.32;p.add(q);cap(.068,.2,pant,0,-.14,0,q);E(.075,zap,0,-.335,.05,.85,.6,1.65,q,1);p.userData.q=q;return p},
 braz=x=>{const p=new T.Group();p.position.set(x,1.12,0);k.add(p);cap(.06,.15,ropa,0,-.1,0,p);const q=new T.Group();q.position.y=-.25;p.add(q);cap(.046,.14,corta?piel:ropa,0,-.09,0,q);S(.05,piel,0,-.225,0,q,1,12).scale.set(.8,1.15,.95);cap(.017,.035,piel,x>0?-.035:.035,-.215,.03,q,0);p.userData.q=q;return p};
 const hx=fe?.225:.255,o={g,k,pl:pier(-.095),pr:pier(.095),al:braz(-hx),ar:braz(hx),c:new T.Group()};o.c.position.y=1.27;k.add(o.c);const c=o.c;
 // cara
 E(.2,piel,0,.19,0,.9,1.1,.95,c,1);E(.13,piel,0,.075,.055,.95,.72,.85,c);for(const a of[-.178,.178])E(.04,piel,a,.18,-.005,.55,1,.8,c);E(.026,'#e39f7c',0,.165,.196,.85,1,.9,c);o.ojos=new T.Group();o.ojos.position.set(0,.205,0);c.add(o.ojos);
 if(!aw)for(const a of[-.068,.068]){E(.034,'#ffffff',a,0,.163,1,.82,.6,o.ojos);E(.019,'#3b2418',a,0,.181,1,1.1,.5,o.ojos);E(.006,brillo('#fff'),a+.007,.009,.191,1,1,1,o.ojos);const b=B(.062,.012,.014,pelo,a,.045,.172,o.ojos,0);b.rotation.z=a>0?-.12:.12;if(fe){const t=B(.066,.008,.012,'#2b1a18',a,.024,.18,o.ojos,0);t.rotation.z=a>0?.06:-.06}}
 for(const a of[-.1,.1])E(.032,new T.MeshLambertMaterial({color:'#e87e63',transparent:true,opacity:.38}),a,.115,.135,1,.62,.6,c);
 o.boca=new T.Group();o.boca.position.set(0,.085,.168);c.add(o.boca);const bo=mete(new T.TorusGeometry(.04,.0085,8,18,Math.PI),aw?'#c4243c':fe?'#c14b50':'#a8523f',0,.018,0,o.boca,0);bo.rotation.z=Math.PI;bo.rotation.x=-.12;
 const pel=(r,x,y,z,a=1,b=1,d=1,m=pelo)=>E(r,m,x,y,z,a,b,d,c,1);
 if(aw){for(let i=0;i<12;i++){const a=i/12*Math.PI*2;S(.085,i%2?'#c98a5c':'#b87848',Math.cos(a)*.19,1.15+Math.sin(a)*-.03,Math.sin(a)*.15,k,1,10)}[[0,.4,-.02,.135],[-.12,.37,0,.115],[.12,.37,0,.115],[-.185,.26,-.03,.1],[.185,.26,-.03,.1],[0,.27,-.14,.16],[-.07,.41,.07,.09],[.07,.41,.07,.09],[-.15,.14,-.09,.1],[.15,.14,-.09,.1],[-.14,.36,.08,.07],[.14,.36,.08,.07]].forEach(([a,b,d,r],i)=>S(r,i%3?'#e9e6f1':'#d3cee0',a,b,d,c,1,14));for(const a of[-.078,.078]){E(.076,'#fff6e6',a,.205,.15,1.08,.86,.42,c);E(.06,'#2a1740',a,.205,.168,1.06,.82,.4,c);E(.012,'#b9a7e8',a-.02,.224,.194,1.8,.7,.4,c);S(.026,'#fff',a*2.34,.07,.02,c,0,10);S(.016,'#ffc24b',a*2.34,.11,.02,c,0,8)}B(.04,.016,.03,'#fff6e6',0,.205,.175,c,0);B(.1,.36,.03,'#2f55e0',0,.76,.13,k,0);for(let i=0;i<5;i++)S(.024,'#ffc24b',-.07+i*.035,1.035-Math.abs(i-2)*-.018,.2,k,0,8)}
 else{pel(.212,0,.235,-.028,.98,1.02,.98);E(.17,piel,0,.15,.058,1,1.02,.85,c);const fleq=(n=5)=>{for(let i=0;i<n;i++)pel(.06,-.12+i*.24/(n-1),.335-Math.abs(i-(n-1)/2)*.014,.125,1.15,.62,.85)};
  if(Y){if(Y.es==='rizado'){for(let i=0;i<16;i++){const a=i/16*6.283,h=i%2;pel(.085,Math.cos(a)*(.19-h*.05),.27+h*.1+(Math.sin(a)<-.2?-.05:0),-.03+Math.sin(a)*.15)}}else{fleq();if(Y.es==='corto')pel(.09,-.05,.39,.03,1.5,.6,1.1);else{pel(.17,0,.13,-.1,1.05,1.05,.6);if(Y.es==='largo')for(const a of[-.165,.165])pel(.075,a,.04,-.04,.7,1.9,1);else pel(.1,0,.43,-.06)}}
   if(Y.le)for(const a of[-.07,.07])mete(new T.TorusGeometry(.05,.0065,6,24),'#1b1b2f',a,.203,.192,c,0);B(.1,.3,.02,'#fff',0,.86,.13,k,0);for(const a of[-.07,.07]){const t=B(.05,.32,.025,ropa,a,.85,.137,k,0);t.rotation.z=a>0?-.22:.22}for(const y of[.86,.95])S(.011,'#d8a84a',0,y,.145,k,0,8)}
  else if(id==='jefa'){fleq();for(const a of[-.165,.165])pel(.09,a,.1,-.02,.7,1.55,1.15);pel(.17,0,.09,-.1,1.05,1.05,.6);B(.12,.3,.02,'#fff',0,.86,.127,k,0);for(const a of[-.07,.07]){const t=B(.05,.32,.025,'#c78c12',a,.85,.135,k,0);t.rotation.z=a>0?-.22:.22}}
  else if(id==='ideas'){for(let i=0;i<16;i++){const a=i/16*6.283,h=i%2;pel(.085,Math.cos(a)*(.19-h*.05),.27+h*.1+(Math.sin(a)<-.2?-.05:0),-.03+Math.sin(a)*.15)}for(const a of[-.17,.17])pel(.08,a,.14,-.05)}
  else if(id==='diseno'){fleq(4);const b=C(.15,.19,.06,'#e2566f',.03,.37,-.02,c,1,20);b.rotation.z=-.2;S(.02,'#e2566f',.05,.45,-.02,c,0,8)}
  else if(id==='codigo'){fleq(4);const h=mete(new T.TorusGeometry(.15,.055,10,22),ropa,0,1.17,-.02,k);h.rotation.x=1.45;B(.012,.12,.012,'#fff',-.05,.98,.155,k,0);B(.012,.12,.012,'#fff',.05,.98,.155,k,0);E(.08,'#23284a',0,.8,.12,1.3,.6,.4,k)}
  else if(id==='entrena'){fleq(6);pel(.1,0,.42,.02,1.35,.5,1.1);E(.16,'#6b4a35',0,.075,.03,.98,.62,.85,c);E(.12,piel,0,.105,.075,.95,.55,.85,c);for(const a of[-.27,.27])S(.066,piel,a>0?0:0,-.13,0,a>0?o.ar:o.al,0,12);const t=mete(new T.TorusGeometry(.13,.007,6,24),'#ffc24b',0,1.06,.1,k,0);t.rotation.x=.35;S(.026,'#ffc24b',0,.94,.165,k,0,10)}
  else if(fe){fleq();pel(.18,0,.12,-.09,1.05,1.1,.62);if(id==='redes'){pel(.09,0,.44,-.08);const q=cap(.055,.2,pelo,0,.14,-.23,c);q.rotation.x=.25}else for(const a of[-.165,.165])pel(.075,a,.04,-.04,.7,1.9,1)}
  else{fleq(5);pel(.09,-.06,.39,.03,1.5,.6,1.1)}
  if(pr){for(const a of[-.1,0,.1])B(.035,.36,.012,'#f4fff8',a,.77,.142,k,0);const t=mete(new T.TorusGeometry(.215,.018,8,26,Math.PI),'#1d2348',0,.2,-.01,c,0);for(const a of[-.205,.205])E(.055,'#ffc24b',a,.185,-.005,.6,1,1,c)}
  if(id==='cuentas'||id==='jefa'||id==='datos')for(const a of[-.07,.07])mete(new T.TorusGeometry(.05,.0065,6,24),'#1b1b2f',a,.203,.192,c,0);if(id==='cuentas')B(.035,.22,.015,'#ffc24b',0,.88,.15,k,0)}
 const ma=p=>{const w=new T.Group();w.position.set(0,-.235,.03);w.rotation.z=1.57;C(.014,.014,.2,'#23263a',0,-.1,0,w,0,8);for(const y of[-.12,.07])C(.05,.05,.05,'#23263a',0,y,0,w,1,12);p.userData.q.add(w);return w};o.pe=[ma(o.al),ma(o.ar)];
 o.taza=new T.Group();o.taza.position.set(0,-.25,.06);C(.042,.036,.085,'#fff',0,-.03,0,o.taza,0,12);o.ar.userData.q.add(o.taza);return o}
// caminos
const N={a:[-4.9,-3.4],b:[3.9,-3.4],c:[3.9,3.7],d:[-4.9,3.7],aw:[-6.9,-2.6],awi:[-6.9,-4.6],awo:[-11,-5.25],pr:[-4.9,5.25],pri:[-6.6,5.25],ca:[5.6,-2.75],ce:[5.5,2.6],cai:[7.6,1.3],ta:[7.6,-.2],so:[9.55,2.1],gi:[4.2,-3.3],gii:[4.2,-4.7],yl:[4.1,-5.7],yv:[6.15,-8.7],yd:[6.1,-5],n1:[8,14.9],n2:[-8.8,17.4],pa:[-1.2,3.1],t1:[-4.2,15.3],t2:[2.8,15.3],t3:[2.8,21.3],t4:[-4.2,21.3],t6:[5.3,16.5],q1:[3.8,9.8],q2:[.95,10.2],q3:[.95,14],t7:[-8.8,15],re:[-.7,-3.4],rei:[-.7,-4.6]},AR=['a-re','re-b','re-rei','b-c','c-pa','pa-d','d-a','a-aw','aw-awi','awi-rei','awi-awo','d-pr','pr-pri','b-ca','c-ce','ce-cai','cai-ta','cai-so','gi-gii','gii-yl','gii-yd','yd-yv','b-gi','t2-n1','t7-n2','t1-t2','t2-t3','t3-t4','t4-t1','t2-t6','t1-t7','c-q1','q1-q2','q2-q3','q3-t2'].map(x=>x.split('-'));
const via=(a,b)=>{const q=[[a]],v=new Set([a]);while(q.length){const r=q.shift(),n=r.at(-1);if(n===b)return r.map(k=>N[k]);for(const[x,y]of AR){const m=x===n?y:y===n?x:0;if(m&&!v.has(m)){v.add(m);q.push([...r,m])}}}return[]};
const LUG={cafe:['ta',[7.6,-.25],Math.PI],sofa:['so',[7.9,2.1],2.35,1],patio:['pa',[-1.6,2.15],0,1],patio2:['pa',[-.75,2.15],0,1],sofa2:['so',[10.25,1.2],-Math.PI/2,1],...Object.fromEntries([0,1,2,3].map(i=>{const a=Math.PI/4+[2,3,1,0][i]*Math.PI/2,x=-1.2+Math.cos(a)*1.15,z=-6.5+Math.sin(a)*1;return['reu'+i,['rei',[x,z],Math.atan2(-1.2-x,-6.5-z)]]})),yr0:['yl',[5.25,-7.1],-Math.PI/2,1],yr1:['yl',[2.55,-6.62],Math.PI/2,1],yr2:['yl',[2.55,-7.62],Math.PI/2,1],yven:['yv',[7.4,-8.8],Math.PI],ysof:['yl',[2.55,-7.1],Math.PI/2,1],...Object.fromEntries([...Array(8)].map((_,i)=>{const a=-Math.PI/2+i*Math.PI/4,x=-.7+Math.cos(a)*2.55,z=18.3+Math.sin(a)*2.05;return['tre'+i,[z<18.3?(x<-.7?'t1':'t2'):(x<-.7?'t4':'t3'),[x,z],Math.atan2(-.7-x,18.3-z),1]]})),tcafe:['t6',[6,16.6],Math.PI/2],tpuf:['t1',[-8.2,16.6],Math.PI/2,1],tpuf2:['t1',[-8.5,18.1],Math.PI/2,1]};
const PU={ali:[-12.35,-7.1,'awo','#f0743e',1],beni:[-4.1,-7.4,'rei','#3aa99b',1],meli:[-7,-7.4,'awi','#ffc24b',1],yo:[8.05,-6.5,'yd','#8a6420',-1.4],awela:[-9.6,-6.4,'awi','#e2566f'],previa:[-9.4,5.6,'pri','#1f9a5f'],jefa:[-6.1,13.3,'t1','#e0a21b',1],ideas:[-6.7,20.4,'t4','#f0743e',1],diseno:[3.6,13.3,'t2','#2fb3a6',-1],codigo:[5.1,20.4,'t3','#4a62e0',-1],datos:[-1.5,12.3,'t2','#8a63d2',1],pegas:[-0.7,23.2,'t3','#2f9b5b',1],mkt:[-10.5,13.3,'t7','#ff7ab0',1]},FS=[[6.6,13.3,'n1'],[-10.2,20.4,'n2']];
let gente=new Map(),mesas=[],junta={c:false,t:false,aw:false},AWT=['awela','ali','meli','beni'],YR={yo:'yr0',jefa:'yr1',awela:'yr2'},enY=w=>junta.yo&&YR[w.id]&&(w.id==='yo'||junta.yo.includes(w.id)),llama=w=>enY(w)||w.id!=='yo'&&junta[w.sd]||junta.aw&&AWT.includes(w.id),viaje=0,firma='',vac,tabl_;
const anillo=new T.Mesh(new T.RingGeometry(.55,.68,40),new T.MeshBasicMaterial({color:'#ffd34d',transparent:true,side:2}));anillo.rotation.x=-Math.PI/2;sc.add(anillo);anillo.visible=false;
function arma(){const l=TODOS(),f=l.map(p=>p.id).join();if(f!==firma){firma=f;mesas.forEach(m=>sc.remove(m));mesas=[];LUZ.length=LUZ0;let i=0;const viejos=gente;gente=new Map();
  for(const p of l){let q=PU[p.id]||(FS[i]&&[...FS[i],RO[hs(p.id)%6]],PU[p.id]?0:FS[i++]);if(!q)continue;const[x,z,n]=q,m=p.id==='yo'?escYo(x,z):escritorio(x,z,PU[p.id]?.[3]||(p.id==='redes'?'#e2568f':p.id==='cuentas'?'#3f63d8':RO[hs(p.id)%6]),1);{const k=p.id==='yo'?sillaYo(x,z-.95):silla(x,z-.85,0,'#39437e');m.userData.s=k.userData.s=z>10.2?'t':'c';mesas.push(m,k)}let w=viejos.get(p.id);viejos.delete(p.id);if(!w)w={id:p.id,sd:z>10.2?'t':'c',la:PU[p.id]?.[4],r:monito(p.id),f:hs(p.id)%10,e:'mesa',t:6+Math.random()*20};Object.assign(w,{x,z:z-(p.id==='yo'?.9:.8),n,m,scr:m.userData.scr});if(w.e==='mesa'){w.px=x;w.pz=w.z;w.g=0}gente.set(p.id,w)}
  viejos.forEach(w=>sc.remove(w.r.g));vac=null;
  et.replaceChildren();for(const[id,w]of gente){const b=el('button',{className:'pil',onclick(){Ofi.elige(id);if(Ofi.sel)enfoca(w)}},el('i'),el('span',{textContent:l.find(p=>p.id===id).n}),el('em'));w.b=b;et.append(b)}
  tabl_=[['Mi plata',9.35,'gastos'],['Mi rutina',10.45,'rutina']].map(([n,x,k])=>{const b=el('button',{className:'pil va',textContent:n,onclick(){abreT(k)}});et.append(b);return[b,x]});
  if(vac){const b=el('button',{className:'pil va',textContent:'+ Contratar',onclick(){$('dp').open=true;muestra('dp');$('fp').n.focus({preventScroll:true})}});vac.b=b;et.append(b)}}
 for(const[id,w]of gente){const e=est3(id);w.s=e;w.b.dataset.e=e;w.b.setAttribute('aria-pressed',Ofi.sel===id);w.b.setAttribute('aria-label',nombre(id)+(w.nr?', '+w.nr+' reportes nuevos':'')+': '+({corre:'trabajando ahora',ok:'todo en orden',mal:'algo falló'}[e]||'disponible'));const u=nR(id);w.nr=u;w.b.lastChild.className=u&&e!=='mal'&&e!=='corre'?'n':'';w.b.lastChild.textContent=e==='mal'?'!':e==='corre'?'…':u||''}
 pEst((c,w,h)=>{letra(c,'Hoy en la Awela',24,38,28,'#ffb0cc');const l=HOY===dia?LISTA:[],b=HOY===dia?BENI:{bencina:[],cine:[]},m=x=>x?x.monto.toLowerCase()+', '+x.quien:'por revisar';[['8:00','Bencina: '+m(b.bencina[0])],['12:30',l[0]?corto(l[0].nombre,5):(x=>x?corto(x.donde,4)+' a '+x.monto:'Producto del día')(['casa','zapatillas','juegos'].map(k=>b[k]?.[0]).find(Boolean))],['19:30','Cine: '+m(b.cine[0])],['21:00',l.length>1?corto(l.at(-1).nombre,5):'Pregunta a la gente']].forEach(([t,x],i)=>{letra(c,t,24,82+i*32,21,'#ffd166');letra(c,x,100,82+i*32,21,'#fff','left',395)})});
 for(const w of gente.values())pantPC(w);{const rr=(c,x,y,a,b,q,k)=>{c.fillStyle=k;c.beginPath();c.roundRect(x,y,a,b,q);c.fill()},k=delMes(dia.slice(0,7)),ga=suma(k.filter(x=>!esA(x)),'g'),se=seisM(),mx=Math.max(1,...se.map(z=>z.g)),aho=ahorrado(ahorros()),e=hoyE(),h_=e.x?.hist||[],ms=h_.filter(z=>z.f.slice(0,7)===dia.slice(0,7)).length,cal=calE(e.x,dia.slice(0,7),dia);
 pTab(JSON.stringify([ga,se,aho,dia]),(c,w,h)=>{c.fillStyle='#f4f7f5';c.fillRect(0,0,w,h);c.fillStyle='#17806f';c.fillRect(0,0,w,104);letra(c,'Mi plata',34,70,50);letra(c,'Gastos de este mes',34,166,32,'#5c6865');letra(c,k.length?pesos(ga):'Sin anotar',34,244,74,'#14211d','left',w-68);se.forEach((z,i)=>{const H=Math.max(6,z.g/mx*210),x=40+i*90;rr(c,x,300,66,210,10,'#e0e9e5');rr(c,x,510-H,66,H,10,i===5?'#17806f':'#8fc7ba');letra(c,z.n,x+33,548,26,'#5c6865','center')});letra(c,'Ahorrado',34,612,32,'#5c6865');letra(c,pesos(aho),34,672,54,'#17806f','left',w-68);rr(c,34,712,w-68,76,38,'#17806f');letra(c,'Toca para anotar',w/2,762,36,'#fff','center')});
 pRut(JSON.stringify([e.n,e.ya,ms,cal,dia]),(c,w,h)=>{c.fillStyle='#17191d';c.fillRect(0,0,w,h);c.fillStyle='#c8431f';c.fillRect(0,0,w,104);letra(c,'Mi rutina',34,70,50);letra(c,e.ya?'Hoy':e.hoy?'Hoy te toca':e.n?'Te toca':'Para partir',34,166,32,'#a9b0ba');letra(c,e.ya?'Listo por hoy':e.hoy?e.n.n:e.n?new Date(e.n.f+'T12:00').toLocaleDateString('es-CL',{weekday:'long',day:'numeric'}):'Arma tu rutina',34,232,58,'#fff','left',w-68);
  const al=Math.min(58,330/Math.ceil(cal.length/7));cal.forEach((z,i)=>{if(!z)return;const X=66+i%7*78,Y=300+Math.floor(i/7)*al;c.beginPath();c.arc(X,Y,al/2-4,0,7);if(z.e==='si'){c.fillStyle='#35c27f';c.fill()}else if(z.e==='toca'){c.strokeStyle='#ff9a4d';c.lineWidth=4;c.stroke()}letra(c,z.d,X,Y+9,26,z.e==='si'?'#0c2a1c':z.hoy?'#ffd166':'#c4cad3','center')});letra(c,ms+(ms===1?' entrenamiento este mes':' entrenamientos este mes'),34,674,32,'#a9b0ba','left',w-68);rr(c,34,712,w-68,76,38,'#c8431f');letra(c,e.hoy&&!e.ya?'Toca para empezar':'Toca para abrir',w/2,762,36,'#fff','center')})}
 pPre((c,w,h)=>{const x=dato.e==='listo'&&dato.o[dato.i];letra(c,x?'Dato de Previa':'Previa',w/2,58,34,'#7dffb0','center');if(x){letra(c,x.a+' vs '+x.b,w/2,130,34,'#fff','center',470);letra(c,x.ap,w/2,190,40,'#ffd166','center',470);letra(c,Math.round(x.q*100)+'%',w/2,265,58,'#fff','center')}else{letra(c,'Tócame y pídeme',w/2,155,40,'#fff','center');letra(c,'el mejor dato',w/2,207,40,'#fff','center')}});
 {const x=lee('mi-rutina-v1',null),hy=new Intl.DateTimeFormat('sv-SE',{timeZone:'America/Santiago'}).format(new Date),cal=calE(x,hy.slice(0,7),hy),pr=proxE(x,hy,2),lu=new Date(hy+'T12:00');lu.setDate(lu.getDate()-(lu.getDay()+6)%7);const se=[...Array(6)].map((_,i)=>{const a=new Date(lu);a.setDate(lu.getDate()-(5-i)*7);const b=new Date(a);b.setDate(a.getDate()+6);const F=d=>ymdE(d.getFullYear(),d.getMonth()+1,d.getDate());return(x?.hist||[]).filter(z=>z.f>=F(a)&&z.f<=F(b)).length}),k=JSON.stringify([cal,pr,se]);if(k!==ultE)ultE=k,pEnt((c,w,h)=>{c.fillStyle='#17323a';c.fillRect(0,0,w,h);c.strokeStyle='#8a6344';c.lineWidth=14;c.strokeRect(0,0,w,h);
  const mes=new Date(hy+'T12:00').toLocaleDateString('es-CL',{month:'long'});letra(c,mes[0].toUpperCase()+mes.slice(1),36,58,36,'#fff');[...'LMMJVSD'].forEach((t,i)=>letra(c,t,62+i*76,92,20,'#8fb0b5','center'));const fl=Math.ceil(cal.length/7),al=Math.min(50,(h-118)/fl);cal.forEach((z,i)=>{if(!z)return;const X=62+i%7*76,Y=100+al/2+Math.floor(i/7)*al,r=al/2-3;if(z.e){c.beginPath();c.arc(X,Y,r,0,7);if(z.e==='si'){c.fillStyle='#35c27f';c.fill()}else if(z.e==='toca'){c.strokeStyle='#ffb454';c.lineWidth=4;c.stroke()}else{c.fillStyle='#d9534f66';c.fill()}}if(z.hoy){c.fillStyle='#fff';c.fillRect(X-13,Y+r-6,26,4)}letra(c,z.d,X,Y+8,23,z.e==='si'?'#0c2a1c':z.e?'#fff':'#8fb0b5','center')});
  const X=590;letra(c,'Te toca',X,58,24,'#8fb0b5');if(pr.length)pr.forEach((z,i)=>{const d=new Date(z.f+'T12:00');letra(c,z.f===hy?'Hoy':d.toLocaleDateString('es-CL',{weekday:'long',day:'numeric'}),X,98+i*66,32,'#ffb454','left',270);letra(c,z.n,X,126+i*66,22,'#fff','left',270)});else letra(c,'Arma tu rutina',X,98,30,'#ffb454');
  const me=Math.max(3,...se);letra(c,'Últimas semanas',X,238,22,'#8fb0b5');se.forEach((n,i)=>{const H=n/me*78;c.fillStyle='#ffffff1c';c.fillRect(X+i*46,h-52-78,36,78);c.fillStyle=i===5?'#ffb454':'#35c27f';c.fillRect(X+i*46,h-52-H,36,H);letra(c,n,X+18+i*46,h-24,20,'#fff','center')})})}
 const nt=notas().slice(0,8),fn=nt.map(q=>q.id+q.fijo).join()+l.length;if(fn!==ultN)ultN=fn,pTal((c,w,h)=>{c.fillStyle='#efe4d2';c.fillRect(0,0,w,h);c.strokeStyle='#8a5a3c';c.lineWidth=14;c.strokeRect(0,0,w,h);letra(c,'Cómo va el proceso',34,50,34,'#5a3b2a');if(!nt.length)letra(c,'Dale una idea a la Jefa y aquí aparece el avance',w/2,h/2+16,46,'#a07f66','center');
  nt.forEach((q,i)=>{const L=228,x=36+i*248,y=78,z=316;c.save();c.translate(x+L/2,y+z/2);c.rotate(((i*13)%7-3)*.012);c.fillStyle='rgba(60,30,20,.22)';c.fillRect(-L/2+5,-z/2+7,L,z);c.fillStyle=TIPO[q.k][1];c.fillRect(-L/2,-z/2,L,z);c.fillStyle='#c3132e';c.beginPath();c.arc(0,-z/2+9,6,0,7);c.fill();c.fillStyle='#2a1f1a';c.font='700 34px system-ui,sans-serif';c.textAlign='left';const li=[''];for(const p of q.t.split(' ')){const k=(li.at(-1)+' '+p).trim();if(c.measureText(k).width<L-26)li[li.length-1]=k;else li.push(p)}li.slice(0,6).forEach((v,j)=>c.fillText(v,-L/2+11,-z/2+54+j*39,L-20));c.font='500 25px system-ui,sans-serif';c.fillText(nombre(q.de),-L/2+11,z/2-12);c.restore()})});
 if(quieto)cuadro(0,0)}
const est3=id=>Ofi.estado(id);
function pose(w,t,dt){const r=w.r,v=Math.min(1,dt*9+(quieto?1:0)),L=(o,k,x)=>o.rotation[k]+=(x-o.rotation[k])*v;const sen=w.e==='mesa'||w.e==='lugar'&&LUG[w.d]?.[3],T_=t+w.f;let al=[.06,-.12,-.06],ar=[.06,-.12,.06],pl=[0,0],pr=[0,0],y=0,cab=0,cz=0,cy=0,in_=0;r.taza.visible=false;r.pe.forEach(p=>p.visible=w.e==='lugar'&&w.d==='pesas');
 const sorbo=()=>{const u=Math.max(0,Math.sin(T_*1.5));ar=[-.62-u*.42,-.95-u*.85,-.12];cab=-u*.08;r.taza.visible=true},corre=(f,a)=>{const q=Math.sin(T_*f);pl=[-q*a,a*.35+Math.max(0,-Math.cos(T_*f))*a*1.25];pr=[q*a,a*.35+Math.max(0,Math.cos(T_*f))*a*1.25];al=[q*a*.85,-.35-a*.7,-.05];ar=[-q*a*.85,-.35-a*.7,.05];y=Math.abs(Math.cos(T_*f))*.03*a-.015;cy=q*.05};
 if(w.e==='anda')w.pri?(corre(11,.85),in_=.12):corre(6.6,.5);
 else if(sen){pl=[-1.48,1.45];pr=[-1.48,1.45];y=-.17;if(w.e==='mesa'){if(w.s==='corre'){al=[-.6,-.92+Math.sin(T_*19)*.07,.16];ar=[-.6,-.92+Math.sin(T_*19+2)*.07,-.16];cab=.1;in_=.1;cy=Math.sin(T_*.9)*.12}else if(w.s==='mal'){al=[-1.62,-1.78,.36];ar=[-1.62,-1.78,-.36];cab=.3;cz=Math.sin(T_*4)*.07;in_=.12}else if(w.nr&&T_%7<2){al=[-.55,-.95,.16];ar=[-2.5,-.35+Math.sin(T_*9)*.35,-.1];cab=-.12}else if(T_%19<5){al=[-.5,-.95,.14];sorbo()}else{al=[-.55,-.95+Math.sin(T_*4)*.03,.16];ar=[-.55,-.95+Math.sin(T_*4.7)*.03,-.16];cy=Math.sin(T_*.45)*.3;cab=.06}}else if(/^(tre|yr)/.test(w.d)){const yo=hab().on&&hab().de===w.id,o=hab().on&&!yo&&gente.get(hab().de);if(yo){al=[-.75+Math.sin(T_*3.1)*.25,-1.1+Math.sin(T_*4.3)*.35,-.15];ar=[-.7+Math.sin(T_*2.6+1)*.3,-1.15+Math.sin(T_*3.7)*.4,.15];cab=Math.sin(T_*3)*.05;cy=Math.sin(T_*.9)*.45;in_=.05}else{al=[-.6,-.85,.15];ar=T_%11<3?[-.95,-1.75,-.2]:[-.6,-.85,-.15];if(o){let d=Math.atan2(o.px-w.px,o.pz-w.pz)-w.g;cy=Math.max(-1,Math.min(1,Math.atan2(Math.sin(d),Math.cos(d))));cab=Math.max(0,Math.sin(T_*2.4))*.1}}}else{al=[-.55,-.7,.1];sorbo();in_=-.1}}
 else if(w.d==='pesas'){const a=Math.max(0,Math.sin(T_*2)),b=Math.max(0,-Math.sin(T_*2));al=[-.1,-.25-a*2,-.1];ar=[-.1,-.25-b*2,.1];cab=-.04}
 else if(w.d==='trote'){corre(9,.8);in_=.1;y+=.17}
 else if(w.d==='cafe'||w.d==='tcafe'){sorbo()}
 else{al=[-.3+Math.sin(T_*2.1)*.22,-1+Math.sin(T_*2.7)*.3,-.12];ar=[-.4+Math.sin(T_*1.7+1)*.25,-1.05+Math.sin(T_*2.3)*.35,.12];cz=Math.sin(T_*1.3)*.06;cy=Math.sin(T_*.8)*.35}
 for(const[o,q]of[[r.al,al],[r.ar,ar],[r.pl,pl],[r.pr,pr]]){L(o,'x',q[0]);L(o.userData.q,'x',q[1]);if(q.length>2)L(o,'z',q[2])}L(r.c,'x',cab);L(r.c,'z',cz);L(r.c,'y',cy);L(r.k,'x',in_);r.k.position.y+=(y+Math.sin(T_*1.9)*.004-r.k.position.y)*(w.e==='anda'||w.d==='trote'?1:v);r.k.scale.y=1+Math.sin(T_*1.9)*.004;
 r.ojos.scale.y=!quieto&&(T_*1.03)%3.7<.12?.1:1;r.boca.scale.y=hab().on&&hab().de===w.id&&w.e==='lugar'?1+Math.abs(Math.sin(T_*11))*1.5:1;r.boca.rotation.z+=((w.s==='mal'?Math.PI:0)-r.boca.rotation.z)*v;
 r.g.position.set(w.px,0,w.pz);let d=w.g-r.g.rotation.y;d=Math.atan2(Math.sin(d),Math.cos(d));r.g.rotation.y+=d*Math.min(1,dt*8+(quieto?1:0));const pan=w.m.userData.pan;pan&&pan.color.set(w.s==='mal'?(Math.sin(t*6)>0?'#ff5a4f':'#7a1f2a'):w.s==='corre'?'#7dffd8':'#8fd0ff')}
const lado=w=>[w.x+(w.la||(w.x<9.2?1:-1))*1.4,w.z];
function va(w,d){const[n,q]=LUG[d];w.d=d;w.r0=[lado(w),...via(w.n,n),q];w.e='anda';w.i=0;w.v=0}
function vuelve(w){const n=w.d?LUG[w.d][0]:w.n;w.r0=[...via(n,w.n),lado(w),[w.x,w.z]];w.e='anda';w.i=0;w.v=1;w.d=0}
function vive(w,dt){const oc=w.s==='corre'||w.s==='mal';w.t-=dt;if(w.e==='mesa'){w.g=0;if(llama(w)&&!oc){const k=(enY(w)?[YR[w.id]]:w.sd==='t'?MESA.includes(w.id)?['tre'+MESA.indexOf(w.id)]:[]:['reu0','reu1','reu2','reu3']).find(k=>![...gente.values()].some(o=>o.d===k));if(k)va(w,k)}else if(!oc&&w.t<0){w.t=14+Math.random()*26;if([...gente.values()].filter(o=>o.e!=='mesa').length<5){const l=(w.sd==='t'?['tcafe','tpuf','tpuf2','cafe','patio']:w.id==='yo'?['yven','ysof','yven','cafe']:['cafe','sofa','sofa2','patio','patio2','tcafe']).filter(k=>![...gente.values()].some(o=>o.d===k));if(l.length)va(w,l[Math.floor(Math.random()*l.length)])}}}
 else if(w.e==='lugar'){w.g=LUG[w.d][2];if(oc||w.t<0||/^(reu|tre|yr)/.test(w.d)&&!llama(w))vuelve(w)}
 else{w.pri=oc||llama(w);const q=w.r0[w.i],dx=q[0]-w.px,dz=q[1]-w.pz,d=Math.hypot(dx,dz),p=dt*(w.pri?3.4:1.7);if(d<=p){[w.px,w.pz]=q;if(++w.i>=w.r0.length){w.e=w.v?'mesa':'lugar';w.t=w.v?12+Math.random()*24:8+Math.random()*9}}else{w.px+=dx/d*p;w.pz+=dz/d*p;w.g=Math.atan2(dx,dz)}if(!w.v&&oc&&w.i<w.r0.length&&w.e==='anda'){const cam=w.r0.slice(0,w.i).reverse();w.r0=[...cam,[w.x,w.z]];w.i=0;w.v=1;w.d=0}}}
// gato
const gato=new T.Group();sc.add(gato);gato.position.set(-11.6,0,-5.7);gato.rotation.y=.6;{const m=S(.24,'#e08a3c',0,.17,0,gato,1,12);m.scale.set(1,.7,1.5);S(.16,'#e08a3c',0,.24,.36,gato,1,12);for(const a of[-.08,.08])mete(new T.ConeGeometry(.05,.1,6),'#e08a3c',a,.4,.36,gato,0)}const cola=new T.Group();cola.position.set(0,.18,-.32);gato.add(cola);{const m=mete(new T.CapsuleGeometry(.04,.35,3,8),'#c8742c',0,0,-.18,cola,0);m.rotation.x=1.57}
const LUZ0=LUZ.length;
// camara
const VG=()=>sede==='t'?{a:.6,p:.9,d:cam.aspect<.7?78:cam.aspect<1?70:cam.aspect<1.35?48:39,c:V(-2.6,0,17.4)}:({a:.7,p:.82,d:cam.aspect<.7?165:cam.aspect<1?100:cam.aspect<1.35?80:69,c:V(-1.7,0,7.6)});let baja=0,act=null,meta=null,sigue=null,toca=0;const pt=new Map();
const enfoca=w=>{if(w.sd!==sede)iraSede(w.sd,1);sigue=w;meta={a:act.a,p:1.12,d:cam.aspect<1?13:9.5,c:V(w.px,.95,w.pz)};if(w.id==='yo'){sigue=null;meta={a:.16,p:1.05,d:cam.aspect<1?22:12.5,c:V(6.3,1.1,-6.7)}}},general=()=>{sigue=null;meta=VG()};
cv.onpointerdown=e=>{cv.focus({preventScroll:true});pt.set(e.pointerId,[e.clientX,e.clientY]);try{cv.setPointerCapture(e.pointerId)}catch{}toca=0};
const LI=(v,a,b)=>Math.min(b,Math.max(a,v)),DM=5,gira=v=>{meta.a+=v;if(quieto)cuadro(0,0)},enPiso=(x,y)=>{const r=cv.getBoundingClientRect(),q=new T.Raycaster();q.setFromCamera(new T.Vector2((x-r.left)/r.width*2-1,1-(y-r.top)/r.height*2),cam);const o=q.ray.origin,d=q.ray.direction;if(d.y>-.02)return null;return V(o.x-d.x*o.y/d.y,0,o.z-d.z*o.y/d.y)};
const topa=v=>{v.x=LI(v.x,-15,12);v.z=LI(v.z,-11,26);return v},paso=(de,ad)=>{sigue=null;const s=Math.sin(act.a),c=Math.cos(act.a);meta.c.x+=c*de-s*ad;meta.c.z+=-s*de-c*ad;topa(meta.c)};
const mueve=(dx,dy)=>{sigue=null;const k=.536*act.d/Math.max(200,cv.clientHeight),y=dy/Math.max(.35,Math.cos(act.p)),s=Math.sin(act.a),c=Math.cos(act.a);act.c.x-=(dx*c+y*s)*k;act.c.z-=(y*c-dx*s)*k;topa(act.c);meta.c.copy(act.c)};
const rota=(dx,dy)=>{meta.a=act.a-=dx*.006;meta.p=act.p=LI(act.p-dy*.005,.2,1.42)};
cv.onpointermove=e=>{const a=pt.get(e.pointerId);if(!a)return;const n=[e.clientX,e.clientY],dx=n[0]-a[0],dy=n[1]-a[1];toca+=Math.abs(dx)+Math.abs(dy);if(pt.size===2){const o=[...pt].find(q=>q[0]!==e.pointerId)[1],f=Math.hypot(a[0]-o[0],a[1]-o[1])/Math.max(10,Math.hypot(n[0]-o[0],n[1]-o[1]));meta.d=act.d=LI(act.d*f,DM,165);let g=Math.atan2(n[1]-o[1],n[0]-o[0])-Math.atan2(a[1]-o[1],a[0]-o[0]);g=Math.atan2(Math.sin(g),Math.cos(g));meta.a=act.a+=g;mueve(dx/2,dy/2)}else if(e.shiftKey||e.buttons&6)rota(dx,dy);else if(toca>5)mueve(dx,dy);pt.set(e.pointerId,n);if(toca>5)yaSe();if(quieto)cuadro(0,0)};
cv.ondblclick=e=>{const q=enPiso(e.clientX,e.clientY);if(!q)return;sigue=null;meta.c.copy(topa(q)).setY(.6);meta.d=Math.min(meta.d,cam.aspect<1?17:12);if(quieto)cuadro(0,0)};
const TEC={KeyW:'n',ArrowUp:'n',KeyS:'s',ArrowDown:'s',KeyA:'o',ArrowLeft:'o',KeyD:'e',ArrowRight:'e',KeyQ:'i',KeyE:'d',Equal:'m',NumpadAdd:'m',Minus:'l',NumpadSubtract:'l'},tec=new Set();let encima=false;caja.addEventListener('pointerenter',()=>encima=true);caja.addEventListener('pointerleave',()=>encima=false);cv.tabIndex=0;
const camina=dt=>{if(!tec.size)return;if(document.querySelector('dialog[open]')){tec.clear();return}const v=Math.max(3.2,act.d*.62)*dt,h=k=>tec.has(k)?1:0,x=h('e')-h('o'),y=h('n')-h('s'),l=Math.hypot(x,y)||1;if(x||y)paso(x/l*v,y/l*v);meta.a+=(h('d')-h('i'))*dt*1.5;const z=h('l')-h('m');if(z)meta.d=LI(meta.d*(1+z*dt*1.3),DM,165)};
addEventListener('keydown',e=>{const k=TEC[e.code];if(!k||e.ctrlKey||e.metaKey||e.altKey||/^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)||document.querySelector('dialog[open]')||!(caja.classList.contains('full')||encima||document.activeElement===cv))return;e.preventDefault();tec.add(k);yaSe();if(quieto){camina(.12);cuadro(0,0)}});addEventListener('keyup',e=>tec.delete(TEC[e.code]));addEventListener('blur',()=>tec.clear());
const yaSe=()=>{const a=$('ayu');if(a&&!a.dataset.y){a.dataset.y=1;setTimeout(()=>a.classList.add('fue'),2500)}};
cv.onpointerup=cv.onpointercancel=e=>{const uno=pt.size===1;pt.delete(e.pointerId);if(e.type==='pointerup'&&toca<6&&uno&&e.button===0){const r=cv.getBoundingClientRect(),rc=new T.Raycaster();rc.setFromCamera(new T.Vector2((e.clientX-r.left)/r.width*2-1,1-(e.clientY-r.top)/r.height*2),cam);let m=null;const ve_=(o,f)=>{const h=rc.intersectObject(o,true)[0];if(h&&(!m||h.distance<m[0]-.001))m=[h.distance,f]},pc_=w=>()=>{Ofi.elige(w.id);enfoca(w)};for(const w of gente.values()){ve_(w.r.g,pc_(w));ve_(w.m,pc_(w))}ve_(TAB,()=>{if(sede!=='t')iraSede('t');muestra('panelN')});ve_(pTab.g,()=>abreT('gastos'));ve_(pRut.g,()=>abreT('rutina'));ve_(pEnt.m,()=>abrePC('yo','entrenar'));ve_(pPre.m,()=>abrePC('previa','partidos'));ve_(pEst.m,()=>abrePC('awela','hoy'));if(m)m[1]()}};cv.oncontextmenu=e=>e.preventDefault();
cv.addEventListener('wheel',e=>{if(!caja.classList.contains('full')&&!e.ctrlKey)return;e.preventDefault();const v=meta.d,f=1+Math.sign(e.deltaY)*.09;meta.d=LI(v*f,DM,165);if(f<1){const q=enPiso(e.clientX,e.clientY);if(q){sigue=null;const u=1-meta.d/v;meta.c.x+=(q.x-meta.c.x)*u;meta.c.z+=(q.z-meta.c.z)*u;topa(meta.c)}}if(quieto)cuadro(0,0)},{passive:false});
function muda(){}
const zoom=f=>{meta.d=LI(meta.d*f,DM,165);if(quieto)cuadro(0,0)};$('zm').onclick=()=>zoom(.8);$('zn').onclick=()=>zoom(1.25);$('zi').onclick=()=>gira(-.5);$('zd').onclick=()=>gira(.5);$('bg').onclick=()=>{general();if(quieto)cuadro(0,0)};$('bn').onclick=()=>{noche=!noche;pon('panel-noche',noche);luz();if(quieto)cuadro(0,0)};
const full=v=>{caja.classList.toggle('full',v);document.body.style.overflow=v?'hidden':'';$('bf').textContent=v?'Salir':'Pantalla completa';mide();general()},chica=()=>caja.classList.contains('full')&&full(false);$('bf').onclick=()=>full(!caja.classList.contains('full'));addEventListener('keydown',e=>e.key==='Escape'&&chica());
let dV=0;function mide(){const w=cv.clientWidth,h=cv.clientHeight;if(!w||!h)return;R.setPixelRatio(Math.min(devicePixelRatio||1,2));R.setSize(w,h,false);cam.aspect=w/h;cam.updateProjectionMatrix();if(!act){act=VG();meta=VG();if(!quieto)act.d+=14}else if(!sigue&&VG().d!==dV)meta.d=VG().d;dV=VG().d;if(quieto)cuadro(0,0)}
const v3=V(0,0,0);function cartel(b,x,y,z){v3.set(x,y,z).project(cam);const w=cv.clientWidth,h=cv.clientHeight,X=(v3.x+1)/2*w,Y=(1-v3.y)/2*h,f=v3.z<1&&X>-30&&X<w+30&&Y>0&&Y<h+20;b.classList.toggle('mini',w<620&&act.d>72);b.style.visibility=f?'':'hidden';b.style.transform=`translate(-50%,-100%) translate(${X.toFixed(1)}px,${Y.toFixed(1)}px)`}
const dich=el('div',{className:'dich',hidden:true});$('tres').append(dich);
let codN=0;function pantPC(w){const s=w.scr;if(!s)return;if(w.id==='yo'){const l=resumYo(),f=JSON.stringify(l);if(f===s.s)return;s.s=f;const c=s.k.getContext('2d');c.fillStyle='#0d1b22';c.fillRect(0,0,600,344);c.fillStyle='#8a6420';c.fillRect(0,0,600,46);letra(c,'Mi panel',20,33,28);l.forEach(([t,x,k],i)=>{const X=16+i%2*290,Y=60+(i>>1)*140;c.fillStyle='#17313b';c.beginPath();c.roundRect(X,Y,278,128,14);c.fill();c.fillStyle=k;c.fillRect(X,Y+16,6,96);letra(c,t,X+22,Y+38,22,'#9fc3c9','left',245);const li=[''];c.font='700 28px system-ui,sans-serif';for(const p of String(x).split(' ')){const z=(li.at(-1)+' '+p).trim();if(c.measureText(z).width<245)li[li.length-1]=z;else li.push(p)}li.slice(0,2).forEach((v,j)=>letra(c,v,X+22,Y+76+j*34,28,'#fff','left',245))});s.tx.needsUpdate=true;return}const id=w.id,v=vivo[id],u=(LOG[id]||[]).find(r=>r.e!=='va'),cod=id==='codigo',f=v?'v'+v.x.length+v.t:cod?'c'+codN:'p'+(u?.f||0)+(corr[id]?.[1]||'');if(f===s.s)return;s.s=f;const c=s.k.getContext('2d'),W_=300,H=172;c.fillStyle=v?'#0b1f1a':'#0e1428';c.fillRect(0,0,W_,H);c.fillStyle=s.c;c.fillRect(0,0,W_,26);c.fillStyle='#fff';c.font='700 17px system-ui,sans-serif';c.textAlign='left';c.fillText(nombre(id),8,19,190);c.fillStyle=v?'#6be3a4':'#ffffff88';c.beginPath();c.arc(284,13,6,0,7);c.fill();
 let tx,mono_=cod&&(!v||/<html|<!doctype/i.test(v.x));if(v)tx=v.x||v.t;else if(cod){const z=fuenteDe()[1],n=codN%Math.min(z.length,6000);tx=z.slice(0,n+240)}else tx=u?u.t+'\n'+u.x:corr[id]?corr[id][1]:'Listo para trabajar';c.font=(mono_?'13px ui-monospace,Menlo,monospace':'600 16px system-ui,sans-serif');const an=mono_?37:32,li=[];for(const r of tx.slice(-900).split('\n')){let a='';for(const p of mono_?r.match(/.{1,37}/g)||['']:r.split(' ')){if(mono_){li.push(p);continue}if((a+' '+p).trim().length>an){li.push(a);a=p}else a=(a+' '+p).trim()}if(!mono_)li.push(a)}const mx=mono_?9:7,ve=v||cod?li.slice(-mx):li.slice(0,mx);ve.forEach((r,i)=>{c.fillStyle=mono_?['#9df0cf','#8fd0ff','#ffd166','#ffb0cc'][(r.length+i)%4]:v?'#d7ffee':'#c9d2ff';c.fillText(r,10,(mono_?42:48)+i*(mono_?15:19),282)});if(v){c.fillStyle='#6be3a4';c.fillRect(10+Math.min(270,c.measureText(ve.at(-1)||'').width+3),(mono_?32:35)+(ve.length-1)*(mono_?15:19),7,mono_?13:15)}s.tx.needsUpdate=true}
setInterval(()=>{if(document.hidden)return;codN+=26;const w=gente.get('codigo');if(w&&!vivo.codigo)pantPC(w)},420);
function cuadro(t,dt){if(!quieto)camina(dt);peces.forEach((o,i)=>{const u=t*(.35+i*.06)+i*1.7;o.position.set(13.45+Math.sin(u*1.3+i)*.12,.68+(i%3)*.12+Math.sin(u*2)*.03,-7.35+Math.sin(u)*.98);o.rotation.y=Math.cos(u)>0?0:Math.PI});amp.position.y=2.75+Math.sin(t*1.2)*.05;amp.children[4].rotation.y=t;
 for(const w of gente.values()){if(!quieto)vive(w,dt);pose(w,t,dt)}
 if(sigue)meta.c.set(sigue.px,.95,sigue.pz);if(quieto)act={...meta,c:meta.c.clone()};const k=quieto?1:Math.min(1,dt*3.2);for(const q of['a','p','d'])act[q]+=(meta[q]-act[q])*k;act.c.lerp(meta.c,k);const s=Math.sin(act.p)*act.d;cam.position.set(act.c.x+Math.sin(act.a)*s,act.c.y+Math.cos(act.p)*act.d,act.c.z+Math.cos(act.a)*s);cam.lookAt(act.c);{const f=caja.classList.contains('full')&&0?.27:0;baja+=(f-baja)*k;const w=cv.clientWidth,h=cv.clientHeight;baja>.004?cam.setViewOffset(w,h,0,h*baja,w,h):cam.view&&cam.clearViewOffset()}cam.updateMatrixWorld();
 const lento=[...gente.values()].some(w=>w.s==='corre')||junta.c?2.6:.6;holo.rotation.y=t*lento*.6;holo.rotation.x=Math.sin(t*.4)*.2;holo.position.y=1.75+Math.sin(t*1.4)*.07;aros[0].scale.setScalar(1+Math.sin(t*2)*.05);aros[2].position.y=.6+((t*.5)%1)*1.6;aros[2].material=aros[0].material;
 gotas.forEach((g,i)=>{const u=(t*.8+i/14)%1,a=i*2.4;g.position.set(1.3+Math.cos(a)*u*.7,1.15+u*.7-u*u*1.55,-.3+Math.sin(a)*u*.7)});cola.rotation.y=Math.sin(t*1.6)*.5;const b=Math.abs(Math.sin(t*2.1));pelota.position.set(-11.2+Math.sin(t*.35)*.5,.24+b*.45,7.7);pelota.rotation.x=t;
 const z=Ofi.sel&&gente.get(Ofi.sel);anillo.visible=!!z;if(z){anillo.position.set(z.px,.09,z.pz);anillo.material.opacity=.6+Math.sin(t*4)*.3}
tabl_?.forEach(([b,x])=>{cartel(b,x,1.85,-4.75);if(act.d>26)b.style.visibility='hidden'});for(const w of gente.values()){w.b.style.visibility='';cartel(w.b,w.px,1.9,w.pz)}{const w=hab().on&&hab().dice&&gente.get(hab().de);dich.hidden=!w;if(w){const tx=nombre(hab().de)+': '+hab().dice;if(dich.textContent!==tx)dich.replaceChildren(el('b',{textContent:nombre(hab().de)+': '}),hab().dice);w.b.style.visibility='hidden';cartel(dich,w.px,1.9,w.pz);const m=cv.clientWidth,a=dich.offsetWidth/2+8,x=Math.max(a,Math.min(m-a,(v3.x+1)/2*m)),y=Math.max(dich.offsetHeight+62,(1-v3.y)/2*cv.clientHeight-32);dich.style.transform=`translate(-50%,-100%) translate(${x.toFixed(1)}px,${y.toFixed(1)}px)`}}if(vac)cartel(vac.b,vac[0],1.5,vac[1]);R.render(sc,cam)}
Ofi.para();$('ofi').hidden=$('etiq').hidden=true;$('tres').hidden=false;caja.classList.add('t3');cv.setAttribute('aria-label','Oficina en 3D con una persona por proyecto. Los botones con nombre abren cada una.');luz();mide();muda();
let ver=true,ul=0;const t0=performance.now();new IntersectionObserver(e=>ver=e[0].isIntersecting).observe(cv);new ResizeObserver(mide).observe(cv);
Ofi3={foto(k){const w=gente.get('yo');if(!w)return;const g=w.r.g,p=g.position.clone(),a=g.rotation.y,c=new T.PerspectiveCamera(24,1,.1,60),f=sc.fog,v=w.r;g.position.set(0,60,0);g.rotation.y=.25;const al=[v.al,v.ar,v.pl,v.pr].map(o=>[o,o.rotation.x,o.userData.q.rotation.x]);al.forEach(([o])=>{o.rotation.x=0;o.userData.q.rotation.x=0});c.position.set(0,61.1,5.2);c.lookAt(0,60.8,0);const hi_=hemi.intensity,so_=sol.intensity;hemi.intensity=2.6;sol.intensity=1.6;hemi.color.set('#ffffff');const an=anillo.visible,W=cv.width,H=cv.height,q=k.width;anillo.visible=false;R.setPixelRatio(1);R.setSize(q,q,false);R.render(sc,c);const x=k.getContext('2d');x.drawImage(cv,0,0,q,q);al.forEach(([o,m,n])=>{o.rotation.x=m;o.userData.q.rotation.x=n});g.position.copy(p);g.rotation.y=a;hemi.intensity=hi_;sol.intensity=so_;luz();anillo.visible=an;mide();cuadro(0,0)},viste(){const w=gente.get('yo');if(!w)return;sc.remove(w.r.g);w.r=monito('yo');cuadro(0,0)},arma,chica,pcs(){for(const w of gente.values())pantPC(w)},reunion(v,s='c'){junta[s]=v||s==='t'&&platica.on;if(quieto)cuadro(0,0)},sede(){general();if(quieto)cuadro(0,0)},general,get g(){return gente}};arma();
if(!quieto){const ci=n=>{requestAnimationFrame(ci);if(!ver||document.hidden||n-ul<24)return;const dt=Math.min(.08,(n-ul)/1000);ul=n;cuadro((n-t0)/1000,dt)};requestAnimationFrame(ci)}else cuadro(0,0)})();
const id=()=>Date.now().toString(36)+Math.random().toString(36).slice(2,6);
$('fp').onsubmit=e=>{e.preventDefault();const f=e.target;D.proy.push({id:id(),n:f.n.value.trim(),t:f.t.value,u:web(f.u.value),d:f.d.value.trim()});f.reset();$('dp').open=false;guarda()};
$('fm').onsubmit=e=>{e.preventDefault();const f=e.target,m=+f.m.value.replace(/\D/g,'');f.m.setCustomValidity(m?'':'Escribe el monto en números');if(!m)return f.m.reportValidity();D.mov.push({id:id(),p:f.p.value,t:f.t.value,m,f:f.f.value,d:f.d.value.trim()});f.m.value=f.d.value='';$('dm').open=false;guarda()};
$('fm').m.oninput=e=>e.target.setCustomValidity('');$('fm').f.value=dia;
const vK=()=>{$('sia').textContent=clave?'IA conectada':'Conectar la IA'};vK();
$('fk').onsubmit=e=>{e.preventDefault();clave=e.target.k.value.trim();pon(KIA,clave);e.target.reset();$('dia').open=false;fallo={};vK();pinta();$('ave').textContent='Clave guardada. El equipo ya empieza a preparar sus reportes.';vRep();setTimeout(ronda,60000)};
$('qk').onclick=()=>{clave='';chat={};RE={l:[],v:[],auto:true,ult:{}};vRep();fallo={};entregas=[];try{localStorage.removeItem(KIA);localStorage.removeItem(KCH);localStorage.removeItem(KRE);localStorage.removeItem(KNO);localStorage.removeItem(KL);localStorage.removeItem(KRU);RUS=[];ruQ=''}catch{}vK();verEntregas();pinta();$('ave').textContent='Clave y conversaciones borradas.'};
$('ftm').append(micro(t=>{$('ave').textContent=t},t=>{$('ave').textContent='Dijiste: '+t;pideTodos(t,1)}));$('fim').append(micro(t=>{$('avt').textContent=t},t=>{$('avt').textContent='Dijiste: '+t;nuevoP(t)}));
$('ft').onsubmit=e=>{e.preventDefault();const q=e.target.q.value.trim();if(!q||mandando)return;if(!clave){$('dia').open=true;$('fk').k.focus();$('ave').textContent='Primero conecta la IA con tu clave.';return}e.target.reset();pideTodos(q)};
$('rh').onclick=()=>pideK()&&ronda(true);$('ra').onclick=()=>{RE.auto=!RE.auto;gR();if(RE.auto)ronda()};$('rm').onclick=()=>{masR=!masR;vRep()};$('ro').onclick=()=>{calla();const l=nuevosR().slice(0,8);if(!l.length)$('rav').textContent='No hay reportes nuevos para leer.';l.forEach(q=>{lee_(q.de,nombre(q.de)+' dice: '+q.t+'. '+q.x+(q.h?'. Para hoy: '+q.h:''));if(!RE.v.includes(q.id))RE.v.push(q.id)});gR()};
$('fc').onsubmit=e=>{e.preventDefault();const q=e.target.q.value.trim();if(!clave)return pideK();e.target.reset();conversa(q)};
$('gu').onclick=()=>{const a=el('a',{href:URL.createObjectURL(new Blob([JSON.stringify({...D,taller:W,gastos:GA,apps:Object.fromEntries(W.p.map(p=>[p.id,lee('panel-app-'+p.id,null)]).filter(z=>z[1])),notas:NO.l.filter(q=>q.fijo),reuniones:RUS,rutina:lee('mi-rutina-v1',null)},null,1)],{type:'application/json'})),download:'copia-panel.json'});a.click();$('av').textContent='Copia guardada en tus descargas.'};
$('ca').onclick=()=>$('ar').click();
$('ar').onchange=async e=>{try{const x=JSON.parse(await e.target.files[0].text());if(!Array.isArray(x.proy)||!Array.isArray(x.mov))throw 0;const n=limpio(x);for(const k of['proy','mov']){const v=new Set(D[k].map(q=>q.id));D[k].push(...n[k].filter(q=>!v.has(q.id)))}if(Array.isArray(x.taller?.p)){const v=new Set(W.p.map(q=>q.id));W.p.push(...x.taller.p.filter(q=>q&&q.id&&q.n&&!v.has(q.id)).map(q=>({id:String(q.id),n:String(q.n),idea:String(q.idea||''),plan:String(q.plan||''),ojo:String(q.ojo||''),dis:String(q.dis||''),html:q.html?segura(String(q.html)):'',f:String(q.f||''),pasos:q.pasos&&typeof q.pasos==='object'?q.pasos:undefined,obj:String(q.obj||''),tipo:String(q.tipo||''),sem:(Array.isArray(q.sem)?q.sem:[]).filter(z=>z&&z.t).map(z=>({q:String(z.q),t:String(z.t),ok:!!z.ok})),eq:(Array.isArray(q.eq)?q.eq:[]).filter(Array.isArray).map(z=>z.map(String))})));gT()}if(Array.isArray(x.gastos?.l)){const v=new Set(GA.l.map(g=>g.id));GA.l.push(...x.gastos.l.filter(g=>g&&g.id&&g.m>0&&g.f&&!v.has(g.id)));if(!GA.pre)GA.pre=+x.gastos.pre||0;if(!GA.meta.m&&x.gastos.meta)GA.meta={n:String(x.gastos.meta.n||''),m:+x.gastos.meta.m||0};pon(KG,GA)}for(const[k,v]of Object.entries(x.apps||{}))if(typeof v==='string'&&!lee('panel-app-'+k,null))pon('panel-app-'+k,v);if(Array.isArray(x.reuniones)){RUS.push(...x.reuniones.filter(q=>q&&q.id&&CONQ[q.con]&&TIPR[q.tipo]&&Array.isArray(q.l)&&!RUS.some(z=>z.id===q.id)));gRU()}if(Array.isArray(x.notas)){NO.l.push(...x.notas.filter(q=>q&&q.id&&q.t&&!NO.l.some(z=>z.id===q.id)).map(nota));gN()}if(x.rutina?.dias?.length&&!lee('mi-rutina-v1',null)?.dias?.length)pon('mi-rutina-v1',x.rutina);guarda();$('av').textContent='Copia cargada.'}catch{$('av').textContent='Ese archivo no es una copia del panel.'}e.target.value=''};
$('hoy').textContent=new Intl.DateTimeFormat('es-CL',{weekday:'long',day:'numeric',month:'long',timeZone:'America/Santiago'}).format(new Date());
$('sc').onclick=()=>iraSede('c');$('st').onclick=()=>iraSede('t');$('bs').onclick=()=>iraSede(sede==='c'?'t':'c');$('bbi').onclick=buscaIdeas;$('bco').onclick=coordina;
$('fi').onsubmit=e=>{e.preventDefault();const q=e.target.q.value.trim();if(!q||tarea||!pideK())return;e.target.reset();nuevoP(q)};$('apx').onclick=()=>$('app').close();$('app').onclose=()=>{$('apv').replaceChildren();appA=null};$('vent').onclose=()=>cierraV(1);$('venx').onclick=()=>$('vent').close();$('vent').addEventListener('click',e=>{if(e.target===$('vent'))$('vent').close()});eligeB=Ofi.elige;Ofi.elige=id=>{if(Ofi.sel===id&&$('pc').open)return;if(Ofi.sel!==id)eligeB(id);abrePC(id)};$('pcx').onclick=()=>$('pc').close();$('pc').onclose=cierraPC;$('pc').addEventListener('click',e=>{if(e.target===$('pc'))$('pc').close()});$('tabx').onclick=()=>$('tabl').close();$('tabl').onclose=()=>{$('tabc').replaceChildren();pinta()};$('tabl').addEventListener('click',e=>{if(e.target===$('tabl'))$('tabl').close()});$('tabb').onclick=()=>abreT('gastos');$('taba').onclick=()=>abreT();
$('fid').textContent=IDEAS.length?'Ideas busca solo, cuatro veces al día. Última búsqueda: '+IDEAS[0].f.split('-').reverse().join('/')+'.':'Cuando actives la búsqueda automática, aquí aparecerán ideas solas cuatro veces al día.';
pinta();vTaller();
const nov={};function vNov(){const l=Object.values(nov).flat().sort((a,b)=>b.f.localeCompare(a.f)).slice(0,6);if(l.length)$('nov').replaceChildren(...l.map(x=>el('li',{},el('span',{className:x.s==='mal'?'mal':'',textContent:x.p+({ok:' terminó su trabajo',am:' está trabajando',mal:' tuvo un problema'})[x.s]}),el('span',{className:'s',textContent:new Intl.DateTimeFormat('es-CL',{day:'numeric',month:'short',hour:'2-digit',minute:'2-digit',hour12:false,timeZone:'America/Santiago'}).format(new Date(x.f))}))));else $('nov').replaceChildren(el('li',{},el('span',{className:'s',textContent:'Todavía no hay novedades.'})))}
const mira=()=>FIJOS.forEach(async p=>{try{const r=await fetch(`https://api.github.com/repos/${p.repo}/actions/workflows/${p.wf}/runs?per_page=5`);if(!r.ok)throw 0;const ws=(await r.json()).workflow_runs,w=ws[0];nov[p.id]=ws.map(q=>({p:p.n,f:q.updated_at,s:q.status!=='completed'?'am':q.conclusion==='success'?'ok':'mal'}));
 if(!w)corr[p.id]=['s','Todavía no ha corrido'];else{const h=new Intl.DateTimeFormat('es-CL',{day:'numeric',month:'short',hour:'2-digit',minute:'2-digit',timeZone:'America/Santiago'}).format(new Date(w.updated_at));
 corr[p.id]=w.status!=='completed'?['am','Corriendo ahora']:w.conclusion==='success'?['ok','Funcionando. Última corrida: '+h]:['mal','La última corrida falló: '+h]}}catch{corr[p.id]=corr[p.id]||['s','No pude ver la última corrida']}pinta();vNov()});
vRep();vNotas();setTimeout(ronda,45000);setInterval(()=>document.hidden||ronda(),6e5);
mira();setInterval(()=>document.hidden||mira(),180000);
</script></body></html>
'''


def aviso(d, ofs):
    """Un mensaje cada manana: GitHub lo manda por correo y al telefono."""
    hora = datetime.datetime.now(ZoneInfo('America/Santiago')).hour
    if not (os.environ.get('AVISAR') == 'true' or os.environ.get('GITHUB_EVENT_NAME') == 'schedule' and 5 <= hora < 12) or d.get('aviso') == HOY:
        return
    repo = os.environ.get('GITHUB_REPOSITORY', 'usuario/abuela'); due = repo.split('/')[0]; url = f'https://{due}.github.io/{repo.split("/")[1]}/hoy/'
    f = datetime.date.fromisoformat(HOY); b = beneficios(f)
    l = [f'@{due}, la carpeta de hoy está lista: {url}', '']
    l += [f'- 8:00 Bencina: {b["bencina"][0]["monto"]} con {b["bencina"][0]["quien"]}, en {b["bencina"][0]["donde"]}' if b['bencina'] else '- 8:00 La lista de bencina venció: hay que revisarla.']
    l += [f'- 12:30 y 21:00 Ofertas: {len(ofs)} listas' if ofs else '- 12:30 Hoy no llegaron ofertas solas. Meli sugiere buscar: ' + ', '.join(x['q'] for x in ideas_meli())]
    l += [f'- 19:30 Cine: {b["cine"][0]["monto"]} con {b["cine"][0]["quien"]}, en {b["cine"][0]["donde"]}' if b['cine'] else '- 19:30 La lista de cine venció: hay que revisarla.']
    mas = [f'{TIPOS[k]}: {b[k][0]["donde"].split(",")[0]}, {b[k][0]["monto"].lower()}' for k in ('casa', 'zapatillas', 'juegos', 'rata') if b[k]]
    l += [f'- Producto o dato. {x}' for x in mas]
    pathlib.Path('/tmp/aviso.md').write_text('\n'.join(l), encoding='utf-8')
    pathlib.Path('/tmp/aviso.txt').write_text(f'Datos del {DIAS[f.weekday()].lower()} {f.day}/{f.month}: ' + (f'{len(ofs)} ofertas y ' if ofs else '') + ('bencina y cine listos' if b['bencina'] and b['cine'] else 'carpeta lista'), encoding='utf-8')
    d['aviso'] = HOY


WIDGET = r'''<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex"><title>Widget de la oficina</title><style>
:root{color-scheme:dark}body{margin:0 auto;max-width:600px;padding:20px 16px 60px;font:17px/1.5 system-ui,sans-serif;background:#141936;color:#f4f5ff}h1{font-size:28px;line-height:1.15;margin:8px 0}a{color:#ffd27a}ol{padding-left:24px}li{margin:0 0 12px;padding-left:4px}img{display:block;width:100%;border-radius:22px;margin:18px 0}button{width:100%;min-height:56px;border:0;border-radius:28px;background:#ffd27a;color:#2a1700;font:700 18px system-ui,sans-serif;cursor:pointer}button:focus-visible,a:focus-visible,summary:focus-visible{outline:3px solid #fff;outline-offset:3px}pre{overflow:auto;background:#0c1026;border-radius:14px;padding:14px;font-size:12px;user-select:all;-webkit-user-select:all}summary{min-height:44px;display:flex;align-items:center}.s{color:#b9c0e6;font-size:15px}</style></head><body>
<p><a href="../">Volver a la oficina</a></p><h1>Tu oficina en la pantalla del iPhone</h1><img src="oficina-media.jpg" alt="Vista de la oficina"><button id="b">Copiar el código</button>
<ol style="margin-top:22px"><li>Toca el botón de arriba para copiar el código.</li><li>Abre Scriptable y toca el signo más, arriba a la derecha.</li><li>Pega el código. Arriba, cámbiale el nombre a Oficina y toca Done.</li><li>Tócalo una vez para probarlo. Deberías ver la oficina.</li><li>En la pantalla de inicio, deja el dedo apretado en un espacio vacío, toca Editar, luego Agregar widget, y busca Scriptable.</li><li>Elige el tamaño y agrégalo. Después deja el dedo apretado sobre el widget, toca Editar widget y en Script elige Oficina.</li></ol>
<p class="s">La imagen es fija: Apple no deja que un widget se mueva. Al tocarlo se abre la oficina de verdad. Muestra lo que el equipo deja desde GitHub, no lo que guardas dentro del navegador.</p><details><summary>Ver el código</summary><pre id="c">// Oficina: widget para Scriptable
const BASE = '@@BASE@@';
const fm = FileManager.local(), dir = fm.cacheDirectory();
const guarda = n =&gt; fm.joinPath(dir, 'oficina-' + n);
async function datos(url, n) {
  try { const r = new Request(url); r.timeoutInterval = 12; const x = await r.loadJSON(); fm.writeString(guarda(n), JSON.stringify(x)); return x; }
  catch (e) { try { return JSON.parse(fm.readString(guarda(n))); } catch (_) { return null; } }
}
async function foto(n) {
  try { const r = new Request(BASE + n); r.timeoutInterval = 12; const i = await r.loadImage(); fm.writeImage(guarda(n), i); return i; }
  catch (e) { return fm.fileExists(guarda(n)) ? fm.readImage(guarda(n)) : null; }
}
const NOMBRE = { awela: 'Awela', previa: 'Previa', ali: 'Ali', meli: 'Meli', beni: 'Beni', cuentas: 'Cuentas', entrena: 'Entrenador', jefa: 'Jefa', ideas: 'Ideas', diseno: 'Diseño', codigo: 'Código', datos: 'Datos', pegas: 'Mercado', mkt: 'Marketing' };
const tam = config.widgetFamily || 'large', chico = tam === 'small', grande = tam === 'large' || tam === 'extraLarge';
const d = await datos(BASE + 'datos.json', 'datos.json') || {};
const usuario = BASE.split('/')[2].split('.')[0];
const pre = await datos('https://api.github.com/repos/' + usuario + '/previa/actions/workflows/actualizar.yml/runs?per_page=1', 'previa.json');
const f = new DateFormatter(); f.dateFormat = 'yyyy-MM-dd'; f.locale = 'es_CL';
const hoy = f.string(new Date());
const ofertas = (d.ofertas || []).filter(o =&gt; o.fecha === hoy).length;
let notas = (d.charlas || []).flatMap(c =&gt; c.notas || []).concat(d.reportes || []).filter(n =&gt; NOMBRE[n.de]).slice(0, 12).map(n =&gt; NOMBRE[n.de] + ': ' + n.t);
if (!notas.length) notas = ['pegas', 'mkt', 'ideas'].flatMap(k =&gt; ((d.pistas || {})[k] || []).slice(0, 3).map(x =&gt; NOMBRE[k] + ' encontró: ' + x.t));
const vuelta = Math.floor(Date.now() / 36e5), cuantas = chico ? 1 : grande ? 3 : 1;
const ver = notas.length ? Array.from({ length: Math.min(cuantas, notas.length) }, (_, i) =&gt; notas[(vuelta + i) % notas.length]) : ['El equipo todavía no deja novedades.'];

const w = new ListWidget(); w.backgroundColor = new Color('#141936'); w.url = BASE; w.setPadding(14, 16, 14, 16);
const img = await foto('hoy/' + (chico ? 'oficina-chica' : grande ? 'oficina-grande' : 'oficina-media') + '.jpg');
if (img) w.backgroundImage = img;
const pone = (t, tm, color, lineas, fuerte) =&gt; { const x = w.addText(t); x.font = fuerte ? Font.boldSystemFont(tm) : Font.systemFont(tm); x.textColor = new Color(color); x.lineLimit = lineas; x.minimumScaleFactor = 0.85; x.shadowColor = new Color('#000000', 0.7); x.shadowRadius = 3; return x; };
pone('Oficina', chico ? 14 : 17, '#FFFFFF', 1, true);
w.addSpacer();
for (const t of ver) { pone(t, chico ? 12 : 14, '#FFFFFF', chico ? 3 : 2, true); w.addSpacer(grande ? 6 : 4); }
const run = ((pre || {}).workflow_runs || [])[0];
const estado = [ofertas ? ofertas + (ofertas === 1 ? ' oferta hoy' : ' ofertas hoy') : 'Sin ofertas hoy'];
if (!chico &amp;&amp; run) estado.push(run.status !== 'completed' ? 'Previa actualizando' : run.conclusion === 'success' ? 'Previa al día' : 'Previa con problemas');
pone(estado.join('  ·  '), chico ? 11 : 13, '#FFD27A', 1, false);
w.refreshAfterDate = new Date(Date.now() + 30 * 60000);
if (config.runsInWidget) Script.setWidget(w); else await w.presentLarge();
Script.complete();
</pre></details>
<script>const b=document.getElementById('b');b.onclick=async()=>{const t=document.getElementById('c').textContent;try{await navigator.clipboard.writeText(t);b.textContent='Copiado. Ahora abre Scriptable'}catch{document.querySelector('details').open=true;getSelection().selectAllChildren(document.getElementById('c'));b.textContent='Cópialo de abajo, ya está marcado'}};</script></body></html>
'''

def faltan(d):
    return {'ali': all(os.environ.get(k) for k in ('ALI_KEY', 'ALI_SECRET', 'ALI_TRACKING')), 'ia': bool(os.environ.get('GEMINI_KEY')), 'oferta': bool(d.get('vistos')), 'error': d.get('ali_error', '')}


def main():
    d = json.loads(DATOS.read_text()) if DATOS.exists() else {'ofertas': [], 'vistos': {}}
    limite = (datetime.date.fromisoformat(HOY) - datetime.timedelta(days=45)).isoformat()
    d['vistos'] = {k: f for k, f in d['vistos'].items() if f >= limite}
    d['ofertas'] = [o for o in d['ofertas'] if o['fecha'] == HOY]
    if 'formulario' in sys.argv:
        nueva = leer_formulario()
        d['ofertas'] = [o for o in d['ofertas'] if o['id'] != nueva['id']] + [nueva]
    elif not all(os.environ.get(k) for k in ('ALI_KEY', 'ALI_SECRET', 'ALI_TRACKING')):
        print('Faltan las claves de AliExpress: por ahora solo van las ofertas del formulario.')
    elif not any(o['tienda'] == 'AliExpress' for o in d['ofertas']):
        try:
            d['ofertas'] += buscar_ali(set(d['vistos']))
            d.pop('ali_error', None)
        except Exception as x:
            d['ali_error'] = ' '.join(str(x).split())[:200] or type(x).__name__
            for k in ('ALI_KEY', 'ALI_SECRET', 'ALI_TRACKING'):
                d['ali_error'] = d['ali_error'].replace(os.environ[k], '***')
            print('  AliExpress no respondio bien:', d['ali_error'])
    for k in ('redes', 'cuentas'):
        d.get('pistas', {}).pop(k, None)
    d['reportes'] = [x for x in d.get('reportes', []) if x.get('de') != 'redes']
    if 'formulario' not in sys.argv:
        d['juegos'] = buscar_juegos() or [x for x in d.get('juegos', []) if x['hasta'] >= HOY]
    if 'formulario' not in sys.argv:
        d['productos'] = {'f': HOY, **buscar_productos()}
    PRODUCTOS.update({k: v for k, v in d.get('productos', {}).items() if k in TIPOS and d['productos']['f'] == HOY})
    JUEGOS[:] = [x for x in d.get('juegos', []) if x['hasta'] >= HOY]
    if 'formulario' not in sys.argv:
        d['pistas'] = {**d.get('pistas', {}), **{k: v for k, v in buscar_pistas().items() if v}}
    if 'formulario' not in sys.argv and os.environ.get('GEMINI_KEY'):
        rep = buscar_reportes(d.get('pistas', {}), d.get('reportes', []))
        d['reportes'] = (rep + d.get('reportes', []))[:24]
        print(f'  {len(rep)} reportes nuevos')
        d['charlas'] = []
        nuevas = buscar_ideas(d.get('ideas', []))
        d['ideas'] = (nuevas + d.get('ideas', []))[:24]
        print(f'  {len(nuevas)} ideas nuevas')
    ofs = []
    for o in d['ofertas']:
        try:
            ofs.append({**o, '_foto': foto(o['foto']), 'img': f"hoy/{o['id']}.jpg"})
        except Exception as x:
            print('  Sin foto, no va:', o['nombre'][:50], x)
            if 'formulario' in sys.argv and o['id'].startswith('ml-') and o is d['ofertas'][-1]:
                raise
    d['ofertas'] = [{k: v for k, v in o.items() if k not in ('_foto', 'img')} for o in ofs]
    d['vistos'].update({o['id']: HOY for o in ofs})
    carpeta = AQUI / 'hoy'
    carpeta.mkdir(exist_ok=True)
    (carpeta / '.gitkeep').touch()
    for viejo in carpeta.glob('*.jpg'):
        if not viejo.name.startswith(FIJAS):
            viejo.unlink()
    trabajos = [(AQUI / o['img'], historia(o)) for o in ofs]
    laminas = []
    if len(ofs) >= 2:
        serie = [portada()] + [lamina(o) for o in ofs[:8]] + [cierre()]
        laminas = [f'hoy/carrusel-{i}.jpg' for i in range(1, len(serie) + 1)]
        trabajos += [(AQUI / l, s) for l, s in zip(laminas, serie)]
    trabajos += ruta_cumple()
    for n in (0, 1):
        f = datetime.date.fromisoformat(HOY) + datetime.timedelta(days=n)
        trabajos += [(AQUI / f'hoy/dato-{k}-{n}{"" if i == 0 else "abc"[i]}.jpg', dato(k, f, [x])) for k, l in beneficios(f).items() if l and (n == 0 or k in ('bencina', 'cine')) for i, x in enumerate(l)]
    if trabajos:
        fotografiar(trabajos)
    repo = os.environ.get('GITHUB_REPOSITORY', 'usuario/abuela')
    (carpeta / 'index.html').write_text(pagina(ofs, laminas).replace('@@FORM@@', f'https://github.com/{repo}/issues/new?template=oferta.yml'), encoding='utf-8')
    (carpeta / 'rutina.html').write_text(RUTINA, encoding='utf-8')
    (carpeta / 'widget.html').write_text(WIDGET.replace('@@BASE@@', f"https://{repo.split('/')[0]}.github.io/{repo.split('/')[1]}/"), encoding='utf-8')
    panel = PANEL
    for k, v in {'USUARIO': repo.split('/')[0], 'FALTA': faltan(d), 'MELI': ideas_meli(), 'BENI': {**beneficios(datetime.date.fromisoformat(HOY)), 'dia': DIAS[datetime.date.fromisoformat(HOY).weekday()], 'fuentes': (json.loads((AQUI / 'beneficios.json').read_text(encoding='utf-8')).get('fuentes', {}) if (AQUI / 'beneficios.json').exists() else {})}, 'REPO': repo, 'OFERTAS': len(ofs), 'HOY': HOY, 'IDEAS': d.get('ideas', []), 'PISTAS': d.get('pistas', {}), 'REPS': d.get('reportes', []), 'CHARLAS': d.get('charlas', []),
                 'LISTA': [{k: o[k] for k in ('tienda', 'nombre', 'antes', 'ahora', 'aprox', 'link')} for o in ofs]}.items():
        panel = panel.replace(f'@@{k}@@', json.dumps(v, ensure_ascii=False).replace('<', '\\u003c'))
    (AQUI / 'index.html').write_text(panel, encoding='utf-8')
    aviso(d, ofs)
    DATOS.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'Listo: {len(ofs)} ofertas, {len(laminas)} laminas.')


if __name__ == '__main__':
    fijas() if 'fijas' in sys.argv else main()
