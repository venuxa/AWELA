"""La Abuela Dateada: busca ofertas, dibuja las boletas y arma la pagina del dia.

  python abuela.py            busca 3 ofertas nuevas en AliExpress y rehace todo
  python abuela.py formulario agrega la oferta de Mercado Libre que llego por el formulario

Claves (secretos de GitHub): ALI_KEY, ALI_SECRET, ALI_TRACKING
"""
import base64, datetime, hashlib, html, json, math, os, pathlib, re, sys, time, urllib.parse, urllib.request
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
    r = urllib.request.Request(url, data=datos, headers={'User-Agent': 'Mozilla/5.0 (abuela-dateada)'})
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
def pagina(ofs, laminas):
    v = int(time.time()); e = html.escape
    def boton(txt, copia): return f'<button data-c="{e(copia)}">{txt}</button>'
    def bajar(src, nombre): return f'<button class="g" data-f="{src}?{v}" data-n="{nombre}">Guardar imagen</button>'
    tarjetas = ''.join(
        f'<article><img src="{o["img"]}?{v}" alt="{e(o["nombre"])}" loading="lazy"><div><h2>{e(o["nombre"][:70])}</h2><p>{e(o["tienda"])} · {clp(o["ahora"])}</p>'
        f'{bajar(o["img"], o["id"] + ".jpg")}{boton("Copiar link", o["link"])}</div></article>' for o in ofs)
    texto = 'Datos de hoy para la casa\n\n' + '\n'.join(f'· {renglones(o["nombre"], 30, 2)[0].capitalize()}: {clp(o["ahora"])}' for o in ofs) + '\n\nPublicidad: contiene links de afiliado. Los precios pueden cambiar.\n#ofertaschile #hogar #datos'
    car = ''.join(f'<figure><img src="{l}?{v}" alt="Lámina {i}" loading="lazy">{bajar(l, f"carrusel-{i}.jpg")}</figure>' for i, l in enumerate(laminas, 1))
    seccion = f'<h1>Carrusel</h1><div class="fila">{car}</div>{boton("Copiar texto del carrusel", texto)}' if laminas else ''
    return f'''<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<title>La Abuela Dateada: hoy</title><style>
body{{margin:0 auto;max-width:720px;padding:20px 16px 60px;font:17px/1.45 system-ui,sans-serif;background:#FFF4F7;color:{INK}}}
h1{{font-size:26px;margin:28px 0 12px}}h2{{font-size:17px;margin:0;line-height:1.3}}p{{margin:4px 0 12px;color:#5b4b52}}
article{{display:grid;grid-template-columns:42% 1fr;gap:16px;padding:16px 0;border-top:2px solid #F1C9D7}}img{{width:100%;border-radius:12px;display:block}}
button,.nueva{{display:block;box-sizing:border-box;width:100%;min-height:48px;margin:0 0 10px;padding:12px;border:2px solid {TE};border-radius:12px;background:#fff;color:{TO};font:600 16px system-ui,sans-serif;text-align:center;text-decoration:none;cursor:pointer}}
button.g,.nueva{{background:{TE};color:#fff}}button:focus-visible,.nueva:focus-visible{{outline:3px solid {GO};outline-offset:2px}}
.fila{{display:flex;gap:12px;overflow-x:auto;padding-bottom:12px}}figure{{margin:0;flex:0 0 200px}}figure button{{margin-top:10px}}</style></head><body>
<h1>Datos del {HOY[8:]}/{HOY[5:7]}</h1><a class="nueva" href="@@FORM@@">Agregar oferta de Mercado Libre</a>{tarjetas or "<p>Todavía no hay ofertas de hoy.</p>"}{seccion}
<script>
const avisa=(b,t)=>{{const a=b.dataset.t||(b.dataset.t=b.textContent);b.textContent=t;setTimeout(()=>b.textContent=a,1800)}};
document.addEventListener('click',async ev=>{{const b=ev.target.closest('button');if(!b)return;
 if(b.dataset.c){{try{{await navigator.clipboard.writeText(b.dataset.c);avisa(b,'Copiado')}}catch(_){{prompt('Copia esto:',b.dataset.c)}}return}}
 try{{const f=new File([await (await fetch(b.dataset.f)).blob()],b.dataset.n,{{type:'image/jpeg'}});
  if(matchMedia('(pointer:coarse)').matches&&navigator.canShare&&navigator.canShare({{files:[f]}}))await navigator.share({{files:[f]}});
  else{{const a=document.createElement('a');a.href=URL.createObjectURL(f);a.download=b.dataset.n;a.click();avisa(b,'Guardada')}}}}
 catch(x){{if(x.name!=='AbortError')avisa(b,'No se pudo, prueba de nuevo')}}}});
</script></body></html>'''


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
        d['ofertas'] += buscar_ali(set(d['vistos']))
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
        viejo.unlink()
    trabajos = [(AQUI / o['img'], historia(o)) for o in ofs]
    laminas = []
    if len(ofs) >= 2:
        serie = [portada()] + [lamina(o) for o in ofs[:8]] + [cierre()]
        laminas = [f'hoy/carrusel-{i}.jpg' for i in range(1, len(serie) + 1)]
        trabajos += [(AQUI / l, s) for l, s in zip(laminas, serie)]
    if trabajos:
        fotografiar(trabajos)
    repo = os.environ.get('GITHUB_REPOSITORY', 'usuario/abuela')
    (AQUI / 'index.html').write_text(pagina(ofs, laminas).replace('@@FORM@@', f'https://github.com/{repo}/issues/new?template=oferta.yml'), encoding='utf-8')
    DATOS.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'Listo: {len(ofs)} ofertas, {len(laminas)} laminas.')


if __name__ == '__main__':
    main()
