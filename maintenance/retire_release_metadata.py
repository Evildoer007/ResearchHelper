"""Retire release metadata and exact, superseded local upgrade copies."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'packaging'))
from build_current import verify_current_build, write_record, build_lock, current_sources_match
import reconcile_delivery as delivery
import release_retention as retention


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def archive_owners(root):
    owners = {}
    for receipt in (root/'result/build-candidates').glob('*/candidate.json'):
        if receipt.is_symlink():
            continue
        try:
            record = json.loads(receipt.read_text())
            manifest = receipt.parent/'release-manifest.json'
            if (record.get('schema') != 'researchhelper.current-build.v1' or manifest.is_symlink()
                    or digest(manifest) != record['manifest_sha256']):
                continue
            for key, kind in (('dmg', 'app'), ('skill', 'skill')):
                artifact = record.get('artifacts', {}).get(key, {})
                path = Path(artifact.get('path', ''))
                if (path.is_absolute() and path.parent.parent.parent == root/'versions'/kind
                        and artifact.get('sha256') == path.parent.name):
                    owners.setdefault(str(path.parent), dict(filename=path.name, sha256=artifact['sha256'],
                        version=path.parent.parent.name.removeprefix('v'), receipt=str(receipt)))
        except (OSError, KeyError, ValueError, TypeError):
            continue
    # Early layouts lack retained candidate manifests but have exact archive
    # retirement receipts. A completed, matching move is sufficient authority
    # for its remaining metadata; unknown paths and modified records stay put.
    for receipt in (root/'result/maintenance/release-retirement').glob('*/receipt.json'):
        if receipt.is_symlink():
            continue
        try:
            record = json.loads(receipt.read_text())
            if record.get('status') != 'retired_recoverably':
                continue
            moved = {item['source'] for item in record.get('moves', []) if item.get('moved') is True}
            for item in record.get('targets', []):
                path = Path(item.get('path', ''))
                if (item.get('category') != 'superseded_archive' or str(path) not in moved
                        or not path.is_absolute() or not path.parent.exists()
                        or str(path.parent) in owners or item.get('sha256') != path.parent.name):
                    continue
                kind = path.parent.parent.parent
                if kind not in (root/'versions/app', root/'versions/skill'):
                    continue
                owner = dict(filename=path.name, sha256=item['sha256'],
                    version=path.parent.parent.name.removeprefix('v'), receipt=str(receipt))
                if metadata_only(path.parent, owner):
                    owners[str(path.parent)] = owner
        except (OSError, KeyError, ValueError, TypeError):
            continue
    return owners


def metadata_only(folder, owner):
    """A matching record is required; edits and unknown files are retained."""
    if (folder.is_symlink() or not folder.is_dir() or not re.fullmatch('[0-9a-f]{64}', folder.name)
            or {entry.name for entry in folder.iterdir()} != {'artifact.json'}):
        return False
    file = folder/'artifact.json'
    if file.is_symlink() or not file.is_file():
        return False
    expected = {key: owner[key] for key in ('filename', 'sha256', 'version')}
    expected.update(status='retained_bytes', formal_release_verified=False)
    try:
        return json.loads(file.read_text()) == expected
    except (OSError, ValueError):
        return False


def _local_upgrade_record(root, path, kind):
    parent = root / 'result/maintenance' / kind
    if (path.parent.parent != parent or path.name != 'receipt.json' or path.resolve() != path
            or not re.fullmatch(r'\d{8}-\d{6}-\d{6}', path.parent.name)
            or not retention.is_local_release_record(path, parent)):
        raise RuntimeError('安装或同步回执路径不匹配')
    return json.loads(path.read_bytes())


def _upgrade_receipt(root, path, kind, selected, status):
    record = _local_upgrade_record(root, path, kind)
    if record.get('candidate') != str(selected) or record.get('status') != status:
        raise RuntimeError('安装或同步未完成，或回执属于另一构建')
    return record


def _demo_before_images(sync, previous, current):
    """A sync receipt alone never authorizes deletion of a user's local edits."""
    old = dict(previous['directory_artifacts']['demo']['files'])
    old['researchhelper-release.json'] = old['manifest.json']
    before = {}
    for item in sync['changes']:
        index, name, prior = item['destination'], item['file'], item['before']
        if (type(index) is not int or index not in (0, 1) or name not in current
                or item['after'] != current[name] or prior is not None and prior != old.get(name)):
            raise RuntimeError('同步前的文件未匹配旧版Demo，保留副本')
        if prior is not None:
            before[f'{index}/{name}'] = prior
    return before


