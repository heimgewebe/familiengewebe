"""Synthetic, isolated transaction tests; no production paths or ntfy process."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib.util
import json
import multiprocessing
import os
from pathlib import Path
import signal
import stat
import subprocess
import tempfile
import threading
import unittest
from unittest import mock
import warnings

path = Path(__file__).resolve().parents[1] / 'deploy/familiengewebe-ntfy-einschreiben.py'
spec = importlib.util.spec_from_file_location('candidate', path)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class TransactionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.paths = mock.patch.multiple(m, ROOT=root, CONFIG=root/'server.yml', MAP=root/'recipients.json',
                                         ROOT_UID=os.geteuid(), ROOT_GID=os.getegid(), LOCK=str(root/'deploy.lock'))
        self.paths.start()
        self.addCleanup(self.paths.stop)
        self.gid = os.getgid()
        self.before = m.encode({'auth-users': [], 'auth-access': [], 'auth-tokens': [], 'auth-default-access': 'deny-all'})
        self.after = m.encode({'auth-users': ['synthetic:fixture:user'], 'auth-access': ['synthetic:fixture:wo'], 'auth-tokens': ['synthetic:fixture'], 'auth-default-access': 'deny-all'})
        self.map = m.encode({'synthetic': {'fixture': True}})
        m.CONFIG.write_bytes(self.before)
        m.CONFIG.chmod(0o640)
        self.timer = 'inactive'
        self.enabled = 'disabled'
        self.restarts = 0
        self.fail_restarts = 0
        self.run = mock.patch.object(m, 'run', side_effect=self.fake_run)
        self.run.start()
        self.addCleanup(self.run.stop)
        readiness = mock.patch.object(m, 'wait_broker_ready')
        self.ready = readiness.start()
        self.addCleanup(readiness.stop)

    def fake_run(self, args, **kw):
        if args == ['systemctl','is-active',m.TIMER]:
            out = self.timer
        elif args == ['systemctl','is-enabled',m.TIMER]:
            out = self.enabled
        elif args == ['systemctl','is-active','ntfy.service']:
            out = 'active'
        elif args == ['systemctl','restart','ntfy.service']:
            self.restarts += 1
            if self.fail_restarts:
                self.fail_restarts -= 1
                raise subprocess.CalledProcessError(1, args)
            out = ''
        elif args == ['ntfy','user','list']:
            out = ('user * (role: anonymous, tier: none)\n'
                   '- no topic-specific permissions\n'
                   '- no access to any (other) topics (server config)\n')
            if json.loads(m.CONFIG.read_bytes())['auth-users']:
                out = 'user synthetic (role: user, tier: none, server config)\n' + out
        else:
            raise AssertionError('unexpected command in synthetic test')
        return subprocess.CompletedProcess(args, 0, out, '')

    def apply(self, verify=lambda: None):
        m.apply_enrollment(self.before, self.after, self.map, self.gid, verify)

    def restored(self):
        self.assertEqual(m.CONFIG.read_bytes(), self.before)
        self.assertFalse(m.present(m.MAP))
        self.assertFalse(m.present(m.pending_path()))
        self.assertFalse(list(m.ROOT.glob('.*.enrollment-*')))
        self.assertEqual(stat.S_IMODE(m.CONFIG.stat().st_mode), 0o640)

    def test_success_and_modes(self):
        self.apply()
        self.assertEqual(m.CONFIG.read_bytes(), self.after)
        self.assertEqual(m.MAP.read_bytes(), self.map)
        self.assertEqual(stat.S_IMODE(m.MAP.stat().st_mode), 0o600)
        self.assertEqual(m.MAP.stat().st_uid, os.geteuid())
        self.assertEqual(m.MAP.stat().st_gid, os.getegid())
        self.assertFalse(m.present(m.pending_path()))
        self.assertFalse(list(m.ROOT.glob('.*.enrollment-*')))
        self.assertEqual(self.restarts, 1)

    def test_readiness_precedes_verification_and_rollback_readback(self):
        order = []
        self.ready.side_effect = lambda: order.append(('ready', self.restarts))

        def reject():
            order.append(('verify', self.restarts))
            raise RuntimeError('synthetic auth failure')

        with self.assertRaises(RuntimeError):
            self.apply(reject)
        self.restored()
        self.assertEqual(order, [('ready', 1), ('verify', 1), ('ready', 2)])

    def test_readiness_timeout_rolls_back_without_authentication(self):
        self.ready.side_effect = [m.EnrollmentError('synthetic readiness failure'), None]
        verify = mock.Mock()
        with self.assertRaises(m.EnrollmentError):
            self.apply(verify)
        verify.assert_not_called()
        self.restored()
        self.assertEqual(self.ready.call_count, 2)

    def test_existing_enrollment_untouched(self):
        m.MAP.write_bytes(b'other synthetic enrollment')
        m.MAP.chmod(0o600)
        with self.assertRaises(RuntimeError): self.apply()
        self.assertEqual(m.MAP.read_bytes(), b'other synthetic enrollment')
        self.assertEqual(m.CONFIG.read_bytes(), self.before)
        self.assertEqual(self.restarts, 0)

    def test_dangling_map_symlink_rejected(self):
        m.MAP.symlink_to(m.ROOT/'nonexistent')
        with self.assertRaises(RuntimeError): self.apply()
        self.assertTrue(m.MAP.is_symlink())
        self.assertEqual(m.CONFIG.read_bytes(), self.before)

    def test_changed_preimage_rejected(self):
        m.CONFIG.write_bytes(b'new foreign preimage')
        with self.assertRaises(RuntimeError): self.apply()
        self.assertEqual(m.CONFIG.read_bytes(), b'new foreign preimage')

    def test_timer_active_blocks_before_effect(self):
        self.timer = 'active'
        with self.assertRaises(RuntimeError): self.apply()
        self.restored()
        self.assertEqual(self.restarts, 0)

    def test_auth_failure_rolls_back(self):
        def fail(): raise RuntimeError('synthetic auth failure')
        with self.assertRaises(RuntimeError): self.apply(fail)
        self.restored()
        self.assertEqual(self.restarts, 2)

    def test_restart_failure_rolls_back(self):
        self.fail_restarts = 1
        with self.assertRaises(subprocess.CalledProcessError): self.apply()
        self.restored()

    def test_post_replace_failure_rolls_back_even_before_return(self):
        original = m.atomic_write
        once = False
        def fail(path, data, *a, **k):
            nonlocal once
            original(path, data, *a, **k)
            if path == m.CONFIG and not once:
                once = True
                raise OSError('synthetic failure after replace')
        with mock.patch.object(m, 'atomic_write', side_effect=fail):
            with self.assertRaises(OSError): self.apply()
        self.restored()

    def test_post_map_publish_failure_rolls_back(self):
        original = m.atomic_write
        def fail(path, data, *a, **k):
            original(path, data, *a, **k)
            if path == m.MAP: raise OSError('synthetic failure after map publish')
        with mock.patch.object(m, 'atomic_write', side_effect=fail):
            with self.assertRaises(OSError): self.apply()
        self.restored()

    def crash(self, phase):
        def child():
            original = m.atomic_write
            def interrupted(path, data, *a, **k):
                original(path, data, *a, **k)
                if path == phase: os.kill(os.getpid(), signal.SIGKILL)
            with mock.patch.object(m, 'atomic_write', side_effect=interrupted):
                self.apply()
        proc = multiprocessing.get_context('fork').Process(target=child)
        proc.start(); proc.join(5)
        if proc.is_alive(): proc.kill(); proc.join(); self.fail('synthetic crash did not terminate')
        self.assertEqual(proc.exitcode, -signal.SIGKILL)
        self.assertTrue(m.present(m.pending_path()))

    def test_hard_interruption_after_marker(self):
        self.crash(m.pending_path())
        m.rollback_pending(self.gid)
        self.restored()

    def test_hard_interruption_after_config(self):
        self.crash(m.CONFIG)
        m.rollback_pending(self.gid)
        self.restored()

    def test_hard_interruption_after_map(self):
        self.crash(m.MAP)
        m.rollback_pending(self.gid)
        self.restored()

    def test_hard_interruption_with_partial_stage(self):
        self.crash(m.pending_path())
        obj, _ = m.load_pending()
        stage = m.stage_path(m.CONFIG, obj['txid'])
        stage.write_bytes(b'partial synthetic bytes')
        stage.chmod(0o600)
        m.rollback_pending(self.gid)
        self.restored()

    def test_foreign_map_refuses_rollback_before_mutation(self):
        self.crash(m.CONFIG)
        m.MAP.write_bytes(b'foreign synthetic enrollment')
        m.MAP.chmod(0o600)
        with self.assertRaises(RuntimeError): m.rollback_pending(self.gid)
        self.assertEqual(m.MAP.read_bytes(), b'foreign synthetic enrollment')
        self.assertEqual(m.CONFIG.read_bytes(), self.after)
        self.assertTrue(m.present(m.pending_path()))
        self.assertEqual(self.restarts, 0)

    def test_foreign_config_refuses_rollback_before_mutation(self):
        self.crash(m.MAP)
        m.CONFIG.write_bytes(b'foreign config')
        with self.assertRaises(RuntimeError): m.rollback_pending(self.gid)
        self.assertEqual(m.CONFIG.read_bytes(), b'foreign config')
        self.assertEqual(m.MAP.read_bytes(), self.map)
        self.assertTrue(m.present(m.pending_path()))

    def test_failed_rollback_retains_journal_for_reconciliation(self):
        self.crash(m.MAP)
        self.fail_restarts = 1
        with self.assertRaises(subprocess.CalledProcessError): m.rollback_pending(self.gid)
        self.assertTrue(m.present(m.pending_path()))
        m.rollback_pending(self.gid)
        self.restored()

    def test_invalid_marker_no_effect(self):
        m.pending_path().write_bytes(b'{not json')
        m.pending_path().chmod(0o600)
        with self.assertRaises(ValueError): m.rollback_pending(self.gid)
        self.assertEqual(m.CONFIG.read_bytes(), self.before)
        self.assertFalse(m.present(m.MAP))
        self.assertEqual(self.restarts, 0)

    def test_timer_enabled_blocks_recovery(self):
        self.crash(m.MAP)
        self.enabled = 'enabled'
        with self.assertRaises(RuntimeError): m.rollback_pending(self.gid)
        self.assertEqual(m.CONFIG.read_bytes(), self.after)
        self.assertEqual(m.MAP.read_bytes(), self.map)

    def test_initial_partial_marker_staging_is_removed_before_enrollment(self):
        stage = m.marker_stage_path()
        stage.write_bytes(b'partial synthetic marker')
        stage.chmod(0o600)
        m.reconcile_marker_stage(self.gid)
        self.assertFalse(m.present(stage))
        self.restored()
        self.assertEqual(self.restarts, 0)

    def test_initial_staging_never_removes_foreign_map(self):
        stage = m.marker_stage_path()
        stage.write_bytes(b'partial synthetic marker')
        stage.chmod(0o600)
        m.MAP.write_bytes(b'foreign synthetic enrollment')
        m.MAP.chmod(0o600)
        with self.assertRaises(RuntimeError):
            m.reconcile_marker_stage(self.gid)
        self.assertTrue(stage.exists())
        self.assertEqual(m.MAP.read_bytes(), b'foreign synthetic enrollment')

    def test_hard_interruption_after_marker_link_before_stage_unlink(self):
        def child():
            original = os.link
            def interrupted(src, dst, **kw):
                original(src, dst, **kw)
                if Path(dst) == m.pending_path():
                    os.kill(os.getpid(), signal.SIGKILL)
            with mock.patch.object(m.os, 'link', side_effect=interrupted):
                self.apply()
        proc = multiprocessing.get_context('fork').Process(target=child)
        proc.start(); proc.join(5)
        if proc.is_alive(): proc.kill(); proc.join(); self.fail('synthetic crash did not terminate')
        self.assertEqual(proc.exitcode, -signal.SIGKILL)
        self.assertEqual(m.pending_path().stat().st_nlink, 2)
        m.rollback_pending(self.gid)
        self.restored()
        self.assertFalse(m.present(m.marker_stage_path()))

    def test_hard_interruption_after_map_link_before_stage_unlink(self):
        def child():
            original = os.link
            def interrupted(src, dst, **kw):
                original(src, dst, **kw)
                if Path(dst) == m.MAP:
                    os.kill(os.getpid(), signal.SIGKILL)
            with mock.patch.object(m.os, 'link', side_effect=interrupted):
                self.apply()
        proc = multiprocessing.get_context('fork').Process(target=child)
        proc.start(); proc.join(5)
        if proc.is_alive(): proc.kill(); proc.join(); self.fail('synthetic crash did not terminate')
        self.assertEqual(proc.exitcode, -signal.SIGKILL)
        self.assertEqual(m.MAP.stat().st_nlink, 2)
        m.rollback_pending(self.gid)
        self.restored()

    def test_lock_never_follows_symlink(self):
        target = m.ROOT/'foreign'
        target.write_bytes(b'unchanged')
        target.chmod(0o600)
        Path(m.LOCK).symlink_to(target)
        with self.assertRaises(OSError):
            with m.deployment_lock(): self.fail('must not acquire')
        self.assertEqual(target.read_bytes(), b'unchanged')

    def test_lock_contention_and_no_truncation(self):
        lock = Path(m.LOCK)
        lock.write_bytes(b'fixture')
        lock.chmod(0o600)
        with m.deployment_lock(create=False):
            with self.assertRaises(BlockingIOError):
                with m.deployment_lock(create=False): self.fail('must not acquire')
        self.assertEqual(lock.read_bytes(), b'fixture')

    def test_check_lock_does_not_create(self):
        with self.assertRaises(FileNotFoundError):
            with m.deployment_lock(create=False): self.fail('must not acquire')
        self.assertFalse(Path(m.LOCK).exists())

    def test_lock_mode_and_foreign_link_rejected(self):
        lock = Path(m.LOCK)
        lock.write_bytes(b'fixture')
        lock.chmod(0o644)
        with self.assertRaises(RuntimeError):
            with m.deployment_lock(): self.fail('must not acquire')
        lock.chmod(0o600)
        os.link(lock, m.ROOT/'alias')
        with self.assertRaises(RuntimeError):
            with m.deployment_lock(): self.fail('must not acquire')

    def test_config_foreign_hardlink_rejected(self):
        os.link(m.CONFIG, m.ROOT/'foreign')
        with self.assertRaises(RuntimeError): self.apply()
        self.assertEqual(m.CONFIG.read_bytes(), self.before)
        self.assertEqual(self.restarts, 0)

    def test_root_directory_boundary(self):
        child = m.ROOT/'safe'
        child.mkdir(mode=0o700)
        m.secure_directory(child)
        child.chmod(0o777)
        with self.assertRaises(RuntimeError): m.secure_directory(child)
        alias = m.ROOT/'alias'
        alias.symlink_to(child)
        with self.assertRaises(RuntimeError): m.secure_directory(alias)

    def test_native_account_listing_strict(self):
        m.require_empty_native_accounts()
        m.CONFIG.write_bytes(self.after)
        with self.assertRaises(RuntimeError): m.require_empty_native_accounts()

    def test_no_visible_getpass_fallback(self):
        def fallback(_prompt):
            warnings.warn('synthetic echo fallback', m.getpass.GetPassWarning, stacklevel=2)
            self.fail('must not proceed to fallback input')
        with mock.patch.object(m.getpass,'getpass',side_effect=fallback):
            with self.assertRaises(m.getpass.GetPassWarning): m.hidden_password('fixture prompt')

    def test_password_hash_does_not_use_argv_or_env(self):
        fixture = 'synthetic-only-input'
        fake = '$2a$10$' + 'x'*53
        with mock.patch.object(m,'run',return_value=subprocess.CompletedProcess([],0,fake+'\n','')) as call:
            self.assertEqual(m.password_hash(fixture),fake)
            args, kw = call.call_args
            self.assertEqual(args, (['ntfy','user','hash'],))
            self.assertNotIn('env',kw)
            self.assertEqual(kw['data'], fixture+'\n'+fixture+'\n')

class ReadinessTests(unittest.TestCase):
    def test_real_loopback_listener_becomes_ready_after_refused_connection(self):
        class HealthHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200 if self.path == '/v1/health' else 404)
                self.end_headers()
                self.wfile.write(b'{"healthy":true}')

            def log_message(self, *_args):
                pass

        # Bind without listen: the first real HTTP connection must fail.
        server = HTTPServer(('127.0.0.1', 0), HealthHandler, bind_and_activate=False)
        self.addCleanup(server.server_close)
        server.server_bind()
        origin = 'http://127.0.0.1:' + str(server.server_address[1])
        real_get = m.get
        thread = None
        refused = []

        def start_after_refusal(*args, **kwargs):
            nonlocal thread
            try:
                return real_get(*args, **kwargs)
            except m.URLError:
                if thread is not None:
                    raise
                refused.append(True)
                server.server_activate()
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                raise

        try:
            with mock.patch.object(m, 'ORIGIN', origin), mock.patch.object(
                    m, 'get', side_effect=start_after_refusal):
                m.wait_broker_ready(timeout=2.0)
            self.assertEqual(refused, [True])
        finally:
            if thread is not None:
                server.shutdown()
                thread.join(2)

    def test_health_failure_is_bounded_and_non_sensitive(self):
        with mock.patch.object(m, 'get', return_value=(200, b'{"healthy":false}')):
            with self.assertRaisesRegex(m.EnrollmentError, 'gesunden HTTP'):
                m.wait_broker_ready(timeout=0.05)

    def test_plain_letters_allowed_without_composition_rules(self):
        self.assertTrue(m.valid_reader_password('abcdefabcdef'))
        self.assertTrue(m.valid_reader_password('one two three'))
        self.assertFalse(m.valid_reader_password('x' * 11))
        self.assertFalse(m.valid_reader_password('x' * 73))
        self.assertFalse(m.valid_reader_password('x' * 12 + '\n'))
        self.assertFalse(m.valid_reader_password('ä' * 37))


class NativeCommandTests(unittest.TestCase):
    def test_fixed_native_binary_and_environment(self):
        with mock.patch.dict(os.environ, {'NTFY_PASSWORD': 'synthetic-only',
                                         'PATH': '/untrusted', 'DOCKER_HOST': 'tcp://fixture'}, clear=True):
            with mock.patch.object(m.subprocess, 'run', return_value=object()) as call:
                m.run(['ntfy', 'user', 'hash'], data='synthetic-only-input\n')
                args, kwargs = call.call_args
                self.assertEqual(args[0], ['/usr/bin/ntfy', 'user', 'hash'])
                self.assertNotIn('NTFY_PASSWORD', kwargs['env'])
                self.assertEqual(kwargs['env']['DOCKER_HOST'], 'unix:///var/run/docker.sock')
                self.assertEqual(kwargs['env']['PATH'], '/usr/sbin:/usr/bin:/sbin:/bin')

    def test_reject_unregistered_binary(self):
        with mock.patch.object(m.subprocess, 'run') as call:
            with self.assertRaises(RuntimeError): m.run(['sh', '-c', 'fixture'])
            call.assert_not_called()


if __name__ == '__main__': unittest.main(verbosity=2)
