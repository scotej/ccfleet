"""Sessions deleted between syncs: capture, fault isolation, pulls, schedules, health.

Every test runs a copy of ccfleet installed in a throwaway HOME, with fake
launchctl, systemctl and crontab first on PATH. None can reach the real ones.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import plistlib
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / 'ccfleet'
GIT = shutil.which('git')

FAKES = {
    'crontab': '''#!/bin/sh
echo "crontab $*" >> "$FAKE/calls"
if [ -e "$FAKE/cron-denied" ]; then echo "crontab: Operation not permitted" >&2; exit 1; fi
if [ "$1" = "-l" ]; then
  [ -e "$FAKE/crontab" ] && exec cat "$FAKE/crontab"
  echo "crontab: no crontab for fake" >&2; exit 1
fi
if [ -e "$FAKE/cron-readonly" ]; then echo "crontab: Operation not permitted" >&2; exit 1; fi
cat > "$FAKE/crontab"
''',
    'launchctl': '''#!/bin/sh
echo "launchctl $* cron=$(grep -c ccfleet-sync "$FAKE/crontab" 2>/dev/null)" >> "$FAKE/calls"
label=$(basename "${2:-none}")
case "$1" in
  print) case "$2" in
      gui/*/*) [ -e "$FAKE/agent.$label" ] ;;
      *) [ ! -e "$FAKE/no-desktop" ] ;; esac ;;
  bootstrap) [ ! -e "$FAKE/no-load" ] || { echo "Bootstrap failed: 5: Input/output error"; exit 5; }
      touch "$FAKE/agent.$(basename "$3" .plist)" ;;
  bootout) rm "$FAKE/agent.$label" 2>/dev/null || exit 3 ;;
  kickstart) [ ! -e "$FAKE/kick" ] || sh "$FAKE/kick" ;;
esac
''',
    'systemctl': '#!/bin/sh\necho "systemctl $*" >> "$FAKE/calls"\n[ ! -e "$FAKE/no-systemd" ]\n',
    'loginctl': '#!/bin/sh\necho Linger=yes\n',
    'ccusage': '#!/bin/sh\necho "ccusage $*" >> "$FAKE/calls"\necho 20.1.6\n',
    'git': '''#!/bin/sh
echo "git $*" >> "$FAKE/calls"
case " $* " in *" fetch "*) [ ! -e "$FAKE/hang" ] || exec sleep 60 ;; esac
exec %s "$@"
''' % GIT,
}


def claude(name, output=5, second=0, **usage):
    return {'type': 'assistant', 'timestamp': '2026-12-01T00:00:%02dZ' % second, 'requestId': 'req-' + name,
            'sessionId': 's', 'cwd': '/SECRET', 'message': {'id': 'msg-' + name, 'model': 'claude-opus-5-6',
            'content': 'SECRET', 'usage': dict({'input_tokens': 1, 'output_tokens': output}, **usage)}}


def codex(total, second=0):
    usage = {'input_tokens': total, 'output_tokens': 1, 'total_tokens': total + 1}
    return {'type': 'event_msg', 'timestamp': '2026-12-01T00:00:%02dZ' % second, 'payload': {
        'type': 'token_count', 'info': {'total_token_usage': usage, 'last_token_usage': usage}}}


def lines(*records):
    return b''.join((r if isinstance(r, bytes) else json.dumps(r).encode()) + b'\n' for r in records)


def git(cwd, *args):
    return subprocess.run([GIT, '-C', str(cwd)] + list(args), check=True, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.strip()


GITCONFIG = '[user]\n\tname = Fixture\n\temail = f@example.com\n[init]\n\tdefaultBranch = main\n'
TEMPLATE = None


def setUpModule():
    """An empty fleet, made once and copied for each test."""
    global TEMPLATE
    TEMPLATE = tempfile.TemporaryDirectory(prefix='ccfleet-template-')
    root = Path(TEMPLATE.name).resolve()
    (root / '.gitconfig').write_text(GITCONFIG)
    with patch.dict(os.environ, HOME=str(root), GIT_CONFIG_NOSYSTEM='1'):
        git(root, 'init', '-q', '--bare', 'remote.git')
        git(root / 'remote.git', 'config', 'uploadpack.allowFilter', 'true')
        git(root, 'init', '-q', 'data')
        (root / 'data/fleet.json').write_text('{}\n')
        git(root / 'data', 'add', '-A')
        git(root / 'data', 'commit', '-qm', 'init')
        git(root / 'data', 'remote', 'add', 'origin', (root / 'remote.git').as_uri())
        git(root / 'data', 'push', '-qu', 'origin', 'main')


def tearDownModule():
    TEMPLATE.cleanup()


class Machine(unittest.TestCase):
    """One device with a fleet repo, a remote, and its own HOME."""
    maxDiff = None

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='ccfleet-capture-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home, self.fake, self.data = self.root / 'home', self.root / 'fake', self.root / 'data'
        self.remote = self.root / 'remote.git'
        tools = self.root / 'tools'
        for folder in (self.home / '.local/bin', self.fake, tools, self.home / '.claude/projects'):
            folder.mkdir(parents=True)
        for name, text in FAKES.items():
            (tools / name).write_text(text)
            (tools / name).chmod(0o755)
        self.exe = self.home / '.local/bin/ccfleet'
        shutil.copy(str(SOURCE), str(self.exe))
        env = {'HOME': str(self.home), 'FAKE': str(self.fake), 'NO_COLOR': '1', 'GIT_CONFIG_NOSYSTEM': '1',
               'PATH': os.pathsep.join([str(tools), str(self.home / '.local/bin'), '/usr/bin', '/bin'])}
        scope = patch.dict(os.environ, env)
        scope.start()
        self.addCleanup(scope.stop)
        for name in ('CCFLEET_CCUSAGE', 'SUDO_USER', 'CLAUDE_CONFIG_DIR'):
            os.environ.pop(name, None)
        (self.home / '.gitconfig').write_text(GITCONFIG)
        for repo in (self.data, self.remote):
            shutil.copytree(str(Path(TEMPLATE.name) / repo.name), str(repo))
        config = self.data / '.git/config'
        config.write_text(config.read_text().replace(Path(TEMPLATE.name).resolve().as_uri(), self.root.as_uri()))
        loader = importlib.machinery.SourceFileLoader('ccfleet_capture_tests', str(self.exe))
        self.app = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(self.app)
        self.configure()
        self.projects = self.home / '.claude/projects'
        self.device = self.data / 'devices/laptop'

    def configure(self, **changes):
        cfg = dict({'dataDir': str(self.data), 'deviceId': 'laptop', 'autoUpdate': False, 'edition': 'full',
                    'syncCodexAnalytics': False, 'collectOtherUsers': False}, **changes)
        self.app.write_json(self.app.CONFIG_PATH, cfg)

    def commit(self, repo, message):
        git(repo, 'add', '-A')
        git(repo, 'commit', '-qm', message)

    def session(self, name, *records, project='-work'):
        path = self.projects / project / (name + '.jsonl')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(lines(*records))
        return path

    def mirrored(self, name, project='-work'):
        return self.device / 'claude/projects' / project / (name + '.jsonl')

    def ids(self, path):
        return [r['message']['id'][4:] for r in self.app.read_mirror(str(path))]

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(self.exe)] + list(args), text=True, timeout=60,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def ok(self, *args):
        done = self.run_cli(*args)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout

    def health(self):
        return self.app.read_json(self.app.health_path(), {})

    def state(self):
        return self.app.read_json(self.app.STATE_PATH, {})

    def calls(self, tool):
        path = self.fake / 'calls'
        return [l for l in (path.read_text().splitlines() if path.exists() else []) if l.startswith(tool + ' ')]

    def other_device(self, *paths, message='sync desktop: 1 records', content='theirs\n'):
        """Push a commit from another machine."""
        clone = Path(tempfile.mkdtemp(dir=str(self.root)))
        git(self.root, 'clone', '-q', str(self.remote), str(clone))
        for path in paths:
            (clone / path).parent.mkdir(parents=True, exist_ok=True)
            (clone / path).write_text(content)
        self.commit(clone, message)
        git(clone, 'push', '-q')

    def quiet(self, action, *args, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(out):
            result = action(*args, **kwargs)
        self.printed = out.getvalue()
        return result


class FaultIsolationTests(Machine):
    def mirror(self, src, dst, state):
        return self.app.mirror_file(str(src), str(dst), state, self.app.strip_claude_record, self.app.collapse_claude)

    def test_records_around_a_damaged_line_are_saved_and_the_file_is_retried(self):
        src, dst, state = self.session('a', claude('1'), b'{"half":', claude('2', second=1)), self.root / 'm/a.jsonl', {}
        with self.assertRaisesRegex(ValueError, 'Invalid transcript JSON at line 2'):
            self.mirror(src, dst, state)
        self.assertEqual(self.ids(dst), ['1', '2'])
        self.assertEqual(state, {}, 'state must not advance, so that the file is read again')
        saved = dst.read_bytes()
        src.write_bytes(lines(claude('2', second=1), b'\xff\xfe'))
        with self.assertRaises(ValueError):
            self.mirror(src, dst, state)
        self.assertEqual(dst.read_bytes(), saved, 'an archive never shrinks')
        src.write_bytes(lines(claude('1'), claude('2', second=1), claude('3', second=2)))
        self.assertEqual(self.mirror(src, dst, state)[0], 1)
        self.assertIn(str(src), state)

    def test_json_that_is_not_an_object_carries_no_usage(self):
        src, dst, state = self.session('a', 1, None, [], 'text', claude('1')), self.root / 'm/a.jsonl', {}
        self.mirror(src, dst, state)
        self.assertEqual(self.ids(dst), ['1'])
        self.assertIn(str(src), state)

    def test_odd_values_are_dropped_and_the_usage_around_them_still_counts(self):
        odd = dict(claude('x'), requestId={'not': 'an id'})
        for name, strange in (('x', odd), ('y', claude('y', note='\ud800')), ('z', claude('z', note='please fix the login page'))):
            src, dst = self.session(name, claude('1'), strange, claude('2', second=1)), self.root / 'm' / (name + '.jsonl')
            self.mirror(src, dst, {})
            self.assertEqual(self.ids(dst), ['1', name, '2'])
            self.assertNotIn('login', dst.read_text())
            self.assertEqual([r['message']['usage']['output_tokens'] for r in self.app.read_mirror(str(dst))], [5, 5, 5])

    def test_a_record_the_merge_cannot_handle_does_not_take_the_others_with_it(self):
        src, dst = self.session('a', claude('1'), claude('bad'), claude('2', second=1)), self.root / 'm/a.jsonl'
        real = self.app.strip_claude_record
        def strip(rec):
            if rec['message']['id'] == 'msg-bad':
                raise TypeError('a bug')
            return real(rec)
        with self.assertRaisesRegex(ValueError, 'line 2'):
            self.app.mirror_file(str(src), str(dst), {}, strip, self.app.collapse_claude)
        self.assertEqual(self.ids(dst), ['1', '2'])

    def test_one_bad_line_file_folder_and_archive_leave_the_rest_published(self):
        """Every fault comes before healthy files in walk order."""
        self.session('damaged', claude('d1'), b'{broken', claude('d2', second=1), project='-a')
        denied = self.session('denied', claude('no'), project='-a')
        shut = self.session('inside', claude('no'), project='-b').parent
        self.session('archive', claude('new'), project='-c')
        kept = self.mirrored('archive', '-c')
        kept.parent.mkdir(parents=True)
        kept.write_bytes(b'<<<<<<< Updated upstream\n')
        self.session('good', claude('g'), project='-z')
        rollout = self.home / '.codex/sessions/2026/r.jsonl'
        rollout.parent.mkdir(parents=True)
        rollout.write_bytes(lines(codex(5)))
        denied.chmod(0)
        shut.chmod(0)
        self.addCleanup(shut.chmod, 0o755)
        if os.access(str(denied), os.R_OK):
            self.skipTest('running as root')
        done = self.run_cli('sync')
        self.assertEqual(done.returncode, 1)
        self.assertIn('4 paths could not be fully read', done.stderr)
        self.assertIn('2 x Permission denied', done.stderr)
        published = git(self.remote, 'ls-tree', '-r', '--name-only', 'main').splitlines()
        for path in ('claude/projects/-z/good.jsonl', 'claude/projects/-a/damaged.jsonl',
                     'codex/sessions/2026/r.jsonl', 'meta.json'):
            self.assertIn('devices/laptop/' + path, published)
        self.assertNotIn('devices/laptop/claude/projects/-c/archive.jsonl', published, 'a damaged archive stays here')
        self.assertEqual(self.ids(self.mirrored('damaged', '-a')), ['d1', 'd2'])
        self.assertEqual(kept.read_bytes(), b'<<<<<<< Updated upstream\n')
        self.assertEqual({Path(p).name for p in self.state()}, {'good.jsonl', 'r.jsonl'})
        health = self.health()
        self.assertEqual({Path(p).name for p in health['held']}, {'damaged.jsonl', 'denied.jsonl', '-b', 'archive.jsonl'})
        self.assertFalse(health['sync']['ok'])
        problems = self.app.sync_health()['problems']
        self.assertEqual(len(problems), 1, problems)
        self.assertIn('4 paths could not be fully read', problems[0])
        # Everything repaired: the next sync takes in the rest and is healthy.
        denied.chmod(0o644)
        shut.chmod(0o755)
        kept.unlink()
        self.session('damaged', claude('d1'), claude('d2', second=1), claude('d3', second=2), project='-a')
        self.ok('sync')
        self.assertEqual(self.app.sync_health()['problems'], [])
        self.assertEqual(self.ids(self.mirrored('inside', '-b')), ['no'])

    def test_sources_that_vanish_during_the_walk_are_not_refusals(self):
        self.session('a', claude('1'), project='-a')
        gone = self.session('b', claude('2'), project='-b')
        self.session('c', claude('3'), project='-c')
        real, held, state = self.app.mirror_file, {}, {}

        def deleting(src, *args):
            shutil.rmtree(str(gone.parent), ignore_errors=True)
            return real(src, *args)
        with patch.object(self.app, 'mirror_file', deleting):
            result = self.app.mirror_tree({}, state, [str(self.home / '.claude')], str(self.home / '.codex'),
                                          str(self.device), held)
        self.assertEqual((result[0], result[3], held), (2, 0, {}))
        self.assertEqual(len(state), 2)

    def test_state_survives_a_failure_after_mirroring(self):
        self.session('a', claude('1'))
        with patch.object(self.app, 'mirror_tree', side_effect=lambda cfg, state, *rest: state.update(a={'x': 1}) or 1 / 0), \
                self.assertRaises(ZeroDivisionError):
            self.quiet(self.app.sync_device, [])
        self.assertEqual(self.state(), {'a': {'x': 1}})

    def test_a_compressed_session_without_zstd_does_not_end_the_run(self):
        """Cron's PATH has no Homebrew: Codex compressing one rollout used to
        abort the whole sync, nightly, before anything was committed."""
        folder = self.home / '.codex/sessions'
        folder.mkdir(parents=True)
        (folder / 'a.jsonl.zst').write_bytes(b'\x28\xb5\x2f\xfd')
        (folder / 'b.jsonl').write_bytes(lines(codex(5)))
        self.session('good', claude('g'))
        with patch.dict(sys.modules, {'compression': None}), patch.object(self.app, 'which_zstd', return_value=None), \
                self.assertRaises(self.app.IncompleteSync):
            self.quiet(self.app.cmd_sync, [])
        self.assertIn('devices/laptop/codex/sessions/b.jsonl', git(self.remote, 'ls-tree', '-r', '--name-only', 'main'))
        self.assertIn('zstd', list(self.health()['held'].values())[0])

    def test_zstd_is_found_outside_a_timers_path(self):
        tool = self.home / '.local/bin/zstd'
        tool.write_text('#!/bin/sh\n')
        tool.chmod(0o755)
        with patch.dict(os.environ, {'PATH': '/nowhere'}):
            self.assertEqual(self.app.which_zstd(), str(tool))

    def test_optional_steps_never_cost_the_upload(self):
        self.session('a', claude('1'))
        with patch.object(self.app, 'maybe_self_update', side_effect=PermissionError(13, 'Permission denied')), \
                patch.object(self.app, 'adopt_capture', side_effect=KeyError('x')):
            self.quiet(self.app.cmd_sync, [])
        self.assertIn('ccfleet update skipped: Permission denied', self.printed)
        self.assertIn('sync laptop', git(self.remote, 'log', '-1', '--format=%s', 'main'))


class CaptureTests(Machine):
    def test_a_session_deleted_before_the_sync_is_still_published(self):
        doomed = self.session('agent-1', claude('1'), claude('2', second=1), project='-p/s/subagents')
        self.assertIn('captured 2 new usage records from 1 file', self.ok('capture'))
        shutil.rmtree(str(doomed.parents[1]))
        self.session('later', claude('3'))
        self.ok('sync')
        self.assertIn(': 3 records', git(self.remote, 'log', '-1', '--format=%s', 'main'))
        self.assertEqual(self.ids(self.mirrored('agent-1', '-p/s/subagents')), ['1', '2'])
        self.assertIn('agent-1.jsonl', git(self.remote, 'ls-tree', '-r', '--name-only', 'main'))
        self.assertNotIn('SECRET', git(self.data, 'show', 'HEAD'))

    def test_capture_runs_neither_git_nor_ccusage_and_leaves_meta_to_sync(self):
        self.session('a', claude('1'))
        before = git(self.data, 'rev-parse', 'HEAD')
        self.ok('capture')
        self.assertEqual(self.calls('git') + self.calls('ccusage'), [])
        self.assertEqual(git(self.data, 'rev-parse', 'HEAD'), before)
        self.assertFalse((self.device / 'meta.json').exists())
        self.assertEqual(self.ids(self.mirrored('a')), ['1'])
        self.assertTrue(self.health()['capture']['ok'])

    def test_capture_leaves_quietly_while_a_sync_holds_the_lock(self):
        self.session('a', claude('1'))
        with self.app.file_lock(self.app.sync_lock_path()):
            done = self.run_cli('capture')
            self.assertTrue(self.app.sync_running())
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))
        self.assertFalse(self.mirrored('a').exists())
        self.assertEqual(self.health(), {})
        self.assertFalse(self.app.sync_running())
        self.ok('capture')
        self.assertTrue(self.mirrored('a').exists())

    def test_captures_at_any_moment_converge_to_one_pass(self):
        """Cut anywhere, also inside a line and inside one streamed response."""
        rnd = random.Random(11)
        for case in range(60):
            is_codex = case % 3 == 0
            if is_codex:
                records = [codex(rnd.randrange(4), i % 60) for i in range(30)]
                strip, collapse = self.app.strip_codex_record, self.app.collapse_codex
            else:
                records = [claude(str(rnd.randrange(8)), rnd.randrange(1, 9), i % 60) for i in range(30)]
                records[5]['message']['id'] = None
                strip, collapse = self.app.strip_claude_record, self.app.collapse_claude
            raw = lines(*records)
            src, once, many = (self.root / str(case) / n for n in ('src.jsonl', 'once.jsonl', 'many.jsonl'))
            src.parent.mkdir()
            state = {}
            for cut in sorted(rnd.randrange(len(raw)) for _ in range(6)) + [len(raw)]:
                src.write_bytes(raw[:cut])
                self.app.mirror_file(str(src), str(many), state, strip, collapse)
            self.app.mirror_file(str(src), str(once), {}, strip, collapse)
            self.assertEqual(many.read_bytes(), once.read_bytes(), case)

    def test_repeats_that_are_collapsed_are_not_counted_as_new_on_every_capture(self):
        path = self.session('a', *[claude('1', n) for n in range(1, 20)])
        self.assertIn('captured 1 new usage record ', self.ok('capture'))
        with path.open('ab') as fh:
            fh.write(lines(claude('2', second=1)))
        self.assertIn('captured 1 new usage record ', self.ok('capture'))
        self.assertIn('captured 0 new', self.ok('capture'))
        self.assertEqual(self.health()['uncommittedRecords'], 2)

    def test_a_mirror_put_back_to_an_older_copy_is_read_again(self):
        path = self.session('a', claude('1'))
        self.ok('sync')
        with path.open('ab') as fh:
            fh.write(lines(claude('2', second=1)))
        self.ok('capture')
        git(self.data, 'checkout', '-q', '.')
        self.assertEqual(self.ids(self.mirrored('a')), ['1'])
        self.ok('capture')
        self.assertEqual(self.ids(self.mirrored('a')), ['1', '2'])

    def test_plain_and_compressed_copies_of_one_session_settle(self):
        if not shutil.which('zstd') and not self.app.which_zstd():
            self.skipTest('zstd unavailable')
        folder = self.home / '.codex/sessions'
        folder.mkdir(parents=True)
        (folder / 'a.jsonl').write_bytes(lines(codex(5), codex(9, 1)))
        subprocess.run([self.app.which_zstd(), '-q', '-k', str(folder / 'a.jsonl')], check=True)
        self.ok('capture')
        self.assertIn('captured 0 new usage records from 0 files', self.ok('capture'))

    def test_collected_accounts_are_captured_once_a_sync_has_introduced_them(self):
        peer = self.root / 'peer/.claude/projects/-p'
        peer.mkdir(parents=True)
        (peer / 's.jsonl').write_bytes(lines(claude('1')))
        cand = {'user': 'alice', 'eligible': True, 'skip': '', 'home': str(self.root / 'peer'), 'claudeState': 'ok',
                'codexState': 'missing', 'claudeDir': str(self.root / 'peer/.claude'), 'codexDir': None}
        self.configure(collectOtherUsers=True)
        folder = self.data / 'devices/laptop.alice'
        with patch.object(self.app, 'local_user_candidates', return_value=[cand]):
            self.quiet(self.app.cmd_capture, [])
            self.assertFalse(folder.exists(), 'a folder without meta.json would look like an unknown device')
            self.quiet(self.app.cmd_sync, [])
            meta = (folder / 'meta.json').read_bytes()
            (peer / 'gone.jsonl').write_bytes(lines(claude('2')))
            self.quiet(self.app.cmd_capture, [])
            self.assertEqual((folder / 'meta.json').read_bytes(), meta)
            shutil.rmtree(str(peer))
        # The account opts out before the next sync, which still commits it.
        with patch.object(self.app, 'local_user_candidates', return_value=[]):
            self.quiet(self.app.cmd_sync, [])
        self.assertIn('devices/laptop.alice/claude/projects/-p/gone.jsonl',
                      git(self.remote, 'ls-tree', '-r', '--name-only', 'main'))
        self.assertEqual(git(self.data, 'status', '--porcelain'), '')

    def test_a_killed_runs_temporary_file_is_not_published(self):
        self.session('a', claude('1'))
        self.ok('capture')
        (self.mirrored('a').parent / '.ccfleet-abc123').write_text('{"half')
        self.ok('sync')
        self.assertNotIn('.ccfleet-', git(self.remote, 'ls-tree', '-r', '--name-only', 'main'))


class PullTests(Machine):
    """Captured records wait uncommitted. No pull may move, hide or mix them."""
    def setUp(self):
        Machine.setUp(self)
        self.live = self.session('a', claude('1'))
        self.ok('sync')

    def capture_more(self, *names):
        with self.live.open('ab') as fh:
            fh.write(lines(*[claude(n, second=10 + i) for i, n in enumerate(names)]))
        self.ok('capture')
        return os.stat(str(self.mirrored('a')))

    def test_a_report_takes_in_the_fleet_without_touching_captured_files(self):
        before = self.capture_more('2')
        self.session('new', claude('n'))
        self.ok('capture')
        self.other_device('devices/desktop/meta.json')
        self.quiet(self.app.refresh, str(self.data), [])
        self.assertTrue((self.data / 'devices/desktop/meta.json').exists())
        after = os.stat(str(self.mirrored('a')))
        self.assertEqual((before.st_ino, before.st_mtime_ns), (after.st_ino, after.st_mtime_ns))
        self.assertEqual(self.ids(self.mirrored('new')), ['n'])
        self.assertEqual(git(self.data, 'stash', 'list'), '')

    def test_banked_commits_and_captured_files_stay_in_place_when_the_fleet_moved_on(self):
        self.capture_more('2')
        self.ok('sync', '--no-push')
        banked = git(self.data, 'log', '-1', '--format=%an %ae %at %s')
        before = self.capture_more('3')
        self.other_device('devices/desktop/meta.json')
        self.quiet(self.app.refresh, str(self.data), [])
        after = os.stat(str(self.mirrored('a')))
        self.assertEqual((before.st_ino, before.st_mtime_ns), (after.st_ino, after.st_mtime_ns))
        self.assertEqual(git(self.data, 'log', '-1', '--format=%an %ae %at %s'), banked)
        self.assertEqual(git(self.data, 'rev-parse', 'HEAD^'), git(self.remote, 'rev-parse', 'main'))
        self.assertEqual(git(self.data, 'status', '--porcelain').split()[0], 'M')
        self.assertEqual(self.ids(self.mirrored('a')), ['1', '2', '3'])
        self.ok('sync')
        self.assertEqual(git(self.data, 'rev-parse', 'HEAD'), git(self.remote, 'rev-parse', 'main'))
        git(self.data, 'fsck', '--strict')

    def test_a_folder_compacted_elsewhere_never_gets_conflict_markers(self):
        self.capture_more('2')
        self.other_device('devices/laptop/claude/projects/-work/a.jsonl', message='compact laptop: 1 -> 1')
        result = self.quiet(self.app.pull_fleet, str(self.data))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.ids(self.mirrored('a')), ['1', '2'])
        self.assertIn('compact laptop', git(self.data, 'log', '--format=%s'))
        self.ok('sync')
        self.assertEqual(git(self.data, 'status', '--porcelain'), '')

    def test_a_clash_outside_this_devices_folder_moves_nothing(self):
        (self.data / 'fleet.json').write_text('{"mine": 1}\n')
        self.commit(self.data, 'release ccfleet 9.0.0')
        self.capture_more('2')
        head = git(self.data, 'rev-parse', 'HEAD')
        self.other_device('fleet.json', message='release ccfleet 9.0.1', content='{"theirs": 1}\n')
        result = self.quiet(self.app.pull_fleet, str(self.data))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('fleet.json', result.stdout)
        self.assertEqual(git(self.data, 'rev-parse', 'HEAD'), head)
        self.assertFalse((self.data / '.git/rebase-merge').exists())
        done = self.run_cli('sync')
        self.assertEqual(done.returncode, 1)
        self.assertIn('both change fleet.json', done.stderr)
        self.assertEqual(self.ids(self.mirrored('a')), ['1', '2'])
        self.assertIn('both change fleet.json', ' '.join(self.app.sync_health()['problems']))

    def test_deletions_and_blobless_clones_are_replayed(self):
        clone = self.root / 'blobless'
        self.other_device('devices/laptop/old.jsonl', 'devices/desktop/big.jsonl')
        git(self.root, 'clone', '-q', '--filter=blob:none', self.remote.as_uri(), str(clone))
        self.configure(dataDir=str(clone))
        git(clone, 'rm', '-q', 'devices/laptop/old.jsonl')
        git(clone, 'commit', '-qm', 'sync laptop: 0 records')
        self.other_device('devices/desktop/big.jsonl', content='newer\n')
        result = self.quiet(self.app.pull_fleet, str(clone))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual((clone / 'devices/desktop/big.jsonl').read_text(), 'newer\n')
        self.assertFalse((clone / 'devices/laptop/old.jsonl').exists())
        self.assertEqual(git(clone, 'status', '--porcelain'), '')
        self.assertEqual(git(clone, 'rev-list', '--count', 'origin/main..HEAD'), '1')

    def test_a_pull_without_a_network_or_upstream_changes_nothing(self):
        self.capture_more('2')
        git(self.data, 'remote', 'set-url', 'origin', str(self.root / 'nowhere'))
        self.assertNotEqual(self.quiet(self.app.pull_fleet, str(self.data)).returncode, 0)
        self.assertEqual(self.ids(self.mirrored('a')), ['1', '2'])
        fresh = self.root / 'fresh'
        git(self.root, 'init', '-q', str(fresh))
        (fresh / 'x').write_text('x')
        self.commit(fresh, 'unrelated')
        git(fresh, 'remote', 'add', 'origin', str(self.remote))
        self.assertNotEqual(self.quiet(self.app.pull_fleet, str(fresh)).returncode, 0)

    def test_snapshots_commit_captured_records_first(self):
        self.capture_more('2')
        report = subprocess.CompletedProcess([], 0, '{"daily": []}', '')
        real = subprocess.run
        with patch.object(self.app.subprocess, 'run', side_effect=lambda args, **kw: report if '--json' in args else real(args, **kw)):
            self.quiet(self.app.cmd_snapshot, ['--output', str(self.root / 'r.json'), 'daily', '--no-pull', '--offline'])
        saved = self.app.verify_snapshot(str(self.root / 'r.json'))['snapshot']
        self.assertEqual(saved['sourceCommit'], git(self.data, 'rev-parse', 'HEAD'))
        self.assertIn(': 1 records', git(self.data, 'log', '-1', '--format=%s'))
        self.assertEqual(self.health()['uncommittedRecords'], 0)


class RareTroubleTests(Machine):
    """Each of these once stopped a device for good or published something wrong."""
    def setUp(self):
        Machine.setUp(self)
        self.live = self.session('a', claude('1'))
        self.ok('sync')

    def capture_more(self, *names):
        with self.live.open('ab') as fh:
            fh.write(lines(*[claude(n, second=10 + i) for i, n in enumerate(names)]))
        self.ok('capture')

    def published(self, path):
        return git(self.remote, 'show', 'main:' + path)

    def rewrite(self, change, message):
        """Another machine changes the fleet with git alone."""
        clone = Path(tempfile.mkdtemp(dir=str(self.root)))
        git(self.root, 'clone', '-q', str(self.remote), str(clone))
        change(clone)
        self.commit(clone, message)
        git(clone, 'push', '-q', '-f')

    def test_a_folder_the_fleet_renamed_does_not_come_back(self):
        self.capture_more('2')
        self.live.unlink()
        self.rewrite(lambda clone: git(clone, 'mv', 'devices/laptop/claude/projects/-work', 'devices/laptop/claude/projects/p-hidden'), 'hide names')
        self.ok('sync')
        names = git(self.remote, 'ls-tree', '-r', '--name-only', 'main')
        self.assertNotIn('-work', names)
        self.assertEqual(self.ids(self.mirrored('a', 'p-hidden')), ['1', '2'])
        self.ok('sync')
        self.assertNotIn('-work', git(self.remote, 'ls-tree', '-r', '--name-only', 'main'))

    def test_a_file_the_fleet_deleted_is_neither_restored_nor_lost(self):
        self.capture_more('2')
        self.live.unlink()
        self.rewrite(lambda clone: git(clone, 'rm', '-qr', 'devices/laptop/claude'), 'remove')
        done = self.run_cli('sync')
        self.assertEqual(done.returncode, 1)
        self.assertIn('a.jsonl', done.stderr)
        self.assertNotIn('a.jsonl', git(self.remote, 'ls-tree', '-r', '--name-only', 'main'))
        self.assertEqual(self.ids(self.mirrored('a')), ['1', '2'])

    def test_rewritten_fleet_history_does_not_stop_a_device(self):
        self.other_device('devices/desktop/one.jsonl', content='{}\n')
        self.ok('sync')
        self.other_device('devices/desktop/two.jsonl', content='{}\n')
        self.ok('sync')
        clone = Path(tempfile.mkdtemp(dir=str(self.root)))
        git(self.root, 'clone', '-q', str(self.remote), str(clone))
        tree = git(clone, 'rev-parse', 'HEAD^{tree}')
        git(clone, 'reset', '-q', '--hard', git(clone, 'commit-tree', tree, '-m', 'squashed'))
        git(clone, 'push', '-q', '-f')
        self.capture_more('2')
        self.ok('sync')
        self.assertEqual(git(self.remote, 'log', '-1', '--skip=1', '--format=%s', 'main'), 'squashed')
        self.assertIn('msg-2', self.published('devices/laptop/claude/projects/-work/a.jsonl'))

    def test_a_damaged_archive_is_never_published_by_any_command(self):
        good = self.published('devices/laptop/claude/projects/-work/a.jsonl')
        self.mirrored('a').write_text('<<<<<<< HEAD\n' + self.mirrored('a').read_text())
        self.quiet(self.app.commit_devices, str(self.data), 'laptop', 1, ['laptop'])
        self.assertIn('not publishing', self.printed)
        self.assertEqual(git(self.data, 'show', 'HEAD:devices/laptop/claude/projects/-work/a.jsonl'), good)
        self.other_device('devices/laptop/claude/projects/-work/a.jsonl', content=good + '\n\n')
        self.run_cli('sync')
        self.assertNotIn('<<<<', self.published('devices/laptop/claude/projects/-work/a.jsonl'))

    def test_locks_left_by_a_killed_run_do_not_last(self):
        self.capture_more('2')
        self.ok('sync', '--no-push')
        self.other_device('devices/desktop/meta.json', content='{}\n')
        locks = [self.data / '.git' / name for name in ('ccfleet-replay-index.lock', 'index.lock')]
        for lock in locks:
            lock.write_text('')
        os.utime(str(locks[1]), (1, 1))
        self.ok('sync')
        self.assertFalse(any(lock.exists() for lock in locks))
        self.assertEqual(git(self.data, 'rev-parse', 'HEAD'), git(self.remote, 'rev-parse', 'main'))

    @unittest.skipIf(hasattr(os, 'getuid') and os.getuid() == 0, 'root may read everything')
    def test_a_folder_that_only_lists_its_names_is_reported(self):
        self.session('b', claude('b'), project='-closed')
        folder = self.projects / '-closed'
        folder.chmod(0o600)
        self.addCleanup(folder.chmod, 0o700)
        done = self.run_cli('sync')
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn('ermission denied', done.stderr)

    def test_a_wrong_capture_interval_is_not_saved(self):
        with self.assertRaises(ValueError):
            self.quiet(self.app.cmd_autosync, ['daily', '--capture', '7'])
        self.assertEqual(self.app.load_config()['captureMinutes'], self.app.CAPTURE_MINUTES)
        with self.assertRaisesRegex(ValueError, 'Turn those on too'):
            self.quiet(self.app.cmd_autosync, ['--capture', 'off'])

    def test_a_crash_while_mirroring_still_lets_an_update_in(self):
        with patch.object(self.app, 'mirror_tree', side_effect=KeyError('bug')), patch.object(self.app, 'update_tool') as update:
            with self.assertRaises(KeyError):
                self.quiet(self.app.sync_device, [])
        update.assert_called_once()

    def test_line_ends_changed_by_windows_do_not_cause_endless_reading(self):
        self.mirrored('a').write_bytes(self.mirrored('a').read_bytes().replace(b'\n', b'\r\n'))
        os.unlink(self.app.STATE_PATH)
        self.ok('capture')
        with patch.object(self.app, 'transcript_stream', side_effect=AssertionError('read again')):
            self.quiet(self.app.cmd_capture, [])


class HealthTests(Machine):
    def start_hanging_sync(self):
        """A sync stuck on the network, after it has mirrored everything."""
        self.session('a', claude('1'))
        (self.fake / 'hang').touch()
        process = subprocess.Popen([sys.executable, str(self.exe), 'sync', '--scheduled'], start_new_session=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.addCleanup(process.stdout.close)
        deadline = time.monotonic() + 20
        while not any(' fetch ' in c for c in self.calls('git')) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(len(self.state()), 1, 'state is saved before anything needs a network')
        self.assertEqual(self.ids(self.mirrored('a')), ['1'])
        self.assertTrue(self.app.sync_health()['running'])
        self.assertEqual(self.app.sync_health()['problems'], [], 'a running sync is not a problem')
        return process

    def test_a_killed_sync_is_visible_until_one_finishes(self):
        process = self.start_hanging_sync()
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        problems = self.app.sync_health()['problems']
        self.assertEqual(len(problems), 1, problems)
        self.assertRegex(problems[0], 'The sync started .* never finished')
        self.assertIn('never finished', self.ok('status'))
        (self.fake / 'hang').unlink()
        self.ok('sync', '--scheduled')
        self.assertEqual(self.app.sync_health()['problems'], [])
        self.assertRegex(Path(self.app.log_path()).read_text(), 'note: the sync started .* never finished')

    def test_a_stopped_sync_says_so_and_its_network_child_ends(self):
        process = self.start_hanging_sync()
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=10), 128 + signal.SIGTERM)
        run = self.health()['sync']
        self.assertEqual((run['ok'], run['error']), (False, 'stopped by SIGTERM'))
        self.assertIn('stopped by SIGTERM', self.app.sync_health()['problems'][0])

    def test_a_scheduled_sync_cannot_hold_the_lock_for_ever(self):
        self.session('a', claude('1'))
        (self.fake / 'hang').touch()
        with patch.object(self.app, 'RUN_LIMIT', 2), self.assertRaises(SystemExit):
            self.quiet(self.app.cmd_sync, ['--scheduled'])
        self.assertIn('without finishing', self.health()['sync']['error'])
        self.assertFalse(self.app.sync_running())

    def test_a_refused_push_is_recorded_and_clears(self):
        self.session('a', claude('1'))
        git(self.data, 'remote', 'set-url', 'origin', str(self.root / 'nowhere'))
        done = self.run_cli('sync')
        self.assertEqual(done.returncode, 1)
        self.assertEqual(len(self.state()), 1)
        self.assertIn('sync laptop', git(self.data, 'log', '-1', '--format=%s'))
        health = self.app.sync_health()
        self.assertEqual(len(health['problems']), 1, health['problems'])
        self.assertIn('Nothing has reached the fleet since', health['problems'][0])
        self.assertEqual(health['lastPushFailure']['kind'], 'error')
        git(self.data, 'remote', 'set-url', 'origin', self.remote.as_uri())
        self.ok('sync')
        self.assertEqual(self.app.sync_health()['problems'], [])
        self.assertTrue(self.app.sync_health()['lastSyncOk'])

    def test_being_offline_is_a_problem_only_after_days(self):
        def since(days):
            stamp = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() - days * 86400))
            self.app.write_json(self.app.PUSH_STATE_PATH, {'kind': 'offline', 'pendingSince': stamp, 'lastError': 'no route'})
            return self.app.sync_health()['problems']
        self.assertEqual(since(1), [])
        self.assertIn('Offline since', since(4)[0])

    def test_a_schedule_that_stopped_running_is_a_problem(self):
        self.configure(syncMinutes=1440, captureMinutes=5)
        (self.fake / 'crontab').write_text(self.app.cron_job('sync', 1440) + '\n' + self.app.cron_job('capture', 5) + '\n')

        def ran(sync_hours, capture_hours):
            stamp = lambda h: time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() - h * 3600))
            self.app.write_json(self.app.health_path(), {
                job: {'started': stamp(h), 'finished': stamp(h), 'ok': True}
                for job, h in (('sync', sync_hours), ('capture', capture_hours))})
            return self.app.sync_health()['problems']
        self.assertEqual(ran(20, 0.1), [])
        self.assertEqual(ran(1, 30), [], 'a sync captures too')
        self.assertRegex(ran(50, 0.1)[0], 'No sync has run since .* scheduled once a day')
        self.assertRegex(ran(20, 5)[0], 'No capture has run since .* every 5 min')

    def test_the_log_is_capped_and_repeats_nothing(self):
        path = Path(self.app.log_path())
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('old line\n' * 60000)
        self.session('a', claude('1'), b'{broken')
        for _ in range(3):
            self.assertEqual(self.run_cli('capture', '--scheduled').returncode, 1)
        text = path.read_text()
        self.assertLess(len(text), self.app.LOG_LIMIT)
        self.assertTrue(text.startswith('old line\n'))
        self.assertEqual(text.count('could not be fully read'), 1, 'one report until something changes')
        self.assertRegex(text, r'\n2\d{3}-\S+Z captured 1 new usage record from 1 file\n')
        self.session('a', claude('1'))
        self.ok('capture', '--scheduled')
        size = path.stat().st_size
        self.ok('capture', '--scheduled')
        self.assertEqual(path.stat().st_size, size, 'an idle capture logs nothing')

    def test_unexpected_errors_reach_the_log(self):
        with patch.object(self.app, 'capture_device', side_effect=TypeError('surprise')), self.assertRaises(SystemExit):
            self.quiet(self.app.cmd_capture, ['--scheduled'])
        self.assertIn('TypeError: surprise', Path(self.app.log_path()).read_text())
        self.assertIn('surprise', self.app.sync_health()['problems'][0])

    def test_a_token_in_a_remote_url_is_not_written_down(self):
        self.assertEqual(self.app.one_line("fatal: 'https://user:ghp_x@github.com/a/b'"), "fatal: 'https://github.com/a/b'")
        log = io.StringIO()
        self.app.LogTee(io.StringIO(), log).write('to https://ghp_x@github.com/a\n')
        self.assertNotIn('ghp_x', log.getvalue())

    def test_a_damaged_health_file_does_not_stop_a_sync(self):
        self.session('a', claude('1'))
        for text in ('[]', '{', ''):
            path = Path(self.app.health_path())
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            self.ok('sync')


    def test_an_unwritable_log_or_health_file_does_not_stop_a_sync(self):
        self.session('a', claude('1'))
        for path in (self.app.log_path(), self.app.health_path()):
            os.makedirs(path)               # neither a file nor writable as one
        done = self.run_cli('sync', '--scheduled')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('could not open', done.stderr)
        self.assertIn('could not write', done.stderr)
        self.assertIn('sync laptop', git(self.remote, 'log', '-1', '--format=%s', 'main'))


class ScheduleTests(Machine):
    OTHER = '0 1 * * * /other/job --with "ccfleet sync"\n'

    def setUp(self):
        Machine.setUp(self)
        self.platform('darwin')
        sleep = patch.object(self.app.time, 'sleep')
        sleep.start()
        self.addCleanup(sleep.stop)
        self.app.FIRST_RUN_WAIT = 0.2

    def platform(self, name):
        scope = patch.object(self.app.sys, 'platform', name)
        scope.start()
        self.addCleanup(scope.stop)

    def crontab(self, text=None):
        path = self.fake / 'crontab'
        if text is not None:
            path.write_text(text)
        return path.read_text() if path.exists() else ''

    def old_line(self, when='0 21 * * *', exe=None):
        return '%s %s sync >/dev/null 2>&1 # ccfleet-sync\n' % (when, exe or self.exe)

    def agent(self, job):
        path = Path(self.app.agent_path(job))
        return plistlib.loads(path.read_bytes()) if path.exists() else None

    def loaded(self):
        return sorted(p.name[len('agent.com.ccfleet.'):] for p in self.fake.glob('agent.*'))

    def test_launch_agents_replace_only_ccfleets_cron_line_once_loaded(self):
        self.crontab(self.OTHER + self.old_line())
        self.quiet(self.app.cmd_autosync, ['daily', '--at', '21:00'])
        self.assertIn('launchd, once a day, capturing every 5 min', self.printed)
        self.assertEqual(self.crontab(), self.OTHER)
        self.assertEqual(self.loaded(), ['capture', 'sync'])
        loads = [c for c in self.calls('launchctl') if ' bootstrap ' in c]
        self.assertEqual(len(loads), 2)
        self.assertTrue(all(c.endswith('cron=1') for c in loads), 'cron goes only after both agents loaded')
        sync, capture = self.agent('sync'), self.agent('capture')
        self.assertEqual(sync['ProgramArguments'], [str(self.exe), 'sync', '--scheduled'])
        self.assertEqual(sync['StartCalendarInterval'], [{'Hour': 21, 'Minute': 0}])
        self.assertEqual(capture['ProgramArguments'], [str(self.exe), 'capture', '--scheduled'])
        self.assertEqual(len(capture['StartCalendarInterval']), 12)
        self.assertIn('/opt/homebrew/bin', sync['EnvironmentVariables']['PATH'])
        self.assertEqual(os.stat(self.app.agent_path('sync')).st_mode & 0o022, 0)
        cfg = self.app.load_config()
        self.assertEqual((cfg['syncMinutes'], cfg['syncTime'], cfg['captureMinutes']), (1440, '21:00', 5))
        self.assertEqual(self.app.sync_health()['problems'], [])
        self.quiet(self.app.cmd_autosync, ['daily', '--at', '21:00'])
        self.assertEqual(self.loaded(), ['capture', 'sync'], 'running it again is safe')

    def test_the_first_run_is_reported(self):
        health = self.app.health_path()
        run = {'started': '9999', 'finished': '9999', 'ok': False, 'error': 'push failed: denied'}
        self.app.write_json(str(self.root / 'result.json'), {'sync': run})
        os.makedirs(os.path.dirname(health), exist_ok=True)
        (self.fake / 'kick').write_text('cp "%s" "%s"\n' % (self.root / 'result.json', health))
        self.app.FIRST_RUN_WAIT = 30             # ends as soon as the run has
        self.assertIn('FIRST RUN FAILED', self.quiet(self.app.enable_autosync, 30))
        self.app.write_json(str(self.root / 'result.json'), {'sync': dict(run, ok=True)})
        self.assertIn('first run ok', self.quiet(self.app.enable_autosync, 30))

    def test_cron_is_the_fallback_and_nothing_half_installed_stays(self):
        for obstacle in ('no-desktop', 'no-load'):
            (self.fake / obstacle).touch()
            self.crontab(self.OTHER + self.old_line())
            note = self.quiet(self.app.enable_autosync, 60)
            self.assertIn('cron, hourly', note)
            self.assertEqual(self.crontab(), self.OTHER + self.app.cron_job('sync', 60) + '\n'
                             + self.app.cron_job('capture', 5) + '\n')
            self.assertEqual((self.agent('sync'), self.agent('capture'), self.loaded()), (None, None, []))
            (self.fake / obstacle).unlink()

    def test_off_removes_everything_and_nothing_else(self):
        self.crontab(self.OTHER + self.old_line())
        self.quiet(self.app.enable_autosync, 30)
        self.crontab(self.OTHER + self.app.cron_job('sync', 30) + '\n' + self.app.cron_job('capture', 5) + '\n')
        self.quiet(self.app.cmd_autosync, ['off'])
        self.assertEqual((self.crontab(), self.loaded(), self.agent('sync'), self.agent('capture')),
                         (self.OTHER, [], None, None))
        self.assertEqual(self.app.installed_schedule()['sync'], False)
        self.quiet(self.app.adopt_capture)
        self.assertEqual(self.loaded(), [])
        self.assertEqual(self.app.sync_health()['problems'], [])

    def test_captures_can_be_changed_and_turned_off_without_touching_the_sync(self):
        self.quiet(self.app.cmd_autosync, ['daily', '--at', '21:00'])
        self.quiet(self.app.cmd_autosync, ['--capture', '15'])
        self.assertEqual(len(self.agent('capture')['StartCalendarInterval']), 4)
        self.assertEqual(self.agent('sync')['StartCalendarInterval'], [{'Hour': 21, 'Minute': 0}])
        self.quiet(self.app.cmd_autosync, ['--capture', 'off'])
        self.assertEqual(self.loaded(), ['sync'])
        self.quiet(self.app.adopt_capture)
        self.assertEqual(self.loaded(), ['sync'], 'a sync must not bring back what was turned off')
        self.assertEqual(self.app.sync_health()['problems'], [])
        for bad in (['--capture', '7'], ['--capture', 'often'], ['--at', '09:00'], ['nonsense']):
            with self.assertRaises(ValueError):
                self.quiet(self.app.cmd_autosync, bad)

    def test_a_device_with_only_the_old_cron_line_gets_captures_on_its_next_sync(self):
        self.crontab(self.OTHER + self.old_line('30 9 * * *'))
        self.assertIn('Captures are not scheduled', self.app.sync_health()['problems'][0])
        self.session('a', claude('1'))
        self.quiet(self.app.cmd_sync, [])
        self.assertEqual(self.loaded(), ['capture', 'sync'])
        self.assertEqual(self.agent('sync')['StartCalendarInterval'], [{'Hour': 9, 'Minute': 30}])
        self.assertEqual(self.crontab(), self.OTHER)
        cfg = self.app.load_config()
        self.assertEqual((cfg['syncMinutes'], cfg['syncTime'], cfg['deviceId']), (1440, '09:30', 'laptop'))
        self.assertIn('sync laptop', git(self.remote, 'log', '-1', '--format=%s', 'main'))
        before = self.calls('launchctl')
        self.quiet(self.app.cmd_sync, [])
        self.assertEqual([c for c in self.calls('launchctl')[len(before):] if ' print ' not in c], [])

    def test_status_names_the_command_when_adoption_is_not_possible(self):
        self.configure(syncMinutes=1440)
        self.crontab(self.old_line('0 21 * * *', '/somewhere/else/ccfleet'))
        self.quiet(self.app.adopt_capture)
        self.assertEqual(self.crontab(), self.old_line('0 21 * * *', '/somewhere/else/ccfleet'),
                         'a schedule that runs another copy is not ours to change')
        self.assertIn('`ccfleet autosync daily --at 21:00`', self.app.sync_health()['problems'][0])

    def test_a_capture_agent_that_does_not_load_is_tried_again(self):
        self.quiet(self.app.cmd_autosync, ['daily', '--at', '21:00'])
        self.app.remove_agents(['capture'])
        (self.fake / 'no-load').touch()
        with self.assertRaises(RuntimeError):
            self.quiet(self.app.adopt_capture)
        self.assertIn('Captures are not scheduled', self.app.sync_health()['problems'][0])
        self.assertIsNotNone(self.agent('sync'))
        (self.fake / 'no-load').unlink()
        self.quiet(self.app.adopt_capture)
        self.assertEqual(self.loaded(), ['capture', 'sync'])

    def test_a_cron_line_that_cannot_be_removed_is_reported(self):
        self.crontab(self.old_line())
        (self.fake / 'cron-readonly').touch()
        self.quiet(self.app.adopt_capture)
        self.assertEqual(self.loaded(), ['capture', 'sync'])
        self.assertIn('An old cron line', self.app.sync_health()['problems'][0])
        (self.fake / 'cron-readonly').unlink()
        self.quiet(self.app.adopt_capture)
        self.assertEqual(self.crontab().strip(), '')
        self.assertEqual(self.app.sync_health()['problems'], [])

    def test_a_crontab_that_cannot_be_read_is_never_written(self):
        self.crontab(self.OTHER)
        (self.fake / 'cron-denied').touch()
        (self.fake / 'no-desktop').touch()
        with self.assertRaises(RuntimeError):
            self.quiet(self.app.enable_autosync, 60)
        self.assertEqual(self.crontab(), self.OTHER)
        self.assertNotIn('crontab -', self.calls('crontab'))

    def test_linux_cron_and_systemd_devices_get_captures_too(self):
        self.platform('linux')
        self.crontab(self.OTHER + self.old_line('*/30 * * * *'))
        for _ in range(2):
            self.quiet(self.app.adopt_capture)
            self.assertEqual(self.crontab(), self.OTHER + self.app.cron_job('sync', 30) + '\n'
                             + self.app.cron_job('capture', 5) + '\n')
        self.crontab(self.OTHER)
        units = self.home / '.config/systemd/user'
        units.mkdir(parents=True)
        timer = '[Timer]\nOnCalendar=*-*-* 09:35:00\n'
        (units / 'ccfleet-sync.timer').write_text(timer)
        (units / 'ccfleet-sync.service').write_text('[Service]\nExecStart="%s" sync\n' % self.exe)
        (self.fake / 'no-systemd').touch()
        with self.assertRaises(RuntimeError):
            self.quiet(self.app.adopt_capture)
        self.assertFalse((units / 'ccfleet-capture.timer').exists(), 'a leftover would look installed')
        (self.fake / 'no-systemd').unlink()
        self.quiet(self.app.adopt_capture)
        self.assertEqual((units / 'ccfleet-sync.timer').read_text(), timer)
        self.assertIn('sync --scheduled', (units / 'ccfleet-sync.service').read_text())
        self.assertIn('OnUnitActiveSec=5min', (units / 'ccfleet-capture.timer').read_text())
        self.assertIn('capture --scheduled', (units / 'ccfleet-capture.service').read_text())
        self.assertFalse(any('sync' in c for c in self.calls('systemctl')), 'the running sync timer is left alone')
        calls = len(self.calls('systemctl'))
        self.quiet(self.app.adopt_capture)
        self.assertEqual(len(self.calls('systemctl')), calls)
        self.quiet(self.app.disable_autosync)
        self.assertEqual(list(units.iterdir()), [])
        self.assertEqual(self.crontab(), self.OTHER)

    def test_schedules_survive_the_round_trip_through_cron(self):
        for minutes in self.app.SYNC_MINUTES:
            for at in ('00:00', '21:05'):
                expected = (minutes, at if minutes == 1440 else '00:00')
                self.assertEqual(self.app.cron_schedule(self.app.cron_expr(minutes, at) + ' /x/ccfleet sync'), expected)
                per_day = sum(24 if 'Hour' not in t else 1 for t in self.app.calendar_intervals(minutes, at))
                self.assertEqual(per_day, 1440 // minutes)
        self.assertIsNone(self.app.cron_schedule('5 4 * * 0 /x/ccfleet sync'))
        self.assertIsNone(self.app.cron_schedule('0 99 * * * /x/ccfleet sync'))

    def test_scheduling_stays_with_the_invoking_user(self):
        self.crontab(self.old_line())
        with patch.object(self.app, 'SUDO_OWNER', SimpleNamespace(pw_uid=1)):
            self.quiet(self.app.adopt_capture)
        self.assertEqual((self.loaded(), self.crontab()), ([], self.old_line()))


if __name__ == '__main__':
    unittest.main()
