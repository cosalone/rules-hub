"""Validate exports and optionally check original precedence and installed native cores."""
import argparse
import io
import ipaddress
import json
import random
import re
import shlex
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

import build


class Rules:
    def __init__(self, conditions):
        self.domain, self.suffix, self.keyword, self.regex = set(), set(), [], []
        self.ip = {4: {}, 6: {}}
        self.other = []
        for value in conditions:
            node = build.parse(value)
            kind = node['type']
            if kind in ('DOMAIN', 'DOMAIN-SUFFIX'):
                (self.domain if kind == 'DOMAIN' else self.suffix).add(node['value'])
            elif kind == 'DOMAIN-KEYWORD':
                self.keyword.append(node['value'])
            elif kind == 'DOMAIN-REGEX':
                self.regex.append(re.compile(node['value']))
            elif kind in ('IP-CIDR', 'IP-CIDR6', 'IP-ASN'):
                prefixes = build.asn_prefixes(node['value'].removeprefix('AS')) if kind == 'IP-ASN' else [node['value']]
                for prefix in prefixes:
                    network = ipaddress.ip_network(prefix)
                    self.ip[network.version].setdefault(network.prefixlen, set()).add(int(network.network_address))
            else:
                self.other.append(node)

    def matches(self, packet, sets):
        domain = packet['domain']
        if domain in self.domain or any('.'.join(domain.split('.')[i:]) in self.suffix for i in range(len(domain.split('.')))):
            return True
        if any(x in domain for x in self.keyword) or any(x.search(domain) for x in self.regex):
            return True
        address = ipaddress.ip_address(packet['ip'])
        for prefix, networks in self.ip[address.version].items():
            shift = address.max_prefixlen - prefix
            if (int(address) >> shift) << shift in networks:
                return True
        return any(evaluate(node, packet, sets) for node in self.other)


def evaluate(node, packet, sets):
    kind = node['type']
    if kind in ('AND', 'OR', 'NOT'):
        if kind == 'AND':
            return all(evaluate(x, packet, sets) for x in node['children'])
        if kind == 'OR':
            return any(evaluate(x, packet, sets) for x in node['children'])
        return not evaluate(node['children'][0], packet, sets)
    value = node['value']
    if kind == 'RULE-SET':
        return sets[value].matches(packet, sets)
    if kind == 'DOMAIN':
        return packet['domain'] == value
    if kind == 'DOMAIN-SUFFIX':
        return packet['domain'] == value or packet['domain'].endswith('.' + value)
    if kind == 'DOMAIN-KEYWORD':
        return value in packet['domain']
    if kind == 'DOMAIN-REGEX':
        return re.search(value, packet['domain']) is not None
    if kind in ('IP-CIDR', 'IP-CIDR6', 'SRC-IP-CIDR'):
        return ipaddress.ip_address(packet['source'] if kind == 'SRC-IP-CIDR' else packet['ip']) in ipaddress.ip_network(value)
    if kind == 'NETWORK':
        return packet['network'] == value
    if kind in ('SRC-PORT', 'DST-PORT'):
        return packet['source_port' if kind == 'SRC-PORT' else 'port'] == int(value)
    if kind == 'IP-ASN':
        return any(ipaddress.ip_address(packet['ip']) in ipaddress.ip_network(x) for x in build.asn_prefixes(value.removeprefix('AS')))
    raise ValueError(kind)


def compile_routes(rules):
    result = []
    for rule in rules:
        condition, policy = build.split_policy(rule)
        result.append((None if condition == 'MATCH' else build.parse(condition), policy))
    return result


def first_policy(routes, packet, sets):
    for condition, policy in routes:
        if condition is None or evaluate(condition, packet, sets):
            return policy
    raise ValueError('Missing final rule')