def _generated_demo_backups(root, selected, sync, folder, current):
    """Bind each numbered public asset to the exact file in an accepted release."""
    from demo.sync_demo import NUMBERED_PUBLIC_COPY, release_name

    staged = sync.get('generated_copies', [])
    planned = sync.get('planned_generated_copies', [])
    if len(staged) != len(planned):
        raise RuntimeError('Demo编号副本与同步计划不一致')
    backups = {}
    for copy, plan in zip(staged, planned, strict=True):
        index, name, sha = copy['destination'], copy['file'], copy['sha256']
        relative = Path(release_name(name))
        match = NUMBERED_PUBLIC_COPY.fullmatch(relative.name)
        saved = f'generated-copies/{index}/{name}'
        if (type(index) is not int or index not in (0, 1) or not match
                or relative.parts[0] != 'public' or 'reports' in relative.parts
                or name in current or saved in backups or type(plan.get('destination')) is not int
                or copy != {**plan, 'recovery': str(folder/saved)}):
            raise RuntimeError('Demo编号副本路径或同步记录不一致')
        original = relative.with_name(match['stem'] + match['suffix']).as_posix()
        if original not in current:
            raise RuntimeError('Demo编号副本没有对应的现用文件')
        origin = Path(copy['provenance'])
        if origin == selected:
            expected = current[original]
        else:
            prior = _local_upgrade_record(root, origin, 'demo-sync')
            if (prior.get('schema') != 'researchhelper.demo-sync.v2'
                    or prior.get('status') != 'synced_offline_candidate'
                    or prior.get('destinations') != sync['destinations']
                    or prior.get('untouched_files_unchanged') is not True
                    or not any(type(row.get('destination')) is int and row['destination'] == index
                               and row.get('file') == original and row.get('after') == sha
                               for row in prior.get('changes', []))):
                raise RuntimeError('Demo编号副本未匹配历史同步记录')
            candidate = Path(prior['candidate'])
            manifest = candidate.with_name('release-manifest.json')
            if (candidate.parent.parent != root/'result/build-candidates' or candidate.name != 'candidate.json'
                    or not re.fullmatch(r'\d{8}-\d{6}-\d{6}', candidate.parent.name)
                    or not retention._accepted_current_candidate(root, candidate)
                    or not retention.is_local_release_record(manifest, root)):
                raise RuntimeError('Demo编号副本缺少已验收的历史发布清单')
            raw = manifest.read_bytes()
            if hashlib.sha256(raw).hexdigest() != json.loads(candidate.read_bytes())['manifest_sha256']:
                raise RuntimeError('Demo编号副本的历史发布清单已变化')
            expected = json.loads(raw)['directory_artifacts']['demo']['files'].get(original)
        if not expected or sha != expected:
            raise RuntimeError('Demo编号副本不匹配同名发布文件')
        backups[saved] = expected
    return backups


def _verified_skill(root, expected, *, pending=None):
    """Accept one displaced installation only when its original discovery link survives."""
    from skill.install_project_skill import check_discovery, require_local_skill_entry, verify_installation

    target = root/'.skills/researchhelper'
    discovery = root/'.agents/skills/researchhelper'
    check_discovery(discovery, target)
    if not discovery.is_symlink() or discovery.resolve() != target:
        raise RuntimeError('项目Skill入口不符，保留现有目录')
    if target.is_symlink() or target.exists() or pending is None:
        if verify_installation(target, preserve_empty_directories=True) != expected:
            raise RuntimeError('当前项目Skill已变化')
        return
    require_local_skill_entry(target.parent)
    copies = [p for p in target.parent.iterdir() if re.fullmatch(r'researchhelper ([2-9]|[1-9]\d+)', p.name)]
    if len(copies) != 1:
        raise RuntimeError('无法唯一识别可恢复的项目Skill')
    source = copies[0]
    if verify_installation(source) != expected or any(
            p.is_file() and p.lstat().st_nlink != 1 for p in source.rglob('*')):
        raise RuntimeError('编号Skill与当前版本不符，保留原件')
    tracked = retention._tracked_paths(root)
    for folder in (source, target):
        name = folder.relative_to(root).as_posix()
        if name in tracked or any(path.startswith(name+'/') for path in tracked):
            raise RuntimeError('项目Skill路径受版本控制，保留原件')
    info = source.lstat()
    pending.append(dict(category='restore_skill', path=str(source), destination=str(target), bytes=0,
                        device=info.st_dev, inode=info.st_ino, manifest_sha256=expected))


