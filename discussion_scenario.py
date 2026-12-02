"""Exercise the public museum API with real loopback requests."""
import argparse
from http.client import HTTPConnection
import json
from threading import Barrier

from tests.support import Lab, accept_basis, assignments


QUESTION = {'shift_id': 'S01', 'question_id': 'Q'}
ORIGINAL = '光斑在屏上'
FOLLOWUP = '光斑变大'
OPEN = {**QUESTION, 'operation_id': 'OPEN-Q', 'desk_id': 'B', 'accept_id': 'RB'}
PREPARE = {**QUESTION, 'operation_id': 'PREP-Q'}
ASK = {**QUESTION, 'operation_id': 'ASK-U', 'followup_id': 'U', 'followup_text': '换镜片后呢？'}
FIRST = {**QUESTION, 'operation_id': 'FIRST-Q', 'action': 'original', 'original_reply': ORIGINAL}
SECOND = {**QUESTION, 'operation_id': 'SECOND-Q', 'action': 'followup', 'followup_reply': FOLLOWUP}
FINISH = {**QUESTION, 'operation_id': 'FINISH-Q'}
LEGACY = {**QUESTION, 'operation_id': 'LEGACY-Q', 'summary': ORIGINAL, 'basis': accept_basis('B', 'RB')}


def exchange(port, path, body, *, discard=False):
    connection = HTTPConnection('127.0.0.1', port, timeout=8)
    try:
        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
        connection.request('POST', path, data, {'Content-Type': 'application/json'})
        with connection.getresponse() as response:
            if discard:
                # A success header synchronizes the test with the completed request.
                # Its response body is discarded before the caller can use it.
                assert response.status == 200, (path, response.status)
                return response.status, None
            return response.status, json.loads(response.read())
    finally:
        connection.close()


def expect(port, path, body, status=200, *, discard=False):
    actual, result = exchange(port, path, body, discard=discard)
    assert actual == status, (path, status, actual, result)
    if status == 202:
        assert result['status'] == 'waiting', result
    return result


def seed(lab, *, accept=True):
    lab.register('Q', '光学', original_text='光斑在哪里？')
    lab.register('LOAD', '互动', original_text='还可以试吗？')
    lab.send('Q', 'B', 'X')
    if accept:
        lab.accept('B', 'X', 'RB')


def stop_operations(lab):
    port = lab.operations.port
    lab.operations.stop()
    lab.operations = None
    return port


def assert_receipt(receipt, operation_id, original, followup):
    expected = {**QUESTION, 'operation_id': operation_id, 'desk_id': 'B', 'accept_id': 'RB',
                'original_reply': original, 'followup_id': 'U' if followup else None,
                'followup_reply': followup}
    assert {key: receipt[key] for key in expected} == expected, receipt
    assert type(receipt['sequence']) is int, receipt


def assert_finished(result, receipts, mode):
    expected_summary = [ORIGINAL] if mode == 'none' else [ORIGINAL, FOLLOWUP]
    assert result['status'] == 'answered', result
    assert {key: result[key] for key in QUESTION} == QUESTION, result
    assert result['followup_mode'] == mode, result
    assert result['summary'] == expected_summary, result
    assert result['receipts'] == receipts, result
    sequences = [receipt['sequence'] for receipt in receipts]
    assert sequences == sorted(set(sequences)), sequences


def baseline():
    with Lab() as lab:
        seed(lab, accept=False)
        expect(lab.desk_ports['B'], '/accept',
               {'shift_id': 'S01', 'transfer_id': 'X', 'operation_id': 'RB'}, discard=True)
        lab.restart_desk('B')
        receipt = lab.receipt('B', 'RB')
        assert receipt['question_id'] == 'Q' and receipt['transfer_id'] == 'X', receipt
        assert lab.recommend('LOAD')['loads'] == {'A': 0, 'B': 1}
        first = expect(lab.operations.port, '/answer', LEGACY)
        expect(lab.operations.port, '/answer', {**LEGACY, 'operation_id': 'OTHER', 'summary': FOLLOWUP}, 409)
        assert expect(lab.operations.port, '/answer', LEGACY) == first
        assert lab.recommend('LOAD')['loads'] == {'A': 0, 'B': 0}
        print(json.dumps({'accept_receipt': receipt, 'ordinary_answer': first}, ensure_ascii=False))


