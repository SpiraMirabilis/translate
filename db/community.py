"""Public community accounts and revocable sessions, independent of site administration."""
import hashlib
import secrets
import time
import unicodedata

SESSION_SECONDS = 14 * 86400


class ReservedDisplayName(ValueError):
    pass


def _name_key(name):
    # Match the spelling readers see, ignoring case, width and invisible formatting.
    text = ''.join(c for c in name if unicodedata.category(c) != 'Cf')
    return ' '.join(unicodedata.normalize('NFKC', text).casefold().split())


def install_community(conn, cursor, backend, logger):
    from db.migrations import add_column_if_missing

    sqlite = backend.name == 'sqlite'
    auto = 'AUTOINCREMENT' if sqlite else 'AUTO_INCREMENT'
    engine = '' if sqlite else ' ENGINE=InnoDB DEFAULT CHARSET=utf8mb4'
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS community_accounts (
        id INTEGER PRIMARY KEY {auto}, display_name VARCHAR(40) NOT NULL,
        email VARCHAR(255) NOT NULL UNIQUE, account_role VARCHAR(20) NOT NULL,
        key_hash CHAR(64) UNIQUE, created_at VARCHAR(50) NOT NULL
    ){engine}""")
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS community_sessions (
        token_hash CHAR(64) PRIMARY KEY, account_id INTEGER NOT NULL,
        expires_at BIGINT NOT NULL,
        FOREIGN KEY(account_id) REFERENCES community_accounts(id) ON DELETE CASCADE
    ){engine}""")
    add_column_if_missing(conn, cursor, backend, 'comments', 'author_role',
                          'ALTER TABLE comments ADD COLUMN author_role VARCHAR(20)')


def _digest(token):
    # Only for server-generated 256-bit random tokens, never human passwords.
    return hashlib.sha256(token.encode()).hexdigest()


class CommunityRepo:
    def check_display_name(self, cur, name, account_id=None, *, provisioning=False):
        key = _name_key(name)
        if not key:
            raise ValueError('A visible display name is required.')
        # Compare the small moderator roster in Python for identical SQLite/MySQL
        # behavior. Disabled accounts retain their names and historical badges.
        lock = ' FOR UPDATE' if provisioning and self.backend.name == 'mysql' else ''
        cur.execute("SELECT id,display_name FROM community_accounts WHERE account_role='moderator'" + lock)
        for owner, reserved in cur.fetchall():
            if owner != account_id and _name_key(reserved) == key:
                raise ReservedDisplayName('That display name is reserved for a moderator. Choose another name.')

    def moderators(self):
        with self._conn() as conn:
            cur = conn.cursor()
            cur.execute("""SELECT id,display_name,email,key_hash IS NOT NULL AS active
                           FROM community_accounts WHERE account_role='moderator' ORDER BY id""")
            return [self._row_to_dict(cur, r) for r in cur.fetchall()]

    def provision_moderator(self, name, email):
        key = secrets.token_urlsafe(32)
        with self._conn() as conn:
            cur = self._board_cursor(conn, write=True)
            self.check_display_name(cur, name, provisioning=True)
            try:
                cur.execute("""INSERT INTO community_accounts
                            (display_name,email,account_role,key_hash,created_at)
                            VALUES (?,?,'moderator',?,?)""", (name, email, _digest(key), self._now()))
            except Exception as exc:
                if 'unique' in str(exc).lower() or 'duplicate' in str(exc).lower():
                    raise ValueError('That email is already in use.') from exc
                raise
            return cur.lastrowid, key

    def change_moderator_key(self, account_id, active):
        key = secrets.token_urlsafe(32) if active else None
        with self._conn() as conn:
            cur = self._board_cursor(conn, write=True)
            cur.execute("""UPDATE community_accounts SET key_hash=?
                           WHERE id=? AND account_role='moderator'""",
                        (_digest(key) if key else None, account_id))
            if not cur.rowcount:
                raise ValueError('Moderator unavailable.')
            cur.execute('DELETE FROM community_sessions WHERE account_id=?', (account_id,))
        return key

    def community_login(self, key):
        token = secrets.token_urlsafe(32)
        with self._conn() as conn:
            cur = self._board_cursor(conn, write=True)
            lock = ' FOR UPDATE' if self.backend.name == 'mysql' else ''
            cur.execute('SELECT id FROM community_accounts WHERE key_hash=?' + lock, (_digest(key),))
            account = cur.fetchone()
            if not account:
                return None
            now = int(time.time())
            cur.execute('DELETE FROM community_sessions WHERE expires_at<=?', (now,))
            cur.execute('INSERT INTO community_sessions (account_id,token_hash,expires_at) VALUES (?,?,?)',
                        (account[0], _digest(token), now + SESSION_SECONDS))
        return token

    def community_account(self, token):
        if not token:
            return None
        with self._conn() as conn:
            cur = conn.cursor()
            cur.execute("""SELECT a.id,a.display_name,a.email,a.account_role
                           FROM community_sessions s JOIN community_accounts a ON a.id=s.account_id
                           WHERE s.token_hash=? AND s.expires_at>? AND a.key_hash IS NOT NULL""",
                        (_digest(token), int(time.time())))
            return self._row_to_dict(cur, cur.fetchone())

    def community_logout(self, token):
        with self._conn() as conn:
            conn.cursor().execute('DELETE FROM community_sessions WHERE token_hash=?', (_digest(token),))
