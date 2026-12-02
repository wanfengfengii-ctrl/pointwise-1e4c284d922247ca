import unittest

from museum import Problem, Waiting
from tests.support import Lab


QUESTION = {'shift_id': 'S01', 'question_id': 'Q'}


def open_body(**overrides):
    body = {**QUESTION, 'operation_id': 'OPEN-Q', 'desk_id': 'B', 'accept_id': 'RB'}
    body.update(overrides)
    return body


def prepare_body(**overrides):
    body = {**QUESTION, 'operation_id': 'PREP-Q'}
    body.update(overrides)
    return body


def ask_body(**overrides):
    body = {**QUESTION, 'operation_id': 'ASK-U', 'followup_id': 'U', 'followup_text': '换镜片后呢？'}
    body.update(overrides)
    return body


def first_body(**overrides):
    body = {**QUESTION, 'operation_id': 'FIRST-Q', 'action': 'original', 'original_reply': '光斑在屏上'}
    body.update(overrides)
    return body


def second_body(**overrides):
    body = {**QUESTION, 'operation_id': 'SECOND-Q', 'action': 'followup', 'followup_reply': '光斑变大'}
    body.update(overrides)
    return body


def finish_body(**overrides):
    body = {**QUESTION, 'operation_id': 'FINISH-Q'}
    body.update(overrides)
    return body


class DiscussionLab(Lab):
    def desk(self, path, **values):
        return self.client_for('B').post(path, **values)

    def client_for(self, desk_id):
        from museum import JsonClient
        return JsonClient(self.desk_ports[desk_id])

    def deliver(self, body):
        return self.desk('/discussion/deliver', **body)

    def seed_discussion(self, *, followup=None, prepare=False, open_=True):
        self.register('Q', '光学', original_text='光斑在哪里？')
        self.register('LOAD', '互动', original_text='还可以试吗？')
        self.send('Q', 'B', 'X')
        self.accept('B', 'X', 'RB')
        if open_:
            self.call('/discussion/open', **open_body())
        if prepare:
            self.call('/discussion/prepare', **prepare_body())
        if followup is not None:
            return self.call('/discussion/followup', **followup)
        return None


class TestDiscussionOpen(unittest.TestCase):
    def test_open_requires_matching_accept_receipt(self):
        with DiscussionLab() as lab:
            lab.register('Q', '光学')
            lab.register('OTHER', '光学')
            lab.send('Q', 'B', 'X')
            lab.accept('B', 'X', 'RB')
            with self.assertRaises(Problem) as wrong:
                lab.call('/discussion/open', **open_body(question_id='OTHER'))
            self.assertEqual(wrong.exception.code, 'conflict')
            with self.assertRaises(Problem) as unknown_accept:
                lab.call('/discussion/open', **open_body(accept_id='NOPE'))
            self.assertEqual(unknown_accept.exception.code, 'not_found')
            opened = lab.call('/discussion/open', **open_body())
            self.assertEqual(opened['lock_policy'], 'prepare')
            self.assertEqual(opened['followup_id'], None)
            self.assertEqual(opened['followup_mode'], 'none')
            self.assertEqual(lab.call('/discussion/open', **open_body()), opened)
            lab.send('Q', 'B', 'X2')
            lab.accept('B', 'X2', 'RB2')
            with self.assertRaises(Problem) as changed:
                lab.call('/discussion/open', **open_body(accept_id='RB2'))
            self.assertEqual(changed.exception.code, 'conflict')
            with self.assertRaises(Problem) as unknown:
                lab.call('/discussion/status', **{**QUESTION, 'question_id': 'MISSING'})
            self.assertEqual(unknown.exception.code, 'not_found')

    def test_open_blocks_ordinary_answer_but_not_other_questions(self):
        with DiscussionLab() as lab:
            lab.seed_discussion(open_=False)
            lab.call('/discussion/open', **open_body())
            basis = {'kind': 'accept', 'desk_id': 'B', 'operation_id': 'RB'}
            with self.assertRaises(Problem) as refused:
                lab.answer('Q', 'LEGACY', basis)
            self.assertEqual(refused.exception.code, 'conflict')
            other = lab.answer('LOAD', 'OTHER-ANSWER', lab.recommend('LOAD')['basis'])
            self.assertEqual(other['question_id'], 'LOAD')
            # The refused ordinary answer must not have consumed the question.
            status = lab.call('/discussion/status', **QUESTION)
            self.assertEqual(status['status'], 'open')

    def test_answer_blocks_open(self):
        with DiscussionLab() as lab:
            lab.seed_discussion(open_=False)
            lab.answer('Q', 'LEGACY', {'kind': 'accept', 'desk_id': 'B', 'operation_id': 'RB'})
            with self.assertRaises(Problem) as refused:
                lab.call('/discussion/open', **open_body())
            self.assertEqual(refused.exception.code, 'conflict')


