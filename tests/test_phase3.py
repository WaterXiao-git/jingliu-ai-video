"""Phase 3 routing, audio-branch pruning and evidence identity."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'studio'))
import engine
from autopilot import media, contracts
from autopilot.store import Store

class Graph(unittest.TestCase):
    def graph(self):
        workflow=json.loads((ROOT/'workflows/MiniMax_H3_FL2VA_audio.json').read_text(encoding='utf-8'))
        links={l[0]:[str(l[1]),l[2]] for l in workflow['links']}
        return {str(n['id']):dict(class_type=n['type'],inputs={
            x['name']:links[x['link']] for x in n.get('inputs',[]) if x.get('link') is not None
        }) for n in workflow['nodes']}

    def test_terminal_audio_pruning_leaves_sampler_video_and_output_links(self):
        graph=self.graph()
        before=copy.deepcopy(graph)
        self.assertTrue(engine.omit_h3_audio_decode(graph))
        self.assertEqual(set(before)-set(graph),{'20','21'})
        del before['20'],before['21']
        del before['15']['inputs']['audio']
        self.assertEqual(graph,before)
        self.assertFalse(engine.omit_h3_audio_decode(graph))

    def test_custom_shared_branch_never_pruned(self):
        graph=self.graph()
        graph['99']={'class_type':'Custom','inputs':{'audio':['21',0]}}
        before=copy.deepcopy(graph)
        self.assertFalse(engine.omit_h3_audio_decode(graph))
        self.assertEqual(graph,before)


class Routing(unittest.TestCase):
    def test_static_is_opt_in_and_conservative(self):
        from test_autopilot import BRIEF, storyboard
        r=dict(options=dict(shot_count=2,seconds=4,audio='tts'),assets=[],brief=copy.deepcopy(BRIEF))
        p=storyboard()
        for s in p['shots']: s['render_mode']='still'
        self.assertNotIn('render_mode',contracts.plan(p,r)['shots'][0])
        r['options']['hybrid_render']=True
        self.assertEqual(contracts.plan(p,r)['shots'][0]['render_mode'],'still')
        p['shots'][1]['transition']='match'
        p['shots'][0]['dialogue']='角色：你好'
        self.assertEqual([s['render_mode'] for s in contracts.plan(p,r)['shots']],['video','video'])
        p['shots'][0]['dialogue']='旁白：你好'
        self.assertEqual(contracts.plan(p,r)['shots'][0]['render_mode'],'still')
        r['brief']['requirements'][0]['text']='需要口型同步'
        self.assertEqual(contracts.plan(p,r)['shots'][0]['render_mode'],'video')


class Transcript(unittest.IsolatedAsyncioTestCase):
    async def test_exact_audio_reuse_changed_audio_provider_and_corruption(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);store=Store(root)
            try:
                audio=root/'actual.wav';audio.write_bytes(b'fixture-audio-a')
                run=dict(project_id='a'*32,id='b'*32,providers={'asr':{'url':'https://example.com/asr','model':'a'}})
                agent=Mock();agent.transcribe=AsyncMock(side_effect=['first','changed','other provider','recomputed'])
                first,key=await media.transcript_evidence(store,run,agent,audio,2,'S1')
                self.assertEqual(first,'first')
                again,again_key=await media.transcript_evidence(store,run,agent,audio,2,'S1')
                self.assertEqual((again,again_key),(first,key))
                self.assertEqual(agent.transcribe.await_count,1)
                audio.write_bytes(b'fixture-audio-b')
                self.assertEqual((await media.transcript_evidence(store,run,agent,audio,2,'S1'))[0],'changed')
                run['providers']['asr']['model']='b'
                value,entry=await media.transcript_evidence(store,run,agent,audio,2,'S1')
                self.assertEqual(value,'other provider')
                path=store.folder(run['project_id'],run['id'])/'asr-evidence'/(entry['cache_key']+'.json')
                data=json.loads(path.read_text());data['text']='tampered';path.write_text(json.dumps(data))
                self.assertEqual((await media.transcript_evidence(store,run,agent,audio,2,'S1'))[0],'recomputed')
                self.assertEqual(agent.transcribe.await_count,4)
            finally:
                store.close()

class BatchFrames(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(__import__('shutil').which('ffmpeg') and __import__('shutil').which('ffprobe'),'FFmpeg needed')
    async def test_cfr_batch_preserves_raw_rgb_and_refuses_non_cfr(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);video=root/'source.mp4'
            await engine.command('ffmpeg','-v','error','-y','-f','lavfi','-i','testsrc2=size=320x576:rate=24:duration=2',
                                 '-c:v','libx264','-threads','1','-pix_fmt','yuv420p',video)
            stream=next(x for x in (await engine.probe(video))['streams'] if x['codec_type']=='video')
            times=[.05,.07,.5,1.0,1.92]
            results=await media.batch_frames(video,root,times,stream)
            self.assertEqual(len(results),len(times))
            for t in times:
                expected=await engine.command('ffmpeg','-v','error','-ss',f'{t:.4f}','-i',video,'-frames:v','1','-vf',
                    'scale=360:640:force_original_aspect_ratio=decrease,format=rgb24','-threads','1','-f','rawvideo','-')
                with Image.open(results[f'{t:.4f}']) as im:
                    self.assertEqual(im.convert('RGB').tobytes(),expected)
            self.assertEqual(await media.batch_frames(video,root,times,dict(stream,avg_frame_rate='25/1')), {})