def _restore_skill(root, repair):
    """Darwin RENAME_EXCL protects even a new, empty target directory."""
    import ctypes

    check = []
    _verified_skill(root, repair['manifest_sha256'], pending=check)
    if check != [repair]:
        raise RuntimeError('项目Skill在核对后发生变化')
    exclusive = 0x00000004
    rename = ctypes.CDLL(None, use_errno=True).renamex_np
    rename.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
    if rename(os.fsencode(repair['path']), os.fsencode(repair['destination']), exclusive):
        raise OSError(ctypes.get_errno(), 'Skill目录未能原位恢复，已保留现有文件')
    _verified_skill(root, repair['manifest_sha256'])


def _verified_delivery(root, selected, install_path, sync_path, *, pending=None):
    from app.macos import install_app
    from demo import sync_demo

    if not retention.permanent_cleanup_enabled(root) or not retention._accepted_current_candidate(root, selected):
        raise RuntimeError('缺少本构建验收记录或项目保留策略')
    current = verify_current_build(selected, root)
    current_sources_match(root, current['source_hashes'])
    installed = _upgrade_receipt(root, install_path, 'app-installation', selected, 'installed_verified')
    sync = _upgrade_receipt(root, sync_path, 'demo-sync', selected, 'synced_offline_candidate')
    if (installed['candidate_receipt_sha256'] != digest(selected)
            or installed['destination'] != str(install_app.DESTINATION)
            or installed['image_sha256'] != current['artifacts']['dmg']['sha256']
            or installed['mount_detached'] is not True or installed['temporary_stage_removed'] is not True):
        raise RuntimeError('当前App与安装回执不一致')
    manifest = install_app.recorded_manifest(selected, root)
    install_app.verify_bundle(install_app.DESTINATION, manifest)
    install_app.signature(install_app.DESTINATION)
    skill = current['project_skill_installation']
    target = root / '.skills/researchhelper'
    if (skill['status'] not in ('installed', 'already_current') or skill['installation'] != str(target)
            or skill['archive_sha256'] != current['artifacts']['skill']['sha256']
            or digest(selected.with_name('skill-manifest.json')) != skill['manifest_sha256']):
        raise RuntimeError('当前项目Skill已变化')
    _, files = sync_demo.release_files(current, manifest['version'])
    targets = (root/'demo', sync_demo.DESTINATION)
    if (sync.get('schema') != 'researchhelper.demo-sync.v2' or sync['destinations'] != list(map(str, targets))
            or sync['untouched_files_unchanged'] is not True or sync['files_verified'] != 2 * len(files)):
        raise RuntimeError('缺少两份Demo的完整同步记录')
    for folder in targets:
        for name, expected in files.items():
            if not retention.is_local_release_record(folder/name, folder) or digest(folder/name) != expected:
                raise RuntimeError('当前Demo已变化，保留更新前的副本')
    _verified_skill(root, skill['manifest_sha256'], pending=pending)
    return current, installed, sync, files


