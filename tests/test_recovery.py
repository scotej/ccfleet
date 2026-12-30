"""Sessions that were moved away can be brought back, and doctor compares like with like."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_ccfleet import app


def line(request, output=7, message=None):
    return json.dumps({'type': 'assistant', 'timestamp': '2026-12-01T00:00:00Z', 'requestId': request, 'sessionId': 's',
                       'message': {'id': message or 'm-' + request, 'model': 'claude-opus-5-6', 'content': [{'text': 'private words'}],
                                   'usage': {'input_tokens': 5, 'output_tokens': output}}}) + '\n'


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(os.path.realpath(temp.name))
        self.live, self.data = self.root / 'home/.claude', self.root / 'data'
        (self.data / '.git').mkdir(parents=True)
        self.session = self.live / 'projects/p/s.jsonl'
        self.session.parent.mkdir(parents=True)
        self.session.write_text(line('a'))
        self.cfg = {'dataDir': str(self.data), 'deviceId': 'mac', 'claudeDirs': [str(self.live)], 'codexDir': str(self.root / 'home/.codex')}
        self.output = io.StringIO()
        for item in (patch.object(app, 'load_config', side_effect=lambda: dict(self.cfg)),
                     patch.object(app, 'require_data_repo', return_value=str(self.data)),
                     patch.object(app, 'STATE_PATH', str(self.root / 'state/sync-state.json')),
                     contextlib.redirect_stdout(self.output)):
            item.__enter__()
            self.addCleanup(item.__exit__, None, None, None)
        self.mirror = self.data / 'devices/mac'

    def capture(self):
        with app.saved_state() as state:
            return app.mirror_tree(self.cfg, state, [str(self.live)], self.cfg['codexDir'], str(self.mirror))

    def requests(self):
        return [json.loads(l)['requestId'] for f in sorted(self.mirror.rglob('*.jsonl')) for l in f.read_text().splitlines()]

    def test_a_moved_session_is_completed_once_and_the_archive_is_untouched(self):
        self.capture()
        archive = self.root / 'drive/backup/.claude/projects/p'
        archive.mkdir(parents=True)
        self.session.unlink()
        (archive / 's.jsonl').write_text(line('a') + line('b'))
        (archive / 'other.jsonl').write_text(line('c'))
        rollout = self.root / 'drive/backup/.codex/sessions/2026/12/01/rollout-x.jsonl'
        rollout.parent.mkdir(parents=True)
        rollout.write_text(json.dumps({'timestamp': 't', 'type': 'event_msg', 'payload': {'type': 'token_count', 'info': {
            'last_token_usage': {'input_tokens': 3}}}}) + '\n')
        before = {p: p.read_bytes() for p in (self.root / 'drive').rglob('*') if p.is_file()}
        state = Path(app.STATE_PATH).read_text()
        app.recover_from([str(self.root / 'drive/backup')])
        self.assertIn('recovered 3 usage records', self.output.getvalue())
        self.assertEqual(sorted(r for r in self.requests_claude()), ['a', 'b', 'c'])
        self.assertTrue((self.mirror / 'codex/sessions/2026/12/01/rollout-x.jsonl').is_file())
        self.assertNotIn('private words', ''.join(p.read_text() for p in self.mirror.rglob('*.jsonl')))
        app.recover_from([str(self.root / 'drive/backup/.claude')])
        self.assertIn('recovered 0 usage records', self.output.getvalue())
        self.assertEqual(before, {p: p.read_bytes() for p in (self.root / 'drive').rglob('*') if p.is_file()})
        self.assertEqual(Path(app.STATE_PATH).read_text(), state)

    def requests_claude(self):
        return [json.loads(l)['requestId'] for f in (self.mirror / 'claude').rglob('*.jsonl') for l in f.read_text().splitlines()]

    def test_a_folder_without_sessions_is_an_error(self):
        with self.assertRaisesRegex(ValueError, 'No Claude Code or Codex sessions'):
            app.recover_from([str(self.root)])

    def doctor(self):
        """doctor with an engine that just counts tokens in what it is given."""
        def count(env, agent):
            if agent != 'claude':
                return {}, ''
            total = 0
            for path in Path(env['CLAUDE_CONFIG_DIR']).rglob('*.jsonl'):
                total += sum(json.loads(l)['message']['usage']['output_tokens'] for l in path.read_text().splitlines())
            return ({'2026-12-01': (total, 1.0)} if total else {}), ''
        self.output.truncate(0)
        with patch.object(app, '_daily_map', side_effect=count):
            return app.doctor_account([str(self.live)], '', str(self.mirror)), self.output.getvalue()

    def test_doctor_ignores_archived_and_growing_sessions_but_not_damage(self):
        gone = self.session.with_name('gone.jsonl')
        gone.write_text(line('g'))
        self.capture()
        gone.unlink()
        ok, text = self.doctor()
        self.assertTrue(ok, text)
        self.assertIn('1 session file identical to the original', text)
        self.assertIn('1 session file archived whose original is gone', text)
        with self.session.open('a') as out:
            out.write(line('b'))
        ok, text = self.doctor()
        self.assertTrue(ok, text)
        self.assertIn('1 file changed since the last sync', text)
        self.capture()
        mirrored = self.mirror / 'claude/projects/p/s.jsonl'
        mirrored.write_text(mirrored.read_text().replace('"output_tokens":7', '"output_tokens":9', 1))
        ok, text = self.doctor()
        self.assertFalse(ok, text)
        self.assertIn('MISMATCH', text)

    def test_doctor_leaves_out_a_session_that_grows_while_it_looks(self):
        self.session.with_name('quiet.jsonl').write_text(line('q'))
        self.capture()
        looks = []
        def count(env, agent):
            if agent != 'claude':
                return {}, ''
            total = sum(json.loads(l)['message']['usage']['output_tokens'] for path in Path(env['CLAUDE_CONFIG_DIR']).rglob('*.jsonl')
                        for l in path.read_text().splitlines())
            looks.append(total)
            return {'2026-12-01': (total, 1.0)}, ''
        def busy(env, agent):
            if not looks:                      # the agent writes before the first reading
                with self.session.open('a') as out:
                    out.write(line('new'))
            return count(env, agent)
        with patch.object(app, '_daily_map', side_effect=busy):
            self.assertTrue(app.doctor_account([str(self.live)], '', str(self.mirror)), self.output.getvalue())
        self.assertEqual(looks, [21, 14, 7, 7])
        self.assertIn('1 file changed since the last sync', self.output.getvalue())


if __name__ == '__main__':
    unittest.main()
