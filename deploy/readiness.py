"""Read-only deployment state; never starts a service or selects a cloud backend."""
import hashlib
import json
from pathlib import Path

from doctor import ROOT, SPEC


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def input_snapshot(runtime, config):
    comfy = Path(config['comfy'])
    files = [runtime / 'runtime.json', Path(config['python']), comfy / 'main.py',
             ROOT / SPEC['workflow'], ROOT / 'deploy/deploy-spec.yaml']
    files += [comfy / 'models' / item['target'] for item in SPEC['models']]
    result = []
    for path in files:
        stat = path.stat()
        if not path.is_file():
            raise ValueError(f'不是文件: {path}')
        result.append({'path': str(path.resolve()), 'bytes': stat.st_size, 'mtime_ns': stat.st_mtime_ns})
    for item, saved in zip(SPEC['models'], result[5:]):
        sizes = {v['bytes'] for v in [item, *item.get('compatible_files', [])]}
        if saved['bytes'] not in sizes:
            raise ValueError(f"模型文件大小不符: {saved['path']}")
    return {'files': result, 'config_sha256': digest(runtime / 'runtime.json'),
            'workflow_sha256': digest(ROOT / SPEC['workflow']),
            'spec_sha256': digest(ROOT / 'deploy/deploy-spec.yaml')}


def record_verification(runtime, config, evidence):
    """Called only after actual local video, speech, subtitle and decode checks pass."""
    verification = json.loads((evidence / 'verification.json').read_text(encoding='utf-8'))
    if verification.get('video_generated') is not True:
        return
    if not verification.get('video_job_id') or not verification.get('export_job_id'):
        raise ValueError('真实视频验收缺少任务记录。')
    names = ('h3-clip.mp4', 'export.mp4', 'export.srt', 'media.json', 'verification.json')
    receipt = {'schema_version': 1, 'backend': 'local-comfy-h3',
               'inputs': input_snapshot(runtime, config),
               'artifacts': {name: digest(evidence / name) for name in names}}
    temporary = evidence / 'local-receipt.tmp'
    temporary.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(evidence / 'local-receipt.json')


def inspect_local(runtime):
    runtime = runtime.resolve()
    report = {'target': str(runtime), 'ready': False, 'backend': 'local-comfy-h3',
              'cloud_video_fallback': False,
              'scope': 'Recorded local smoke test and unchanged file metadata; not a live GPU check.',
              'next_action': 'doctor_then_plan_install'}
    if not (runtime / 'runtime.json').is_file():
        return dict(report, state='not_installed', message='未找到运行配置；先检查本机并制定安装计划。')
    try:
        config = json.loads((runtime / 'runtime.json').read_text(encoding='utf-8'))
        snapshot = input_snapshot(runtime, config)
        ports = config['ports']
        if not isinstance(ports, dict) or any(type(ports.get(name)) is not int or not 1024 <= ports[name] <= 65535
               for name in ('studio', 'comfy')):
            raise ValueError('本机服务端口配置无效。')
    except (OSError, ValueError, KeyError, TypeError) as error:
        return dict(report, state='incomplete', message=f'运行配置或模型不完整: {error}')
    report.update(studio_url=f"http://127.0.0.1:{ports['studio']}", next_action='verify_video')
    for path in sorted((runtime / 'acceptance').glob('*/local-receipt.json'), reverse=True):
        try:
            receipt = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(receipt, dict):
                continue
            expected = {'h3-clip.mp4', 'export.mp4', 'export.srt', 'media.json', 'verification.json'}
            artifacts = receipt['artifacts']
            if (not isinstance(artifacts, dict) or receipt.get('schema_version') != 1 or receipt.get('backend') != report['backend']
                    or receipt.get('inputs') != snapshot or set(artifacts) != expected):
                continue
            if any(digest(path.parent / name) != artifacts[name] for name in expected):
                continue
            verification = json.loads((path.parent / 'verification.json').read_text(encoding='utf-8'))
            if (not isinstance(verification, dict) or verification.get('video_generated') is not True or not verification.get('video_job_id')
                    or not verification.get('export_job_id')):
                continue
            return dict(report, ready=True, state='verified_local', next_action='start',
                        receipt=str(path), message='本机视频出片验收记录有效；可启动工作台。')
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return dict(report, state='needs_verification',
                message='文件已找到，但缺少与当前配置匹配的真实视频验收记录；执行 verify --video。')
