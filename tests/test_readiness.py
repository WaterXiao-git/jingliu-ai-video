"""Deployment routing regressions without models, downloads or paid APIs."""
import json
import os
from contextlib import nullcontext
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

DEPLOY = Path(__file__).resolve().parents[1] / 'deploy'
sys.path.insert(0, str(DEPLOY))
import readiness
import verify


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.runtime = self.root / 'runtime'
        self.runtime.mkdir()
        (self.root / 'deploy').mkdir()
        (self.root / 'deploy/deploy-spec.yaml').write_text('{}')
        (self.root / 'workflow.json').write_text('{}')
        comfy = self.root / 'ComfyUI'
        (comfy / 'models').mkdir(parents=True)
        (comfy / 'main.py').write_text('# comfy')
        (comfy / 'models/video.bin').write_bytes(b'weights')
        self.python = self.runtime / 'python.exe'
        self.python.write_bytes(b'python')
        self.config = {'comfy': str(comfy), 'python': str(self.python), 'region': 'CN',
                       'ports': {'studio': 7861, 'comfy': 8193}}
        self.save_config()
        self.evidence = self.runtime / 'acceptance/test'
        self.evidence.mkdir(parents=True)
        self.spec = {'workflow': 'workflow.json', 'models': [{'target': 'video.bin', 'bytes': 7}]}
        self.addCleanup(patch.stopall)
        patch.object(readiness, 'ROOT', self.root).start()
        patch.object(readiness, 'SPEC', self.spec).start()

    def save_config(self):
        (self.runtime / 'runtime.json').write_text(json.dumps(self.config), encoding='utf-8')

    def record(self, video=True):
        for name in ('h3-clip.mp4', 'export.mp4', 'export.srt', 'media.json'):
            (self.evidence / name).write_bytes(b'local-test-artifact')
        (self.evidence / 'verification.json').write_text(json.dumps({
            'video_generated': video, 'video_job_id': 'local-video' if video else None,
            'export_job_id': 'local-export'}))
        readiness.record_verification(self.runtime, self.config, self.evidence)

    def test_missing_target_is_not_installed_and_is_not_created(self):
        target = self.root / 'absent'
        report = readiness.inspect_local(target)
        self.assertEqual(report['state'], 'not_installed')
        self.assertFalse(report['cloud_video_fallback'])
        self.assertFalse(target.exists())

    def test_runtime_config_alone_does_not_prove_deployment(self):
        self.python.unlink()
        report = readiness.inspect_local(self.runtime)
        self.assertEqual(report['state'], 'incomplete')
        self.assertFalse(report['ready'])

    def test_old_or_still_frame_verification_is_not_a_video_pass(self):
        self.record(video=False)
        report = readiness.inspect_local(self.runtime)
        self.assertEqual(report['state'], 'needs_verification')
        self.assertFalse((self.evidence / 'local-receipt.json').exists())

    def test_matching_real_video_record_is_reusable(self):
        self.record()
        report = readiness.inspect_local(self.runtime)
        self.assertTrue(report['ready'])
        self.assertEqual(report['next_action'], 'start')
        self.assertEqual(report['studio_url'], 'http://127.0.0.1:7861')

    def test_config_or_weight_change_invalidates_previous_pass(self):
        self.record()
        self.config['ports']['studio'] = 7862
        self.save_config()
        self.assertFalse(readiness.inspect_local(self.runtime)['ready'])
        self.record()
        model = Path(self.config['comfy']) / 'models/video.bin'
        model.write_bytes(b'changed-weights')
        self.assertEqual(readiness.inspect_local(self.runtime)['state'], 'incomplete')

    def test_same_size_weight_change_requires_new_verification(self):
        self.record()
        model = Path(self.config['comfy']) / 'models/video.bin'
        before = model.stat()
        model.write_bytes(b'changed')
        os.utime(model, ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000))
        self.assertEqual(readiness.inspect_local(self.runtime)['state'], 'needs_verification')

    def test_failed_video_verification_never_records_success(self):
        self.config['ollama_binary'] = None
        with (patch.object(verify, 'valid_region', return_value=True),
              patch.object(verify, 'ffmpeg_dir', return_value=str(self.root)),
              patch.object(verify, 'assert_packages'),
              patch.object(verify, 'start_ollama', return_value=nullcontext()),
              patch.object(verify, 'start'), patch.object(verify, 'stop_owned'),
              patch.object(verify, 'wait_for', return_value={'workflow': True, 'h3_confirmed': True}),
              patch.object(verify, 'verify_project', side_effect=RuntimeError('local inference failed')),
              patch.object(readiness, 'record_verification') as record):
            with self.assertRaisesRegex(RuntimeError, 'local inference failed'):
                verify.verify(self.runtime, self.config, True)
            record.assert_not_called()

    def test_modified_movie_and_malformed_receipt_do_not_pass(self):
        self.record()
        (self.evidence / 'export.mp4').write_bytes(b'other-video')
        self.assertFalse(readiness.inspect_local(self.runtime)['ready'])
        for value in (None, {'artifacts': None}, {'artifacts': []}):
            (self.evidence / 'local-receipt.json').write_text(json.dumps(value))
            self.assertFalse(readiness.inspect_local(self.runtime)['ready'])

    def test_broken_config_returns_actionable_state(self):
        self.config['ports'] = None
        self.save_config()
        self.assertEqual(readiness.inspect_local(self.runtime)['state'], 'incomplete')

    def test_cli_returns_two_and_json_for_uninstalled_target(self):
        target = self.root / 'not-installed'
        result = subprocess.run([sys.executable, '-B', str(DEPLOY / 'installer.py'),
                                 'readiness', '--target', str(target), '--json'],
                                capture_output=True, encoding='utf-8', timeout=20)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(json.loads(result.stdout)['state'], 'not_installed')
        self.assertFalse(target.exists())


if __name__ == '__main__':
    unittest.main()
