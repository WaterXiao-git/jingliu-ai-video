"""Phase 6 graph guards and actual sampling evidence."""
import copy
import json
import tempfile
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'studio'))
sys.path.insert(0,str(ROOT/'scripts'))
import engine
import performance
import profile_gpu
import test_phase3
from autopilot import contracts as c
from autopilot.service import free_end_allowed
from test_autopilot import BRIEF, storyboard


class EndAnchor(unittest.TestCase):
    def test_only_native_end_anchor_removed_with_all_other_inputs_identical(self):
        graph=test_phase3.Graph().graph()
        expected=copy.deepcopy(graph)
        del expected['18'],expected['8']['inputs']['last_frame']
        self.assertTrue(engine.omit_implicit_h3_end(graph))
        self.assertEqual(graph,expected)
        self.assertFalse(any(isinstance(v,list) and len(v)==2 and v[0]=='18'
                             for n in graph.values() for v in n['inputs'].values()))
        self.assertFalse(engine.omit_implicit_h3_end(graph))

    def test_shared_or_custom_end_anchor_never_pruned(self):
        for changes in ('shared','different_conditioner','different_loader','wrong_port'):
            graph=test_phase3.Graph().graph()
            if changes=='shared':
                graph['99']={'class_type':'Other','inputs':{'image':['18',0]}}
            elif changes=='different_conditioner':graph['8']['class_type']='Other'
            elif changes=='different_loader':graph['18']['class_type']='Other'
            else:graph['8']['inputs']['last_frame']=['18',1]
            expected=copy.deepcopy(graph)
            self.assertFalse(engine.omit_implicit_h3_end(graph))
            self.assertEqual(graph,expected)

    def test_explicit_loop_requirements_keep_end_anchor(self):
        run={'brief':copy.deepcopy(BRIEF),'options':{'free_end_frame':True}}
        shot=storyboard()['shots'][0]
        self.assertTrue(free_end_allowed(run,shot))
        self.assertFalse(free_end_allowed(run,dict(shot,camera='seamless loop')))
        run['brief']['requirements'][0]['text']='视频必须无缝循环'
        self.assertFalse(free_end_allowed(run,shot))
        run['options']['free_end_frame']=False
        self.assertFalse(free_end_allowed(run,shot))

    def test_motion_scope_requires_opt_in_camera_and_explicit_shot(self):
        run={'brief':BRIEF,'plan':storyboard(),'options':{'motion_first_reuse':True}}
        result=dict(scores={k:90 for k in c.DIMENSIONS},
                    requirements=[dict(id=r['id'],met=True,evidence='fixture') for r in BRIEF['requirements']],
                    issues=[dict(owner='camera',shot_ids=['S1'],message='运动过快',repair_scope='motion_only')],summary='fixture')
        self.assertEqual(c.review(result,run)['issues'][0]['repair_scope'],'motion_only')
        run['options']['motion_first_reuse']=False
        self.assertNotIn('repair_scope',c.review(result,run)['issues'][0])
        run['options']['motion_first_reuse']=True
        for owner,ids in [('writer',['S1']),('camera',[])]:
            changed=copy.deepcopy(result);changed['issues'][0].update(owner=owner,shot_ids=ids)
            self.assertNotIn('repair_scope',c.review(changed,run)['issues'][0])


class SamplingEvidence(unittest.TestCase):
    def test_sampler_cached_observed_unknown_are_distinct(self):
        data={}
        performance.record_sampler_status(data,{'completed':True},'13')
        self.assertEqual(data['sampler_status'],'not_observed')
        performance.record_sampler_status(data,{'messages':[['execution_cached',{'nodes':['9',13]}]]},'13')
        self.assertEqual(data['sampler_status'],'cached')
        self.assertNotIn('node_observed_seconds',data)
        telemetry=performance.NodeTelemetry({},clock=iter([1,4]).__next__)
        telemetry.on_event('executing',{'node':'13'})
        telemetry.on_event('execution_success',{})
        live=telemetry.result
        performance.record_sampler_status(live,{'completed':True},'13')
        self.assertEqual(live['sampler_status'],'execution_observed')
        self.assertEqual(live['node_observed_seconds'],{'13':3})
        performance.record_sampler_status(live,{'messages':[['execution_cached',{'nodes':['13']}]]},'13')
        self.assertEqual(live['sampler_status'],'conflicting_evidence')

    def test_performance_snapshot_failure_is_explicit_and_read_only(self):
        result=subprocess.CompletedProcess([],1,'','unsupported')
        with patch('profile_gpu.subprocess.run',return_value=result) as spy:
            captured=profile_gpu.performance_snapshot('nvidia-smi')
        self.assertEqual(captured['returncode'],1)
        self.assertEqual(captured['stderr'],'unsupported')
        self.assertEqual(spy.call_args.args[0],['nvidia-smi','-q','-d','PERFORMANCE'])
        with patch('profile_gpu.subprocess.run',side_effect=subprocess.TimeoutExpired('nvidia-smi',15)):
            self.assertIn('error',profile_gpu.performance_snapshot('nvidia-smi'))

    def test_gpu_csv_and_snapshots_keep_unsupported_status_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            output=Path(temp)/'profile.csv'
            sidecar=output.with_suffix('.csv.performance.json')
            def mock_run(command,**kwargs):
                if command[1]=='-q':
                    return subprocess.CompletedProcess(command,1,'','not supported')
                return subprocess.CompletedProcess(command,0,','.join('0' for _ in profile_gpu.FIELDS)+'\n','')
            args=['profile_gpu.py','--output',str(output),'--seconds','1','--interval','0.5','--performance-snapshots']
            with patch.object(sys,'argv',args),patch('profile_gpu.shutil.which',return_value='nvidia-smi'),patch('profile_gpu.subprocess.run',side_effect=mock_run):
                profile_gpu.main()
                raw=output.read_bytes()
                snapshots=json.loads(sidecar.read_text(encoding='utf-8'))
                self.assertTrue(raw.startswith(b'timestamp,index,'))
                self.assertGreater(len(raw.splitlines()),1)
                self.assertEqual(snapshots['before']['returncode'],1)
                self.assertEqual(snapshots['after']['stderr'],'not supported')
                with self.assertRaises(SystemExit):
                    profile_gpu.main()
                self.assertEqual(output.read_bytes(),raw)
                self.assertEqual(json.loads(sidecar.read_text(encoding='utf-8')),snapshots)
