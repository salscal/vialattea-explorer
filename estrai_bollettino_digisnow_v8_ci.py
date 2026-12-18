#!/usr/bin/env python3
"""Estrattore sperimentale V8 del bollettino pubblico Digisnow.
Esecuzione Windows: py estrai_bollettino_digisnow_v8.py
Requisiti: py -m pip install playwright; py -m playwright install chromium
Non richiede credenziali MQTT. Non aggiorna Vialattea Explorer.
"""
import csv
import os
import json
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from playwright.sync_api import sync_playwright

URL = 'https://bulletin.digisnow.app/vialattea/it'
SECTORS = ['SESTRIERE', "SAUZE D'OULX", 'CESANA-SANSICARIO', 'CESANA-CLAVIERE', 'MONTGENÈVRE']
OUT = Path(__file__).resolve().parent
SECTOR_CARDS = 'div.flex.flex-wrap.mb-1 > div'
GREEN, RED = '#3AAA35', '#E30613'

# L'estrattore usa il titolo della tabella attiva come delimitatore.
# Gli impianti spesso hanno un solo SVG (stato); le piste ne hanno 2 o 3.
EXTRACT = r'''(kind) => {
  // Le righe operative hanno un simbolo di stato verde/rosso/azzurro.
  // Le sei schede del bollettino neve NON hanno tale simbolo.
  const STATUS = new Set(['#3AAA35','#E30613','#3ABFF8']);
  const candidates = [...document.querySelectorAll('div.items-center.border-gray-100')];
  const rows=[];
  for (const row of candidates) {
    if (!row.getClientRects().length) continue;
    const svgs=[...row.querySelectorAll('svg')];
    if (svgs.length < 2) continue;
    const last=svgs[svgs.length-1];
    const colors=[...new Set([...last.querySelectorAll('[fill]')]
      .map(x=>(x.getAttribute('fill')||'').toUpperCase()))];
    if (!colors.some(c=>STATUS.has(c))) continue;
    // La prima icona identifica il tipo; l'ultima identifica lo stato.
    // Il nome e l'orario sono testo della riga, non della legenda.
    const full=row.innerText.replace(/\s+/g,' ').trim();
    const time=(full.match(/\b\d{1,2}:\d{2}\s*[-–]\s*\d{1,2}:\d{2}\b/)||[])[0]||null;
    let nameNode=[...row.children].find(e=>e.classList.contains('min-w-0') && e.textContent.trim());
    let name=nameNode ? nameNode.textContent.replace(/\s+/g,' ').trim() :
      full.replace(/\b\d{1,2}:\d{2}\s*[-–]\s*\d{1,2}:\d{2}\b/g,'').trim();
    if (!name || name.length>130 || /^(PISTE|IMPIANTI)$/i.test(name)) continue;
    rows.push({name,time,colors,svg_count:svgs.length});
  }
  return {rows, candidate_count:candidates.length,
    error: rows.length ? null : 'Nessuna riga operativa con simbolo di stato'};
}'''

# Diagnostica dedicata agli impianti: ricerca righe tramite nome + orario + stato,
# senza dipendere dalla classe usata per le piste.
LIFT_EXTRACT = r'''() => {
  const TIME=/\b\d{1,2}:\d{2}\s*[-–]\s*\d{1,2}:\d{2}\b/;
  const STATUS=new Set(['#3AAA35','#E30613','#3ABFF8']);
  const names=[...document.querySelectorAll('main div.w-full')].filter(e=>
    e.getClientRects().length && !e.querySelector('*') &&
    /^(SC\s|SG\d|TC\d|TSD|TMX|TX\*|TP[ .]|FV\s)/i.test(e.textContent.trim()));
  const rows=[], samples=[], seen=new Set();
  for(const nameEl of names){
    const name=nameEl.textContent.replace(/\s+/g,' ').trim();
    let node=nameEl.parentElement;
    let found=null;
    // Il nome e in div.w-full, ma orario e stato sono in DIV fratelli.
    for(let depth=0;depth<6 && node;depth++,node=node.parentElement){
      const text=node.innerText||'';
      const time=(text.match(TIME)||[])[0];
      const svg=[...node.querySelectorAll('svg')];
      const statusSvg=svg.findLast ? svg.findLast(x=>[...x.querySelectorAll('[fill]')].some(p=>STATUS.has((p.getAttribute('fill')||'').toUpperCase()))) :
        [...svg].reverse().find(x=>[...x.querySelectorAll('[fill]')].some(p=>STATUS.has((p.getAttribute('fill')||'').toUpperCase())));
      if(time && statusSvg){
        const colors=[...new Set([...statusSvg.querySelectorAll('[fill]')].map(p=>(p.getAttribute('fill')||'').toUpperCase()))];
        found={name,time,colors,svg_count:svg.length,depth};
        break;
      }
    }
    if(found && !seen.has(name)) {seen.add(name);rows.push(found);}
    else if(samples.length<8) samples.push({name,html:nameEl.parentElement?.parentElement?.outerHTML.slice(0,5500)||'',reason:'Orario/stato non localizzati'});
  }
  return {rows,candidate_count:names.length,samples,
    error:rows.length?null:'Nessun impianto riconosciuto: controllare diagnostica HTML'};
}'''

