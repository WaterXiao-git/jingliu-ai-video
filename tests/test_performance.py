"""Regression tests for local phase-one performance changes (no real H3)."""
import asyncio
import copy
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'studio'))
import engine
import performance
import studio
from media_cache import NormalizedClipCache
from autopilot import contracts as c
from autopilot.service import Production
from test_autopilot import BRIEF, storyboard


class EngineLifetime(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.studio = studio.Studio(Path(self.tmp.name))
        self.studio.comfy = Mock()
        self.studio.comfy.alive.return_value = True
        self.studio.comfy.release = AsyncMock()

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def queue(self):
        await asyncio.sleep(.02)
        self.studio.jobs['next'] = {'state': 'queued'}
        self.studio.wake.set()

    async def test_next_dependent_job_keeps_engine_alive(self):
        with patch('performance.idle_seconds', return_value=.5), patch('performance.severe_ram_pressure', return_value=False):
            await asyncio.wait_for(asyncio.gather(self.studio.wait_for_job(), self.queue()), 1)
        self.studio.comfy.release.assert_not_awaited()

    async def test_idle_expiration_releases_engine(self):
        with patch('performance.idle_seconds', return_value=.02), patch('performance.severe_ram_pressure', return_value=False):
            released = asyncio.Event()
            self.studio.comfy.release.side_effect = released.set
            task = asyncio.create_task(self.studio.wait_for_job())
            try:
                # Windows timer scheduling can exceed a fixed 60 ms delay.
                # Observe completion of the release, with a bounded timeout.
                await asyncio.wait_for(released.wait(), 2)
                self.studio.comfy.release.assert_awaited_once()
                self.assertFalse(task.done())
                self.studio.wake.set()
                await asyncio.wait_for(task, 1)
            finally:
                task.cancel()

    async def test_memory_pressure_skips_grace_and_does_not_block_next_job(self):
        with patch('performance.idle_seconds', return_value=90), patch('performance.severe_ram_pressure', return_value=True):
            await asyncio.wait_for(asyncio.gather(self.studio.wait_for_job(), self.queue()), 1)
        self.studio.comfy.release.assert_awaited_once()

    async def test_release_does_not_kill_running_comfy_prompt(self):
        comfy = engine.ComfyEngine(None, Path(self.tmp.name))
        comfy.process = Mock(); comfy.process.poll.return_value = None
        with patch('engine.service_info', new=AsyncMock(return_value={'queue_running':[['running']], 'queue_pending':[]})):
            await comfy.release()
        comfy.process.terminate.assert_not_called()

    def test_observed_spans_have_no_invented_final_node(self):
        data = {}
        clock = iter([0, 3, 7, 9]).__next__
        telemetry = performance.NodeTelemetry(data, clock=clock)
        telemetry.on_event('execution_cached', {'nodes': ['1', '2', '1']})
        telemetry.on_event('executing', {'node':'13'})
        telemetry.on_event('progress', {'value':2,'max':20})
        telemetry.on_event('executing', {'node':'14'})
        telemetry.on_event('executing', {'node':'21'})
        self.assertEqual(data['node_observed_seconds'], {'13':3, '14':4})
        self.assertEqual(data['sampler_progress'], {'value':2,'max':20})
        telemetry.on_event('execution_success', {})
        self.assertEqual(data['node_observed_seconds'], {'13':3,'14':4,'21':2})
        self.assertEqual(data['nodes_cached'], ['1','2'])


class DerivedCache(unittest.TestCase):
    def test_content_version_scope_and_corruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root/'a'; project.mkdir()
            other = root/'b'; other.mkdir()
            source, artifact, restored = project/'input', project/'part', project/'restored'
            source.write_bytes(b'first'); artifact.write_bytes(b'encoded')
            cache = NormalizedClipCache(project)
            opts = dict(ffmpeg_version='v1',width=720,height=1280,frames=24,fps=24,still=False)
            key = cache.key(source, **opts)
            self.assertFalse(cache.restore(key, restored))
            self.assertTrue(cache.store(key, artifact))
            self.assertTrue(cache.restore(key, restored))
            self.assertEqual(restored.read_bytes(), b'encoded')
            self.assertFalse(NormalizedClipCache(other).restore(key, other/'restored'))
            self.assertNotEqual(key, cache.key(source, **dict(opts,width=1080)))
            self.assertNotEqual(key, cache.key(source, **dict(opts,ffmpeg_version='v2')))
            source.write_bytes(b'changed')
            self.assertNotEqual(key, cache.key(source, **opts))
            cache._file(key).write_bytes(b'tampered')
            self.assertFalse(cache.restore(key, restored))
            self.assertTrue(cache.store(key, artifact))
            cache._file(key).with_suffix('.sha256').write_bytes(b'\xff')
            self.assertFalse(cache.restore(key, restored))

    def test_derived_cache_size_limit_only_evicts_derived_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); artifact = root/'part'; artifact.write_bytes(b'a'*10)
            cache = NormalizedClipCache(root, limit=15)
            self.assertTrue(cache.store('a'*64, artifact))
            self.assertTrue(cache.store('b'*64, artifact))
            self.assertFalse(cache._file('a'*64).exists())
            self.assertTrue(cache._file('b'*64).exists())
            self.assertTrue(artifact.exists())


