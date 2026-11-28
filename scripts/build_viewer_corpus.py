"""Reproduce the bundled FETV human-rating reference pack; no videos or models.

Usage: python scripts/build_viewer_corpus.py --source-dir build/fetv-source
Use --download to fetch only the pinned public annotation files (~1.3 MB).
"""
import argparse
import hashlib
import json
from pathlib import Path
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
PINS = {'FETV': 'b11d85c4e25e9502f5050f4bb3216eb7d4bd6251',
        'FETV-EVAL': '1385218bc92899e85aae0941888d8ddcf94bd65d'}
MODELS = ('cogvideo', 'damo-text2video', 'text2video-zero', 'zeroscope')
DIMENSIONS = ('static_quality', 'temporal_quality', 'alignment')


def compile_corpus(source_dir, download=False):
    sources = []

    def read(repo, name):
        url = f'https://raw.githubusercontent.com/llyx97/{repo}/{PINS[repo]}/{name}'
        path = source_dir / repo / name
        if download and not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            with urllib.request.urlopen(url, timeout=25) as response:
                raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ValueError('Annotation file exceeded expected size')
            path.write_bytes(raw)
        raw = path.read_bytes()
        sources.append(dict(url=url, sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw)))
        return raw.decode('utf-8')

    metadata = [json.loads(line) for line in read('FETV', 'fetv_data.json').splitlines() if line.strip()]
    if len(metadata) != 619:
        raise ValueError('Pinned FETV must contain 619 prompts')
    ratings = {}
    for model in MODELS:
        ratings[model] = []
        for human in range(3):
            rows = {}
            raw = read('FETV-EVAL', f'manual_eval_results/human{human}/manual_eval_results_{model}.json')
            for line in raw.splitlines():
                value = json.loads(line)
                if len(value) != 1 or any(k in rows for k in value):
                    raise ValueError('Duplicate or ambiguous rating index')
                rows.update(value)
            if set(rows) != {str(i) for i in range(619)}:
                raise ValueError('Missing rating index')
            ratings[model].append(rows)
    cases = []
    for index, meta in enumerate(metadata):
        row = dict(id=str(index), prompt=meta['prompt'], video_id=meta['video_id'],
                   major_content=meta['major content'], attributes=meta['attribute control'],
                   complexity=meta['prompt complexity'], ratings={})
        for model in MODELS:
            values = [ratings[model][human][str(index)] for human in range(3)]
            if any(str(v['video_id']) != str(meta['video_id']) for v in values):
                raise ValueError('Prompt/rating index mismatch')
            combined = {dimension: [v[dimension] for v in values] for dimension in DIMENSIONS}
            if any(type(v) is not int or not 1 <= v <= 5 for vs in combined.values() for v in vs):
                raise ValueError('Invalid native 1–5 human score')
            attributes = sorted({key for v in values for key in v.get('fine-grained_alignment', {})})
            fine = {key: [v.get('fine-grained_alignment', {}).get(key) for v in values] for key in attributes}
            if any(v is not None and (type(v) is not int or not 1 <= v <= 3) for vs in fine.values() for v in vs):
                raise ValueError('Invalid native 1–3 fine-grained score')
            combined['fine_grained_alignment'] = fine
            row['ratings'][model] = combined
        cases.append(row)
    return dict(schema=1, name='FETV 2023 公开人工视频评价', license='CC-BY-4.0',
                license_url='https://creativecommons.org/licenses/by/4.0/',
                attribution='Yuanxin Liu, Lei Li, Shuhuai Ren, Rundong Gao, Shicheng Li, Sishuo Chen, Xu Sun, Lu Hou (2023). FETV.',
                source='https://github.com/llyx97/FETV', evaluation_source='https://github.com/llyx97/FETV-EVAL',
                prompt_count=619, video_count=2476, human_assessment_count=7428, raters_per_video=3,
                native_scales={'static_quality':[1,5], 'temporal_quality':[1,5], 'alignment':[1,5], 'fine_grained_alignment':[1,3]},
                coverage='公开的人工评价记录；本 Agent 未重新观看这些视频。无音频、字幕或口型同步标注。',
                changes='按提示索引连接元数据与四个生成模型的三位评价者分数；保留原始评分，去掉媒体下载地址。不包含视频。',
                sources=sources, cases=cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-dir', type=Path, required=True)
    parser.add_argument('--download', action='store_true')
    parser.add_argument('--output', type=Path, default=ROOT / 'studio' / 'autopilot' / 'public-experience.json')
    args = parser.parse_args()
    result = compile_corpus(args.source_dir, args.download)
    raw = (json.dumps(result, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(raw)
    print(json.dumps(dict(prompts=result['prompt_count'], videos=result['video_count'],
                          assessments=result['human_assessment_count'], bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())))


if __name__ == '__main__':
    main()
