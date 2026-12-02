from desk.receipts import AcceptReceipt, match_accept_receipt
from museum import Problem, Waiting, pack, text, write
from question.original import get_original_question
from shift.roster import require_member

# The whole service uses one lock boundary. ``prepare`` locks when the original
# desk declares itself ready; anything that reaches the desk afterwards is a
# separate follow-up answer.
LOCK_POLICY = 'prepare'


def _discussion(store, shift_id, question_id):
    state = store.get(shift_id, question_id)
    if state is None:
        raise Problem('not_found', 'no discussion is open for this original question')
    return state


def _view(state):
    followup_id = state['followup_id']
    mode = state['followup_mode']
    if mode is None:
        mode = 'none' if followup_id is None else 'pending'
    return {
        'shift_id': state['shift_id'],
        'question_id': state['question_id'],
        'status': 'ready' if state['prepared'] else 'open',
        'lock_policy': state['lock_policy'],
        'followup_id': followup_id,
        'followup_mode': mode,
    }


def _open_params(shift_id, question_id, desk_id, accept_id):
    return pack({'shift_id': shift_id, 'question_id': question_id,
                 'desk_id': desk_id, 'accept_id': accept_id})


def open_discussion(store, questions, shifts, desk_client, shift_id, question_id,
                    operation_id, desk_id, accept_id):
    for value, field in ((shift_id, 'shift_id'), (question_id, 'question_id'),
                         (operation_id, 'operation_id'), (desk_id, 'desk_id'),
                         (accept_id, 'accept_id')):
        text(value, field)
    params = _open_params(shift_id, question_id, desk_id, accept_id)
    with write(store.db):
        replay = store.replay_op('open', operation_id, shift_id, question_id, params)
        if replay is not None:
            return replay
        get_original_question(questions, shift_id, question_id)
        require_member(shifts.get_roster(shift_id), desk_id)
        if questions.get_answer(shift_id, question_id) is not None:
            raise Problem('conflict', 'the original question is already answered')
        if store.exists(shift_id, question_id):
            raise Problem('conflict', 'a discussion is already open for this original question')
        try:
            document = desk_client(desk_id).get_receipt(accept_id)
        except Problem as error:
            if error.code in ('unavailable', 'not_found'):
                raise
            raise Problem('conflict', 'the accept receipt cannot back this discussion') from error
        receipt = AcceptReceipt(**document)
        if not match_accept_receipt(receipt, shift_id, question_id, desk_id):
            raise Problem('conflict', 'the accept receipt is not for this original question')
        store.reserve_op('open', operation_id, shift_id, question_id, params)
        opened = desk_client(desk_id).open_discussion(shift_id, question_id, accept_id, LOCK_POLICY)
        store.create(shift_id, question_id, desk_id, accept_id, opened['lock_policy'])
        result = _view(store.get(shift_id, question_id))
        store.save_op_result('open', operation_id, result)
        return result


def prepare_discussion(store, desk_client, shift_id, question_id, operation_id):
    text(shift_id, 'shift_id')
    text(question_id, 'question_id')
    text(operation_id, 'operation_id')
    params = pack({'shift_id': shift_id, 'question_id': question_id})
    with write(store.db):
        replay = store.replay_op('prepare', operation_id, shift_id, question_id, params)
        if replay is not None:
            return replay
        state = _discussion(store, shift_id, question_id)
        store.reserve_op('prepare', operation_id, shift_id, question_id, params)
        pending = None
        try:
            desk_client(state['desk_id']).prepare_discussion(shift_id, question_id)
        except Problem as error:
            if error.code != 'unavailable':
                raise
            pending = error
        if pending is None:
            store.mark_prepared(shift_id, question_id)
            result = _view(store.get(shift_id, question_id))
            store.save_op_result('prepare', operation_id, result)
        else:
            result = None
    if pending is not None:
        raise Waiting({**_view(store.get(shift_id, question_id)), 'status': 'waiting'})
    return result


