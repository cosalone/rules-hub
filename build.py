"""Build routing-only exports. Inputs contain no subscription or node credentials."""
import argparse
import datetime
import hashlib
import ipaddress
import json
import re
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BASE = 'https://raw.githubusercontent.com/cosalone/rules-hub/main'
CUSTOM = ('Direct', 'Proxy', 'AI', 'Google')


def split(value):
    parts, start, depth = [], 0, 0
    for index, char in enumerate(value):
        depth += (char == '(') - (char == ')')
        if depth < 0:
            raise ValueError('Unbalanced condition')
        if char == ',' and depth == 0:
            parts.append(value[start:index])
            start = index + 1
    if depth:
        raise ValueError('Unbalanced condition')
    return parts + [value[start:]]


def read_lines(path):
    return [line.split('#', 1)[0].strip() for line in path.read_text(encoding='utf-8-sig').splitlines()
            if line.split('#', 1)[0].strip()]


def children(value):
    if not value.startswith('(') or not value.endswith(')'):
        raise ValueError('Invalid logical condition')
    result = split(value[1:-1])
    if any(not (x.startswith('(') and x.endswith(')')) for x in result):
        raise ValueError('Invalid child condition')
    return [x[1:-1] for x in result]


def parse(value):
    parts = split(value)
    if len(parts) < 2:
        raise ValueError('Missing rule value')
    kind, target = parts[:2]
    if kind in ('AND', 'OR', 'NOT'):
        if len(parts) != 2:
            raise ValueError('Invalid logical arguments')
        values = children(target)
        if kind == 'NOT' and len(values) != 1:
            raise ValueError('NOT requires exactly one child')
        return {'type': kind, 'children': [parse(child) for child in values]}
    allowed = {'DOMAIN', 'DOMAIN-SUFFIX', 'DOMAIN-KEYWORD', 'DOMAIN-REGEX',
               'IP-CIDR', 'IP-CIDR6', 'SRC-IP-CIDR', 'IP-ASN',
               'SRC-PORT', 'DST-PORT', 'NETWORK', 'RULE-SET'}
    if kind not in allowed or parts[2:] not in ([], ['no-resolve']):
        raise ValueError('Unsupported condition: ' + value)
    if 'CIDR' in kind:
        ipaddress.ip_network(target)
    if kind == 'DOMAIN-REGEX':
        re.compile(target)
    if kind in ('SRC-PORT', 'DST-PORT') and not 1 <= int(target) <= 65535:
        raise ValueError('Invalid port')
    if kind == 'IP-ASN' and not 1 <= int(target.removeprefix('AS')) <= 4294967295:
        raise ValueError('Invalid ASN')
    if kind == 'NETWORK' and target not in ('TCP', 'UDP'):
        raise ValueError('Invalid network')
    return {'type': kind, 'value': target, 'no_resolve': parts[2:] == ['no-resolve']}


def split_policy(value):
    parts = split(value)
    index = -2 if parts[-1] == 'no-resolve' else -1
    policy = parts.pop(index)
    return ','.join(parts), policy


def asn_prefixes(number):
    path = ROOT / '.cache' / ('asn-' + number + '.json')
    data = json.loads(path.read_text(encoding='utf-8'))
    prefixes = data['prefixes']
    if not prefixes:
        raise ValueError('No announced ASN prefixes')
    return prefixes


def fetch_asn(refresh=False):
    numbers = set()
    def collect(node):
        if node['type'] == 'IP-ASN':
            numbers.add(node['value'].removeprefix('AS'))
        for child in node.get('children', []):
            collect(child)
    providers = json.loads(ROOT.joinpath('upstream.json').read_text(encoding='utf-8'))
    datasets = [provider_lines(provider) for provider in providers]
    datasets.extend(read_lines(ROOT / 'custom' / (name + '.list')) for name in CUSTOM)
    for lines in datasets:
        for line in lines:
            collect(parse(line))
    for number in sorted(numbers):
        path = ROOT / '.cache' / ('asn-' + number + '.json')
        if path.exists() and not refresh:
            continue
        url = 'https://stat.ripe.net/data/announced-prefixes/data.json?resource=AS' + number
        with urllib.request.urlopen(url, timeout=45) as response:
            payload = json.load(response)
        data = payload['data']
        latest = data['latest_time']
        prefixes = sorted({entry['prefix'] for entry in data['prefixes']
                           if any(window['endtime'] >= latest for window in entry['timelines'])})
        for prefix in prefixes:
            ipaddress.ip_network(prefix)
        if not prefixes:
            raise ValueError('No currently announced prefixes for AS' + number)
        path.write_text(json.dumps({'asn': number, 'source': url, 'data_time': latest,
                                   'prefixes': prefixes}, indent=2) + '\n', encoding='utf-8')


