"""Single-copy handoff, with no compiler, account, or provider access."""
from contextlib import redirect_stdout
import hashlib
from io import StringIO
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from tests import ROOT
from tests import test_current_delivery_offline as fixtures
import accept_current
import build_current as delivery
import release_retention as retention
from source_snapshot import digest
from skill.install_project_skill import install_project_skill


class SingleDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True)
        (self.root/'packaging').mkdir()
        shutil.copy(ROOT/'packaging/release-retention.json', self.root/'packaging')
        (self.root/'packaging/package-source-map.json').write_text('{"files":["VERSION"]}')
        (self.root/'VERSION').write_text('0.10.0')
        (self.root/'demo').mkdir()
        (self.root/'demo/index.html').write_text('offline')
        (self.root/'data').mkdir()
        (self.root/'data/task').write_text('untouched')
        self.dist = self.root/'dist'
        self.runs = 0
        self.observed = []
        self.rotate_skill = False
        for context in (
            patch.object(delivery, 'verify_release_binding'),
            patch.object(delivery, 'update_project_skill', return_value={'status': 'already_current'}),
            patch.object(accept_current, 'accept_current', side_effect=self.accept),
            patch.object(retention, '_bounded_retirement',
                         side_effect=lambda root, record, **kw: retention._retire_now(root, record)),
            patch.object(retention.sys, 'platform', 'darwin'),
            patch.object(retention, '_require_inactive'),
            redirect_stdout(StringIO()),
        ):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)

    def make_source_map(self):
        return {'VERSION': digest(self.root/'VERSION')}

    def builder(self, **kw):
        self.runs += 1
        built = fixtures.CurrentDeliveryTests.builder(self, **kw)
        before = Path(built['log']).parent
        output = before.rename(before.with_name(f'run-{self.runs}'))
        built['log'] = str(output/'build.log')
        path = Path(built['payload'])/'release-manifest.json'
        release = json.loads(path.read_bytes())
        release['version'] = '0.10.0'
        image = release['artifacts']['dmg']
        Path(image['path']).write_text(f'installer-{self.runs}')
        image.update(sha256=digest(image['path']), bytes=Path(image['path']).stat().st_size)
        if self.rotate_skill:
            files = {'SKILL.md': b'ResearchHelper', 'core/session.py': f'VERSION={self.runs}'.encode()}
            data = dict(version=release['version'], project_level=True, offline_default=True,
                        starts_second_model=False, runtime={'protocol_id':'researchhelper.module-request'},
                        files={k: hashlib.sha256(v).hexdigest() for k, v in files.items()})
            component = release['component_manifests']['skill']
            meta = Path(component['path'])
            meta.write_text(json.dumps(data))
            component['sha256'] = digest(meta)
            skill = release['artifacts']['skill']
            archive = Path(skill['path'])
            with zipfile.ZipFile(archive, 'w') as bundle:
                for name, value in files.items():
                    bundle.writestr('researchhelper/' + name, value)
                bundle.write(meta, 'researchhelper/manifest.json')
            skill.update(sha256=digest(archive), bytes=archive.stat().st_size)
        path.write_text(json.dumps(release))
        return built

    def accept(self, record, root):
        old = sorted(p.read_bytes() for p in self.dist.glob('*'))
        candidate = delivery.verify_current_build(record, root, check_downloads=False)
        self.observed.append((old, Path(candidate['artifacts']['dmg']['path']).read_bytes()))
        out = root/'result/acceptance'/f'run-{self.runs}'/'receipt.json'
        out.parent.mkdir(parents=True)
        proof = dict(status='scoped_passed', receipt=str(out), candidate=str(record),
                     production_store_touched=False, model_calls=0, real_data_requests=0,
                     manifest_sha256=candidate['manifest_sha256'], service_stopped=True,
                     mount_detached=True, temporary_research_removed=True, dataset_parity=True)
        delivery.write_record(out, proof)
        return proof

    def run_build(self):
        result = delivery.build_and_accept(self.root, builder=self.builder)
        self.assertEqual(delivery.verify_current_build(Path(result['payload'])/'candidate.json', self.root), result)
        return result

    def test_success_keeps_one_pair_even_when_skill_is_unchanged(self):
        first = self.run_build()
        second = self.run_build()
        self.assertEqual(self.observed, [([], b'installer-1'), ([b'installer-1', b'new skill'], b'installer-2')])
        self.assertEqual(second['release_retirement']['status'], 'retired_permanently')
        self.assertEqual(set(self.root.rglob('*.dmg')), {Path(second['downloads']['dmg'])})
        self.assertEqual(set(self.root.rglob('ResearchHelper-Skill*.zip')), {Path(second['downloads']['skill'])})
        self.assertFalse(list(self.root.rglob('artifact.json')))
        self.assertFalse(Path(first['directory_artifacts']['demo']['path']).exists())
        self.assertFalse((Path(second['payload'])/'demo').exists())
        self.assertEqual((self.root/'demo/index.html').read_text(), 'offline')
        self.assertEqual((self.root/'data/task').read_text(), 'untouched')

    def test_missing_downloads_rebuild_and_retire_only_existing_copies(self):
        for names in (('dmg',), ('skill',), ('skill', 'dmg')):
            with self.subTest(names=names):
                current = self.run_build()
                for name in names:
                    Path(current['downloads'][name]).unlink()
                rebuilt = self.run_build()
                self.assertEqual(rebuilt['release_retirement']['status'], 'retired_permanently')
                self.assertEqual(len(list(self.root.rglob('demo-delta.zip'))), 1)
                self.assertFalse(list((self.root/'versions').rglob('artifact.json')))

    def test_failed_preflight_keeps_last_good_installer_and_marker(self):
        first = self.run_build()
        marker = delivery.macos_candidate_marker(self.root).read_bytes()
        with patch.object(accept_current, 'accept_current', side_effect=RuntimeError('failed QA')):
            with self.assertRaisesRegex(RuntimeError, 'failed QA'):
                self.run_build()
        self.assertEqual(delivery.macos_candidate_marker(self.root).read_bytes(), marker)
        self.assertEqual(Path(first['downloads']['dmg']).read_text(), 'installer-1')
        self.assertEqual(len(list(self.root.rglob('demo-delta.zip'))), 1)

    def test_manually_edited_download_is_never_overwritten(self):
        first = self.run_build()
        file = Path(first['downloads']['skill'])
        file.write_bytes(b'local edit')
        with self.assertRaisesRegex(RuntimeError, '现有安装包'):
            self.run_build()
        self.assertEqual(file.read_bytes(), b'local edit')
        self.assertEqual(self.runs, 1)

    def test_invalid_marker_does_not_authorize_replacing_an_installer(self):
        first = self.run_build()
        delivery.macos_candidate_marker(self.root).write_text('{}')
        with self.assertRaisesRegex(RuntimeError, '无法确认归属'):
            self.run_build()
        self.assertEqual(self.runs, 1)
        self.assertEqual(Path(first['downloads']['dmg']).read_text(), 'installer-1')

    def install_fixture(self, record, root):
        skill = json.loads(record.read_bytes())['artifacts']['skill']
        return install_project_skill(Path(skill['path']), project_root=root, expected_sha256=skill['sha256'])

    def test_rotated_skill_removes_only_its_verified_rollback(self):
        self.rotate_skill = True
        with patch.object(delivery, 'update_project_skill', side_effect=self.install_fixture):
            self.run_build()
            result = self.run_build()
        install = result['project_skill_installation']
        self.assertFalse(Path(install['recovery']).exists())
        self.assertEqual((Path(install['installation']) / 'core/session.py').read_text(), 'VERSION=2')
        self.assertEqual(result['release_retirement']['skipped'], [])

    def test_modified_skill_rollback_stays_in_place(self):
        self.rotate_skill = True
        def install(record, root):
            info = self.install_fixture(record, root)
            if info['recovery']:
                (Path(info['recovery']) / 'notes.md').write_text('local note')
            return info
        with patch.object(delivery, 'update_project_skill', side_effect=install):
            self.run_build()
            result = self.run_build()
        folder = Path(result['project_skill_installation']['recovery'])
        self.assertEqual((folder / 'notes.md').read_text(), 'local note')
        self.assertEqual((folder / 'core/session.py').read_text(), 'VERSION=1')
        self.assertEqual(result['release_retirement']['skipped'][0]['path'], str(folder))

    def test_modified_delta_blocks_verification(self):
        result = self.run_build()
        Path(result['directory_artifacts']['demo']['path']).write_bytes(b'changed')
        with self.assertRaisesRegex(RuntimeError, '差异包'):
            delivery.verify_current_build(Path(result['payload'])/'candidate.json', self.root)