def _release_metadata_root(folder, files):
    """Recognize a release directory only after checking all of its contents."""
    if set(files) == {'artifact.json'}:
        return (bool(re.fullmatch('[0-9a-f]{64}', folder.name))
                and folder.parents[1].name in ('app', 'skill')
                and folder.parents[2].name == 'versions'
                and bool(re.fullmatch(r'v\d+\.\d+\.\d+', folder.parent.name)))
    if folder.parent.parent != ROOT/'result':
        return False
    if folder.parent.name == 'skill-installation-recovery':
        match = re.fullmatch(r'ResearchHelper-project-skill-\d{8}-\d{6}-\d{6}-([0-9a-f]{12})', folder.name)
        return bool(match and 'SKILL.md' in files and files.get('manifest.json', '').startswith(match[1]))
    if (folder.parent.name == 'demo-sync-recovery' and 'ResearchHelper-recovery.json' in files
            and re.fullmatch(r'ResearchHelper-demo-sync-\d{8}-\d{6}-\d{6}', folder.name)):
        receipt = json.loads((folder/'ResearchHelper-recovery.json').read_text())
        return (receipt.get('schema') == 'researchhelper.demo-sync.v2'
                and receipt.get('status') == 'synced_offline_candidate'
                and receipt.get('recovery_directory') == str(folder))
    return False


def _check_backup(folder, files, *, bundle=False):
    """No unlisted paths, offloaded files, hard links or external framework links."""
    if not folder.is_dir() or folder.resolve() != folder or retention._is_cloud_placeholder(folder):
        raise RuntimeError('旧交付路径变化')
    actual, links, size = set(), {}, 0
    directories = {parent for name in files for parent in (folder/name).parents if parent.is_relative_to(folder)}
    for path in folder.rglob('*'):
        name = path.relative_to(folder).as_posix()
        info = path.lstat()
        if retention._is_cloud_placeholder(path):
            raise RuntimeError('云端占位文件保留')
        if (bundle and path.is_symlink() and not path.readlink().is_absolute()
                and path.resolve(strict=True).is_relative_to(folder)):
            links[name] = str(path.readlink())
            if path.is_dir():
                continue
        elif stat.S_ISDIR(info.st_mode) and path in directories:
            continue
        elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise RuntimeError('旧交付含清单外目录、链接或特殊文件')
        actual.add(name)
        size += info.st_size
    if actual != set(files) or any(retention.digest(folder/name) != expected for name, expected in files.items()):
        raise RuntimeError('旧交付存在清单外内容或文件变化')
    if sys.platform == 'darwin':
        attributes = subprocess.check_output(['/usr/bin/xattr', '-r', '-s', str(folder)], text=True, timeout=25)
        allowed = {'com.apple.FinderInfo', 'com.apple.fileprovider.fpfs#P', 'com.apple.provenance'}
        for line in attributes.splitlines():
            source, _, attr = line.rpartition(': ')
            if attr in allowed:
                continue
            path = Path(source)
            # macOS may mark a directory when it is moved into recovery.
            # Never clear the marker or accept it on a child or an App bundle.
            if (attr == 'com.apple.macl' and path == folder and not bundle
                    and _release_metadata_root(folder, files)):
                continue
            # A downloaded iCloud copy can retain its one-byte local pin after
            # the Skill is moved into recovery. Never unpin the live file.
            if (attr == 'com.apple.fileprovider.pinned#PX'
                    and folder.parent.name == 'skill-installation-recovery'
                    and path.is_relative_to(folder) and path.relative_to(folder).as_posix() in files
                    and not path.is_symlink() and path.is_file()
                    and subprocess.check_output(['/usr/bin/xattr', '-p', attr, source], timeout=5) in (b'1', b'1\n')):
                continue
            raise RuntimeError('旧交付存在未登记的文件属性，保留原件')
    return links, size


def _download_targets(root, selected, current, tracked, inventory):
    """Numbered downloads can arrive after an upgrade, even after its backup was removed."""
    folder = root / 'dist'
    expected = {Path(item['path']).name: item['sha256'] for item in current['artifacts'].values()}
    targets = []
    for item in inventory['copies']:
        path = folder / item['name']
        original = folder / item['original']
        owner = Path(item['authority'])
        if (original.name not in inventory['files'] or not retention.is_local_release_record(original, root)
                or retention.digest(original) != expected.get(original.name)
                or not retention.is_local_release_record(path, root) or path.stat().st_nlink != 1
                or path.relative_to(root).as_posix() in tracked
                or owner.parent.parent != selected.parent.parent or owner.parent.name > selected.parent.name
                or not re.fullmatch(r'\d{8}-\d{6}-\d{6}', owner.parent.name)
                or not retention._accepted_current_candidate(root, owner)):
            raise RuntimeError('编号副本与已验收版本不匹配，保留原件')
        if sys.platform == 'darwin':
            attrs = subprocess.check_output(['/usr/bin/xattr', str(path)], text=True, timeout=10)
            if set(attrs.splitlines()) - {'com.apple.provenance', 'com.apple.fileprovider.fpfs#P'}:
                raise RuntimeError('编号副本存在额外属性，保留原件')
        targets.append(dict(path=str(path), category='numbered_download', bytes=item['bytes'], record=item))
    return targets