def sing(node):
    kind = node['type']
    if kind in ('AND', 'OR', 'NOT'):
        if kind == 'NOT':
            # Keep a logical wrapper, since leaf inversion can interact with grouping.
            return {'type': 'logical', 'mode': 'and', 'rules': [sing(node['children'][0])], 'invert': True}
        return {'type': 'logical', 'mode': kind.lower(), 'rules': [sing(x) for x in node['children']]}
    value = node['value']
    fields = {'DOMAIN': 'domain', 'DOMAIN-SUFFIX': 'domain_suffix', 'DOMAIN-KEYWORD': 'domain_keyword',
              'DOMAIN-REGEX': 'domain_regex', 'IP-CIDR': 'ip_cidr', 'IP-CIDR6': 'ip_cidr',
              'SRC-IP-CIDR': 'source_ip_cidr', 'RULE-SET': 'rule_set'}
    if kind in fields:
        return {fields[kind]: [value]}
    if kind == 'IP-ASN':
        return {'ip_cidr': asn_prefixes(value.removeprefix('AS'))}
    if kind in ('SRC-PORT', 'DST-PORT'):
        return {'source_port' if kind == 'SRC-PORT' else 'port': [int(value)]}
    if kind == 'NETWORK':
        return {'network': value.lower()}
    raise ValueError(kind)


def shadow(node, name=None):
    kind = node['type']
    if kind in ('AND', 'OR', 'NOT'):
        return kind + ',(' + ','.join('(' + shadow(x, name) + ')' for x in node['children']) + ')'
    value = node['value']
    if kind == 'RULE-SET':
        folder = 'custom' if value.startswith('Custom-') else 'upstream'
        filename = value.removeprefix('Custom-') if folder == 'custom' else value
        value = f'{BASE}/shadowrocket/{folder}/{filename}.list'
    if kind == 'NETWORK':
        kind = 'PROTOCOL'
    if kind == 'IP-CIDR6':
        kind = 'IP-CIDR'
    return kind + ',' + value + (',no-resolve' if node.get('no_resolve') else '')


def provider_lines(provider):
    path = ROOT / '.cache' / (provider['name'] + '.txt')
    lines = read_lines(path)
    if provider['behavior'] == 'classical':
        return lines
    result = []
    for value in lines:
        if provider['behavior'] == 'ipcidr':
            network = ipaddress.ip_network(value)
            result.append(('IP-CIDR6,' if network.version == 6 else 'IP-CIDR,') + value)
        elif value.startswith('+.'):
            result.append('DOMAIN-SUFFIX,' + value[2:])
        elif value.startswith('.'):
            # A leading dot matches subdomains only, unlike DOMAIN-SUFFIX.
            result.append('DOMAIN-REGEX,^.+\\.' + re.escape(value[1:]) + '$')
        elif '*' in value or '?' in value or '+' in value:
            raise ValueError('Unhandled domain pattern in ' + provider['name'] + ': ' + value)
        else:
            result.append('DOMAIN,' + value)
    return result


def pack_sing(nodes):
    # Domain and destination-IP fields are ORed in a default headless rule.
    combined, remaining = {}, []
    or_fields = {'domain', 'domain_suffix', 'domain_keyword', 'domain_regex', 'ip_cidr'}
    for node in nodes:
        obj = sing(node)
        if len(obj) == 1 and next(iter(obj)) in or_fields:
            key, values = next(iter(obj.items()))
            combined.setdefault(key, []).extend(values)
        else:
            remaining.append(obj)
    for key in combined:
        combined[key] = list(dict.fromkeys(combined[key]))
    return ([combined] if combined else []) + remaining


