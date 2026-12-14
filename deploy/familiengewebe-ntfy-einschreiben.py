#!/usr/bin/python3 -I
"""Local owner enrollment for the existing briefing recipient.
No external HTTP calls, no notification, no timer activation.
Install as a root-owned host-only helper from the protected product source.
Enrollment is only for a trusted, non-recorded local owner terminal.
The noninteractive --check mode is read-only and reveals no account data.
"""
import base64
from contextlib import contextmanager
import fcntl
import getpass
import grp
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import signal
import subprocess
import sys
import tempfile
import time
import warnings
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

ROOT = Path('/etc/familiengewebe')
CONFIG = Path('/etc/ntfy/server.yml')
MAP = ROOT / 'changes-recipients.json'
APP = Path('/opt/familiengewebe')
ORIGIN = 'http://127.0.0.1:18084'
# The root-owned broker config is the canonical private device origin.
DEVICE_ORIGIN_PATTERN = r'https://[a-z0-9-]+\.[a-z0-9-]+\.ts\.net:8452'
REVISION = '3c70c40dfb2ef0e4aaf471c0af89aad8325a18dc'
TIMER = 'familiengewebe-changes.timer'
LOCK = '/run/lock/familiengewebe-deploy.lock'
ROOT_UID = 0
ROOT_GID = 0
SAFE_EXEC = {name: '/usr/bin/' + name for name in ('ntfy', 'git', 'docker', 'systemctl')}
SAFE_ENV = {'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LANG': 'C.UTF-8',
            'LC_ALL': 'C.UTF-8', 'HOME': '/root',
            'DOCKER_HOST': 'unix:///var/run/docker.sock'}


class EnrollmentError(RuntimeError):
    """Fixed, non-sensitive diagnostic authored by this helper."""


def require(condition, message):
    if not condition:
        raise EnrollmentError(message)


def run(args, *, data=None, check=True):
    require(args and args[0] in SAFE_EXEC, 'Unbekanntes lokales Programm.')
    return subprocess.run([SAFE_EXEC[args[0]], *args[1:]], input=data, text=True,
                          capture_output=True, env=SAFE_ENV, check=check, timeout=90)


def identity(meta):
    return meta.st_dev, meta.st_ino


def secure_directory(path):
    meta = path.lstat()
    require(stat.S_ISDIR(meta.st_mode) and meta.st_uid == ROOT_UID
            and not (meta.st_mode & 0o022), 'Unsicheres lokales Verzeichnis.')


def file_metadata(meta, gid, mode):
    require(stat.S_ISREG(meta.st_mode) and meta.st_uid == ROOT_UID
            and meta.st_gid == gid and stat.S_IMODE(meta.st_mode) == mode,
            'Unsichere lokale Dateirechte.')


def secure_file(path, gid, mode, *, stage=None):
    meta = path.lstat()
    file_metadata(meta, gid, mode)
    if meta.st_nlink != 1:
        # A SIGKILL between no-replace link and staging unlink can leave
        # precisely the two links of this transaction. No other alias allowed.
        require(meta.st_nlink == 2 and stage is not None and present(stage),
                'Unerwartete Dateiverknüpfung.')
        other = stage.lstat()
        file_metadata(other, gid, mode)
        require(identity(other) == identity(meta) and other.st_nlink == 2,
                'Fremder Staging-Eintrag.')
    return meta


@contextmanager
def deployment_lock(*, create=True):
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC
    if create:
        flags |= os.O_CREAT
    fd = os.open(LOCK, flags, 0o600)
    try:
        meta = os.fstat(fd)
        file_metadata(meta, ROOT_GID, 0o600)
        require(meta.st_nlink == 1, 'Unsichere Lock-Verknüpfung.')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        current = secure_file(Path(LOCK), ROOT_GID, 0o600)
        require(identity(current) == identity(meta), 'Deployment-Lock wurde ersetzt.')
        yield
    finally:
        os.close(fd)


def fsync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def present(path):
    # A dangling symlink is also an existing entry.
    return path.exists() or path.is_symlink()


