"""One controlled operation per invocation. Traffic changes are confined to this lab."""
from datetime import datetime, timezone
import json
import os
import re
import subprocess
import uuid
import sys
import time

SUB = 'f1c89731-86b0-4cd4-bd2d-f2347c1d62d2'
RG = 'rg-migration-dev'
APP = 'api-migration'
PROBE = 'job-api-health'
REPO = 'acrbooks8520acaa4d.azurecr.io/bookshelf-api@'
TARGET = ['-g', RG, '-n', APP]


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def az(*args):
    output = subprocess.check_output(['az', *args, '--only-show-errors', '-o', 'json'],
                                     text=True, timeout=300)
    return json.loads(output) if output.strip() else None


def app():
    return az('containerapp', 'show', *TARGET)


def revision(name):
    return az('containerapp', 'revision', 'show', *TARGET, '--revision', name)['properties']


def weights():
    props = app()['properties']
    ingress = props['configuration']['ingress']
    check(not ingress['external'], 'Unexpected public ingress')
    check(props['configuration']['activeRevisionsMode'].lower() == 'multiple', 'Need multiple revision mode')
    return {(props['latestReadyRevisionName'] if row.get('latestRevision') else row['revisionName']): row['weight']
            for row in ingress['traffic'] if row.get('weight')}


def split(mapping):
    check(sum(mapping.values()) == 100, 'Bad traffic total')
    print('Requesting weights', mapping, flush=True)
    az('containerapp', 'ingress', 'traffic', 'set', *TARGET,
       '--revision-weight', *[f'{name}={weight}' for name, weight in mapping.items()])
    for _ in range(12):
        if weights() == mapping:
            return
        time.sleep(5)
    raise RuntimeError('Traffic did not converge')


def smoke(name, *, synthetic=False):
    # Execute inside the private environment. No broadening of network access.
    info = revision(name)
    host = info['fqdn']
    check(host.startswith(name + '.') and host.endswith('.azurecontainerapps.io'), 'Unexpected revision hostname')
    job = az('containerapp', 'job', 'show', '-g', RG, '-n', PROBE)
    container = job['properties']['template']['containers'][0]
    check(container['name'] == 'check' and container['command'] == ['curl'], 'Unexpected probe')
    trace = uuid.uuid4().hex[:12]
    print('Probe', trace, name, 'initial state', info.get('runningState'), flush=True)
    base = 'https://' + host
    common = ['--fail-early', '--fail', '--silent', '--show-error', '--location',
              '--max-redirs', '0', '--write-out', r'probe=%{url_effective} http=%{http_code} elapsed=%{time_total}\n']
    # A cold revision gets a separate replica budget. Failure still blocks the release.
    if info.get('runningState') in ('ScaledToZero', 'Activating', 'ScaleToZero') or info.get('replicas') == 0:
        warm = common + ['--max-time', '95', base + '/live?probe=' + trace + '-start']
        run_probe(job, container, name, warm)
    urls = [base + path + '?probe=' + trace for path in ['/live', '/health', '/health/db']]
    args = common + ['--max-time', '15', *urls]
    if synthetic:
        # Curl expands the range inside the private job. Only GET the lightweight health route.
        args += ['--next', '--fail', '--silent', '--show-error',
                              '--location', '--max-redirs', '0', '--rate', '2/s',
                              '--max-time', '5', 'https://' + host + '/health?synthetic=[01-10]&probe=' + trace]
        print('Synthetic check:', name, '10 direct GETs, max 2/s, no traffic change', flush=True)
    run_probe(job, container, name, args)


def run_probe(job, container, name, args):
    overrides = {k: container[k] for k in ('name', 'image', 'resources', 'command')}
    overrides['args'] = args
    started_at = time.monotonic()
    started = az('rest', '--method', 'post', '--url',
                 'https://management.azure.com' + job['id'] + '/start?api-version=2025-01-01',
                 '--body', json.dumps({'containers': [overrides]}), '--headers', 'Content-Type=application/json')
    execution = started['name']
    print('Private smoke', name, execution, flush=True)
    for _ in range(36):
        time.sleep(5)
        state = az('containerapp', 'job', 'execution', 'show', '-g', RG, '-n', PROBE,
                   '--job-execution-name', execution)['properties']['status']
        print('Health execution', execution, state, round(time.monotonic()-started_at), 'seconds', flush=True)
        if state == 'Succeeded':
            return
        if state not in ('Running', 'Processing', 'Pending', 'Starting'):
            print('Inspect immediately: az containerapp job logs show -g', RG, '-n', PROBE,
                  '--execution', execution, '--container check --tail 20', flush=True)
            raise RuntimeError(f'Probe {execution} for {name} failed: {state}')
    raise RuntimeError('Timed out waiting for ' + execution)


