"""Exercise installed console commands and deployment files outside the checkout."""
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile


def main():
    scripts = Path(sys.executable).parent
    suffix = '.exe' if os.name == 'nt' else ''
    launcher = scripts / ('lite3-launcher' + suffix)
    deployer = scripts / ('lite3-deploy' + suffix)
    assert launcher.is_file(), 'The wheel must install lite3-launcher'
    assert deployer.is_file(), 'The wheel must install lite3-deploy'

    result = subprocess.run([str(deployer), '--help'], check=True, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
    assert '--target' in result.stdout and '--source' in result.stdout, result.stdout
    if os.name != 'nt':
        with tempfile.TemporaryDirectory(prefix='lite3-installed-deploy-cli-') as directory:
            root = Path(directory)
            fake_launcher = root / 'launcher.py'
            fake_launcher.write_text(
                'import json, os, sys\n'
                'with open(os.environ["FAKE_LAUNCHER_LOG"], "a") as log:\n'
                '    log.write(json.dumps(sys.argv[1:]) + "\\n")\n'
                'if sys.argv[1] == "deploy":\n'
                '    with open(sys.argv[sys.argv.index("--result-file") + 1], "w") as result:\n'
                '        json.dump({"build_id": "sha256:" + "a" * 64}, result)\n', encoding='utf-8')
            git = root / 'git'
            git.write_text(
                '#!/bin/sh\n'
                'if [ "${FAIL_GIT-}" = 1 ]; then\n'
                '  echo called > "$FAKE_GIT_LOG"\n'
                '  exit 1\n'
                'fi\n'
                'if [ "$1" = clone ]; then\n'
                '  for destination do :; done\n'
                '  mkdir -p "$destination/src/lite3/tools"\n'
                '  cp "$FAKE_LAUNCHER" "$destination/src/lite3/tools/launcher.py"\n'
                'else\n'
                '  printf "fixture-revision\\n"\n'
                'fi\n', encoding='utf-8')
            git.chmod(0o755)
            ssh = root / 'ssh'
            ssh.write_text(
                '#!/bin/sh\n'
                'printf "%s\\n" "$*" >> "$FAKE_SSH_LOG"\n'
                'case "$*" in\n'
                '  *"-O check"*) exit 1 ;;\n'
                '  *"python3 - idle"*) echo "Robot control is idle." ;;\n'
                '  *"python3 - backup"*) echo null ;;\n'
                'esac\n', encoding='utf-8')
            ssh.chmod(0o755)
            scp = root / 'scp'
            scp.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$FAKE_SCP_LOG"\n', encoding='utf-8')
            scp.chmod(0o755)
            launcher_log, ssh_log, scp_log = root / 'launcher.log', root / 'ssh.log', root / 'scp.log'
            env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ['PATH'],
                       FAKE_LAUNCHER=str(fake_launcher), FAKE_LAUNCHER_LOG=str(launcher_log),
                       FAKE_SSH_LOG=str(ssh_log), FAKE_SCP_LOG=str(scp_log),
                       LITE3_DEV_SERVER_REPOSITORY='fixture-repository')
            subprocess.run([str(deployer), '--target', 'robot@example.test', '--jump', 'gateway@example.test',
                            '--source', 'dev:latest'],
                           env=env, check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
            deploy, restart = (json.loads(line) for line in launcher_log.read_text().splitlines())
            assert deploy[:3] == ['deploy', 'robot@example.test', '--result-file'], deploy
            assert deploy[4:6] == ['--jump', 'gateway@example.test'], deploy
            assert restart[:5] == ['service', 'restart', 'robot@example.test', '--jump', 'gateway@example.test'], restart
            assert restart[-2:] == ['--expect-build', 'sha256:' + 'a' * 64], restart
            assert 'python3 - idle' in ssh_log.read_text()
            assert 'python3 - backup' in ssh_log.read_text()
            assert 'ControlMaster=auto' in ssh_log.read_text(), 'SSH wrapper was bypassed'

            # Run the installed launcher and its complete bundle with Git unavailable.
            from lite3.bundle import read_bundle, write_deployment_manifest
            from lite3.tools._dependencies import ARCHIVE_NAME, write_dependency_archive
            from lite3.tools.launcher import BUNDLE_ROOT, read_deploy_source
            git_log = root / 'git.log'
            result = subprocess.run([str(deployer), '--target', 'robot@example.test', '--direct', '--verbose'],
                                    env=dict(env, FAIL_GIT='1', FAKE_GIT_LOG=str(git_log)), check=True,
                                    text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
            files, missing = read_bundle(BUNDLE_ROOT)
            assert not missing, missing
            dependency_archive = root / ARCHIVE_NAME
            write_dependency_archive(dependency_archive, read_deploy_source)
            files.append((ARCHIVE_NAME, dependency_archive.read_bytes()))
            build = write_deployment_manifest(BUNDLE_ROOT, root / 'expected-manifest.json', files).build_id
            assert build.startswith('sha256:'), build
            assert 'Deployed build: ' + build in result.stdout, result.stdout
            assert 'Deployment succeeded.' in result.stdout, result.stdout
            assert shlex.quote(str(BUNDLE_ROOT / 'lite3/tools/launcher.py')) + ' deploy' in result.stderr, result.stderr
            assert 'ControlMaster=auto' in scp_log.read_text(), 'SCP wrapper was bypassed'
            assert not git_log.exists(), 'Deployment from a wheel must not call Git'

            result = subprocess.run([str(launcher), 'deploy', 'robot@example.test', '--direct', '--backend', 'none'],
                                    env=env, check=True, text=True, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, timeout=15)
            assert 'Deployed build: sha256:' in result.stdout, result.stdout
            assert 'robot@example.test:lite3-dev-server/' in scp_log.read_text()
            for arguments in (['doctor', 'robot@example.test', '--direct'],
                              ['service', 'status', 'robot@example.test', '--direct']):
                subprocess.run([str(launcher), *arguments], env=env, check=True, text=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)

    # Read the installed bundle and run it with site packages hidden, as on a device.
    from lite3.tools.launcher import BUNDLE_ROOT, SERVER_BUNDLE, read_deploy_source
    from lite3.tools._dependencies import ARCHIVE_NAME, write_dependency_archive
    from lite3.bundle import write_deployment_manifest
    from lite3.provenance import source_files
    with tempfile.TemporaryDirectory(prefix='lite3-installed-deploy-') as directory:
        deployed = Path(directory)
        captured = []
        for source, folder in SERVER_BUNDLE:
            name = (Path(folder).relative_to('lite3-dev-server') / source.name).as_posix()
            destination = deployed / name
            captured.append((name, source.read_bytes()))
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(source), str(destination))
        package_files = {'lite3/' + name for name, _ in source_files(BUNDLE_ROOT / 'lite3')}
        assert {name for name, _ in captured} == package_files, 'Deployment bundle omits package files'
        write_dependency_archive(deployed / ARCHIVE_NAME, read_deploy_source)
        captured.append((ARCHIVE_NAME, (deployed / ARCHIVE_NAME).read_bytes()))
        write_deployment_manifest(BUNDLE_ROOT, deployed / '_build.json', captured)
        subprocess.run([sys.executable, '-I', '-B',
                        str(Path(__file__).with_name('installed_sdk_smoke.py')),
                        str(deployed)], check=True, timeout=30)
    print('PASS: installed commands, deployment requests, and deployment bundle')


if __name__ == '__main__':
    main()