def atomic_write(path, data, gid, mode, *, create_only=False, stage=None):
    if stage is None:
        fd, tmp = tempfile.mkstemp(prefix='.' + path.name + '.', dir=path.parent)
        stage = Path(tmp)
    else:
        fd = os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                     os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fchown(stream.fileno(), ROOT_UID, gid)
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
        if create_only:
            # Never replace an entry that appeared after the preflight.
            os.link(stage, path, follow_symlinks=False)
        else:
            os.replace(stage, path)
        fsync_directory(path.parent)
    finally:
        if present(stage):
            stage.unlink()
            fsync_directory(stage.parent)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def pending_path():
    return ROOT / '.ntfy-enrollment.pending.json'


def marker_stage_path():
    return ROOT / '.ntfy-enrollment.pending.stage'


def stage_path(path, txid):
    return path.with_name('.' + path.name + '.enrollment-' + txid)


def timer_off():
    require(run(['systemctl', 'is-active', TIMER], check=False).stdout.strip() == 'inactive',
            'Änderungstimer ist nicht inaktiv.')
    require(run(['systemctl', 'is-enabled', TIMER], check=False).stdout.strip() == 'disabled',
            'Änderungstimer ist nicht deaktiviert.')


def require_empty_native_accounts():
    # Local native readback only; captured output must never enter receipts/logs.
    # Fail closed if the installed CLI does not implement the documented format.
    result = run(['ntfy', 'user', 'list'])
    # Exact output shape from ntfy v2.38.4 cmd/access.go:188–237.
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    require(lines == ['user * (role: anonymous, tier: none)',
                      '- no topic-specific permissions',
                      '- no access to any (other) topics (server config)'],
            'Nativer leerer Kontenbestand mit deny-all nicht bestätigt.')


def hidden_password(prompt):
    # getpass's fallback otherwise allows visible input after only a warning.
    with warnings.catch_warnings():
        warnings.simplefilter('error', getpass.GetPassWarning)
        return getpass.getpass(prompt)


def checked_file(path, gid, mode, *, stage=None):
    expected = secure_file(path, gid, mode, stage=stage)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, 'rb') as stream:
        observed = os.fstat(stream.fileno())
        file_metadata(observed, gid, mode)
        require(identity(expected) == identity(observed)
                and expected.st_nlink == observed.st_nlink, 'Datei wurde ersetzt.')
        data = stream.read(1024 * 1024 + 1)
        require(len(data) <= 1024 * 1024, 'Unerwartete Dateigröße.')
        return data


def remove_synced(path):
    path.unlink()
    fsync_directory(path.parent)


def reconcile_marker_stage(gid):
    # The fixed initial stage is only used before any credential change.
    # On a crash after link, it must be exactly the marker's second link.
    stage = marker_stage_path()
    if not present(stage):
        return
    timer_off()
    if present(pending_path()):
        secure_file(pending_path(), ROOT_GID, 0o600, stage=stage)
        require(identity(stage.lstat()) == identity(pending_path().lstat()),
                'Fremder initialer Staging-Eintrag.')
    else:
        secure_file(stage, ROOT_GID, 0o600)
        cfg = json.loads(checked_file(CONFIG, gid, 0o640))
        require(not present(MAP) and all(cfg.get(k) == [] for k in
                ('auth-users', 'auth-access', 'auth-tokens')),
                'Initiales Staging nicht eindeutig vor Einschreibung.')
        require_empty_native_accounts()
    remove_synced(stage)


def load_pending():
    obj = json.loads(checked_file(pending_path(), ROOT_GID, 0o600))
    require(set(obj) == {'version', 'txid', 'before', 'before_sha', 'after_sha', 'map_sha'}
            and obj['version'] == 1 and re.fullmatch(r'[0-9a-f]{32}', obj['txid'])
            and all(isinstance(obj[k], str) and re.fullmatch(r'[0-9a-f]{64}', obj[k])
                    for k in ('before_sha', 'after_sha', 'map_sha')),
            'Unbekannter Transaktionszustand.')
    before = base64.b64decode(obj['before'], validate=True)
    require(sha(before) == obj['before_sha'], 'Recovery-Preimage stimmt nicht.')
    cfg = json.loads(before)
    require(all(cfg.get(k) == [] for k in ('auth-users', 'auth-access', 'auth-tokens')),
            'Recovery-Preimage enthält eine bestehende Anmeldung.')
    return obj, before


