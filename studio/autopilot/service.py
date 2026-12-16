"""Durable director, specialist collaboration, production and independent gates."""
import asyncio
import copy
import hashlib
import json
import math
import os
import shutil
import time
import uuid
from aiohttp import web
from PIL import Image
from pathlib import Path

import engine
import image_backend
from . import contracts as c
from .config import Config
from .models import Agents, BudgetExceeded, PreparedImages
from .store import Store, write, identifier
from . import media

ACTIVE = {'expanding', 'planning', 'producing', 'reviewing', 'reworking', 'learning', 'cancelling'}


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()



def free_end_allowed(run, spec):
    """An opt-in must not override a frozen explicit looping/end requirement."""
    if not run['options'].get('free_end_frame'):
        return False
    text = '\n'.join([r['text'] for r in run['brief']['requirements']] +
                     [spec.get(k,'') for k in ('visual','prompt','camera','continuity')]).casefold()
    return not any(token in text for token in ('首尾一致', '首尾相同','无缝循环','循环播放','回到首帧','回到起点',
                                               'seamless loop','looping','return to the first frame','same first and last'))


async def collaborate(*coroutines):
    tasks = [asyncio.create_task(coro) for coro in coroutines]
    try:
        return await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


class Production:
    def __init__(self, studio):
        self.studio = studio
        self.store = Store(studio.data)
        self.config = Config(self.store.root)
        self.tasks, self.live = {}, {}
        for run in self.store.runs():
            if run['state'] in ACTIVE:
                run.update(state='interrupted', message='工作台已重启。点击继续，将复用已保存的方案、模型交付与生成任务。')
                self.store.save(run)
            self.live[run['id']] = run

    def busy(self, project):
        return any(r['project_id'] == project and r.get('kind') != 'learning' and
                   r['state'] not in ('done', 'cancelled') for r in self.live.values())

    def runs(self, project):
        self.studio.project(project)
        return [r for r in self.store.runs() if r.get('kind') != 'learning' and project in (r['project_id'], r['source_project_id'])]

    def learning_jobs(self, project):
        self.studio.project(project)
        return [r for r in self.store.runs(project) if r.get('kind') == 'learning'][:100]

    def learn(self, project_id, body):
        project = self.studio.project(project_id)
        if any(r['project_id'] == project_id and r.get('kind') == 'learning' and r['state'] in ACTIVE for r in self.live.values()):
            raise ValueError('此项目已有正在运行的观看批次，请等待或停止后再开始。')
        topic = c.text(body.get('topic'), '观看主题', 120)
        scope = body.get('scope', 'project')
        if scope not in ('project', 'global'):
            raise ValueError('观看记录范围无效。')
        sources = body.get('sources')
        if not isinstance(sources, list) or not 1 <= len(sources) <= 20:
            raise ValueError('每批可实际审阅1–20段已上传的参考视频。')
        checked, seen = [], set()
        for item in sources:
            c.object_value(item)
            relative = c.text(item.get('file'), '视频路径', 200)
            self.studio.media_file(project, relative, {'.mp4', '.mov', '.mkv', '.webm'})
            if relative in seen:
                raise ValueError('同一观看批次不能重复包含同一文件。')
            seen.add(relative)
            checked.append(dict(file=relative, name=c.text(item.get('name'), '作品名称', 100),
                                provenance=c.text(item.get('provenance'), '实际来源', 1000)))
        run = dict(id=uuid.uuid4().hex, project_id=project_id, source_project_id=project_id, kind='learning',
                   created=time.time(), state='learning', phase='learn', topic=topic, scope=scope,
                   idea='参考视频观看学习', sources=checked, next_source=0, learned=[], assets=[], memory=[],
                   reports=[], revision=0, event_count=0, transcribe_audio=body.get('transcribe_audio', True) is True,
                   limits=copy.deepcopy(self.config.value['limits']),
                   providers={k: copy.deepcopy(self.config.value[k]) for k in ('text', 'vision', 'asr')},
                   usage=dict(calls=0, tokens=0, cost_usd=0.0, generations=0), message='准备实际审阅参考视频')
        self.store.save(run)
        self.store.event(run, 'user', 'audience', 'learning_requested', {'count': len(checked), 'scope': scope, 'topic': topic})
        self.launch(run)
        return run

    def get(self, project, run_id):
        run = self.live.get(run_id) or self.store.get(project, run_id)
        if run['project_id'] != project:
            raise ValueError('任务不属于此项目。')
        return run

    def launch(self, run):
        if run['id'] in self.tasks and not self.tasks[run['id']].done():
            raise ValueError('此创作任务正在执行。')
        self.live[run['id']] = run
        self.tasks[run['id']] = asyncio.create_task(self.drive(run))

    def options(self, body):
        target = c.number(body.get('seconds', 30), 2, 120)
        target = round(target * 24) / 24
        count = body.get('shot_count', max(1, math.ceil(target / 6)))
        if type(count) is not int or not 1 <= count <= 12 or not count * .5 <= target <= count * 12:
            raise ValueError('须为 1–12 镜，每镜0.5–12秒，总时长2–120秒。')
        audio = body.get('audio', 'tts')
        if audio not in ('tts', 'silent'):
            raise ValueError('自动制作声音模式须为 tts 或 silent。')
        quality = body.get('quality', 'normal')
        if quality not in ('quick', 'normal', 'detail'):
            raise ValueError('生成规格无效。')
        reuse_reference = body.get('reuse_reference', False)
        if type(reuse_reference) is not bool or reuse_reference and quality != 'quick':
            raise ValueError('现有参考图直用仅限明确开启的快速试拍。')
        hybrid_render = body.get('hybrid_render', False)
        omit_h3_audio = body.get('omit_h3_audio', False)
        technical_first = body.get('technical_first', False)
        free_end_frame = body.get('free_end_frame', False)
        motion_first_reuse = body.get('motion_first_reuse', False)
        if any(type(v) is not bool for v in (hybrid_render, omit_h3_audio, technical_first, free_end_frame, motion_first_reuse)):
            raise ValueError('渲染优化选项须为布尔值。')
        threshold = c.number(body.get('threshold', 80), 60, 100)
        voice = body.get('voice', 'local-zh-female')
        import engine
        if voice not in engine.VOICES:
            raise ValueError('声线无效。')
        return dict(seconds=target, shot_count=count, audio=audio, quality=quality,
                    threshold=threshold, voice=voice, subtitles=body.get('subtitles', True) is True, reuse_reference=reuse_reference, hybrid_render=hybrid_render, omit_h3_audio=omit_h3_audio, technical_first=technical_first, free_end_frame=free_end_frame, motion_first_reuse=motion_first_reuse)

    def create(self, source_id, body):
        source = self.studio.project(source_id)
        idea = c.text(body.get('idea'), '创意', 6000)
        topic = c.text(body.get('topic', '其他'), '主题', 120)
        opts = self.options(body)
        selected = body.get('asset_ids', [a['id'] for a in source['assets']])
        if not isinstance(selected, list) or not set(selected) <= {a['id'] for a in source['assets']}:
            raise ValueError('选择的参考素材无效。')
        memory = self.store.context(source_id, topic, body.get('inherit_style', ''))
        if body.get('inherit_project_memory') is not True:
            memory = [m for m in memory if m['scope'] == 'global' or m['kind'] == 'style']
        child = self.studio.new(source['name'][:65] + ' · AI 创作', source['aspect'])
        for original in source['assets']:
            if original['id'] not in selected:
                continue
            asset = copy.deepcopy(original)
            if asset.get('image'):
                src = self.studio.media_file(source, asset['image'], {'.png', '.jpg', '.jpeg', '.webp'})
                shutil.copyfile(src, self.studio.folder(child['id']) / asset['image'])
            child['assets'].append(asset)
        # A promoted style owns copies of canonical references. Merely importing
        # JSON cannot name arbitrary sibling-project files or acquire those assets.
        for memory_item in memory:
            if memory_item['kind'] != 'style':
                continue
            bundle = self.store.root / 'styles' / identifier(memory_item['id'])
            manifest = bundle / 'references.json'
            if not manifest.is_file():
                continue
            for asset in json.loads(manifest.read_text(encoding='utf-8')):
                relative = asset['image']
                if not __import__('re').fullmatch(r'assets/[a-f0-9]{32}\.(png|jpg|jpeg|webp)', relative):
                    raise ValueError('风格包图片路径无效。')
                original = bundle / Path(relative).name
                if original.is_symlink() or not original.is_file() or hashlib.sha256(original.read_bytes()).hexdigest() != asset['sha256']:
                    raise ValueError('风格包参考图缺失或校验失败。')
                if not any(a['id'] == asset['id'] for a in child['assets']):
                    shutil.copyfile(original, self.studio.folder(child['id']) / relative)
                    child['assets'].append({k: asset[k] for k in ('id', 'name', 'kind', 'prompt', 'voice', 'image')})
        self.studio.save(child)
        run = dict(id=uuid.uuid4().hex, project_id=child['id'], source_project_id=source_id,
                   created=time.time(), state='expanding', phase='expand', message='正在拓展创意',
                   idea=idea, topic=topic, options=opts, memory=memory, assets=copy.deepcopy(child['assets']),
                   aspect=child['aspect'], limits=copy.deepcopy(self.config.value['limits']),
                   inherit_project_memory=body.get('inherit_project_memory', False) is True,
                   providers={k: copy.deepcopy(self.config.value[k]) for k in ('text', 'vision', 'asr')},
                   usage=dict(calls=0, tokens=0, cost_usd=0.0, generations=0), revision=0,
                   job_map={}, shot_map={}, asset_map={}, reports=[], event_count=0)
        self.store.save(run)
        self.store.event(run, 'user', 'expander', 'idea', {'idea': idea, 'topic': topic})
        self.launch(run)
        return run

    def save_style(self, run, scope, name):
        if run['state'] != 'done':
            raise ValueError('只有审阅通过的作品可以发布风格包。')
        project = self.studio.project(run['project_id'])
        content = dict(style_bible=run['plan']['style_bible'], genre=run['brief']['genre'],
                       origin_run=run['id'], characters=[dict(name=a['name'], prompt=a['prompt'], voice=a['voice'])
                       for a in project['assets'] if a['kind'] == 'character'])
        item = self.store.remember(scope, run['project_id'], run['topic'], 'style', name, content)
        bundle = self.store.root / 'styles' / item['id']
        bundle.mkdir(parents=True, exist_ok=True)
        references = []
        for asset in project['assets']:
            if not asset['image']:
                continue
            source = self.studio.media_file(project, asset['image'], {'.png', '.jpg', '.jpeg', '.webp'})
            target = bundle / Path(asset['image']).name
            shutil.copyfile(source, target)
            references.append(dict(asset, sha256=hashlib.sha256(target.read_bytes()).hexdigest()))
        write(bundle / 'references.json', references)
        return item

    def confirm(self, project, run_id, body):
        run = self.get(project, run_id)
        if run['state'] != 'awaiting_confirmation':
            raise ValueError('请等待创意拓展完成；已确认需求不能被覆盖。')
        if body.get('version') != run['brief_version']:
            raise ValueError('需求版本已变更，请刷新后确认。')
        brief = c.brief(body.get('brief', run['brief']))
        brief['topic'] = run['topic']
        experience_project = run['source_project_id'] if run.get('inherit_project_memory') else project
        run['experiences'] = self.store.experiences(experience_project, run['topic'], brief['genre'], brief['summary'])
        from . import public_corpus
        query = '\n'.join([brief['summary'], brief['style']] + [r['text'] for r in brief['requirements']])
        run['public_experiences'] = public_corpus.retrieve(query, brief['genre']) if self.config.value['public_experience'] else []
        run.update(brief=brief, confirmed_at=time.time(), confirmed_hash=fingerprint(brief),
                   phase='plan', state='planning', message='需求已确认，总导演开始拆解')
        # A frozen copy is the final acceptance contract; every later gate uses it.
        write(self.store.folder(project, run_id) / 'confirmed-brief.json', brief)
        self.store.save(run)
        self.store.event(run, 'user', 'director', 'confirmed', {'hash': run['confirmed_hash'], 'requirements': brief['requirements']})
        self.launch(run)
        return run

    def resume(self, project, run_id):
        run = self.get(project, run_id)
        if run['state'] not in ('interrupted', 'needs_attention'):
            raise ValueError('只有中断或需要处理的任务可以继续。')
        if run.get('review_exhausted'):
            raise ValueError('已达到审阅返工上限，请根据反馈新建任务，避免无限重做。')
        run['limits'] = copy.deepcopy(self.config.value['limits'])
        run['providers'] = {k: copy.deepcopy(self.config.value[k]) for k in ('text', 'vision', 'asr')}
        run.update(state='expanding' if run['phase'] == 'expand' else 'planning', cancel_requested=False)
        self.store.save(run)
        self.launch(run)
        return run

    def cancel(self, project, run_id):
        run = self.get(project, run_id)
        if run['state'] in ('done', 'cancelled'):
            raise ValueError('任务已经结束。')
        run['cancel_requested'] = True
        if run['id'] in self.tasks and not self.tasks[run['id']].done():
            run.update(state='cancelling', message='正在停止分发；已运行的本地镜头完成后停止。')
        else:
            run.update(state='cancelled', message='已取消')
        self.store.save(run)
        return run

    async def drive(self, run):
        agents = Agents(self.studio.session, self.config, self.store, run)
        try:
            if run.get('kind') == 'learning':
                from .learning import watch
                await watch(self, run, agents)
                return
            if run['phase'] == 'expand':
                result = await agents.call('expander', c.BRIEF_PROMPT, dict(idea=run['idea'], options=run['options'],
                    aspect=run['aspect'], assets=run['assets'], memory=run['memory'], genres=c.GENRES), c.brief)
                result['topic'] = run['topic']
                run.update(brief=result, brief_version=fingerprint(result), state='awaiting_confirmation',
                           message='请阅读、修改并确认完整想法，确认前不会开始生成视频。')
                self.store.save(run)
                return
            frozen = json.loads((self.store.folder(run['project_id'], run['id']) / 'confirmed-brief.json').read_text(encoding='utf-8'))
            if fingerprint(frozen) != run['confirmed_hash'] or fingerprint(run['brief']) != run['confirmed_hash']:
                raise ValueError('冻结需求校验失败，停止执行。')
            while True:
                agents.check()
                if run['phase'] == 'plan':
                    await self.plan(run, agents)
                    run['phase'] = 'produce'
                    self.store.save(run)
                if run['phase'] == 'produce':
                    run.update(state='producing', message=f"正在制作第 {run['revision']+1} 版；本地模型串行执行")
                    self.store.save(run)
                    await self.produce(run, agents)
                    run['phase'] = 'review'
                    self.store.save(run)
                if run['phase'] == 'review':
                    run.update(state='reviewing', message='正在检测成片，导演与独立观众分别审阅')
                    self.store.save(run)
                    passed, issues = await self.review(run, agents)
                    if passed:
                        run.update(state='done', phase='done', message='技术检测、分工评估、导演需求核对及独立观众审阅全部通过。',
                                   delivery=copy.deepcopy(run['export']))
                        self.store.save(run)
                        self.store.remember('project', run['project_id'], run['topic'], 'viewing',
                            f"已审阅作品 · {run['brief']['title']}", dict(source='generated-and-reviewed',
                            run_id=run['id'], genre=run['brief']['genre'], scores=run['reports'][-1]['audience']['scores'],
                            lessons=run['reports'][-1]['audience']['summary']))
                        self.store.event(run, 'audience', 'user', 'delivered', run['delivery'])
                        return
                    run['feedback'] = issues
                    if run['revision'] >= run['limits']['max_revisions']:
                        run.update(state='needs_attention', review_exhausted=True,
                                   message='审阅仍不合格，已达到返工上限。候选视频和反馈已保留，不作为合格作品交付。')
                        self.store.save(run)
                        return
                    run['phase'] = 'rework'
                    self.store.save(run)
                if run['phase'] == 'rework':
                    await self.rework(run, agents)
                    run['phase'] = 'produce'
                    self.store.save(run)
                if run['phase'] == 'done':
                    return
        except asyncio.CancelledError:
            run.update(state='cancelled' if run.get('cancel_requested') else 'interrupted',
                       message='已停止，可保留已有结果。' if run.get('cancel_requested') else '工作台关闭，已保存检查点；重新打开后可继续。')
            self.store.save(run)
        except Exception as error:
            # Do not persist request/response headers, keys, or raw provider bodies.
            message = str(error)
            for profile in ('text', 'vision', 'asr'):
                key = self.config.key(profile)
                if key:
                    message = message.replace(key, '[已隐藏]')
            run.update(state='needs_attention', message=message[:1500] or type(error).__name__)
            self.store.event(run, 'system', 'director', 'error', {'message': run['message']})
        finally:
            self.store.save(run)

    def context(self, run):
        memory = {item['id']: item for item in run['memory'] + run.get('experiences', [])}
        return dict(brief=run['brief'], seconds=run['options']['seconds'], shot_count=run['options']['shot_count'],
                    options=run['options'], aspect=run['aspect'], assets=run['assets'], memory=list(memory.values()),
                    public_experiences=run.get('public_experiences', []))

    async def specialist(self, run, agents, role, current, feedback=None):
        context = dict(self.context(run), plan=current, feedback=feedback or [])
        system = c.ROLES[role] + '\n只返回 JSON: {"patches":[{"id":"S1","字段":"修改内容"}],"messages":["给其他岗位的明确协作提醒"]}。可修改字段仅限：' + ','.join(sorted(c.FIELDS[role]))
        if role == 'camera' and run['options'].get('motion_first_reuse') and any(
                i.get('repair_scope') == 'motion_only' for i in feedback or []):
            system += '\n明确标注 motion_only 的镜头仅适合修改 camera 中的运镜速度/轨迹；首帧构图、人物、场景、prompt 等保持原样。若实际需改其它字段，请正常修改，由系统使用完整返工。'
        for attempt in range(2):
            proposal = await agents.call(role, system, context, lambda v: c.patches(v, role, current),
                                         worker=(attempt == 0))
            # Rejected lightweight drafts are not silently accepted: use the
            # primary model for the second attempt, then the original gate.
            evaluation = await agents.call(role + '-supervisor',
                '你是此岗位的独立监督员。核对输入需求、原计划和改动的专业质量与协作一致性。'
                '只返回 JSON: {"passed":true,"issues":["具体问题"]}。有实质问题必须passed=false。',
                dict(context, proposal=proposal, specialty=c.ROLES[role]), c.gate)
            self.store.event(run, role + '-supervisor', role, 'evaluation', evaluation)
            if evaluation['passed']:
                for message in proposal['messages']:
                    self.store.event(run, role, 'team', 'message', message)
                return proposal
            context['supervisor_feedback'] = evaluation['issues']
        raise ValueError(f'{role} 岗位评估两次未通过。请检查需求或模型配置。')

    async def plan(self, run, agents):
        run.update(state='planning', message='总导演拆镜，编剧/摄影/美术并行协作')
        self.store.save(run)
        prompt = c.PLAN_PROMPT + (c.HYBRID_PROMPT if run['options'].get('hybrid_render') else '')
        current = await agents.call('director-plan', prompt, self.context(run), lambda v: c.plan(v, run))
        proposals = await collaborate(*(self.specialist(run, agents, role, current) for role in ('writer', 'camera', 'scene')))
        # Deterministic merge is deliberately not last-writer-wins: all competing
        # proposals remain visible to the director for conflict resolution.
        current = await agents.call('director-reconcile', prompt + '\n整合全部岗位建议，解决冲突，保留每项需求。',
                                    dict(self.context(run), base_plan=current, proposals=proposals), lambda v: c.plan(v, run))
        for role in ('continuity', 'sound'):
            proposal = await self.specialist(run, agents, role, current)
            current = c.plan(proposal['plan'], run)
        run['plan'] = current
        run['plan_hash'] = fingerprint(current)
        write(self.store.folder(run['project_id'], run['id']) / 'plan.json', current)
        self.store.event(run, 'director', 'team', 'plan_locked', dict(hash=run['plan_hash'],
                         tasks=[dict(owner=role, shot_ids=[s['id'] for s in current['shots']]) for role in c.ROLES]))

    async def job(self, run, agents, token, kind, **fields):
        agents.check()
        job_id = run['job_map'].get(token)
        job = self.studio.jobs.get(job_id)
        if not job:
            if kind in ('image', 'video'):
                if shutil.disk_usage(self.studio.data).free < 1024**3:
                    raise RuntimeError('工作区所在磁盘可用空间不足1GB，已停止继续生成。请先腾出空间。')
                if run['usage']['generations'] >= run['limits']['max_generations']:
                    raise BudgetExceeded('已达到本次本地生成次数上限。')
                run['usage']['generations'] += 1
            job = self.studio.enqueue(self.studio.project(run['project_id']), kind, owner_run=run['id'], **fields)
            run['job_map'][token] = job['id']
            self.store.event(run, 'director', 'jingliu', 'job', dict(id=job['id'], kind=kind, token=token))
        elif job['state'] == 'failed':
            # Only an explicit resume reaches this branch for a failed backend job.
            # Preserve prompt_id so Comfy can check an existing render first.
            if kind in ('image', 'video'):
                if run['usage']['generations'] >= run['limits']['max_generations']:
                    raise BudgetExceeded('已达到本次本地生成次数上限。')
                run['usage']['generations'] += 1
                self.store.save(run)
            job.update(state='queued', progress=0, queued_at=time.time(), message='自动创作继续检查此任务')
            self.studio.save_job(job)
            self.studio.wake.set()
        while job['state'] in ('queued', 'running'):
            if run.get('cancel_requested') and job['state'] == 'queued':
                job.update(state='cancelled', message='自动创作已取消')
                self.studio.save_job(job)
            await asyncio.sleep(.25)
        agents.check()
        if job['state'] != 'done':
            raise RuntimeError(f"镜流任务失败：{job.get('message',job['state'])}")
        return job

    def prepare_shot(self, run, spec, dirty, audio_only):
        project = self.studio.project(run['project_id'])
        shot = self.studio.find_shot(project, run['shot_map'][spec['id']])
        if spec['id'] not in dirty and shot['clip']:
            if spec['id'] in audio_only:
                shot['dialogue'] = spec['dialogue']
                self.studio.save(project)
            return project, shot
        shot.update(title=spec['title'], seconds=spec['seconds'], visual=spec['visual'], dialogue=spec['dialogue'],
                    quality=run['options']['quality'], seed=int(hashlib.sha256((run['id']+spec['id']).encode()).hexdigest()[:8], 16),
                    prompt='\n'.join([spec['prompt'], run['plan']['style_bible'], spec['camera'], spec['scene'], spec['continuity']]))
        keep_first = False
        if run.get('applied_revision', {}).get(spec['id']) != run['revision']:
            if shot['clip']:
                shot['versions'].append(shot['clip'])
            if (run.get('motion_first_revision') == run['revision']
                    and spec['id'] in run.get('motion_first_reuse_shots', []) and shot['first'] and not shot['last']):
                try:
                    source = self.studio.media_file(project, shot['first'], {'.png','.jpg','.jpeg','.webp'})
                    with Image.open(source) as image:
                        image.verify()
                    keep_first = True
                except (OSError, ValueError, web.HTTPException):
                    pass
            shot.update(first=shot['first'] if keep_first else '', last='', clip='')
            run.setdefault('applied_revision', {})[spec['id']] = run['revision']
        self.studio.save(project)
        self.store.save(run)
        if keep_first:
            self.store.event(run, 'camera', 'jingliu', 'motion_first_reused', {'shot':spec['id']})
        return project, shot

    async def prepare_first_frame(self, run, agents, spec, project, shot, previous=None):
        if shot['first']:
            return
        if spec['transition'] == 'match' and previous and previous['clip']:
            shot['first'] = await media.last_frame(self.studio, project, previous)
            self.studio.save(project)
            self.store.event(run, 'continuity', 'camera', 'inherited_frame', {'shot': spec['id'], 'from': previous['id']})
            return
        ref_ids = {run['asset_map'].get(x, x) for x in spec['asset_ids']}
        refs = [a for a in project['assets'] if a['id'] in ref_ids and a['image']]
        # Explicit fast preview only: single existing reference, first revision;
        # never use this path for a visual rework or a multi-reference cut.
        if (run['options'].get('reuse_reference') and run['options']['quality'] == 'quick'
                and run['revision'] == 0 and spec['transition'] == 'cut'
                and len(ref_ids) == len(refs) == 1):
            self.studio.media_file(project, refs[0]['image'], {'.png','.jpg','.jpeg','.webp'})
            shot['first'] = refs[0]['image']
            self.studio.save(project)
            self.store.event(run, 'camera', 'jingliu', 'reused_reference',
                             {'shot':spec['id'], 'asset_id':refs[0]['id'], 'mode':'quick_preview'})
            return
        prefix = f"r{run['revision']}-{spec['id']}"
        frame_job = await self.job(run, agents, prefix + '-frame', 'image', shot_id=shot['id'],
                       reference=refs[0]['image'] if refs else '', label=shot['title'] + ' · 首帧',
                       omit_h3_audio=run['options'].get('omit_h3_audio', False))
        latest = self.studio.project(run['project_id'])
        self.studio.find_shot(latest, shot['id'])['first'] = frame_job['file']
        self.studio.save(latest)

    async def produce(self, run, agents):
        if not os.environ.get('JINGLIU_REGION'):
            raise ValueError('请先用部署工具完成地区及模型许可确认，再进行本地生成。')
        if shutil.disk_usage(self.studio.data).free < 1024**3 + run['options']['seconds'] * 16 * 1024**2:
            raise RuntimeError('工作区磁盘空间低于本次生成的保守预算，请先腾出空间后继续。')
        import studio as studio_module
        project = self.studio.project(run['project_id'])
        if not run.get('prepared'):
            for spec in run['plan']['assets']:
                aid = run['asset_map'].setdefault(spec['id'], uuid.uuid4().hex)
                if not any(a['id'] == aid for a in project['assets']):
                    project['assets'].append(dict(id=aid, kind=spec['kind'], name=spec['name'],
                        prompt=spec['prompt'], image='', voice=run['options']['voice'] if spec['kind'] == 'character' else ''))
            for spec in run['plan']['shots']:
                shot = studio_module.blank_shot(spec['title'])
                shot['id'] = run['shot_map'].setdefault(spec['id'], shot['id'])
                if not any(s['id'] == shot['id'] for s in project['shots']):
                    project['shots'].append(shot)
            # Save stable IDs first. A restart between the two JSON writes cannot
            # append duplicate assets or shots to the production project.
            self.store.save(run)
            self.studio.save(project)
            run['prepared'] = True
            self.store.save(run)
        # Fail on impossible TTS duration *before* spending GPU generations.
        # The same local audio bytes are used by the revision's later export.
        speech_token = None
        speech_tokens = {}
        if run['options']['audio'] == 'tts' and any(s['dialogue'] for s in run['plan']['shots']):
            speech_token = f"{run['id']}/revision-{run['revision']}"
            if run['options'].get('technical_first'):
                # A scoped measured audio retake may reuse only other shots'
                # previously checked takes. Persist the selection for resume.
                if run.get('speech_token_revision') != run['revision']:
                    previous_tokens = run.get('speech_tokens', {})
                    retakes = set(run.get('audio_only_shots', [])) if run.get('scoped_audio_retake_revision') == run['revision'] else set()
                    export_only = run.get('scoped_export_repair_revision') == run['revision']
                    run['speech_tokens'] = {
                        run['shot_map'][s['id']]: previous_tokens.get(run['shot_map'][s['id']], speech_token)
                        if export_only or (retakes and s['id'] not in retakes) else speech_token
                        for s in run['plan']['shots']}
                    run['speech_token_revision'] = run['revision']
                    self.store.save(run)
                speech_tokens = run['speech_tokens']
            await self.job(run, agents, f"r{run['revision']}-speech-preflight", 'speech_preflight',
                           label='配音时长预检', speech_preflight=speech_token, voice=run['options']['voice'],
                           speech_tokens=speech_tokens, speech_shots=[{'id':run['shot_map'][s['id']], 'dialogue':s['dialogue'], 'seconds':s['seconds']} for s in run['plan']['shots']])
        # Stable character/scene references are generated once, then inherited by shots.
        for asset in project['assets']:
            if not asset['image'] and asset['prompt']:
                job = await self.job(run, agents, 'reference-' + asset['id'], 'image', asset_id=asset['id'], label=asset['name'] + ' · 统一参考',
                                     omit_h3_audio=run['options'].get('omit_h3_audio', False))
                latest = self.studio.project(run['project_id'])
                target = next(a for a in latest['assets'] if a['id'] == asset['id'])
                target['image'] = job['file']
                self.studio.save(latest)
        project = self.studio.project(run['project_id'])
        dirty = set(run.get('dirty_shots', [s['id'] for s in run['plan']['shots']]))
        audio_only = set(run.get('audio_only_shots', []))
        # Native still images use a different model family. Batch independent
        # cut frames before H3 to avoid image/H3 model swaps per cut. Match
        # frames depend on the predecessor's *actual* result and stay ordered.
        # Preserve the old first-playable latency in the default H3-only mode.
        if image_backend.configured_checkpoint():
            for spec in run['plan']['shots']:
                agents.check()
                if spec['transition'] != 'cut':
                    continue
                project, shot = self.prepare_shot(run, spec, dirty, audio_only)
                if not shot['clip'] and not shot['first']:
                    await self.prepare_first_frame(run, agents, spec, project, shot)
        previous = None
        for spec in run['plan']['shots']:
            agents.check()
            project, shot = self.prepare_shot(run, spec, dirty, audio_only)
            if spec['id'] not in dirty and shot['clip']:
                previous = shot
                continue
            prefix = f"r{run['revision']}-{spec['id']}"
            if not shot['first']:
                await self.prepare_first_frame(run, agents, spec, project, shot, previous)
            project = self.studio.project(run['project_id'])
            shot = self.studio.find_shot(project, run['shot_map'][spec['id']])
            if not shot['clip']:
                still = run['options'].get('hybrid_render') and spec.get('render_mode') == 'still'
                kind = 'still_render' if still else 'video'
                video_job = await self.job(run, agents, prefix + '-video', kind, shot_id=shot['id'], label=shot['title'], steps=20,
                                           omit_h3_audio=run['options'].get('omit_h3_audio', False),
                                           free_end_frame=free_end_allowed(run, spec))
                latest = self.studio.project(run['project_id'])
                self.studio.find_shot(latest, shot['id'])['clip'] = video_job['file']
                self.studio.save(latest)
            previous = self.studio.find_shot(self.studio.project(run['project_id']), shot['id'])
        job = await self.job(run, agents, f"r{run['revision']}-export", 'export', label=run['brief']['title'], speech_preflight=speech_token, speech_tokens=speech_tokens,
                             options=dict(size='720', audio=run['options']['audio'], voice=run['options']['voice'], subtitles=run['options']['subtitles']))
        run['export'] = dict(file=job['file'], job_id=job['id'], revision=run['revision'])
        path = self.studio.folder(run['project_id']) / ('renders/' + job['id'] + '.srt')
        if path.is_file():
            run['export']['subtitle'] = 'renders/' + path.name
        self.store.save(run)

    def technical_feedback(self, metrics):
        issues = copy.deepcopy(metrics.get('technical_issues', []))
        handled = {i['message'] for i in issues}
        for error in metrics['errors']:
            if error not in handled:
                issues.append(dict(owner='sound' if any(s in error for s in ('音', '台词', '字幕')) else 'camera',
                                   shot_ids=[], message=error))
        return issues

    def save_review(self, run, report):
        if not run['reports'] or run['reports'][-1]['revision'] != run['revision']:
            run['reports'].append(report)
        else:
            run['reports'][-1] = report
        write(self.store.folder(run['project_id'], run['id']) / f"revision-{run['revision']}" / 'review.json', report)
        self.store.save(run)

    async def review(self, run, agents):
        started = time.monotonic()
        metrics, sheets = await media.evidence(self.studio, self.store, run, agents)
        technical_seconds = round(time.monotonic() - started, 3)
        if run['options'].get('technical_first') and not metrics['passed']:
            self.save_review(run, dict(revision=run['revision'], technical=metrics, groups={}, director=None,
                audience=None, passed=False, threshold=run['options']['threshold'], reviewed_at=time.time(),
                performance={'technical_seconds':technical_seconds, 'vision_seconds':0.0, 'vision_deferred':True},
                deferred_reason='技术检测未通过；本候选不进入付费/本地视觉审阅。修复后仍必须通过所有独立关卡。'))
            self.store.event(run, 'system', 'director', 'technical_rejected', {'errors':metrics['errors']})
            return False, self.technical_feedback(metrics)
        context = dict(self.context(run), plan=run['plan'], metrics=metrics,
                       genre_rubric=c.GENRES[run['brief']['genre']], evidence_scope=metrics['sampling'])
        # Read/encode each actual sheet once, not for each of seven evaluators
        # and every format retry. Each recipient still gets its own request.
        sheets = await asyncio.to_thread(PreparedImages.from_paths, sheets)
        # Each engineering group has its own evaluator with the same actual media.
        async def group(role):
            result = await agents.call(role + '-media-supervisor',
                c.ROLES[role] + ' 你是该岗位的独立成片评估器，检查真实抽帧与技术测量，不能用计划冒充已实现效果。'
                '返回 JSON: {"passed":true,"issues":["镜头ID、观察和修正建议"]}。', context, c.gate, images=sheets, profile='vision')
            return role, result
        # All seven assessments are independent; share the configured concurrency
        # semaphore rather than introducing two unnecessary serial wait waves.
        # Deliberately exclude director/group verdicts to avoid verdict anchoring.
        audience_context = dict(brief=run['brief'], options=run['options'], memory=self.context(run)['memory'],
                                public_experiences=run.get('public_experiences', []),
                                aspect=run['aspect'], metrics=metrics, genre_rubric=c.GENRES[run['brief']['genre']],
                                shots=[{'id': s['id'], 'seconds': s['seconds']} for s in run['plan']['shots']])
        vision_start = time.monotonic()
        review_prompt = c.REVIEW_PROMPT + (c.MOTION_REVIEW_PROMPT if run['options'].get('motion_first_reuse') else '')
        results = await collaborate(*(group(role) for role in c.ROLES),
            agents.call('director-final', review_prompt + '\n职责：逐项核对冻结需求和全片交付。',
                        context, lambda v: c.review(v, run), images=sheets, profile='vision'),
            agents.call('audience', review_prompt + '\n职责：作为首次观看此片的独立观众，评价观感、画面完整度、节奏和音画。',
                        audience_context, lambda v: c.review(v, run), images=sheets, profile='vision'))
        evaluations, director, audience = dict(results[:-2]), results[-2], results[-1]
        threshold = run['options']['threshold']
        def accepted(report):
            return all(v >= threshold for v in report['scores'].values()) and all(r['met'] for r in report['requirements']) and not report['issues']
        passed = metrics['passed'] and all(e['passed'] for e in evaluations.values()) and accepted(director) and accepted(audience)
        report = dict(revision=run['revision'], technical=metrics, groups=evaluations, director=director,
                      audience=audience, passed=passed, threshold=threshold, reviewed_at=time.time(),
                      performance={'technical_seconds':technical_seconds, 'vision_seconds':round(time.monotonic()-vision_start,3), 'vision_deferred':False})
        self.save_review(run, report)
        self.store.event(run, 'audience', 'director', 'review', dict(passed=passed, scores=audience['scores'], summary=audience['summary']))
        issues = director['issues'] + audience['issues']
        for role, result in evaluations.items():
            if not result['passed']:
                issues.append(dict(owner=role, shot_ids=[], message='；'.join(result['issues']) or '岗位评估未通过'))
        issues.extend(self.technical_feedback(metrics))
        if not passed and not issues:
            issues.append(dict(owner='writer', shot_ids=[], message='评分或需求未达标：' + json.dumps(
                {'director': director, 'audience': audience}, ensure_ascii=False)))
        self.store.save(run)
        return passed, issues

    async def rework(self, run, agents):
        run.update(state='reworking', message='根据审阅反馈重新分派；复用未受影响镜头')
        self.store.save(run)
        original = run['plan']
        current = copy.deepcopy(original)
        feedback = run['feedback']
        if run['options'].get('technical_first') and feedback and all(
                i.get('export_repair') is True for i in feedback):
            # A measured assembly/sidecar inconsistency is not a reason to
            # regenerate GPU media or rewrite frozen content.
            run['revision'] += 1
            run.update(dirty_shots=[], audio_only_shots=[], scoped_export_repair_revision=run['revision'])
            self.store.event(run,'sound','director','export_repair',{'preserve_plan':True})
            write(self.store.folder(run['project_id'], run['id']) / f"revision-{run['revision']}" / 'plan.json', current)
            self.store.save(run)
            return
        if run['options'].get('technical_first') and feedback and all(
                i.get('audio_retake') is True and i.get('shot_ids') for i in feedback
        ) and run['options']['audio'] == 'tts':
            ids = {sid for issue in feedback for sid in issue['shot_ids']}
            by_id = {shot['id']:shot for shot in current['shots']}
            lips = any(token in row['text'].casefold() for row in run['brief']['requirements']
                       for token in ('口型','唇形','唇同步','lip sync','lip-sync','lipsync'))
            if not lips and ids <= by_id.keys() and all(
                    by_id[sid]['dialogue'] and all(speaker in ('旁白','解说','画外音')
                        for speaker, _ in engine.dialogue_lines(by_id[sid]['dialogue'])) for sid in ids):
                run['revision'] += 1
                run.update(dirty_shots=[], audio_only_shots=sorted(ids), scoped_audio_retake_revision=run['revision'])
                self.store.event(run,'sound','director','audio_retake',{'shot_ids':sorted(ids),'preserve_dialogue':True})
                write(self.store.folder(run['project_id'], run['id']) / f"revision-{run['revision']}" / 'plan.json', current)
                self.store.save(run)
                return
        dirty, audio_requested = set(), set()
        all_ids = {shot['id'] for shot in current['shots']}
        for role in c.ROLES:
            feedback = [i for i in run['feedback'] if i['owner'] == role]
            if not feedback:
                continue
            self.store.event(run, 'director', role, 'rework', feedback)
            proposal = await self.specialist(run, agents, role, current, feedback)
            scoped_audio = set()
            for issue in feedback:
                ids = set(issue['shot_ids']) or all_ids
                if (role == 'sound' and issue.get('repair_scope') == 'audio_only'
                        and issue['shot_ids'] and run['options']['audio'] == 'tts'):
                    scoped_audio.update(ids)
                else:
                    dirty.update(ids)
            audio_requested.update(scoped_audio)
            updated = c.plan(proposal['plan'], run)
            for old, new in zip(current['shots'], updated['shots']):
                changed = {key for key in old if old[key] != new[key]}
                if changed and not (new['id'] in scoped_audio and changed <= {'dialogue', 'sound'}):
                    dirty.add(new['id'])
            current = updated
        # Only off-screen narration qualifies: never assume a character's
        # changed spoken words are compatible with an existing mouth movement.
        def narration(shot):
            return all(speaker in ('旁白', '解说', '画外音') for speaker, _ in engine.dialogue_lines(shot['dialogue']))
        needs_lips = any(token in row['text'].casefold() for row in run['brief']['requirements']
                         for token in ('口型', '唇形', '唇同步', 'lip sync', 'lip-sync', 'lipsync'))
        audio_only = set()
        for old, new in zip(original['shots'], current['shots']):
            sid = new['id']
            if sid not in audio_requested:
                continue
            changed = {key for key in old if old[key] != new[key]}
            if (sid not in dirty and not needs_lips and narration(old) and narration(new)
                    and 'dialogue' in changed and changed <= {'dialogue', 'sound'}):
                audio_only.add(sid)
            else:
                dirty.add(sid)
        # Only explicit motion-only feedback, one narrow camera-only edit,
        # existing dynamic shot, no previous reuse attempt. Any other feedback
        # targeting the shot (including a global issue) stays full rework.
        motion_first = set()
        attempted = set(run.get('motion_first_attempted', []))
        if run['options'].get('motion_first_reuse') and not needs_lips:
            for old, new in zip(original['shots'], current['shots']):
                sid = new['id']
                issues = [i for i in run['feedback'] if not i['shot_ids'] or sid in i['shot_ids']]
                changes = {key for key in old if old[key] != new[key]}
                if (sid in dirty and sid not in attempted and issues and all(
                    i['owner'] == 'camera' and i.get('repair_scope') == 'motion_only' and i['shot_ids']
                    for i in issues) and changes == {'camera'} and old.get('render_mode','video') == 'video'
                    and narration(old) and narration(new)):
                    motion_first.add(sid)
        # A changed predecessor invalidates every subsequent match-cut chain.
        # Audio-only changes leave last-frame dependencies intact.
        for i, shot in enumerate(current['shots']):
            if i and shot['transition'] == 'match' and current['shots'][i-1]['id'] in dirty:
                dirty.add(shot['id'])
                motion_first.discard(shot['id'])
        audio_only -= dirty
        if not dirty and not audio_only:
            raise ValueError('返工未产生可执行修改，停止避免无意义重复生成。')
        for spec in current['shots']:
            if spec['id'] in dirty and spec.get('render_mode') == 'still':
                spec['render_mode'] = 'video'
        run['revision'] += 1
        run.update(plan=current, plan_hash=fingerprint(current), dirty_shots=sorted(dirty),
                   audio_only_shots=sorted(audio_only), motion_first_revision=run['revision'],
                   motion_first_reuse_shots=sorted(motion_first), motion_first_attempted=sorted(attempted | motion_first))
        write(self.store.folder(run['project_id'], run['id']) / f"revision-{run['revision']}" / 'plan.json', current)
        self.store.save(run)

    async def close(self):
        for task in self.tasks.values():
            if not task.done():
                task.cancel()
        await asyncio.gather(*self.tasks.values(), return_exceptions=True)
        self.store.close()
