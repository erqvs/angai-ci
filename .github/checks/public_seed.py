"""Build or restore only the reviewed public sccache recipe. No private job saves a cache."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile

VERSION = '0.23.0'
SOURCE = '3aa20ac35a1bfc89460ce4aa8a596d3f2159d798'
RECIPES = {
    'solidz': ('public-rust', SOURCE),
    'fieldz': ('public-field', '816c23823f9033b697a283b21a0535a923a6a58e'),
}
TOOLS = {
    ('Linux', 'X64'): ('x86_64-unknown-linux-musl', '14a7dbbc66390341a5107c442d01e2c79b384d9730eaa5e480c7fbb75133fecb'),
    ('macOS', 'ARM64'): ('aarch64-apple-darwin', '7fb58b9f629842d2922912ba81ef27b06c41f32e2b5b44db389b4a98da55753b'),
    ('Windows', 'X64'): ('x86_64-pc-windows-msvc', '46af930d69ee37e5a2153813d726b77597517c77a01d0744c56e2d19a4e7bc9d'),
}


def digest(path):
    with path.open('rb') as f:
        h = hashlib.sha256()
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
        return h.hexdigest()


def recipe():
    return RECIPES[os.environ.get('SEED_PRODUCT', 'solidz')]


# Only add a historical workflow hash after reviewing it for identical compiler inputs.
COMPATIBLE = {'public-rust': frozenset(), 'public-field': frozenset()}


def workflow_hash(name):
    return digest(Path(__file__).resolve().parents[1] / 'workflows' / (name + '-seed.yml'))


def pin_issues(entries, product, runner, *, image=None):
    """Offline eligibility only. Never relax restore or infer a hit from an eligible pin."""
    name, _ = RECIPES[product]
    pin = entries.get(name, {}).get(runner)
    if not pin:
        return ['absent']
    issues = []
    if pin.get('expires', '') <= time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()):
        issues.append('expired')
    if pin.get('recipe') not in COMPATIBLE[name] and pin.get('recipe') != workflow_hash(name):
        issues.append('recipe')
    for key in ('image', 'version', 'arch'):
        if not pin.get(key) or (image is not None and pin[key] != image.get(key)):
            issues.append(key)
    return issues


def select_pin(entries, product, runner, *, image=None):
    if not pin_issues(entries, product, runner, image=image):
        return entries[RECIPES[product][0]][runner]


def identity():
    # The recipe changes with its workflow, not the consuming repository's revision.
    return dict(source=recipe()[1], recipe=workflow_hash(recipe()[0]), tool=VERSION, image=os.environ['ImageOS'],
                version=os.environ['ImageVersion'], arch=os.environ['RUNNER_ARCH'], runner=os.environ['SEED_RUNNER'])


def tool(root):
    triple, expected = TOOLS[os.environ['RUNNER_OS'], os.environ['RUNNER_ARCH']]
    name = f'sccache-v{VERSION}-{triple}'
    url = f'https://github.com/mozilla/sccache/releases/download/v{VERSION}/{name}.tar.gz'
    archive = root / 'tool.tar.gz'
    subprocess.run(['curl', '-fsSL', '--max-time', '30', '-o', str(archive), url], check=True)
    if digest(archive) != expected:
        raise ValueError('tool digest')
    exe = root / ('sccache.exe' if os.name == 'nt' else 'sccache')
    with tarfile.open(archive) as tar:
        member = tar.getmember(f'{name}/{exe.name}')
        if not member.isfile():
            raise ValueError('tool member')
        with tar.extractfile(member) as src, exe.open('xb') as dst:
            shutil.copyfileobj(src, dst)
    exe.chmod(0o700)
    return exe


def unpack(archive, expected, dest, pin=None):
    if digest(archive) != expected:
        raise ValueError('seed digest')
    with zipfile.ZipFile(archive) as z:
        expected_recipe = identity()
        # Pins bind the reviewed producer's workflow bytes, even after a later producer update.
        if pin:
            expected_recipe['recipe'] = pin['recipe']
        if json.loads(z.read('recipe.json')) != expected_recipe:
            raise ValueError('different recipe or runner image')
        if sum(m.file_size for m in z.infolist()) > min(8 << 30, shutil.disk_usage(dest).free // 2):
            raise ValueError('cache too large')
        count = 0
        for member in z.infolist():
            if member.filename == 'recipe.json' or member.is_dir():
                continue
            parts = member.filename.split('/')
            if parts[0] != 'cache' or any(p in ('', '.', '..') or '\\' in p or ':' in p for p in parts):
                raise ValueError('unexpected seed path')
            path = dest.joinpath(*parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            with z.open(member) as src, path.open('xb') as dst:
                shutil.copyfileobj(src, dst)
            count += 1
        if not count:
            raise ValueError('empty cache')


def restore(root, pin):
    # Pin the immutable Actions artifact id AND its digest out of band. No latest, PR, prefix or cache-name lookup.
    repo = os.environ['GITHUB_REPOSITORY']
    artifact = int(pin['artifact'])
    api = f'repos/{repo}/actions'
    run = json.loads(subprocess.check_output(['gh', 'api', f"{api}/runs/{int(pin['run'])}"], timeout=12))
    if (run['event'], run['head_branch'], run['path'], run['head_sha'], run['head_repository']['full_name']) != (
            'workflow_dispatch', 'main', f'.github/workflows/{recipe()[0]}-seed.yml', pin['commit'], repo):
        raise ValueError('untrusted seed run')
    # Matrix siblings can still be queued, failed or retried. Only the pinned job can produce this runner's seed.
    runner = os.environ['SEED_RUNNER']
    job = json.loads(subprocess.check_output(['gh', 'api', f"{api}/jobs/{int(pin['job'])}"], timeout=12))
    if (job['id'], job['run_id'], job['head_sha'], job['name'], job['labels'], job['status'], job['conclusion']) != (
            int(pin['job']), int(pin['run']), pin['commit'], f'seed ({runner})', [runner], 'completed', 'success'):
        raise ValueError('untrusted seed job')
    meta = json.loads(subprocess.check_output(['gh', 'api', f'{api}/artifacts/{artifact}'], timeout=12))
    if (meta['id'] != artifact or not job['started_at'] <= meta['created_at'] <= job['completed_at']
            or meta['workflow_run']['id'] != int(pin['run']) or meta['digest'] != 'sha256:' + pin['sha256'] or meta['expired']
            or meta['name'] != recipe()[0] + '-' + os.environ['SEED_RUNNER']):
        raise ValueError('untrusted seed artifact')
    archive = root / 'seed.zip'
    with archive.open('xb') as f:
        subprocess.run(['gh', 'api', f'{api}/artifacts/{artifact}/zip'], stdout=f, check=True, timeout=90)
    unpack(archive, pin['sha256'], root, pin)
    archive.unlink()


def finish():
    live = Path(os.environ['SCCACHE_DIR'])
    for command in ('--show-stats', '--stop-server'):
        try:
            subprocess.run([os.environ['RUSTC_WRAPPER'], command], check=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            print(f'sccache {command} unavailable; checking disk entries instead')
    # Publish only completed local object ZIPs in sccache's two-level hex buckets.
    # Exclude scratch files, preprocessor metadata, links and partial writes.
    if live.is_symlink() or not live.is_dir():
        raise ValueError('missing local cache')
    bundle = live.parent / 'bundle'
    bundle.mkdir()
    count = size = 0
    for path in live.glob('*/*/*'):
        key = path.name
        if not re.fullmatch('[0-9a-f]{16,128}', key) or path.relative_to(live).parts != (key[0], key[1], key):
            continue
        if path.resolve() != live.resolve() / key[0] / key[1] / key or not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError('unsafe cache object')
        dest = bundle / 'cache' / key[0] / key[1] / key
        dest.parent.mkdir(parents=True, exist_ok=True)
        path.rename(dest)
        with zipfile.ZipFile(dest) as obj:
            if not any(info.file_size for info in obj.infolist()) or obj.testzip() is not None:
                raise ValueError('invalid cache object')
        count += 1
        size += dest.stat().st_size
    if not count or size > 8 << 30:
        raise ValueError('empty or oversized cache')
    (bundle / 'recipe.json').write_text(json.dumps(identity()))
    print(f'Public cache: {count} objects, {size} bytes')


def metrics(dest):
    status = os.environ.get('SEED_STATUS')
    if status not in ('active', 'start_failed', 'no_pin', 'not_enabled'):
        status = 'restore_failed'
    elapsed = os.environ.get('SEED_RESTORE_MS', '')
    report = dict(status=status, restoreMs=int(elapsed) if elapsed.isdecimal() else None,
                  hits=None, misses=None, readHitMs=None)
    if status == 'active':
        try:
            raw = subprocess.check_output([os.environ['SEED_WRAPPER'], '--show-stats', '--stats-format=json'],
                                          stderr=subprocess.DEVNULL, timeout=8)
            data = json.loads(raw)
            if not data.get('effective_cache_mode'):
                raise ValueError('no responding cache server')
            stats = data['stats']
            hits, misses = (sum(stats[k]['counts'].values()) for k in ('cache_hits', 'cache_misses'))
            duration = stats['cache_read_hit_duration']
            report.update(hits=hits, misses=misses, readHitMs=duration['secs']*1000 + duration['nanos']//1000000)
        except (OSError, ValueError, TypeError, AttributeError, KeyError, subprocess.SubprocessError):
            report['status'] = 'stats_unavailable'
    with dest.open('x', encoding='utf-8') as f:
        json.dump(report, f)


def main():
    if sys.argv[1] == 'metrics':
        return metrics(Path(sys.argv[2]))
    if sys.argv[1] == 'finish':
        return finish()
    producing = sys.argv[1] == 'produce'
    if not producing:
        if sys.argv[1] != 'restore':
            raise ValueError('expected restore or produce')
        pins = json.loads(Path(__file__).with_name('public-seeds.json').read_text())
        pin = select_pin(pins.get(os.environ['GITHUB_REPOSITORY'], {}), os.environ.get('SEED_PRODUCT', 'solidz'),
                         os.environ['SEED_RUNNER'], image=identity())
        if not pin:
            return 'no_pin'
    root = Path(tempfile.mkdtemp(dir=os.environ['RUNNER_TEMP'], prefix='public-seed-'))
    if producing:
        (root / 'cache').mkdir()
    else:
        restore(root, pin)
    os.environ.pop('GH_TOKEN', None)
    exe = tool(root)
    dest = root / 'cache'
    # Export only after the whole restore has succeeded. Never start a server with a GitHub token.
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as out:
        if producing:
            print(f'bundle={root.as_posix()}/bundle', file=out)
        print(f'wrapper={exe.as_posix()}\ncache={dest.as_posix()}', file=out)


if __name__ == '__main__':
    if sys.argv[1] == 'restore':
        started = time.monotonic()
        state = 'restore_failed'
        try:
            state = main() or 'restored'
        finally:
            with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as out:
                print(f'status={state}\nrestore_ms={int((time.monotonic()-started)*1000)}', file=out)
    else:
        main()