def generate():
    upstream = json.loads(ROOT.joinpath('upstream.json').read_text(encoding='utf-8'))
    routing = json.loads(ROOT.joinpath('routing.json').read_text(encoding='utf-8'))
    by_name = {provider['name']: provider for provider in upstream}
    datasets = {provider['name']: provider_lines(provider) for provider in upstream}
    datasets.update({'Custom-' + name: read_lines(ROOT / 'custom' / (name + '.list')) for name in CUSTOM})
    outputs, summary, cautions = {}, {}, []
    providers, remote = {}, []
    for name, lines in datasets.items():
        custom = name.startswith('Custom-')
        folder = 'custom' if custom else 'upstream'
        filename = name.removeprefix('Custom-') if custom else name
        nodes = [parse(value) for value in lines]
        header = '# Generated from ' + (f'custom/{filename}.list' if custom else next(x['url'] for x in upstream if x['name'] == name)) + '\n'
        outputs[f'mihomo/{folder}/{filename}.list'] = header + '\n'.join(lines) + '\n'
        outputs[f'shadowrocket/{folder}/{filename}.list'] = header + '\n'.join(shadow(node) for node in nodes) + '\n'
        outputs[f'sing-box/{folder}/{filename}.json'] = json.dumps({'version': 1, 'rules': pack_sing(nodes)}, ensure_ascii=False, indent=2) + '\n'
        for index, node in enumerate(nodes):
            if node['type'] in ('SRC-IP-CIDR', 'DOMAIN-REGEX', 'SRC-PORT'):
                cautions.append({'client': 'Shadowrocket', 'ruleset': name, 'rule': lines[index],
                                 'status': '原始写法已保留；文档未确认等价支持，需在设备上确认'})
            if node['type'] == 'IP-ASN':
                cautions.append({'client': 'sing-box', 'ruleset': name, 'rule': lines[index],
                                 'status': '转换为 RIPE RIS 当前公布的 ASN 前缀快照；与设备 ASN 数据库可能有差异'})
        # Keep native upstream behavior/format: DNS fake-IP filters require domain sets.
        spec = {'url': f'{BASE}/custom/{filename}.list', 'behavior': 'classical', 'format': 'text'} if custom else by_name[name]
        extension = 'mrs' if spec['format'] == 'mrs' else 'list'
        providers[name] = {'type': 'http', 'behavior': spec['behavior'], 'format': spec['format'], 'interval': 86400,
                           'url': spec['url'], 'path': f'./ruleset/rules-hub/{name}.{extension}'}
        remote.append({'type': 'remote', 'tag': name, 'format': 'source',
                       'url': f'{BASE}/sing-box/{folder}/{filename}.json', 'update_interval': '24h'})
        summary[name] = len(lines)
    rule_strings = routing['rules']
    route_rules, shadow_rules, required, final = [], [], set(), None
    for rule in rule_strings:
        condition, policy = split_policy(rule)
        required.add(policy)
        shadow_policy = 'DIRECT' if policy in ('DIRECT', '国内直连') else ('REJECT' if policy == 'REJECT' else 'PROXY')
        if condition == 'MATCH':
            final = policy
            shadow_rules.append('FINAL,' + shadow_policy)
            continue
        node = parse(condition)
        obj = sing(node)
        obj.update({'action': 'reject'} if policy == 'REJECT' else {'action': 'route', 'outbound': policy})
        route_rules.append(obj)
        # no-resolve follows the policy, including top-level RULE-SET references.
        sr = shadow(node)
        if sr.endswith(',no-resolve'):
            sr = sr.removesuffix(',no-resolve') + ',' + shadow_policy + ',no-resolve'
        else:
            sr += ',' + shadow_policy
        shadow_rules.append(sr)
    provider_yaml = 'rule-providers:\n' + ''.join('  ' + name + ': ' + json.dumps(value, ensure_ascii=False) + '\n' for name, value in providers.items())
    outputs['clash-verge/rules.yaml'] = provider_yaml + 'rules:\n' + ''.join('  - ' + json.dumps(rule, ensure_ascii=False) + '\n' for rule in rule_strings)
    outputs['openclash/custom-providers.yaml'] = 'rule-providers:\n' + ''.join('  ' + name + ': ' + json.dumps(value, ensure_ascii=False) + '\n' for name, value in providers.items() if name.startswith('Custom-'))
    outputs['shadowrocket/rules.conf'] = '# Routing section: DIRECT / PROXY / REJECT; no policy groups\n[Rule]\n' + '\n'.join(shadow_rules) + '\n'
    outputs['shadowrocket/full.conf'] = (
        '# Shared routing; PROXY uses the node selected on the Shadowrocket home screen\n'
        '# Import this URL as a configuration; remote rule sets are fetched automatically\n'
        '[General]\n'
        'dns-server = system\n\n'
        '[Rule]\n' + '\n'.join(shadow_rules) + '\n')
    outputs['sing-box/route.json'] = json.dumps({'route': {'rule_set': remote, 'rules': route_rules, 'final': final}}, ensure_ascii=False, indent=2) + '\n'
    outputs['required-policies.json'] = json.dumps(sorted(required - {'REJECT', 'DIRECT'}), ensure_ascii=False, indent=2) + '\n'
    outputs['compatibility.json'] = json.dumps({'notes': cautions, 'rules_omitted': 0,
        'dns_note': '这些是分流配置，不覆盖设备 DNS；sing-box 的域名解析行为应随现有 DNS/resolve 配置做连接测试。',
        'shadowrocket_logic_note': '逻辑规则内嵌远程 RULE-SET 的写法需在设备确认；已保留原逻辑结构，没有通过删条件来规避。',
        'source_prefixes': [json.loads(path.read_text()) for path in ROOT.joinpath('.cache').glob('asn-*.json')]}, ensure_ascii=False, indent=2) + '\n'
    outputs['manifest.json'] = json.dumps({'upstream_sets': len(upstream), 'custom_sets': len(CUSTOM),
        'custom_rules': sum(summary['Custom-' + x] for x in CUSTOM), 'routing_entries': len(rule_strings),
        'dataset_rule_counts': summary, 'rules_omitted': 0,
        'files': {name: hashlib.sha256(value.encode()).hexdigest() for name, value in sorted(outputs.items())}}, ensure_ascii=False, indent=2) + '\n'
    return outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--fetch-asn', action='store_true')
    args = parser.parse_args()
    if args.fetch_asn:
        fetch_asn(refresh=True)
    result = generate()
    for name, content in result.items():
        path = ROOT / name
        if args.check:
            if not path.exists() or path.read_text(encoding='utf-8') != content:
                raise SystemExit('Outdated: ' + name)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding='utf-8', newline='\n')
    manifest = json.loads(result['manifest.json'])
    print(('Checked' if args.check else 'Generated') + f' {len(result)} files; {manifest["upstream_sets"]} upstream sets + {manifest["custom_sets"]} custom sets; zero omitted rules')


if __name__ == '__main__':
    main()