def rollback_pending(gid):
    # Called only under the existing exclusive deployment lock, with timer off.
    # A durable marker survives SIGKILL or power loss; no blind retry/overwrite.
    timer_off()
    reconcile_marker_stage(gid)
    obj, before = load_pending()
    current = checked_file(CONFIG, gid, 0o640)
    require(sha(current) in (obj['before_sha'], obj['after_sha']),
            'Broker wurde außerhalb dieser Transaktion geändert.')
    stages = [stage_path(path, obj['txid']) for path in (CONFIG, MAP)]
    if present(MAP):
        require(sha(checked_file(MAP, ROOT_GID, 0o600, stage=stages[1])) == obj['map_sha'],
                'Empfängermap gehört nicht zu dieser Transaktion.')
    for path in stages:
        if present(path):
            meta = path.lstat()
            require(stat.S_ISREG(meta.st_mode) and meta.st_uid == ROOT_UID
                    and not (meta.st_mode & 0o022), 'Fremder Staging-Eintrag.')
            require(meta.st_nlink == 1 or (path == stages[1] and present(MAP)
                    and meta.st_nlink == 2 and identity(meta) == identity(MAP.lstat())),
                    'Unerwartete Staging-Verknüpfung.')
    # Only after all preimages were validated may any file be changed.
    for path in stages:
        if present(path):
            remove_synced(path)
    if present(MAP):
        remove_synced(MAP)
    if current != before:
        atomic_write(CONFIG, before, gid, 0o640, stage=stages[0])
    # ntfy declarative users, ACLs and tokens are withdrawn on restart.
    # Keep the journal on any failed native readback, including restart failure.
    run(['systemctl', 'restart', 'ntfy.service'])
    wait_broker_ready()
    require(run(['systemctl', 'is-active', 'ntfy.service']).stdout.strip() == 'active',
            'Broker-Rücknahme nicht aktiv bestätigt.')
    require_empty_native_accounts()
    require(checked_file(CONFIG, gid, 0o640) == before and not present(MAP),
            'Datei-Rücknahme nicht bestätigt.')
    timer_off()
    remove_synced(pending_path())


def apply_enrollment(before, config_bytes, map_bytes, gid, verify):
    timer_off()
    require(not present(MAP) and not present(pending_path()) and not present(marker_stage_path()),
            'Einschreibung oder Staging existiert bereits.')
    require(checked_file(CONFIG, gid, 0o640) == before, 'Broker-Preimage geändert.')
    txid = secrets.token_hex(16)
    obj = {'version': 1, 'txid': txid, 'before': base64.b64encode(before).decode('ascii'),
           'before_sha': sha(before), 'after_sha': sha(config_bytes), 'map_sha': sha(map_bytes)}
    # The marker includes the empty-account preimage and hashes, not the new credentials.
    try:
        atomic_write(pending_path(), encode(obj), ROOT_GID, 0o600,
                     create_only=True, stage=marker_stage_path())
        require(checked_file(CONFIG, gid, 0o640) == before and not present(MAP),
                'Vorzustand geändert.')
        atomic_write(CONFIG, config_bytes, gid, 0o640, stage=stage_path(CONFIG, txid))
        run(['systemctl', 'restart', 'ntfy.service'])
        wait_broker_ready()
        verify()
        atomic_write(MAP, map_bytes, ROOT_GID, 0o600, create_only=True, stage=stage_path(MAP, txid))
        require(checked_file(CONFIG, gid, 0o640) == config_bytes
                and checked_file(MAP, ROOT_GID, 0o600) == map_bytes, 'Datei-Readback fehlgeschlagen.')
        timer_off()
        # Removing the marker is the commit point. If it is absent after an
        # ambiguous final fsync, never overwrite the existing enrollment.
        remove_synced(pending_path())
    except BaseException:
        if present(pending_path()):
            # Never operate on a different transaction after a failed publish.
            require(checked_file(pending_path(), ROOT_GID, 0o600,
                                 stage=marker_stage_path()) == encode(obj),
                    'Transaktionsmarker gehört nicht zu diesem Aufruf.')
            rollback_pending(gid)
        raise


def encode(obj):
    return (json.dumps(obj, indent=2) + '\n').encode()


def password_hash(password):
    # v2.38.4 reads password and confirmation from stdin, not NTFY_PASSWORD.
    # In the local process only, never in argv, environment or output.
    result = run(['ntfy', 'user', 'hash'], data=password + '\n' + password + '\n')
    hashes = re.findall(r'\$2[aby]\$\d{2}\$[./A-Za-z0-9]{53}', result.stdout)
    require(len(set(hashes)) == 1, 'Nativer Passwort-Hash nicht verifiziert.')
    return hashes[0]


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def get(path, auth=None, *, timeout=10):
    headers = {'Authorization': auth} if auth else {}
    opener = build_opener(ProxyHandler({}), NoRedirect())
    try:
        with opener.open(Request(ORIGIN + path, headers=headers), timeout=timeout) as response:
            return response.status, response.read(262144)
    except HTTPError as exc:
        exc.close()
        return exc.code, b''


