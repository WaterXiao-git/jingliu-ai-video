"""Run journals and explicitly scoped local memory."""
import copy
import json
import re
import sqlite3
import time
import uuid
from pathlib import Path


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-f0-9]{32}', value):
        raise ValueError('无效的项目或任务 ID。')
    return value


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


class Store:
    def __init__(self, data):
        self.data = Path(data)
        self.root = self.data / 'autopilot'
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.root / 'memory.sqlite3')
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS memory (
              id TEXT PRIMARY KEY, scope TEXT NOT NULL, project TEXT NOT NULL,
              topic TEXT NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL,
              content TEXT NOT NULL, created REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS memory_scope ON memory(scope, project, topic, kind);
        ''')
        self.db.commit()

    def close(self):
        self.db.close()

    def folder(self, project, run):
        return self.data / 'projects' / identifier(project) / 'autopilot' / identifier(run)

    def save(self, run):
        run['updated'] = time.time()
        write(self.folder(run['project_id'], run['id']) / 'run.json', run)

    def get(self, project, run):
        path = self.folder(project, run) / 'run.json'
        if not path.is_file():
            raise ValueError('创作任务不存在。')
        return json.loads(path.read_text(encoding='utf-8'))

    def runs(self, project=None):
        base = self.data / 'projects'
        pattern = f'{identifier(project) if project else "*"}/autopilot/*/run.json'
        return sorted((json.loads(p.read_text(encoding='utf-8')) for p in base.glob(pattern)),
                      key=lambda r: r['created'], reverse=True)

    def event(self, run, sender, recipient, kind, content):
        item = dict(sequence=run.get('event_count', 0) + 1, time=time.time(),
                    sender=sender, recipient=recipient, kind=kind, content=content)
        path = self.folder(run['project_id'], run['id']) / 'events.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a', encoding='utf-8') as out:
            out.write(json.dumps(item, ensure_ascii=False) + '\n')
        run['event_count'] = item['sequence']
        self.save(run)
        return item

    def events(self, project, run, after=0):
        path = self.folder(project, run) / 'events.jsonl'
        if not path.is_file():
            return []
        return [item for line in path.read_text(encoding='utf-8').splitlines()
                if (item := json.loads(line))['sequence'] > after][-250:]

    def remember(self, scope, project, topic, kind, name, content):
        if scope not in ('global', 'project') or kind not in ('preference', 'style', 'viewing'):
            raise ValueError('记忆范围或类型无效。')
        if scope == 'project':
            identifier(project)
        else:
            project = ''
        if not isinstance(content, dict) or len(json.dumps(content)) > 20000:
            raise ValueError('记忆须为 JSON 对象，单条最多 20 KB。')
        if not str(name).strip() or not str(topic).strip():
            raise ValueError('请填写名称和主题。')
        item = dict(id=uuid.uuid4().hex, scope=scope, project=project, topic=str(topic)[:120],
                    kind=kind, name=str(name)[:120], content=copy.deepcopy(content), created=time.time())
        with self.db:
            self.db.execute('INSERT INTO memory VALUES (:id,:scope,:project,:topic,:kind,:name,:content,:created)',
                            dict(item, content=json.dumps(content, ensure_ascii=False)))
        return item

    def memories(self, project):
        identifier(project)
        rows = self.db.execute("SELECT * FROM memory WHERE scope='global' OR project=? ORDER BY created DESC", (project,))
        return [dict(row, content=json.loads(row['content'])) for row in rows]

    def forget(self, project, memory_id):
        identifier(project); identifier(memory_id)
        with self.db:
            self.db.execute("DELETE FROM memory WHERE id=? AND (scope='global' OR project=?)", (memory_id, project))

    def context(self, project, topic, inherit=''):
        # No sibling project's raw context is ever loaded. Styles cross projects only
        # after explicit promotion to global scope and explicit selection by ID.
        items = self.memories(project)
        selected = [m for m in items if m['kind'] == 'preference' and
                    (m['scope'] == 'global' or m['topic'] == topic)]
        if inherit:
            style = next((m for m in items if m['id'] == inherit and m['kind'] == 'style'), None)
            if not style or style['topic'] != topic:
                raise ValueError('只能显式继承相同主题的可见风格包。')
            selected.append(style)
        selected += [m for m in items if m['kind'] == 'viewing' and m['topic'] == topic][:8]
        return [{k: m[k] for k in ('id', 'scope', 'kind', 'name', 'content')} for m in selected[:24]]

