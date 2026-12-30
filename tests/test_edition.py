"""Full or lite: chosen from the machine, and lite must still report in."""
import contextlib
import hashlib
import io
import json
import os
import re
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from test_ccfleet import app

ROOT = Path(__file__).resolve().parents[1]
RECORD = {'type': 'assistant', 'timestamp': '2026-12-01T00:00:00Z', 'requestId': 'r1', 'sessionId': 's1',
          'message': {'id': 'm1', 'model': 'claude-opus-5-6', 'usage': {'input_tokens': 5, 'output_tokens': 7}}}


class DetectionTests(unittest.TestCase):
    def suggest(self, platform, folders=(), memory=8 << 30, wsl=False):
        def listdir(path):
            if path in folders:
                return ['gnome.desktop']
            raise FileNotFoundError(path)
        with patch.object(app.sys, 'platform', platform), patch.object(app.os, 'listdir', side_effect=listdir), \
                patch.object(app.os.path, 'isdir', side_effect=lambda p: wsl and p == '/mnt/wslg'), \
                patch.object(app.os, 'sysconf', side_effect=lambda n: 4096 if n == 'SC_PAGE_SIZE' else memory // 4096):
            return app.suggested_edition()[0]

    def test_only_machines_without_a_desktop_become_lite(self):
        self.assertEqual(self.suggest('darwin'), 'full')
        self.assertEqual(self.suggest('win32'), 'full')
        self.assertEqual(self.suggest('linux'), 'lite')
        self.assertEqual(self.suggest('linux', ['/usr/share/xsessions']), 'full')
        self.assertEqual(self.suggest('linux', ['/usr/share/wayland-sessions']), 'full')
        self.assertEqual(self.suggest('linux', ['/usr/share/xsessions'], memory=512 << 20), 'lite')
        self.assertEqual(self.suggest('linux', wsl=True), 'full')

    def test_a_timer_and_a_login_session_agree(self):
        with patch.dict(os.environ, {'DISPLAY': ':0', 'WAYLAND_DISPLAY': 'wayland-0'}):
            self.assertEqual(self.suggest('linux'), 'lite')

    def test_an_explicit_choice_wins(self):
        with patch.object(app, 'suggested_edition', return_value=('lite', 'x')):
            self.assertEqual([app.edition({'edition': e}) for e in ('full', 'lite', None, 'nonsense')], ['full', 'lite', 'lite', 'lite'])


@unittest.skipIf(os.name == 'nt', 'POSIX installer')
class LiteDeviceTests(unittest.TestCase):
    """A real installer run against local stand-ins for GitHub and its releases.
    The scheduler commands are fakes: the real ones would edit this machine's
    timers."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home, self.bin, self.hub = self.root / 'home', self.root / 'bin', self.root / 'hub.git'
        self.home.mkdir()
        self.bin.mkdir()
        for name, body in (('crontab', 'exit 0'), ('launchctl', 'exit 0'), ('systemctl', 'exit 1'), ('loginctl', 'exit 1'), ('ccusage', 'echo ccusage 20.1.6'),
                           ('gh', 'case "$*" in *user*login*) echo tester ;; "repo view"*) echo PRIVATE ;; esac')):
            path = self.bin / name
            path.write_text('#!/bin/sh\n%s\n' % body)
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
        self.env = {'HOME': str(self.home), 'PATH': '%s:%s:/usr/bin:/bin' % (self.bin, os.path.dirname(sys.executable)),
                    'GIT_CONFIG_NOSYSTEM': '1', 'TERM': 'dumb', 'LANG': 'en_US.UTF-8', 'CCFLEET_RELEASES_URL': (self.root / 'releases').as_uri()}
        self.publish((ROOT / 'ccfleet').read_text(encoding='utf-8'))
        (self.home / '.gitconfig').write_text(
            '[user]\n name = t\n email = t@localhost\n[protocol "file"]\n allow = always\n[init]\n defaultBranch = main\n'
            '[url "file://%s"]\n insteadOf = https://github.com/tester/fleet.git\n' % self.hub)
        seed = self.root / 'seed'
        for device in ('server', 'server.guest', 'server2', 'laptop'):
            folder = seed / 'devices' / device / 'claude/projects/p'
            folder.mkdir(parents=True)
            (folder / 'old.jsonl').write_text(json.dumps(dict(RECORD, requestId=device), separators=(',', ':')) + '\n')
            (seed / 'devices' / device / 'meta.json').write_text(json.dumps(
                {'deviceId': device, 'schemaVersion': 3, 'hostname': socket.gethostname()}))
        (seed / 'fleet.json').write_text(json.dumps({'tool': 'ccfleet'}))
        (seed / 'ccfleet').write_bytes((ROOT / 'ccfleet').read_bytes())
        self.git('init', '-q', '--bare', str(self.hub), cwd=self.root)
        self.git('config', 'uploadpack.allowFilter', 'true', cwd=self.hub)
        self.git('config', 'uploadpack.allowAnySHA1InWant', 'true', cwd=self.hub)
        self.git('symbolic-ref', 'HEAD', 'refs/heads/main', cwd=self.hub)
        for args in (('init', '-q', '-b', 'main'), ('add', '-A'), ('commit', '-qm', 'seed'), ('push', '-q', str(self.hub), 'main')):
            self.git(*args, cwd=seed)
        live = self.home / '.claude/projects/p'
        live.mkdir(parents=True)
        (live / 'new.jsonl').write_text(json.dumps(RECORD) + '\n')
        self.data = self.home / '.local/share/ccfleet/data'

    def publish(self, text, digest=None):
        """What the release workflow uploads."""
        version = re.search(r'^__version__ = "([^"]+)"', text, re.M).group(1)
        for folder in (self.root / 'releases/latest/download', self.root / ('releases/download/v' + version)):
            folder.mkdir(parents=True, exist_ok=True)
            (folder / 'ccfleet').write_text(text, encoding='utf-8')
            (folder / 'release.json').write_text(json.dumps(
                {'version': version, 'sha256': digest or hashlib.sha256(text.encode('utf-8')).hexdigest()}))

    def git(self, *args, cwd):
        return subprocess.run(('git',) + args, cwd=str(cwd), env=self.env, check=True, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT).stdout

    def install(self, *flags, status=0):
        done = subprocess.run(['sh', str(ROOT / 'install.sh')] + list(flags), env=self.env, text=True, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True, timeout=60)
        self.assertEqual(done.returncode, status, done.stdout)
        return done.stdout

    def join(self, *flags):
        return self.install('--yes', '--repo', 'tester/fleet', '--device', 'server', '--sync', 'manual', *flags)

    def run_ccfleet(self, *args):
        return subprocess.run([str(self.home / '.local/bin/ccfleet')] + list(args), env=self.env, text=True, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True, timeout=60)

    def kept(self):
        return sorted(p.name for p in (self.data / 'devices').iterdir() if p.is_dir())

    def published(self):
        return self.git('ls-tree', '-r', '--name-only', 'main', cwd=self.hub).split()

    def test_lite_reports_in_keeps_only_itself_and_can_become_full(self):
        output = self.join('--lite')
        self.assertIn('This device only reports in', output)
        self.assertEqual(self.kept(), ['server', 'server.guest'])
        published = self.published()
        self.assertIn('devices/server/claude/projects/p/new.jsonl', published)
        for device in ('server', 'server.guest', 'server2', 'laptop'):
            self.assertIn('devices/%s/claude/projects/p/old.jsonl' % device, published)
        self.assertEqual(json.loads((self.data / 'devices/server/meta.json').read_text())['edition'], 'lite')

        again = self.run_ccfleet('sync')
        self.assertEqual(again.returncode, 0, again.stdout)
        self.assertEqual(self.kept(), ['server', 'server.guest'])
        # Another device publishes while this one has something new of its own.
        other = self.root / 'other'
        self.git('clone', '-q', str(self.hub), str(other), cwd=self.root)
        (other / 'devices/laptop/claude/projects/p/more.jsonl').write_text('{}\n')
        self.git('add', '-A', cwd=other)
        self.git('commit', '-qm', 'laptop', cwd=other)
        self.git('push', '-q', cwd=other)
        (self.home / '.claude/projects/p/two.jsonl').write_text(json.dumps(dict(RECORD, requestId='r2')) + '\n')
        met = self.run_ccfleet('sync')
        self.assertEqual(met.returncode, 0, met.stdout)
        self.assertEqual(self.kept(), ['server', 'server.guest'])
        published = self.published()
        self.assertTrue({'devices/laptop/claude/projects/p/more.jsonl', 'devices/laptop/claude/projects/p/old.jsonl',
                         'devices/server/claude/projects/p/two.jsonl'} <= set(published))
        for command in (['daily'], ['graph'], ['tui'], ['claude', 'daily'], ['doctor']):
            refused = self.run_ccfleet(*command)
            self.assertNotEqual(refused.returncode, 0, command)
            self.assertIn('lite edition', refused.stdout)
        home = self.run_ccfleet()
        self.assertEqual(home.returncode, 0, home.stdout)
        self.assertIn('(lite)', home.stdout)

        # A device set up by an older version lost its partial-clone setting.
        self.git('config', '--unset', 'remote.origin.promisor', cwd=self.data)
        self.git('config', '--unset', 'remote.origin.partialclonefilter', cwd=self.data)
        full = self.run_ccfleet('edition', 'full')
        self.assertEqual(full.returncode, 0, full.stdout)
        self.assertEqual(self.kept(), ['laptop', 'server', 'server.guest', 'server2'])
        back = self.run_ccfleet('edition', 'lite')
        self.assertEqual(back.returncode, 0, back.stdout)
        self.assertEqual(self.kept(), ['server', 'server.guest'])
        self.assertEqual(self.published(), published)

    def test_full_keeps_every_device_and_leaves_a_chosen_layout_alone(self):
        self.assertIn('open the dashboard', self.join('--full'))
        self.assertEqual(self.kept(), ['laptop', 'server', 'server.guest', 'server2'])
        self.git('sparse-checkout', 'set', '--no-cone', '/*', '!/devices/laptop/', cwd=self.data)
        self.assertEqual(self.run_ccfleet('sync').returncode, 0)
        self.assertEqual(self.kept(), ['server', 'server.guest', 'server2'])

    def test_reinstalling_with_a_flag_switches_an_existing_device(self):
        self.join('--full')
        self.assertIn('already set up', self.install('--lite'))
        self.assertEqual(self.kept(), ['server', 'server.guest'])

    def test_installing_without_a_terminal_or_answers_only_installs(self):
        self.assertIn('Next:', self.install())
        self.assertFalse((self.home / '.config/ccfleet').exists())
        status = json.loads(self.run_ccfleet('status', '--json').stdout)
        self.assertEqual((status['configured'], status['devices']), (False, []))

    def test_a_download_that_fails_its_checksum_changes_nothing(self):
        self.join('--full')
        tool = self.home / '.local/bin/ccfleet'
        before = tool.read_bytes()
        self.publish(before.decode() + '# tampered\n', digest='0' * 64)
        self.assertIn('checksum', self.install(status=1))
        self.assertEqual(tool.read_bytes(), before)
        self.assertEqual([p.name for p in tool.parent.iterdir()], ['ccfleet'])

    def test_setup_refuses_a_public_repo_and_unknown_options(self):
        (self.bin / 'gh').write_text('#!/bin/sh\ncase "$*" in *user*login*) echo tester ;; "repo view"*) echo PUBLIC ;; esac\n')
        self.assertIn('is public', self.run_after_install('--yes', '--repo', 'tester/fleet'))
        self.assertIn('Unknown setup option', self.run_after_install('--nonsense'))
        self.assertFalse(self.data.exists())

    def run_after_install(self, *flags):
        self.install('--no-setup')
        done = self.run_ccfleet('setup', *flags)
        self.assertNotEqual(done.returncode, 0)
        return done.stdout

    def test_one_computer_without_github(self):
        (self.bin / 'gh').unlink()
        self.assertIn('connect GitHub', self.install('--yes', '--local', '--full', '--sync', 'manual', '--device', 'solo'))
        self.assertTrue((self.data / 'devices/solo/claude/projects/p/new.jsonl').is_file())
        self.assertEqual(self.git('remote', cwd=self.data).strip(), '')
        self.assertNotIn('ccfleet', [p.name for p in self.data.iterdir()])

    def test_a_device_moves_to_public_releases_and_refuses_bad_ones(self):
        self.join('--full')
        tool = self.home / '.local/bin/ccfleet'
        text = tool.read_text(encoding='utf-8')
        newer = re.sub(r'^__version__ = "[^"]+"', '__version__ = "99.0.0"', text, count=1, flags=re.M)
        self.publish(newer)
        self.assertNotIn('99.0.0', self.run_ccfleet('sync').stdout, 'looks once a day')
        stamp = self.home / '.local/state/ccfleet/tool-update.json'
        for text_, digest, reason in ((newer, '0' * 64, 'failed its checksum'), (newer[:newer.index('\ndef cmd_sync(')], None, 'truncated')):
            self.publish(text_, digest)
            stamp.unlink()
            done = self.run_ccfleet('sync')
            self.assertEqual(done.returncode, 0, 'a bad release must not stop the sync: ' + done.stdout)
            self.assertIn(reason, done.stdout)
            self.assertEqual(tool.read_text(encoding='utf-8'), text)
        self.publish(newer)
        stamp.unlink()
        self.assertIn('updated ccfleet', self.run_ccfleet('sync').stdout)
        self.assertEqual(tool.read_text(encoding='utf-8'), newer)
        self.assertTrue(os.access(str(tool), os.X_OK))
        self.assertIn('99.0.0', self.run_ccfleet('version').stdout)

    def test_uninstall_keeps_what_is_not_shared(self):
        self.join('--full')
        tool = self.home / '.local/bin/ccfleet'
        self.git('commit', '-q', '--allow-empty', '-m', 'waiting', cwd=self.data)
        refused = self.run_ccfleet('uninstall', '--purge', '--yes')
        self.assertIn('not in the GitHub repo yet', refused.stdout)
        self.assertTrue(tool.exists())
        gone = self.run_ccfleet('uninstall', '--yes')
        self.assertEqual(gone.returncode, 0, gone.stdout)
        self.assertFalse(tool.exists() or (self.home / '.config/ccfleet').exists() or (self.home / '.local/state/ccfleet').exists())
        self.assertTrue((self.data / 'devices/server').is_dir())
        self.assertTrue((self.home / '.claude/projects/p/new.jsonl').is_file())

    def files(self, folder):
        return sorted(str(p.relative_to(folder)) for p in Path(folder).rglob('*') if '.git' not in p.parts)

    def logged_out(self):
        """gh is there but knows nobody, and git may not read the repo."""
        gh, gitconfig = self.bin / 'gh', self.home / '.gitconfig'
        kept = gh.read_text(), gitconfig.read_text()
        gh.write_text('#!/bin/sh\nexit 1\n')
        gitconfig.write_text(kept[1].replace(self.hub.as_uri(), 'file:///nowhere'))
        return lambda: (gh.write_text(kept[0]), gitconfig.write_text(kept[1]))

    def test_joining_before_logging_in_changes_nothing_and_works_afterwards(self):
        login = self.logged_out()
        self.assertIn('gh auth login', self.install('--yes', '--repo', 'tester/fleet', '--device', 'server', '--sync', 'manual', status=1))
        self.assertFalse((self.home / '.config/ccfleet').exists() or self.data.exists())
        login()
        self.join('--full')
        self.assertIn('devices/server/claude/projects/p/new.jsonl', self.published())
        self.assertEqual(self.run_ccfleet('sync').returncode, 0)

    def test_a_computer_used_alone_first_can_join_later(self):
        self.install('--yes', '--local', '--full', '--sync', 'manual', '--device', 'server')
        self.assertIn('shares its usage', self.join_later('--full') and self.run_ccfleet('setup', '--yes', '--local').stdout)
        published = self.published()
        for name in ('devices/server/claude/projects/p/new.jsonl', 'devices/server/claude/projects/p/old.jsonl',
                     'devices/laptop/claude/projects/p/old.jsonl', 'fleet.json'):
            self.assertIn(name, published)
        self.assertEqual(self.git('merge-base', '--is-ancestor', 'HEAD', 'origin/main', cwd=self.data), '')
        self.assertEqual(self.kept(), ['laptop', 'server', 'server.guest', 'server2'])
        self.assertEqual(self.run_ccfleet('sync').returncode, 0)

    def join_later(self, *flags):
        done = self.run_ccfleet('setup', '--yes', '--repo', 'https://github.com/tester/fleet.git', '--sync', 'manual', *flags)
        self.assertEqual(done.returncode, 0, done.stdout)
        return done.stdout

    def test_records_of_an_earlier_install_are_merged_when_joining(self):
        live = self.home / '.claude/projects/p/old.jsonl'
        live.write_text(json.dumps(dict(RECORD, requestId='later', message=dict(RECORD['message'], id='m2'))) + '\n')
        self.install('--yes', '--local', '--full', '--sync', 'manual', '--device', 'server')
        self.join_later()
        text = self.git('show', 'main:devices/server/claude/projects/p/old.jsonl', cwd=self.hub)
        self.assertEqual(sorted(json.loads(l)['requestId'] for l in text.splitlines()), ['later', 'server'])
        self.assertEqual((self.data / 'devices/server/claude/projects/p/old.jsonl').read_text(), text)

    def test_a_repo_with_other_work_is_refused_and_untouched(self):
        other = self.root / 'other'
        self.git('clone', '-q', str(self.hub), str(other), cwd=self.root)
        self.git('rm', '-q', 'fleet.json', cwd=other)
        self.git('commit', '-qm', 'my project', cwd=other)
        self.git('push', '-q', cwd=other)
        head = self.git('rev-parse', 'main', cwd=self.hub)
        self.assertIn('holds something else', self.install('--yes', '--repo', 'tester/fleet', '--full', status=1))
        self.assertFalse(self.data.exists() or (self.home / '.config/ccfleet').exists())
        self.install('--yes', '--local', '--full', '--sync', 'manual', '--device', 'server')
        refused = self.run_ccfleet('setup', '--yes', '--repo', 'tester/fleet')
        self.assertIn('Nothing was changed', refused.stdout)
        self.assertEqual(self.git('remote', cwd=self.data).strip(), '')
        self.assertEqual(self.git('rev-parse', 'main', cwd=self.hub), head)

    def test_a_second_machine_with_the_same_name_gets_its_own(self):
        output = self.install('--yes', '--repo', 'tester/fleet', '--device', 'server2', '--sync', 'manual', '--full')
        self.assertNotIn('already reports', output, 'the same host name before 1.11 means the same machine')
        other = self.root / 'other'
        self.git('clone', '-q', str(self.hub), str(other), cwd=self.root)
        (other / 'devices/laptop/meta.json').write_text(json.dumps({'machineId': 'someone-else'}))
        self.git('commit', '-qam', 'laptop', cwd=other)
        self.git('push', '-q', cwd=other)
        self.assertEqual(self.run_ccfleet('uninstall', '--purge', '--yes').returncode, 0)
        self.assertIn('called laptop-2', self.install('--yes', '--repo', 'tester/fleet', '--device', 'laptop', '--sync', 'manual', '--full'))
        self.assertIn('devices/laptop-2/claude/projects/p/new.jsonl', self.published())

    def test_init_joins_a_fleet_that_already_has_data(self):
        self.install('--no-setup')
        done = self.run_ccfleet('init', '--remote', 'https://github.com/tester/fleet.git', '--device', 'desktop')
        self.assertEqual(done.returncode, 0, done.stdout)
        done = self.run_ccfleet('sync')
        self.assertEqual(done.returncode, 0, done.stdout)
        published = self.published()
        self.assertIn('devices/desktop/claude/projects/p/new.jsonl', published)
        self.assertIn('devices/laptop/claude/projects/p/old.jsonl', published)

    def test_project_names_can_be_hidden_from_the_first_sync_on(self):
        self.join('--full', '--hash-projects')
        names = [n for n in self.published() if n.startswith('devices/server/claude') and n.endswith('new.jsonl')]
        self.assertRegex(names[0], r'projects/p-[0-9a-f]{12}/new')
        self.assertNotIn(self.git('log', '-1', '--format=%an %ae %cn', 'main', cwd=self.hub), ('t t@localhost t\n',))
        self.assertEqual(self.git('log', '-1', '--format=%an %ae', 'main', cwd=self.hub).strip(), 'ccfleet ccfleet@localhost')
        self.assertNotIn('hostname', self.git('show', 'main:devices/server/meta.json', cwd=self.hub))

    def test_any_device_can_retire_another_and_its_usage_stays(self):
        self.join('--lite')                         # sees only its own folder, and may still do it
        before = [n for n in self.published() if not n.endswith('removed.json')]
        self.assertIn('usage stays', self.run_ccfleet('devices', 'remove', 'laptop', 'server2').stdout)
        self.assertEqual([n for n in self.published() if not n.endswith('removed.json')], before, 'nothing else changes')
        self.assertIn('devices/server/removed.json', self.published())
        for wrong, message in ((['nobody'], 'no device called'), (['server'], 'is this machine'), ([], 'Which device')):
            refused = self.run_ccfleet('devices', 'remove', *wrong)
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn(message, refused.stdout)
        # Another machine sees the shorter list, and everything when asked.
        self.run_ccfleet('edition', 'full')
        listed = self.run_ccfleet('devices').stdout
        self.assertNotIn('laptop', listed)
        self.assertIn('2 removed devices not shown', listed)
        self.assertIn('laptop (removed)', self.run_ccfleet('devices', '--all').stdout)
        flags = {d['deviceId']: d['removed'] for d in json.loads(self.run_ccfleet('devices', '--json').stdout)}
        self.assertEqual(flags, {'laptop': True, 'server2': True, 'server': False, 'server.guest': False})
        self.assertIn('restored laptop', self.run_ccfleet('devices', 'restore', 'laptop').stdout)
        self.assertIn('laptop', self.run_ccfleet('devices').stdout)

    def test_lite_knows_what_the_other_machines_decided(self):
        """It has none of their files on disk, so it has to look in the repo."""
        self.join('--lite')
        seed = self.root / 'seed'
        self.git('pull', '-q', str(self.hub), 'main', cwd=seed)
        (seed / 'devices/server2/meta.json').write_text(json.dumps({'deviceId': 'server2', 'deviceName': 'Old Box', 'schemaVersion': 3, 'lastSync': 'a'}))
        (seed / 'devices/laptop/removed.json').write_text(json.dumps(
            {'server2': {'number': 7, 'removed': True, 'at': '2099-01-01T00:00:00Z', 'lastSync': 'a'}}))
        for args in (('add', '-A'), ('commit', '-qm', 'laptop retires server2'), ('push', '-q', str(self.hub), 'HEAD:main')):
            self.git(*args, cwd=seed)
        done = self.run_ccfleet('devices', 'restore', 'Old Box')        # known by its shown name, never pulled before
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn('restored Old Box (devices/server2)', done.stdout)
        self.assertEqual(self.kept(), ['server', 'server.guest'], 'still only its own on disk')
        self.assertEqual(json.loads(self.git('show', 'main:devices/server/removed.json', cwd=self.hub))['server2']['number'], 8)
        self.assertIn('laptop, server, server.guest', self.run_ccfleet('devices', 'remove', 'nobody').stdout)

    def test_nothing_is_claimed_that_could_not_be_checked(self):
        self.join('--full')
        away = self.root / 'away.git'
        self.hub.rename(away)                       # offline
        done = self.run_ccfleet('devices', 'restore', 'laptop')
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('on the list here already, and the other machines could not be asked', done.stdout)
        done = self.run_ccfleet('devices', 'remove', 'laptop')
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn('Other machines will see it after the next sync', done.stdout)
        away.rename(self.hub)
        self.assertIn('restored laptop', self.run_ccfleet('devices', 'restore', 'laptop').stdout)
        self.assertEqual(json.loads(self.git('show', 'main:devices/server/removed.json', cwd=self.hub))['laptop']['number'], 2)
        self.assertEqual(self.run_ccfleet('devices', 'restore', 'laptop').returncode, 0, 'checked, and so already')

    def test_running_setup_again_keeps_the_schedule(self):
        self.join('--full')
        self.assertIn('by hand', self.run_ccfleet('setup', '--yes').stdout)
        self.assertEqual(json.loads((self.home / '.config/ccfleet/config.json').read_text())['syncMinutes'], 0)

    def test_only_older_installs_take_updates_from_the_data_repo(self):
        planted = re.sub(r'^__version__ = "[^"]+"', '__version__ = "99.0.0"', (ROOT / 'ccfleet').read_text(encoding='utf-8'), count=1, flags=re.M)
        self.join('--full')
        other = self.root / 'other'
        self.git('clone', '-q', str(self.hub), str(other), cwd=self.root)
        (other / 'ccfleet').write_text(planted, encoding='utf-8')
        self.git('commit', '-qam', 'release', cwd=other)
        self.git('push', '-q', cwd=other)
        tool, config = self.home / '.local/bin/ccfleet', self.home / '.config/ccfleet/config.json'
        self.run_ccfleet('sync')
        self.assertNotIn('99.0.0', tool.read_text(encoding='utf-8'))
        settings = json.loads(config.read_text())
        del settings['fleetUpdates']
        config.write_text(json.dumps(settings))
        self.assertIn('updated ccfleet', self.run_ccfleet('sync').stdout)
        self.assertEqual(tool.read_text(encoding='utf-8'), planted)

    def test_a_checkout_or_worktree_is_never_updated_or_deleted(self):
        for git_is_a_folder in (True, False):
            folder = self.root / ('checkout%d' % git_is_a_folder)
            folder.mkdir()
            copy = folder / 'ccfleet'
            copy.write_bytes((ROOT / 'ccfleet').read_bytes())
            (folder / '.git').mkdir() if git_is_a_folder else (folder / '.git').write_text('gitdir: elsewhere')
            with patch.object(app, '__file__', str(copy)):
                self.assertIsNone(app.installed_copy())


class CommandTests(unittest.TestCase):
    """No command here may act: whatever would is replaced."""
    ACTIONS = ('cmd_release', 'cmd_sync', 'cmd_capture', 'cmd_init', 'cmd_setup', 'cmd_uninstall', 'cmd_update',
               'cmd_autosync', 'cmd_compact', 'cmd_edition', 'cmd_report')

    def run_main(self, *argv):
        output = io.StringIO()
        with contextlib.ExitStack() as stack:
            for name in self.ACTIONS:
                stack.enter_context(patch.object(app, name, side_effect=AssertionError(name + ' ran')))
            stack.enter_context(patch.object(app.sys, 'argv', ['ccfleet'] + list(argv)))
            stack.enter_context(patch.object(app, 'load_config', return_value={'edition': 'full'}))
            stack.enter_context(contextlib.redirect_stdout(output))
            app.main()
        return output.getvalue()

    def test_asking_for_help_never_runs_the_command(self):
        for command in ('release', 'sync', 'capture', 'init', 'setup', 'uninstall', 'update', 'autosync', 'compact', 'edition'):
            for flag in ('--help', '-h'):
                self.assertIn('ccfleet', self.run_main(command, flag), command)
        self.assertIn('--no-push', self.run_main('sync', '--help'))

    def test_unknown_options_and_typing_errors_stop_before_anything_happens(self):
        for argv, message in ((('release', '--dry-run'), 'does not know --dry-run'), (('sync', '--froce'), 'does not know'),
                              (('dayly',), 'Did you mean `ccfleet daily`'), (('unistall',), 'Did you mean `ccfleet uninstall`')):
            with self.assertRaisesRegex(ValueError, message):
                self.run_main(*argv)
        self.assertEqual(app.nearest_command('opencode'), '', 'ccusage may know agents that ccfleet does not')

    def test_repos_are_understood_as_people_write_them(self):
        for text in ('you/data', 'https://github.com/you/data', 'https://github.com/you/data.git', 'git@github.com:you/data.git', 'github.com/you/data/'):
            self.assertEqual(app.clean_slug(text), 'you/data')
        self.assertEqual(app.clean_slug('data', 'you'), 'you/data')
        for text in ('--upload-pack=x/y', 'a/b/c', 'you/da ta', '../x', 'https://example.com/you/data'):
            with self.assertRaises(ValueError):
                app.clean_slug(text)
        self.assertEqual([app.sanitize_device_id(n) for n in ('..', '.', '-', 'My Mac')], ['device', 'device', 'device', 'My-Mac'])


@unittest.skipIf(os.name == 'nt', 'needs a POSIX terminal')
class CursorTests(unittest.TestCase):
    def terminal(self, *argv, keys=b'', stop=None):
        """Run ccfleet in a terminal with an empty home; returns all it wrote.

        This side keeps the terminal open too: macOS drops what is unread when
        the last program closes it.
        """
        import pty
        import select
        import signal
        master, slave = pty.openpty()
        with tempfile.TemporaryDirectory() as home:
            process = subprocess.Popen([sys.executable, str(ROOT / 'ccfleet')] + list(argv), stdin=slave, stdout=slave, stderr=slave, env={
                'HOME': home, 'PATH': '/usr/bin:/bin', 'TERM': 'xterm-256color', 'LANG': 'en_US.UTF-8'})
            output, sent, until = b'', False, time.monotonic() + 40
            try:
                while time.monotonic() < until:
                    if select.select([master], [], [], .1)[0]:
                        chunk = os.read(master, 65536)
                        output += chunk
                        if b'\033[c' in chunk:          # what terminals answer at once
                            os.write(master, b'\033[?62c')
                    elif process.poll() is not None:
                        return output
                    elif output and not sent and (argv != ('demo',) or b'Daily' in output):
                        sent = True
                        os.write(master, keys) if keys else process.send_signal(getattr(signal, stop))
                self.fail('ccfleet did not end: %r' % output[-600:])
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait()
                os.close(master)
                os.close(slave)

    def shown_last(self, output):
        return output.rfind(b'\033[?25h') >= output.rfind(b'\033[?25l')

    def test_the_cursor_is_back_after_questions_and_after_the_dashboard(self):
        asked = self.terminal('uninstall', keys=b'no\r')
        self.assertIn(b'nothing was removed', asked)
        self.assertTrue(self.shown_last(asked))
        for ending in ({'keys': b'q'}, {'keys': b'\x03'}, {'stop': 'SIGTERM'}):
            seen = self.terminal('demo', **ending)
            self.assertIn(b'\033[?1049h', seen)
            self.assertTrue(self.shown_last(seen) and seen.rfind(b'\033[?1049l') > seen.rfind(b'\033[?1049h'), ending)
            self.assertGreater(seen.rfind(b'\033[?1000l'), seen.rfind(b'\033[?1000h'), ending)


class RetiredDeviceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        for name in ('one', 'two', 'old'):
            self.write(name, 'meta.json', {'lastSync': '2026-06-01T00:00:00Z', 'deviceName': name})

    def write(self, device, name, value):
        path = self.data / 'devices' / device / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value))

    def note(self, writer, number, removed, synced='2026-06-01T00:00:00Z', at='2026-07-01T00:00:00Z'):
        self.write(writer, 'removed.json', {'old': {'number': number, 'at': at, 'removed': removed, 'lastSync': synced}})

    def removed(self):
        return app.removed_devices(str(self.data))

    def mark(self, writer, removed, now):
        """What `devices remove` or `restore` writes on a machine whose clock says `now`."""
        with patch.object(app, 'sync_lock_path', return_value=str(self.data / 'lock')), patch.object(app, 'commit_devices') as commit, \
                patch.object(app, 'read_health', return_value={}), patch.object(app, 'write_health'), \
                patch.object(app, 'has_remote', return_value=False), patch.object(app, 'now_iso', return_value=now):
            app.mark_devices({'deviceId': writer}, str(self.data), ['old'], removed)
        return commit.called

    def test_the_last_decision_counts_whatever_the_clocks_say(self):
        self.assertTrue(self.mark('one', True, '2099-01-01T00:00:00Z'))
        self.assertEqual(self.removed(), {'old'})
        self.assertTrue(self.mark('two', False, '2001-01-01T00:00:00Z'))
        self.assertEqual(self.removed(), set())
        self.assertTrue(self.mark('one', True, '2000-01-01T00:00:00Z'))
        self.assertEqual(self.removed(), {'old'})
        self.assertFalse(self.mark('two', True, '2026-01-01T00:00:00Z'), 'it is removed already, so nothing is written')

    def test_a_device_that_syncs_again_is_back_whatever_the_clocks_say(self):
        for remover, device in (('2026-07-01T00:00:00Z', '2026-07-01T00:00:01Z'), ('2099-01-01T00:00:00Z', '2026-07-01T00:00:00Z'),
                                ('2026-07-01T00:00:00Z', '2026-05-01T00:00:00Z')):
            with self.subTest(remover=remover, device=device):
                self.write('one', 'removed.json', {})
                self.write('old', 'meta.json', {'lastSync': '2026-06-01T00:00:00Z'})
                self.assertTrue(self.mark('one', True, remover))
                self.assertEqual(self.removed(), {'old'})
                self.write('old', 'meta.json', {'lastSync': device})
                self.assertEqual(self.removed(), set())

    def test_two_decisions_at_once_give_every_machine_the_same_answer(self):
        self.note('one', 1, True, at='2026-07-01T00:00:00Z')
        self.note('two', 1, False, at='2026-07-01T00:00:05Z')
        self.assertEqual(self.removed(), set())
        self.note('two', 1, False, at='2026-07-01T00:00:00Z')
        self.assertEqual(self.removed(), {'old'})

    def test_damaged_notes_hide_nothing_and_block_nothing(self):
        good = {'number': 3, 'at': 'yesterday', 'removed': True, 'lastSync': '2026-06-01T00:00:00Z'}
        for strange in ([], 'x', {'old': True}, {'old': dict(good, number='9')}, {'old': dict(good, number=True)},
                        {'old': dict(good, removed='yes')}, {'old': dict(good, lastSync=None)}):
            self.write('one', 'removed.json', strange)
            self.assertEqual(self.removed(), set(), strange)
        for text in ('{"old": ', '[' * 200000):
            (self.data / 'devices/one/removed.json').write_text(text)
            self.assertEqual(self.removed(), set())
        self.write('one', 'removed.json', {'old': good})
        self.assertEqual(self.removed(), {'old'})
        self.mark('two', False, '2026-07-01T00:00:00Z')
        self.assertEqual(self.removed(), set())

    def test_a_name_that_fits_two_devices_is_never_guessed(self):
        self.write('two', 'meta.json', {'lastSync': '2026-06-01T00:00:00Z', 'deviceName': 'old'})
        self.write('old', 'meta.json', {'lastSync': '2026-06-01T00:00:00Z', 'deviceName': 'attic'})
        config = {'deviceId': 'one', 'deviceName': 'desk'}
        with patch.object(app, 'mark_devices', return_value='') as mark, patch.object(app, 'info') as info, \
                patch.object(app, 'has_remote', return_value=False):
            with self.assertRaisesRegex(ValueError, r'devices/old \(shown as attic\), devices/two \(shown as old\)'):
                app.change_device_list(config, str(self.data), ['old'], True)
            mark.assert_not_called()
            app.change_device_list(config, str(self.data), ['devices/two', 'attic', 'attic'], True)
            self.assertEqual(mark.call_args[0][2], ['two', 'old'])
            self.assertIn('old (devices/two), attic (devices/old)', info.call_args[0][0])
            with self.assertRaisesRegex(ValueError, 'desk .devices/one. is this machine'):
                app.change_device_list(config, str(self.data), ['desk'], True)

    def test_a_machine_never_calls_itself_removed(self):
        self.note('one', 1, True)
        self.assertEqual([d['removed'] for d in app.device_list({'deviceId': 'old'}, str(self.data))], [False] * 3)
        self.assertEqual([d['deviceId'] for d in app.device_list({'deviceId': 'one'}, str(self.data)) if d['removed']], ['old'])

    def test_the_mark_appears_after_twenty_quiet_days_and_never_for_retired_ones(self):
        synced = datetime(2026, 6, 1, tzinfo=timezone.utc)
        self.assertEqual(app.stale_devices(str(self.data), synced + timedelta(days=19, hours=23)), [])
        self.assertEqual(app.stale_devices(str(self.data), synced + timedelta(days=20)), ['old', 'one', 'two'])
        self.note('one', 1, True)
        self.assertEqual(app.stale_devices(str(self.data), synced + timedelta(days=20)), ['one', 'two'])


class PurgeTests(unittest.TestCase):
    def test_only_a_shared_ccfleet_folder_may_be_deleted(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(app, 'HOME', os.path.join(folder, 'home')):
            home, data = Path(folder, 'home'), Path(folder, 'home/data')
            data.mkdir(parents=True)
            def problem(path):
                return app.purge_problem({'dataDir': str(path)})
            for path in (home, folder, '/', 'data', '.'):
                self.assertIn('folder of its own', problem(path), path)
            self.assertIn('does not look like', problem(data))
            (data / 'fleet.json').write_text('{"tool": "ccfleet"}')
            self.assertIn('does not look like', problem(data))
            run = lambda *args, cwd=data: subprocess.run(('git', '-c', 'user.name=t', '-c', 'user.email=t@t') + args, cwd=str(cwd), check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            run('init', '-q', '-b', 'main')
            self.assertIn('only copy', problem(data))
            hub = Path(folder, 'hub')
            hub.mkdir()
            run('init', '-q', '--bare', '-b', 'main', cwd=hub)
            run('remote', 'add', 'origin', str(hub))
            self.assertIn('sync` first', problem(data))
            run('add', '-A')
            run('commit', '-qm', 'x')
            self.assertIn('sync` first', problem(data))
            run('push', '-q', '-u', 'origin', 'main')
            self.assertEqual(problem(data), '')
            (data / 'captured.jsonl').write_text('{}')
            self.assertIn('sync` first', problem(data))


class SchedulerTests(unittest.TestCase):
    def test_linux_without_a_user_session_falls_back_to_cron(self):
        with patch.object(app.sys, 'platform', 'linux'), patch.object(app.shutil, 'which', return_value='/bin/x'), \
                patch.object(app, 'enable_systemd', side_effect=RuntimeError('no bus')), patch.object(app, 'remove_timer') as removed, \
                patch.object(app, 'enable_cron') as cron:
            note = app.enable_autosync(60, '00:00', 5)
        self.assertIn('cron, ', note)
        self.assertEqual(removed.call_count, 2, 'no unit files stay behind to look like a schedule')
        cron.assert_called_once_with(60, '00:00', 5)

    def test_only_this_installation_leaves_the_crontab(self):
        mine = '0 * * * * %s sync >/dev/null 2>&1 # ccfleet-sync' % os.path.join(app.HOME, '.local/bin/ccfleet')
        other = '0 * * * * /home/else/.local/bin/ccfleet sync >/dev/null 2>&1 # ccfleet-sync'
        with patch.object(app.os.path, 'exists', return_value=True):
            self.assertEqual([app.own_cron_line(l) for l in (mine, other, '0 1 * * * backup')], [True, False, False])
        self.assertTrue(app.own_cron_line(other), 'nothing is left there to run')


if __name__ == '__main__':
    unittest.main()