def _demo_targets(root, selected, sync, files):
    from functools import lru_cache
    from maintenance.retire_numbered_demo_copies import verified_copies

    @lru_cache(None)
    def accepted(candidate):
        return (candidate.parent.parent == selected.parent.parent
                and candidate.parent.name <= selected.parent.name
                and retention._accepted_current_candidate(root, candidate))

    roots = tuple(Path(folder) for folder in sync['destinations'])
    return verified_copies(root, roots, files, accepted)


def _upgrade_targets(root, selected, install_path, sync_path):
    """Inspect just this upgrade. A build can have skipped App installations."""
    from app.macos import install_app
    targets = []
    current, installed, sync, files = _verified_delivery(root, selected, install_path, sync_path, pending=targets)
    predecessor, previous = retention.previous_macos_release(
        root, selected, current['previous_macos_candidate'], current['previous_artifacts'])
    result = root/'result'
    tracked = retention._tracked_paths(root)

    def add(folder, hashes, category):
        prefix = folder.relative_to(root).as_posix() + '/'
        if any(name.startswith(prefix) for name in tracked):
            raise RuntimeError('旧交付含受版本控制的文件')
        links, size = _check_backup(folder, hashes, bundle=category == 'app')
        targets.append(dict(path=str(folder), category=category, files=hashes, links=links, bytes=size))

    if installed.get('recovery'):
        app = Path(installed['recovery'])
        if (app.parent.parent != result/'maintenance/app-recovery' or app.name != 'ResearchHelper.app'
                or not re.fullmatch(r'ResearchHelper-installed-app-[a-z0-9_]{8}', app.parent.name)
                or app.resolve() != app):
            raise RuntimeError('旧App不在本次安装的受控回退目录')
        if app.exists():
            prior = Path(installed['previous_candidate'])
            if (prior == selected or prior.parent.parent != result/'build-candidates'
                    or not all(retention.is_local_release_record(prior.with_name(name), root) for name in
                               ('candidate.json', 'release-manifest.json', 'app-manifest.json'))):
                raise RuntimeError('旧App缺少对应安装清单')
            manifest = install_app.recorded_manifest(prior, root)
            add(app, manifest['files'], 'app')
            install_app.verify_bundle(app, manifest)
            subprocess.run(['/usr/bin/codesign', '--verify', '--deep', str(app)],
                           check=True, capture_output=True, timeout=30)

    recovery = current['project_skill_installation'].get('recovery')
    if recovery:
        folder = Path(recovery)
        binding = previous['component_manifests']['skill']
        expected = binding['sha256']
        if (folder.parent != result/'skill-installation-recovery' or folder.resolve() != folder
                or not re.fullmatch(r'ResearchHelper-project-skill-\d{8}-\d{6}-\d{6}-'+expected[:12], folder.name)):
            raise RuntimeError('旧Skill路径与上版清单不符')
        if folder.exists():
            manifest = predecessor.with_name('skill-manifest.json')
            if (binding['path'] != str(manifest) or not retention.is_local_release_record(manifest, root)
                    or digest(manifest) != expected):
                raise RuntimeError('旧Skill清单已变化')
            from skill.install_project_skill import manifest_record
            hashes = manifest_record(manifest.read_bytes(), legacy=True)['files']
            add(folder, {**hashes, 'manifest.json':expected}, 'skill')

    if sync.get('recovery_directory'):
        folder = result/'demo-sync-recovery'/('ResearchHelper-demo-sync-' + sync_path.parent.name)
        if str(folder) != sync['recovery_directory'] or folder.resolve() != folder:
            raise RuntimeError('旧Demo不在本次同步的受控回退目录')
        if folder.exists():
            old = _demo_before_images(sync, previous, files)
            old.update(_generated_demo_backups(root, selected, sync, folder, files))
            add(folder, {**old, 'ResearchHelper-recovery.json':digest(sync_path)}, 'demo')
    for artifact in previous['artifacts'].values():
        archive = Path(artifact['path'])
        folder = archive.parent
        owner = dict(filename=archive.name, sha256=artifact['sha256'], version=previous['version'])
        if retention.is_local_release_record(folder/'artifact.json', root) and metadata_only(folder, owner):
            add(folder, {'artifact.json':digest(folder/'artifact.json')}, 'archive_metadata')
    targets.extend(_demo_targets(root, selected, sync, files))
    inventory = delivery.download_inventory(root, root/'dist')
    return targets + _download_targets(root, selected, current, tracked, inventory)