def compile_sing_rule(obj, sets):
    if obj.get('type') == 'logical':
        functions = [compile_sing_rule(child, sets) for child in obj['rules']]
        def logical(packet):
            result = (all(fn(packet) for fn in functions) if obj['mode'] == 'and' else any(fn(packet) for fn in functions))
            return not result if obj.get('invert') else result
        return logical
    conditions = []
    for key, kind in [('domain', 'DOMAIN'), ('domain_suffix', 'DOMAIN-SUFFIX'),
                      ('domain_keyword', 'DOMAIN-KEYWORD'), ('domain_regex', 'DOMAIN-REGEX'), ('ip_cidr', 'IP-CIDR')]:
        conditions.extend(kind + ',' + value for value in obj.get(key, []))
    domain_ip = Rules(conditions) if conditions else None
    source_networks = [ipaddress.ip_network(value) for value in obj.get('source_ip_cidr', [])]
    def default(packet):
        checks = []
        if domain_ip:
            checks.append(domain_ip.matches(packet, sets))
        if source_networks:
            checks.append(any(ipaddress.ip_address(packet['source']) in network for network in source_networks))
        if 'rule_set' in obj:
            checks.append(any(sets[tag](packet) for tag in obj['rule_set']))
        if 'network' in obj:
            checks.append(packet['network'].lower() == obj['network'])
        if 'port' in obj:
            checks.append(packet['port'] in obj['port'])
        if 'source_port' in obj:
            checks.append(packet['source_port'] in obj['source_port'])
        result = all(checks)
        return not result if obj.get('invert') else result
    return default


def compare_baseline(path, datasets, routes, exports):
    baseline = compile_routes(json.loads(path.read_text(encoding='utf-8')))
    current = compile_routes(routes)
    sets = {name: Rules(lines) for name, lines in datasets.items()}
    sing_sets = {}
    for filename, content in exports.items():
        if filename.startswith(('sing-box/custom/', 'sing-box/upstream/')):
            name = ('Custom-' if '/custom/' in filename else '') + Path(filename).stem
            functions = [compile_sing_rule(obj, sing_sets) for obj in json.loads(content)['rules']]
            sing_sets[name] = lambda packet, functions=functions: any(fn(packet) for fn in functions)
    sing_route = json.loads(exports['sing-box/route.json'])['route']
    sing_routes = [(compile_sing_rule(obj, sing_sets), 'REJECT' if obj['action'] == 'reject' else obj['outbound'])
                   for obj in sing_route['rules']]
    domains = {'outside.invalid', 'steamcontent.com', 'cdn.steamcontent.com', 'withpersona.com',
               'midoki.net', 'access.mypikpak.com', 'dl-a10b-test.mypikpak.com',
               'dl-z01a-test.mypikpak.com', 'dl-test.mypikpak.com'}
    for name, lines in datasets.items():
        selected = lines if name.startswith('Custom-') else lines[:3] + lines[-3:]
        for rule in selected:
            parts = build.split(rule)
            if parts[0] in ('DOMAIN', 'DOMAIN-SUFFIX'):
                domains.update([parts[1], 'sub.' + parts[1]])
            elif parts[0] == 'DOMAIN-KEYWORD':
                domains.add('prefix-' + parts[1] + '-suffix.example')
    randomizer = random.Random(20261203)
    cases = []
    for domain in sorted(domains):
        for network, port in [('TCP', 443), ('UDP', 443), ('TCP', 5223)]:
            cases.append({'domain': domain, 'ip': '203.0.113.20', 'source': '192.0.2.10',
                          'source_port': 12345, 'port': port, 'network': network})
    for _ in range(1000):
        cases.append({'domain': randomizer.choice(sorted(domains)),
            'ip': randomizer.choice(['198.51.100.22', '192.0.2.101', '8.8.8.8', '1.0.1.1', '2001:4860:4860::8888']),
            'source': randomizer.choice(['192.0.2.101', '192.0.2.10']),
            'source_port': randomizer.choice([41641, 12345]),
            'port': randomizer.choice([80, 443, 5223, 24567, 7844]), 'network': randomizer.choice(['TCP', 'UDP'])})
    for packet in cases:
        before = first_policy(baseline, packet, sets)
        after = first_policy(current, packet, sets)
        if before != after:
            raise AssertionError(json.dumps({'packet': packet, 'before': before, 'after': after}))
        emitted = next((policy for fn, policy in sing_routes if fn(packet)), sing_route['final'])
        if before != emitted:
            raise AssertionError(json.dumps({'packet': packet, 'before': before, 'sing_box': emitted}))
    print(f'Precedence comparison: {len(cases)} packet cases; original, adapted YAML and emitted sing-box policies agree (existing IP metadata)')
    return len(cases)


