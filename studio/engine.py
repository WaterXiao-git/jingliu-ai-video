"""Local model and media adapters for the short drama workbench."""

import asyncio
import contextlib
import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import aiohttp
import edge_tts
from PIL import Image

import performance
import image_backend
from media_cache import NormalizedClipCache, file_digest

ROOT = Path(__file__).resolve().parent.parent
COMFY = Path(os.environ.get('JINGLIU_COMFY', ROOT / 'ComfyUI')).resolve()
COMFY_PORT = int(os.environ.get('JINGLIU_COMFY_PORT', '8193'))
COMFY_URL = f'http://127.0.0.1:{COMFY_PORT}'
OLLAMA = f"http://127.0.0.1:{int(os.environ.get('JINGLIU_OLLAMA_PORT', '11434'))}"
WORKFLOW = Path(os.environ.get('JINGLIU_WORKFLOW', ROOT / 'workflows/MiniMax_H3_FL2VA_audio.json')).resolve()
FPS = 24
VOICES = {
    'local-zh-female': '本地中文女声 · Windows 系统语音',
    'local-zh-male': '本地中文男声 · Windows 系统语音',
    'zh-CN-XiaoxiaoNeural': '晓晓 · 青年女声（联网）',
    'zh-CN-XiaoyiNeural': '晓伊 · 活泼女声（联网）',
    'zh-CN-YunxiaNeural': '云夏 · 少年男声（联网）',
    'zh-CN-YunxiNeural': '云希 · 青年男声（联网）',
    'zh-CN-YunjianNeural': '云健 · 沉稳男声（联网）',
}
sys.path.insert(0, str(ROOT / 'scripts'))
import queue_run


async def command(*args, cwd=None):
    process = await asyncio.create_subprocess_exec(
        *map(str, args), cwd=cwd, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    )
    try:
        output, errors = await process.communicate()
    except asyncio.CancelledError:
        if process.returncode is None:
            process.kill()
        await process.wait()
        raise
    if process.returncode:
        raise RuntimeError(errors.decode('utf-8', 'replace').strip()[-2500:] or f'{args[0]} 退出码 {process.returncode}')
    return output


async def probe(path):
    return json.loads(await command('ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', path))


async def synthesize(words, voice, path):
    if voice.startswith('local-zh-'):
        if sys.platform != 'win32':
            raise RuntimeError('本地系统配音目前支持 Windows，请上传音轨或选择联网声线。')
        payload = path.with_suffix('.speech.json')
        payload.write_text(json.dumps({'text': words, 'gender': 'Male' if voice == 'local-zh-male' else 'Female',
                                      'output': str(path.resolve())}, ensure_ascii=False), encoding='utf-8')
        try:
            powershell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
            await asyncio.wait_for(command(powershell, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                                           '-File', ROOT / 'studio/local_speech.ps1', '-InputFile', payload), 90)
        finally:
            payload.unlink(missing_ok=True)
    else:
        await asyncio.wait_for(edge_tts.Communicate(words, voice).save(str(path)), 90)


async def request_json(session, url, payload=None, timeout=10):
    async with session.request('GET' if payload is None else 'POST', url, json=payload,
                               timeout=aiohttp.ClientTimeout(total=timeout)) as response:
        if response.status >= 400:
            raise RuntimeError(f'HTTP {response.status} · {(await response.text())[:1600]}')
        return await response.json()


async def service_info(session, url):
    try:
        return await request_json(session, url, timeout=2)
    except (aiohttp.ClientError, TimeoutError, RuntimeError, ValueError):
        return None


