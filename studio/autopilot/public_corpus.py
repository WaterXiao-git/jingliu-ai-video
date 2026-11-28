"""Small, attributed public human-rating corpus, separate from user memories."""
import copy
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re

CORPUS_SHA256 = '05e56d18b5d128c19f9465443ba195655131cab86e75c52f479209b3e978a72f'
# Search translations only. These are not additional human annotations or genre labels.
TAGS = {
    'people': '人物 人员 人类 表演 对话', 'animals': '动物 宠物',
    'artifacts': '物品 产品 机器 机器人', 'buildings & infrastructure': '建筑 城市 街道 车站',
    'food & beverage': '食物 饮料 烹饪', 'illustrations': '插画 绘画 动画',
    'plants': '植物 花 草 树', 'scenery & natural objects': '风景 自然 山 水 海 天空',
    'vehicles': '车辆 汽车 飞机 船 交通', 'actions': '动作 活动 行为',
    'kinetic motions': '运动 移动 动态', 'fluid motions': '流体 水流 烟雾',
    'light change': '灯光 光线 明暗', 'camera view': '镜头 运镜 景别 俯视 视角',
    'color': '颜色 色彩', 'quantity': '数量 数目', 'speed': '速度 快慢',
    'motion direction': '方向 移动 连续', 'event order': '顺序 衔接 先后 时间',
}
GENRE_TAGS = {
    '科普': {'artifacts', 'quantity', 'actions'}, '剧情': {'people', 'actions', 'event order'},
    '广告': {'artifacts', 'color', 'camera view'}, '治愈': {'plants', 'scenery & natural objects', 'fluid motions'},
    '悬疑': {'light change', 'event order'}, '喜剧': {'people', 'actions'},
    '纪录': {'people', 'animals', 'scenery & natural objects'}, '音乐': {'kinetic motions', 'speed', 'light change'},
    '动画': {'illustrations', 'animals', 'artifacts'}, '旅行': {'scenery & natural objects', 'buildings & infrastructure', 'vehicles'},
    '教程': {'actions', 'event order', 'artifacts'}, '其他': set(),
}


@lru_cache(maxsize=1)
def corpus():
    raw = Path(__file__).with_name('public-experience.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != CORPUS_SHA256:
        raise ValueError('公开评价参考包校验失败，请重新安装完整版本。')
    data = json.loads(raw)
    if data.get('schema') != 1 or len(data.get('cases', [])) != data['prompt_count']:
        raise ValueError('公开评价参考包格式无效。')
    return data


def summary():
    return dict({key: value for key, value in corpus().items() if key != 'cases'}, sha256=CORPUS_SHA256)


def case(index):
    if not isinstance(index, str) or not re.fullmatch(r'[0-9]{1,3}', index) or not 0 <= int(index) < corpus()['prompt_count']:
        raise ValueError('公开评价案例索引无效。')
    return copy.deepcopy(corpus()['cases'][int(index)])


def retrieve(query, genre, limit=3):
    """Rank on translated taxonomy and prompt words; never fabricate observations.

    Return native human scores, not invented 0–100 quality or AV scores. Cases
    are contextual calibration examples, never evidence that the new film passes.
    """
    data = corpus()
    query = str(query).casefold()[:10000]
    terms = set(re.findall(r'[a-z0-9_]{2,}', query))
    preferred = GENRE_TAGS.get(genre, set())
    ranked = []
    for row in data['cases']:
        categories = {tag for key in ('major_content', 'attributes') for tags in row[key].values() if tags for tag in tags}
        translated = sum(any(word in query for word in TAGS.get(tag, '').split()) for tag in categories)
        matched = len(terms & set(re.findall(r'[a-z0-9_]{2,}', row['prompt'].casefold())))
        score = translated * 4 + matched * 3 + len(categories & preferred)
        # A native-scale contrast is useful when otherwise equally relevant.
        means = [sum(v['temporal_quality']) / 3 for v in row['ratings'].values()]
        spread = max(means) - min(means)
        ranked.append((score, spread, int(row['id']), row, categories))
    ranked.sort(key=lambda item: (-item[0], -item[1], item[2]))
    selected, prompts = [], set()
    for _, _, _, row, categories in ranked:
        if row['prompt'] in prompts:
            continue
        prompts.add(row['prompt'])
        ratings = {}
        for model, values in row['ratings'].items():
            ratings[model] = {dimension: round(sum(values[dimension])/len(values[dimension]), 3)
                              for dimension in ('static_quality', 'temporal_quality', 'alignment')}
            if values['fine_grained_alignment']:
                ratings[model]['fine_grained_alignment'] = {
                    key: round(sum(v for v in vs if v is not None)/sum(v is not None for v in vs), 3)
                    for key, vs in values['fine_grained_alignment'].items() if any(v is not None for v in vs)}
        content = dict(origin='public-human-evaluation', source=data['evaluation_source'], license=data['license'],
                       corpus_sha256=CORPUS_SHA256, prompt=row['prompt'], categories=sorted(categories),
                       native_scales=data['native_scales'], mean_human_ratings=ratings, raters_per_video=3,
                       coverage=data['coverage'],
                       lessons='比较同一提示下的静态质量、时序质量和内容对齐分数，分别核对新片；历史分数不能代替新片证据。')
        selected.append(dict(id='fetv:'+row['id'], scope='public-reference', kind='viewing',
                             name='FETV公开人工评价 · '+row['id'], content=content))
        if len(selected) >= min(3, max(1, limit)):
            break
    return selected
