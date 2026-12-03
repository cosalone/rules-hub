"""Download only the public rule providers listed in upstream.json."""
import argparse
import concurrent.futures
import hashlib
import json
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def download(provider, mihomo, refresh):
    name = provider['name']
    parsed = urllib.parse.urlsplit(provider['url'])
    if parsed.scheme != 'https' or parsed.hostname not in ('github.com', 'raw.githubusercontent.com', 'gcore.jsdelivr.net') or parsed.query:
        raise ValueError('Unapproved public rule URL: ' + name)
    source = ROOT / '.cache' / (name + '.' + provider['format'])
    target = ROOT / '.cache' / (name + '.txt')
    if refresh or not source.exists():
        last_error = None
        for attempt in range(3):
            try:
                request = urllib.request.Request(provider['url'], headers={'User-Agent': 'personal-rule-hub'})
                with urllib.request.urlopen(request, timeout=35) as response:
                    content = response.read()
                if not content or content.lstrip().lower().startswith((b'<!doctype', b'<html')):
                    raise ValueError('Empty or HTML response')
                source.write_bytes(content)
                break
            except Exception as error:
                last_error = error
        else:
            raise RuntimeError(f'{name}: {type(last_error).__name__}')
    if provider['format'] == 'mrs':
        result = subprocess.run([mihomo, 'convert-ruleset', provider['behavior'], 'mrs', str(source), str(target)], capture_output=True)
        if result.returncode:
            raise RuntimeError('MRS decode failed: ' + name)
    else:
        target.write_bytes(source.read_bytes())
    lines = [line.strip() for line in target.read_text(encoding='utf-8-sig').splitlines() if line.strip() and not line.lstrip().startswith(('#', '//'))]
    return {'name': name, 'lines': len(lines), 'bytes': source.stat().st_size,
            'sha256': hashlib.sha256(source.read_bytes()).hexdigest(), 'url': provider['url']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mihomo', required=True)
    parser.add_argument('--refresh', action='store_true')
    args = parser.parse_args()
    ROOT.joinpath('.cache').mkdir(exist_ok=True)
    providers = json.loads(ROOT.joinpath('upstream.json').read_text(encoding='utf-8'))
    results, errors = [], []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(download, provider, args.mihomo, args.refresh): provider['name'] for provider in providers}
        for future in concurrent.futures.as_completed(futures):
            try:
                results.append(future.result())
            except Exception as error:
                errors.append(str(error))
    report = {'providers': sorted(results, key=lambda x: x['name']), 'errors': errors}
    ROOT.joinpath('upstream-health.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'downloaded': len(results), 'failed': errors, 'total_rules': sum(x['lines'] for x in results)}, ensure_ascii=True), flush=True)
    if errors:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
