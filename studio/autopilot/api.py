"""Local-only HTTP surface; protected by the workbench's existing origin guard."""
import json
from aiohttp import web, ClientTimeout
from . import contracts as c


def routes(production):
    router = web.RouteTableDef()
    p = production

    @router.get('/api/autopilot/config')
    async def config(request):
        return web.json_response(p.config.public(), headers={'Cache-Control': 'no-store'})

    @router.post('/api/autopilot/config')
    async def save_config(request):
        return web.json_response(p.config.update(await request.json()), headers={'Cache-Control': 'no-store'})

    @router.get('/api/autopilot/experience')
    async def public_experience(request):
        from . import public_corpus
        result = public_corpus.summary()
        result['enabled'] = p.config.value['public_experience']
        if 'case' in request.query:
            result['case'] = public_corpus.case(request.query['case'])
        return web.json_response(result, headers={'Cache-Control': 'no-store'})

    @router.post('/api/autopilot/check')
    async def check(request):
        result = {}
        for profile in ('text', 'vision'):
            config = p.config.value[profile]
            try:
                async with p.studio.session.get(config['base_url'] + '/models',
                        headers={'Authorization': 'Bearer ' + p.config.key(profile)}, allow_redirects=False,
                        timeout=ClientTimeout(total=20)) as response:
                    if response.status != 200:
                        result[profile] = f'HTTP {response.status}'
                    else:
                        data = await response.json()
                        names = {m.get('id') for m in data.get('data', [])}
                        result[profile] = '连接成功，模型存在' if config['model'] in names else '连接成功；模型列表未包含所填 ID，请核实'
            except Exception:
                result[profile] = '连接失败，请检查地址和网络'
        return web.json_response(dict(results=result, note='仅检查鉴权及模型列表；视觉能力和 ASR 在实际创作中检验。'))

    @router.get('/api/projects/{project}/autopilot/runs')
    async def list_runs(request):
        return web.json_response(p.runs(request.match_info['project']))

    @router.get('/api/projects/{project}/autopilot/learning')
    async def list_learning(request):
        return web.json_response(p.learning_jobs(request.match_info['project']))

    @router.post('/api/projects/{project}/autopilot/learning')
    async def learn(request):
        return web.json_response(p.learn(request.match_info['project'], await request.json()))

    @router.post('/api/projects/{project}/autopilot/runs')
    async def create(request):
        run = p.create(request.match_info['project'], await request.json())
        return web.json_response(run)

    @router.get('/api/projects/{project}/autopilot/runs/{run}')
    async def get(request):
        run = p.get(request.match_info['project'], request.match_info['run'])
        return web.json_response(dict(run=run, events=p.store.events(run['project_id'], run['id'],
                                                                   int(request.query.get('after', 0)))))

    @router.post('/api/projects/{project}/autopilot/runs/{run}/{action:confirm|resume|cancel|style}')
    async def action(request):
        project, rid, action = (request.match_info[k] for k in ('project', 'run', 'action'))
        body = await request.json()
        if action == 'confirm':
            result = p.confirm(project, rid, body)
        elif action == 'resume':
            result = p.resume(project, rid)
        elif action == 'cancel':
            result = p.cancel(project, rid)
        else:
            run = p.get(project, rid)
            if run.get('kind') == 'learning':
                raise ValueError('观看学习任务没有成片交付，不能保存为成片风格包。')
            result = p.save_style(run, body.get('scope', 'project'), body.get('name', run['brief']['title']))
        return web.json_response(result)

    @router.get('/api/projects/{project}/autopilot/runs/{run}/evidence/{revision}/{name}')
    async def evidence(request):
        import re
        project, rid = request.match_info['project'], request.match_info['run']
        run = p.get(project, rid)
        revision = int(request.match_info['revision'])
        name = request.match_info['name']
        if not 0 <= revision <= (19 if run.get('kind') == 'learning' else 5) or not re.fullmatch(r'(contact|reference)-[0-9]{2}\.jpg|metrics\.json', name):
            raise web.HTTPNotFound()
        path = p.store.folder(project, rid) / f'revision-{revision}' / 'evidence' / name
        return web.FileResponse(path, headers={'Cache-Control': 'no-store'})

    @router.get('/api/projects/{project}/autopilot/memory')
    async def memory(request):
        project = request.match_info['project']
        p.studio.project(project)
        return web.json_response(p.store.memories(project, limit=int(request.query.get('limit', 200)),
            offset=int(request.query.get('offset', 0)), kind=request.query.get('kind')), headers={'Cache-Control': 'no-store'})

    @router.post('/api/projects/{project}/autopilot/memory')
    async def remember(request):
        project = request.match_info['project']
        p.studio.project(project)
        body = await request.json()
        # Validate the whole import before writing any row. Actual viewing records
        # can be bulk imported, but are never invented as a substitute for history.
        items = body.get('items', [body])
        if not isinstance(items, list) or not 1 <= len(items) <= 2000:
            raise ValueError('每次可导入 1–2000 条记忆。')
        for row in items:
            c.object_value(row)
            if row.get('kind') not in ('preference', 'style', 'viewing') or row.get('scope', 'project') not in ('global', 'project'):
                raise ValueError('记忆类型或范围无效。')
            c.text(row.get('topic'), '主题', 120); c.text(row.get('name'), '名称', 120)
            content = row.get('content')
            if not isinstance(content, dict) or len(json.dumps(content, ensure_ascii=False, allow_nan=False).encode('utf-8')) > 20000:
                raise ValueError('记忆内容须为 JSON 对象，最多20KB。')
            if row['kind'] == 'viewing' and not all(content.get(k) for k in ('source', 'genre', 'lessons')):
                raise ValueError('观看记录须包含 source（来源）、genre（类型）和 lessons（实际观察）。')
        saved = [p.store.remember(r.get('scope', 'project'), project, r['topic'], r['kind'], r['name'], r['content']) for r in items]
        return web.json_response(saved)

    @router.delete('/api/projects/{project}/autopilot/memory/{memory}')
    async def forget(request):
        p.studio.project(request.match_info['project'])
        p.store.forget(request.match_info['project'], request.match_info['memory'])
        return web.json_response({'deleted': True})

    return router
