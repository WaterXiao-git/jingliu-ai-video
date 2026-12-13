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
        self.assertTrue(cf.public()['public_experience'])
        cf.update({'public_experience': False})
        self.assertFalse(Config(self.store.root).value['public_experience'])
        with self.assertRaises(ValueError): cf.update({'public_experience': 'false'})
        cf.update({'text':{'api_key':'fixture-secret'}})
        self.assertNotIn('fixture-secret', json.dumps(cf.public()))
        self.assertEqual(cf.key('vision'), 'fixture-secret')
        for address in ('http://remote.example', 'https://user:pass@a.example', 'https://a.example?key=oops'):
            with self.assertRaises(ValueError): cf.update({'text':{'base_url':address}})

    def test_paths_and_contracts_are_checked(self):
        with self.assertRaises(ValueError): self.store.remember('global','','科普','viewing','invalid',{'score':float('nan')})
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

    def test_large_library_keeps_private_scope_and_explicit_style(self):
        match=self.store.remember('global','','其他主题','viewing','动画经验',dict(source='真实笔记',genre='动画',lessons='经验'*2000))
        style=self.store.remember('global','','科普','style','蓝色',{'style_bible':'blue'})
        for index in range(30):self.store.remember('global','','通用','preference',f'p{index}',{'preference':'young voices'})
        with self.store.db:
            self.store.db.executemany('INSERT INTO memory VALUES (?,?,?,?,?,?,?,?)',[
                (f'{i+100:032x}','global','','旅行','viewing',f'无关记录{i}',
                 json.dumps(dict(source='fixture',genre='剧情',lessons='无关经验'),ensure_ascii=False),2000000000+i)
                for i in range(2100)])
        result=self.store.experiences(self.b,'科普','动画')
        self.assertEqual([r['id'] for r in result],[match['id']])
        self.assertLessEqual(len(result[0]['content']['lessons']),1600)
        inherited=self.store.context(self.b,'科普',style['id'])
        self.assertIn(style['id'],[m['id'] for m in inherited])
        first=self.store.memories(self.b,limit=200)
        second=self.store.memories(self.b,limit=200,offset=200)
        self.assertEqual(len(first),200);self.assertEqual(len(second),200)
        self.assertTrue({m['id'] for m in first}.isdisjoint({m['id'] for m in second}))