async def draft(session, project, model, brief, count, seconds):
    catalog = await service_info(session, OLLAMA + '/api/tags')
    names = {item['name'] for item in (catalog or {}).get('models', [])}
    if model not in names:
        raise RuntimeError('请先启动 Ollama，并在剧本页选择已安装的模型。')
    prompt = f'''你是中文短剧编剧和分镜师。根据输入写一集能拍成短视频的脚本。
项目名：{project['name']}。画幅：{project['aspect']}。
约 {seconds} 秒，恰好 {count} 个镜头，每镜 1 至 10 秒。台词简短，按“角色：台词”逐行，允许无台词。
只输出 JSON 对象。字段 title（标题），script（完整中文剧本），assets（数组，每项 kind 为 character 或 scene，name 为名字，prompt 为中文参考图描述），shots（数组，每项 title, seconds, visual 中文画面与动作, prompt 详细英文图生视频提示词, dialogue 中文台词）。
以具体镜头、可见动作和连贯的角色外形为主。台词必须在镜头时长内读完。无需 Markdown。
创作输入如下：
{brief}'''
    result = await request_json(session, OLLAMA + '/api/generate', {
        'model': model, 'prompt': prompt, 'stream': False, 'format': 'json',
        'keep_alive': 0, 'options': {'temperature': 0.5, 'num_ctx': 4096, 'num_predict': 3200,
                                   'num_gpu': int(os.environ.get('JINGLIU_OLLAMA_NUM_GPU', '0'))},
    }, timeout=600)
    try:
        output = json.loads(result['response'])
        if not isinstance(output['shots'], list) or not output['shots']:
            raise ValueError('没有分镜')
        return output
    except (ValueError, TypeError, KeyError) as error:
        raise RuntimeError('模型没有返回可用分镜。请缩短输入或减少镜头数量后重试。') from error


def omit_h3_audio_decode(graph):
    """Prune only the known terminal audio branch; leave sampling untouched."""
    create, decode, loader = (graph.get(k, {}) for k in ('15', '21', '20'))
    if (create.get('class_type') != 'CreateVideo' or decode.get('class_type') != 'VAEDecodeAudio'
            or loader.get('class_type') != 'VAELoader' or create.get('inputs', {}).get('audio') != ['21', 0]
            or decode.get('inputs', {}).get('vae') != ['20', 0]):
        return False
    for node_id, node in graph.items():
        for name, value in node.get('inputs', {}).items():
            if isinstance(value, list) and len(value) == 2 and value[0] in ('20', '21'):
                if (node_id, name) not in (('15', 'audio'), ('21', 'vae')):
                    return False
    create['inputs'].pop('audio')
    del graph['21'], graph['20']
    return True


def omit_implicit_h3_end(graph):
    """Only remove the known native terminal conditioning edge, not explicit ends."""
    cond, first, last = (graph.get(k, {}) for k in ('8', '17', '18'))
    if (cond.get('class_type') != 'MiniMaxH3ImageToVideo'
            or first.get('class_type') != 'LoadImage' or last.get('class_type') != 'LoadImage'
            or cond.get('inputs', {}).get('first_frame') != ['17', 0]
            or cond.get('inputs', {}).get('last_frame') != ['18', 0]):
        return False
    for node_id, node in graph.items():
        for name, value in node.get('inputs', {}).items():
            if isinstance(value, list) and len(value) == 2 and value[0] == '18':
                if (node_id, name) != ('8', 'last_frame'):
                    return False
    del cond['inputs']['last_frame'], graph['18']
    return True


async def render_still(project_dir, project, shot, job, update):
    """A deliberate static cut uses a real video file, not a fake GPU result."""
    if not shot.get('first') or shot.get('last'):
        raise ValueError('静态镜头必须有首帧且没有指定尾帧。')
    source = (project_dir / shot['first']).resolve()
    if not source.is_relative_to(project_dir.resolve()) or not source.is_file():
        raise ValueError('静态镜头参考图缺失或路径无效。')
    width, height = {'quick': (320,576), 'normal': (480,864), 'detail': (768,1344)}[shot['quality']]
    if project['aspect'] == '16:9':
        width, height = height, width
    frames = round(shot['seconds'] * FPS)
    path = project_dir / 'renders' / (job['id'] + '.mp4')
    temporary = path.with_suffix('.tmp.mp4')
    update(10, 'CPU 静态镜头渲染')
    await command('ffmpeg', '-v', 'error', '-y', '-loop', '1', '-framerate', str(FPS), '-i', source,
                  '-vf', f'scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1,format=yuv420p',
                  '-an', '-frames:v', str(frames), '-threads', '2', '-c:v', 'libx264', '-preset', 'fast', '-crf', '19', temporary)
    info = await probe(temporary)
    if abs(float(info['format']['duration']) - frames/FPS) > .1:
        raise RuntimeError('静态镜头时长异常。')
    temporary.replace(path)
    job.setdefault('performance', {})['renderer'] = 'cpu_still'
    return 'renders/' + path.name


