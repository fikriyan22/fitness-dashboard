#!/usr/bin/env python3
"""Scan an explicit source-only publication manifest without reading runtime data.

This is a heuristic gate, not a proof that arbitrary personal information is absent.
Use --strict-tree on the final source-only export to reject additional files.
JavaScript syntax is checked with installed Node, without packages or network.
"""
import argparse
import json
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROOT_FILES = (
    'server.py', 'db.py', 'prescription.py', 'index.html', 'master.html',
    'apple-touch-icon.png', 'icon-192.png', 'icon-512.png', 'manifest.webmanifest', 'sw.js',
    'README.md', 'DEPLOY.md', 'AGENTS.md', 'CLAUDE.md',
    '.gitignore', '.env.example',
)
SCRIPT_FILES = (
    'test_global_prescription.py', 'test_global_prescription.js',
    'test_prescription_review.py', 'test_sqlite_migration.py',
    'test_public_http.py', 'test_public_validator.py', 'verify_public.py',
)
DEPLOY_FILES = (
    'Caddyfile', 'fitness-dashboard.service', 'fitness-backup.sh',
    'fitness-backup.service', 'fitness-backup.timer',
)
SUBDIRS = {'scripts': SCRIPT_FILES, 'deploy': DEPLOY_FILES}
MANIFEST = ROOT_FILES + tuple(f'{folder}/{name}' for folder, names in SUBDIRS.items() for name in names)
# Do not display matching values: findings may contain secrets.
RULES = (
    ('host-private absolute path', r'/(?:root|home|opt|srv|mnt|Users)/[\w.-]+'),
    ('private configuration discovery', r'(?i)\b(?:HERMES_[A-Z_]+|detect_[a-z]+_primary|get_[a-z]+router_key|AI_PROVIDERS_[A-Z]+|(?-i:ENV_[A-Z]+))\b'),
    ('private endpoint', r'(?i)https?://(?:10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+)(?::\d+)?'),
    ('key material', r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|\bsk-[A-Za-z0-9_-]{20,}|\bgh[pousr]_[A-Za-z0-9]{20,}'),
    ('email address', r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b'),
    ('literal account privilege', r'''(?:username|admin_user|coach_name)\s*(?:===?|!==?)\s*["'][a-z][a-z0-9_]*["']'''),
    ('default password bootstrap', r'''hash_password\(\s*["'][^"']+["']\s*\)'''),
    ('literal scan date', r'''lastScan\s*:\s*["']\d{4}-\d{2}-\d{2}["']'''),
)


def scan_text(relative, source):
    findings = []
    for label, pattern in RULES:
        for match in re.finditer(pattern, source):
            line = source.count('\n', 0, match.start()) + 1
            findings.append(f'{relative}:{line}: {label}')
    # Only public/example/local endpoints are expected in this distribution.
    for match in re.finditer(r'https?://([^/\s\'"<>]+)', source):
        host = match[1].split(':')[0]
        if host not in ('127.0.0.1', 'localhost', 'www.w3.org', 'github.com') and not host.endswith(('.example', '.invalid')):
            findings.append(f'{relative}:{source.count(chr(10), 0, match.start()) + 1}: unreviewed external endpoint')
    if relative == 'index.html':
        if not re.search(r'var DEFAULT_STATS\s*=\s*\{\s*weight: null, bf: null, muscle: null, muscleKg: null,\s*whr: null, bodyAge: null, torsoFat: null, lastScan: \'\'\s*\}', source):
            findings.append('index.html: default measurements must remain blank')
        if 'var DEFAULT_GOALS = [];' not in source:
            findings.append('index.html: starter goals must remain blank')
        if re.search(r"\bload: '[^'\n]*\d[^'\n]*'", source):
            findings.append('index.html: literal starter working weight requires review')
    return findings


def scan_png(path):
    """Permit pixel chunks only; reject text, EXIF and other ancillary metadata."""
    data = path.read_bytes()
    name = path.name
    if data[:8] != b'\x89PNG\r\n\x1a\n':
        return [f'{name}: invalid PNG']
    pos = 8
    while pos + 12 <= len(data):
        size = struct.unpack('>I', data[pos:pos + 4])[0]
        kind = data[pos + 4:pos + 8]
        if kind not in (b'IHDR', b'IDAT', b'IEND', b'PLTE', b'tRNS', b'gAMA', b'sRGB', b'cHRM'):
            return [f'{name}: unreviewed metadata chunk']
        pos += size + 12
        if kind == b'IEND':
            return [] if pos == len(data) else [f'{name}: trailing data']
    return [f'{name}: incomplete PNG']


def validate(root, strict_tree=False, require_node=False):
    findings = []
    node = shutil.which('node')
    if require_node and not node:
        findings.append('Node is required for JavaScript syntax verification')
    for relative in MANIFEST:
        path = root / relative
        if path.is_symlink() or not path.is_file():
            findings.append(f'{relative}: missing regular source file or symlink')
            continue
        if relative.endswith('.png'):
            findings.extend(scan_png(path))
            continue
        source = path.read_text(encoding='utf-8')
        findings.extend(scan_text(relative, source))
        if relative.endswith('.webmanifest'):
            try:
                json.loads(source)
            except ValueError:
                findings.append(f'{relative}: invalid JSON')
        if relative.endswith('.js') and node:
            result = subprocess.run([node, '--check', str(path)], capture_output=True, text=True)
            if result.returncode:
                findings.append(f'{relative}: JavaScript syntax failed (exit {result.returncode})')
        if relative.endswith('.html') and node:
            blocks = re.findall(r'<script\b[^>]*>([\s\S]*?)</script>', source, re.I)
            for i, block in enumerate(blocks, 1):
                result = subprocess.run([node, '--check'], input=block, text=True, capture_output=True)
                if result.returncode:
                    findings.append(f'{relative}: inline script {i} syntax failed (exit {result.returncode})')
    if strict_tree:
        # Inspect names only for excluded directories; never read their contents.
        for path in root.iterdir():
            if path.name == '.git':
                continue
            if path.name in SUBDIRS and path.is_dir() and not path.is_symlink():
                for child in path.iterdir():
                    if f'{path.name}/{child.name}' not in MANIFEST:
                        findings.append(f'{path.name}/: extra publication artifact')
            elif path.name not in ROOT_FILES:
                findings.append('Root contains an extra publication artifact')
    return findings, bool(node)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--strict-tree', action='store_true')
    parser.add_argument('--require-node', action='store_true')
    args = parser.parse_args()
    findings, node = validate(args.root.resolve(), args.strict_tree, args.require_node)
    for finding in findings:
        print(finding)
    if findings:
        print(f'FAIL: {len(findings)} publication findings (values withheld)')
        return 1
    print(f'PASS: {len(MANIFEST)} explicit source candidates; inline JavaScript ' + ('syntax passed' if node else 'SKIPPED (Node unavailable)'))
    print('Runtime/output/unlisted files were not read or approved. Publish only the manifest; review arbitrary personal prose manually.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
