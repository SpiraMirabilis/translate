"""Site-wide and book forums. Posts share the comments moderation lifecycle."""
from collections import defaultdict
from typing import Literal

Category = Literal["general", "requests", "site-issues"]


def install_book_forums(conn, cursor, backend, logger):
    from db.migrations import add_column_if_missing

    add_column_if_missing(
        conn, cursor, backend, 'discussion_topics', 'book_id',
        'ALTER TABLE discussion_topics ADD COLUMN book_id INTEGER REFERENCES books(id) ON DELETE CASCADE',
        'ALTER TABLE discussion_topics ADD COLUMN book_id INTEGER, '
        'ADD FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE',
    )
    if backend.name == 'sqlite':
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_forum_book ON discussion_topics(book_id)')


def migrate_book_comments(conn, cursor, backend, logger):
    """Move each chapter-zero tree in place, preserving post IDs and moderation."""
    if backend.name == 'sqlite' and not conn.in_transaction:
        cursor.execute('BEGIN IMMEDIATE')
    lock = ' FOR UPDATE' if backend.name == 'mysql' else ''
    cursor.execute("""SELECT id, book_id, parent_id, body, created_at, status FROM comments
                      WHERE chapter_number=0 AND topic_id IS NULL ORDER BY id""" + lock)
    # Older replies may have a parent but no cached root_id or depth.
    children = defaultdict(list)
    openings = []
    for post, book, parent, body, created, status in cursor.fetchall():
        if parent is None:
            openings.append((post, book, body, created, status))
        else:
            children[parent].append(post)
    for opening, book, body, created, status in openings:
        title = 'Book discussion'
        if status == 'approved':
            excerpt = ' '.join(body.split()).strip('\u200b ')
            if excerpt:
                title = excerpt if len(excerpt) <= 120 else excerpt[:119].rstrip() + '…'
        cursor.execute("""INSERT INTO discussion_topics
                          (title, category, book_id, opening_id, created_at)
                          VALUES (?, 'book', ?, ?, ?)""", (title, book, opening, created))
        topic = cursor.lastrowid
        cursor.executemany("""UPDATE comments SET topic_id=?, book_id=NULL, chapter_number=NULL,
                              root_id=?, depth=? WHERE id=? AND book_id=? AND chapter_number=0""",
                           [(topic, opening if depth else None, depth, post, book)
                            for post, depth in _walk(children, [opening])])
    cursor.execute('SELECT id FROM comments WHERE chapter_number=0 LIMIT 1')
    if cursor.fetchone():
        raise ValueError('Unassigned book comments remain after forum migration')