class ComfyEngine:
    def __init__(self, session, data):
        self.session = session
        self.data = data
        self.process = None
        self.input_dir = data / 'comfy' / 'input'
        self.output_dir = data / 'comfy' / 'output'
        self.user_dir = data / 'comfy' / 'user'

    def alive(self):
        return self.process is not None and self.process.poll() is None

    async def ensure(self, update):
        live = await service_info(self.session, COMFY_URL + '/system_stats')
        if live is not None:
            if self.alive():
                return 'warm'
            raise RuntimeError(f'端口 {COMFY_PORT} 已被另一个 ComfyUI 占用，请关闭它后重试。')
        if not WORKFLOW.is_file() or not (COMFY / 'main.py').is_file():
            raise RuntimeError('找不到本地 ComfyUI 或 H3 工作流。')
        started_here = not self.alive()
        if started_here:
            temp = self.data / 'tmp'
            temp.mkdir(exist_ok=True)
            for directory in (self.input_dir, self.output_dir, self.user_dir):
                directory.mkdir(parents=True, exist_ok=True)
            env = dict(os.environ, TEMP=str(temp), TMP=str(temp), PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1',
                       HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1')
            with (self.data / 'comfy.log').open('ab') as log:
                self.process = subprocess.Popen(
                    [sys.executable, 'main.py', '--lowvram', '--fp16-vae', '--disable-pinned-memory', '--disable-auto-launch',
                     '--input-directory', str(self.input_dir), '--output-directory', str(self.output_dir),
                     '--temp-directory', str(temp), '--user-directory', str(self.user_dir),
                     '--listen', '127.0.0.1', '--port', str(COMFY_PORT)], cwd=COMFY, env=env,
                    stdout=log, stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                )
        for attempt in range(60):
            update(2, f'正在启动 ComfyUI · {attempt * 2} 秒')
            if await service_info(self.session, COMFY_URL + '/system_stats') is not None:
                return 'cold' if started_here else 'starting'
            if self.process.poll() is not None:
                raise RuntimeError('ComfyUI 启动失败。请查看工作台数据目录中的 comfy.log。')
            await asyncio.sleep(2)
        raise RuntimeError('ComfyUI 启动超时。请查看工作台数据目录中的 comfy.log。')

    async def watch(self, socket, prompt_id, update, perf=None):
        telemetry = performance.NodeTelemetry(perf) if perf is not None else None
        async for message in socket:
            if message.type != aiohttp.WSMsgType.TEXT:
                continue
            event = message.json()
            data = event.get('data', {})
            if data.get('prompt_id') != prompt_id:
                continue
            if telemetry is not None:
                telemetry.on_event(event.get('type'), data)
            if event.get('type') == 'progress' and data.get('max'):
                fraction = data['value'] / data['max']
                update(12 + min(fraction, 1) * 75, f"模型采样 {data['value']}/{data['max']}")
            elif event.get('type') == 'executing' and str(data.get('node')) in ('14', '15', '16', '21', '37', '38'):
                update(90, '正在解码和写出镜头')

    async def sketch(self, project_dir, project, shot, job, update):
        # A persisted renderer prevents a resumed prompt being interpreted as
        # the wrong media type after changing environment options.
        checkpoint = job.get('image_checkpoint') or image_backend.configured_checkpoint()
        renderer = job.get('renderer')
        if not renderer:
            # Older in-flight image jobs are H3 MP4 jobs.
            renderer = 'h3' if job.get('prompt_id') or not checkpoint else 'native_image'
            job['renderer'] = renderer
        if renderer == 'h3':
            return await self.video(project_dir, project, shot, job, update)
        if renderer != 'native_image' or not checkpoint:
            raise RuntimeError('独立图片任务配置缺失，请恢复原模型配置后重试。')
        job['image_checkpoint'] = checkpoint
        perf = job.setdefault('performance', {})
        perf['renderer'] = renderer
        stage = time.monotonic()
        try:
            perf['engine'] = await self.ensure(update)
        finally:
            perf['engine_ready_seconds'] = performance.elapsed(stage)
        stage = time.monotonic()
        graph = None
        if not job.get('prompt_id'):
            schema = await request_json(self.session, COMFY_URL + '/object_info/CheckpointLoaderSimple', timeout=30)
            image_backend.validate_checkpoint(schema, checkpoint)
            reference = None
            if shot['first']:
                folder = self.input_dir / 'drama_studio' / job['id']
                folder.mkdir(parents=True, exist_ok=True)
                source = project_dir / shot['first']
                target = folder / ('reference' + source.suffix.lower())
                shutil.copyfile(source, target)
                reference = target.relative_to(self.input_dir).as_posix()
            job.setdefault('seed', random.randrange(2**32))
            graph, perf['generation'] = image_backend.graph_for(checkpoint=checkpoint,
                prompt=shot['prompt'] or shot['visual'], aspect=project['aspect'], seed=job['seed'],
                job_id=job['id'], reference=reference)
        perf['prepare_seconds'] = performance.elapsed(stage)
        update(7, '准备独立 2D 图片工作流')
        return await self.run_graph(project_dir, job, graph, update, 'native_image')

    async def video(self, project_dir, project, shot, job, update):
        perf = job.setdefault('performance', {})
        perf['renderer'] = 'h3'
        job.setdefault('renderer', 'h3')
        stage = time.monotonic()
        try:
            perf['engine'] = await self.ensure(update)
        finally:
            perf['engine_ready_seconds'] = performance.elapsed(stage)
        stage = time.monotonic()
        prompt_id = job.get('prompt_id')
        graph = None
        if not prompt_id:
            portrait = project['aspect'] == '9:16'
            sizes = {'quick': (320, 576), 'normal': (480, 864), 'detail': (768, 1344)}
            width, height = sizes[shot['quality']]
            if not portrait:
                width, height = height, width
            requested_frames = round(shot['seconds'] * FPS)
            frames = max(22, 5 + 17 * math.ceil((math.ceil(shot['seconds'] * FPS) - 5) / 17))
            perf['generation'] = {'width': width, 'height': height, 'frames': frames,
                                  'steps': job.get('steps', 20), 'fps': FPS, 'requested_frames': requested_frames,
                                  'padding_frames': frames - requested_frames}
            queue_run.WORKFLOW = str(WORKFLOW)
            queue_run.SERVER = COMFY_URL
            # Freeze the noise seed once per logical job, including manual
            # automatic-seed requests; requeue cannot silently change it.
            if job.get('seed') is None:
                job['seed'] = shot['seed'] if shot['seed'] is not None else random.randrange(2**32)
            perf['generation']['seed'] = job['seed']
            update(7, '准备参考图与 H3 工作流')
            overrides = {'11.steps': job.get('steps', 20), '12.noise_seed': job['seed'],
                         '8.width': width, '8.height': height, '8.length': frames,
                         '8.prompt': shot['prompt'] or shot['visual'],
                         '16.filename_prefix': f"video/drama_studio/{job['id']}/shot"}
            staged = []
            if shot['first']:
                folder = self.input_dir / 'drama_studio' / job['id']
                folder.mkdir(parents=True, exist_ok=True)
                for node, name, relative in [(17, 'first', shot['first']), (18, 'last', shot['last'] or shot['first'])]:
                    source = project_dir / relative
                    target = folder / (name + source.suffix.lower())
                    staged.append((str(node), source, target))
                    overrides[f'{node}.image'] = target.relative_to(self.input_dir).as_posix()
            try:
                graph = await asyncio.to_thread(queue_run.build_api_prompt, overrides)
            except SystemExit as error:
                raise RuntimeError(str(error)) from error
            if not shot['first']:
                for key in ('first_frame', 'last_frame'):
                    graph['8']['inputs'].pop(key, None)
                graph.pop('17', None)
                graph.pop('18', None)
            # Image sketches preserve both anchors. Explicit ends and unknown
            # graph layouts retain the original behaviour, even with opt-in.
            implicit_end = (job['kind'] == 'video' and job.get('free_end_frame') is True
                            and bool(shot['first']) and not shot['last'])
            omitted = omit_implicit_h3_end(graph) if implicit_end else False
            perf['implicit_end_omitted'] = omitted
            perf['end_anchor'] = ('none' if not shot['first'] or omitted else
                                  'explicit' if shot['last'] else 'implicit_first')
            for node, source, target in staged:
                if node != '18' or not omitted:
                    shutil.copyfile(source, target)
        if graph is not None:
            perf['audio_decode_omitted'] = omit_h3_audio_decode(graph) if job.get('omit_h3_audio') is True else False
        perf['prepare_seconds'] = performance.elapsed(stage)
        return await self.run_graph(project_dir, job, graph, update, 'h3_image' if job['kind'] == 'image' else 'video')

    async def run_graph(self, project_dir, job, graph, update, output_kind):
        perf = job.setdefault('performance', {})
        client = job.get('client_id') or uuid.uuid4().hex
        prompt_id = job.get('prompt_id')
        perf['resumed_prompt'] = bool(prompt_id)
        async with self.session.ws_connect(COMFY_URL.replace('http:', 'ws:') + '/ws?clientId=' + client) as socket:
            stage = time.monotonic()
            if not prompt_id:
                response = await request_json(self.session, COMFY_URL + '/prompt', {'prompt': graph, 'client_id': client}, 60)
                prompt_id = response['prompt_id']
                job['prompt_id'] = prompt_id
                job['client_id'] = client
            perf['submit_seconds'] = performance.elapsed(stage)
            update(10, '已送入 ComfyUI 队列')
            watcher = asyncio.create_task(self.watch(socket, prompt_id, update, perf))
            start = time.monotonic()
            try:
                while time.monotonic() - start < 10800:
                    history = await request_json(self.session, f'{COMFY_URL}/history/{prompt_id}', timeout=30)
                    entry = history.get(prompt_id)
                    if entry:
                        status = entry.get('status', {})
                        if status.get('status_str') == 'error':
                            errors = [info.get('exception_message', kind) for kind, info in status.get('messages', [])
                                      if kind in ('execution_error', 'execution_interrupted')]
                            job.pop('prompt_id', None)
                            raise RuntimeError(('独立图片生成失败 · ' if output_kind == 'native_image' else 'H3 生成失败 · ') + (' / '.join(errors) or '请查看 ComfyUI 日志'))
                        if status.get('completed'):
                            perf['comfy_wait_seconds'] = performance.elapsed(start)
                            output_start = time.monotonic()
                            if output_kind == 'native_image':
                                source = self.image_output(entry, job)
                                update(95, '保存独立生成图片')
                                relative = f"assets/{job['id']}.png"
                                shutil.copyfile(source, project_dir / relative)
                            elif output_kind == 'h3_image':
                                source = self.video_output(entry)
                                update(95, '从短片中提取参考图')
                                relative = f"assets/{job['id']}.png"
                                await command('ffmpeg', '-v', 'error', '-y', '-ss', '0.375', '-i', source,
                                              '-frames:v', '1', '-threads', '1', project_dir / relative)
                            else:
                                source = self.video_output(entry)
                                relative = f"renders/{job['id']}.mp4"
                                shutil.copyfile(source, project_dir / relative)
                            perf['output_seconds'] = performance.elapsed(output_start)
                            # WS events or durable history, not wall time alone,
                            # establish whether the sampler actually ran.
                            performance.record_sampler_status(perf, status, '36' if output_kind == 'native_image' else '13')
                            return relative
                    await asyncio.sleep(4)
                raise RuntimeError('生成等待超过 3 小时。重试会继续检查同一个 ComfyUI 任务。')
            finally:
                perf.setdefault('comfy_wait_seconds', performance.elapsed(start))
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)

    def image_output(self, entry, job):
        base = self.output_dir.resolve()
        expected = base / 'image' / 'drama_studio' / job['id']
        images = entry.get('outputs', {}).get('38', {}).get('images', [])
        for item in images:
            if not isinstance(item, dict) or item.get('type') != 'output' or not item.get('filename', '').lower().endswith('.png'):
                continue
            path = (base / item.get('subfolder', '') / item['filename']).resolve()
            if path.is_relative_to(expected) and path.is_file():
                try:
                    with Image.open(path) as image:
                        if image.format == 'PNG':
                            image.verify()
                            return path
                except (OSError, ValueError):
                    continue
        raise RuntimeError('独立图片生成已结束，但未找到本次任务的有效 PNG。')

    def video_output(self, entry):
        base = self.output_dir.resolve()
        for node in entry.get('outputs', {}).values():
            for items in node.values():
                if not isinstance(items, list):
                    continue
                for item in items:
                    if not isinstance(item, dict) or not item.get('filename', '').lower().endswith('.mp4'):
                        continue
                    source = (base / item.get('subfolder', '') / item['filename']).resolve()
                    if source.is_relative_to(base) and source.is_file():
                        return source
        raise RuntimeError('ComfyUI 任务完成，但没有找到输出 MP4。')

    async def release(self):
        if self.process is None or self.process.poll() is not None:
            return
        queue = await service_info(self.session, COMFY_URL + '/queue')
        if queue is not None and not queue.get('queue_running') and not queue.get('queue_pending'):
            if sys.platform == 'win32':
                with contextlib.suppress(RuntimeError):
                    await command('taskkill', '/PID', self.process.pid, '/T', '/F')
            else:
                self.process.terminate()
            with contextlib.suppress(subprocess.TimeoutExpired):
                await asyncio.to_thread(self.process.wait, 5)


