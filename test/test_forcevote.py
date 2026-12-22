from contextlib import nullcontext
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from src import votes
from src.containers import UserList
from src.status import forcevote
from src.users import FakeUser


class TestForceVote(TestCase):
    def setUp(self):
        players = [FakeUser.from_nick(str(i)) for i in range(1, 6)]
        self.var = SimpleNamespace(players=players, main_roles=dict.fromkeys(players, "villager"))
        self.voter, self.target, *self.others = players
        self.addCleanup(forcevote.FORCED_COUNTS.clear)
        self.addCleanup(forcevote.FORCED_TARGETS.clear)

    def test_cancelled_impatience_does_not_create_majority(self):
        forcevote.add_force_vote(self.var, self.voter, self.var.players[1:])
        forcevote.add_force_abstain(self.var, self.voter)
        self.addCleanup(votes.VOTES.clear)
        votes.VOTES[self.target] = UserList(self.others[:2])

        # Two explicit votes out of five should leave voting open.
        with (
                patch.object(votes, "VOTED", 0),
                patch.object(votes.channels, "Main"),
                patch.object(votes, "try_day_vote_immunity", return_value=True),
                patch.object(votes, "kill_players"),
                patch("src.trans.chk_win", return_value=True)):
            votes.chk_decision(self.var)
            self.assertEqual(votes.VOTED, 0)

            votes.VOTES[self.target].append(self.voter)
            votes.chk_decision(self.var)
            self.assertEqual(votes.VOTED, 1)

    def test_last_target_removed_after_cancellation(self):
        forcevote.add_force_vote(self.var, self.voter, [self.target])
        forcevote.add_force_abstain(self.var, self.voter)
        # Propagate listener exceptions instead of logging and suppressing them.
        with patch("src.debug.decorators.print_traceback", nullcontext):
            forcevote.on_del_player(None, self.var, self.target, set(), False)
        self.assertNotIn(self.voter, forcevote.FORCED_TARGETS)

    def test_reactivated_vote_retains_targets(self):
        forcevote.add_force_vote(self.var, self.voter, [self.target])
        forcevote.add_force_abstain(self.var, self.voter)
        forcevote.add_force_abstain(self.var, self.voter)
        self.assertEqual(forcevote.get_forced_votes(self.var, self.target), set())
        self.assertEqual(forcevote.get_forced_abstains(self.var), {self.voter})

        for _ in range(2):
            forcevote.add_force_vote(self.var, self.voter, [self.others[0]])
        for target in (self.target, self.others[0]):
            self.assertEqual(forcevote.get_forced_votes(self.var, target), {self.voter})
        self.assertEqual(forcevote.get_forced_votes(self.var, self.voter), set())
