import json

from museum import Problem, pack


class DiscussionStore:
    """Operations-side record of the one discussion allowed per original question.

    The desk keeps the authoritative delivery ledger; this side keeps the shared
    operation-number space (one space per handling endpoint), the registered
    follow-up attribution and the fixed answer once it is complete.
    """

    def __init__(self, db):
        self.db = db

    def initialize(self):
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS discussions (
                shift_id TEXT NOT NULL,
                question_id TEXT NOT NULL,
                desk_id TEXT NOT NULL,
                accept_id TEXT NOT NULL,
                lock_policy TEXT NOT NULL,
                prepared INTEGER NOT NULL DEFAULT 0,
                followup_id TEXT,
                followup_text TEXT,
                followup_mode TEXT,
                finish_operation_id TEXT,
                finished INTEGER NOT NULL DEFAULT 0,
                result TEXT,
                PRIMARY KEY (shift_id, question_id)
            );
            CREATE TABLE IF NOT EXISTS discussion_ops (
                kind TEXT NOT NULL,
                operation_id TEXT NOT NULL,
                shift_id TEXT NOT NULL,
                question_id TEXT NOT NULL,
                params TEXT NOT NULL,
                result TEXT,
                PRIMARY KEY (kind, operation_id)
            );
        ''')

    def get(self, shift_id, question_id):
        row = self.db.execute('SELECT * FROM discussions WHERE shift_id = ? AND question_id = ?',
                              (shift_id, question_id)).fetchone()
        return dict(row) if row else None

    def exists(self, shift_id, question_id):
        return self.db.execute('SELECT 1 FROM discussions WHERE shift_id = ? AND question_id = ?',
                               (shift_id, question_id)).fetchone() is not None

    def create(self, shift_id, question_id, desk_id, accept_id, lock_policy):
        self.db.execute('''
            INSERT INTO discussions (shift_id, question_id, desk_id, accept_id, lock_policy)
            VALUES (?, ?, ?, ?, ?)
        ''', (shift_id, question_id, desk_id, accept_id, lock_policy))
        return self.get(shift_id, question_id)

    def mark_prepared(self, shift_id, question_id):
        self.db.execute('UPDATE discussions SET prepared = 1 WHERE shift_id = ? AND question_id = ?',
                        (shift_id, question_id))

    def set_followup(self, shift_id, question_id, followup_id, followup_text):
        self.db.execute('''
            UPDATE discussions SET followup_id = ?, followup_text = ?, followup_mode = NULL
            WHERE shift_id = ? AND question_id = ?
        ''', (followup_id, followup_text, shift_id, question_id))

    def set_followup_mode(self, shift_id, question_id, mode):
        self.db.execute('UPDATE discussions SET followup_mode = ? WHERE shift_id = ? AND question_id = ?',
                        (mode, shift_id, question_id))

    def save_finish(self, shift_id, question_id, operation_id, result):
        self.db.execute('''
            UPDATE discussions SET finished = 1, finish_operation_id = ?, result = ?
            WHERE shift_id = ? AND question_id = ?
        ''', (operation_id, pack(result), shift_id, question_id))

    def finished_result(self, shift_id, question_id):
        row = self.get(shift_id, question_id)
        if row is None or not row['finished']:
            return None
        return json.loads(row['result'])

    def finished_questions(self, shift_id):
        rows = self.db.execute('SELECT question_id FROM discussions WHERE shift_id = ? AND finished = 1',
                               (shift_id,))
        return {row['question_id'] for row in rows}

    def get_op(self, kind, operation_id):
        row = self.db.execute('SELECT * FROM discussion_ops WHERE kind = ? AND operation_id = ?',
                              (kind, operation_id)).fetchone()
        return dict(row) if row else None

    def replay_op(self, kind, operation_id, shift_id, question_id, params):
        """Return a stored result, None to continue, or raise on a reused number."""
        row = self.get_op(kind, operation_id)
        if row is None:
            return None
        if (row['shift_id'], row['question_id'], row['params']) != (shift_id, question_id, params):
            raise Problem('conflict', 'discussion operation has different parameters')
        return json.loads(row['result']) if row['result'] is not None else None

    def reserve_op(self, kind, operation_id, shift_id, question_id, params):
        row = self.get_op(kind, operation_id)
        if row is not None:
            if (row['shift_id'], row['question_id'], row['params']) != (shift_id, question_id, params):
                raise Problem('conflict', 'discussion operation has different parameters')
            return row
        self.db.execute('''
            INSERT INTO discussion_ops (kind, operation_id, shift_id, question_id, params)
            VALUES (?, ?, ?, ?, ?)
        ''', (kind, operation_id, shift_id, question_id, params))
        return self.get_op(kind, operation_id)

    def save_op_result(self, kind, operation_id, result):
        self.db.execute('UPDATE discussion_ops SET result = ? WHERE kind = ? AND operation_id = ?',
                        (pack(result), kind, operation_id))