def dialogue_lines(text):
    lines = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.replace('：', ':', 1).split(':', 1)
        speaker, words = parts if len(parts) == 2 and len(parts[0]) <= 30 else ('旁白', line)
        if words.strip():
            lines.append((speaker.strip(), words.strip()))
    return lines


def stamp(seconds):
    hours, remainder = divmod(round(seconds * 1000), 3600000)
    minutes, remainder = divmod(remainder, 60000)
    whole, ms = divmod(remainder, 1000)
    return f'{hours:02d}:{minutes:02d}:{whole:02d},{ms:03d}'


def voice_map(project, default):
    return {a['name']: a.get('voice') or default for a in project['assets'] if a['kind'] == 'character'}


def speech_layout(lengths, seconds, shot_number):
    gap = min(0.1, seconds / (len(lengths) * 4))
    window = seconds - gap * (len(lengths) + 1)
    speed = max(1, sum(lengths) / window)
    if not math.isfinite(speed) or speed > 1.7:
        raise RuntimeError(f'第 {shot_number} 镜台词太长。请延长镜头或缩短台词后重新导出。')
    return gap, speed


def speech_folder(project_dir, token):
    if not isinstance(token, str) or not re.fullmatch(r'[a-f0-9]{32}/revision-[0-9]+', token):
        raise ValueError('配音预检记录无效')
    folder = project_dir / 'autopilot' / token / 'speech_preflight'
    if not folder.resolve().is_relative_to(project_dir.resolve()):
        raise ValueError('配音预检路径无效')
    return folder


