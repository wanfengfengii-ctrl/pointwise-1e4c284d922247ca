from dataclasses import dataclass

from desk.store import DeskStore
from museum import Problem, text, write

LOCK_POLICIES = ('prepare', 'deliver')


@dataclass(frozen=True)
class DeliveryReceipt:
    operation_id: str
    shift_id: str
    question_id: str
    desk_id: str
    accept_id: str
    sequence: int
    original_reply: str | None
    followup_id: str | None
    followup_reply: str | None

    def data(self):
        return {
            'operation_id': self.operation_id,
            'shift_id': self.shift_id,
            'question_id': self.question_id,
            'desk_id': self.desk_id,
            'accept_id': self.accept_id,
            'sequence': self.sequence,
            'original_reply': self.original_reply,
            'followup_id': self.followup_id,
            'followup_reply': self.followup_reply,
        }


class DeskDiscussionStore(DeskStore):
    """
    The desk owns the authoritative delivery ledger. Its records survive while
    the operations side is stopped, so a prepared desk can keep delivering.
    """

    def initialize(self):
        super().initialize()
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS discussions (
                shift_id TEXT NOT NULL,
                question_id TEXT NOT NULL,
                desk_id TEXT NOT NULL,
                accept_id TEXT NOT NULL,
                lock_policy TEXT NOT NULL CHECK (lock_policy IN ('prepare', 'deliver')),
                prepared INTEGER NOT NULL DEFAULT 0,
                followup_id TEXT,
                followup_text TEXT,
                followup_mode TEXT,
                PRIMARY KEY (shift_id, question_id)
            );
            CREATE TABLE IF NOT EXISTS discussion_deliveries (
                operation_id TEXT PRIMARY KEY,
                shift_id TEXT NOT NULL,
                question_id TEXT NOT NULL,
                desk_id TEXT NOT NULL,
                accept_id TEXT NOT NULL,
                sequence INTEGER NOT NULL,
                original_reply TEXT,
                followup_id TEXT,
                followup_reply TEXT,
                UNIQUE (shift_id, question_id, sequence)
            );
        ''')

    def get(self, shift_id, question_id):
        row = self.db.execute('SELECT * FROM discussions WHERE shift_id = ? AND question_id = ?',
                              (shift_id, question_id)).fetchone()
        return dict(row) if row else None

    def get_delivery(self, operation_id):
        row = self.db.execute('SELECT * FROM discussion_deliveries WHERE operation_id = ?',
                              (operation_id,)).fetchone()
        return dict(row) if row else None

    def list_deliveries(self, shift_id, question_id):
        rows = self.db.execute('''
            SELECT * FROM discussion_deliveries
            WHERE shift_id = ? AND question_id = ? ORDER BY sequence
        ''', (shift_id, question_id))
        return [dict(row) for row in rows]

    def next_sequence(self, shift_id, question_id):
        row = self.db.execute('''
            SELECT COALESCE(MAX(sequence), 0) FROM discussion_deliveries
            WHERE shift_id = ? AND question_id = ?
        ''', (shift_id, question_id)).fetchone()
        return row[0] + 1


def _require_text(value, field):
    return text(value, field)


def open_discussion(store, shift_id, question_id, accept_id, lock_policy):
    text(shift_id, 'shift_id')
    text(question_id, 'question_id')
    text(accept_id, 'accept_id')
    if lock_policy not in LOCK_POLICIES:
        raise Problem('invalid', 'lock_policy must be prepare or deliver')
    receipt = store.get_acceptance(accept_id)
    if receipt is None:
        raise Problem('not_found', 'formal accept receipt is unknown')
    if (receipt['shift_id'], receipt['question_id'], receipt['desk_id']) != (
            shift_id, question_id, store.desk_id):
        raise Problem('conflict', 'accept receipt does not belong to this question on this desk')
    with write(store.db):
        previous = store.get(shift_id, question_id)
        if previous is not None:
            if (previous['desk_id'], previous['accept_id'], previous['lock_policy']) != (
                    store.desk_id, accept_id, lock_policy):
                raise Problem('conflict', 'discussion is already open with different terms')
            return previous
        store.db.execute('''
            INSERT INTO discussions (shift_id, question_id, desk_id, accept_id, lock_policy)
            VALUES (?, ?, ?, ?, ?)
        ''', (shift_id, question_id, store.desk_id, accept_id, lock_policy))
        return store.get(shift_id, question_id)


def prepare_discussion(store, shift_id, question_id):
    text(shift_id, 'shift_id')
    text(question_id, 'question_id')
    with write(store.db):
        previous = store.get(shift_id, question_id)
        if previous is None:
            raise Problem('not_found', 'discussion is not open on this desk')
        store.db.execute('UPDATE discussions SET prepared = 1 WHERE shift_id = ? AND question_id = ?',
                         (shift_id, question_id))
        return store.get(shift_id, question_id)


def register_followup(store, shift_id, question_id, followup_id, followup_text):
    text(shift_id, 'shift_id')
    text(question_id, 'question_id')
    _require_text(followup_id, 'followup_id')
    _require_text(followup_text, 'followup_text')
    with write(store.db):
        previous = store.get(shift_id, question_id)
        if previous is None:
            raise Problem('not_found', 'discussion is not open on this desk')
        if previous['followup_id'] is not None:
            if (previous['followup_id'], previous['followup_text']) != (followup_id, followup_text):
                raise Problem('conflict', 'a different follow-up is already registered')
            return {'shift_id': shift_id, 'question_id': question_id, 'followup_id': followup_id,
                    'followup_mode': previous['followup_mode']}
        # Attribution is fixed the moment the follow-up reaches the desk.
        locked = previous['prepared'] if previous['lock_policy'] == 'prepare' else bool(
            store.list_deliveries(shift_id, question_id))
        mode = 'separate' if locked else 'merged'
        store.db.execute('''
            UPDATE discussions SET followup_id = ?, followup_text = ?, followup_mode = ?
            WHERE shift_id = ? AND question_id = ?
        ''', (followup_id, followup_text, mode, shift_id, question_id))
        return {'shift_id': shift_id, 'question_id': question_id, 'followup_id': followup_id,
                'followup_mode': mode}


def _match_delivery_replay(store, operation_id, shift_id, question_id, action,
                           original_reply, followup_reply):
    previous = store.get_delivery(operation_id)
    if previous is None:
        return None
    expected = {
        'shift_id': shift_id,
        'question_id': question_id,
        'desk_id': store.desk_id,
        'original_reply': original_reply if action == 'original' else None,
        'followup_reply': followup_reply,
    }
    if {key: previous[key] for key in expected} != expected:
        raise Problem('conflict', 'delivery operation has different parameters')
    return DeliveryReceipt(**previous).data()


def deliver(store, shift_id, question_id, operation_id, action, original_reply=None,
            followup_reply=None):
    text(shift_id, 'shift_id')
    text(question_id, 'question_id')
    text(operation_id, 'operation_id')
    if action not in ('original', 'followup'):
        raise Problem('invalid', 'action must be original or followup')
    if action == 'original':
        _require_text(original_reply, 'original_reply')
        if followup_reply is not None:
            _require_text(followup_reply, 'followup_reply')
    else:
        if original_reply is not None:
            raise Problem('invalid', 'a follow-up delivery carries no original reply')
        _require_text(followup_reply, 'followup_reply')

    with write(store.db):
        state = store.get(shift_id, question_id)
        if state is None:
            raise Problem('not_found', 'discussion is not open on this desk')
        replay = _match_delivery_replay(store, operation_id, shift_id, question_id, action,
                                        original_reply, followup_reply)
        if replay is not None:
            return replay

        history = store.list_deliveries(shift_id, question_id)
        has_original = any(row['original_reply'] is not None for row in history)
        has_followup = any(row['followup_reply'] is not None for row in history)
        followup = state['followup_id'] is not None

        if action == 'original':
            if has_original:
                raise Problem('conflict', 'the original reply was already delivered')
            if not followup and followup_reply is not None:
                raise Problem('conflict', 'this delivery has no right to a follow-up reply')
            if followup and state['followup_mode'] == 'merged':
                if followup_reply is None:
                    raise Problem('conflict', 'the registered follow-up must be delivered together')
            elif followup_reply is not None:
                raise Problem('conflict', 'this delivery has no right to the follow-up reply')
            receipt = DeliveryReceipt(
                operation_id, shift_id, question_id, store.desk_id, state['accept_id'],
                store.next_sequence(shift_id, question_id), original_reply,
                state['followup_id'] if followup_reply is not None else None,
                followup_reply,
            )
        else:
            if not has_original:
                raise Problem('conflict', 'the follow-up cannot be delivered before the original')
            if not followup:
                raise Problem('conflict', 'no follow-up is registered for this question')
            if state['followup_mode'] != 'separate':
                raise Problem('conflict', 'this follow-up is bound to the original delivery')
            if has_followup:
                raise Problem('conflict', 'the follow-up reply was already delivered')
            receipt = DeliveryReceipt(
                operation_id, shift_id, question_id, store.desk_id, state['accept_id'],
                store.next_sequence(shift_id, question_id), None,
                state['followup_id'], followup_reply,
            )

        store.db.execute('''
            INSERT INTO discussion_deliveries
            (operation_id, shift_id, question_id, desk_id, accept_id, sequence,
             original_reply, followup_id, followup_reply)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (receipt.operation_id, receipt.shift_id, receipt.question_id, receipt.desk_id,
              receipt.accept_id, receipt.sequence, receipt.original_reply,
              receipt.followup_id, receipt.followup_reply))
        return receipt.data()


def read_discussion(store, shift_id, question_id):
    text(shift_id, 'shift_id')
    text(question_id, 'question_id')
    state = store.get(shift_id, question_id)
    if state is None:
        raise Problem('not_found', 'discussion is not open on this desk')
    return {
        'shift_id': shift_id,
        'question_id': question_id,
        'prepared': bool(state['prepared']),
        'lock_policy': state['lock_policy'],
        'followup_id': state['followup_id'],
        'followup_mode': state['followup_mode'] or ('none' if state['followup_id'] is None else 'pending'),
        'receipts': [DeliveryReceipt(**row).data()
                     for row in store.list_deliveries(shift_id, question_id)],
    }