def click_tab(page, label):
    # The detail view has exact text tabs 'Piste' and 'Impianti'.
    candidates=page.get_by_text(re.compile(r'^\s*'+re.escape(label)+r'\s*$',re.I)).filter(visible=True)
    for i in range(candidates.count()):
        try:
            candidates.nth(i).click(timeout=2500)
            return True
        except Exception:
            pass
    return False

def main():
    assets=[]; diagnostics=[]
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=os.getenv("CI", "").lower() == "true")
        page=browser.new_page(viewport={'width':1500,'height':1000},locale='it-IT')
        page.goto(URL,wait_until='domcontentloaded',timeout=60000)
        print('Attendo il caricamento dei dati pubblici (12 secondi)...',flush=True)
        page.wait_for_timeout(12000)
        for index,sector in enumerate(SECTORS):
            # Always go back to the overview before choosing a new sector.
            page.goto(URL,wait_until='domcontentloaded',timeout=60000)
            page.wait_for_timeout(6000)
            cards=page.locator(SECTOR_CARDS)
            found=cards.count()
            sector_ok=False
            if found==5:
                try:
                    cards.nth(index).locator('button').click(timeout=5000)
                    sector_ok=True
                except Exception as exc:
                    print(f'Errore apertura {sector}: {exc}',flush=True)
            else:
                print(f'ATTENZIONE: attesi 5 settori, trovati {found}',flush=True)
            page.wait_for_timeout(2200)
            for kind,tab in [('lift','Impianti'),('slope','Piste')]:
                tab_ok=click_tab(page,tab) if sector_ok else False
                page.wait_for_timeout(1700)
                # Scroll for screenshot only. DOM extraction reads all rendered rows.
                result=page.evaluate(LIFT_EXTRACT if kind=='lift' else EXTRACT,kind) if sector_ok and tab_ok else {'rows':[], 'error':'Selezione non riuscita'}
                rows=result['rows']
                if kind=='lift':
                    (OUT/f'digisnow_v8_{index+1}_lift_diagnostic.json').write_text(
                        json.dumps({'sector':sector,**result},ensure_ascii=False,indent=2),encoding='utf-8')
                screenshot=f'digisnow_v8_{index+1}_{kind}.png'
                page.screenshot(path=str(OUT/screenshot),full_page=False)
                for row in rows:
                    colors=row['colors']
                    status=('open' if GREEN in colors and RED not in colors else
                            'closed' if RED in colors and GREEN not in colors else 'unknown')
                    assets.append({'sector':sector,'kind':kind,'display_name':row['name'],
                                   'time':row['time'],'status':status,'status_colors':colors,
                                   'svg_count':row['svg_count'],'id':None})
                diagnostics.append({'sector':sector,'kind':kind,'cards_found':found,
                                    'sector_selected':sector_ok,'tab_selected':tab_ok,
                                    'rows':len(rows),'error':result.get('error'),'candidate_count':result.get('candidate_count'),'screenshot':screenshot})
                print(f'{sector} / {tab}: {len(rows)} righe (settore={sector_ok}, scheda={tab_ok}, errore={result.get("error")})',flush=True)
        browser.close()
    data={'source_url':URL,'extracted_at':datetime.now(ZoneInfo('Europe/Rome')).isoformat(),
          'method':'DOM experimental v8: section-specific extraction','warning':'ID Digisnow non verificati: non usare per aggiornamento automatico della mappa.',
          'diagnostics':diagnostics,'assets':assets}
    (OUT/'bollettino_estratto_v8.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    with (OUT/'report_estrazione_v8.csv').open('w',encoding='utf-8-sig',newline='') as f:
        cols=['sector','kind','display_name','time','status','id','svg_count','status_colors']
        writer=csv.DictWriter(f,fieldnames=cols);writer.writeheader()
        for row in assets:writer.writerow({**row,'status_colors':' '.join(row['status_colors'])})
    print('Creati bollettino_estratto_v8.json e report_estrazione_v8.csv')
    if any(not d['sector_selected'] or not d['tab_selected'] or not d['rows'] for d in diagnostics):
        print('ATTENZIONE: estrazione incompleta; controllare diagnostics e screenshot. Non pubblicare su GitHub.')

if __name__=='__main__':main()