async def preflight_voice(folder, words, voice):
    # Scoped to one production revision: new takes won't silently reuse an
    # earlier rejected voice. Resume/export reuse the exact duration-checked bytes.
    ext = 'wav' if voice.startswith('local-zh-') else 'mp3'
    local_script = (ROOT / 'studio/local_speech.ps1').read_bytes() if voice.startswith('local-zh-') else b'Edge TTS'
    key = hashlib.sha256(json.dumps([voice, words, hashlib.sha256(local_script).hexdigest()],
                                   ensure_ascii=False).encode()).hexdigest()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f'{key}.{ext}'
    receipt = folder / f'{key}.json'
    try:
        meta = json.loads(receipt.read_text(encoding='utf-8'))
        if not target.is_symlink() and not receipt.is_symlink() and meta['sha256'] == await asyncio.to_thread(file_digest, target):
            length = float((await probe(target))['format']['duration'])
            if math.isfinite(length) and length > 0:
                return target, length, True
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        pass
    temporary = folder / f'{uuid.uuid4().hex}.{ext}'
    staged_receipt = temporary.with_suffix('.json')
    try:
        await synthesize(words, voice, temporary)
        length = float((await probe(temporary))['format']['duration'])
        if not math.isfinite(length) or length <= 0:
            raise RuntimeError('配音时长无效')
        staged_receipt.write_text(json.dumps({'sha256':await asyncio.to_thread(file_digest, temporary),
                                               'duration':length}), encoding='utf-8')
        temporary.replace(target)
        staged_receipt.replace(receipt)
        return target, length, False
    finally:
        temporary.unlink(missing_ok=True)
        staged_receipt.unlink(missing_ok=True)


