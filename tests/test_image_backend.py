"""Native image graph contract and real HTTP boundary without model weights."""
import os
import shutil
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'studio'))
import engine
import image_backend


class NativeImage(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)
        self.project=self.root/'project'; (self.project/'assets').mkdir(parents=True)
        self.job=dict(id='a'*32,kind='image')
        self.session=ClientSession()
        self.comfy=engine.ComfyEngine(self.session,self.root/'data')
        self.comfy.ensure=AsyncMock(return_value='warm')
        self.received=[];self.available=True;self.h3_output=False
        async def schema(request):
            choices=['fixture.safetensors'] if self.available else []
            return web.json_response({'CheckpointLoaderSimple':{'input':{'required':{'ckpt_name':[choices]}}}})
        async def websocket(request):
            socket=web.WebSocketResponse();await socket.prepare(request)
            async for message in socket:
                pass
            return socket
        async def prompt(request):
            body=await request.json();self.received.append(body['prompt'])
            graph=body['prompt']
            if not self.h3_output:
                self.assertEqual(graph['38']['class_type'],'SaveImage')
            return web.json_response({'prompt_id':'fixture-id'})
        async def history(request):
            if self.h3_output:
                return web.json_response({'fixture-id':{'status':{'completed':True},'outputs':{'16':{'videos':[
                    {'filename':'sample.mp4','subfolder':'video','type':'output'}]}}}})
            folder=self.comfy.output_dir/'image/drama_studio'/self.job['id'];folder.mkdir(parents=True,exist_ok=True)
            Image.new('RGB',(448,800),'blue').save(folder/'reference_00001_.png')
            return web.json_response({'fixture-id':{'status':{'completed':True},'outputs':{'38':{'images':[
                {'filename':'reference_00001_.png','subfolder':f'image/drama_studio/{self.job["id"]}','type':'output'}]}}}})
        app=web.Application()
        app.router.add_get('/object_info/CheckpointLoaderSimple',schema);app.router.add_get('/ws',websocket)
        app.router.add_post('/prompt',prompt);app.router.add_get('/history/{id}',history)
        self.server=TestServer(app);await self.server.start_server()
        self.url=patch('engine.COMFY_URL',str(self.server.make_url('')).rstrip('/'));self.url.start()
        self.env=patch.dict(os.environ,{'JINGLIU_IMAGE_CHECKPOINT':'fixture.safetensors'});self.env.start()

    async def asyncTearDown(self):
        self.env.stop();self.url.stop()
        await self.session.close();await self.server.close();self.tmp.cleanup()

    async def test_native_png_path_avoids_video_and_audio_graph(self):
        result=await self.comfy.sketch(self.project,{'aspect':'9:16'},dict(first='',prompt='a robot',visual=''),self.job,lambda *_:None)
        self.assertTrue((self.project/result).is_file())
        self.assertEqual(self.job['renderer'],'native_image')
        graph=self.received[0]
        self.assertEqual(graph['34']['class_type'],'EmptyLatentImage')
        self.assertEqual(graph['34']['inputs']['batch_size'],1)
        self.assertEqual(self.job['performance']['generation']['frames'],1)
        self.assertFalse(any('MiniMax' in n['class_type'] or 'Video' in n['class_type'] or 'Audio' in n['class_type'] for n in graph.values()))
        # Same prompt resumes from history without a second submission.
        again=await self.comfy.sketch(self.project,{'aspect':'9:16'},dict(first='',prompt='a robot',visual=''),self.job,lambda *_:None)
        self.assertEqual(again,result);self.assertEqual(len(self.received),1)

    async def test_missing_checkpoint_fails_without_h3_fallback(self):
        self.available=False
        self.comfy.video=AsyncMock()
        with self.assertRaisesRegex(RuntimeError,'未发现'):
            await self.comfy.sketch(self.project,{'aspect':'9:16'},dict(first='',prompt='robot',visual=''),self.job,lambda *_:None)
        self.comfy.video.assert_not_awaited();self.assertFalse(self.received)

    async def test_default_keeps_h3_fallback_and_reference_graph_is_2d(self):
        with patch.dict(os.environ,{'JINGLIU_IMAGE_CHECKPOINT':''}):
            self.comfy.video=AsyncMock(return_value='legacy')
            self.assertEqual(await self.comfy.sketch(self.project,{}, {},self.job,lambda *_:None),'legacy')
        graph,perf=image_backend.graph_for(checkpoint='x',prompt='x',aspect='16:9',seed=2,job_id='a'*32,reference='reference.png')
        self.assertEqual(graph['34']['class_type'],'VAEEncode')
        self.assertEqual(graph['39']['inputs']['image'],'reference.png')
        self.assertEqual(graph['36']['inputs']['denoise'],.55)
        self.assertEqual((perf['width'],perf['height']),(800,448))

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_shared_transport_preserves_actual_h3_mp4_and_old_sketch_extraction(self):
        self.h3_output=True
        folder=self.comfy.output_dir/'video';folder.mkdir(parents=True)
        await engine.command('ffmpeg','-v','error','-y','-f','lavfi','-i','color=blue:s=80x144:r=24:d=1',
                             '-threads','1','-c:v','libx264',folder/'sample.mp4')
        (self.project/'renders').mkdir()
        shot=dict(first='',last='',quality='quick',seconds=1,seed=42,prompt='robot',visual='')
        fake_graph={'8':{'inputs':{}},'17':{},'18':{},
                    '15':{'class_type':'CreateVideo','inputs':{'audio':['21',0]}},
                    '20':{'class_type':'VAELoader','inputs':{}},
                    '21':{'class_type':'VAEDecodeAudio','inputs':{'vae':['20',0]}}}
        with patch('engine.queue_run.build_api_prompt',side_effect=lambda _:__import__('copy').deepcopy(fake_graph)):
            video_job=dict(id='b'*32,kind='video',steps=20)
            result=await self.comfy.video(self.project,{'aspect':'9:16'},shot,video_job,lambda *_:None)
            self.assertEqual((self.project/result).read_bytes(),(folder/'sample.mp4').read_bytes())
            self.assertEqual(video_job['performance']['generation']['frames'],39)
            self.assertIn('audio',self.received[-1]['15']['inputs'])
            self.assertFalse(video_job['performance']['audio_decode_omitted'])
            muted_job=dict(id='d'*32,kind='video',steps=20,omit_h3_audio=True)
            await self.comfy.video(self.project,{'aspect':'9:16'},shot,muted_job,lambda *_:None)
            self.assertTrue(muted_job['performance']['audio_decode_omitted'])
            self.assertNotIn('audio',self.received[-1]['15']['inputs'])
            self.assertNotIn('21',self.received[-1])
            with patch.dict(os.environ,{'JINGLIU_IMAGE_CHECKPOINT':''}):
                image_job=dict(id='c'*32,kind='image')
                result=await self.comfy.sketch(self.project,{'aspect':'9:16'},shot,image_job,lambda *_:None)
            self.assertEqual(image_job['renderer'],'h3')
            with Image.open(self.project/result) as png:
                self.assertEqual(png.format,'PNG')

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_h3_free_end_exact_graph_and_explicit_end_controls(self):
        from test_phase3 import Graph
        self.h3_output=True
        folder=self.comfy.output_dir/'video';folder.mkdir(parents=True)
        await engine.command('ffmpeg','-v','error','-y','-f','lavfi','-i','color=blue:s=80x144:r=24:d=1',
                             '-threads','1','-c:v','libx264',folder/'sample.mp4')
        (self.project/'renders').mkdir()
        first='assets/first.png';last='assets/last.png'
        Image.new('RGB',(320,576),'blue').save(self.project/first)
        Image.new('RGB',(320,576),'red').save(self.project/last)
        shot=dict(first=first,last='',quality='quick',seconds=1,seed=None,prompt='robot',visual='')
        def graph(overrides):
            result=Graph().graph()
            for key,value in overrides.items():
                node,field=key.split('.',1);result[node]['inputs'][field]=value
            return result
        with patch('engine.queue_run.build_api_prompt',side_effect=graph):
            for n,explicit,flag,kind in ((1,'',False,'video'),(2,'',True,'video'),(3,last,True,'video'),(4,'',True,'image')):
                shot['last']=explicit
                job=dict(id=str(n)*32,kind=kind,steps=20,free_end_frame=flag)
                await self.comfy.video(self.project,{'aspect':'9:16'},shot,job,lambda *_:None)
                actual=self.received[-1]
                omitted=flag and not explicit and kind=='video'
                self.assertEqual(job['performance']['implicit_end_omitted'],omitted)
                self.assertEqual(actual['8']['inputs']['first_frame'],['17',0])
                self.assertEqual('18' in actual,not omitted)
                self.assertEqual('last_frame' in actual['8']['inputs'],not omitted)
                staged=list((self.comfy.input_dir/'drama_studio'/job['id']).glob('last.*'))
                self.assertEqual(bool(staged),not omitted)
                self.assertEqual(job['performance']['generation']['seed'],job['seed'])
                if explicit:
                    self.assertEqual(staged[0].read_bytes(),(self.project/last).read_bytes())
                if omitted:
                    self.assertEqual(actual['13']['inputs'],Graph().graph()['13']['inputs'])
                    before=len(self.received)
                    await self.comfy.video(self.project,{'aspect':'9:16'},shot,job,lambda *_:None)
                    self.assertEqual(len(self.received),before)
                    # Lost backend prompt: requeue same logical job uses the
                    # persisted seed and exactly the same native graph options.
                    job.pop('prompt_id')
                    await self.comfy.video(self.project,{'aspect':'9:16'},shot,job,lambda *_:None)
                    self.assertEqual(len(self.received),before+1)
                    self.assertEqual(self.received[-1],actual)
            shot.update(first='',last='')
            job=dict(id='5'*32,kind='video',free_end_frame=True)
            await self.comfy.video(self.project,{'aspect':'9:16'},shot,job,lambda *_:None)
            self.assertEqual(job['performance']['end_anchor'],'none')
            self.assertNotIn('17',self.received[-1]);self.assertNotIn('18',self.received[-1])

    def test_cannot_pick_unrelated_png(self):
        outside=self.comfy.output_dir/'unrelated.png';outside.parent.mkdir(parents=True);outside.write_bytes(b'x')
        entry={'outputs':{'38':{'images':[{'filename':'unrelated.png','subfolder':'','type':'output'}]}}}
        with self.assertRaisesRegex(RuntimeError,'未找到'):
            self.comfy.image_output(entry,self.job)