def native_mihomo(executable, datasets, rules):
    with tempfile.TemporaryDirectory(prefix='rules-hub-mihomo-') as temporary:
        root = Path(temporary)
        for candidate in [Path.home() / 'AppData/Roaming/io.github.clash-verge-rev.clash-verge-rev/ASN.mmdb']:
            if candidate.exists():
                shutil.copyfile(candidate, root / 'ASN.mmdb')
        providers = {}
        for name, lines in datasets.items():
            target = root / (name + '.list')
            target.write_text('\n'.join(lines) + '\n', encoding='utf-8')
            providers[name] = {'type': 'file', 'behavior': 'classical', 'format': 'text', 'path': './' + target.name}
        policies = {build.split_policy(rule)[1] for rule in rules} - {'REJECT', 'DIRECT'}
        config = {'mode': 'rule', 'log-level': 'warning', 'rule-providers': providers, 'rules': rules,
            'proxy-groups': [{'name': name, 'type': 'select', 'proxies': ['DIRECT']} for name in sorted(policies)]}
        target = root / 'check.json'
        target.write_text(json.dumps(config, ensure_ascii=False), encoding='utf-8')
        result = subprocess.run([executable, '-t', '-d', str(root), '-f', str(target)], capture_output=True, encoding='utf-8')
        if result.returncode:
            raise RuntimeError(result.stdout + result.stderr)
    print(f'Mihomo: all {len(datasets)} real rule datasets and all {len(rules)} routing entries parsed successfully')


def native_sing_box(alias, outputs):
    payload = io.BytesIO()
    route = json.loads(outputs['sing-box/route.json'])['route']
    inline = []
    with tarfile.open(fileobj=payload, mode='w') as archive:
        for name, text in outputs.items():
            if name.startswith(('sing-box/custom/', 'sing-box/upstream/')):
                data = text.encode()
                info = tarfile.TarInfo(name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
                tag = ('Custom-' if '/custom/' in name else '') + Path(name).stem
                inline.append({'type': 'inline', 'tag': tag, 'rules': json.loads(text)['rules']})
        route['rule_set'] = inline
        policies = json.loads(outputs['required-policies.json'])
        config = {'route': route, 'outbounds': [{'type': 'direct', 'tag': policy} for policy in policies]}
        data = json.dumps(config, ensure_ascii=False).encode()
        info = tarfile.TarInfo('route.check.json')
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    script = '''import sys,tarfile,subprocess
n=0
with tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as archive:
 for member in archive:
  data=archive.extractfile(member).read()
  command=['sing-box','check','-c','/dev/stdin'] if member.name=='route.check.json' else ['sing-box','rule-set','compile','/dev/stdin','-o','/dev/null']
  p=subprocess.run(command,input=data,capture_output=True)
  if p.returncode: sys.stderr.write(member.name+': '+p.stderr.decode(errors='replace'));sys.exit(1)
  n+=1
print('sing-box: '+str(n-1)+' rule sets compiled and full route configuration passed check')
'''
    result = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', alias,
        'python3 -c ' + shlex.quote(script)], input=payload.getvalue(), capture_output=True)
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors='replace'))
    print(result.stdout.decode().strip())