def wait_broker_ready(timeout=15.0):
    # The installed unit is Type=simple: systemctl restart returning is
    # not a listening/readiness barrier. Never authenticate before health.
    deadline = time.monotonic() + timeout
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            status, body = get('/v1/health', timeout=min(1.0, remaining))
            if status == 200 and json.loads(body).get('healthy') is True:
                return
        except (URLError, OSError, ValueError, AttributeError):
            pass
        time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
    raise EnrollmentError('ntfy nimmt nach dem Neustart keine gesunden HTTP-Verbindungen an.')


def valid_reader_password(password):
    return (len(password) >= 12 and len(password.encode()) <= 72
            and not any(ord(ch) < 32 or ord(ch) == 127 for ch in password))


def host_preflight(*, recovering=False):
    require(os.geteuid() == 0, 'Als root lokal ausführen.')
    for path in (Path('/etc'), ROOT, CONFIG.parent, Path('/opt'), APP, APP / '.git'):
        secure_directory(path)
    require(run(['git', '-C', str(APP), 'rev-parse', 'HEAD']).stdout.strip() == REVISION,
            'Host-Revision geändert; Verfahren zunächst prüfen lassen.')
    require(re.search(r'\b2\.38\.4\b', run(['ntfy', '--version']).stdout),
            'Nicht geprüfte ntfy-Version.')
    if not recovering:
        require(run(['systemctl', 'is-active', 'ntfy.service']).stdout.strip() == 'active', 'ntfy ist nicht aktiv.')
    timer_off()
    return grp.getgrnam('ntfy').gr_gid


def enrollment_preimage(gid):
    require(not present(MAP) and not present(pending_path()) and not present(marker_stage_path()),
            'Empfängermap oder Recovery-Marker vorhanden; keine Überschreibung.')
    secure_file(ROOT / 'runtime.env', ROOT_GID, 0o600)
    before = checked_file(CONFIG, gid, 0o640)
    cfg = json.loads(before)
    require(isinstance(cfg.get('base-url'), str)
            and re.fullmatch(DEVICE_ORIGIN_PATTERN, cfg['base-url'])
            and cfg.get('listen-http') == '127.0.0.1:18084'
            and cfg.get('auth-default-access') == 'deny-all' and cfg.get('enable-signup') is False
            and cfg.get('enable-reservations') is False and cfg.get('web-root') == 'disable',
            'Broker-Konfiguration weicht vom geprüften Zustand ab.')
    require(all(cfg.get(key) == [] for key in ('auth-users', 'auth-access', 'auth-tokens')),
            'Broker nicht leer; keine bestehende Anmeldung ändern.')
    require_empty_native_accounts()
    member = checked_file(ROOT / 'briefing-member', ROOT_GID, 0o600).decode().strip()
    require(re.fullmatch(r'[1-9][0-9]{0,18}', member) and int(member) <= 2**63 - 1,
            'Ungültige bestehende Mitgliedschafts-ID.')
    query = ('from familiengewebe.planner.models import Membership; '
             f'print("ACTIVE=" + str(Membership.objects.filter(pk={int(member)}, '
             'active=True, user__is_active=True).exists()))')
    result = run(['docker', 'compose', '--project-directory', str(APP), '-p', 'familiengewebe',
                  '--env-file', str(ROOT / 'runtime.env'), 'exec', '-T', 'app', 'python',
                  'manage.py', 'shell', '-c', query])
    require('ACTIVE=True' in result.stdout.splitlines(), 'Mitgliedschaft nicht aktiv bestätigt.')
    return before, cfg, member


def require_terminal():
    require(all(stream.isatty() for stream in (sys.stdin, sys.stdout, sys.stderr)),
            'Vertrauenswürdiges nicht protokolliertes Terminal erforderlich.')
    require(os.tcgetpgrp(sys.stdin.fileno()) == os.getpgrp(),
            'Einschreibung nur im Vordergrund.')


