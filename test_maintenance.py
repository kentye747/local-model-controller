import test_support
import pathlib
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import yaml
import local_controller as c
from test_controller_v2 import model


class ProfileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name)
        self.app = root/'Harness.app'
        self.app.mkdir()
        self.home = root/'harness'
        self.path = self.home/'profiles/desktop/cordis.patch.yml'
        self.rows = [
            dict(id='other', config={'keep':True}),
            dict(id='agent-default-model', name='@deepseek-ai/dsh-agent-default-model',
                 config=dict(provider='other', model='first')),
            dict(id='llm-pi-ai', name='@deepseek-ai/dsh-llm-pi-ai',
                 config=dict(providers={'other':dict(baseURL='http://localhost:1234/v1')}))]
        c.atomic(self.path, yaml.safe_dump(self.rows))
        for mock in (patch.object(c,'DSH_HOME',self.home),patch.object(c,'ROOT',root/'data'),
                     patch.dict(c.PATHS,dsh_app=str(self.app))):
            mock.start()
            self.addCleanup(mock.stop)

    def test_assignment_restore_preserves_native_profile_and_legacy_file(self):
        legacy = self.home/'settings.yaml'
        c.atomic(legacy,'theme: light')
        m = model('lmstudio:next', model_id='next')
        c.assign_dsh(m)
        changed = yaml.safe_load(self.path.read_text())
        self.assertEqual(changed[0],self.rows[0])
        self.assertEqual(changed[1]['name'],self.rows[1]['name'])
        self.assertEqual(changed[1]['config']['model'],'next')
        self.assertIn('other',changed[2]['config']['providers'])
        self.assertEqual(c.agents_snapshot([m])[1]['selection'],m['id'])
        c.restore('dsh')
        self.assertEqual(yaml.safe_load(self.path.read_text())[1],self.rows[1])
        self.assertEqual(legacy.read_text(),'theme: light')

    def test_desktop_process_detected_without_web_launcher(self):
        with patch.object(c.psutil,'process_iter',return_value=[SimpleNamespace(info={'exe':str(self.app.resolve()/'Contents/MacOS/Harness')})]):
            self.assertTrue(c.dsh_running())
            self.assertFalse(c.dsh_web_running())

    def test_other_profile_restore_is_not_allowed(self):
        c.save_json(c.ROOT/'dsh-last.json',dict(selection=None))
        self.assertFalse(c.agents_snapshot([])[1]['can_restore'])
        with self.assertRaises(RuntimeError):c.restore('dsh')
        self.assertEqual(yaml.safe_load(self.path.read_text()),self.rows)

    def test_empty_profile_has_valid_names_and_no_legacy_write(self):
        c.atomic(self.path,'[]')
        c.assign_dsh(model())
        rows=yaml.safe_load(self.path.read_text())
        self.assertEqual([r['name'] for r in rows],[r['name'] for r in self.rows[1:]])
        c.restore('dsh')
        self.assertEqual([r['id'] for r in yaml.safe_load(self.path.read_text())],['llm-pi-ai'])
        self.assertFalse((self.home/'settings.yaml').exists())

    def test_invalid_or_overridden_profile_cannot_mutate(self):
        for rows in (self.rows+[self.rows[1]], [dict(self.rows[1],disabled=True)],{},[None]):
            c.atomic(self.path,yaml.safe_dump(rows))
            with self.assertRaises(RuntimeError):c.assign_dsh(model())
            self.assertEqual(yaml.safe_load(self.path.read_text()),rows)
        c.atomic(self.path,yaml.safe_dump(self.rows))
        c.atomic(self.home/'cordis.patch.yml',yaml.safe_dump(self.rows))
        with self.assertRaises(RuntimeError):c.assign_dsh(model())
        self.assertFalse((self.home/'.env').exists())
        self.assertFalse((self.home/'settings.yaml').exists())

    def test_changed_profile_aborts_save(self):
        loaded=c.dsh_profile()
        c.atomic(self.path,'[]')
        with self.assertRaises(RuntimeError):c.encode_dsh(loaded,loaded.config)