class TestDiscussionFollowup(unittest.TestCase):
    def test_merged_followup_must_join_the_original(self):
        with DiscussionLab() as lab:
            lab.seed_discussion()
            reply = lab.call('/discussion/followup', **ask_body())
            self.assertEqual((reply['followup_id'], reply['followup_mode']), ('U', 'merged'))
            self.assertEqual(lab.call('/discussion/followup', **ask_body()), reply)
            with self.assertRaises(Problem) as different:
                lab.call('/discussion/followup', **ask_body(followup_id='V'))
            self.assertEqual(different.exception.code, 'conflict')
            lab.call('/discussion/prepare', **prepare_body())
            with self.assertRaises(Problem) as missing:
                lab.deliver(first_body())
            self.assertEqual(missing.exception.code, 'conflict')
            with self.assertRaises(Problem) as early:
                lab.deliver(second_body())
            self.assertEqual(early.exception.code, 'conflict')
            combined = lab.deliver(first_body(followup_reply='光斑变大'))
            self.assertEqual((combined['original_reply'], combined['followup_id'],
                              combined['followup_reply']), ('光斑在屏上', 'U', '光斑变大'))
            self.assertEqual(lab.call('/discussion/finish', **finish_body())['summary'],
                             ['光斑在屏上', '光斑变大'])

    def test_followup_after_prepare_is_separate(self):
        with DiscussionLab() as lab:
            lab.seed_discussion(prepare=True)
            reply = lab.call('/discussion/followup', **ask_body())
            self.assertEqual(reply['followup_mode'], 'separate')
            with self.assertRaises(Problem) as joined:
                lab.deliver(first_body(followup_reply='光斑变大'))
            self.assertEqual(joined.exception.code, 'conflict')
            first = lab.deliver(first_body())
            self.assertEqual(first['followup_id'], None)
            with self.assertRaises(Waiting) as too_early:
                lab.call('/discussion/finish', **finish_body())
            self.assertEqual(too_early.exception.status, 202)
            second = lab.deliver(second_body())
            self.assertEqual((second['original_reply'], second['followup_id']), (None, 'U'))
            result = lab.call('/discussion/finish', **finish_body())
            self.assertEqual(result['followup_mode'], 'separate')
            self.assertEqual(result['summary'], ['光斑在屏上', '光斑变大'])
            self.assertEqual([row['sequence'] for row in result['receipts']], [1, 2])

    def test_followup_rejected_after_finish(self):
        with DiscussionLab() as lab:
            lab.seed_discussion()
            lab.deliver(first_body())
            finished = lab.call('/discussion/finish', **finish_body())
            self.assertEqual(finished['status'], 'answered')
            with self.assertRaises(Problem) as refused:
                lab.call('/discussion/followup', **ask_body())
            self.assertEqual(refused.exception.code, 'conflict')
            self.assertEqual(lab.call('/discussion/status', **QUESTION)['summary'], ['光斑在屏上'])