def lost_original():
    with Lab() as lab:
        seed(lab)
        ops_port, desk_port = lab.operations.port, lab.desk_ports['B']
        lab.register('OTHER', '光学')
        expect(ops_port, '/discussion/open', {**OPEN, 'question_id': 'OTHER'}, 409)
        expect(ops_port, '/discussion/status', {**QUESTION, 'question_id': 'MISSING'}, 404)
        expect(ops_port, '/discussion/open', OPEN)
        expect(ops_port, '/answer', LEGACY, 409)
        expect(ops_port, '/discussion/followup', {**ASK, 'followup_text': ''}, 400)
        expect(ops_port, '/discussion/prepare', PREPARE)
        stop_operations(lab)
        expect(desk_port, '/discussion/deliver', FIRST, discard=True)
        lab.stop_desk('B')
        lab.start_operations(ops_port)
        expect(ops_port, '/discussion/followup', ASK, 202)
        state = expect(ops_port, '/discussion/status', QUESTION)
        assert state['followup_id'] == 'U' and state['followup_mode'] == 'pending', state
        assert expect(ops_port, '/discussion/status', QUESTION) == state
        expect(ops_port, '/discussion/finish', FINISH, 202)

        lab.start_desk('B')
        first = expect(desk_port, '/discussion/deliver', FIRST)
        assert_receipt(first, 'FIRST-Q', ORIGINAL, None)
        assert expect(desk_port, '/discussion/deliver', FIRST) == first
        expect(desk_port, '/discussion/deliver', {**FIRST, 'original_reply': '改写'}, 409)
        expect(desk_port, '/discussion/deliver', {**FIRST, 'operation_id': 'DUPLICATE'}, 409)
        ask_result = expect(ops_port, '/discussion/followup', ASK)
        assert ask_result['followup_mode'] == 'separate', ask_result
        expect(ops_port, '/discussion/finish', FINISH, 202)
        assert lab.recommend('LOAD')['loads'] == {'A': 0, 'B': 1}
        lab.seal('B')
        lab.seal('A')
        book = lab.close()
        assert assignments(book) == {'X': 'original'}, book
        stop_operations(lab)
        second = expect(desk_port, '/discussion/deliver', SECOND)
        assert_receipt(second, 'SECOND-Q', None, FOLLOWUP)
        lab.start_operations(ops_port)
        result = expect(ops_port, '/discussion/finish', FINISH)
        assert_finished(result, [first, second], 'separate')
        assert lab.recommend('LOAD')['loads'] == {'A': 0, 'B': 0}
        assert lab.close() == book
        lab.restart_operations()
        lab.stop_desk('B')
        assert expect(ops_port, '/discussion/finish', FINISH) == result
        readback = expect(ops_port, '/discussion/status', QUESTION)
        assert_finished(readback, [first, second], 'separate')
        expect(ops_port, '/discussion/followup', {**ASK, 'followup_text': '另问'}, 409)
        return result


def prepared_boundary(*, after_prepare):
    with Lab() as lab:
        seed(lab)
        ops_port, desk_port = lab.operations.port, lab.desk_ports['B']
        policy = expect(ops_port, '/discussion/open', OPEN)['lock_policy']
        assert policy in ('prepare', 'deliver'), policy
        if after_prepare:
            expect(ops_port, '/discussion/prepare', PREPARE)
        mode = 'separate' if after_prepare and policy == 'prepare' else 'merged'
        reply = expect(ops_port, '/discussion/followup', ASK)
        assert (reply['followup_id'], reply['followup_mode']) == ('U', mode), reply
        if not after_prepare:
            expect(ops_port, '/discussion/prepare', PREPARE)
        stop_operations(lab)
        if mode == 'merged':
            expect(desk_port, '/discussion/deliver', FIRST, 409)
            combined = expect(desk_port, '/discussion/deliver', {**FIRST, 'followup_reply': FOLLOWUP})
            assert_receipt(combined, 'FIRST-Q', ORIGINAL, FOLLOWUP)
            receipts = [combined]
        else:
            expect(desk_port, '/discussion/deliver', SECOND, 409)
            first = expect(desk_port, '/discussion/deliver', FIRST)
            second = expect(desk_port, '/discussion/deliver', SECOND)
            assert_receipt(first, 'FIRST-Q', ORIGINAL, None)
            assert_receipt(second, 'SECOND-Q', None, FOLLOWUP)
            receipts = [first, second]
        lab.start_operations(ops_port)
        result = expect(ops_port, '/discussion/finish', FINISH)
        assert_finished(result, receipts, mode)
        return policy, result


def concurrent_finish():
    with Lab() as lab:
        seed(lab)
        ops_port, desk_port = lab.operations.port, lab.desk_ports['B']
        expect(ops_port, '/discussion/open', OPEN)
        expect(ops_port, '/discussion/prepare', PREPARE)
        first = expect(desk_port, '/discussion/deliver', FIRST)
        gate = Barrier(2, timeout=5)

        def race(path, body):
            gate.wait()
            return exchange(ops_port, path, body)

        finish = lab.pool.submit(race, '/discussion/finish', FINISH)
        ask = lab.pool.submit(race, '/discussion/followup', ASK)
        finish_status, result = finish.result(timeout=12)
        ask_status, ask_result = ask.result(timeout=12)
        if finish_status == 200:
            assert ask_status == 409, ask_result
            assert_finished(result, [first], 'none')
            expect(ops_port, '/discussion/followup', ASK, 409)
        else:
            assert finish_status == 202 and ask_status in (200, 202), (finish_status, ask_status)
            assert result['status'] == 'waiting', result
            disposition = expect(ops_port, '/discussion/followup', ASK)
            assert disposition['followup_mode'] == 'separate', disposition
            second = expect(desk_port, '/discussion/deliver', SECOND)
            result = expect(ops_port, '/discussion/finish', FINISH)
            assert_finished(result, [first, second], 'separate')
        return result


def feature():
    separate = lost_original()
    early_policy, early = prepared_boundary(after_prepare=False)
    boundary_policy, boundary = prepared_boundary(after_prepare=True)
    assert early_policy == boundary_policy, (early_policy, boundary_policy)
    winner = concurrent_finish()
    print(json.dumps({'lock_policy': boundary_policy, 'lost_reply': separate,
                      'early_followup': early, 'prepare_boundary': boundary,
                      'finish_race': winner}, ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scenario', choices=['baseline', 'feature'])
    args = parser.parse_args()
    {'baseline': baseline, 'feature': feature}[args.scenario]()