def finish_local_upgrade(candidate, installation, synchronization, *, apply=False):
    """Close one accepted local deployment. Never run on build alone or during rollback."""
    if sys.platform != 'darwin' or type(apply) is not bool:
        raise RuntimeError('仅限本机macOS已验收版本')
    root = ROOT
    selected, install_path, sync_path = map(Path, (candidate, installation, synchronization))
    with build_lock(root):
        targets = _upgrade_targets(root, selected, install_path, sync_path)
        retention._require_inactive({'targets': targets})
        if targets:
            opened = subprocess.check_output(['/usr/sbin/lsof', '-nP', '-Fn'], timeout=25).splitlines()
            for item in targets:
                label = b'n' + str(item['path']).encode()
                if any(entry == label or entry.startswith(label+b'/') for entry in opened):
                    raise RuntimeError('旧交付仍被使用，保留本轮回退目录')
        repairs = [t for t in targets if t['category'] == 'restore_skill']
        targets = [t for t in targets if t['category'] != 'restore_skill']
        plan = dict(candidate=str(selected), installation=str(install_path), synchronization=str(sync_path),
                    targets=[{k:t[k] for k in ('category','path','bytes')} for t in targets],
                    restorations=repairs, restored=[], deleted=[],
                    status='verified' if targets or repairs else 'nothing_to_retire')
        if not apply or not (targets or repairs):
            return plan
        output = root/'result/maintenance/upgrade-closeout'/datetime.now().strftime('%Y%m%d-%H%M%S-%f')/'receipt.json'
        output.parent.mkdir(parents=True, exist_ok=False)
        plan.update(status='retiring', receipt=str(output))
        write_record(output, plan)
        try:
            for repair in repairs:
                _restore_skill(root, repair)
                plan['restored'].append(repair['destination'])
                write_record(output, plan)
                _verified_delivery(root, selected, install_path, sync_path)
            demos = [t for t in targets if t['category'] == 'numbered_demo']
            if demos:
                from maintenance.retire_numbered_demo_copies import check_copy
                _, _, sync, files = _verified_delivery(root, selected, install_path, sync_path)
                if demos != _demo_targets(root, selected, sync, files):
                    raise RuntimeError('Demo编号副本在核对期间变化，保留原件')
                plan['demo_copies'] = [d['record'] for d in demos]
                write_record(output, plan)
                for entry in demos:
                    path = Path(entry['path'])
                    check_copy(path, entry['record'])
                    path.unlink()
                    plan['deleted'].append(str(path))
                write_record(output, plan)
            copies = [t['record'] for t in targets if t['category'] == 'numbered_download']
            if copies:
                current, *_ = _verified_delivery(root, selected, install_path, sync_path)
                inventory = delivery.download_inventory(root, root/'dist')
                checked = _download_targets(root, selected, current, retention._tracked_paths(root), inventory)
                if copies != inventory['copies']:
                    raise RuntimeError('编号副本在清理前发生变化，停止清理')
                # Reuse the receipt writer and unlink only the exact identities in the plan.
                removed = delivery._delete_download_copies(inventory, root, root/'dist')
                plan['download_receipt'] = removed['receipt']
                plan['deleted'].extend(item['path'] for item in checked)
                write_record(output, plan)
            for target in targets:
                if target['category'] in ('numbered_download', 'numbered_demo'):
                    continue
                folder = Path(target['path'])
                links, size = _check_backup(folder, target['files'], bundle=target['category']=='app')
                if links != target['links'] or size != target['bytes']:
                    raise RuntimeError('清理前交付物发生变化')
                retention._delete_known_tree(folder, target['files'], links=links)
                plan['deleted'].append(str(folder))
                write_record(output, plan)
                if target['category']=='app' and not any(folder.parent.iterdir()):
                    folder.parent.rmdir()
            _verified_delivery(root, selected, install_path, sync_path)
            if delivery.download_inventory(root, root/'dist')['copies']:
                raise RuntimeError('交付目录出现新副本，保留待核验')
            plan['status'] = 'retired_permanently' if targets else 'restored'
        except BaseException:
            plan['status'] = 'partial_retirement_requires_review'
            raise
        finally:
            write_record(output, plan)
        return plan


