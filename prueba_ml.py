import urllib.request,re,time
def v(u):
    r=urllib.request.Request(u,headers={'User-Agent':'Mozilla/5.0 (awela-datitos)','Accept-Language':'es-CL'})
    try:
        with urllib.request.urlopen(r,timeout=30) as f:return f.status,f.geturl(),f.read().decode('utf-8','replace')
    except urllib.error.HTTPError as e:return e.code,u,e.read().decode('utf-8','replace')
    except Exception as e:return type(e).__name__,u,str(e)
s,u,h=v('https://articulo.mercadolibre.cl/robots.txt');print('robots',s,len(h));print(h[:1800])
for x in('https://articulo.mercadolibre.cl/MLC-1536376967-ventilador-electrico-de-mesa-giratorio-silencioso-_JM','https://articulo.mercadolibre.cl/MLC-2443390968-ventilador-inalambrico-_JM'):
    time.sleep(3);s,u,h=v(x);print('---',s,u[:160],len(h));print(re.findall(r'<title[^>]*>([^<]*)',h)[:1]);print(re.findall(r'<meta[^>]+(?:og:|twitter:|itemprop)[^>]*>',h)[:14]);print(re.findall(r'aria-label="[^"]*pesos[^"]*"',h)[:8]);print(re.findall(r'"@type":"Product".{0,500}',h)[:1]);print('texto',re.sub(r'\s+',' ',re.sub(r'<script.*?</script>|<style.*?</style>|<[^>]+>',' ',h,flags=re.S))[:300])
for x in('https://api.mercadolibre.com/items/MLC1536376967','https://http2.mlstatic.com/robots.txt'):
    s,u,h=v(x);print('---',x,s,h[:200])
