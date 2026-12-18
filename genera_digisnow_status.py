#!/usr/bin/env python3
"""Converte estrazione Digisnow V8 in JSON compatibile con Vialattea Explorer.
Non pubblica dati e non sovrascrive il precedente digisnow-status.json.
"""
import argparse
import csv
import json
import os
import tempfile
from collections import Counter
from pathlib import Path

SECTORS = {'SESTRIERE', "SAUZE D'OULX", 'CESANA-SANSICARIO', 'CESANA-CLAVIERE', 'MONTGENÈVRE'}
KINDS = {'slope', 'lift'}
STATUSES = {'open', 'closed', 'reserved', 'out-of-period', 'unknown'}

def run():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--input', default='bollettino_estratto_v8.json')
    ap.add_argument('--mapping', default='corrispondenza_bollettino_digisnow.csv')
    ap.add_argument('--output', default='digisnow-status_generato.json')
    ap.add_argument('--report', default='report_conversione_digisnow.json')
    ap.add_argument('--expected', type=int, default=399)
    args = ap.parse_args()
    data = json.loads(Path(args.input).read_text(encoding='utf-8-sig'))
    rows = data.get('assets')
    if not isinstance(rows, list) or len(rows) != args.expected:
        raise ValueError(f'Estrazione incompleta: {len(rows) if isinstance(rows,list) else "nessuna lista"}; attese {args.expected} voci')
    with open(args.mapping, encoding='utf-8-sig', newline='') as f:
        mapping = list(csv.DictReader(f, delimiter=';'))
    lookup = {}
    for m in mapping:
        if m['esito'] not in ('UNIVOCO_NOME', 'NON_TROVATO'):
            continue
        key = (m['settore_bollettino'], m['tipo'], m['nome_bollettino'])
        if key in lookup:
            raise ValueError(f'Duplicato nella tabella: {key}')
        lookup[key] = m
    found = set()
    ids = set()
    converted = []
    excluded = []
    combos = set()
    for item in rows:
        key = (item['sector'], item['kind'], item['display_name'])
        if key in found:
            raise ValueError(f'Duplicato nel bollettino: {key}')
        found.add(key)
        combos.add((item['sector'], item['kind']))
        if key not in lookup:
            raise ValueError(f'Voce assente dalla tabella: {key}')
        status = item['status']
        if status not in STATUSES:
            raise ValueError(f'Stato non riconosciuto: {key} = {status}')
        m = lookup[key]
        if m['esito'] == 'NON_TROVATO':
            excluded.append({'sector': key[0], 'kind': key[1], 'name': key[2], 'reason': 'nessun ID verificato'})
            continue
        id_ = m['id_digisnow'].strip()
        if not id_:
            raise ValueError(f'ID vuoto: {key}')
        ident = (item['kind'], id_)
        if ident in ids:
            raise ValueError(f'ID duplicato: {ident}')
        ids.add(ident)
        converted.append({'kind': item['kind'], 'id': id_, 'status': status, 'updated': None})
    if combos != {(s,k) for s in SECTORS for k in KINDS}:
        # Use explicit expected combinations, not mere nonempty total.
        expected_combos = {(s,k) for s in SECTORS for k in KINDS}
        raise ValueError(f'Sezioni mancanti o inattese: {expected_combos - combos}; inattese: {combos - expected_combos}')
    if len(converted) != 397 or len(excluded) != 2:
        raise ValueError(f'Copertura inattesa: {len(converted)} associati, {len(excluded)} esclusi; nessun file aggiornato')
    captured = data.get('extracted_at')
    if not captured:
        raise ValueError('Timestamp estrazione mancante')
    result = {'source': 'Digisnow public bulletin via Playwright V8', 'captured': captured, 'assets': converted}
    report = {'captured': captured, 'extracted': len(rows), 'mapped': len(converted), 'excluded': excluded,
              'statuses': dict(Counter(x['status'] for x in converted)),
              'note': 'updated=null: il bollettino non fornisce il timestamp per singolo asset; captured indica la lettura della pagina. unknown non significa chiuso.'}
    for target, obj in [(args.output, result), (args.report, report)]:
        path = Path(target)
        fd, tmp = tempfile.mkstemp(prefix='.digisnow_', dir=str(path.parent.resolve()), text=True)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(obj, f, ensure_ascii=False, indent=2)
                f.write('\n')
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
    print(f'OK: {len(converted)} associati; {len(excluded)} esclusi. File: {args.output}; report: {args.report}')

if __name__ == '__main__':
    run()
