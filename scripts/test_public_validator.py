"""Synthetic negative fixtures for the publication gate; no runtime data access."""
import os
from pathlib import Path
import shutil
import tempfile
import unittest
import verify_public


class ValidatorTests(unittest.TestCase):
    def test_detects_private_material_without_echoing_it(self):
        for text in ('/ho' + 'me/synthetic/private/settings',
                     'https://' + '192.168.9.9/service',
                     'synthetic' + '@example.test',
                     'sk-' + 'x' * 24,
                     "username === " + "'synthetic_owner'",
                     "hash_password(" + "'synthetic-password')",
                     "lastScan: " + "'2000-01-01'",
                     'https://' + 'unreviewed.test/service'):
            findings = verify_public.scan_text('synthetic.py', text)
            self.assertTrue(findings)
            self.assertNotIn(text, '\n'.join(findings))

    def test_strict_export_and_extra_artifact(self):
        with tempfile.TemporaryDirectory(prefix='public-scan-', dir=os.environ.get('TMPDIR')) as tmp:
            root = Path(tmp)
            for folder in verify_public.SUBDIRS:
                (root / folder).mkdir()
            for relative in verify_public.MANIFEST:
                shutil.copyfile(verify_public.ROOT / relative, root / relative)
            findings, _ = verify_public.validate(root, strict_tree=True)
            self.assertEqual(findings, [])
            (root / 'runtime').mkdir()
            (root / 'runtime' / 'unread.db').write_bytes(b'synthetic-not-a-database')
            self.assertTrue(verify_public.validate(root, strict_tree=True)[0])
            (root / 'runtime' / 'unread.db').unlink(); (root / 'runtime').rmdir()
            (root / 'deploy' / 'production.env').write_text('UNREVIEWED=1', encoding='utf-8')
            self.assertIn('deploy/: extra publication artifact', verify_public.validate(root, strict_tree=True)[0])

    def test_blank_defaults_required(self):
        findings = verify_public.scan_text('index.html', "var DEFAULT_STATS = {weight: 99};")
        self.assertIn('index.html: default measurements must remain blank', findings)

    @unittest.skipUnless(shutil.which('node'), 'Node unavailable')
    def test_javascript_syntax_failure_is_reported(self):
        with tempfile.TemporaryDirectory(prefix='public-js-', dir=os.environ.get('TMPDIR')) as tmp:
            root = Path(tmp)
            (root / 'index.html').write_text('<script>function {</script>', encoding='utf-8')
            findings, _ = verify_public.validate(root)
            self.assertTrue(any('syntax failed' in finding for finding in findings))


if __name__ == '__main__':
    unittest.main()