async def preflight_speech(project_dir, project, job, update):
    voices = voice_map(project, job['voice'])
    perf = job.setdefault('performance', {})
    perf.update(speech_cache_hits=0, speech_cache_misses=0)
    for i, shot in enumerate(job['speech_shots']):
        folder = speech_folder(project_dir, job.get('speech_tokens', {}).get(shot.get('id'), job['speech_preflight']))
        lines = dialogue_lines(shot['dialogue'])
        if not lines:
            continue
        update(5 + 85 * i / len(job['speech_shots']), f'视频生成前核对第 {i+1} 镜配音时长')
        lengths = []
        for speaker, words in lines:
            _, length, hit = await preflight_voice(folder, words, voices.get(speaker,job['voice']))
            lengths.append(length)
            perf['speech_cache_hits' if hit else 'speech_cache_misses'] += 1
        speech_layout(lengths, round(shot['seconds'] * FPS) / FPS, i+1)


async def encode(project_dir, project, job, update):
    options = job['options']
    width, height = ((720, 1280) if options['size'] == '720' else (1080, 1920))
    if project['aspect'] == '16:9':
        width, height = height, width
    scratch = project_dir / 'renders' / job['id']
    scratch.mkdir(exist_ok=True)
    perf = job.setdefault('performance', {})
    perf.update(clip_cache_hits=0, clip_cache_misses=0, normalized_seconds=0.0,
                tts_seconds=0.0)
    clip_cache = NormalizedClipCache(project_dir)
    try:
        ffmpeg_version = (await command('ffmpeg', '-version')).decode('utf-8', 'replace')
    except (RuntimeError, OSError):
        ffmpeg_version = ''
    voices = voice_map(project, options['voice'])
    perf.update(speech_cache_hits=0, speech_cache_misses=0)
    clips, captions, audio = [], [], []
    timing_manifest = {'captions': [], 'speech': [], 'shots': []}
    offset = 0.0
    mode = options['audio']
    for index, shot in enumerate(project['shots']):
        clip = shot['clip']
        source = project_dir / (clip or shot['first'])
        frames = round(shot['seconds'] * FPS)
        seconds = frames / FPS
        timing_manifest['shots'].append({'id': shot['id'], 'start': offset, 'end': offset + seconds})
        part = scratch / f'part{index:03d}.mp4'
        update(5 + 70 * index / len(project['shots']), f"正在装配镜头 {index + 1}/{len(project['shots'])} · {shot['title']}")
        input_args = [] if clip else ['-loop', '1', '-framerate', str(FPS)]
        scale = (f'scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},'
                 f'fps={FPS},setsar=1,format=yuv420p,tpad=stop_mode=clone:stop_duration={seconds:.6f}')
        started = time.monotonic()
        cache_key = await asyncio.to_thread(clip_cache.key, source, ffmpeg_version=ffmpeg_version,
                                            width=width, height=height, frames=frames, fps=FPS, still=not clip)
        if await asyncio.to_thread(clip_cache.restore, cache_key, part):
            perf['clip_cache_hits'] += 1
        else:
            perf['clip_cache_misses'] += 1
            await command('ffmpeg', '-v', 'error', '-y', '-filter_threads', '2', *input_args, '-i', source,
                          '-vf', scale, '-an', '-frames:v', frames, '-threads', '2',
                          '-c:v', 'libx264', '-preset', 'fast', '-crf', '19', part)
            await asyncio.to_thread(clip_cache.store, cache_key, part)
        perf['normalized_seconds'] = round(perf['normalized_seconds'] + performance.elapsed(started), 3)
        clips.append(part)
        lines = dialogue_lines(shot['dialogue'])
        timings = []
        prepared = speech_folder(project_dir, job.get('speech_tokens', {}).get(shot['id'], job['speech_preflight'])) if job.get('speech_preflight') else None
        if mode == 'tts' and lines:
            speech = []
            for line_index, (speaker, words) in enumerate(lines):
                voice = voices.get(speaker, options['voice'])
                extension = 'wav' if voice.startswith('local-zh-') else 'mp3'
                path = scratch / f'voice{index:03d}_{line_index:02d}.{extension}'
                tts_start = time.monotonic()
                if prepared is None:
                    await synthesize(words, voice, path)
                    length = float((await probe(path))['format']['duration'])
                else:
                    path, length, hit = await preflight_voice(prepared, words, voice)
                    perf['speech_cache_hits' if hit else 'speech_cache_misses'] += 1
                perf['tts_seconds'] = round(perf['tts_seconds'] + performance.elapsed(tts_start), 3)
                speech.append((path, length))
            gap, speed = speech_layout([length for _, length in speech], seconds, index+1)
            cursor = gap
            for path, length in speech:
                stop = cursor + length / speed
                audio.append((path, offset + cursor, length, speed))
                timing_manifest['speech'].append({'shot_id': shot['id'], 'start': offset + cursor,
                                                   'end': offset + stop, 'speed': speed})
                timings.append((cursor, stop))
                cursor = stop + gap
        elif mode == 'source' and clip:
            info = await probe(source)
            if any(stream['codec_type'] == 'audio' for stream in info['streams']):
                audio.append((source, offset, seconds, 1))
        if options['subtitles'] and lines:
            if not timings:
                weights = [len(words) for _, words in lines]
                cursor = 0.0
                for weight in weights:
                    stop = cursor + seconds * weight / sum(weights)
                    timings.append((cursor, stop))
                    cursor = stop
            for (_, words), (begin, end) in zip(lines, timings):
                timing_manifest['captions'].append({'shot_id': shot['id'], 'start': offset + begin,
                                                     'end': offset + end, 'text': words})
                captions.append(f'{len(captions) + 1}\n{stamp(offset + begin)} --> {stamp(offset + end)}\n{words}\n')
        offset += seconds
    (scratch / 'timeline.txt').write_text('\n'.join(f"file '{part.name}'" for part in clips), encoding='ascii')
    (scratch / 'captions.srt').write_text('\n'.join(captions), encoding='utf-8')
    if mode == 'track':
        audio.append((project_dir / project['track'], 0, offset, 1))
    args = ['ffmpeg', '-v', 'error', '-y', '-filter_threads', '2', '-filter_complex_threads', '2',
            '-f', 'concat', '-safe', '1', '-i', 'timeline.txt']
    filters = []
    for i, (path, start, length, speed) in enumerate(audio, 1):
        args += ['-i', str(path)]
        filters.append(f'[{i}:a]aformat=sample_rates=48000:channel_layouts=stereo,atrim=duration={length:.6f},'
                       f'asetpts=PTS-STARTPTS,atempo={speed:.6f},adelay={round(start * 1000)}:all=1[a{i}]')
    if audio:
        filters.append(''.join(f'[a{i}]' for i in range(1, len(audio) + 1)) +
                       f'amix=inputs={len(audio)}:normalize=0,alimiter=limit=0.95:latency=1,apad[outa]')
        args += ['-filter_complex', ';'.join(filters), '-map', '0:v', '-map', '[outa]', '-c:a', 'aac', '-b:a', '192k']
    else:
        args += ['-map', '0:v', '-an']
    if captions:
        args += ['-vf', "subtitles=captions.srt:force_style='FontName=Microsoft YaHei,FontSize=21,Outline=2,MarginV=28'",
                 '-c:v', 'libx264', '-crf', '19', '-preset', 'fast', '-threads', '2']
    else:
        args += ['-c:v', 'copy']
    update(78, '正在写入字幕和导出 MP4')
    temporary = scratch / 'export.mp4'
    mux_start = time.monotonic()
    await command(*args, '-t', f'{offset:.6f}', '-movflags', '+faststart', temporary, cwd=scratch)
    perf['export_mux_seconds'] = performance.elapsed(mux_start)
    info = await probe(temporary)
    duration = float(info['format']['duration'])
    if abs(duration - offset) > 0.15:
        raise RuntimeError(f'导出时长异常，期望 {offset:.2f} 秒，实际 {duration:.2f} 秒。')
    relative = f"renders/{job['id']}.mp4"
    temporary.replace(project_dir / relative)
    (project_dir / relative).with_suffix('.timeline.json').write_text(
        json.dumps(timing_manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    if captions:
        shutil.copyfile(scratch / 'captions.srt', project_dir / f"renders/{job['id']}.srt")
    for part in clips:
        part.unlink()
    return relative
