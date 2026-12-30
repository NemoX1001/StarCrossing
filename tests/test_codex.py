from support import sample, sandbox_fixture, confirm
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from starcrossing import dispatch as d
from starcrossing import isolation
from starcrossing.adapters import DispatchError, codex


def codex_ok(text='OK', reasoning=12):
    return '\n'.join(json.dumps(x) for x in [
        {'type': 'thread.started', 'thread_id': 'test'},
        {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': text}},
        {'type': 'turn.completed', 'usage': {
            'input_tokens': 100, 'cached_input_tokens': 20, 'cache_write_input_tokens': 0,
            'output_tokens': 15, 'reasoning_output_tokens': reasoning}},
    ])


class CodexIsolationTests(unittest.TestCase):
    def setUp(self):
        sandbox_fixture(self)
        self.tmp = tempfile.TemporaryDirectory(prefix='dispatch-test-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        (self.repo / '.git').mkdir()
        self.state = self.root / 'state'
        self.config = sample()

    def args(self, *extra, profile=None):
        head = ['--state-dir', str(self.state)]
        if profile is not None:
            head += ['--route-profile', profile]
        return d.parser().parse_args(head + ['run', '--allow-live', '--allow-prompt-argv', '--cwd', str(self.repo), '--prompt', 'fictional', *extra])

    def test_codex_adapter_flags_bwrap_error_and_deepseek_balance(self):
        cmd = codex.command(self.config['models']['builder'], self.repo, write=False)
        self.assertIn('--profile', cmd)
        self.assertEqual(cmd[cmd.index('--profile') + 1], 'example-paid')
        self.assertNotIn('--ignore-rules', cmd)
        self.assertIn('approval_policy="never"', cmd)
        self.assertIn('read-only', cmd)
        self.assertIn('workspace-write', codex.command(self.config['models']['builder'], self.repo, write=True))

        res_sb = codex.parse('', 'bwrap: Creating new namespace failed: Operation not permitted', 1)
        self.assertEqual((res_sb['execution_status'], res_sb['error_type']), ('BLOCKED', 'SANDBOX_UNAVAILABLE'))

        res_bal = codex.parse('{"type":"error","message":"402 Insufficient Balance"}', '', 1)
        self.assertEqual((res_bal['execution_status'], res_bal['error_type']), ('BLOCKED', 'QUOTA_EXCEEDED'))

        res_ok = codex.parse(codex_ok('TOKEN-123', reasoning=77), '', 0)
        self.assertEqual(res_ok['execution_status'], 'SUCCESS')
        self.assertEqual(res_ok['usage']['reasoning_output_tokens'], 77)
        self.assertIsNone(res_ok['actual_model'])

    def test_codex_sandbox_command_isolation_structure_and_guards(self):
        fake_home = self.root / 'codex-home'
        fake_home.mkdir()
        (fake_home / 'config.toml').write_text('model = "synthetic-builder"\n')
        (fake_home / 'deepseek.config.toml').write_text('model = "synthetic-builder"\n')
        (fake_home / 'models.json').write_text('{}\n')
        (fake_home / 'auth.json').write_text('{"secret":"never-bind"}\n')
        (fake_home / 'rules').mkdir()
        (fake_home / 'rules/default.rules').write_text('prefix_rule()\n')

        with patch.dict(os.environ, {'CODEX_HOME': str(fake_home)}):
            ro_cmd = isolation.codex_sandbox_command(['codex'], self.repo, 'deepseek', write=False)
            self.assertEqual(Path(ro_cmd[0]).name, 'bwrap')
            self.assertIn('--ro-bind', ro_cmd)
            self.assertNotIn('--bind', ro_cmd)
            self.assertIn('/run/codex-home', ro_cmd)
            joined_ro = ' '.join(ro_cmd)
            self.assertIn('deepseek.config.toml', joined_ro)
            self.assertNotIn('auth.json', joined_ro)
            self.assertNotIn('default.rules', joined_ro)

            rw_cmd = isolation.codex_sandbox_command(['codex'], self.repo, 'deepseek', write=True)
            self.assertIn('--bind', rw_cmd)
            self.assertEqual(rw_cmd[rw_cmd.index('--bind') + 1], str(self.repo.resolve()))
            # Existing .git metadata is bound read-only after workspace bind.
            git_path = str((self.repo / '.git').resolve())
            self.assertIn(git_path, rw_cmd)
            self.assertNotIn('auth.json', ' '.join(rw_cmd))

        with patch('starcrossing.isolation.shutil.which', return_value=None):
            with self.assertRaisesRegex(DispatchError, 'SANDBOX_UNAVAILABLE'):
                isolation.codex_sandbox_command(['codex'], self.repo, 'deepseek', write=False)
        for bad in (Path('/run'), Path('/tmp')):
            with self.assertRaisesRegex(DispatchError, 'UNSAFE_ISOLATION_WORKSPACE'):
                isolation.codex_sandbox_command(['codex'], bad, 'deepseek', write=False)

    def test_codex_gate_rejects_unknown_isolation_and_reader_write(self):
        cfg = copy.deepcopy(self.config)
        cfg['models']['builder']['isolation'] = 'unverified-sandbox'
        confirm(cfg['models']['builder'])
        res = d.execute(self.args('--route', 'batch', '--allow-paid', '--dry-run'), cfg)
        self.assertEqual(res['error_type'], 'READONLY_UNVERIFIED')

        cfg2 = copy.deepcopy(self.config)
        cfg2['models']['reader']['write'] = True
        confirm(cfg2['models']['reader'])
        res2 = d.execute(self.args('--route', 'plan', '--allow-write', '--write-scope', str(self.repo), '--dry-run'), cfg2)
        self.assertEqual(res2['error_type'], 'WRITE_ISOLATION_UNVERIFIED')

        cfg3 = copy.deepcopy(self.config)
        cfg3['models']['builder'].pop('write_isolation')
        confirm(cfg3['models']['builder'])
        res3 = d.execute(self.args('--route', 'develop', '--model', 'builder', '--allow-paid',
                                   '--allow-write', '--write-scope', str(self.repo), '--dry-run'), cfg3)
        self.assertEqual(res3['error_type'], 'WRITE_ISOLATION_UNVERIFIED')

    def test_mocked_deepseek_readonly_and_write_wrap_bwrap_and_hide_api_key_in_log(self):
        secret = 'synthetic-marker'
        with patch.dict(os.environ, {'DEEPSEEK_API_KEY': secret}):
            # Non-paid child never gets DEEPSEEK_API_KEY; paid DeepSeek child does.
            self.assertNotIn('DEEPSEEK_API_KEY', d.child_env(self.config['models']['reviewer']))
            self.assertEqual(d.child_env(self.config['models']['builder'])['DEEPSEEK_API_KEY'], secret)

            with patch('starcrossing.dispatch.run_process', return_value=(codex_ok('TOKEN-SECRET'), '', 0, None)) as run:
                res_ro = d.execute(self.args('--route', 'batch', '--allow-paid', '--task', 'RO-1'), self.config)
            self.assertEqual(run.call_count, 1)
            cmd_ro = run.call_args[0][0]
            self.assertEqual(Path(cmd_ro[0]).name, 'bwrap')
            self.assertNotIn('--bind', cmd_ro)
            self.assertEqual(res_ro['execution_status'], 'SUCCESS')
            self.assertIsNone(res_ro['task_success'])

            with patch('starcrossing.dispatch.run_process', return_value=(codex_ok('UPDATED'), '', 0, None)) as run:
                res_rw = d.execute(self.args('--route', 'develop', '--allow-paid', '--allow-write',
                                             '--write-scope', str(self.repo), '--task', 'RW-1'), self.config)
            self.assertEqual(run.call_count, 1)
            cmd_rw = run.call_args[0][0]
            self.assertEqual(Path(cmd_rw[0]).name, 'bwrap')
            self.assertIn('--bind', cmd_rw)
            self.assertEqual(res_rw['execution_status'], 'SUCCESS')
            self.assertIsNone(res_rw['route_profile'])

            for rec_file in self.state.glob('*.json'):
                raw = rec_file.read_text()
                self.assertNotIn(secret, raw)
                self.assertNotIn('TOKEN-SECRET', raw)
                self.assertNotIn('UPDATED', raw)