def register_followup(store, desk_client, shift_id, question_id, operation_id,
                      followup_id, followup_text):
    for value, field in ((shift_id, 'shift_id'), (question_id, 'question_id'),
                         (operation_id, 'operation_id'), (followup_id, 'followup_id'),
                         (followup_text, 'followup_text')):
        text(value, field)
    params = pack({'shift_id': shift_id, 'question_id': question_id,
                   'followup_id': followup_id, 'followup_text': followup_text})
    with write(store.db):
        replay = store.replay_op('followup', operation_id, shift_id, question_id, params)
        if replay is not None:
            return replay
        state = _discussion(store, shift_id, question_id)
        if state['finished']:
            raise Problem('conflict', 'the question is already answered; no follow-up is accepted')
        if state['followup_id'] is not None:
            if (state['followup_id'], state['followup_text']) != (followup_id, followup_text):
                raise Problem('conflict', 'a different follow-up is already registered')
        else:
            store.set_followup(shift_id, question_id, followup_id, followup_text)
        store.reserve_op('followup', operation_id, shift_id, question_id, params)
        pending = None
        try:
            desk = desk_client(state['desk_id']).register_followup(
                shift_id, question_id, followup_id, followup_text)
        except Problem as error:
            if error.code != 'unavailable':
                raise
            pending = error
        if pending is None:
            store.set_followup_mode(shift_id, question_id, desk['followup_mode'])
            result = {'shift_id': shift_id, 'question_id': question_id,
                      'followup_id': followup_id, 'followup_mode': desk['followup_mode']}
            store.save_op_result('followup', operation_id, result)
        else:
            result = None
    if pending is not None:
        raise Waiting({**_view(store.get(shift_id, question_id)), 'status': 'waiting'})
    return result


def _collect(state, desk_view):
    receipts = desk_view['receipts']
    original = next((row['original_reply'] for row in receipts
                     if row['original_reply'] is not None), None)
    followup_reply = next((row['followup_reply'] for row in receipts
                           if row['followup_reply'] is not None), None)
    if original is None:
        return None, 'the original reply has not been delivered'
    if state['followup_id'] is None:
        return {'followup_mode': 'none', 'summary': [original]}, None
    mode = state['followup_mode'] or desk_view.get('followup_mode')
    if mode in (None, 'pending'):
        return None, 'the follow-up attribution is not yet confirmed'
    if mode == 'merged':
        together = next((row for row in receipts if row['original_reply'] is not None
                         and row['followup_reply'] is not None), None)
        if together is None:
            return None, 'the registered follow-up must be delivered with the original reply'
        return {'followup_mode': 'merged',
                'summary': [together['original_reply'], together['followup_reply']]}, None
    if followup_reply is None:
        return None, 'the registered follow-up has not been delivered'
    return {'followup_mode': 'separate', 'summary': [original, followup_reply]}, None


def finish_discussion(store, desk_client, shift_id, question_id, operation_id):
    text(shift_id, 'shift_id')
    text(question_id, 'question_id')
    text(operation_id, 'operation_id')
    params = pack({'shift_id': shift_id, 'question_id': question_id})
    with write(store.db):
        state = _discussion(store, shift_id, question_id)
        if state['finished']:
            if state['finish_operation_id'] == operation_id:
                return store.finished_result(shift_id, question_id)
            raise Problem('conflict', 'the question is already answered')
        replay = store.replay_op('finish', operation_id, shift_id, question_id, params)
        if replay is not None:
            return replay
        store.reserve_op('finish', operation_id, shift_id, question_id, params)
        pending = None
        result = None
        try:
            desk_view = desk_client(state['desk_id']).read_discussion(shift_id, question_id)
        except Problem as error:
            if error.code != 'unavailable':
                raise
            pending = error
        else:
            if state['followup_mode'] is None and desk_view.get('followup_mode') in ('merged', 'separate'):
                store.set_followup_mode(shift_id, question_id, desk_view['followup_mode'])
                state = store.get(shift_id, question_id)
            collected, problem = _collect(state, desk_view)
            if collected is None:
                pending = problem
            else:
                result = {
                    'status': 'answered',
                    'shift_id': shift_id,
                    'question_id': question_id,
                    'followup_mode': collected['followup_mode'],
                    'summary': collected['summary'],
                    'receipts': desk_view['receipts'],
                }
                store.save_finish(shift_id, question_id, operation_id, result)
                store.save_op_result('finish', operation_id, result)
    if pending is not None:
        payload = {**_view(store.get(shift_id, question_id)), 'status': 'waiting'}
        if isinstance(pending, str):
            payload['detail'] = pending
        raise Waiting(payload)
    return result


def discussion_status(store, shift_id, question_id):
    text(shift_id, 'shift_id')
    text(question_id, 'question_id')
    state = _discussion(store, shift_id, question_id)
    if state['finished']:
        result = dict(store.finished_result(shift_id, question_id))
        result['lock_policy'] = state['lock_policy']
        result['followup_id'] = state['followup_id']
        return result
    return _view(state)
