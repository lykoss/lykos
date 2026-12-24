from contextlib import nullcontext
from unittest import TestCase
from unittest.mock import patch

from src import votes
from src.containers import UserList
from src.events import Event
from src.gamestate import GameState, PregameState
from src.gamemodes import GameMode
from src.messages import messages
from src.status import forcevote
from src.users import FakeUser


class TestForceVote(TestCase):
    def setUp(self):
        players = [FakeUser.from_nick(str(i)) for i in range(1, 6)]
        self.var = self.make_game(players)
        self.voter, self.target, *self.others = players

    def make_game(self, players):
        pregame = PregameState()
        pregame.players.extend(players)
        pregame.current_mode = GameMode()
        pregame.current_mode.startup()
        var = GameState(pregame)
        self.addCleanup(var.players.clear)
        self.addCleanup(var.main_roles.clear)
        self.addCleanup(var.teardown)
        self.addCleanup(var.forcevote_targets.clear)
        self.addCleanup(var.forcevote_counts.clear)
        var.begin_setup()
        var.roles["villager"].update(players)
        var.main_roles.update(dict.fromkeys(players, "villager"))
        var.finish_setup()
        var.current_phase = "day"
        return var

    def test_cancelled_impatience_does_not_create_majority(self):
        forcevote.add_force_vote(self.var, self.voter, list(self.var.players)[1:])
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
            forcevote.on_del_player(Event("del_player", {}), self.var, self.target, set(), False)
        self.assertNotIn(self.voter, self.var.forcevote_targets)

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

    def test_forced_vote_state_isolated_between_games(self):
        other = self.make_game(list(self.var.players))
        other_target = self.others[0]
        forcevote.add_force_vote(self.var, self.voter, [self.target])
        forcevote.add_force_vote(other, self.voter, [other_target])
        self.assertEqual(forcevote.get_forced_votes(self.var, self.target), {self.voter})
        self.assertEqual(forcevote.get_forced_votes(self.var, other_target), set())
        self.assertEqual(forcevote.get_forced_votes(other, self.target), set())
        self.assertEqual(forcevote.get_forced_votes(other, other_target), {self.voter})

        with patch("src.debug.decorators.print_traceback", nullcontext):
            forcevote.on_transition_night_begin(Event("transition_night_begin", {}), self.var)
        self.assertEqual(forcevote.get_all_forced_votes(self.var), set())
        self.assertNotIn(self.voter, self.var.forcevote_targets)
        self.assertEqual(forcevote.get_forced_votes(other, other_target), {self.voter})

    def test_reset_clears_only_current_game(self):
        other = self.make_game(list(self.var.players))
        other_target, abstainer = self.others[:2]
        forcevote.add_force_vote(self.var, self.voter, [self.target])
        forcevote.add_force_vote(other, self.voter, [other_target])
        forcevote.add_force_abstain(other, abstainer)
        self.assertEqual(forcevote.get_forced_abstains(self.var), set())
        self.assertEqual(forcevote.get_forced_abstains(other), {abstainer})
        with patch("src.debug.decorators.print_traceback", nullcontext):
            evt = Event("reset", {})
            # Reset is also dispatched when no game is running or a lobby is closed.
            forcevote.on_reset(evt, None)
            forcevote.on_reset(evt, PregameState())
            self.assertEqual(forcevote.get_all_forced_votes(self.var), {self.voter})
            forcevote.on_reset(evt, self.var)
        self.assertEqual(forcevote.get_all_forced_votes(self.var), set())
        self.assertNotIn(self.voter, self.var.forcevote_targets)
        self.assertEqual(forcevote.get_forced_votes(other, other_target), {self.voter})
        self.assertEqual(forcevote.get_forced_abstains(other), {abstainer})

    def test_player_leaving_lobby_does_not_touch_active_game(self):
        lobby = PregameState()
        forcevote.add_force_vote(self.var, self.voter, [self.target])
        with patch("src.debug.decorators.print_traceback", nullcontext):
            forcevote.on_del_player(Event("del_player", {}), lobby, self.voter, {"player"}, False)
        self.assertEqual(forcevote.get_forced_votes(self.var, self.target), {self.voter})

    def test_positive_and_negative_votes_keep_existing_rules(self):
        forcevote.add_force_vote(self.var, self.voter, [self.target])
        forcevote.add_force_abstain(self.var, self.others[0])
        self.assertTrue(forcevote.can_vote(self.var, self.voter, self.target))
        self.assertFalse(forcevote.can_vote(self.var, self.voter, self.others[0]))
        self.assertFalse(forcevote.can_abstain(self.var, self.voter))
        self.assertFalse(forcevote.can_vote(self.var, self.others[0], self.target))
        self.assertTrue(forcevote.can_abstain(self.var, self.others[0]))
        self.assertTrue(forcevote.can_abstain(self.var, self.others[1]))
        self.assertTrue(forcevote.can_vote(self.var, self.others[1], self.target))

        with patch("src.debug.decorators.print_traceback", nullcontext):
            evt = Event("del_player", {})
            forcevote.on_del_player(evt, self.var, self.target, set(), False)
            self.assertEqual(forcevote.get_all_forced_votes(self.var), set())
            forcevote.on_del_player(evt, self.var, self.others[0], set(), False)
        self.assertEqual(forcevote.get_forced_abstains(self.var), set())

    def test_removing_targets_does_not_cancel_forced_abstention(self):
        other_target = self.others[0]
        forcevote.add_force_vote(self.var, self.voter, [self.target, other_target])
        with patch("src.debug.decorators.print_traceback", nullcontext):
            evt = Event("del_player", {})
            forcevote.on_del_player(evt, self.var, self.target, set(), False)
            self.assertEqual(forcevote.get_forced_votes(self.var, self.target), set())
            self.assertEqual(forcevote.get_forced_votes(self.var, other_target), {self.voter})

            forcevote.add_force_abstain(self.var, self.voter)
            forcevote.add_force_abstain(self.var, self.voter)
            forcevote.on_del_player(evt, self.var, other_target, set(), False)
        self.assertNotIn(self.voter, self.var.forcevote_targets)
        self.assertEqual(forcevote.get_forced_abstains(self.var), {self.voter})
        self.assertFalse(forcevote.can_vote(self.var, self.voter, self.target))

    def test_revealroles_uses_current_game_only(self):
        other = self.make_game(list(self.var.players))
        forcevote.add_force_vote(self.var, self.voter, [self.target])
        forcevote.add_force_abstain(other, self.voter)
        with patch("src.debug.decorators.print_traceback", nullcontext):
            first_evt = Event("revealroles", {"output": []})
            second_evt = Event("revealroles", {"output": []})
            forcevote.on_revealroles(first_evt, self.var)
            forcevote.on_revealroles(second_evt, other)
        self.assertEqual(first_evt.data["output"], [
            messages["forced_votes_revealroles"].format([f"{self.voter} ({self.target.nick})"])
        ])
        self.assertEqual(second_evt.data["output"], [
            messages["forced_abstentions_revealroles"].format([self.voter.nick])
        ])
