"""Measurements from delivered media, not from the storyboard text."""
import asyncio
import difflib
import hashlib
import json
import math
import os
import re
import shutil
import tempfile
from pathlib import Path
from PIL import Image, ImageDraw, ImageStat, __version__ as PIL_VERSION
import engine
from .store import write


async def command(*args):
    return await asyncio.wait_for(engine.command(*args), 240)


def normalized(value):
    return ''.join(c.lower() for c in value if c.isalnum())


async def rms_level(path):
    levels = (await command('ffmpeg', '-v', 'error', '-i', path, '-vn', '-af',
        'astats=metadata=1:reset=0,ametadata=print:file=-', '-f', 'null', '-')).decode('utf-8', 'replace')
    values = re.findall(r'lavfi\.astats\.Overall\.RMS_level=([^\s]+)', levels)
    value = float(values[-1]) if values else float('-inf')
    return round(value, 2) if math.isfinite(value) else None


async def transcript_evidence(store, run, agents, audio, length, shot_id):
    """Reuse only an identical actual WAV, provider configuration and shot within a run."""
    with audio.open('rb') as stream:
        audio_digest = await asyncio.to_thread(hashlib.file_digest, stream, 'sha256')
    provider = run['providers']['asr']
    identity = dict(schema='asr-evidence-v1', audio_sha256=audio_digest.hexdigest(),
                    seconds=length, shot_id=shot_id, provider=provider)
    key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    path = store.folder(run['project_id'], run['id']) / 'asr-evidence' / (key + '.json')
    try:
        item = json.loads(path.read_text(encoding='utf-8'))
        if item.get('identity') == identity and isinstance(item.get('text'), str):
            receipt = hashlib.sha256(item['text'].encode()).hexdigest()
            if receipt == item.get('text_sha256'):
                agents.check()
                return item['text'], {'audio_sha256': identity['audio_sha256'], 'cache_key': key}
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    transcript = await agents.transcribe(audio, length)
    write(path, dict(identity=identity, text=transcript,
                     text_sha256=hashlib.sha256(transcript.encode()).hexdigest()))
    return transcript, {'audio_sha256': identity['audio_sha256'], 'cache_key': key}


def sample_times(length, offset, duration):
    return sorted(set([.05, length / 2, max(.05, length - .08)] +
                      [t - offset for t in range(0, int(duration) + 1, max(1, int(duration / 24)))
                       if offset + .05 < t < offset + length - .05]))


async def batch_frames(video, folder, timestamps, stream):
    """Opt-in CFR batch sampling; preserve frame identity and use lossless images.
    Unknown/variable PTS, absent packets or any failed extraction use legacy seeks.
    """
    if (stream.get('codec_name') != 'h264' or stream.get('avg_frame_rate') != '24/1'
            or stream.get('r_frame_rate') != '24/1'):
        return {}
    try:
        packet_data = json.loads(await command('ffprobe','-v','error','-select_streams','v:0',
            '-show_packets','-show_entries','packet=pts_time','-of','json',video))
        pts = sorted(float(p['pts_time']) for p in packet_data['packets'])
        if not pts or any(abs(value-i/24) > .00001 for i,value in enumerate(pts)):
            return {}
        indices = [math.ceil(float(f'{t:.4f}')*24 - 1e-8) for t in timestamps]
        if not indices or min(indices) < 0 or max(indices) >= len(pts):
            return {}
        unique = sorted(set(indices))
        expr = '+'.join(f'eq(n,{n})' for n in unique)
        with tempfile.TemporaryDirectory(prefix='batch-', dir=folder) as staging:
            staging = Path(staging)
            await command('ffmpeg','-v','error','-y','-i',video,'-vf',
                f"select='{expr}',scale=360:640:force_original_aspect_ratio=decrease,format=rgb24",
                '-fps_mode','vfr','-threads','1','-start_number','0',staging/'%03d.png')
            files = sorted(staging.glob('*.png'))
            if len(files) != len(unique):
                return {}
            outputs = {}
            for index, path in zip(unique, files):
                with Image.open(path) as im:
                    im.verify()
                destination = folder/f'batch-frame-{index:05d}.png'
                shutil.copyfile(path,destination)
                outputs[index] = destination
            return {f'{ts:.4f}':outputs[idx] for ts,idx in zip(timestamps,indices)}
    except (OSError, RuntimeError, TimeoutError, ValueError, TypeError, KeyError):
        return {}


