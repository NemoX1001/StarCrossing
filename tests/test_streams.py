from support import sample, sandbox_fixture
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from starcrossing import isolation
from starcrossing.adapters import DispatchError
from starcrossing.adapters import antigravity as agy

class StreamTests(unittest.TestCase):
    def setUp(self):
        sandbox_fixture(self)

    def test_stream_init_is_not_actual_model_evidence(self):
        # Synthetic protocol edge-case, not another live result.
        events=[{'event':'init','init':{'model':'selected-only'}},
                {'event':'result','result':{'status':'SUCCESS','response':'PONG\n'}}]
        result=agy.parse('\n'.join(map(json.dumps,events)),'',0)
        self.assertEqual(result['response'],'PONG')
        self.assertIsNone(result['actual_model'])

    def test_incomplete_multiple_and_trailing_results_rejected(self):
        init={'event':'init','init':{}}
        final={'event':'result','result':{'status':'SUCCESS','response':'PONG'}}
        for events in [[init],[init,final,final],[init,final,init]]:
            result=agy.parse('\n'.join(map(json.dumps,events)),'',0)
            self.assertNotEqual(result['execution_status'],'SUCCESS')

    def test_text_and_delta_without_result_not_success(self):
        self.assertEqual(agy.parse('PONG\n','',0)['error_type'],'INVALID_JSON')
        data={'event':'step_update','step_update':{'text_delta':'PONG'}}
        self.assertEqual(agy.parse(json.dumps(data),'',0)['execution_status'],'PARTIAL')

    def test_model_prose_is_not_trusted_tool_diagnostic(self):
        data={'status':'SUCCESS','response':'Explain the phrase permission denied.'}
        self.assertEqual(agy.parse(json.dumps(data),'',0)['execution_status'],'SUCCESS')
        self.assertEqual(agy.parse(json.dumps(data),'Tool requires approval; soft-denied',0)['execution_status'],'BLOCKED')

    def test_startup_and_sandbox_failure_classification(self):
        result=agy.parse('','Failed to start: listen tcp 127.0.0.1:0: socket: operation not permitted',1)
        self.assertEqual(result['error_type'],'CLI_STARTUP_BLOCKED')
        result=agy.parse('','bwrap: Creating new namespace failed: Operation not permitted',1)
        self.assertEqual(result['error_type'],'SANDBOX_UNAVAILABLE')

    def test_plan_settings_and_output_flags(self):
        model=sample()['models']['reviewer']
        command=agy.command(model,Path('/tmp'),prompt='test')
        self.assertIn('plan',command)
        self.assertIn('stream-json',command)
        self.assertNotIn('--disable-slash-commands',command)
        settings=json.loads(command[command.index('--settings')+1])
        for item in ['write_file(*)','command(*)','mcp(*)']:
            self.assertIn(item,settings['permissions']['deny'])

    def test_missing_bwrap_blocks_no_fallback(self):
        with patch('starcrossing.isolation.shutil.which',return_value=None):
            with self.assertRaisesRegex(DispatchError,'SANDBOX_UNAVAILABLE'):
                isolation.readonly_command(['agy'],Path('/tmp'))

    def test_runtime_workspace_cannot_be_writable_exception(self):
        with self.assertRaisesRegex(DispatchError,'UNSAFE_ISOLATION_WORKSPACE'):
            isolation.readonly_command(['agy'],Path('/run'))

    def test_ro_root_no_persistent_rw_bind_or_auth_copy(self):
        cmd=isolation.readonly_command(['agy'],Path('/tmp'))
        self.assertEqual(cmd[cmd.index('--ro-bind')+1:cmd.index('--ro-bind')+3],['/','/'])
        self.assertNotIn('--bind',cmd)
        self.assertIn('--cap-drop',cmd)
        self.assertIn('--unshare-pid',cmd)
        self.assertNotIn('antigravity-oauth-token',' '.join(cmd))

    def test_missing_result_does_not_hide_auth_failure(self):
        result=agy.parse('{"event":"init","init":{}}','authentication required',1)
        self.assertEqual(result['error_type'],'AUTH_FAILED')

    def test_error_state_without_error_message_cannot_succeed(self):
        events=[{'event':'step_update','step_update':{'step_type':'tool','state':'ERROR','tool_info':{'name':'write_file'}}},
                {'event':'result','result':{'status':'SUCCESS','response':'done'}}]
        result=agy.parse('\n'.join(map(json.dumps,events)),'',0)
        self.assertEqual(result['error_type'],'TOOL_FAILED')
        self.assertEqual(result['execution_status'],'PARTIAL')
