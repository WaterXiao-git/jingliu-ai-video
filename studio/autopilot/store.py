"""Run journals and explicitly scoped local memory."""
import copy
import json
import math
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
            CREATE INDEX IF NOT EXISTS memory_public_recent ON memory(scope, kind, created DESC);
            CREATE INDEX IF NOT EXISTS memory_project_recent ON memory(project, topic, kind, created DESC);
        ''')
        self.db.commit()

    def close(self):
        self.db.close()

    def folder(self, project, run):
        return self.data / 'projects' / identifier(project) / 'autopilot' / identifier(run)

    def save(self, run):
        run['updated'] = time.time()
        name = 'learning.json' if run.get('kind') == 'learning' else 'run.json'
        write(self.folder(run['project_id'], run['id']) / name, run)

    def get(self, project, run):
        path = self.folder(project, run) / 'run.json'
        if not path.is_file():
            path = self.folder(project, run) / 'learning.json'
        if not path.is_file():
            raise ValueError('创作任务不存在。')
        return json.loads(path.read_text(encoding='utf-8'))

    def runs(self, project=None):
        base = self.data / 'projects'
        prefix = f'{identifier(project) if project else "*"}/autopilot/*'
        paths = list(base.glob(prefix+'/run.json')) + list(base.glob(prefix+'/learning.json'))
        return sorted((json.loads(p.read_text(encoding='utf-8')) for p in paths),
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

    def remember(self, scope, project, topic, kind, name, content, *, memory_id=None):
        if scope not in ('global', 'project') or kind not in ('preference', 'style', 'viewing'):
            raise ValueError('记忆范围或类型无效。')
        if scope == 'project':
            identifier(project)
        else:
            project = ''
        if not isinstance(content, dict) or len(json.dumps(content, ensure_ascii=False, allow_nan=False).encode('utf-8')) > 20000:
            raise ValueError('记忆须为 JSON 对象，单条最多 20 KB。')
        if not str(name).strip() or not str(topic).strip():
            raise ValueError('请填写名称和主题。')
        item = dict(id=identifier(memory_id) if memory_id else uuid.uuid4().hex, scope=scope, project=project, topic=str(topic)[:120],
                    kind=kind, name=str(name)[:120], content=copy.deepcopy(content), created=time.time())
        with self.db:
            self.db.execute('''INSERT INTO memory VALUES (:id,:scope,:project,:topic,:kind,:name,:content,:created)
                            ON CONFLICT(id) DO UPDATE SET name=excluded.name, content=excluded.content,
                            created=excluded.created''',
                            dict(item, content=json.dumps(content, ensure_ascii=False)))
        return item

    def memories(self, project, *, limit=None, offset=0, kind=None):
        identifier(project)
        if kind is not None and kind not in ('preference', 'style', 'viewing'):
            raise ValueError('记忆类型无效。')
        sql = "SELECT * FROM memory WHERE (scope='global' OR project=?)"
        args = [project]
        if kind:
            sql += ' AND kind=?';args.append(kind)
        sql += ' ORDER BY created DESC'
        if limit is not None:
            sql += ' LIMIT ? OFFSET ?';args.extend([max(1,min(2000,int(limit))),max(0,int(offset))])
        rows = self.db.execute(sql, args)
        return [dict(row, content=json.loads(row['content'])) for row in rows]

    def forget(self, project, memory_id):
        identifier(project); identifier(memory_id)
        with self.db:
            self.db.execute("DELETE FROM memory WHERE id=? AND (scope='global' OR project=?)", (memory_id, project))

    def context(self, project, topic, inherit=''):
        # No sibling project's raw context is ever loaded. Styles cross projects only
        # after explicit promotion to global scope and explicit selection by ID.
        identifier(project)
        def decoded(rows):
            return [dict(row, content=json.loads(row['content'])) for row in rows]
        selected = decoded(self.db.execute('''SELECT * FROM memory WHERE kind='preference'
            AND (scope='global' OR (project=? AND topic=?)) ORDER BY (topic=?) DESC,created DESC LIMIT 15''', (project,topic,topic)))
        if inherit:
            identifier(inherit)
            candidates = decoded(self.db.execute("SELECT * FROM memory WHERE id=? AND kind='style' AND (scope='global' OR project=?)", (inherit,project)))
            style = candidates[0] if candidates else None
            if not style or style['topic'] != topic:
                raise ValueError('只能显式继承相同主题的可见风格包。')
            selected.append(style)
        selected += decoded(self.db.execute('''SELECT * FROM memory WHERE kind='viewing' AND topic=?
            AND (scope='global' OR project=?) ORDER BY created DESC LIMIT 8''', (topic,project)))
        return [{k: m[k] for k in ('id', 'scope', 'kind', 'name', 'content')} for m in selected[:24]]

    def experiences(self, project, topic, genre, query='', limit=8):
        """Retrieve public experience by genre/topic; private notes never cross themes.

        Bounded candidates keep a large SQLite library out of every LLM prompt.
        This is lexical retrieval, not a claim of a trained video quality model.
        """
        identifier(project)
        public = list(self.db.execute('''SELECT * FROM memory WHERE kind='viewing' AND scope='global'
            AND (topic=? OR content LIKE ?) ORDER BY created DESC LIMIT 1500''', (topic,'%"genre": '+json.dumps(genre,ensure_ascii=False)+'%')))
        private = list(self.db.execute('''SELECT * FROM memory WHERE kind='viewing' AND project=? AND topic=?
            ORDER BY created DESC LIMIT 500''', (project,topic)))
        rows = public + private
        source = str(query).casefold()[:200]
        terms = set(re.findall(r'[a-z0-9_]{2,}', source))
        chinese = ''.join(re.findall(r'[\u4e00-\u9fff]', source))
        terms.update(chinese[i:i+2] for i in range(len(chinese)-1))
        ranked = []
        for row in rows:
            item = dict(row, content=json.loads(row['content']))
            body = item['content']
            searchable = (item['name'] + json.dumps(body, ensure_ascii=False)).casefold()
            overlap = sum(t in searchable for t in terms) / max(1, len(terms))
            score = (8 if item['topic'] == topic else 0) + (4 if body.get('genre') == genre else 0) + overlap
            if score <= .05:
                continue
            ranked.append((score, item['created'], item))
        ranked.sort(key=lambda row: (row[0], row[1]), reverse=True)
        results = []
        for _, _, item in ranked[:min(16, max(1, limit))]:
            content = item['content']
            # Detailed evidence stays in the database/artifacts; a bounded digest
            # avoids a large viewing library overwhelming every planning prompt.
            concise = {key: str(content[key])[:bound] for key, bound in
                (('source', 500), ('genre', 100), ('summary', 500), ('coverage', 300)) if key in content}
            lessons = content.get('lessons', '')
            concise['lessons'] = [str(v)[:250] for v in lessons[:6]] if isinstance(lessons, list) else str(lessons)[:1600]
            if isinstance(content.get('scores'), dict):
                concise['scores'] = {k: v for k, v in content['scores'].items() if v is None or
                                     isinstance(v, (int, float)) and math.isfinite(v)}
            if content.get('media_sha256'):
                concise['media_sha256'] = str(content['media_sha256'])[:64]
            results.append(dict(id=item['id'], scope=item['scope'], kind=item['kind'], name=item['name'], content=concise))
        return results

