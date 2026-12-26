"""Additive member enrollment against a synthetic broker; no production paths.

With NTFY_BINARY pointing at the pinned ntfy release the same cases also run
against the real broker, including its own account handling on restart.
"""
import base64
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import tempfile
import time
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

DEPLOY = Path(__file__).resolve().parents[1] / 'deploy'
spec = importlib.util.spec_from_file_location('ntfy_member', DEPLOY / 'familiengewebe-ntfy-mitglied.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
b = m.base

FIRST = {'topic': 'fg-' + 'a' * 48, 'username': 'family-send-1', 'token': 'tk_' + 'b' * 29}
HASH = '$2a$04$' + 'x' * 53
PASSWORD = 'synthetic only words'


class Broker:
    """The few native answers the helper relies on, derived from the live config."""
    def __init__(self, case):
        self.case, self.cfg, self.restarts, self.fail, self.passwords = case, None, 0, 0, {}

    def restart(self):
        self.restarts += 1
        if self.fail:
            self.fail -= 1
            raise subprocess.CalledProcessError(1, ['systemctl'])
        self.cfg = json.loads(b.CONFIG.read_bytes())

    def listing(self):
        rules = {}
        for row in self.cfg['auth-access']:
            user, topic, mode = row.split(':')
            rules.setdefault(user, []).append((mode, topic))
        out = ''
        for row in self.cfg['auth-users']:
            user = row.split(':')[0]
            out += f'user {user} (role: user, tier: none, server config)\n'
            for mode, topic in rules.get(user, []):
                out += f'- {"write" if mode == "wo" else "read"}-only access to topic {topic} (server config)\n'
        return out + ('user * (role: anonymous, tier: none)\n- no topic-specific permissions\n'
                      '- no access to any (other) topics (server config)\n')

    def hash(self, password):
        value = '$2a$04$' + base64.b64encode(os.urandom(40)).decode().replace('+', '.').replace('=', '')[:53]
        self.passwords[value] = password
        return value

    def user(self, auth):
        if auth and auth.startswith('Bearer '):
            return {row.split(':')[1]: row.split(':')[0] for row in self.cfg['auth-tokens']}.get(auth[7:])
        if auth:
            name, password = base64.b64decode(auth[6:]).decode().split(':', 1)
            hashes = dict(row.split(':')[:2] for row in self.cfg['auth-users'])
            return name if self.passwords.get(hashes.get(name)) == password else None
        return '*'

    def get(self, path, auth=None, *, timeout=10):
        user = self.user(auth)
        if user is None:
            return 401, b''
        if path == '/v1/account':
            return 200, json.dumps({'username': user, 'role': 'anonymous' if user == '*' else 'user'}).encode()
        topic = path.split('/')[1]
        return (200 if f'{user}:{topic}:ro' in self.cfg['auth-access'] else 403), b'{}'

    def verify_recipients(self, recipients):
        for target in recipients.values():
            assert self.user('Bearer ' + target['token']) == target['username']


class RealBroker(Broker):
    def __init__(self, case):
        super().__init__(case)
        self.process = None
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            self.port = probe.getsockname()[1]
        self.config = b.ROOT / 'native.yml'

    def native(self, *args, data=None):
        return subprocess.run([os.environ['NTFY_BINARY'], *args], input=data, text=True, capture_output=True,
                              check=True, timeout=30).stdout

    def restart(self):
        self.stop()
        self.restarts += 1
        if self.fail:
            self.fail -= 1
            raise subprocess.CalledProcessError(1, ['systemctl'])
        self.cfg = json.loads(b.CONFIG.read_bytes())
        self.config.write_text(json.dumps(self.cfg | {
            'listen-http': f'127.0.0.1:{self.port}', 'auth-file': str(b.ROOT / 'user.db'),
            'cache-file': str(b.ROOT / 'cache.db')}))
        self.process = subprocess.Popen([os.environ['NTFY_BINARY'], 'serve', '--config', str(self.config)],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            with contextlib.suppress(OSError):
                if self.request('/v1/health')[0] == 200:
                    return
            time.sleep(0.05)
        raise AssertionError('native broker not ready')

    def stop(self):
        if self.process:
            self.process.terminate()
            self.process.wait(10)
            self.process = None

    def request(self, path, auth=None, data=None):
        request = Request(f'http://127.0.0.1:{self.port}{path}', data=data,
                          headers={'Authorization': auth} if auth else {})
        try:
            with build_opener(ProxyHandler({})).open(request, timeout=5) as response:
                return response.status, response.read()
        except HTTPError as error:
            error.close()
            return error.code, b''

    def listing(self):
        return self.native('user', '--config', str(self.config), 'list')

    def hash(self, password):
        return re.search(r'\$2[aby]\$\d{2}\$\S{53}', self.native('user', 'hash', data=f'{password}\n{password}\n'))[0]

    def get(self, path, auth=None, *, timeout=10):
        return self.request(path, auth)

    def verify_recipients(self, recipients):
        with mock.patch.object(m.sender_contract, 'CHANGE_ORIGIN', f'http://127.0.0.1:{self.port}'):
            self.case.real_verify(recipients)


class MemberTests(unittest.TestCase):
    broker_type = Broker

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.gid = os.getgid()
        self.real_verify = m.sender_contract.verify_recipients
        self.broker = None
        self.members = [['1', 'First'], ['2', 'Second\x1b[2J']]
        self.answers, self.out, self.fail_get = [], io.StringIO(), None
        for patch in (
                mock.patch.multiple(b, ROOT=root, CONFIG=root / 'server.yml', MAP=root / 'recipients.json',
                                    ROOT_UID=os.geteuid(), ROOT_GID=os.getegid(), LOCK=str(root / 'deploy.lock'),
                                    run=self.run_native, get=self.get, wait_broker_ready=mock.DEFAULT,
                                    require_terminal=mock.DEFAULT, hidden_password=lambda _: PASSWORD),
                mock.patch.object(m, 'preflight', lambda: self.gid),
                mock.patch.object(m.os, 'geteuid', lambda: 0),
                mock.patch.object(m.sender_contract, 'verify_recipients', lambda rows: self.broker.verify_recipients(rows)),
                mock.patch('builtins.input', lambda _: self.answers.pop(0))):
            patch.start()
            self.addCleanup(patch.stop)
        self.broker = self.broker_type(self)
        self.addCleanup(getattr(self.broker, 'stop', lambda: None))
        (root / 'briefing-member').write_text('1\n')
        (root / 'briefing-member').chmod(0o600)
        self.cfg = {'base-url': 'https://home.synthetic.ts.net:8452', **m.STATIC, 'cache-duration': '24h',
                    'auth-users': [f'family-send-1:{self.broker.hash("sender")}:user',
                                   f'family-recv-1:{self.broker.hash("first reader")}:user'],
                    'auth-access': [f'family-send-1:{FIRST["topic"]}:wo', f'family-recv-1:{FIRST["topic"]}:ro'],
                    'auth-tokens': [f'family-send-1:{FIRST["token"]}:Familiengewebe']}
        self.store({'1': FIRST})
        self.broker.restart()
        self.broker.restarts = 0

    def store(self, recipients):
        b.CONFIG.write_bytes(b.encode(self.cfg))
        b.CONFIG.chmod(0o640)
        b.MAP.write_bytes(b.encode(recipients))
        b.MAP.chmod(0o600)
        self.before = b.CONFIG.read_bytes(), b.MAP.read_bytes()

    def run_native(self, args, *, data=None, check=True):
        if args == ['ntfy', 'user', 'list']:
            out = self.broker.listing()
        elif args == ['ntfy', 'user', 'hash']:
            out = self.broker.hash(data.split('\n')[0]) + '\n'
        elif args == ['ntfy', 'token', 'generate']:
            out = 'tk_' + os.urandom(20).hex()[:29] + '\n'
        elif args == ['systemctl', 'restart', 'ntfy.service']:
            self.broker.restart()
            out = ''
        elif args[:2] == ['systemctl', 'show']:
            out = f'ActiveState=inactive\nInactiveEnterTimestampMonotonic={int((time.monotonic() - 1) * 1e6)}\n'
        elif args == ['systemctl', 'is-active', b.TIMER]:
            out = 'active'
        elif args[0] == 'docker':
            out = 'noise\nMEMBERS=' + json.dumps(self.members)
        else:
            # In particular: no timer is ever stopped, started, enabled or disabled.
            raise AssertionError(f'unexpected command: {args}')
        return subprocess.CompletedProcess(args, 0, out, '')

    def get(self, path, auth=None, *, timeout=10):
        if self.fail_get and self.fail_get(path, auth):
            return 500, b''
        return self.broker.get(path, auth)

    def call(self, *arguments, answers=()):
        self.answers = list(answers)
        with contextlib.redirect_stdout(self.out):
            m.main(list(arguments))
        return self.out.getvalue()

    def enroll(self, briefing='ja'):
        return self.call(answers=['1', briefing, 'ja'])

    def unchanged(self):
        self.assertEqual((b.CONFIG.read_bytes(), b.MAP.read_bytes()), self.before)
        self.assertEqual({path.name for path in b.ROOT.iterdir() if path.name.startswith('.')}, set())
        m.require_accounts(json.loads(self.before[1]))

    def test_adds_one_member_and_keeps_the_first_byte_for_byte(self):
        output = self.enroll()
        cfg, recipients = json.loads(b.CONFIG.read_bytes()), json.loads(b.MAP.read_bytes())
        self.assertEqual(recipients['1'], FIRST)
        self.assertEqual(list(recipients), ['1', '2'])
        for key in m.AUTH:
            self.assertEqual(cfg[key][:len(self.cfg[key])], self.cfg[key])
        self.assertEqual({k: v for k, v in cfg.items() if k not in m.AUTH},
                         {k: v for k, v in self.cfg.items() if k not in m.AUTH})
        second = recipients['2']
        self.assertTrue(second['briefing'])
        self.assertEqual(len(second['topic']), 32)
        self.assertEqual(self.broker.restarts, 1)
        self.assertIn(second['topic'], output)
        for secret in (PASSWORD, second['token'], FIRST['topic'], FIRST['token'], '\x1b'):
            self.assertNotIn(secret, output)
        self.assertEqual([stat.S_IMODE(p.stat().st_mode) for p in (b.CONFIG, b.MAP)], [0o640, 0o600])
        login = m.basic('family-recv-2', PASSWORD)
        self.assertEqual(self.broker.get('/' + second['topic'] + '/auth', login)[0], 200)
        self.assertEqual(self.broker.get('/' + FIRST['topic'] + '/auth', login)[0], 403)
        first_login = m.basic('family-recv-1', 'first reader')
        self.assertEqual(self.broker.get('/' + FIRST['topic'] + '/auth', first_login)[0], 200)
        self.assertEqual(self.broker.get('/' + second['topic'] + '/auth', first_login)[0], 403)

    def test_repeated_call_changes_nothing(self):
        self.enroll('nein')
        state = b.CONFIG.read_bytes(), b.MAP.read_bytes()
        self.assertNotIn('briefing', json.loads(state[1])['2'])
        self.assertIn('Nichts geändert', self.call())
        self.assertEqual((b.CONFIG.read_bytes(), b.MAP.read_bytes()), state)
        self.assertEqual(self.broker.restarts, 1)

    def test_declined_or_invalid_choice_changes_nothing(self):
        for answers in (['0'], ['2'], ['x'], ['1', 'ja', 'nein'], ['1', 'ja', '']):
            with self.subTest(answers=answers), self.assertRaises(b.EnrollmentError):
                self.call(answers=answers)
        self.unchanged()
        self.assertEqual(self.broker.restarts, 0)

    def test_withdrawal_restores_the_previous_access(self):
        self.enroll()
        token = json.loads(b.MAP.read_bytes())['2']['token']
        self.call('--entfernen', answers=['1', 'ja'])
        self.unchanged()
        self.assertIn(self.broker.get('/v1/account', 'Bearer ' + token)[0], (401, 403))
        self.assertIn('Nichts geändert', self.call('--entfernen'))

    def test_withdrawal_works_when_the_first_recipient_is_inactive(self):
        self.enroll()
        self.members = self.members[1:]
        self.call('--entfernen', answers=['1', 'ja'])
        self.unchanged()

    def test_failed_verification_rolls_back(self):
        self.fail_get = lambda path, auth: path.endswith('/auth')
        with self.assertRaises(b.EnrollmentError):
            self.enroll()
        self.unchanged()
        self.assertEqual(self.broker.restarts, 2)

    def test_failed_restart_keeps_the_journal_until_the_next_call(self):
        self.broker.fail = 2
        with self.assertRaises(subprocess.CalledProcessError):
            self.enroll()
        self.assertTrue(b.present(m.journal_path()))
        with self.assertRaisesRegex(b.EnrollmentError, 'Unterbrochener Vorgang'):
            self.call('--check')
        self.assertIn('zurückgenommen', self.call())
        self.unchanged()

    def test_interruption_after_every_write_is_reversible(self):
        original = m.write
        for target in ('journal', 'CONFIG', 'MAP'):
            path = m.journal_path() if target == 'journal' else getattr(b, target)

            def interrupted(where, data, *rest, path=path):
                original(where, data, *rest)
                if where == path and data is not None:
                    raise InterruptedError
            with self.subTest(target=target):
                # A killed process runs no rollback of its own.
                with mock.patch.object(m, 'write', interrupted), mock.patch.object(m, 'rollback'):
                    with self.assertRaises(InterruptedError):
                        self.enroll()
                leftover = b.CONFIG.with_name('.server.yml.member-stage')
                leftover.write_bytes(b'partial')
                self.call()
                self.unchanged()

    def test_foreign_change_stops_the_rollback_before_any_write(self):
        with mock.patch.object(m, 'require_accounts', side_effect=[None, InterruptedError]), \
                mock.patch.object(m, 'rollback'), self.assertRaises(InterruptedError):
            self.enroll()
        b.CONFIG.write_bytes(b'{"foreign": true}')
        with self.assertRaises(b.EnrollmentError):
            self.call()
        self.assertEqual(b.CONFIG.read_bytes(), b'{"foreign": true}')
        self.assertTrue(b.present(m.journal_path()))

    def test_unexpected_existing_state_is_refused(self):
        for key, value in (('auth-default-access', 'read-write'), ('enable-signup', True), ('web-root', 'app'),
                           ('auth-access', [*self.cfg['auth-access'], '*:open:rw']),
                           ('auth-users', [*self.cfg['auth-users'], f'root:{HASH}:admin']),
                           ('auth-tokens', []), ('base-url', 'https://ntfy.sh')):
            with self.subTest(key=key):
                good = self.cfg
                self.cfg = good | {key: value}
                self.store({'1': FIRST})
                with self.assertRaises(b.EnrollmentError):
                    self.enroll()
                self.assertEqual((b.CONFIG.read_bytes(), b.MAP.read_bytes()), self.before)
                self.cfg = good
        self.assertEqual(self.broker.restarts, 0)

    def test_lock_is_free_while_typing_and_a_change_meanwhile_is_refused(self):
        def typing(_):
            with b.deployment_lock():
                self.cfg = self.cfg | {'cache-duration': '12h'}
                self.store({'1': FIRST})
            return PASSWORD
        with mock.patch.object(b, 'hidden_password', typing), self.assertRaisesRegex(b.EnrollmentError, 'inzwischen geändert'):
            self.enroll()
        self.unchanged()
        with b.deployment_lock(), self.assertRaisesRegex(b.EnrollmentError, 'Sicherung oder ein Rollout'):
            self.call()

    def test_check_is_read_only_and_reveals_nothing_personal(self):
        output = self.call('--check')
        self.assertEqual(output, 'ntfy_member_enrollment_ready=true; enrolled=1; missing=1; mutation=false\n')
        self.unchanged()
        self.assertEqual(self.broker.restarts, 0)


class QuietWindowTests(unittest.TestCase):
    def test_waits_for_a_finished_delivery(self):
        now = [1000.0]
        states = [('active', 990), ('inactive', 960), ('inactive', 1001)]

        def run(args, **_):
            if args[1] == 'is-active':
                return subprocess.CompletedProcess(args, 0, 'active\n', '')
            state, since = states.pop(0)
            return subprocess.CompletedProcess(
                args, 0, f'ActiveState={state}\nInactiveEnterTimestampMonotonic={since * 1000000}\n', '')
        with mock.patch.object(b, 'run', run), mock.patch.object(m.time, 'monotonic', lambda: now[0]), \
                mock.patch.object(m.time, 'sleep', lambda s: now.__setitem__(0, now[0] + s)):
            m.wait_quiet()
        self.assertEqual(states, [])


@unittest.skipUnless(os.environ.get('NTFY_BINARY'), 'NTFY_BINARY not set')
class NativeMemberTests(MemberTests):
    broker_type = RealBroker

    def test_native_delivery_reaches_only_the_addressed_member(self):
        self.enroll()
        recipients = json.loads(b.MAP.read_bytes())
        second = recipients['2']
        message = {'title': 'Familiengewebe: Morgenbriefing', 'body': 'Synthetisch', 'click': 'https://home.invalid/'}
        with mock.patch.object(m.sender_contract, 'CHANGE_ORIGIN', f'http://127.0.0.1:{self.broker.port}'):
            self.assertEqual(m.sender_contract.publish(second['topic'], message, destination=second), 200)
            with self.assertRaises(HTTPError):
                m.sender_contract.publish(FIRST['topic'], message, destination=second | {'topic': FIRST['topic']})
        read = {user: self.broker.request(f'/{row["topic"]}/json?poll=1', m.basic(user, password))
                for user, password, row in (('family-recv-1', 'first reader', FIRST), ('family-recv-2', PASSWORD, second))}
        self.assertEqual(read['family-recv-1'], (200, b''))
        self.assertIn(b'Synthetisch', read['family-recv-2'][1])
        login = m.basic('family-recv-2', PASSWORD)
        self.assertEqual(self.broker.request('/' + second['topic'], login, b'x')[0], 403)
        self.assertEqual(self.broker.request('/' + second['topic'], None, b'x')[0], 403)


if __name__ == '__main__':
    unittest.main()