def sha256_file(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


async def evidence_identity(studio, project, run, video):
    """Exact same revision only. No reuse across projects or changed media."""
    try:
        versions = [(await command(binary, '-version')).decode('utf-8','replace')
                    for binary in ('ffmpeg','ffprobe')]
        names = [video, video.with_suffix('.timeline.json'), video.with_suffix('.srt')]
        refs = [studio.media_file(project, a['image'], {'.png','.jpg','.jpeg','.webp'})
                for a in project['assets'] if a.get('image')]
        identities = await asyncio.to_thread(lambda: [sha256_file(p) if p.is_file() else None for p in names+refs])
        return hashlib.sha256(json.dumps(dict(schema='review-evidence-v1', media=identities,
            project=project['id'], aspect=project['aspect'], shots=project['shots'],
            assets=project['assets'], revision=run['revision'], plan=run['plan'], options=run['options'],
            asr=run['providers']['asr'], versions=versions, pillow=PIL_VERSION,
            batch=os.environ.get('JINGLIU_BATCH_EVIDENCE') == '1'), sort_keys=True,
            ensure_ascii=False).encode()).hexdigest()
    except (OSError, RuntimeError, TimeoutError, TypeError, ValueError, KeyError):
        return None


def restore_evidence(folder, identity):
    if identity is None:
        return None
    try:
        receipt = json.loads((folder/'receipt.json').read_text(encoding='utf-8'))
        if receipt.get('identity') != identity or not isinstance(receipt.get('files'),dict):
            return None
        for name, digest in receipt['files'].items():
            if not isinstance(name,str) or Path(name).name != name:
                return None
            path=folder/name
            if path.is_symlink() or not path.is_file() or sha256_file(path) != digest:
                return None
        if 'metrics.json' not in receipt['files']:
            return None
        metrics=json.loads((folder/'metrics.json').read_text(encoding='utf-8'))
        if metrics.get('passed') is not True:
            return None
        sheets=receipt['sheets']
        if not sheets or not all(n in receipt['files'] and re.fullmatch(r'(contact|reference)-[0-9]+\.jpg',n) for n in sheets):
            return None
        return metrics, [folder/n for n in sheets]
    except (OSError, TypeError, KeyError, ValueError, AttributeError):
        return None


def save_evidence_receipt(folder, identity, sheets):
    if identity is None:
        return
    try:
        # Hash the actual evidence artifacts including source frames, audio and
        # transcript receipts. A partial or edited artifact invalidates reuse.
        files = {p.name:sha256_file(p) for p in folder.iterdir()
                 if p.is_file() and not p.is_symlink() and p.name != 'receipt.json'}
        write(folder/'receipt.json', {'identity':identity,'files':files,'sheets':[p.name for p in sheets]})
    except OSError:
        pass


async def evidence(studio, store, run, agents):
    project = studio.project(run['project_id'])
    export = run['export']
    video = studio.media_file(project, export['file'], {'.mp4', '.mov', '.mkv', '.webm'} if run.get('kind') == 'learning' else {'.mp4'})
    folder = store.folder(project['id'], run['id']) / f"revision-{run['revision']}" / 'evidence'
    folder.mkdir(parents=True, exist_ok=True)
    identity = await evidence_identity(studio, project, run, video) if run.get('kind') != 'learning' else None
    cached = await asyncio.to_thread(restore_evidence, folder, identity)
    if cached:
        agents.check()
        store.event(run,'system','director','technical_evidence_reused',{'revision':run['revision']})
        return cached
    # Do not permit an incomplete rewrite to retain an older passing receipt.
    (folder/'receipt.json').unlink(missing_ok=True)
    info = await engine.probe(video)
    streams = info['streams']
    v = next((s for s in streams if s['codec_type'] == 'video'), None)
    a = next((s for s in streams if s['codec_type'] == 'audio'), None)
    duration = float(info['format']['duration'])
    errors, warnings, technical_issues = [], [], []
    def shot_error(spec, message, owner, *, audio_retake=False):
        errors.append(message)
        technical_issues.append(dict(owner=owner, shot_ids=[spec['id']], message=message,
                                     audio_retake=audio_retake))
    if not v:
        raise ValueError('导出结果没有视频流。')
    expected_ratio = (v['width'] / v['height'] if run.get('kind') == 'learning' else
                      9 / 16 if project['aspect'] == '9:16' else 16 / 9)
    if abs(v['width'] / v['height'] - expected_ratio) > .01:
        errors.append('画幅不符合冻结需求。')
    if abs(duration - run['options']['seconds']) > .15:
        errors.append('总时长不符合冻结需求。')
    await command('ffmpeg', '-v', 'error', '-xerror', '-i', video, '-f', 'null', '-')
    with video.open('rb') as stream:
        digest = await asyncio.to_thread(hashlib.file_digest, stream, 'sha256')
    measured = dict(media_sha256=digest.hexdigest(), revision=run['revision'],
                    duration=duration, width=v['width'], height=v['height'], decoded=True,
                    audio_present=a is not None, errors=errors, warnings=warnings, technical_issues=technical_issues,
                    sampling='每镜起中末帧与全片均匀每秒抽帧（最多24个额外时点）；不等同逐帧口型检测', shots=[])
    scan = (await command('ffmpeg', '-v', 'error', '-i', video, '-vf',
        'blackdetect=d=0.35:pix_th=0.10,freezedetect=n=-50dB:d=0.5,metadata=mode=print:file=-',
        '-an', '-f', 'null', '-')).decode('utf-8', 'replace')
    measured['black_events'] = [dict(kind=k, seconds=float(t)) for k, t in
        re.findall(r'lavfi\.(black_start|black_end)=([0-9.]+)', scan)]
    measured['freeze_events'] = [dict(kind=k, seconds=float(t)) for k, t in
        re.findall(r'lavfi\.freezedetect\.(freeze_start|freeze_end|freeze_duration)=([0-9.]+)', scan)]
    if measured['freeze_events']:
        warnings.append('检测到停滞画面事件；请区分刻意静止与不应出现的冻结。')
    if a:
        measured['audio_rms_db'] = await rms_level(video)
        measured['audio_silent'] = measured['audio_rms_db'] is None
        if measured['audio_silent']:
            warnings.append('实际音轨完全静音或无法测量。')
        delta = abs(float(a.get('start_time', 0)) - float(v.get('start_time', 0)))
        measured['stream_start_delta'] = delta
        if delta > .15:
            errors.append('音视频流起始时间偏差超过 150ms。')
    batched = {}
    if os.environ.get('JINGLIU_BATCH_EVIDENCE') == '1' and run.get('kind') != 'learning':
        timestamps, position = [], 0.0
        for shot in project['shots']:
            timestamps.extend(position+t for t in sample_times(shot['seconds'], position, duration))
            position += shot['seconds']
        batched = await batch_frames(video, folder, timestamps, v)
    measured['frame_extraction'] = 'batch_cfr_lossless' if batched else 'legacy_seek'
    frames, index, offset = [], 0, 0.0
    for shot, spec in zip(project['shots'], run['plan']['shots']):
        agents.check()
        length = shot['seconds']
        times = sample_times(length, offset, duration)
        row = dict(id=spec['id'], start=offset, end=offset + length, samples=[], dialogue=shot['dialogue'])
        if spec.get('render_mode'):
            row['render_mode'] = spec['render_mode']
        colors = []
        for at in times:
            path = batched.get(f'{offset+at:.4f}')
            if path is None:
                path = folder / f'frame-{index:03d}.jpg'
                path.unlink(missing_ok=True)
                await command('ffmpeg', '-v', 'error', '-y', '-ss', f'{offset+at:.4f}', '-i', video,
                              '-frames:v', '1', '-vf', 'scale=360:640:force_original_aspect_ratio=decrease', '-threads', '1', path)
            if not path.is_file():
                shot_error(spec, f"{spec['id']} 在 {offset+at:.2f}s 无法抽帧。", 'camera')
                continue
            with Image.open(path) as im:
                colors.append(ImageStat.Stat(im.convert('L')).mean[0])
            label = f"{spec['id']} / {offset+at:.2f}s"
            frames.append((path, label))
            row['samples'].append(dict(time=round(offset+at, 3), file=path.name))
            index += 1
        if colors:
            row['mean_luminance'] = round(sum(colors) / len(colors), 2)
            if max(colors) < 5:
                warnings.append(f"{spec['id']} 抽帧接近全黑，请审阅是否符合创作意图。")
        if shot['dialogue']:
            if not a:
                shot_error(spec, f"{spec['id']} 有台词但成片没有音频。", 'sound', audio_retake=True)
            else:
                audio = folder / f"{spec['id']}.wav"
                await command('ffmpeg', '-v', 'error', '-y', '-ss', f'{offset:.4f}', '-t', str(length),
                              '-i', video, '-vn', '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le', audio)
                level = await rms_level(audio)
                row['audio_rms_db'] = level
                if level is None:
                    shot_error(spec, f"{spec['id']} 台词音轨完全静音或无法测量。", 'sound', audio_retake=True)
                elif level < -60:
                    warnings.append(f"{spec['id']} 台词音量很低（{level:.1f} dB），请核对可听性。")
                expected = ''.join(words for _, words in engine.dialogue_lines(shot['dialogue']))
                if level is None and run['options'].get('technical_first'):
                    # A silent WAV cannot pass; don't pay a transcription model
                    # to hallucinate words from it. Keep the failure explicit.
                    row['speech'] = dict(expected=expected, heard=None, similarity=None, asr_skipped='完全静音或无法测量')
                    (folder / f"{spec['id']}-asr.json").unlink(missing_ok=True)
                else:
                    transcript, evidence_key = await transcript_evidence(store, run, agents, audio, length, spec['id'])
                    write(folder / f"{spec['id']}-asr.json", {'text': transcript, **evidence_key})
                    similarity = difflib.SequenceMatcher(None, normalized(expected), normalized(transcript), autojunk=False).ratio()
                    row['speech'] = dict(expected=expected, heard=transcript, similarity=round(similarity, 3))
                    if similarity < .75:
                        shot_error(spec, f"{spec['id']} 实际语音与台词相似度 {similarity:.0%}，低于75%。", 'sound', audio_retake=True)
        measured['shots'].append(row)
        offset += length
    timeline = video.with_suffix('.timeline.json')
    if any(s['dialogue'] for s in project['shots']):
        if not timeline.is_file():
            errors.append('缺少实际配音/字幕时间清单，无法证明同步。')
        else:
            timing = json.loads(timeline.read_text(encoding='utf-8'))
            measured['timeline'] = timing
            for line in timing.get('captions', []):
                if not 0 <= line['start'] < line['end'] <= duration + .1:
                    errors.append('字幕时间超出成片范围。')
            if run['options']['subtitles'] and not timing.get('captions'):
                errors.append('要求字幕但未生成字幕时间清单。')
            for segment in timing.get('speech', []):
                if not 0 <= segment['start'] < segment['end'] <= duration + .1:
                    errors.append('配音时间超出成片范围。')
            measured['sync_scope'] = 'ASR逐镜台词匹配、实际配音/字幕时间窗、流起始时间；不证明逐字强制对齐或口型同步。'
    else:
        measured['sync_scope'] = '本片无台词；不适用台词同步检测。'
    sheets = []
    for start in range(0, len(frames), 6):
        sheet = Image.new('RGB', (1080, 1360), '#10141f')
        draw = ImageDraw.Draw(sheet)
        for n, (path, label) in enumerate(frames[start:start+6]):
            with Image.open(path) as im:
                im.thumbnail((354, 632))
                x, y = n % 3 * 360, n // 3 * 680
                sheet.paste(im, (x + (360 - im.width) // 2, y + 28))
                draw.text((x + 8, y + 8), label, fill='white')
        path = folder / f'contact-{start//6:02d}.jpg'
        sheet.save(path, quality=88)
        sheets.append(path)
    # Provide canonical references as actual images too, so identity checking
    # does not rely on a character's name or on a generated prompt alone.
    references = [a for a in project['assets'] if a.get('image')]
    measured['reference_labels'] = [{'id': a['id'], 'name': a['name']} for a in references]
    for start in range(0, len(references), 6):
        sheet = Image.new('RGB', (1080, 1360), '#182436')
        draw = ImageDraw.Draw(sheet)
        for n, asset in enumerate(references[start:start+6]):
            source = studio.media_file(project, asset['image'], {'.png', '.jpg', '.jpeg', '.webp'})
            with Image.open(source) as original:
                im = original.convert('RGB'); im.thumbnail((354, 632))
                x, y = n % 3 * 360, n // 3 * 680
                sheet.paste(im, (x + (360-im.width)//2, y+28))
                draw.text((x+8, y+8), 'REF ' + asset['id'], fill='white')
        path = folder / f'reference-{start//6:02d}.jpg'
        sheet.save(path, quality=90)
        sheets.append(path)
    if not sheets:
        errors.append('没有可审阅的真实画面。')
    measured['passed'] = not errors
    write(folder / 'metrics.json', measured)
    if measured['passed'] and identity is not None:
        # Ensure inputs didn't change while evidence was being measured.
        if identity == await evidence_identity(studio, project, run, video):
            await asyncio.to_thread(save_evidence_receipt, folder, identity, sheets)
    return measured, sheets


async def last_frame(studio, project, shot):
    path = studio.media_file(project, shot['clip'], {'.mp4'})
    target = studio.folder(project['id']) / f"assets/{__import__('uuid').uuid4().hex}.png"
    duration = float((await engine.probe(path))['format']['duration'])
    await command('ffmpeg', '-v', 'error', '-y', '-ss', str(max(0, min(duration, shot['seconds']) - .1)),
                  '-i', path, '-frames:v', '1', '-threads', '1', target)
    return 'assets/' + target.name
