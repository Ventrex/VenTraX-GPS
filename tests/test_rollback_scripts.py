"""Filesystem rehearsal with fake Docker, never touches any production container."""
import os
from pathlib import Path
import shutil
import subprocess
import pytest

def test_local_restore_rehearsal_without_remote(tmp_path):
    if not all(shutil.which(x) for x in ('bash','git','gzip','sha256sum','tar')):
        pytest.skip('Linux tools unavailable')
    scripts=Path('scripts').resolve();root=tmp_path/'production-fixture';root.mkdir()
    (root/'instance').mkdir();(root/'instance'/'fixture.db').write_text('working database fixture')
    (root/'docker-compose.yml').write_text('services:\n  ventrax:\n    build: .\n')
    (root/'.env').write_text('DATABASE_URL=sqlite:////app/instance/fixture.db\n')
    subprocess.run(['git','init','-q',str(root)],check=True)
    subprocess.run(['git','-C',str(root),'add','docker-compose.yml'],check=True)
    subprocess.run(['git','-C',str(root),'-c','user.name=Test','-c','user.email=test@example.com','commit','-qm','fixture'],check=True)
    binpath=tmp_path/'bin';binpath.mkdir()
    log=tmp_path/'docker.log'
    docker=binpath/'docker'
    docker.write_text("""#!/bin/bash
echo "$*" >> "$DOCKER_LOG"
case "$*" in
  'compose ps -q ventrax') echo fixture-container;;
  'inspect -f '*com.docker.compose.project*) echo fixture-project;;
  'inspect -f '*'.Image'*) echo sha256:fixture-image;;
  'inspect -f '*'.Config.Env'*) echo DATABASE_URL=sqlite:////app/instance/fixture.db;;
  'image save '*) echo fixture-image;;
esac
""")
    docker.chmod(0o755)
    env={**os.environ,'PATH':str(binpath)+':'+os.environ['PATH'],'DOCKER_LOG':str(log)}
    backup=tmp_path/'backup'
    subprocess.run(['bash',str(scripts/'backup-release.sh'),str(backup)],cwd=root,env=env,check=True,capture_output=True)
    assert (backup/'SHA256SUMS').exists() and (backup/'source.bundle').exists()
    (root/'instance'/'fixture.db').write_text('newer database fixture')
    subprocess.run(['bash',str(backup/'rollback-release.sh'),str(backup),'--restore-data'],cwd=root,env=env,check=True,capture_output=True)
    assert (root/'instance'/'fixture.db').read_text()=='working database fixture'
    assert any(p.read_text()=='newer database fixture' for p in tmp_path.glob('ventrax-pre-restore-*/instance/fixture.db'))
    commands=log.read_text()
    assert 'image load -i ' in commands and 'up -d --no-build --force-recreate ventrax' in commands
    assert ' pull ' not in commands and 'git fetch' not in commands
