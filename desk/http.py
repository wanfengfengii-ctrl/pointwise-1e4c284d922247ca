from dataclasses import asdict

from desk.acceptance import accept_transfer
from desk.discussion import (DeskDiscussionStore, deliver, open_discussion, prepare_discussion,
                             read_discussion, register_followup)
from desk.receipts import get_accept_receipt, list_desk_receipts
from desk.sealing import read_sealed_outcome, seal_desk
from desk.store import DeskStore
from museum import JsonClient, Problem, connect, serve_json, text
from shift.roster import build_roster, require_member


class DeskHttpClient(JsonClient):
    def accept(self, shift_id, transfer_id, operation_id):
        return self.post('/accept', shift_id=shift_id, transfer_id=transfer_id, operation_id=operation_id)

    def seal(self, shift_id, operation_id):
        return self.post('/seal', shift_id=shift_id, operation_id=operation_id)

    def get_receipt(self, operation_id):
        return self.post('/receipt', operation_id=operation_id)

    def list_receipts(self, shift_id):
        return self.post('/receipts', shift_id=shift_id)

    def get_sealed_outcome(self, shift_id):
        return self.post('/sealed', shift_id=shift_id)

    def open_discussion(self, shift_id, question_id, accept_id, lock_policy):
        return self.post('/discussion/open', shift_id=shift_id, question_id=question_id,
                         accept_id=accept_id, lock_policy=lock_policy)

    def prepare_discussion(self, shift_id, question_id):
        return self.post('/discussion/prepare', shift_id=shift_id, question_id=question_id)

    def register_followup(self, shift_id, question_id, followup_id, followup_text):
        return self.post('/discussion/followup', shift_id=shift_id, question_id=question_id,
                         followup_id=followup_id, followup_text=followup_text)

    def read_discussion(self, shift_id, question_id):
        return self.post('/discussion/read', shift_id=shift_id, question_id=question_id)


def serve_desk(db_path, desk_id, operations_port, port=0):
    text(desk_id, 'desk_id')
    operations = JsonClient(operations_port)
    with connect(db_path) as db:
        DeskDiscussionStore(db, desk_id).initialize()

    def read_send(shift_id, transfer_id):
        return operations.post('/transfer/get', shift_id=shift_id, transfer_id=transfer_id)

    def read_roster(shift_id):
        return build_roster(**operations.post('/roster', shift_id=shift_id))

    def accept(shift_id, transfer_id, operation_id):
        with connect(db_path) as db:
            return asdict(accept_transfer(DeskStore(db, desk_id), read_send, shift_id,
                                          transfer_id, operation_id))

    def receipt(operation_id):
        with connect(db_path) as db:
            result = get_accept_receipt(DeskStore(db, desk_id), operation_id)
        if result is None:
            raise Problem('not_found', 'formal accept receipt is unknown')
        return asdict(result)

    def receipts(shift_id):
        require_member(read_roster(text(shift_id, 'shift_id')), desk_id)
        with connect(db_path) as db:
            result = list_desk_receipts(DeskStore(db, desk_id), shift_id)
        return {'shift_id': shift_id, 'desk_id': desk_id, 'receipts': [asdict(row) for row in result]}

    def seal(shift_id, operation_id):
        with connect(db_path) as db:
            return seal_desk(DeskStore(db, desk_id), read_roster, shift_id, operation_id)

    def sealed(shift_id):
        with connect(db_path) as db:
            result = read_sealed_outcome(DeskStore(db, desk_id), shift_id)
        return asdict(result) if result is not None else None

    def discussion_open(shift_id, question_id, accept_id, lock_policy):
        with connect(db_path) as db:
            return open_discussion(DeskDiscussionStore(db, desk_id), shift_id, question_id, accept_id, lock_policy)

    def discussion_prepare(shift_id, question_id):
        with connect(db_path) as db:
            return _discussion_view(prepare_discussion(DeskDiscussionStore(db, desk_id), shift_id, question_id))

    def discussion_followup(shift_id, question_id, followup_id, followup_text):
        with connect(db_path) as db:
            return register_followup(DeskDiscussionStore(db, desk_id), shift_id, question_id,
                                     followup_id, followup_text)

    def discussion_deliver(shift_id, question_id, operation_id, action,
                           original_reply=None, followup_reply=None):
        with connect(db_path) as db:
            return deliver(DeskDiscussionStore(db, desk_id), shift_id, question_id, operation_id, action,
                           original_reply, followup_reply)

    def discussion_read(shift_id, question_id):
        with connect(db_path) as db:
            return read_discussion(DeskDiscussionStore(db, desk_id), shift_id, question_id)

    return serve_json({'/accept': accept, '/receipt': receipt, '/receipts': receipts,
                       '/seal': seal, '/sealed': sealed,
                       '/discussion/open': discussion_open,
                       '/discussion/prepare': discussion_prepare,
                       '/discussion/followup': discussion_followup,
                       '/discussion/deliver': discussion_deliver,
                       '/discussion/read': discussion_read}, port)


def _discussion_view(state):
    return {'shift_id': state['shift_id'], 'question_id': state['question_id'],
            'prepared': bool(state['prepared']), 'lock_policy': state['lock_policy']}
