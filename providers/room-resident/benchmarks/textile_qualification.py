"""Verify paired physical receipts and summarize costs. Requires only Python 3."""
from collections import defaultdict
from pathlib import Path
from statistics import mean
from math import ceil, isclose
import json

ROOT = Path(__file__).parent / 'results' / 'textile-second-20261227'


def read(name):
    return [json.loads(line) for line in (ROOT / name).read_text().splitlines()]


def verify(test, label):
    if not test:
        raise ValueError(label)


def ranks(times):
    t = sorted(times)
    return [round(t[ceil(len(t)*q)-1], 3) for q in (.5, .95, .99)]


def summary(rows):
    wall = mean(r['wallMs'] for r in rows)
    return dict(wallMs=round(wall, 2), cpuMs=round(mean(r['cpuMs'] for r in rows), 2),
                rate=round(1000 * mean(r['acceptedS'] for r in rows) / wall, 6),
                ranks=ranks([i[0] for r in rows for i in r['intervals']]),
                rssKiB=max(r['processPeakRssKiB'] for r in rows))


def compare(series, rows, repeats, count, audit=False):
    pairs = defaultdict(dict)
    for row in rows:
        verify(row['status'] == 0, [series, row['group'], row['status']])
        for m in row['diagnostic']:
            if not m.get('intervals'):
                continue
            name = m['name'] if row['group'] in ('replay', 'loose') else row['group']
            key = (name, row['round'])
            verify(row['variant'] not in pairs[key], key)
            pairs[key][row['variant']] = m
    verify(len(pairs) == repeats * count, [series, 'missing samples'])
    keys = ['acceptedS', 'acceptedContactNodes', 'acceptedUnresolvedJ', 'retries', 'substeps']
    if audit:
        keys += ['stateSha256', 'staticEndpoints', 'sweptResponses']
    for key, pair in pairs.items():
        a, b = pair['baseline'], pair['candidate']
        for m in a, b:
            verify(m['audit'] == audit, key)
            verify(isclose(sum(r[2] for r in m['intervals']), m['acceptedS']), key)
            verify(all((r[3] == 'accepted') == (r[2] > 0) for r in m['intervals']), key)
        verify([r[2:] for r in a['intervals']] == [r[2:] for r in b['intervals']], key)
        for k in keys:
            verify(a[k] == b[k], [series, key, k])
    for name in sorted({key[0] for key in pairs}):
        samples = [pairs[name, i] for i in range(repeats)]
        if audit:
            b = samples[0]['candidate']
            print(series, name, b['sweptResponses'], b['staticEndpoints'])
        else:
            print(series, name, *(summary([pair[arm] for pair in samples])
                                  for arm in ('baseline', 'candidate')))


def main():
    compare('Linux', read('paired.jsonl'), 2, 11)
    compare('Separate', read('isolated.jsonl'), 2, 5)
    compare('Preflight', read('trial-only.jsonl'), 2, 4)
    compare('Audit', read('audit.jsonl'), 1, 11, True)
    mac = json.loads((ROOT / 'hosts.json').read_text())
    compare('M2', mac['core'], 2, 9)
    a, b = mac['a'], mac['b']
    for k in ('stateSha256', 'sweptResponses', 'staticEndpoints'):
        verify(a['PinkWitness.err'][0][k] == b['PinkWitness.err'][0][k], k)
    for left, right in (('a', 'b'), ('x', 'y')):
        x, y = (mac[k]['quilt'][0] for k in (left, right))
        for k in ('fixture', 'trajectory', 'accepted', 'rejected', 'simulatedS', 'final'):
            verify(x[k] == y[k], ['quilt', left, right, k])
    for rows in [read('../textile-restoration-linux-20261227.jsonl'),
                 [a['restore'][0], b['restore'][0]]]:
        for row in rows:
            verify(row['acceptedSeconds'] == 0, 'restoration clock')
            for k in ('directionsSha256', 'endpointsSha256', 'report'):
                verify(row[k] == rows[0][k], ['restoration', k])
    remote = mac['remote']
    verify(len(remote) == 2 and remote[0]['frames'] == remote[1]['frames']
           and len(remote[0]['frames']) == 6, 'remote acceptance')
    for r in remote:
        frames = [s for s in r['stats'] if s['kind'] == 'frame']
        print(r['variant'], {key: sum(s[key] for s in frames) for key in ('computeMs', 'wallMs')},
              'wall ranks', ranks([s['wallMs'] for s in frames]))


if __name__ == '__main__':
    main()
