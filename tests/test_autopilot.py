"""Contracts, isolation and full orchestration against real HTTP/media adapters.

The model and H3 calls are deterministic test doubles. Encoding, API handling,
frame extraction, review gates, persistence and retries execute production code.
"""
import asyncio
import copy
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'studio'))
from autopilot.store import Store
from autopilot.config import Config
from autopilot import contracts as c
from autopilot.models import Agents, BudgetExceeded


BRIEF = dict(title='月台信号', topic='科普', genre='动画', summary='机器人在月台发现信号并微笑回应。',
             style='蓝色空间站', audience='大众', ending='机器人等待新旅程', assumptions=[],
             requirements=[dict(id='R1', text='出现机器人'), dict(id='R2', text='两个镜头有连续空间'), dict(id='R3', text='结尾回应信号')])


def storyboard():
    return dict(style_bible='保持青色机器人轮廓与深蓝月台，柔和灯光。', script='机器人发现并回应信号。', assets=[],
                shots=[dict(id=f'S{i+1}', title=f'镜头{i+1}', seconds=2, visual='机器人看到信号灯。',
                    prompt='Static camera, a mint robot looking at a warm signal on a blue station platform.',
                    dialogue='', asset_ids=[], transition='cut', requirements=['R1','R2','R3'],
                    camera='固定镜头', scene='深蓝月台', continuity='动作衔接', sound='无声') for i in range(2)])


class Isolation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.store = Store(Path(self.tmp.name))
        self.a, self.b = 'a'*32, 'b'*32

    def tearDown(self):
        self.store.close(); self.tmp.cleanup()

    def test_memory_does_not_leak_across_projects_or_topics(self):
        self.store.remember('project', self.a, '恐怖', 'preference', 'secret', {'preference':'private'})
        shared = self.store.remember('global', '', '通用', 'preference', 'tone', {'preference':'young voices'})
        self.assertEqual([m['id'] for m in self.store.context(self.b, '科普')], [shared['id']])
        style = self.store.remember('global', '', '科普', 'style', 'blue', {'style_bible':'blue'})
        self.assertNotIn(style['id'], [m['id'] for m in self.store.context(self.b, '科普')])
        self.assertIn(style['id'], [m['id'] for m in self.store.context(self.b, '科普', style['id'])])
        with self.assertRaises(ValueError): self.store.context(self.b, '恐怖', style['id'])
        self.store.forget(self.b, shared['id'])
        self.assertNotIn(shared['id'], [m['id'] for m in self.store.memories(self.a)])

    def test_secret_is_redacted_and_unsafe_endpoints_rejected(self):
        cf = Config(self.store.root)
        cf.update({'text':{'api_key':'fixture-secret'}})
        self.assertNotIn('fixture-secret', json.dumps(cf.public()))
        self.assertEqual(cf.key('vision'), 'fixture-secret')
        for address in ('http://remote.example', 'https://user:pass@a.example', 'https://a.example?key=oops'):
            with self.assertRaises(ValueError): cf.update({'text':{'base_url':address}})

    def test_paths_and_contracts_are_checked(self):
        with self.assertRaises(ValueError): c.brief(None)
        with self.assertRaises(ValueError): c.gate([])
        with self.assertRaises(ValueError): self.store.folder('../other', self.a)
        run = dict(options=dict(shot_count=2,seconds=4,audio='silent'),assets=[],brief=BRIEF)
        good = c.plan(storyboard(),run)
        self.assertEqual(len(good['shots']),2)
        wrong = storyboard(); wrong['shots'][0]['seconds']=9
        with self.assertRaises(ValueError): c.plan(wrong,run)
        wrong = storyboard(); wrong['shots'][0]['asset_ids']=['alien']
        with self.assertRaises(ValueError): c.plan(wrong,run)
        wrong = storyboard(); wrong['shots'][0]['dialogue']='不允许的台词'
        with self.assertRaises(ValueError): c.plan(wrong,run)