def verify_shadowrocket(outputs, source_rules):
    full = outputs['shadowrocket/full.conf']
    sections = re.findall(r'^\[([^\]]+)\]$', full, re.M)
    assert sections == ['General', 'Rule'], 'Single-node config must not define proxy groups or nodes'
    assert 'dns-server = system' in full
    emitted = build.read_lines(build.ROOT / 'shadowrocket/full.conf')
    emitted = emitted[emitted.index('[Rule]') + 1:]
    fragment = outputs['shadowrocket/rules.conf'].split('[Rule]\n', 1)[1].splitlines()
    assert emitted == fragment
    assert len(emitted) == len(source_rules), 'Missing routing entries in single-node config'
    # Compare the emitted predicates back to the original AST, not only policy names.
    reverse_urls = {}
    names = json.loads(outputs['manifest.json'])['dataset_rule_counts']
    for name in names:
        folder = 'custom' if name.startswith('Custom-') else 'upstream'
        filename = name.removeprefix('Custom-') if folder == 'custom' else name
        reverse_urls[f'{build.BASE}/shadowrocket/{folder}/{filename}.list'] = name
    counts = {'DIRECT': 0, 'PROXY': 0, 'REJECT': 0}
    for original, actual in zip(source_rules, emitted):
        original_condition, original_policy = build.split_policy(original)
        condition, policy = build.split_policy(actual)
        expected = 'DIRECT' if original_policy in ('国内直连', 'DIRECT') else ('REJECT' if original_policy == 'REJECT' else 'PROXY')
        assert policy == expected, 'Incorrect single-node policy mapping'
        counts[policy] += 1
        if original_condition == 'MATCH':
            assert condition == 'FINAL'
            continue
        for url, name in sorted(reverse_urls.items(), key=lambda item: len(item[0]), reverse=True):
            condition = condition.replace(url, name)
        condition = condition.replace('(PROTOCOL,', '(NETWORK,')
        if condition.startswith('PROTOCOL,'):
            condition = 'NETWORK,' + condition.removeprefix('PROTOCOL,')
        assert build.parse(condition) == build.parse(original_condition), 'Shadowrocket predicate changed'
    assert emitted[-1] == 'FINAL,PROXY'
    print('Shadowrocket: complete single-node URL config; all predicates preserved; policies ' + json.dumps(counts))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--mihomo')
    parser.add_argument('--sing-box-ssh')
    args = parser.parse_args()
    outputs = build.generate()
    for name, expected in outputs.items():
        assert (build.ROOT / name).read_text(encoding='utf-8') == expected, name
    providers = json.loads(build.ROOT.joinpath('upstream.json').read_text(encoding='utf-8'))
    datasets = {p['name']: build.provider_lines(p) for p in providers}
    datasets.update({'Custom-' + name: build.read_lines(build.ROOT / 'custom' / (name + '.list')) for name in build.CUSTOM})
    rules = json.loads(build.ROOT.joinpath('routing.json').read_text(encoding='utf-8'))['rules']
    verify_shadowrocket(outputs, rules)
    references = {name for rule in rules for name in re.findall(r'RULE-SET,([^,()]+)', rule)}
    assert references <= datasets.keys(), 'Missing rule provider'
    for name, lines in datasets.items():
        assert len(lines) == len(build.read_lines(build.ROOT / 'shadowrocket' / ('custom' if name.startswith('Custom-') else 'upstream') / (name.removeprefix('Custom-') + '.list'))), 'Dropped Shadowrocket rules'
    manifest = json.loads(build.ROOT.joinpath('manifest.json').read_text(encoding='utf-8'))
    assert sum(len(v) for k, v in datasets.items() if k.startswith('Custom-')) == manifest['custom_rules']
    if args.baseline:
        compare_baseline(args.baseline, datasets, rules, outputs)
    if args.mihomo:
        native_mihomo(args.mihomo, datasets, rules)
    if args.sing_box_ssh:
        native_sing_box(args.sing_box_ssh, outputs)
    print(f'Validated {len(outputs)} exports; {len(datasets)} datasets; no missing references or omitted rules')


if __name__ == '__main__':
    main()