class TestDiscussionDelivery(unittest.TestCase):
    def test_delivery_replay_and_conflicts(self):
        with DiscussionLab() as lab:
            lab.seed_discussion(prepare=True)
            first = lab.deliver(first_body())
            self.assertEqual(lab.deliver(first_body()), first)
            with self.assertRaises(Problem) as changed:
                lab.deliver(first_body(original_reply='改写'))
            self.assertEqual(changed.exception.code, 'conflict')
            with self.assertRaises(Problem) as duplicate:
                lab.deliver(first_body(operation_id='DUPLICATE'))
            self.assertEqual(duplicate.exception.code, 'conflict')
            with self.assertRaises(Problem) as no_right:
                lab.deliver(second_body())
            self.assertEqual(no_right.exception.code, 'conflict')

    def test_finish_waits_for_original_then_is_fixed(self):
        with DiscussionLab() as lab:
            lab.seed_discussion()
            with self.assertRaises(Waiting) as pending:
                lab.call('/discussion/finish', **finish_body())
            self.assertEqual(pending.exception.status, 202)
            first = lab.deliver(first_body())
            result = lab.call('/discussion/finish', **finish_body())
            self.assertEqual(result['receipts'], [first])
            self.assertEqual(lab.call('/discussion/finish', **finish_body()), result)
            with self.assertRaises(Problem) as another:
                lab.call('/discussion/finish', **finish_body(operation_id='FINISH-2'))
            self.assertEqual(another.exception.code, 'conflict')
            status = lab.call('/discussion/status', **QUESTION)
            self.assertEqual(status['status'], 'answered')

    def test_finished_question_leaves_open_load(self):
        with DiscussionLab() as lab:
            lab.seed_discussion()
            self.assertEqual(lab.recommend('LOAD')['loads'], {'A': 0, 'B': 1})
            lab.deliver(first_body())
            lab.call('/discussion/finish', **finish_body())
            self.assertEqual(lab.recommend('LOAD')['loads'], {'A': 0, 'B': 0})

    def test_invalid_followup_text(self):
        with DiscussionLab() as lab:
            lab.seed_discussion()
            with self.assertRaises(Problem) as invalid:
                lab.call('/discussion/followup', **ask_body(followup_text='   '))
            self.assertEqual(invalid.exception.code, 'invalid')


class TestDiscussionRecovery(unittest.TestCase):
    def test_desk_delivers_while_operations_down_after_prepare(self):
        with DiscussionLab() as lab:
            lab.seed_discussion(prepare=True)
            port = lab.operations.port
            lab.operations.stop()
            lab.operations = None
            lab.client = None
            try:
                first = lab.desk('/discussion/deliver', **first_body())
                self.assertEqual(first['original_reply'], '光斑在屏上')
                self.assertEqual(lab.desk('/discussion/deliver', **first_body()), first)
            finally:
                lab.start_operations(port)
            result = lab.call('/discussion/finish', **finish_body())
            self.assertEqual(result['status'], 'answered')

    def test_pending_followup_resolves_when_desk_returns(self):
        with DiscussionLab() as lab:
            lab.seed_discussion(prepare=True)
            port = lab.operations.port
            lab.stop_desk('B')
            with self.assertRaises(Waiting) as pending:
                lab.call('/discussion/followup', **ask_body())
            self.assertEqual(pending.exception.status, 202)
            status = lab.call('/discussion/status', **QUESTION)
            self.assertEqual((status['followup_id'], status['followup_mode']), ('U', 'pending'))
            lab.start_desk('B')
            reply = lab.call('/discussion/followup', **ask_body())
            self.assertEqual(reply['followup_mode'], 'separate')
            self.assertEqual(lab.call('/discussion/status', **QUESTION)['followup_mode'], 'separate')
            _ = port

    def test_finish_result_survives_restart(self):
        with DiscussionLab() as lab:
            lab.seed_discussion()
            lab.deliver(first_body())
            result = lab.call('/discussion/finish', **finish_body())
            lab.restart_operations()
            lab.stop_desk('B')
            try:
                self.assertEqual(lab.call('/discussion/finish', **finish_body()), result)
                self.assertEqual(lab.call('/discussion/status', **QUESTION)['summary'], result['summary'])
            finally:
                lab.start_desk('B')


class TestAcceptanceScenario(unittest.TestCase):
    """Exercise the worked example published in DISCUSSION.md end to end."""

    def test_named_scenario(self):
        import discussion_scenario as scenario
        policy, result = scenario.prepared_boundary(after_prepare=True)
        self.assertEqual(policy, 'prepare')
        self.assertEqual(result['followup_mode'], 'separate')
        separate = scenario.lost_original()
        self.assertEqual(separate['followup_mode'], 'separate')
        self.assertEqual(len(separate['receipts']), 2)
        winner = scenario.concurrent_finish()
        self.assertEqual(winner['status'], 'answered')
