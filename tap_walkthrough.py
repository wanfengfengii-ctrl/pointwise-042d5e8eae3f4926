"""Replay the published tap-practice examples over HTTP."""
from contextlib import ExitStack
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError

from demo import serving


def resolve(value, captures):
    if isinstance(value, str) and value.startswith('$'):
        keys = value[1:].split('.')
        result = captures
        for key in keys:
            result = result[key]
        return result
    if isinstance(value, dict):
        return {key: resolve(item, captures) for key, item in value.items()}
    return value


def check(actual, expected, captures, label):
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key, value in expected.items():
            if key not in actual:
                raise AssertionError(f'{label} missing {key!r} in {actual!r}')
            check(actual[key], value, captures, f'{label}.{key}')
    elif isinstance(expected, list) and isinstance(actual, list) and len(expected) == len(actual):
        for index, (item, target) in enumerate(zip(actual, expected)):
            check(item, target, captures, f'{label}[{index}]')
    elif actual != resolve(expected, captures):
        raise AssertionError(f'{label} expected {resolve(expected, captures)!r}, got {actual!r}')


def request(api, method, path, body):
    try:
        call = api.get if method == 'GET' else api.post
        return 200, call(path, **body)
    except HTTPError as error:
        with error:
            return error.code, json.load(error)


def run_case(score, case):
    name = case['name']
    with TemporaryDirectory(prefix='tap-walkthrough-') as folder, ExitStack() as services:
        database = Path(folder) / 'rehearsal.sqlite3'
        api = services.enter_context(serving(database))
        proof = api.post('/preview', **score)
        edition = api.post('/publish', proof_id=proof['proof_id'], publish_id=name)
        opening = {'edition_id': edition['edition_id'], 'opening_id': name}
        run = api.post('/open', **opening, tap_practice=case['practice'])
        captures = {**opening, 'run_id': run['run_id'], 'close_id': f'close-{name}'}
        for index, step in enumerate(case['steps'], 1):
            if step.get('restart'):
                services.close()
                api = services.enter_context(serving(database))
                continue
            method = step.get('method', 'POST')
            path = step['path']
            label = f'{name} step {index} {method} {path}'
            body = resolve(step.get('body', {}), captures)
            if method == 'POST' and path != '/open':
                body.setdefault('run_id', captures['run_id'])
            status, actual = request(api, method, path, body)
            if status != step.get('status', 200):
                raise AssertionError(f'{label} returned HTTP {status}: {actual!r}')
            if status == 200 and path == '/feedback':
                policy = actual.get('policy')
                if policy not in ('immediate', 'joint') or policy != captures.setdefault('policy', policy):
                    raise AssertionError(f'{label} returned inconsistent policy {policy!r}')
            check(actual, step.get('expect', {}), captures, label)
            if 'by_policy' in step:
                check(actual, step['by_policy'][captures['policy']], captures, label)
            if 'same_as' in step:
                check(actual, step['same_as'], captures, label)
            if 'save' in step:
                captures[step['save']] = actual
            print(json.dumps({'case': name, 'step': index, 'path': path, 'status': status,
                              'response': actual}, ensure_ascii=False))
        return captures['policy']


def main():
    fixture = json.loads(Path(__file__).with_name('tap_requests.json').read_text(encoding='utf-8'))
    policies = {run_case(fixture['score'], case) for case in fixture['cases']}
    if len(policies) != 1:
        raise AssertionError(f'expected a single service policy, got {policies!r}')


if __name__ == '__main__':
    main()