def inventory(candidate, root=ROOT):
    root, candidate = Path(root).resolve(), Path(candidate).resolve()
    if root != ROOT and not root.is_relative_to(ROOT/'result/acceptance'):
        raise RuntimeError('只清理ResearchHelper或其独立验收目录')
    current = verify_current_build(candidate, root)
    protected = {str(Path(item['path']).parent) for item in current['artifacts'].values()}
    owners, targets, skipped = archive_owners(root), [], []
    for kind in ('app', 'skill'):
        for folder in (root/'versions'/kind).glob('*/*'):
            if str(folder) in protected or not folder.is_dir():
                continue
            owner = owners.get(str(folder))
            if owner and metadata_only(folder, owner):
                stamp = folder.stat()
                targets.append(dict(source=str(folder), metadata_sha256=digest(folder/'artifact.json'),
                    inode=stamp.st_ino, modified_ns=stamp.st_mtime_ns, authority=owner['receipt']))
            else:
                skipped.append(str(folder))
    return dict(root=str(root), candidate=str(candidate), targets=sorted(targets, key=lambda row:row['source']),
                skipped=sorted(skipped))


def retire(candidate, root=ROOT, recovery=None):
    root = Path(root).resolve()
    if root != ROOT and not root.is_relative_to(ROOT/'result/acceptance'):
        raise RuntimeError('只清理ResearchHelper或其独立验收目录')
    with build_lock(root):
        plan = inventory(candidate, root)
        if not plan['targets']:
            return dict(status='nothing_to_retire', skipped=plan['skipped'])
        trash = Path.home()/'.Trash' if recovery is None else Path(recovery)
        if trash.is_symlink() or not trash.is_dir() or trash.stat().st_dev != root.stat().st_dev:
            raise RuntimeError('可恢复废纸篓不可用，未清理旧发布目录')
        output = root/'result/maintenance/release-metadata'/datetime.now().strftime('%Y%m%d-%H%M%S-%f')/'receipt.json'
        output.parent.mkdir(parents=True, exist_ok=False)
        recovery = Path(tempfile.mkdtemp(prefix='ResearchHelper-release-metadata-', dir=trash))
        record = dict(plan, status='moving', permanent_deletion=False, recovery=str(recovery), moves=[])
        write_record(output, record)
        try:
            for item in plan['targets']:
                source = Path(item['source'])
                stamp = source.stat()
                if (source.is_symlink() or source.resolve() != source
                        or stamp.st_ino != item['inode'] or stamp.st_mtime_ns != item['modified_ns']
                        or {entry.name for entry in source.iterdir()} != {'artifact.json'}
                        or digest(source/'artifact.json') != item['metadata_sha256']):
                    raise RuntimeError('旧发布目录发生变化，停止清理')
                target = recovery/source.relative_to(root)
                target.parent.mkdir(parents=True, exist_ok=True)
                source.rename(target)
                if digest(target/'artifact.json') != item['metadata_sha256']:
                    raise RuntimeError('退役描述文件哈希不一致')
                record['moves'].append(dict(source=str(source), destination=str(target)))
                write_record(output, record)
            verify_current_build(candidate, root)
            record['status'] = 'retired_recoverably'
        except BaseException:
            record['status'] = 'partial_retirement_requires_review'
            raise
        finally:
            write_record(output, record)
        return dict(status=record['status'], moved=len(record['moves']), skipped=plan['skipped'], receipt=str(output))
