"""Cached resource identity: cache hits return the full-capture identity."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'tests/nextflow/resource_identity_cache.nf'
NEXTFLOW = shutil.which('nextflow')
JAVA_CANDIDATES = [None, '/usr/lib/jvm/java-25-openjdk', '/usr/lib/jvm/java-17-openjdk']


def java_env():
    for candidate in JAVA_CANDIDATES:
        env = dict(os.environ)
        if candidate:
            if not Path(candidate).exists():
                continue
            env['JAVA_HOME'] = candidate
            env['JAVA_CMD'] = str(Path(candidate) / 'bin/java')
        probe = subprocess.run([NEXTFLOW, '-version'], capture_output=True, text=True, env=env)
        if probe.returncode == 0:
            return env
    return None


@unittest.skipUnless(NEXTFLOW, 'nextflow executable not found')
class ResourceIdentityCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = java_env()
        if cls.env is None:
            raise unittest.SkipTest('no compatible Java runtime for nextflow')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.resource = self.base / 'resource'
        (self.resource / 'nested').mkdir(parents=True)
        (self.resource / 'signal.txt').write_bytes(b'old\n')
        (self.resource / 'nested/model.bin').write_bytes(bytes(range(256)) * 64)
        self.cache = self.base / 'identity-cache'

    def run_capture(self, tag):
        work = self.base / f'work-{tag}'
        result = subprocess.run(
            [NEXTFLOW, 'run', str(SCRIPT), '--root', str(self.resource),
             '--cache_dir', str(self.cache), '-work-dir', str(work),
             '-ansi-log', 'false', '-name', f'identity_cache_{tag}'],
            capture_output=True, text=True, timeout=300, env=self.env, cwd=self.base)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        line = next(l for l in result.stdout.splitlines() if l.startswith('CACHE_CONTROL='))
        return json.loads(line.split('=', 1)[1])

    def assert_consistent(self, row):
        self.assertEqual(row['plain'], row['first'])
        self.assertEqual(row['first'], row['second'])

    def test_cached_capture_matches_plain_and_persists(self):
        first = self.run_capture('cold')
        self.assert_consistent(first)
        caches = list(self.cache.glob('*.json'))
        self.assertEqual(len(caches), 1)
        stored = json.loads(caches[0].read_text())
        self.assertEqual(stored['fingerprint'], first['fingerprint'])
        self.assertEqual(stored['identity'], first['plain'])
        # A second launch (fresh JVM) returns the same identity from the cache.
        self.assertEqual(self.run_capture('warm')['first'], first['plain'])

    def test_content_change_invalidates_cache(self):
        first = self.run_capture('cold')
        (self.resource / 'signal.txt').write_bytes(b'new bytes\n')
        changed = self.run_capture('changed')
        self.assert_consistent(changed)
        self.assertNotEqual(changed['first'], first['plain'])

    def test_permission_change_invalidates_cache(self):
        first = self.run_capture('cold')
        (self.resource / 'signal.txt').chmod(0o755)
        changed = self.run_capture('chmod')
        self.assertNotEqual(changed['fingerprint'], first['fingerprint'])


if __name__ == '__main__':
    unittest.main()
