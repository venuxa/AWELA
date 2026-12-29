"""Abre la oficina como una visita, deja que Carlos calcule y guarda en recos.json lo que recomienda.
Asi Elisa puede revisar los resultados aunque nadie haya entrado ese dia."""
import datetime, json, os, sys
from playwright.sync_api import sync_playwright

URL = os.environ.get('OFICINA', 'https://venuxa.github.io/AWELA/')
try:
    viejas = json.load(open('recos.json', encoding='utf8'))['l']
except FileNotFoundError:
    viejas = []

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get('CHROME') or None, args=['--no-sandbox'])
    # las horas de los partidos estan en hora de Chile
    g = b.new_context(timezone_id='America/Santiago', locale='es-CL').new_page()
    g.goto(URL, wait_until='domcontentloaded')
    g.wait_for_function("dato.e==='listo'||dato.e==='error'||dato.e==='mal'", timeout=120000)
    estado, nuevas, n = g.evaluate('[dato.e,RC,(dato.m||[]).length]')
    b.close()
if estado != 'listo':
    sys.exit('La oficina no pudo leer los partidos')

hay = {r['id'] for r in viejas}
nuevas = [r for r in nuevas if r['id'] not in hay]
corte = (datetime.date.today() - datetime.timedelta(days=120)).isoformat()
todas = sorted((r for r in viejas + nuevas if r['f'][:10] >= corte), key=lambda r: (r['f'], r['id']), reverse=True)
print(f'{n} opciones miradas, {len(nuevas)} recomendaciones nuevas, {len(todas)} guardadas')
if nuevas or not viejas:
    with open('recos.json', 'w', encoding='utf8') as f:
        f.write('{"l":[\n' + ',\n'.join(json.dumps(r, ensure_ascii=False, separators=(',', ':')) for r in todas) + '\n]}\n')
