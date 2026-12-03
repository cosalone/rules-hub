"""Reject credentials/full profiles before publication; never print matching values."""
import argparse
import json
import re
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ROOT_FILES = {'build.py', 'verify.py', 'fetch_upstream.py', 'publish_guard.py', 'upstream.json',
              'routing.json', 'manifest.json', 'upstream-health.json', 'required-policies.json',
              'compatibility.json', 'README.md', 'MAINTENANCE.md', '.gitignore', '.gitattributes'}
FOLDERS = {'custom', 'mihomo', 'sing-box', 'shadowrocket', 'clash-verge', 'openclash', '.github'}


def public_files():
    paths = [ROOT / name for name in ROOT_FILES if (ROOT / name).is_file()]
    for name in FOLDERS:
        paths.extend(path for path in (ROOT / name).rglob('*') if path.is_file())
    return sorted(paths)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--private-profile', type=Path)
    parser.add_argument('--file-list', type=Path, help='Write audited relative paths for exact staging')
    args = parser.parse_args()
    candidates = set()
    subscriptions = 0
    if args.private_profile:
        text = args.private_profile.read_text(encoding='utf-8-sig')
        section = text.split('\nproxy-providers:', 1)[1].split('\nproxies:', 1)[0]
        urls = re.findall(r'https?://[^\s\x22\x27<>},]+', section)
        subscriptions = len(urls)
        for url in urls:
            candidates.add(url)
            for values in urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).values():
                candidates.update(value for value in values if len(value) >= 8)
        for key, value in re.findall(r'^\s*(secret|password|uuid|private-key|token):\s*[\x27\x22]?([^\s\x27\x22#]+)', text, re.M):
            if len(value) >= 8:
                candidates.add(value)
        # Local-only connection exceptions must never enter a public source or test fixture.
        for address, port in re.findall(r'^\s*-\s*AND,\(\(IP-CIDR,([^/,\s]+)/32\),\(DST-PORT,(\d+)\)\),', text, re.M):
            candidates.update((address, port))
    findings = []
    paths = public_files()
    patterns = {
        'private_mitm_certificate': r'^\s*(?:ca-passphrase|ca-p12)\s*=',
        'local_only_nas_subnet': r'\b192\.168\.6\.',
        'private_credential_field': r'^\s*(?:secret|password|uuid|private-key|token|authentication|proxy-providers)\s*:',
        'json_private_field': r'"(?:password|uuid|private_key|private-key|secret|token|authentication|proxy-providers)"\s*:',
        'subscription_token_url': r'https?://[^\s\x22\x27<>]*[?&](?:token|access_token|password|secret|auth|OuO)=[^\s\x22\x27<>]+',
        'github_credential': r'\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b',
        'node_uri': r'\b(?:ss|ssr|vmess|vless|trojan|hysteria2|tuic)://[^\s\x22\x27<>]+',
        'private_key_pem': r'-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----',
    }
    for path in paths:
        text = path.read_text(encoding='utf-8')
        relative = path.relative_to(ROOT).as_posix()
        if path.parent.name == 'custom' and path.stem not in {'Direct', 'Proxy', 'AI', 'Google'}:
            findings.append({'file': relative, 'reason': 'Unexpected custom dataset; publication is limited to four approved modules'})
        if any(value in text or urllib.parse.quote(value, safe='') in text for value in candidates):
            findings.append({'file': relative, 'reason': 'Matches local private credential or connection detail'})
        for name, pattern in patterns.items():
            if re.search(pattern, text, re.M | re.I):
                findings.append({'file': relative, 'reason': name})
    if findings:
        print(json.dumps({'findings': findings}, ensure_ascii=True))
        raise SystemExit(1)
    if args.file_list:
        args.file_list.write_text('\n'.join(path.relative_to(ROOT).as_posix() for path in paths) + '\n', encoding='utf-8')
    print(f'Publication audit passed: {len(paths)} allowlisted files; {subscriptions} local subscription URLs compared; no credential matches')


if __name__ == '__main__':
    main()
