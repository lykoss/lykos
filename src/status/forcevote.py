from __future__ import annotations

from typing import Iterable

from src.containers import UserDict, UserSet
from src.functions import get_players
from src.messages import messages
from src.events import Event, event_listener
from src import gamestate
from src.users import User

__all__ = ["add_force_vote", "add_force_abstain", "can_vote", "can_abstain", "get_forced_votes", "get_all_forced_votes", "get_forced_abstains"]

# Forced vote counts and targets belong to the current game.
class GameState(gamestate.GameState):
    def __init__(self):
        # Positive counts force votes, negative counts force abstentions.
        # Zero counts are omitted; targets can be retained for later effects.
        # Each target set is the union of the targets from all force-vote calls.
        self.forcevote_counts: UserDict[User, int] = UserDict()
        self.forcevote_targets: UserDict[User, UserSet] = UserDict()

def _add_count(var: GameState, votee: User, amount: int) -> None:
    var.forcevote_counts[votee] = var.forcevote_counts.get(votee, 0) + amount
    if var.forcevote_counts[votee] == 0:
        # don't clear out var.forcevote_targets, in case a future call re-forces votes
        # we want to maintain the full set of people to vote for
        del var.forcevote_counts[votee]

def add_force_vote(var: GameState, votee: User, targets: Iterable[User]) -> None:
    """Force votee to vote for the specified targets."""
    if votee not in get_players(var):
        return
    _add_count(var, votee, 1)
    var.forcevote_targets.setdefault(votee, UserSet()).update(targets)

def add_force_abstain(var: GameState, votee: User) -> None:
    """Force votee to abstain."""
    if votee not in get_players(var):
        return
    _add_count(var, votee, -1)

def can_vote(var: GameState, votee: User, target: User) -> bool:
    """Check whether the votee can vote the target."""
    c = var.forcevote_counts.get(votee, 0)
    if c < 0:
        return False
    elif c == 0:
        return True
    return target in var.forcevote_targets[votee]

def can_abstain(var: GameState, votee: User) -> bool:
    """Check whether the votee can abstain."""
    return var.forcevote_counts.get(votee, 0) <= 0

def get_forced_votes(var: GameState, target: User) -> set[User]:
    """Retrieve the players who are being forced to vote target."""
    return {votee for votee, targets in var.forcevote_targets.items()
            if target in targets and var.forcevote_counts.get(votee, 0) > 0}

def get_all_forced_votes(var: GameState) -> set[User]:
    """Retrieve the players who are being forced to vote."""
    return {player for player, count in var.forcevote_counts.items() if count > 0}

def get_forced_abstains(var: GameState) -> set[User]:
    """Retrieve the players who are being forced to abstain."""
    return {player for player, count in var.forcevote_counts.items() if count < 0}

@event_listener("del_player")
def on_del_player(evt: Event, var: gamestate.GameState | gamestate.PregameState, player: User, allroles: set[str], death_triggers: bool):
    # Players can also leave during the pregame lobby, before this state exists.
    if not isinstance(var, gamestate.GameState):
        return
    del var.forcevote_counts[:player:]
    del var.forcevote_targets[:player:]
    for votee, targets in list(var.forcevote_targets.items()):
        targets.discard(player)
        if not var.forcevote_targets[votee]:
            # nothing left to force a vote on
            del var.forcevote_targets[votee]
            if var.forcevote_counts.get(votee, 0) > 0:
                del var.forcevote_counts[votee]

@event_listener("revealroles")
def on_revealroles(evt: Event, var: GameState):
    if var.forcevote_counts:
        num_players = len(get_players(var))
        vlist = []
        alist = []
        for p, n in var.forcevote_counts.items():
            if n < 0:
                alist.append(p.nick)
            elif len(var.forcevote_targets[p]) == num_players:
                vlist.append("{0} (*)".format(p))
            else:
                vlist.append("{0} ({1})".format(p, ", ".join(v.nick for v in var.forcevote_targets[p])))

        if vlist:
            evt.data["output"].append(messages["forced_votes_revealroles"].format(vlist))
        if alist:
            evt.data["output"].append(messages["forced_abstentions_revealroles"].format(alist))

@event_listener("transition_night_begin")
def on_transition_night_begin(evt: Event, var: GameState):
    var.forcevote_counts.clear()
    var.forcevote_targets.clear()

@event_listener("reset")
def on_reset(evt: Event, var: gamestate.GameState | gamestate.PregameState | None):
    if isinstance(var, gamestate.GameState):
        var.forcevote_counts.clear()
        var.forcevote_targets.clear()
