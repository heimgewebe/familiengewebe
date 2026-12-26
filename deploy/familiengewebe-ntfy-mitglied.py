#!/usr/bin/python3 -I
"""Add or withdraw one household member on the running private ntfy broker.
Existing accounts, topics, ACLs, tokens and timers stay as they are.
Runs from the root-owned product checkout and reuses the checked primitives of
the initial enrollment helper, which itself stays limited to an empty broker.
Personal data and the topic appear only in the interactive local terminal.
"""
import base64
from contextlib import contextmanager
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import signal
import sys
import time


def _sibling(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


base = _sibling('ntfy_initial', 'familiengewebe-ntfy-einschreiben.py')
sender_contract = _sibling('family_delivery', 'family-briefing.py')
require = base.require
CHANGES = 'familiengewebe-changes.service'
AUTH = ('auth-users', 'auth-access', 'auth-tokens')
ANONYMOUS = {'*': ('anonymous', frozenset())}
STATIC = {'listen-http': '127.0.0.1:18084', 'auth-default-access': 'deny-all',
          'enable-signup': False, 'enable-reservations': False, 'web-root': 'disable'}


def journal_path():
    return base.ROOT / '.ntfy-member.pending.json'


def write(path, data, gid, mode):
    """Fixed staging name, so an interrupted run leaves nothing unnoticed behind."""
    stage = path.with_name('.' + path.name + '.member-stage')
    if base.present(stage):
        meta = stage.lstat()
        require(base.stat.S_ISREG(meta.st_mode) and meta.st_uid == base.ROOT_UID and meta.st_nlink == 1,
                'Fremder Staging-Eintrag.')
        base.remove_synced(stage)
    if data is not None:
        base.atomic_write(path, data, gid, mode, stage=stage)


def clear_stages():
    for path in (journal_path(), base.CONFIG, base.MAP):
        write(path, None, None, None)


def member_names(member):
    return 'family-send-' + member, 'family-recv-' + member


def account_listing(text):
    """Parse the native listing; it contains topics and must never be printed."""
    rows, current = {}, None
    for line in filter(None, (line.strip() for line in text.splitlines())):
        user = re.fullmatch(r'user (\S+) \(role: (\w+), tier: none(?:, server config)?\)', line)
        rule = re.fullmatch(r'- (read-only|write-only) access to topic (\S+) \(server config\)', line)
        if user:
            require(user[1] not in rows, 'Doppeltes natives Konto.')
            current = rows[user[1]] = (user[2], set())
        elif rule and current:
            current[1].add((rule[1], rule[2]))
        else:
            require(current is not None and current[0] == 'anonymous' and line in (
                '- no topic-specific permissions',
                '- no access to any (other) topics (server config)'),
                'Unbekanntes natives Recht.')
    return {name: (role, frozenset(rules)) for name, (role, rules) in rows.items()}


def expected_accounts(recipients):
    rows = dict(ANONYMOUS)
    for member, target in recipients.items():
        sender, reader = member_names(member)
        rows[sender] = ('user', frozenset({('write-only', target['topic'])}))
        rows[reader] = ('user', frozenset({('read-only', target['topic'])}))
    return rows


def require_accounts(recipients):
    require(account_listing(base.run(['ntfy', 'user', 'list']).stdout) == expected_accounts(recipients),
            'Native Konten oder Rechte weichen von der Konfiguration ab.')


def require_consistent(cfg, recipients):
    """Every declared account belongs to exactly one mapped member, nothing else."""
    sender_contract.validate_destinations(recipients)
    require(all(cfg.get(key) == value for key, value in STATIC.items())
            and isinstance(cfg.get('base-url'), str)
            and re.fullmatch(base.DEVICE_ORIGIN_PATTERN, cfg['base-url']),
            'Broker-Konfiguration weicht vom geprüften Zustand ab.')
    names, access, tokens = [], [], []
    for member, target in recipients.items():
        sender, reader = member_names(member)
        names += [sender, reader]
        access += [f'{sender}:{target["topic"]}:wo', f'{reader}:{target["topic"]}:ro']
        tokens.append(f'{sender}:{target["token"]}:Familiengewebe')
    users = cfg.get('auth-users')
    require(isinstance(users, list) and all(isinstance(row, str) and re.fullmatch(
            r'[a-z0-9-]+:\$2[aby]\$\d{2}\$[./A-Za-z0-9]{53}:user', row) for row in users),
            'Unerwartetes Benutzerformat.')
    require(sorted(row.split(':')[0] for row in users) == sorted(names)
            and sorted(cfg.get('auth-access', [])) == sorted(access)
            and sorted(cfg.get('auth-tokens', [])) == sorted(tokens),
            'Konten, Rechte und Empfängermap passen nicht zusammen.')


def read_state(gid):
    before = base.checked_file(base.CONFIG, gid, 0o640), base.checked_file(base.MAP, base.ROOT_GID, 0o600)
    cfg = json.loads(before[0])
    recipients = json.loads(before[1], object_pairs_hook=sender_contract.unique_object)
    require_consistent(cfg, recipients)
    return before, cfg, recipients


def wait_quiet(*, timeout=200):
    """Restart the broker only between two delivery runs, 45 seconds apart.
    A reminder is reserved before it is sent; a restart in between would lose it."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        shown = dict(line.split('=', 1) for line in base.run(
            ['systemctl', 'show', CHANGES, '-p', 'ActiveState',
             '-p', 'InactiveEnterTimestampMonotonic']).stdout.splitlines() if '=' in line)
        idle = time.monotonic() - int(shown.get('InactiveEnterTimestampMonotonic') or 0) / 1e6
        timer = base.run(['systemctl', 'is-active', base.TIMER], check=False).stdout.strip()
        if shown.get('ActiveState') in ('inactive', 'failed') and (idle < 20 or timer == 'inactive'):
            return
        time.sleep(1)
    raise base.EnrollmentError('Kein ruhiges Zeitfenster zwischen zwei Zustellungen gefunden.')


def restart_broker():
    base.run(['systemctl', 'restart', 'ntfy.service'])
    base.wait_broker_ready()


def rollback(gid):
    """Restore both exact preimages; the journal stays until that is confirmed."""
    raw = json.loads(base.checked_file(journal_path(), base.ROOT_GID, 0o600))
    require(set(raw) == {'version', 'before', 'after_sha'} and raw['version'] == 1
            and len(raw['before']) == len(raw['after_sha']) == 2, 'Unbekannter Transaktionszustand.')
    before = [base64.b64decode(value, validate=True) for value in raw['before']]
    config, recipients = json.loads(before[0]), json.loads(before[1])
    require_consistent(config, recipients)
    files = [(base.CONFIG, gid, 0o640), (base.MAP, base.ROOT_GID, 0o600)]
    current = [base.checked_file(*entry) for entry in files]
    for data, old, new in zip(current, before, raw['after_sha'], strict=True):
        require(data == old or base.sha(data) == new, 'Dateien wurden außerhalb dieses Vorgangs geändert.')
    # The sender must stop using a new account before the broker forgets it.
    for index in (1, 0):
        if current[index] != before[index]:
            write(files[index][0], before[index], *files[index][1:])
    try:
        wait_quiet()
    except base.EnrollmentError:
        pass  # Restoring access matters more than one possibly lost reminder.
    restart_broker()
    require_accounts(recipients)
    require([base.checked_file(*entry) for entry in files] == before, 'Rücknahme nicht bestätigt.')
    base.remove_synced(journal_path())


def apply_change(gid, before, cfg, recipients, verify):
    require_consistent(cfg, recipients)
    after = base.encode(cfg), base.encode(recipients)
    require(not base.present(journal_path()), 'Offener Vorgang vorhanden.')
    require(read_state(gid)[0] == before, 'Zustand hat sich inzwischen geändert; nichts geschrieben.')
    write(journal_path(), base.encode({
        'version': 1, 'before': [base64.b64encode(data).decode() for data in before],
        'after_sha': [base.sha(data) for data in after]}), base.ROOT_GID, 0o600)
    try:
        withdrawn = set(json.loads(before[1])) - set(recipients)
        if withdrawn:
            write(base.MAP, after[1], base.ROOT_GID, 0o600)
        write(base.CONFIG, after[0], gid, 0o640)
        restart_broker()
        require_accounts(recipients)
        verify()
        if not withdrawn:
            write(base.MAP, after[1], base.ROOT_GID, 0o600)
        require(read_state(gid)[0] == after, 'Datei-Readback fehlgeschlagen.')
        sender_contract.verify_recipients(recipients)
        base.remove_synced(journal_path())
    except BaseException:
        if base.present(journal_path()):
            rollback(gid)
        raise


@contextmanager
def exclusive():
    """Short exclusive use only: backup and rollout wait for the same lock."""
    try:
        with base.deployment_lock():
            yield preflight()
    except BlockingIOError:
        raise base.EnrollmentError('Gerade läuft eine Sicherung oder ein Rollout. '
                                   'In einigen Minuten erneut versuchen.') from None


def commit(before, cfg, recipients, verify):
    print('Warte auf eine Pause zwischen zwei Zustellungen (bis zu drei Minuten) ...')
    wait_quiet()
    with exclusive() as gid:
        apply_change(gid, before, cfg, recipients, verify)


def active_members():
    """First recipient and the active members of that household."""
    anchor = base.checked_file(base.ROOT / 'briefing-member', base.ROOT_GID, 0o600).decode().strip()
    require(re.fullmatch(r'[1-9][0-9]{0,18}', anchor), 'Ungültige bestehende Mitgliedschafts-ID.')
    query = ('import json; from familiengewebe.planner.models import Membership; '
             f'home = Membership.objects.get(pk={int(anchor)}).household_id; '
             'rows = Membership.objects.filter(household_id=home, active=True, user__is_active=True); '
             'print("MEMBERS=" + json.dumps([[str(r.pk), r.user.first_name or r.user.username] '
             'for r in rows.select_related("user").order_by("pk")]))')
    result = base.run(['docker', 'compose', '--project-directory', str(base.APP), '-p', 'familiengewebe',
                       '--env-file', str(base.ROOT / 'runtime.env'), 'exec', '-T', 'app', 'python',
                       'manage.py', 'shell', '-c', query])
    lines = [line for line in result.stdout.splitlines() if line.startswith('MEMBERS=')]
    require(len(lines) == 1, 'Mitglieder nicht lesbar.')
    members = dict(json.loads(lines[0].removeprefix('MEMBERS=')))
    # An inactive first recipient must not block withdrawing someone else's access.
    require(all(re.fullmatch(r'[1-9][0-9]{0,18}', pk) for pk in members),
            'Mitglieder nicht bestätigt.')
    return anchor, members


def preflight():
    require(os.geteuid() == 0, 'Als root lokal ausführen.')
    for path in (Path('/etc'), base.ROOT, base.CONFIG.parent, Path('/opt'), base.APP, base.APP / 'deploy'):
        base.secure_directory(path)
    require(re.search(r'\b2\.38\.4\b', base.run(['ntfy', '--version']).stdout), 'Nicht geprüfte ntfy-Version.')
    require(not base.present(base.pending_path()) and not base.present(base.marker_stage_path()),
            'Offene Ersteinschreibung vorhanden.')
    return base.grp.getgrnam('ntfy').gr_gid


def choose(question, members):
    names = list(members.items())
    for number, (_, name) in enumerate(names, 1):
        # A display name must not smuggle terminal control sequences.
        print(f'  {number}: {"".join(ch for ch in name if ch.isprintable())}')
    answer = input(question + ' Nummer: ').strip()
    require(re.fullmatch(r'[0-9]{1,3}', answer) and 1 <= int(answer) <= len(names), 'Abgebrochen; nichts geändert.')
    return names[int(answer) - 1]


def confirm(question):
    return input(question + ' [ja/NEIN] ').strip() == 'ja'


def basic(user, password):
    return 'Basic ' + base64.b64encode(f'{user}:{password}'.encode()).decode()


def account_name(auth):
    code, body = base.get('/v1/account', auth)
    account = json.loads(body) if code == 200 else {}
    return account.get('username') if account.get('role') == 'user' else None


def verify_new(member, target, password, others):
    sender, reader = member_names(member)
    bearer, login = 'Bearer ' + target['token'], basic(reader, password)
    require(account_name(bearer) == sender and account_name(login) == reader, 'Neue Identität nicht bestätigt.')
    own = '/' + target['topic'] + '/auth'
    require(base.get(own, login)[0] == 200, 'Leserecht nicht bestätigt.')
    denied = [(own, bearer), (own, None)]
    for other in others.values():
        foreign = '/' + other['topic'] + '/auth'
        require(account_name('Bearer ' + other['token']) == other['username'], 'Bestehender Sender gestört.')
        denied += [(foreign, login), (foreign, bearer), (own, 'Bearer ' + other['token'])]
    require(all(base.get(path, auth)[0] in (401, 403) for path, auth in denied), 'Unerlaubtes Leserecht.')


def add(before, cfg, recipients):
    _, members = active_members()
    missing = {pk: name for pk, name in members.items() if pk not in recipients}
    if not missing:
        print('Alle aktiven Mitglieder haben bereits einen Zugang. Nichts geändert.')
        return
    print('Aktive Mitglieder ohne ntfy-Zugang:')
    member, name = choose('Wer wird eingeschrieben?', missing)
    print('Die eingeschriebene Person wählt das folgende Passwort selbst und tippt es verdeckt ein.')
    password = base.hidden_password('Neues ntfy-Lesepasswort (mind. 12 Zeichen, nirgends sonst benutzt): ')
    require(base.valid_reader_password(password),
            'Mindestens 12 Zeichen, höchstens 72 UTF-8-Bytes und keine Steuerzeichen.')
    require(password == base.hidden_password('Lesepasswort wiederholen: '), 'Passwörter stimmen nicht überein.')
    briefing = confirm('Auch täglich um 6 und 20 Uhr einen Überblick senden (nur Zahlen, über den privaten Kanal)?')
    print('Nach der Einschreibung kann sofort eine allgemeine Meldung über bereits vorgemerkte Änderungen kommen.')
    require(confirm('Jetzt einschreiben? Der ntfy-Dienst startet dabei einmal neu.'), 'Abgebrochen; nichts geändert.')
    sender, reader = member_names(member)
    token = base.run(['ntfy', 'token', 'generate']).stdout.strip()
    require(re.fullmatch(r'tk_[A-Za-z0-9]{29}', token), 'Tokenformat nicht bestätigt.')
    # Shortest accepted topic, hexadecimal: it has to be typed on a phone once.
    target = {'topic': 'fg-' + secrets.token_hex(15)[:29], 'username': sender, 'token': token}
    if briefing:
        target['briefing'] = True
    added = ([f'{sender}:{base.password_hash(secrets.token_urlsafe(36))}:user',
              f'{reader}:{base.password_hash(password)}:user'],
             [f'{sender}:{target["topic"]}:wo', f'{reader}:{target["topic"]}:ro'],
             [f'{sender}:{token}:Familiengewebe'])
    changed = cfg | {key: cfg[key] + rows for key, rows in zip(AUTH, added, strict=True)}
    commit(before, changed, recipients | {member: target},
           lambda: verify_new(member, target, password, recipients))
    print('\nEingeschrieben und geprüft. Nur in der ntfy-App der eingeschriebenen Person eintragen:')
    print('Server:  ', cfg['base-url'])
    print('Benutzer:', reader)
    print('Passwort: das eben selbst gewählte')
    print('Topic:   ', target['topic'])
    print('Danach dieses Fenster leeren und schließen. Bestehende Zugänge und Timer sind unverändert.')


def withdraw(before, cfg, recipients):
    anchor, members = active_members()
    names = {pk: members.get(pk, 'nicht mehr aktives Mitglied') for pk in recipients if pk != anchor}
    if not names:
        print('Kein zusätzlicher Zugang vorhanden. Nichts geändert.')
        return
    print('Zusätzliche ntfy-Zugänge (der erste Empfänger ist hier geschützt):')
    member, _ = choose('Welcher Zugang wird entfernt?', names)
    require(confirm('Zugang wirklich entfernen? Der ntfy-Dienst startet dabei einmal neu.'),
            'Abgebrochen; nichts geändert.')
    gone, mine = recipients[member], member_names(member)
    changed = cfg | {key: [row for row in cfg[key] if row.split(':')[0] not in mine] for key in AUTH}

    def verify():
        require(base.get('/v1/account', 'Bearer ' + gone['token'])[0] in (401, 403),
                'Entfernter Zugang ist noch gültig.')

    commit(before, changed, {pk: row for pk, row in recipients.items() if pk != member}, verify)
    print('Zugang entfernt und geprüft. Übrige Zugänge und Timer sind unverändert.')


def main(arguments):
    require(arguments in ([], ['--check'], ['--entfernen']), 'Unbekannter Aufruf.')
    require(os.geteuid() == 0, 'Lokale root-Autorität erforderlich.')
    check_only = arguments == ['--check']
    if not check_only:
        base.require_terminal()
    with exclusive() as gid:
        if not check_only:
            clear_stages()
        if base.present(journal_path()):
            require(not check_only, 'Unterbrochener Vorgang vorhanden; ohne --check aufrufen, um ihn zurückzunehmen.')
            rollback(gid)
            print('Unterbrochenen Vorgang zurückgenommen. Für eine Einschreibung erneut aufrufen.')
            return
        state = read_state(gid)
        require_accounts(state[2])
    if check_only:
        sender_contract.verify_recipients(state[2])
        missing = sum(pk not in state[2] for pk in active_members()[1])
        print(f'ntfy_member_enrollment_ready=true; enrolled={len(state[2])}; missing={missing}; mutation=false')
    else:
        # The lock is free while a person types; commit() compares the state again.
        (withdraw if arguments else add)(*state)


def interrupted(signum, frame):
    raise InterruptedError('Lokale Einschreibung unterbrochen.')


if __name__ == '__main__':
    os.umask(0o077)
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGHUP, interrupted)
    try:
        main(sys.argv[1:])
    except BaseException as error:
        # Only our own fixed texts; other errors may contain credentials or topics.
        print(str(error) if isinstance(error, base.EnrollmentError) else 'Lokaler Befehls-, Datei- oder Verbindungsfehler.',
              file=sys.stderr)
        print('Abgebrochen. Ein begonnener Vorgang wurde zurückgenommen oder wird es beim nächsten Aufruf.', file=sys.stderr)
        sys.exit(1)