def install_discussions(conn, cursor, backend, logger):
    from db.migrations import add_column_if_missing

    sqlite = backend.name == "sqlite"
    auto = "AUTOINCREMENT" if sqlite else "AUTO_INCREMENT"
    engine = "" if sqlite else " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS discussion_topics (
        id INTEGER PRIMARY KEY {auto}, title VARCHAR(120) NOT NULL,
        category VARCHAR(24) NOT NULL DEFAULT 'general', opening_id INTEGER UNIQUE, pinned INTEGER NOT NULL DEFAULT 0,
        locked INTEGER NOT NULL DEFAULT 0, created_at VARCHAR(50) NOT NULL
    ){engine}""")
    if sqlite:
        if not conn.in_transaction:
            cursor.execute("BEGIN IMMEDIATE")
        cursor.execute("PRAGMA table_info(comments)")
        columns = cursor.fetchall()
        if any(c[1] == 'book_id' and c[3] for c in columns):
            # Preserve existing columns, including notify_replies, and all indexes.
            import re
            cursor.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='comments'")
            ddl = cursor.fetchone()[0]
            ddl = re.sub(r'(book_id|chapter_number)\s+INTEGER\s+NOT NULL', r'\1 INTEGER', ddl, flags=re.I)
            cursor.execute("SELECT sql FROM sqlite_master WHERE tbl_name='comments' AND type IN ('index','trigger') AND sql IS NOT NULL")
            indexes = cursor.fetchall()
            cursor.execute("SELECT seq FROM sqlite_sequence WHERE name='comments'")
            seq = cursor.fetchone()
            cursor.execute("ALTER TABLE comments RENAME TO old_discussion_comments")
            cursor.execute(ddl)
            cursor.execute("INSERT INTO comments SELECT * FROM old_discussion_comments")
            cursor.execute("DROP TABLE old_discussion_comments")
            for (sql,) in indexes:
                cursor.execute(sql)
            if seq:
                cursor.execute("UPDATE sqlite_sequence SET seq=? WHERE name='comments'", seq)
    else:
        cursor.execute("ALTER TABLE comments MODIFY book_id INTEGER NULL, MODIFY chapter_number INTEGER NULL")
    for table in ('comments', 'commenters'):
        add_column_if_missing(conn, cursor, backend, table, 'account_id',
                              f'ALTER TABLE {table} ADD COLUMN account_id INTEGER')
    add_column_if_missing(conn, cursor, backend, 'comments', 'topic_id',
                          'ALTER TABLE comments ADD COLUMN topic_id INTEGER REFERENCES discussion_topics(id)',
                          'ALTER TABLE comments ADD COLUMN topic_id INTEGER, ADD FOREIGN KEY(topic_id) REFERENCES discussion_topics(id)')
    add_column_if_missing(conn, cursor, backend, 'comments', 'edit_version',
                          'ALTER TABLE comments ADD COLUMN edit_version INTEGER NOT NULL DEFAULT 0')
    try:
        cursor.execute("CREATE INDEX idx_discussion_posts ON comments(topic_id, id)")
    except Exception as exc:
        if not any(msg in str(exc).lower() for msg in ('already exists', 'duplicate key name')):
            raise


def _tree(rows):
    children = defaultdict(list)
    for row in rows:
        children[row['parent_id']].append(row['id'])
    return children


def _walk(children, roots):
    stack = [(i, 0) for i in reversed(roots)]
    while stack:
        node, depth = stack.pop()
        yield node, depth
        stack.extend((i, depth + 1) for i in reversed(children[node]))


class DiscussionsRepo:
    # A book forum exists implicitly, even before its first topic. Hiding the
    # book or disabling comments also hides its topics from the combined feed.
    _forum_visible = '(t.book_id IS NULL OR (b.is_public=1 AND b.comments_enabled=1))'

    def get_forum_book(self, book_id):
        with self._conn() as conn:
            cur = conn.cursor()
            cur.execute('SELECT id,title FROM books WHERE id=? AND is_public=1 AND comments_enabled=1',
                        (book_id,))
            return self._row_to_dict(cur, cur.fetchone())

    def _board_cursor(self, conn, write=False):
        if self.backend.name == 'sqlite':
            conn.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        return conn.cursor()

    def _topic(self, cur, topic_id, *, lock=False):
        suffix = ' FOR UPDATE' if lock and self.backend.name == 'mysql' else ''
        cur.execute(f'''SELECT t.*, b.title AS book_title, c.status, c.commenter_uuid
                        FROM discussion_topics t JOIN comments c ON c.id=t.opening_id
                        LEFT JOIN books b ON b.id=t.book_id
                        WHERE t.id=? AND {self._forum_visible}''' + suffix, (topic_id,))
        return self._row_to_dict(cur, cur.fetchone())

    def get_topic(self, topic_id):
        with self._conn() as conn:
            return self._topic(conn.cursor(), topic_id)

    def _start_topic(self, cur, title, now, category, book_id=None):
        if book_id is not None:
            cur.execute('SELECT id FROM books WHERE id=? AND is_public=1 AND comments_enabled=1',
                        (book_id,))
            if not cur.fetchone():
                raise ValueError('Book forum unavailable.')
            category = 'book'
        cur.execute('INSERT INTO discussion_topics (title,created_at,category,book_id) VALUES (?,?,?,?)',
                    (title, now, category, book_id))
        return cur.lastrowid

    def _reply_parent(self, cur, topic_id, parent_id, uuid):
        topic = self._topic(cur, topic_id, lock=True)
        if not topic or not self._visible_opening(topic, uuid):
            raise ValueError('Topic unavailable.')
        if topic['locked']:
            raise ValueError('Topic is locked.')
        parent_id = parent_id or topic['opening_id']
        cur.execute('SELECT * FROM comments WHERE id=? AND topic_id=?', (parent_id, topic_id))
        parent = self._row_to_dict(cur, cur.fetchone())
        if not parent or not (parent['status'] == 'approved' or (
                parent['status'] == 'pending' and parent['commenter_uuid'] == uuid)):
            raise ValueError('Reply target unavailable.')
        if parent['depth'] >= self.COMMENT_DEPTH_CAP:
            raise ValueError('Maximum reply depth reached.')
        return parent_id, parent['depth'] + 1, topic['opening_id']

    @staticmethod
    def _visible_opening(topic, viewer):
        return topic['status'] in ('approved', 'deleted') or topic['commenter_uuid'] == viewer

    def list_topics(self, viewer, page, category=None, book_id=None):
        # Exclude tombstones from activity and counts. Post IDs break same-second ties.
        with self._conn() as conn:
            cur = conn.cursor()
            cur.execute(f"""SELECT t.*, b.title AS book_title, o.status, o.display_name, o.email, o.author_role,
                    a.posts - CASE WHEN o.status='deleted' THEN 0 ELSE 1 END AS replies,
                    a.last_id, last_post.created_at AS activity
                FROM discussion_topics t JOIN comments o ON o.id=t.opening_id
                LEFT JOIN books b ON b.id=t.book_id
                JOIN (SELECT topic_id, COUNT(*) AS posts, MAX(id) AS last_id FROM comments
                      WHERE topic_id IS NOT NULL AND (status='approved' OR
                          (status IN ('pending','blocked') AND commenter_uuid=?))
                      GROUP BY topic_id) a ON a.topic_id=t.id
                JOIN comments last_post ON last_post.id=a.last_id
                WHERE (o.status IN ('approved','deleted') OR o.commenter_uuid=?)
                  AND {self._forum_visible}
                  AND (? IS NULL OR t.book_id=?)
                  AND (? IS NULL OR t.category=?)
                ORDER BY t.pinned DESC, a.last_id DESC LIMIT 26 OFFSET ?""",
                        (viewer, viewer, book_id, book_id, category, category, (page - 1) * 25))
            return [self._row_to_dict(cur, row) for row in cur.fetchall()]

    def read_topic(self, topic_id, viewer, page, post):
        with self._conn() as conn:
            cur = self._board_cursor(conn)
            topic = self._topic(cur, topic_id)
            if not topic or not self._visible_opening(topic, viewer):
                return None
            # Paginate in tree order. Fetch bodies only for this page and its ancestors.
            cur.execute("""SELECT id,parent_id,status FROM comments WHERE topic_id=?
                           AND (status IN ('approved','deleted') OR commenter_uuid=?) ORDER BY id""",
                        (topic_id, viewer))
            rows = [self._row_to_dict(cur, row) for row in cur.fetchall()]
            if not any(r['status'] != 'deleted' for r in rows):
                return None
            opening = topic['opening_id']
            parents = {r['id']: r['parent_id'] for r in rows}
            roots = [i for i, p in parents.items() if p not in parents]
            ordered = [i for i, _ in _walk(_tree(rows), roots) if i != opening]
            if post and post != opening:
                if post not in parents:
                    return None
                page = ordered.index(post) // 50 + 1
            pages = max(1, (len(ordered) + 49) // 50)
            page = min(page, pages)
            selected = {opening}
            for i in ordered[(page - 1)*50:page*50]:
                while i in parents and i not in selected:
                    selected.add(i)
                    i = parents[i]
            marks = ','.join('?' for _ in selected)
            cur.execute(f'SELECT * FROM comments WHERE id IN ({marks}) ORDER BY id', tuple(selected))
            posts = [self._row_to_dict(cur, row) for row in cur.fetchall()]
            # Ancestors can appear again on later pages. Link to their original page.
            post_pages = {pid: i // 50 + 1 for i, pid in enumerate(ordered) if pid in selected}
            for row in posts:
                row["page"] = post_pages.get(row["id"], 1)
                if row['parent_id'] not in parents:
                    row['parent_id'] = None
            return topic, posts, page, pages

    def moderate_topic(self, topic_id, *, pinned=None, locked=None, category=None):
        with self._conn() as conn:
            cur = self._board_cursor(conn, write=True)
            topic = self._topic(cur, topic_id, lock=True)
            if not topic:
                raise ValueError('Topic unavailable.')
            if category:
                if topic['book_id'] is not None:
                    raise ValueError('Book forums do not use site categories.')
                cur.execute('UPDATE discussion_topics SET category=? WHERE id=?', (category, topic_id))
            for field, value in [('pinned', pinned), ('locked', locked)]:
                if value is not None:
                    cur.execute(f'UPDATE discussion_topics SET {field}=? WHERE id=?', (int(value), topic_id))

    def relocate_reply(self, source, post, *, destination=None, title=None):
        """Move an intact subtree. A split promotes the selected reply to opening post."""
        if destination == source or bool(destination) == bool(title):
            raise ValueError('Choose another topic or a new title.')
        with self._conn() as conn:
            cur = self._board_cursor(conn, write=True)
            topics = {i: self._topic(cur, i, lock=True) for i in sorted(filter(None, [source, destination]))}
            if not all(topics.values()) or topics[source]['opening_id'] == post:
                raise ValueError('Choose a reply in an existing topic.')
            cur.execute('SELECT id,parent_id,created_at FROM comments WHERE topic_id=? ORDER BY id', (source,))
            rows = [self._row_to_dict(cur, row) for row in cur.fetchall()]
            node = next((r for r in rows if r['id'] == post), None)
            if not node:
                raise ValueError('Reply unavailable.')
            if title:
                destination = self._start_topic(cur, title, node['created_at'], topics[source]['category'],
                                                topics[source]['book_id'])
                cur.execute('UPDATE discussion_topics SET opening_id=? WHERE id=?', (post, destination))
                parent = None
            else:
                parent = topics[destination]['opening_id']
            cur.execute('UPDATE comments SET parent_id=? WHERE id=?', (parent, post))
            for i, depth in _walk(_tree(rows), [post]):
                root = parent or (post if depth else None)
                cur.execute('UPDATE comments SET topic_id=?, root_id=?, depth=? WHERE id=?',
                            (destination, root, depth + int(bool(parent)), i))
            return destination