class LifecycleSafetyTests(unittest.TestCase):
    def test_missing_lm_paths_do_not_match_unrelated_loaded_model(self):
        inventory=[dict(modelKey='first'),dict(modelKey='other')]
        lm=dict(models=[dict(modelKey='first',identifier='live')],api_ids=['live'])
        with patch.object(c,'lm_inventory',return_value=inventory):
            a,b=c.models_snapshot({'disabled':True},{'models':[],'root':None},lm)
        self.assertEqual((a['state'],b['state']),('ready','stopped'))
        self.assertFalse(b['can_release'])
        self.assertEqual(b['estimated_bytes'],0)

    def test_multiple_loaded_instances_cannot_be_released_by_model_key(self):
        lm=dict(models=[dict(modelKey='test',identifier=x) for x in ('one','two')])
        with patch.object(c,'lm_inventory',return_value=[dict(modelKey='test')]):
            m=c.models_snapshot({'disabled':True},{'models':[],'root':None},lm)[0]
        self.assertEqual(m['state'],'unknown')
        self.assertFalse(m['can_load'] or m['can_release'])

    def test_missing_or_malformed_slot_cannot_prove_idle(self):
        for slots in ([],[{}],[dict(is_processing=0)],[dict(is_processing=False),None]):
            with patch.object(c,'managed',return_value=('http://localhost','')),patch.object(c,'request',side_effect=[{'data':[dict(id='test',status=dict(value='loaded'))]},slots]):
                self.assertIsNone(c.llama_snapshot()['models'][0]['busy'])

    def test_missing_tensorfold_activity_never_proves_idle(self):
        with patch.object(c,'lm_inventory',return_value=[]):
            row=c.models_snapshot(dict(pid=1,health=dict(model=c.TF_ID,status='ok')),dict(models=[],root=None),dict(models=[]))[0]
        self.assertIsNone(row['busy'])
        self.assertFalse(row['can_release'])

    def test_invalid_target_does_not_evict(self):
        for size in (0,1001):
            m=model(estimated_bytes=size)
            other=model('hermes:other',state='ready',can_release=True)
            s=dict(models=[m,other],memory=dict(total=1000,used=100))
            with patch.object(c,'preferences',return_value=dict(evict_idle=True,memory_limit=90)),patch.object(c,'find_model',return_value=(s,m)),patch.object(c,'release') as release:
                with self.assertRaises(RuntimeError):c.load(m['id'])
                release.assert_not_called()

    def test_verified_idle_and_missing_diagnostics_are_distinct(self):
        import activity
        m=model('hermes:test',state='ready',busy=False,native_requests=[])
        with patch.object(activity,'hermes_activity',return_value=([],'')),patch.object(activity,'dsh_activity',return_value=([],'')),patch.object(activity,'hermes_cli_activity',return_value=([],'')),patch('remote_activity.remote_activity',return_value=([],'unavailable')):
            activity.attach([m],pathlib.Path('/unused'))
        self.assertEqual((m['activity_state'],m['activity_diagnostic']),('idle','unavailable'))

    def test_idle_gateway_requires_matching_process(self):
        import activity,mini_probe
        proc=SimpleNamespace(info=dict(exe=activity.HERMES_APP+'python',pid=44,cmdline=['hermes_cli.main','gateway']))
        with patch.object(activity.psutil,'process_iter',return_value=[proc]),patch.object(mini_probe,'idle_gateway_pid',return_value=44) as idle:
            self.assertEqual(activity.hermes_activity(pathlib.Path('/unused'),[]),([],''))
            idle.return_value=45
            self.assertTrue(activity.hermes_activity(pathlib.Path('/unused'),[])[1])

    def test_probe_only_checks_confirmed_idle_owned_router(self):
        m=model('hermes:flash',state='ready',busy=False)
        response=dict(choices=[dict(message=dict(content='OK'))])
        with patch.object(c,'find_model',return_value=({},m)),patch.object(c,'managed',return_value=('http://127.0.0.1:18080','')) as managed,patch.object(c,'request',return_value=response) as send:
            c.test_model(m['id'])
            payload=send.call_args.args[3]
            self.assertFalse(payload['chat_template_kwargs']['enable_thinking'])
            self.assertEqual(payload['max_tokens'],128)
            for m['busy'],managed.return_value in [(None,('http://127.0.0.1:18080','')),(False,None),(False,('http://127.0.0.1:18081',''))]:
                with self.assertRaises(RuntimeError):c.test_model(m['id'])
            self.assertEqual(send.call_count,1)

class SpeedTests(unittest.TestCase):
    def test_counter_averages_remain_visible_after_idle_scrapes(self):
        from performance import prometheus
        stats = """llamacpp:prompt_tokens_total 400
llamacpp:prompt_seconds_total 0.5
llamacpp:tokens_predicted_total 100
llamacpp:tokens_predicted_seconds_total 2
llamacpp:predicted_tokens_seconds 0
llamacpp:prompt_tokens_seconds 0"""
        result = prometheus(stats)
        self.assertEqual((result['input'],result['output']),(800,50))
        self.assertEqual(result,prometheus(stats.replace('predicted_tokens_seconds 0','predicted_tokens_seconds 90')))

    def test_missing_counter_does_not_invent_rate(self):
        from performance import prometheus
        for v in ('0','NaN','-1','inf'):
            result = prometheus('llamacpp:tokens_predicted_total 10\nllamacpp:tokens_predicted_seconds_total '+v)
            self.assertIsNone(result['output'])
