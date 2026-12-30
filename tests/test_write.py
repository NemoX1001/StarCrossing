from support import sample, sandbox_fixture, confirm
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from starcrossing import dispatch
from starcrossing import isolation
from starcrossing.adapters import DispatchError, antigravity


class WriteScopeTests(unittest.TestCase):
    def setUp(self):
        sandbox_fixture(self)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root/'repo'
        self.repo.mkdir()
        (self.repo/'.git').mkdir()
        self.config = sample()

    def args(self, *extra):
        return dispatch.parser().parse_args(['--state-dir', str(self.root/'state'),
            'run', '--allow-live', '--allow-prompt-argv', '--route', 'develop', '--model', 'reviewer', '--cwd', str(self.repo), '--write-scope',
            str(self.repo), '--allow-write', '--prompt', 'fictional', *extra])

    def test_explicit_scope_and_isolation_required(self):
        for key, value, error in [('write_scope', None, 'WRITE_SCOPE_REQUIRED'),
                                  ('cwd', None, 'WRITE_SCOPE_REQUIRED'),
                                  ('write_scope', str(self.root), 'WRITE_SCOPE_UNSUPPORTED')]:
            args = self.args('--dry-run')
            setattr(args, key, value)
            with patch('starcrossing.dispatch.run_process') as run:
                self.assertEqual(dispatch.execute(args, self.config)['error_type'], error)
                run.assert_not_called()
        self.config['models']['reviewer'].pop('write_isolation')
        confirm(self.config['models']['reviewer'])
        self.assertEqual(dispatch.execute(self.args('--dry-run'), self.config)['error_type'], 'WRITE_ISOLATION_UNVERIFIED')

    def test_hardlink_rejected_before_spawn(self):
        outside = self.root/'outside'
        outside.write_text('fictional')
        os.link(outside, self.repo/'link')
        with patch('starcrossing.dispatch.run_process') as run:
            result = dispatch.execute(self.args(), self.config)
        run.assert_not_called()
        self.assertEqual(result['error_type'], 'HARDLINK_WRITE_BLOCKED')

    def test_special_file_rejected(self):
        os.mkfifo(self.repo/'fifo')
        with self.assertRaisesRegex(DispatchError, 'SPECIAL_FILE_WRITE_BLOCKED'):
            isolation.validate_write_workspace(self.repo)

    def test_state_config_and_dispatch_source_cannot_be_in_write_scope(self):
        for key in ['state_dir', 'config']:
            args = self.args('--dry-run')
            setattr(args, key, str(self.repo/key))
            self.assertEqual(dispatch.execute(args, self.config)['error_type'], 'UNSAFE_WRITE_WORKSPACE')
        with self.assertRaisesRegex(DispatchError, 'UNSAFE_WRITE_WORKSPACE'):
            isolation.validate_write_workspace(dispatch.ROOT)

    def test_non_git_and_broad_workspace_rejected(self):
        for path in [self.root, Path.home(), Path('/')]:
            with self.assertRaisesRegex(DispatchError, 'UNSAFE_WRITE_WORKSPACE'):
                isolation.validate_write_workspace(path)

    def test_nested_mount_rejected(self):
        (self.repo/'nested').mkdir()
        mountinfo = '1 0 0:1 / '+str(self.repo/'nested')+' rw - tmpfs tmpfs rw\n'
        with patch('pathlib.Path.read_text', return_value=mountinfo):
            with self.assertRaisesRegex(DispatchError, 'NESTED_MOUNT_BLOCKED'):
                isolation.validate_write_workspace(self.repo)

    def test_write_argv_keeps_command_mcp_and_network_tools_denied(self):
        cmd = antigravity.command(self.config['models']['reviewer'], self.repo, write=True)
        settings = json.loads(cmd[cmd.index('--settings')+1])
        self.assertIn('accept-edits', cmd)
        self.assertIn('write_file(*)', settings['permissions']['allow'])
        self.assertEqual(settings['permissions']['deny'], ['command(*)','mcp(*)','execute_url(*)','read_url(*)'])
        cmd = isolation.write_command(cmd, self.repo)
        self.assertEqual(cmd.count('--bind'), 1)
        self.assertIn(str(self.repo/'.git'), cmd)
        self.assertIn('--ro-bind', cmd)

    def test_write_dry_run_and_single_dispatch_keep_metadata_private(self):
        with patch('starcrossing.dispatch.run_process', return_value=('{"status":"SUCCESS","response":"private response"}', '', 0, None)) as run:
            dry = dispatch.execute(self.args('--dry-run'), self.config)
            self.assertEqual(dry['plan']['sandbox'], 'bwrap-workspace-v1')
            run.assert_not_called()
            self.assertFalse((self.root/'state').exists())
            result = dispatch.execute(self.args(), self.config)
        self.assertEqual(run.call_count, 1)
        self.assertIn('--bind', run.call_args.args[0])
        self.assertIsNone(result['task_success'])
        record = next((self.root/'state').glob('*.json')).read_text()
        self.assertNotIn('private response', record)
        self.assertNotIn(str(self.repo), record)

    def test_missing_write_sandbox_fails_closed(self):
        with patch('starcrossing.isolation.shutil.which', return_value=None), patch('starcrossing.dispatch.run_process') as run:
            result = dispatch.execute(self.args(), self.config)
        run.assert_not_called()
        self.assertEqual(result['error_type'], 'SANDBOX_UNAVAILABLE')

    def test_worktree_git_file_is_readonly_bind(self):
        (self.repo/'.git').rmdir()
        (self.repo/'.git').write_text('gitdir: ../fictional-metadata')
        cmd = isolation.write_command(['fake'], self.repo)
        self.assertIn(str(self.repo/'.git'), cmd)

    def test_dispatch_preserves_final_response_without_extracting_pong(self):
        # Synthetic stream: a PONG delta must not replace the final response.
        for response in ['PONG\n', 'PONG\nAdditional explanation.', '```\nPONG\n```',
                         'I cannot complete this task.']:
            with self.subTest(response=response):
                stream = '\n'.join(map(json.dumps, [
                    {'event': 'step_update', 'step_update': {'text_delta': 'PONG'}},
                    {'event': 'result', 'result': {'status': 'SUCCESS', 'response': response}}]))
                args = dispatch.parser().parse_args(['--state-dir', str(self.root/'state'),
                    'run', '--allow-live', '--allow-prompt-argv', '--route', 'audit', '--cwd', str(self.repo), '--prompt', 'Reply with PONG.'])
                with patch('starcrossing.dispatch.run_process', return_value=(stream, '', 0, None)) as run:
                    result = dispatch.execute(args, self.config)
                self.assertEqual(run.call_count, 1)
                self.assertEqual(result['response'], response.strip())
                self.assertEqual(result['execution_status'], 'SUCCESS')
                self.assertIsNone(result['task_success'])