class ReworkScopes(unittest.IsolatedAsyncioTestCase):
    async def plan_rework(self, mode, scope, extra_feedback=None, match=True, speaking_role="旁白", lips=False):
        with tempfile.TemporaryDirectory() as tmp:
            plan = storyboard()
            if match:
                plan['shots'][1]['transition'] = 'match'
            for shot in plan['shots']:
                shot['dialogue'] = speaking_role+'：你好信号'
            run = dict(plan=plan, feedback=[dict(owner='sound', shot_ids=['S1'], message='台词修改', **({'repair_scope':scope} if scope else {}))],
                       options=dict(audio=mode,shot_count=2,seconds=4),assets=[],brief=copy.deepcopy(BRIEF),
                       project_id='a'*32,id='b'*32,revision=0)
            if extra_feedback:
                run['feedback'].append(extra_feedback)
            if lips:
                run['brief']['requirements'][0]['text']='口型须与旁白精确同步'
            prod = Production.__new__(Production)
            prod.store = Mock(); prod.store.folder.return_value = Path(tmp)
            async def specialist(run, agents, role, current, feedback):
                new = copy.deepcopy(current)
                if role == 'sound':
                    new['shots'][0]['dialogue'] = speaking_role+'：新的信号'
                return {'plan':new}
            prod.specialist = specialist
            await prod.rework(run, None)
            return run

    async def test_explicit_tts_fix_leaves_match_cut_unchanged(self):
        run = await self.plan_rework('tts', 'audio_only')
        self.assertEqual(run['dirty_shots'], [])
        self.assertEqual(run['audio_only_shots'], ['S1'])
        self.assertEqual(run['plan']['shots'][0]['dialogue'], '旁白：新的信号')

    async def test_named_character_and_lip_sync_require_visual_rework(self):
        for args in ({'speaking_role':'机器人'}, {'lips':True}):
            run=await self.plan_rework('tts','audio_only',**args)
            self.assertEqual(run['dirty_shots'],['S1','S2'])
            self.assertEqual(run['audio_only_shots'],[])

    async def test_native_audio_legacy_and_mixed_feedback_keep_visual_safety(self):
        for mode, scope, feedback in [
            ('source','audio_only',None), ('tts',None,None),
            ('tts','audio_only',dict(owner='camera',shot_ids=['S1'],message='视觉问题')),
        ]:
            with self.subTest(mode=mode,scope=scope,feedback=feedback):
                run=await self.plan_rework(mode,scope,feedback)
                self.assertEqual(run['dirty_shots'],['S1','S2'])
                self.assertEqual(run['audio_only_shots'],[])


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg needed')
class ActualExport(unittest.IsolatedAsyncioTestCase):
    async def test_real_ffmpeg_export_reuses_only_unchanged_parts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); (root/'renders').mkdir(); (root/'assets').mkdir()
            from PIL import Image
            image_a = root/'assets/a.png'; image_b = root/'assets/b.png'
            Image.new('RGB',(144,256),'red').save(image_a)
            Image.new('RGB',(144,256),'blue').save(image_b)
            project = dict(aspect='9:16', assets=[], shots=[
                dict(id='a',seconds=1,clip='',first='assets/a.png',title='第一镜',dialogue=''),
                dict(id='b',seconds=1,clip='',first='assets/b.png',title='第二镜',dialogue='')])
            async def run(id, size='720'):
                job = dict(id=id, options=dict(size=size,audio='silent',voice='local-zh-female',subtitles=False))
                rel = await engine.encode(root,project,job,lambda *args:None)
                info = await engine.probe(root/rel)
                self.assertAlmostEqual(float(info['format']['duration']), 2, delta=.15)
                return job, root/rel
            a, first = await run('a'*32)
            b, second = await run('b'*32)
            self.assertEqual(a['performance']['clip_cache_hits'],0)
            self.assertEqual(b['performance']['clip_cache_hits'],2)
            # Actual full decode and frame content of two versions match.
            command=['ffmpeg','-v','error','-i']
            first_frames=await engine.command(*command,first,'-map','0:v','-f','framemd5','-')
            second_frames=await engine.command(*command,second,'-map','0:v','-f','framemd5','-')
            self.assertEqual(first_frames,second_frames)
            Image.new('RGB',(144,256),'green').save(image_a)
            c3, changed=await run('c'*32)
            self.assertEqual(c3['performance']['clip_cache_hits'],1)
            self.assertNotEqual(first_frames,await engine.command(*command,changed,'-map','0:v','-f','framemd5','-'))
            d, _ = await run('d'*32,'1080')
            self.assertEqual(d['performance']['clip_cache_hits'],0)
