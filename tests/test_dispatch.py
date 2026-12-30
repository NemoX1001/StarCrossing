from support import sample, sandbox_fixture, confirm
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from starcrossing import dispatch as d
from starcrossing.adapters import DispatchError
from starcrossing.adapters import codex, antigravity


def events(text='PONG'):
    return '\n'.join(json.dumps(x) for x in [
        {'type':'thread.started','thread_id':'test'},
        {'type':'item.completed','item':{'type':'agent_message','text':text}},
        {'type':'turn.completed','usage':{'input_tokens':11,'output_tokens':2}}])


class DispatchTests(unittest.TestCase):
    def setUp(self):
        sandbox_fixture(self)
        self.tmp = tempfile.TemporaryDirectory(prefix='starcrossing-test-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = sample()
        self.state = self.root/'state'
        subprocess.run(['git','init','-q',str(self.root)],check=True)

    def args(self,*extra):
        return d.parser().parse_args(['--state-dir',str(self.state),'run','--allow-live','--prompt','test',*extra])

    def fake(self,body):
        path = self.root/'fake-cli'
        path.write_text('#!'+sys.executable+'\n'+body)
        path.chmod(0o700)
        self.config['models']['reader']['executable'] = str(path)
        confirm(self.config['models']['reader'])
        return path

    def test_route_resolution_and_explicit_override(self):
        self.assertEqual(d.resolve(self.config,'develop',None)[0],'builder')
        self.assertEqual(d.resolve(self.config,'develop','synthetic-reader')[0],'reader')
        self.assertEqual(d.resolve(self.config,'develop','reader')[0],'reader')

    def test_unknown_model_and_route(self):
        for route,model in [('plan','invented'),('unknown',None)]:
            with self.assertRaises(DispatchError): d.resolve(self.config,route,model)

    def test_unverified_rejected_even_dry_run(self):
        with patch('starcrossing.dispatch.run_process') as run:
            result = d.execute(self.args('--route','reason','--dry-run'),self.config)
            self.assertEqual(result['error_type'],'UNVERIFIED_MODEL')
            run.assert_not_called()

    def test_cli_array_and_sandbox(self):
        m = self.config['models']['reader']
        cmd = codex.command(m,self.root)
        self.assertIn('read-only',cmd)
        self.assertIn('never',cmd)
        self.assertEqual(cmd[-1],'-')
        self.assertIn('workspace-write',codex.command(m,self.root,True))
        prompt = '$(touch /tmp/SHOULD_NOT_EXIST); & secret'
        cmd = antigravity.command(self.config['models']['reviewer'],self.root,prompt=prompt)
        self.assertEqual(cmd[-1],prompt)
        self.assertIn('--sandbox',cmd)
        self.assertIn('plan',cmd)
        self.assertNotIn('shell=True',str(cmd))

    def test_codex_json_success_requires_final_message_and_turn(self):
        result = codex.parse(events(),' ',0)
        self.assertEqual(result['execution_status'],'SUCCESS')
        self.assertEqual(result['response'],'PONG')
        self.assertIsNone(result['actual_model'])
        self.assertEqual(result['usage']['input_tokens'],11)
        self.assertEqual(codex.parse('{"type":"turn.completed"}','',0)['execution_status'],'PARTIAL')

    def test_agy_json_success(self):
        result = antigravity.parse(json.dumps({'status':'SUCCESS','response':'PONG','model':'observed'}),'',0)
        self.assertEqual(result['execution_status'],'SUCCESS')
        self.assertEqual(result['actual_model'],'observed')

    def test_corrupt_missing_fields_and_wrong_types(self):
        for adapter in (codex,antigravity):
            for data in ('bad-json','[]','{}','null','{"status":12}'):
                self.assertNotEqual(adapter.parse(data,'',0)['execution_status'],'SUCCESS')
        for response in (None,{},[],''):
            self.assertEqual(antigravity.parse(json.dumps({'status':'SUCCESS','response':response}),'',0)['execution_status'],'PARTIAL')

    def test_nonzero_exit_not_success(self):
        for adapter,data in [(codex,events()),(antigravity,'{"status":"SUCCESS","response":"PONG"}')]:
            self.assertEqual(adapter.parse(data,'',7)['error_type'],'CLI_EXIT_NONZERO')

    def test_permission_denial_despite_zero_exit(self):
        for adapter,data in [(codex,events()),(antigravity,'{"status":"SUCCESS","response":"PONG"}')]:
            self.assertEqual(adapter.parse(data,'Tool permission denied',0)['error_type'],'PERMISSION_DENIED')
        data = json.dumps({'status':'SUCCESS','response':'PONG','permission_denials':[{'tool':'edit'}]})
        self.assertEqual(antigravity.parse(data,'',0)['execution_status'],'BLOCKED')

    def test_eligibility_and_quota_and_auth(self):
        for msg,code in [('Account Eligibility Check failed','ELIGIBILITY_FAILED'),
                         ('quota exhausted','QUOTA_EXCEEDED'),('RESOURCE_EXHAUSTED','QUOTA_EXCEEDED'),
                         ('not logged in','AUTH_FAILED')]:
            for adapter in (codex,antigravity):
                self.assertEqual(adapter.parse('',msg,0)['error_type'],code)

    def test_agy_status_and_tool_failure(self):
        self.assertEqual(antigravity.parse('{"status":"ERROR","response":"OK"}','',0)['execution_status'],'FAILED')
        bad = events()+'\n'+json.dumps({'type':'item.completed','item':{'type':'command_execution','exit_code':1}})
        self.assertEqual(codex.parse(bad,'',0)['execution_status'],'PARTIAL')

    def test_paid_authorization_still_needs_verification(self):
        self.config['models']['builder']['verification'] = 'UNVERIFIED'
        result = d.execute(self.args('--route','batch'),self.config)
        self.assertEqual(result['error_type'],'PAID_NOT_AUTHORIZED')
        result = d.execute(self.args('--route','batch','--allow-paid'),self.config)
        self.assertEqual(result['error_type'],'UNVERIFIED_MODEL')

    def test_readonly_restriction_even_if_agy_verified(self):
        model = self.config['models']['reviewer']
        model.pop('isolation',None)
        confirm(model)
        model['readonly'] = True  # A config edit alone cannot enable an unimplemented isolation capability.
        with self.assertRaisesRegex(DispatchError,'READONLY_UNVERIFIED'):
            d.gate(self.args('--dry-run'),model)

    def test_write_requires_explicit_cwd_and_scope(self):
        m = self.config['models']['reader']
        m['write'] = True
        confirm(m)  # Fake capability for policy tests only.
        for extra in [[],['--cwd',str(self.root)],['--cwd',str(self.root),'--write-scope','/tmp']]:
            with self.assertRaises(DispatchError):d.gate(self.args('--allow-write',*extra),m)
        # A boolean alone must not enable the unverified Codex write sandbox.
        with self.assertRaisesRegex(DispatchError,'WRITE_ISOLATION_UNVERIFIED'):
            d.gate(self.args('--allow-write','--cwd',str(self.root),'--write-scope',str(self.root)),m)

    def test_same_workspace_lock_and_global_lock(self):
        state = d.private_state(self.state)
        name = 'workspace-'+d.digest(self.root)+'.lock'
        with d.lock(state,name):
            with self.assertRaisesRegex(DispatchError,'WORKSPACE_BUSY'):
                with d.lock(state,name):pass
        with d.lock(state,'dispatch.lock'):
            with self.assertRaisesRegex(DispatchError,'DISPATCH_BUSY'):
                with d.lock(state,'dispatch.lock'):pass
        with d.lock(state,name):pass

    def test_recursion_and_child_environment(self):
        with patch.dict(os.environ,{'AI_DISPATCH_DEPTH':'1','OPENAI_API_KEY':'secret','RANDOM_SECRET':'secret'}):
            result = d.execute(self.args('--dry-run'),self.config)
            self.assertEqual(result['error_type'],'RECURSION_BLOCKED')
            env = d.child_env(self.config['models']['reader'])
            self.assertNotIn('OPENAI_API_KEY',env)
            self.assertNotIn('RANDOM_SECRET',env)
            self.assertEqual(env['AI_DISPATCH_DEPTH'],'1')

    def test_dry_run_no_process_no_state_no_prompt_file_read(self):
        args = self.args('--dry-run')
        args.prompt = None
        args.prompt_file = '/does/not/exist'
        with patch('starcrossing.dispatch.run_process') as run:
            result = d.execute(args,self.config)
            self.assertTrue(result['dry_run'])
            self.assertFalse(result['invoked'])
            self.assertIsNone(result['task_success'])
            run.assert_not_called()
            self.assertFalse(self.state.exists())

    def test_fake_cli_end_to_end_and_private_log(self):
        marker = self.root/'prompt-capture'
        self.fake('import sys,json\nfrom pathlib import Path\n'
                  +f'Path({str(marker)!r}).write_text(sys.stdin.read())\n'
                  +f'print({events("sensitive-business-output")!r})\n')
        args = self.args('--cwd',str(self.root),'--task','task-marker')
        result = d.execute(args,self.config)
        self.assertEqual(result['execution_status'],'SUCCESS')
        self.assertIsNone(result['task_success'])
        self.assertIn('Do not invoke starcrossing',marker.read_text())
        record = next(self.state.glob('*.json'))
        text = record.read_text()
        for forbidden in ['task-marker','sensitive-business-output',str(self.root),'Do not invoke']:
            self.assertNotIn(forbidden,text)
        self.assertEqual(record.stat().st_mode & 0o777,0o600)
        self.assertEqual(self.state.stat().st_mode & 0o777,0o700)
        self.assertEqual(d.summary(d.history(self.state))['calls'],1)

    def test_actual_model_mismatch(self):
        self.fake(f'print({events()+chr(10)+json.dumps({"type":"metadata","model":"different"})!r})')
        result=d.execute(self.args('--cwd',str(self.root)),self.config)
        self.assertEqual(result['error_type'],'MODEL_MISMATCH')

    def test_timeout_kills_descendant(self):
        pidfile = self.root/'child.pid'
        script = ('import subprocess,sys,time\nfrom pathlib import Path\n'
                  'p=subprocess.Popen([sys.executable,"-c","import time; time.sleep(30)"])\n'
                  f'Path({str(pidfile)!r}).write_text(str(p.pid))\n'
                  'time.sleep(30)\n')
        cli = self.fake(script)
        start = time.monotonic()
        _,_,_,terminal = d.run_process([str(cli)],self.root,d.child_env({}),'',.4)
        self.assertEqual(terminal,'TIMEOUT')
        self.assertLess(time.monotonic()-start,3)
        pid = int(pidfile.read_text())
        for _ in range(50):
            info = Path(f'/proc/{pid}/stat')
            if not info.exists() or info.read_text().split()[2]=='Z':break
            time.sleep(.02)
        else:self.fail('descendant still running')

    def test_timeout_when_child_does_not_read_large_stdin(self):
        cli = self.fake('import time\ntime.sleep(30)')
        _,_,_,terminal=d.run_process([str(cli)],self.root,d.child_env({}),'x'*200000,.2)
        self.assertEqual(terminal,'TIMEOUT')

    def test_output_limit(self):
        cli = self.fake('import sys\nsys.stdout.write("x"*100000)')
        with patch('starcrossing.dispatch.LIMIT',1024):
            _,_,_,terminal=d.run_process([str(cli)],self.root,d.child_env({}),'',2)
        self.assertEqual(terminal,'OUTPUT_LIMIT')

    def test_output_is_opt_in_and_exclusive(self):
        self.fake(f'print({events()!r})')
        output=self.root/'report.txt'
        output.write_text('existing')
        result=d.execute(self.args('--cwd',str(self.root),'--output',str(output)),self.config)
        self.assertEqual(output.read_text(),'existing')
        self.assertEqual(result['error_type'],'OUTPUT_EXISTS')

    def test_symlink_state_rejected(self):
        target = self.root/'target'
        target.mkdir()
        self.state.symlink_to(target)
        with self.assertRaisesRegex(DispatchError,'UNSAFE_STATE_DIR'):
            d.private_state(self.state)

    def test_numeric_usage_no_sensitive_metadata(self):
        from starcrossing.adapters import numeric_usage
        self.assertEqual(numeric_usage({'input_tokens':1,'output_tokens':'secret','account':'secret'}),{'input_tokens':1})

    def test_json_cli_unknown_model_exit(self):
        proc=subprocess.run([sys.executable,'-B','-m','starcrossing','--config',str(d.ROOT/'default.toml'),'--state-dir',str(self.state),
                             'run','--model','nonsense','--prompt','test','--json'],capture_output=True,text=True)
        self.assertEqual(proc.returncode,2)
        self.assertEqual(json.loads(proc.stdout)['error_type'],'UNKNOWN_MODEL')

    def test_usage_schema_and_no_account_prose(self):
        value={'status':'SUCCESS','response':'private account text: quota limits reset weekly','command':{'data':{'groups':[
            {'name':'private group','buckets':[{'id':'gemini-weekly','remaining_fraction':.5,
             'reset_time':'2026-12-14T00:00:00Z','description':'secret'}]}]}}}
        result=antigravity.parse_quota(json.dumps(value),'',0)
        self.assertEqual(result['status'],'SUCCESS')
        self.assertEqual(result['quota_remaining'][0]['remaining_fraction'],.5)
        self.assertNotIn('secret',json.dumps(result))
        self.assertNotIn('private',json.dumps(result))
        value['command']['data']['groups'][0]['buckets'][0]['remaining_fraction']=float('nan')
        self.assertEqual(antigravity.parse_quota(json.dumps(value),'',0)['status'],'UNSUPPORTED_SCHEMA')
        self.assertEqual(antigravity.parse_quota('{}','',0)['status'],'UNSUPPORTED_SCHEMA')

    def test_unknown_route_does_not_leak_into_log(self):
        d.execute(self.args('--route','unknown-route'),self.config)
        self.assertNotIn('unknown-route',next(self.state.glob('*.json')).read_text())

    def test_native_reader_write_unverified(self):
        repo = self.root / 'repo'
        (repo / '.git').mkdir(parents=True)
        result = d.execute(self.args('--cwd', str(repo), '--allow-write',
                                     '--write-scope', str(repo), '--dry-run'), self.config)
        self.assertEqual(result['error_type'],'WRITE_ISOLATION_UNVERIFIED')
