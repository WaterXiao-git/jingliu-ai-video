"""Phase 5: scoped audio takes, explicit identifiers and actual SRT parity."""
import copy
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'studio'))
import engine
from autopilot import media
from autopilot.models import PreparedImages


class CriticalIdentifiers(unittest.TestCase):
    def test_fuzzy_similarity_cannot_accept_wrong_or_missing_scene_number(self):
        expected = '镜流切到 Scene 2，信号已确认。'
        self.assertEqual(media.critical_ids(expected), [['scene',2]])
        self.assertEqual(media.critical_ids('镜流切到 Scene two，信号已确认。'), [['scene',2]])
        self.assertNotEqual(media.critical_ids(expected), media.critical_ids('镜流切到 Scene 3，信号已确认。'))
        self.assertNotEqual(media.critical_ids(expected), media.critical_ids('镜流切到 Scene，信号已确认。'))
        self.assertEqual(media.critical_ids('场景十二，镜头二十。'), [['scene',12],['shot',20]])
        self.assertEqual(media.critical_ids('a screenshot 2; scene twice; 2 apples; 镜头一转'), [])

    def test_actual_subtitle_file_and_paired_audio_timing(self):
        project = {'shots':[{'id':'a','seconds':4,'dialogue':'旁白：你好信号'}]}
        opts = {'subtitles':True, 'audio':'tts'}
        timing = {'shots':[{'id':'a','start':0,'end':4}],
                  'captions':[{'shot_id':'a','start':.1,'end':.7,'text':'你好信号'}],
                  'speech':[{'shot_id':'a','start':.1,'end':.7,'speed':1}]}
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'clip.srt'
            path.write_text('1\n00:00:00,100 --> 00:00:00,700\n你好信号\n',encoding='utf-8')
            self.assertEqual(media.validate_timing(timing,project,opts,4,path), [])
            path.write_text('1\n00:00:01,100 --> 00:00:01,700\n你好信号\n',encoding='utf-8')
            self.assertTrue(any('SRT' in e for e in media.validate_timing(timing,project,opts,4,path)))
            shifted=copy.deepcopy(timing)
            shifted['captions'][0].update(start=1.1,end=1.7)
            errors=media.validate_timing(shifted,project,opts,4,path)
            self.assertTrue(any('时间窗不一致' in e for e in errors))
            shifted['speech'][0].update(start=1.1,end=1.7)
            shifted['captions'][0]['text']='错字'
            self.assertTrue(any('冻结台词' in e for e in media.validate_timing(shifted,project,opts,4,path)))
            shifted['captions'][0]['shot_id']='missing'
            self.assertTrue(media.validate_timing(shifted,project,opts,4,path))
            self.assertTrue(media.validate_timing([],project,opts,4,path))

    def test_image_snapshot_byte_identity_even_if_source_changes(self):
        import base64
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'image.jpg'
            path.write_bytes(b'original image')
            prepared=PreparedImages.from_paths([path])
            path.write_bytes(b'changed image')
            self.assertEqual(prepared[0][0],b'original image')
            self.assertEqual(base64.b64decode(prepared[0][1].split(',')[1]),b'original image')


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg needed')
class AudioTakes(unittest.IsolatedAsyncioTestCase):
    async def test_single_scan_retains_black_freeze_and_audio_decode(self):
        import re
        with tempfile.TemporaryDirectory() as temp:
            video=Path(temp)/'black.mp4'
            await engine.command('ffmpeg','-v','error','-y','-f','lavfi','-i','color=black:s=160x90:r=24:d=2',
                '-f','lavfi','-i','sine=frequency=440:duration=2','-c:v','libx264','-c:a','aac','-shortest',video)
            filt='blackdetect=d=0.35:pix_th=0.10,freezedetect=n=-50dB:d=0.5,metadata=mode=print:file=-'
            await engine.command('ffmpeg','-v','error','-xerror','-i',video,'-f','null','-')
            old=await engine.command('ffmpeg','-v','error','-i',video,'-vf',filt,'-an','-f','null','-')
            new=await engine.command('ffmpeg','-v','error','-xerror','-i',video,'-vf',filt,
                                     '-map','0:v:0','-map','0:a?','-f','null','-')
            pattern=rb'lavfi\.(?:black_start|black_end|freezedetect\.(?:freeze_start|freeze_end|freeze_duration))=[0-9.]+'
            matches=re.findall(pattern,old)
            self.assertTrue(any(b'black_start' in e for e in matches))
            self.assertTrue(any(b'freeze_start' in e for e in matches))
            self.assertEqual(matches,re.findall(pattern,new))

    async def test_six_shots_retake_only_one_and_corrupt_cache_regenerates(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            prefix='a'*32
            a, b=prefix+'/revision-0',prefix+'/revision-1'
            shots=[dict(id=str(i),dialogue=f'旁白：第 {i} 段台词',seconds=2) for i in range(6)]
            project={'assets':[]}
            calls=[]
            async def synth(words,voice,path):
                calls.append(words)
                await engine.command('ffmpeg','-v','error','-y','-f','lavfi','-i',
                    f'sine=frequency={400+len(calls)*20}:duration=0.4','-c:a','pcm_s16le',path)
            initial=dict(voice='local-zh-female',speech_preflight=a,speech_shots=shots)
            retake=dict(voice='local-zh-female',speech_preflight=b,speech_shots=shots,
                        speech_tokens={s['id']:b if s['id']=='2' else a for s in shots})
            with patch('engine.synthesize',synth):
                await engine.preflight_speech(root,project,initial,lambda *_:None)
                self.assertEqual(len(calls),6)
                old_bytes={p.name:p.read_bytes() for p in engine.speech_folder(root,a).glob('*.wav')}
                await engine.preflight_speech(root,project,retake,lambda *_:None)
                self.assertEqual(calls[6:],['第 2 段台词'])
                self.assertEqual(retake['performance'],{'speech_cache_hits':5,'speech_cache_misses':1})
                new_files=list(engine.speech_folder(root,b).glob('*.wav'))
                self.assertEqual(len(new_files),1)
                self.assertNotEqual(new_files[0].read_bytes(),old_bytes[new_files[0].name])
                self.assertEqual(old_bytes,{p.name:p.read_bytes() for p in engine.speech_folder(root,a).glob('*.wav')})
                await engine.preflight_speech(root,project,retake,lambda *_:None)
                self.assertEqual(len(calls),7)
                new_files[0].write_bytes(b'corrupt')
                await engine.preflight_speech(root,project,retake,lambda *_:None)
                self.assertEqual(calls[7:],['第 2 段台词'])