def sample(candidate, since):
    # Small lab threshold. Missing measurements must not silently pass.
    rid = app()['id']
    for attempt in range(1, 9):
        time.sleep(30)
        data = az('monitor', 'metrics', 'list', '--resource', rid, '--metric', 'Requests',
                  '--interval', '1m', '--aggregation', 'Total', '--offset', '10m',
                  '--filter', f"revisionName eq '{candidate}' and statusCodeCategory eq '*'")
        counts = {}
        fresh = 0
        for series in data['value'][0]['timeseries']:
            labels = {m['name']['value'].lower(): m['value'] for m in series.get('metadatavalues', series.get('metadataValues', []))}
            category = labels.get('statuscodecategory', '').lower()
            check(category in ('1xx','2xx','3xx','4xx','5xx'), 'Unrecognized status dimension')
            # Use full 10m for errors, only this verification window for successes.
            if category == '2xx':
                fresh += sum(point.get('total') or 0 for point in series['data']
                             if datetime.fromisoformat(point['timeStamp'].replace('Z', '+00:00')) >= since)
            counts[category] = counts.get(category, 0) + sum(x.get('total') or 0 for x in series['data'])
        print('Azure Monitor requests', candidate, f'poll={attempt}/8', '10m totals=', counts,
              f'fresh2xx={fresh}/3', 'since', since.isoformat(), flush=True)
        check(not counts.get('5xx'), 'Canary returned HTTP 5xx')
        if fresh >= 3:
            return
    raise RuntimeError('Insufficient candidate metrics. Check the revision dashboard before retrying.')


def verify_candidate(candidate):
    # Azure Monitor aggregates by minute. Do not reuse earlier review-window buckets.
    since = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    smoke(candidate, synthetic=True)
    sample(candidate, since)


def main(action):
    check(az('account', 'show', '--query', 'id') == SUB, 'Wrong subscription')
    run = os.environ['BUILD_BUILDID']
    check(run.isdigit(), 'Expected numeric build ID')
    candidate = APP + '--b' + run
    image = os.getenv('IMAGE', '')
    stable = os.getenv('STABLE', '')
    if action != 'rollback':
        check(re.fullmatch(re.escape(REPO) + r'sha256:[0-9a-f]{64}', image), 'Invalid artifact digest')
    current = weights()
    if action == 'baseline':
        check(len(current) == 1, 'Existing traffic split needs review')
        stable = next(iter(current))
    check(re.fullmatch(APP + '--[a-z0-9-]+', stable) and stable != candidate, 'Missing or unsafe rollback target')
    check(revision(stable)['active'], 'Previous revision is inactive')
    if action == 'baseline':
        check(current == {stable: 100}, 'Expected one stable revision')
        smoke(stable)
        print('##vso[task.setvariable variable=stable;isOutput=true]' + stable)
    elif action == 'canary':
        check(current == {stable: 100}, 'Traffic changed since baseline')
        split({stable: 100})
        rows = app()['properties']['configuration']['ingress']['traffic']
        check(not any(row.get('latestRevision') and row.get('weight') for row in rows), 'Unpinned latest traffic')
        az('containerapp', 'update', *TARGET, '--image', image, '--revision-suffix', 'b' + run)
        check(revision(candidate)['template']['containers'][0]['image'] == image, 'Unexpected candidate image')
        smoke(candidate)
        split({stable: 90, candidate: 10})
        verify_candidate(candidate)
    elif action == 'promote':
        check(current == {stable: 90, candidate: 10}, 'Unexpected traffic split')
        check(revision(candidate)['template']['containers'][0]['image'] == image, 'Image mismatch')
        verify_candidate(candidate)
        check(weights() == {stable: 90, candidate: 10}, 'Traffic changed during observation')
        split({candidate: 100})
        smoke(candidate)
    elif action == 'rollback':
        check(set(current) <= {stable, candidate}, 'Unexpected revision. Escalate before changing traffic.')
        split({stable: 100})
        smoke(stable)
    else:
        raise ValueError(action)


if __name__ == '__main__':
    main(sys.argv[1])