def enroll(gid):
    require_terminal()
    reconcile_marker_stage(gid)
    if present(pending_path()):
        rollback_pending(gid)
        print('Unterbrochene Einschreibung zurückgenommen. Keine neue Anmeldung vorgenommen.')
        return
    before, cfg, member = enrollment_preimage(gid)
    print('Vorhandener Briefing-Empfänger: Mitgliedschaft', member)
    require(input('Dies ist mein eigener Familiengewebe-Zugang. Einschreiben? [ja/NEIN] ').strip() == 'ja',
            'Abgebrochen; nichts geändert.')
    password = hidden_password('Neues, einzigartiges ntfy-Lesepasswort (mind. 12 Zeichen, Sonderzeichen optional): ')
    require(valid_reader_password(password),
            'Mindestens 12 Zeichen, höchstens 72 UTF-8-Bytes und keine Steuerzeichen.')
    require(password == hidden_password('Lesepasswort wiederholen: '), 'Passwörter stimmen nicht überein.')
    sender, reader = 'family-send-' + member, 'family-recv-' + member
    topic = 'fg-' + secrets.token_hex(24)
    token = run(['ntfy', 'token', 'generate']).stdout.strip()
    require(re.fullmatch(r'tk_[A-Za-z0-9]{29}', token), 'Tokenformat nicht bestätigt.')
    cfg['auth-users'] = [f'{sender}:{password_hash(secrets.token_urlsafe(36))}:user',
                         f'{reader}:{password_hash(password)}:user']
    cfg['auth-access'] = [f'{sender}:{topic}:wo', f'{reader}:{topic}:ro']
    cfg['auth-tokens'] = [f'{sender}:{token}:Familiengewebe']
    def verify():
        bearer = 'Bearer ' + token
        basic = 'Basic ' + base64.b64encode((reader + ':' + password).encode()).decode()
        code, body = get('/v1/account', bearer)
        require(code == 200 and json.loads(body).get('username') == sender
                and json.loads(body).get('role') == 'user', 'Sender-Identität nicht bestätigt.')
        code, body = get('/v1/account', basic)
        require(code == 200 and json.loads(body).get('username') == reader
                and json.loads(body).get('role') == 'user', 'Empfänger-Identität nicht bestätigt.')
        require(get('/' + topic + '/auth', basic)[0] == 200, 'Leserecht nicht bestätigt.')
        require(get('/' + topic + '/auth', bearer)[0] in (401, 403)
                and get('/' + topic + '/auth')[0] in (401, 403), 'Unerlaubtes Leserecht.')

    apply_enrollment(before, encode(cfg),
                     encode({member: {'topic': topic, 'username': sender, 'token': token}}),
                     gid, verify)
    print('\nPersönliche Anmeldung lokal vorbereitet. Nur in der eigenen ntfy-App eintragen:')
    print('Server:', cfg['base-url'])
    print('Topic:', topic)
    print('Benutzer:', reader)
    print('Passwort: das soeben selbst gewählte Lesepasswort.')
    print('Keine Nachricht gesendet. Timer bleibt bis Recovery- und Geräteabnahme deaktiviert.')


if __name__ == '__main__':
    os.umask(0o077)
    def interrupted(signum, frame):
        raise InterruptedError('Lokale Einschreibung unterbrochen.')
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGHUP, interrupted)
    try:
        require(sys.argv[1:] in ([], ['--check']), 'Unbekannter Aufruf.')
        require(os.geteuid() == 0, 'Lokale root-Autorität erforderlich.')
        check_only = sys.argv[1:] == ['--check']
        if not check_only:
            require_terminal()
        with deployment_lock(create=not check_only):
            gid = host_preflight(recovering=not check_only and present(pending_path()))
            if check_only:
                enrollment_preimage(gid)
                print('ntfy_local_enrollment_ready=true; mutation=false')
            else:
                enroll(gid)
    except EnrollmentError as error:
        # Only the fixed diagnostic strings from our own checks are displayed.
        print(str(error), file=sys.stderr)
        print('Einschreibung abgebrochen. Timer nicht aktivieren; Zustand lokal prüfen.', file=sys.stderr)
        sys.exit(1)
    except BaseException:
        # Never echo subprocess output or arbitrary exception text containing credentials.
        print('Einschreibung abgebrochen. Lokaler Befehls-, Datei- oder Verbindungsfehler; Timer nicht aktivieren.', file=sys.stderr)
        sys.exit(1)
