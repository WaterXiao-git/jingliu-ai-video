"""Provider settings are local. Secrets are never returned by an API."""
import copy
import json
import os
from urllib.parse import urlsplit
from .store import write

DEFAULT = {
    'public_experience': True,
    'text': {'base_url': 'https://api.deepseek.com', 'model': 'deepseek-flash',
             'key_env': 'DEEPSEEK_API_KEY', 'thinking': False, 'input_price': 0.30, 'output_price': 1.20,
             'worker_model': '', 'worker_input_price': 0.30, 'worker_output_price': 1.20},
    'vision': {'base_url': 'https://api.deepseek.com', 'model': 'deepseek-flash',
               'key_env': 'DEEPSEEK_API_KEY', 'thinking': False, 'input_price': 0.30, 'output_price': 1.20},
    'asr': {'url': 'https://api.deepseek.com/v1/tools/asr', 'key_env': 'DEEPSEEK_API_KEY',
            'format': 'deepseek', 'model': '', 'price_per_hour': 0.116},
    'limits': {'max_calls': 80, 'max_tokens': 160000, 'max_generations': 30,
               'max_revisions': 2, 'parallel_agents': 3, 'max_cost_usd': 1.0},
}


def endpoint(value):
    parts = urlsplit(str(value))
    if (parts.scheme != 'https' and not (parts.scheme == 'http' and parts.hostname in ('127.0.0.1', 'localhost'))
            or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment):
        raise ValueError('模型地址须为 HTTPS，或本机 HTTP 地址；不能包含账号、查询参数或片段。')
    return str(value).rstrip('/')


class Config:
    def __init__(self, root):
        self.root = root
        self.path = root / 'config.json'
        self.secrets_path = root / 'secrets.json'
        self.value = copy.deepcopy(DEFAULT)
        if self.path.is_file():
            self.update(json.loads(self.path.read_text(encoding='utf-8')), persist=False)

    def key(self, profile):
        env = self.value[profile]['key_env']
        secrets = json.loads(self.secrets_path.read_text(encoding='utf-8')) if self.secrets_path.is_file() else {}
        return os.environ.get(env) or secrets.get(profile) or (secrets.get('text') if env == self.value['text']['key_env'] else '') or ''

    def public(self):
        result = copy.deepcopy(self.value)
        for profile in ('text', 'vision', 'asr'):
            result[profile]['has_key'] = bool(self.key(profile))
        return result

    def update(self, body, persist=True):
        value = copy.deepcopy(self.value)
        if 'public_experience' in body:
            if type(body['public_experience']) is not bool:
                raise ValueError('公开评价参考开关须为布尔值。')
            value['public_experience'] = body['public_experience']
        for profile in ('text', 'vision', 'asr'):
            incoming = body.get(profile, {})
            if not isinstance(incoming, dict):
                raise ValueError('模型配置格式无效。')
            for key in value[profile]:
                if key in incoming:
                    value[profile][key] = incoming[key]
            p = value[profile]
            p['url' if profile == 'asr' else 'base_url'] = endpoint(p['url' if profile == 'asr' else 'base_url'])
            if not isinstance(p['key_env'], str) or not p['key_env'].isidentifier():
                raise ValueError('API Key 环境变量名无效。')
            if profile != 'asr' and (not isinstance(p['model'], str) or not p['model'].strip() or len(p['model']) > 120):
                raise ValueError('请填写模型 ID。')
            if profile == 'text' and (not isinstance(p['worker_model'], str) or len(p['worker_model']) > 120):
                raise ValueError('协作小模型 ID 格式无效。')
            if profile == 'text':
                p['worker_model'] = p['worker_model'].strip()
            for key in ('input_price', 'output_price', 'price_per_hour', 'worker_input_price', 'worker_output_price'):
                if key in p:
                    p[key] = float(p[key])
                    if not 0 <= p[key] <= 10000:
                        raise ValueError('价格配置无效。')
        if value['asr']['format'] not in ('deepseek', 'openai'):
            raise ValueError('ASR 格式须为 deepseek 或 openai。')
        if value['asr']['format'] == 'openai' and not str(value['asr']['model']).strip():
            raise ValueError('OpenAI 兼容 ASR 须填写模型 ID。')
        for key, low, high in (('max_calls', 5, 500), ('max_tokens', 1000, 2000000),
                               ('max_generations', 1, 200), ('max_revisions', 0, 5), ('parallel_agents', 1, 6)):
            v = body.get('limits', {}).get(key, value['limits'][key])
            if type(v) is not int or not low <= v <= high:
                raise ValueError(f'{key} 须在 {low}–{high} 范围内。')
            value['limits'][key] = v
        cost = float(body.get('limits', {}).get('max_cost_usd', value['limits']['max_cost_usd']))
        if not 0.01 <= cost <= 1000:
            raise ValueError('单任务费用上限须为 0.01–1000 美元。')
        value['limits']['max_cost_usd'] = cost
        if persist:
            secrets = json.loads(self.secrets_path.read_text(encoding='utf-8')) if self.secrets_path.is_file() else {}
            for profile in ('text', 'vision', 'asr'):
                key = body.get(profile, {}).get('api_key')
                if key is not None:
                    if not isinstance(key, str) or len(key) > 4096 or '\n' in key or '\r' in key:
                        raise ValueError('API Key 格式无效。')
                    secrets[profile] = key.strip()
            write(self.secrets_path, secrets)
            try:
                self.secrets_path.chmod(0o600)
            except OSError:
                pass
            write(self.path, value)
        self.value = value
        return self.public()