class Workflow(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import studio
        from aiohttp import web
        from aiohttp.test_utils import TestClient, TestServer
        self.tmp=tempfile.TemporaryDirectory(); self.data=Path(self.tmp.name)
        self.calls=[]; self.models_seen=[]; self.worker_reject=False; self.contexts={}; self.audience_count=0; self.technical_retry=False; self.delayed_vision=False; self.vision_active=0; self.vision_max=0; self.vision_done=[]; self.director_overlap=False; self.reject_first=False; self.always_reject=False
        self.backend_calls=[]; self.motion_rejects=0; self.motion_change_prompt=False; self.backend_detail=[]; self.hybrid=False; self.dialogue=False; self.dialogue_text='你好信号'; self.audio_rework=False; self.use_match=False; self.reference_reuse=False; self.heard='你好信号'; self.pause_backend=False
        self.backend_started=asyncio.Event();self.backend_release=asyncio.Event()
        self.pause_model=False;self.model_started=asyncio.Event();self.model_release=asyncio.Event();self.invalid_learning=False;self.asr_calls=0
        async def completion(request):
            body=await request.json(); system=body['messages'][0]['content']; role=system.split('\n',1)[0][5:]
            content=body['messages'][1]['content']
            if isinstance(content,list): content=content[0]['text']
            context=json.loads(content); self.calls.append(role); self.models_seen.append((role,body['model'])); self.contexts[role]=copy.deepcopy(context)
            if self.delayed_vision and (role.endswith('-media-supervisor') or role in ('director-final','audience')):
                self.vision_active+=1
                self.vision_max=max(self.vision_max,self.vision_active)
                if role=='director-final':
                    self.director_overlap=sum(r.endswith('-media-supervisor') for r in self.vision_done)<5
                await asyncio.sleep(.06)
                self.vision_active-=1
                self.vision_done.append(role)
            if role=='expander' and self.pause_model:
                self.pause_model=False;self.model_started.set();await self.model_release.wait()
            if role=='expander': result=BRIEF
            elif role=='audience-learning':
                result=dict(genre='动画',summary='机器人在蓝色月台等待信号，整体画面稳定。',
                    scores={k:(92 if k!='audio_visual' or context.get('actual_transcript') else None) for k in c.DIMENSIONS},
                    observations=[dict(time=context['metrics']['shots'][0]['samples'][0]['time'],finding='画面有青色机器人与蓝色背景。'),
                                  dict(time=context['metrics']['shots'][0]['samples'][-1]['time'] if not self.invalid_learning else 999,finding='机器人轮廓保持一致。')],
                    strengths=['色彩统一'],problems=['镜头运动较少'],lessons=['在同类动画中用固定颜色与轮廓维持角色识别。'])
            elif role in ('director-plan','director-reconcile'):
                result=storyboard()
                if self.hybrid: result['shots'][0]['render_mode']='still'
                if self.use_match:
                    result['shots'][1]['transition']='match'
                if self.reference_reuse:
                    for s in result['shots']:s['asset_ids']=[self.source['assets'][0]['id']]
                if self.dialogue:
                    for s in result['shots']:s['dialogue']='旁白：'+self.dialogue_text
            elif role in c.ROLES:
                result={'patches':[],'messages':['保持机器人造型并衔接视线。']}
                if context.get('feedback'):
                    result['patches']=[dict(id='S1',dialogue='旁白：新的信号')] if (role=='sound' and self.audio_rework) else [
                        dict(id='S1',prompt=context['plan']['shots'][0]['prompt']+' Warm light, clearly visible robot.')]
                    if role=='camera' and self.motion_rejects:
                        field='prompt' if self.motion_change_prompt else 'camera'
                        result['patches']=[dict(id='S1',**{field:context['plan']['shots'][0][field]+' Slower pan.'})]
            elif role.endswith('supervisor'):
                failed=self.worker_reject and role=='camera-supervisor' and self.calls.count(role)==1
                result={'passed':not failed,'issues':['摄影方案需补足构图'] if failed else []}
            else:
                result=dict(scores={k:92 for k in c.DIMENSIONS},requirements=[dict(id=r['id'],met=True,evidence='S1/S2 真实抽帧可见机器人及信号') for r in BRIEF['requirements']],issues=[],summary='画面和节奏符合需求。')
                if role=='audience':
                    self.audience_count+=1
                    if self.audio_rework and self.audience_count==1:
                        result['scores']['audio_visual']=45
                        result['issues']=[dict(owner='sound',shot_ids=['S1'],message='S1 独立配音台词需要调整，不涉及画面或口型。',repair_scope='audio_only')]
                    elif self.motion_rejects >= self.audience_count:
                        result['scores']['pacing']=45
                        result['issues']=[dict(owner='camera',shot_ids=['S1'],message='S1 首帧构图正确，只修运镜速度。',repair_scope='motion_only')]
                    elif self.always_reject or self.reject_first and self.audience_count==1:
                        result['scores']['aesthetics']=45
                        result['issues']=[dict(owner='camera',shot_ids=['S1'],message='S1 构图不够清楚，请加强信号可见性。')]
            return web.json_response({'choices':[{'finish_reason':'stop','message':{'content':json.dumps(result,ensure_ascii=False)}}],
                                      'usage':{'prompt_tokens':200,'completion_tokens':200}})
        async def models(request): return web.json_response({'data':[{'id':'fixture'}]})
        async def asr(request):
            reader=await request.multipart(); field=await reader.next(); audio=await field.read()
            self.assertTrue(audio.startswith(b'RIFF'));self.asr_calls+=1
            heard='错误的声音' if self.technical_retry and self.asr_calls==1 else self.heard
            return web.json_response({'text':'新的信号' if self.audio_rework and self.asr_calls==3 else heard})
        mock=web.Application();mock.router.add_post('/chat/completions',completion);mock.router.add_get('/models',models);mock.router.add_post('/asr',asr)
        self.provider=TestServer(mock);await self.provider.start_server()
        async def fake_video(comfy,folder,project,shot,job,update):
            import engine
            self.backend_calls.append((job['kind'],job.get('shot_id')))
            self.backend_detail.append((job['kind'],job.get('shot_id'),shot.get('first'),job.get('free_end_frame',False)))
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
        response=await self.post(f"/api/projects/{self.source['id']}/autopilot/runs",dict(idea='机器人收到信号',topic='科普',seconds=4,shot_count=2,audio=options.get('audio','silent'),quality='quick',reuse_reference=options.get('reuse_reference',False),hybrid_render=options.get('hybrid_render',False),technical_first=options.get('technical_first',False),free_end_frame=options.get('free_end_frame',False),motion_first_reuse=options.get('motion_first_reuse',False)))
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

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_motion_rework_reuses_first_and_propagates_match(self):
        self.motion_rejects=1;self.use_match=True
        run=await self.wait(await self.create(motion_first_reuse=True,free_end_frame=True),{'awaiting_confirmation'})
        await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
        finished=await self.wait(run,{'done'})
        self.assertEqual(finished['revision'],1)
        self.assertEqual(finished['motion_first_reuse_shots'],['S1'])
        self.assertEqual(finished['dirty_shots'],['S1','S2'])
        self.assertEqual(sum(k=='image' for k,_ in self.backend_calls),1)
        self.assertEqual(sum(k=='video' for k,_ in self.backend_calls),4)
        shots=finished['shot_map']
        first=[r for r in self.backend_detail if r[0]=='video' and r[1]==shots['S1']]
        second=[r for r in self.backend_detail if r[0]=='video' and r[1]==shots['S2']]
        self.assertEqual(first[0][2],first[1][2])
        self.assertNotEqual(second[0][2],second[1][2])
        self.assertTrue(all(r[3] for r in first+second))
        self.assertTrue(all(not r[3] for r in self.backend_detail if r[0]=='image'))
        self.assertFalse(finished['reports'][0]['passed'])
        self.assertTrue(finished['reports'][1]['passed'])
        self.assertEqual(self.audience_count,2)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_motion_rework_disabled_control_regenerates_first(self):
        self.motion_rejects=1;self.use_match=True
        run=await self.wait(await self.create(),{'awaiting_confirmation'})
        await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
        finished=await self.wait(run,{'done'})
        self.assertEqual(finished['motion_first_reuse_shots'],[])
        self.assertEqual(sum(k=='image' for k,_ in self.backend_calls),2)
        self.assertEqual(sum(k=='video' for k,_ in self.backend_calls),4)
        self.assertEqual(self.audience_count,2)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_motion_rework_second_rejection_escalates_full_first_frame(self):
        self.motion_rejects=2
        await self.post('/api/autopilot/config',{'limits':{'max_revisions':2}})
        run=await self.wait(await self.create(motion_first_reuse=True),{'awaiting_confirmation'})
        await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
        finished=await self.wait(run,{'done'})
        self.assertEqual(finished['revision'],2)
        self.assertEqual(finished['motion_first_reuse_shots'],[])
        first=[r[2] for r in self.backend_detail if r[0]=='video' and r[1]==finished['shot_map']['S1']]
        self.assertEqual(len(first),3)
        self.assertEqual(first[0],first[1])
        self.assertNotEqual(first[1],first[2])
        self.assertEqual(self.audience_count,3)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_motion_rework_prompt_change_uses_full_regeneration(self):
        self.motion_rejects=1;self.motion_change_prompt=True
        run=await self.wait(await self.create(motion_first_reuse=True),{'awaiting_confirmation'})
        await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
        finished=await self.wait(run,{'done'})
        self.assertEqual(finished['motion_first_reuse_shots'],[])
        first=[r[2] for r in self.backend_detail if r[0]=='video' and r[1]==finished['shot_map']['S1']]
        self.assertNotEqual(first[0],first[1])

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
        for role in ('director-plan','director-final','audience'):
            self.assertEqual(self.contexts[role]['public_experiences'],finished['public_experiences'])
        self.assertEqual(len(finished['public_experiences']),3)
        self.assertNotIn('plan',self.contexts['audience'])
        self.assertNotIn('director',self.contexts['audience'])
        self.assertNotIn('groups',self.contexts['audience'])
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

    async def test_public_experience_is_disclosed_frozen_and_can_be_disabled(self):
        r=await self.client.get('/api/autopilot/experience?case=0')
        self.assertEqual(r.status,200)
        info=await r.json();self.assertEqual(info['video_count'],2476)
        self.assertTrue(info['enabled']);self.assertEqual(info['case']['id'],'0')
        bad=await self.client.get('/api/autopilot/experience?case=999');self.assertEqual(bad.status,400)
        run=await self.wait(await self.create(),{'awaiting_confirmation'})
        self.assertFalse(run.get('public_experiences'))
        r=await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
        selected=(await r.json())['public_experiences']
        self.assertEqual(len(selected),3)
        self.assertTrue(all(x['scope']=='public-reference' for x in selected))
        await self.post(self.route(run)+'/cancel',{});await self.wait(run,{'cancelled'})
        r=await self.client.get(f"/api/projects/{self.source['id']}/autopilot/memory")
        self.assertEqual(await r.json(),[])
        await self.post('/api/autopilot/config',{'public_experience':False})
        frozen=await (await self.client.get(self.route(run))).json()
        self.assertEqual(frozen['run']['public_experiences'],selected)
        other=await self.wait(await self.create(),{'awaiting_confirmation'})
        r=await self.post(self.route(other)+'/confirm',dict(version=other['brief_version'],brief=other['brief']))
        self.assertEqual((await r.json())['public_experiences'],[])
        await self.post(self.route(other)+'/cancel',{});await self.wait(other,{'cancelled'})
        self.assertFalse(self.backend_calls)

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
    async def test_opt_in_hybrid_renders_still_and_escalates_on_visual_rework(self):
        self.hybrid=True
        self.reject_first=True
        run=await self.wait(await self.create(hybrid_render=True),{'awaiting_confirmation'})
        await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
        finished=await self.wait(run,{'done'})
        s1,s2=finished['shot_map']['S1'],finished['shot_map']['S2']
        self.assertEqual(self.backend_calls,[('image',s1),('image',s2),('video',s2),('image',s1),('video',s1)])
        self.assertEqual(finished['plan']['shots'][0]['render_mode'],'video')
        self.assertEqual(finished['reports'][0]['technical']['shots'][0]['render_mode'],'still')
        self.assertTrue(finished['reports'][1]['passed'])
        jobs=await (await self.client.get('/api/jobs')).json()
        still=next(j for j in jobs if j['kind']=='still_render')
        self.assertEqual(still['performance']['renderer'],'cpu_still')
        self.assertEqual(still['state'],'done')

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_hybrid_opt_in_reduces_gpu_jobs_without_reducing_review(self):
        self.hybrid=True
        run=await self.wait(await self.create(hybrid_render=True),{'awaiting_confirmation'})
        await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
        finished=await self.wait(run,{'done'})
        self.assertEqual(finished['usage']['generations'],3)
        if os.environ.get('JINGLIU_BATCH_EVIDENCE') == '1':
            self.assertEqual(finished['reports'][0]['technical']['frame_extraction'], 'batch_cfr_lossless')
        self.assertEqual(self.audience_count,1)
        self.assertTrue(finished['reports'][0]['passed'])

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_opt_in_quick_preview_uses_existing_asset_without_h3_sketch(self):
        self.reference_reuse=True
        run=await self.wait(await self.create(reuse_reference=True),{'awaiting_confirmation'})
        await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
        finished=await self.wait(run,{'done'})
        self.assertEqual([kind for kind,_ in self.backend_calls],['video','video'])
        self.assertEqual(finished['usage']['generations'],2)
        self.assertTrue(finished['reports'][0]['passed'])
        self.assertEqual(self.audience_count,1)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_quick_preview_visual_rework_generates_new_first_frame(self):
        self.reference_reuse=True;self.reject_first=True
        run=await self.wait(await self.create(reuse_reference=True),{'awaiting_confirmation'})
        await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
        finished=await self.wait(run,{'done'})
        s1,s2=finished['shot_map']['S1'],finished['shot_map']['S2']
        self.assertEqual(self.backend_calls,[('video',s1),('video',s2),('image',s1),('video',s1)])

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_native_scheduler_batches_cut_frames_before_videos(self):
        async def native_fixture(comfy,*args):
            return await comfy.video(*args)
        with patch.dict(os.environ,{'JINGLIU_IMAGE_CHECKPOINT':'fixture.safetensors'}), patch('engine.ComfyEngine.sketch',native_fixture):
            run=await self.wait(await self.create(),{'awaiting_confirmation'})
            await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
            finished=await self.wait(run,{'done'})
        s1,s2=finished['shot_map']['S1'],finished['shot_map']['S2']
        self.assertEqual(self.backend_calls,[('image',s1),('image',s2),('video',s1),('video',s2)])

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_native_scheduler_keeps_match_frame_dependency(self):
        self.use_match=True
        async def native_fixture(comfy,*args):
            return await comfy.video(*args)
        with patch.dict(os.environ,{'JINGLIU_IMAGE_CHECKPOINT':'fixture.safetensors'}), patch('engine.ComfyEngine.sketch',native_fixture):
            run=await self.wait(await self.create(),{'awaiting_confirmation'})
            await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
            finished=await self.wait(run,{'done'})
        s1,s2=finished['shot_map']['S1'],finished['shot_map']['S2']
        self.assertEqual(self.backend_calls,[('image',s1),('video',s1),('video',s2)])

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_impossible_tts_stops_before_any_gpu_job(self):
        import engine
        self.dialogue=True
        calls=[]
        async def long_tone(words,voice,path):
            calls.append(words)
            await engine.command('ffmpeg','-v','error','-y','-f','lavfi','-i','sine=frequency=440:duration=8',
                                 '-ar','16000','-c:a','pcm_s16le',path)
        with patch('engine.synthesize',long_tone):
            run=await self.wait(await self.create(audio='tts'),{'awaiting_confirmation'})
            await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
            stopped=await self.wait(run,{'needs_attention'})
        self.assertIn('台词太长',stopped['message'])
        self.assertFalse(self.backend_calls)
        self.assertEqual(stopped['usage']['generations'],0)
        self.assertEqual(len(calls),1)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_tts_only_rework_reuses_real_video_and_runs_review_again(self):
        import engine
        self.dialogue=True;self.audio_rework=True
        synthesized=[]
        async def tone(words,voice,path):
            synthesized.append(words)
            frequency=660 if '新的信号' in words else 440
            await engine.command('ffmpeg','-v','error','-y','-f','lavfi','-i',f'sine=frequency={frequency}:duration=0.6',
                                 '-ar','16000','-c:a','pcm_s16le',path)
        with patch('engine.synthesize',tone):
            run=await self.wait(await self.create(audio='tts'),{'awaiting_confirmation'})
            await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
            finished=await self.wait(run,{'done'})
        self.assertEqual(finished['revision'],1)
        self.assertEqual(finished['audio_only_shots'],['S1'])
        self.assertEqual(finished['dirty_shots'],[])
        self.assertEqual(sum(kind=='video' for kind,_ in self.backend_calls),2)
        self.assertEqual(sum(kind=='image' for kind,_ in self.backend_calls),2)
        self.assertEqual(self.audience_count,2)
        self.assertFalse(finished['reports'][0]['passed'])
        self.assertTrue(finished['reports'][1]['passed'])
        technical=finished['reports'][1]['technical']
        self.assertEqual(technical['shots'][0]['speech']['expected'],'新的信号')
        self.assertEqual(technical['shots'][0]['speech']['heard'],'新的信号')
        self.assertEqual(technical['shots'][1]['speech']['expected'],'你好信号')
        jobs=await (await self.client.get('/api/jobs')).json()
        exports=[job for job in jobs if job['kind']=='export']
        self.assertEqual(len(exports),2)
        final_job=next(job for job in exports if job['id']==finished['delivery']['job_id'])
        self.assertEqual(final_job['performance']['clip_cache_hits'],2)
        self.assertEqual(final_job['performance']['speech_cache_hits'],2)
        self.assertEqual(synthesized,['你好信号','新的信号','你好信号'])

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_technical_first_retake_skips_failed_visual_review_and_preserves_dialogue(self):
        import engine
        self.dialogue=True;self.technical_retry=True;self.delayed_vision=True
        take=[]
        async def tone(words,voice,path):
            take.append(words)
            await engine.command('ffmpeg','-v','error','-y','-f','lavfi','-i',
                f'sine=frequency={440+110*len(take)}:duration=0.6','-ar','16000','-c:a','pcm_s16le',path)
        with patch('engine.synthesize',tone):
            run=await self.wait(await self.create(audio='tts',technical_first=True),{'awaiting_confirmation'})
            await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
            finished=await self.wait(run,{'done'})
        self.assertEqual(finished['revision'],1)
        self.assertEqual(finished['audio_only_shots'],['S1'])
        self.assertEqual(finished['dirty_shots'],[])
        self.assertEqual(finished['speech_tokens'][finished['shot_map']['S1']],finished['id']+'/revision-1')
        self.assertEqual(finished['speech_tokens'][finished['shot_map']['S2']],finished['id']+'/revision-0')
        self.assertEqual(len(take),2)
        self.assertEqual(len(self.backend_calls),4)
        self.assertEqual(self.calls.count('sound'),1)
        self.assertEqual(self.audience_count,1)
        self.assertFalse(finished['reports'][0]['passed'])
        self.assertIsNone(finished['reports'][0]['audience'])
        self.assertEqual(finished['reports'][0]['technical']['technical_issues'][0]['shot_ids'],['S1'])
        self.assertTrue(finished['reports'][1]['passed'])
        self.assertTrue(all(s['dialogue']=='旁白：你好信号' for s in finished['plan']['shots']))
        self.assertEqual(len(self.vision_done),7)
        self.assertLessEqual(self.vision_max,3)
        self.assertTrue(self.director_overlap)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_technical_first_never_delivers_persistently_rejected_candidate(self):
        import engine
        self.dialogue=True;self.heard='完全不符的语音'
        await self.post('/api/autopilot/config',{'limits':{'max_revisions':1}})
        async def tone(words,voice,path):
            await engine.command('ffmpeg','-v','error','-y','-f','lavfi','-i','sine=frequency=440:duration=0.6',
                                 '-ar','16000','-c:a','pcm_s16le',path)
        with patch('engine.synthesize',tone):
            run=await self.wait(await self.create(audio='tts',technical_first=True),{'awaiting_confirmation'})
            await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
            finished=await self.wait(run,{'needs_attention'})
        self.assertEqual(finished['revision'],1)
        self.assertEqual(len(self.backend_calls),4)
        self.assertEqual(self.audience_count,0)
        self.assertNotIn('delivery',finished)
        self.assertTrue(finished['review_exhausted'])

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_technical_first_silence_skips_asr_and_vision(self):
        import engine
        self.dialogue=True
        async def silence(words,voice,path):
            await engine.command('ffmpeg','-v','error','-y','-f','lavfi','-i','anullsrc=r=16000:cl=mono',
                                 '-t','0.6','-c:a','pcm_s16le',path)
        await self.post('/api/autopilot/config',{'limits':{'max_revisions':0}})
        with patch('engine.synthesize',silence):
            run=await self.wait(await self.create(audio='tts',technical_first=True),{'awaiting_confirmation'})
            await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
            finished=await self.wait(run,{'needs_attention'})
        self.assertEqual(self.asr_calls,0)
        self.assertEqual(self.audience_count,0)
        self.assertNotIn('delivery',finished)
        self.assertIsNone(finished['reports'][0]['technical']['shots'][0]['speech']['heard'])

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_explicit_scene_number_mismatch_rejects_high_similarity(self):
        import engine
        self.dialogue=True
        self.dialogue_text='镜流切到 Scene 2，信号已确认'
        self.heard='镜流切到 Scene 3，信号已确认'
        await self.post('/api/autopilot/config',{'limits':{'max_revisions':0}})
        async def tone(words,voice,path):
            await engine.command('ffmpeg','-v','error','-y','-f','lavfi','-i','sine=frequency=440:duration=0.6',
                                 '-ar','16000','-c:a','pcm_s16le',path)
        with patch('engine.synthesize',tone):
            run=await self.wait(await self.create(audio='tts',technical_first=True),{'awaiting_confirmation'})
            await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
            stopped=await self.wait(run,{'needs_attention'})
        tech=stopped['reports'][0]['technical']
        self.assertGreater(tech['shots'][0]['speech']['similarity'],.90)
        self.assertFalse(tech['passed'])
        self.assertEqual(tech['shots'][0]['speech']['critical_ids'],{'expected':[['scene',2]],'heard':[['scene',3]]})
        self.assertEqual(self.audience_count,0)
        self.assertNotIn('delivery',stopped)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_technical_first_rebuilds_only_export_for_corrupt_subtitles(self):
        import engine
        self.dialogue=True
        original=engine.encode
        exports=[];takes=[]
        async def tone(words,voice,path):
            takes.append(words)
            await engine.command('ffmpeg','-v','error','-y','-f','lavfi','-i','sine=frequency=440:duration=0.6',
                                 '-ar','16000','-c:a','pcm_s16le',path)
        async def encode(folder,project,job,update):
            relative=await original(folder,project,job,update)
            exports.append(relative)
            if len(exports)==1:
                (folder/relative).with_suffix('.srt').write_text('1\n00:00:01,100 --> 00:00:01,700\n你好信号\n',encoding='utf-8')
            return relative
        with patch('engine.synthesize',tone),patch('engine.encode',encode):
            run=await self.wait(await self.create(audio='tts',technical_first=True),{'awaiting_confirmation'})
            await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
            finished=await self.wait(run,{'done'})
        self.assertEqual(finished['revision'],1)
        self.assertEqual(len(exports),2)
        self.assertEqual(len(takes),1)
        self.assertEqual(len(self.backend_calls),4)
        self.assertEqual(self.audience_count,1)
        self.assertEqual(finished['dirty_shots'],[])
        self.assertTrue(finished['reports'][0]['technical']['technical_issues'][0]['export_repair'])
        self.assertTrue(finished['reports'][1]['passed'])

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_exact_review_evidence_resume_and_mutation(self):
        import engine
        from autopilot import media
        import studio
        from unittest.mock import Mock, AsyncMock
        run=await self.wait(await self.create(),{'awaiting_confirmation'})
        await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
        finished=await self.wait(run,{'done'})
        st=studio.Studio(self.data); store=Store(st.data)
        try:
            agent=Mock()
            with patch('engine.probe',AsyncMock(side_effect=AssertionError('cache should not probe'))):
                metrics,sheets=await media.evidence(st,store,finished,agent)
            self.assertEqual(metrics,finished['reports'][0]['technical'])
            self.assertTrue(sheets)
            original=sheets[0].read_bytes()
            sheets[0].write_bytes(b'corrupted evidence')
            second,second_sheets=await media.evidence(st,store,finished,agent)
            self.assertTrue(second['passed'])
            self.assertNotEqual(second_sheets[0].read_bytes(),b'corrupted evidence')
            self.assertEqual(second['media_sha256'],metrics['media_sha256'])
            project=st.project(finished['project_id'])
            video=st.media_file(project,finished['export']['file'],{'.mp4'})
            before=await media.evidence_identity(st,project,finished,video)
            video.with_suffix('.timeline.json').write_text('{}',encoding='utf-8')
            after=await media.evidence_identity(st,project,finished,video)
            self.assertNotEqual(before,after)
        finally:
            store.close()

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

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_worker_model_is_optional_and_rejected_proposal_escalates(self):
        self.worker_reject=True
        response=await self.post('/api/autopilot/config',{'text':{'worker_model':'fixture-small',
            'worker_input_price':.01,'worker_output_price':.02}})
        self.assertEqual(response.status,200)
        run=await self.wait(await self.create(),{'awaiting_confirmation'})
        await self.post(self.route(run)+'/confirm',dict(version=run['brief_version'],brief=run['brief']))
        finished=await self.wait(run,{'done'})
        self.assertEqual([model for role,model in self.models_seen if role=='camera'],['fixture-small','fixture'])
        self.assertEqual([model for role,model in self.models_seen if role=='camera-supervisor'],['fixture','fixture'])
        for role in ('writer','scene','continuity','sound'):
            self.assertIn((role,'fixture-small'),self.models_seen)
        for role in ('director-plan','director-reconcile','director-final','audience','expander'):
            self.assertIn((role,'fixture'),self.models_seen)
        self.assertTrue(finished['reports'][0]['passed'])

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

    async def reference_video(self, suffix='mp4', audio=False):
        import engine
        from aiohttp import FormData
        target=self.data/('reference.'+suffix)
        sound=['-f','lavfi','-i','sine=frequency=440:duration=1'] if audio else []
        audio_args=['-map','0:v','-map','1:a','-c:a','aac'] if audio else ['-an']
        await engine.command('ffmpeg','-v','error','-y','-loop','1','-i',ROOT/'studio/demo/robot.png',*sound,
            '-t','1','-vf','scale=160:160',*audio_args,'-threads','1','-c:v','libx264','-pix_fmt','yuv420p',target)
        form=FormData();form.add_field('file',target.read_bytes(),filename=target.name,content_type='video/mp4')
        response=await self.client.post(f"/api/projects/{self.source['id']}/upload",data=form,headers=self.headers)
        self.assertEqual(response.status,200)
        return (await response.json())['file']

    async def learn_video(self, file, scope='project', transcribe=False):
        response=await self.post(f"/api/projects/{self.source['id']}/autopilot/learning",dict(topic='科普',scope=scope,
            sources=[dict(file=file,name='真实媒体测试样片',provenance='本机生成的测试样片')],transcribe_audio=transcribe))
        self.assertEqual(response.status,200)
        return await response.json()

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_reference_video_is_really_measured_learned_and_deduplicated(self):
        file=await self.reference_video()
        run=await self.wait(await self.learn_video(file),{'done'})
        self.assertFalse(self.backend_calls)
        self.assertEqual(run['usage']['generations'],0)
        memories=await (await self.client.get(f"/api/projects/{self.source['id']}/autopilot/memory")).json()
        self.assertEqual(len(memories),1)
        record=memories[0]['content']
        self.assertEqual(record['origin'],'reviewed-local-video')
        self.assertEqual(len(record['media_sha256']),64)
        self.assertIsNone(record['scores']['audio_visual'])
        self.assertEqual(len(record['observations']),2)
        self.assertTrue((self.data/'projects'/self.source['id']/'autopilot'/run['id']/'revision-0/evidence/metrics.json').is_file())
        await self.wait(await self.learn_video(file),{'done'})
        memories=await (await self.client.get(f"/api/projects/{self.source['id']}/autopilot/memory")).json()
        self.assertEqual(len(memories),1)
        production=await (await self.client.get(f"/api/projects/{self.source['id']}/autopilot/runs")).json()
        self.assertEqual(production,[])
        second_file=await self.reference_video()
        before=self.calls.count('audience-learning')
        response=await self.post(f"/api/projects/{self.source['id']}/autopilot/learning",dict(topic='科普',transcribe_audio=False,
            sources=[dict(file=f,name='重复样片',provenance='测试原始文件') for f in (file,second_file)]))
        self.assertEqual(response.status,200)
        duplicate=await self.wait(await response.json(),{'done'})
        self.assertEqual(duplicate['next_source'],2);self.assertEqual(len(duplicate['learned']),1)
        self.assertEqual(self.calls.count('audience-learning')-before,1)
        after=await (await self.client.get(f"/api/projects/{self.source['id']}")).json()
        self.assertEqual(after,self.source)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_invalid_observation_time_never_becomes_viewing_memory(self):
        self.invalid_learning=True
        run=await self.wait(await self.learn_video(await self.reference_video()),{'needs_attention'})
        self.assertEqual(run['next_source'],0)
        memories=await (await self.client.get(f"/api/projects/{self.source['id']}/autopilot/memory")).json()
        self.assertEqual(memories,[])

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_learning_budget_resume_and_coverage_are_truthful(self):
        from aiohttp.test_utils import TestClient, TestServer
        import studio
        await self.post('/api/autopilot/config',{'limits':{'max_tokens':1000}})
        job=await self.wait(await self.learn_video(await self.reference_video()),{'needs_attention'})
        self.assertEqual(job['usage']['calls'],0)
        folder=self.data/'projects'/job['project_id']/'autopilot'/job['id']
        self.assertTrue((folder/'learning.json').is_file());self.assertFalse((folder/'run.json').exists())
        await self.client.close()
        self.app=studio.app_for(self.data);self.client=TestClient(TestServer(self.app));await self.client.start_server()
        await self.post('/api/autopilot/config',{'limits':{'max_tokens':1000000}})
        response=await self.post(self.route(job)+'/resume',{});self.assertEqual(response.status,200)
        done=await self.wait(job,{'done'})
        self.assertEqual(done['next_source'],1)
        self.assertNotIn('delivery',done)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
    async def test_reference_audio_really_reaches_asr(self):
        file=await self.reference_video(audio=True)
        run=await self.wait(await self.learn_video(file,transcribe=True),{'done'})
        self.assertEqual(self.asr_calls,1)
        memories=await (await self.client.get(f"/api/projects/{self.source['id']}/autopilot/memory")).json()
        self.assertTrue(memories[0]['content']['transcript_available'])
        self.assertEqual(memories[0]['content']['scores']['audio_visual'],92)

    async def test_experience_retrieval_respects_private_scope_and_uses_genre(self):
        pid=self.source['id'];other='f'*32
        private=dict(scope='project',kind='viewing',topic='秘密',name='private',content=dict(source='notes',genre='动画',lessons='private content'))
        shared=dict(scope='global',kind='viewing',topic='旅行',name='public',content=dict(source='notes',genre='动画',lessons='跨主题的动画经验'))
        await self.post(f'/api/projects/{pid}/autopilot/memory',dict(items=[private,shared]))
        store=Store(self.data)
        self.assertEqual([x['name'] for x in store.experiences(other,'科普','动画')],['public'])
        self.assertEqual([x['name'] for x in store.experiences(pid,'科普','动画')],['public'])
        self.assertIn('private',[x['name'] for x in store.experiences(pid,'秘密','动画')])
        store.close()
