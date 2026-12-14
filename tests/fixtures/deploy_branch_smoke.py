"""Exercise deployment branch selection without connecting to a robot.

Run separately: python3 -B tests/fixtures/deploy_branch_smoke.py
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / 'src' / 'lite3' / 'tools' / 'deploy.py'


@unittest.skipIf(os.name == 'nt', 'Deployment command fixtures require POSIX executables')
class DeployBranchTests(unittest.TestCase):
    def setUp(self):
        git = shutil.which('git')
        if not git:
            self.skipTest('Git is required for local branch deployment tests')
        temporary = tempfile.TemporaryDirectory(prefix='lite3-branch-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repository = self.root / 'repository'
        self.repository.mkdir()
        self.bin = self.root / 'bin'
        self.bin.mkdir()

        def run_git(*args):
            subprocess.run([git, '-C', str(self.repository), '-c', 'user.name=Deploy Test',
                            '-c', 'user.email=deploy@example.test', '-c', 'commit.gpgsign=false',
                            '-c', 'core.hooksPath=/dev/null', *args], check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)

        run_git('init', '--quiet')
        run_git('symbolic-ref', 'HEAD', 'refs/heads/main')
        launcher = self.repository / 'src' / 'lite3' / 'tools' / 'launcher.py'
        launcher.parent.mkdir(parents=True)
        launcher.write_text("print('MAIN BRANCH LAUNCHER')\nprint('Deployed build: sha256:' + 'a' * 64)\n", encoding='utf-8')
        (self.repository / 'VERSION').write_text('98.76.54\n', encoding='utf-8')
        run_git('add', 'src/lite3/tools/launcher.py', 'VERSION')
        run_git('commit', '--quiet', '-m', 'main launcher')
        run_git('tag', 'release')
        run_git('checkout', '--quiet', '-b', 'feature/field-test')
        launcher.write_text("print('FEATURE BRANCH LAUNCHER')\nprint('Deployed build: sha256:' + 'a' * 64)\n", encoding='utf-8')
        run_git('commit', '--quiet', '-am', 'feature launcher')
        run_git('checkout', '--quiet', '-b', 'legacy/field-test', 'main')
        launcher.unlink()
        legacy = self.repository / 'src' / 'launcher.py'
        legacy.write_text("print('LEGACY BRANCH LAUNCHER')\nprint('Deployed build: sha256:' + 'a' * 64)\n", encoding='utf-8')
        run_git('add', '-A')
        run_git('commit', '--quiet', '-m', 'legacy launcher')

        for name in ('ssh', 'scp'):
            executable = self.bin / name
            executable.write_text(
                '#!/usr/bin/env python3\n'
                'import os, sys\n'
                "if '-O' in sys.argv[1:]:\n"
                '    sys.exit(1)\n'
                "open(os.environ['FAKE_SSH_LOG'], 'a').write('contact\\n')\n"
                "if sys.argv[-1] == 'python3 - idle':\n"
                "    print('Robot control is idle.')\n"
                "elif sys.argv[-1] == 'python3 - backup':\n"
                "    print('null')\n", encoding='utf-8')
            executable.chmod(0o755)

    def run_deploy(self, *args):
        env = os.environ.copy()
        env.update(PATH=str(self.bin) + os.pathsep + env['PATH'],
                   LITE3_DEV_SERVER_REPOSITORY=self.repository.as_uri(),
                   FAKE_SSH_LOG=str(self.root / 'ssh.log'))
        return subprocess.run([sys.executable, str(SCRIPT), *args], env=env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)

    def test_explicit_main_uses_main_even_when_repository_head_differs(self):
        result = self.run_deploy('--source', 'main:latest')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('MAIN BRANCH LAUNCHER', result.stdout)
        self.assertNotIn('FEATURE BRANCH LAUNCHER', result.stdout)
        self.assertIn('@main', result.stdout)
        self.assertIn('98.76.54', result.stdout)

    def test_uses_the_selected_branch(self):
        result = self.run_deploy('--source', 'feature/field-test:latest')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('FEATURE BRANCH LAUNCHER', result.stdout)
        self.assertNotIn('MAIN BRANCH LAUNCHER', result.stdout)
        self.assertIn('@feature/field-test', result.stdout)

    def test_uses_launcher_from_a_legacy_branch(self):
        result = self.run_deploy('--source', 'legacy/field-test:latest')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('LEGACY BRANCH LAUNCHER', result.stdout)
        self.assertIn('@legacy/field-test', result.stdout)

    def test_missing_branch_or_tag_does_not_contact_robot(self):
        for name in ('missing', 'release'):
            with self.subTest(name=name):
                result = self.run_deploy('--source', name + ':latest')
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('@' + name, result.stdout)
                self.assertIn(name, result.stderr)
                self.assertFalse((self.root / 'ssh.log').exists())


if __name__ == '__main__':
    unittest.main()