class Workflow(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import studio
        from aiohttp import web
        from aiohttp.test_utils import TestClient, TestServer
        self.tmp=tempfile.TemporaryDirectory(); self.data=Path(self.tmp.name)
        self.calls=[]; self.audience_count=0; self.reject_first=False; self.always_reject=False
        self.backend_calls=[]; self.dialogue=False; self.heard='你好信号'; self.pause_backend=False
        self.backend_started=asyncio.Event();self.backend_release=asyncio.Event()
        self.pause_model=False;self.model_started=asyncio.Event();self.model_release=asyncio.Event()
        async def completion(request):
            body=await request.json(); system=body['messages'][0]['content']; role=system.split('\n',1)[0][5:]
            content=body['messages'][1]['content']
            if isinstance(content,list): content=content[0]['text']
            context=json.loads(content); self.calls.append(role)
            if role=='expander' and self.pause_model:
                self.pause_model=False;self.model_started.set();await self.model_release.wait()
            if role=='expander': result=BRIEF
            elif role in ('director-plan','director-reconcile'):
                result=storyboard()
                if self.dialogue:
                    for s in result['shots']:s['dialogue']='旁白：你好信号'
            elif role in c.ROLES:
                result={'patches':[],'messages':['保持机器人造型并衔接视线。']}
                if context.get('feedback'):
                    result['patches']=[dict(id='S1',prompt=context['plan']['shots'][0]['prompt']+' Warm light, clearly visible robot.')]
            elif role.endswith('supervisor'): result={'passed':True,'issues':[]}
            else:
                result=dict(scores={k:92 for k in c.DIMENSIONS},requirements=[dict(id=r['id'],met=True,evidence='S1/S2 真实抽帧可见机器人及信号') for r in BRIEF['requirements']],issues=[],summary='画面和节奏符合需求。')
                if role=='audience':
                    self.audience_count+=1
                    if self.always_reject or self.reject_first and self.audience_count==1:
                        result['scores']['aesthetics']=45
                        result['issues']=[dict(owner='camera',shot_ids=['S1'],message='S1 构图不够清楚，请加强信号可见性。')]
            return web.json_response({'choices':[{'finish_reason':'stop','message':{'content':json.dumps(result,ensure_ascii=False)}}],
                                      'usage':{'prompt_tokens':200,'completion_tokens':200}})
        async def models(request): return web.json_response({'data':[{'id':'fixture'}]})
        async def asr(request):
            reader=await request.multipart(); field=await reader.next(); await field.read()
            return web.json_response({'text':self.heard})
        mock=web.Application();mock.router.add_post('/chat/completions',completion);mock.router.add_get('/models',models);mock.router.add_post('/asr',asr)
        self.provider=TestServer(mock);await self.provider.start_server()
        async def fake_video(comfy,folder,project,shot,job,update):
            import engine
            self.backend_calls.append((job['kind'],job.get('shot_id')))
            if self.pause_backend:
                self.pause_backend=False;self.backend_started.set();await self.backend_release.wait()
            relative=f"{'assets' if job['kind']=='image' else 'renders'}/{job['id']}.{'png' if job['kind']=='image' else 'mp4'}"
            if job['kind']=='image': shutil.copyfile(ROOT/'studio/demo/robot.png',folder/relative)
            else:
                await engine.command('ffmpeg','-v','error','-y','-loop','1','-i',folder/shot['first'],
                    '-t',str(shot['seconds']),'-vf','scale=160:284','-an','-threads','1','-c:v','libx264','-pix_fmt','yuv420p',folder/relative)
            return relative
        self.video_patch=patch('engine.ComfyEngine.video',fake_video);self.video_patch.start()
        self.env=patch.dict(os.environ,{'JINGLIU_REGION':'test'});self.env.start()
        self.app=studio.app_for(self.data);self.client=TestClient(TestServer(self.app));await self.client.start_server()
        self.headers={'X-Studio-Request':'1'}
        url=str(self.provider.make_url('')).rstrip('/')
        response=await self.post('/api/autopilot/config',dict(text=dict(base_url=url,model='fixture',api_key='fixture-key'),
            vision=dict(base_url=url,model='fixture'),asr=dict(url=url+'/asr'),limits=dict(max_tokens=1000000,max_calls=150,max_generations=40)))
        self.assertEqual(response.status,200)
        response=await self.post('/api/sample',{});self.source=await response.json()

    async def asyncTearDown(self):
        await self.client.close();await self.provider.close();self.video_patch.stop();self.env.stop();self.tmp.cleanup()

    async def post(self,path,body): return await self.client.post(path,json=body,headers=self.headers)

    async def wait(self,run,states,timeout=100):
        async def until():
            while True:
                response=await self.client.get(self.route(run));payload=await response.json();current=payload['run']
                if current['state'] in states: return current
                if current['state']=='needs_attention': self.fail(current['message'])
                await asyncio.sleep(.05)
        return await asyncio.wait_for(until(),timeout)

    def route(self,run): return f"/api/projects/{run['project_id']}/autopilot/runs/{run['id']}"

    async def create(self, **options):
        response=await self.post(f"/api/projects/{self.source['id']}/autopilot/runs",dict(idea='机器人收到信号',topic='科普',seconds=4,shot_count=2,audio=options.get('audio','silent'),quality='quick'))
        self.assertEqual(response.status,200);return await response.json()

    async def test_no_generation_before_confirmation_and_frozen_contract(self):
        run=await self.wait(await self.create(),{'awaiting_confirmation'})
        self.assertFalse(self.backend_calls)
        self.assertNotEqual(run['project_id'],self.source['id'])
        response=await self.post(self.route(run)+'/confirm',{'version':'stale','brief':run['brief']})
        self.assertEqual(response.status,400)
        await self.post(self.route(run)+'/cancel',{})
        self.assertEqual((await self.wait(run,{'cancelled'}))['state'],'cancelled')
        source=await (await self.client.get(f"/api/projects/{self.source['id']}")).json()
        self.assertEqual(source,self.source)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed for actual media integration')
    async def test_real_export_reviews_targeted_rework_and_delivery(self):
        self.reject_first=True
        run=await self.wait(await self.create(),{'awaiting_confirmation'})
        response=await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
        self.assertEqual(response.status,200)
        finished=await self.wait(run,{'done'})
        self.assertEqual(finished['revision'],1)
        self.assertFalse(finished['reports'][0]['passed']);self.assertTrue(finished['reports'][1]['passed'])
        self.assertEqual(finished['confirmed_hash'],__import__('autopilot.service',fromlist=['fingerprint']).fingerprint(finished['brief']))
        self.assertEqual(self.audience_count,2)
        video_calls=[sid for kind,sid in self.backend_calls if kind=='video']
        self.assertEqual(video_calls.count(finished['shot_map']['S1']),2)
        self.assertEqual(video_calls.count(finished['shot_map']['S2']),1)
        final=self.data/'projects'/run['project_id']/finished['delivery']['file'];self.assertTrue(final.is_file())
        self.assertTrue(finished['reports'][-1]['technical']['decoded'])
        response=await self.post(self.route(run)+'/style',{'scope':'global'});self.assertEqual(response.status,200)
        style=await response.json()
        empty=await (await self.post('/api/projects',{'name':'另一个同主题项目','aspect':'9:16'})).json()
        inherited=await (await self.post(f"/api/projects/{empty['id']}/autopilot/runs",dict(
            idea='延续同一机器人风格',topic='科普',seconds=4,shot_count=2,audio='silent',inherit_style=style['id']))).json()
        self.assertEqual(inherited['assets'][0]['id'],self.source['assets'][0]['id'])
        a=self.source['assets'][0]['image']
        self.assertEqual((self.data/'projects'/inherited['project_id']/a).read_bytes(),
                         (self.data/'projects'/self.source['id']/a).read_bytes())
        await self.post(self.route(inherited)+'/cancel',{})
        for role in c.ROLES:
            self.assertIn(role,self.calls);self.assertIn(role+'-supervisor',self.calls);self.assertIn(role+'-media-supervisor',self.calls)
        for role in ('director-final','audience'):self.assertIn(role,self.calls)
        # No API keys, no source project mutation; only reviewed candidates are delivered.
        journal=(self.data/'projects'/run['project_id']/'autopilot'/run['id']/'run.json').read_text(encoding='utf-8')
        self.assertNotIn('fixture-key',journal)
        source=await (await self.client.get(f"/api/projects/{self.source['id']}")).json();self.assertEqual(source,self.source)

    async def test_api_config_memory_and_origin_guards(self):
        pid=self.source['id']
        r=await self.client.post('/api/autopilot/config',json={});self.assertEqual(r.status,403)
        r=await self.post('/api/autopilot/config',[]);self.assertEqual(r.status,400)
        r=await self.post(f'/api/projects/{pid}/autopilot/memory',dict(items=[dict(scope='project',kind='viewing',topic='科普',name='record',content={})]));self.assertEqual(r.status,400)
        r=await self.post(f'/api/projects/{pid}/autopilot/memory',dict(scope='project',kind='preference',topic='科普',name='voice',content={'voice':'young'}));self.assertEqual(r.status,200)
        r=await self.client.get('/api/autopilot/config');self.assertNotIn('fixture-key',await r.text())

    async def test_budget_stops_without_delivery(self):
        await self.post('/api/autopilot/config',{'limits':{'max_tokens':1000}})
        run=await self.wait(await self.create(),{'needs_attention'})
        self.assertIn('上限',run['message'])
        self.assertFalse(self.calls)
        self.assertFalse(self.backend_calls)
        self.assertNotIn('delivery',run)
        await self.post('/api/autopilot/config',{'limits':{'max_tokens':1000000}})
        response=await self.post(self.route(run)+'/resume',{})
        self.assertEqual(response.status,200)
        resumed=await self.wait(run,{'awaiting_confirmation'})
        self.assertEqual(resumed['id'],run['id'])
        response=await self.client.patch(f"/api/projects/{run['project_id']}",json={'name':'external edit'},headers=self.headers)
        self.assertEqual(response.status,409)

    async def test_cancelling_an_inflight_model_cannot_reenter_confirmation(self):
        self.pause_model=True
        run=await self.create()
        await asyncio.wait_for(self.model_started.wait(),10)
        response=await self.post(self.route(run)+'/cancel',{})
        self.assertEqual(response.status,200)
        self.model_release.set()
        cancelled=await self.wait(run,{'cancelled'})
        self.assertNotIn('delivery',cancelled)
        self.assertFalse(self.backend_calls)

    async def test_restart_restores_confirmation_and_scoped_journal(self):
        from aiohttp.test_utils import TestClient, TestServer
        import studio
        run=await self.wait(await self.create(),{'awaiting_confirmation'})
        await self.client.close()
        self.app=studio.app_for(self.data);self.client=TestClient(TestServer(self.app));await self.client.start_server()
        response=await self.client.get(self.route(run));restored=(await response.json())['run']
        self.assertEqual(restored['brief_version'],run['brief_version'])
        self.assertEqual(restored['state'],'awaiting_confirmation')
        self.assertFalse(self.backend_calls)
        response=await self.client.get(f"/api/projects/{self.source['id']}/autopilot/runs/{run['id']}")
        self.assertEqual(response.status,400)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_restart_during_render_reuses_plan_and_job_identity(self):
        from aiohttp.test_utils import TestClient, TestServer
        import studio
        self.pause_backend=True
        run=await self.wait(await self.create(),{'awaiting_confirmation'})
        await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
        await asyncio.wait_for(self.backend_started.wait(),10)
        before=(await (await self.client.get(self.route(run))).json())['run']
        self.assertEqual(before['phase'],'produce')
        plan_calls=self.calls.count('director-plan')
        await self.client.close()
        self.app=studio.app_for(self.data);self.client=TestClient(TestServer(self.app));await self.client.start_server()
        interrupted=(await (await self.client.get(self.route(run))).json())['run']
        self.assertEqual(interrupted['state'],'interrupted')
        response=await self.post(self.route(run)+'/resume',{});self.assertEqual(response.status,200)
        finished=await self.wait(run,{'done'})
        self.assertEqual(finished['shot_map'],before['shot_map'])
        self.assertEqual(self.calls.count('director-plan'),plan_calls)
        for token,jid in before['job_map'].items():self.assertEqual(finished['job_map'][token],jid)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_no_delivery_when_audience_rejects_and_rework_limit_is_zero(self):
        self.always_reject=True
        await self.post('/api/autopilot/config',{'limits':{'max_revisions':0}})
        run=await self.wait(await self.create(),{'awaiting_confirmation'})
        await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
        finished=await self.wait(run,{'needs_attention'})
        self.assertTrue(finished['review_exhausted'])
        self.assertIn('export',finished);self.assertNotIn('delivery',finished)
        self.assertFalse(finished['reports'][0]['passed'])

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_actual_audio_and_timing_are_checked_even_when_visual_agents_approve(self):
        import engine
        self.dialogue=True;self.heard='与要求完全无关的错误语音'
        async def tone(words,voice,path):
            await engine.command('ffmpeg','-v','error','-y','-f','lavfi','-i','sine=frequency=440:duration=0.6',
                                 '-ar','16000','-c:a','pcm_s16le',path)
        await self.post('/api/autopilot/config',{'limits':{'max_revisions':0}})
        with patch('engine.synthesize',tone):
            run=await self.wait(await self.create(audio='tts'),{'awaiting_confirmation'})
            await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
            finished=await self.wait(run,{'needs_attention'})
        technical=finished['reports'][0]['technical']
        self.assertTrue(technical['audio_present']);self.assertTrue(technical['timeline']['speech'])
        self.assertTrue(technical['timeline']['captions'])
        self.assertFalse(technical['passed']);self.assertNotIn('delivery',finished)
        self.assertTrue(any('相似度' in s for s in technical['errors']))

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_silent_track_is_rejected_even_if_asr_returns_expected_words(self):
        import engine
        self.dialogue=True;self.heard='你好信号'
        async def silence(words,voice,path):
            await engine.command('ffmpeg','-v','error','-y','-f','lavfi','-i','anullsrc=r=16000:cl=mono',
                                 '-t','0.6','-c:a','pcm_s16le',path)
        await self.post('/api/autopilot/config',{'limits':{'max_revisions':0}})
        with patch('engine.synthesize',silence):
            run=await self.wait(await self.create(audio='tts'),{'awaiting_confirmation'})
            await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
            finished=await self.wait(run,{'needs_attention'})
        technical=finished['reports'][0]['technical']
        self.assertTrue(any('完全静音' in s for s in technical['errors']))
        self.assertNotIn('delivery',finished)

    async def test_cached_specialist_patch_preserves_its_effect(self):
        root=self.data/'cache-check';store=Store(root);cf=Config(store.root)
        url=str(self.provider.make_url('')).rstrip('/')
        cf.update({'text':dict(base_url=url,model='fixture',api_key='fixture-key')})
        run=dict(id='c'*32,project_id='d'*32,limits=copy.deepcopy(cf.value['limits']),
                 providers={'text':cf.value['text']},usage=dict(calls=0,tokens=0,cost_usd=0),event_count=0)
        agents=Agents(self.client.session,cf,store,run)
        current=storyboard();context=dict(plan=current,feedback=['fix'])
        validator=lambda v:c.patches(v,'camera',current)
        first=await agents.call('camera','patch schema',context,validator)
        count=self.calls.count('camera')
        second=await agents.call('camera','patch schema',context,validator)
        self.assertEqual(first,second);self.assertEqual(count,self.calls.count('camera'))
        self.assertIn('Warm light',second['plan']['shots'][0]['prompt'])
        store.close()

    async def cli(self, entry, *args):
        process=await asyncio.create_subprocess_exec(sys.executable,'-B',str(ROOT/entry),'--base',
            str(self.client.make_url('')).rstrip('/'),*args,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
        out,err=await asyncio.wait_for(process.communicate(),15)
        return process.returncode,json.loads(out),err.decode('utf-8','replace')

    async def test_root_and_independent_skill_cli_wait_for_user_confirmation(self):
        run=await self.wait(await self.create(),{'awaiting_confirmation'})
        for entry in ('scripts/jingliu_autopilot.py','.agents/skills/jingliu-video/scripts/jingliu_autopilot.py'):
            code,result,error=await self.cli(entry,'wait','--project',run['project_id'],'--run',run['id'],'--timeout','1')
            self.assertEqual(code,5,error);self.assertEqual(result['state'],'awaiting_confirmation')
            code,result,error=await self.cli(entry,'config')
            self.assertEqual(code,0,error);self.assertNotIn('fixture-key',json.dumps(result))

    async def test_cli_timeout_does_not_cancel_background_creation(self):
        self.pause_model=True
        run=await self.create();await asyncio.wait_for(self.model_started.wait(),10)
        code,result,error=await self.cli('scripts/jingliu_autopilot.py','wait','--project',run['project_id'],
            '--run',run['id'],'--timeout','0.1','--interval','0.02')
        self.assertEqual(code,124,error);self.assertEqual(result['state'],'expanding')
        self.assertFalse(result.get('cancel_requested'))
        self.model_release.set()
        self.assertEqual((await self.wait(run,{'awaiting_confirmation'}))['id'],run['id'])
