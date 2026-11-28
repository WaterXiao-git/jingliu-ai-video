"""The viewer baseline contains real native-scale annotations, not fake watches."""
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'studio'))
from autopilot import public_corpus


class PublicExperience(unittest.TestCase):
    def test_complete_pinned_corpus_keeps_three_raters_and_native_scales(self):
        data = public_corpus.corpus()
        self.assertEqual(len(data['cases']), 619)
        self.assertEqual(sum(len(c['ratings']) for c in data['cases']), 2476)
        self.assertEqual(data['human_assessment_count'], 7428)
        self.assertEqual({c['id'] for c in data['cases']}, {str(i) for i in range(619)})
        for case in data['cases']:
            self.assertEqual(len(case['ratings']), 4)
            for rating in case['ratings'].values():
                self.assertNotIn('audio_visual', rating)
                for dimension in ('static_quality', 'temporal_quality', 'alignment'):
                    self.assertEqual(len(rating[dimension]), 3)
                    self.assertTrue(all(type(v) is int and 1 <= v <= 5 for v in rating[dimension]))
                for values in rating['fine_grained_alignment'].values():
                    self.assertEqual(len(values), 3)
                    self.assertTrue(all(v is None or type(v) is int and 1 <= v <= 3 for v in values))
        first = public_corpus.case('0')
        self.assertEqual(first['prompt'], 'a person jumps from building')
        self.assertEqual(first['ratings']['cogvideo']['static_quality'], [2, 2, 2])
        self.assertEqual(first['ratings']['cogvideo']['temporal_quality'], [2, 1, 4])
        self.assertEqual(len(data['sources']), 13)
        self.assertTrue(all(len(s['sha256']) == 64 and 'main/' not in s['url'] for s in data['sources']))
        self.assertEqual(data['license'], 'CC-BY-4.0')

    def test_cross_language_retrieval_is_bounded_and_not_a_current_film_score(self):
        result = public_corpus.retrieve('俯视', '其他', 99)
        self.assertEqual(len(result), 3)
        for item in result:
            self.assertEqual(item['scope'], 'public-reference')
            self.assertEqual(item['content']['origin'], 'public-human-evaluation')
            self.assertIn('camera view', item['content']['categories'])
            self.assertNotIn('scores', item['content'])
            self.assertNotIn('audio_visual', json.dumps(item))
            self.assertEqual(item['content']['raters_per_video'], 3)
        # Public taxonomy must not mutate the fixed dataset or acquire user records.
        raw = (ROOT / 'studio/autopilot/public-experience.json').read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), public_corpus.CORPUS_SHA256)
        self.assertLess(len(json.dumps(result, ensure_ascii=False)), 7500)

    def test_corruption_and_out_of_range_cases_fail_without_inventing_fallback(self):
        for index in ('-1', '619', '../0', 'x'):
            with self.assertRaises(ValueError): public_corpus.case(index)
        public_corpus.corpus.cache_clear()
        try:
            with patch.object(Path, 'read_bytes', return_value=b'{}'):
                with self.assertRaisesRegex(ValueError, '校验失败'): public_corpus.summary()
        finally:
            public_corpus.corpus.cache_clear()
        self.assertEqual(public_corpus.summary()['video_count'], 2476)
