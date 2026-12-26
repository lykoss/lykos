from unittest import TestCase
from unittest.mock import Mock, patch

from src import channels, hooks, users, wolfgame
from src.events import EVENT_CALLBACKS, EventListener
from src.gamestate import GameState, PregameState, set_gamemode
from src.transport.irc import IRCD_Solanum


class TestChannelModes(TestCase):
    def setUp(self):
        self.cli = Mock()
        self.enterContext(patch.object(users, "_users", set()))
        self.bot = users.BotUser(self.cli, "bot", "bot", "bot.example", "bot")
        self.user = users.User(self.cli, "guest", "ident", "guest.example", "guest")
        self.op = users.User(self.cli, "op", "ident", "host.example", "op")
        users._users.update((self.user, self.op))
        self.enterContext(patch.object(users, "Bot", self.bot))
        self.enterContext(patch.dict(channels._channels, {}, clear=True))
        self.enterContext(patch.dict(hooks.Features._features))
        self.enterContext(patch.dict(hooks._who_old, {}, clear=True))
        hooks.Features.CHANMODES = "bq,k,l,im"
        hooks.Features.PREFIX = "(ov)@+"
        hooks.Features.MODES = "3"
        self.channel = channels.Channel("#game", self.cli)
        channels._channels["#game"] = self.channel
        self.enterContext(patch.object(channels, "Main", self.channel))
        self.join(self.channel)

    def join(self, channel):
        # Set up the same membership state as JOIN without account lookups.
        channel.state = channels._States.Joined
        for user in (self.bot, self.user, self.op):
            channel.users.add(user)
            user.channels[channel] = set()
        channel.modes["o"] = {self.op, self.bot}
        self.op.channels[channel].add("o")
        self.bot.channels[channel].add("o")
        self.cli.send.reset_mock()

    def finish_who(self, channel):
        hooks.end_who.caller(self.cli, "irc.example", "bot", channel.name, "End of WHO", tags={})

    def change(self, channel, sender, mode, *targets):
        hooks.mode_change.caller(self.cli, sender, channel.name, mode, *targets, tags={})

    def assert_voice(self, channel, voiced):
        self.assertEqual(self.user in channel.modes.get("v", ()), voiced)
        self.assertEqual("v" in self.user.channels[channel], voiced)

    def test_server_voice_is_tracked_before_sync_and_echo(self):
        self.finish_who(self.channel)
        self.change(self.channel, "irc.example", "+v", "guest")
        self.assert_voice(self.channel, True)
        self.cli.send.assert_called_once_with("MODE", "#game", "-mv guest")

        self.change(self.channel, "bot!bot@bot.example", "-v", "guest")
        self.assert_voice(self.channel, False)
        self.cli.send.assert_called_once()

    def test_pending_server_voice_is_tracked_before_sync(self):
        self.change(self.channel, "irc.example", "+v", "guest")
        self.assert_voice(self.channel, False)
        self.cli.send.assert_not_called()
        self.finish_who(self.channel)
        self.assert_voice(self.channel, True)
        self.cli.send.assert_called_once_with("MODE", "#game", "-mv guest")

    def test_human_voice_does_not_trigger_sync(self):
        self.finish_who(self.channel)
        self.change(self.channel, "op!ident@host.example", "+v", "guest")
        self.assert_voice(self.channel, True)
        self.cli.send.assert_not_called()

    def test_server_devoice_is_tracked_before_sync(self):
        self.finish_who(self.channel)
        self.change(self.channel, "op!ident@host.example", "+v", "guest")
        self.change(self.channel, "irc.example", "-v", "guest")
        self.assert_voice(self.channel, False)
        self.cli.send.assert_called_once_with("MODE", "#game", "-m")

    def test_other_channel_server_mode_keeps_existing_main_sync(self):
        self.finish_who(self.channel)
        other = channels.Channel("#other", self.cli)
        channels._channels["#other"] = other
        self.join(other)
        self.finish_who(other)
        self.change(other, "irc.example", "+v", "guest")
        self.assert_voice(other, True)
        self.assert_voice(self.channel, False)
        self.cli.send.assert_called_once_with("MODE", "#game", "-m")

    def test_server_non_status_modes_are_tracked(self):
        self.finish_who(self.channel)
        self.change(self.channel, "irc.example", "+mb", "guest!*@*")
        self.assertIn("m", self.channel.modes)
        self.assertIn("guest!*@*", self.channel.modes["b"])
        self.cli.send.assert_called_once_with("MODE", "#game", "-m")

    def test_server_devoice_of_living_player_restores_voice(self):
        self.finish_who(self.channel)
        pregame = PregameState()
        pregame.players.append(self.user)
        self.assertTrue(set_gamemode(pregame, "default"))
        game = GameState(pregame)
        self.addCleanup(game.players.clear)
        self.addCleanup(game.main_roles.clear)
        self.addCleanup(game.teardown)
        game.begin_setup()
        game.roles["villager"].add(self.user)
        game.main_roles[self.user] = "villager"
        game.finish_setup()
        game.current_phase = "day"
        self.channel.game_state = game

        self.change(self.channel, "op!ident@host.example", "+v", "guest")
        self.change(self.channel, "irc.example", "-v", "guest")
        self.assert_voice(self.channel, False)
        self.cli.send.assert_called_once_with("MODE", "#game", "+mv guest")

    def test_server_multi_target_voice_is_tracked_before_sync(self):
        self.finish_who(self.channel)
        self.change(self.channel, "irc.example", "+vv", "guest", "op")
        self.assertEqual(self.channel.modes["v"], {self.user, self.op})
        self.assertIn("v", self.user.channels[self.channel])
        self.assertIn("v", self.op.channels[self.channel])
        self.cli.send.assert_called_once()
        command, channel, modes = self.cli.send.call_args.args
        self.assertEqual((command, channel), ("MODE", "#game"))
        mode, *targets = modes.split()
        self.assertEqual(mode, "-mvv")
        self.assertCountEqual(targets, ["guest", "op"])


    def test_startup_cleanup_waits_for_user_mode_after_server_mode(self):
        # Reproduce startup before the bot is opped, with a stale quiet and voice.
        self.channel.modes["o"].remove(self.bot)
        self.bot.channels[self.channel].remove("o")
        self.channel.modes["v"] = {self.user}
        self.user.channels[self.channel].add("v")
        self.channel.modes["m"] = None
        self.enterContext(patch.dict(EVENT_CALLBACKS, {
            name: list(EVENT_CALLBACKS[name])
            for name in ("mode_change", "end_listmode", "who_end")
        }))
        self.enterContext(patch.object(wolfgame.signal, "signal"))
        self.enterContext(patch.object(wolfgame.db, "init_vars"))
        self.enterContext(patch.object(wolfgame.db, "get_pre_restart_state", return_value=[]))
        self.enterContext(patch.object(wolfgame.db, "expire_tempbans", return_value=[]))
        self.enterContext(patch.object(wolfgame, "get_ircd", return_value=IRCD_Solanum()))
        wolfgame.connect_callback()

        self.change(self.channel, "irc.example", "+i")
        hooks.check_quietlist.caller(self.cli, "irc.example", "bot", self.channel.name,
                                    "q", "oldguest!*@*", "op", "1", tags={})
        hooks.end_quietlist.caller(self.cli, "irc.example", "bot", self.channel.name,
                                  "q", "End of quiet list", tags={})
        self.finish_who(self.channel)
        self.assertNotIn("o", self.bot.channels[self.channel])
        self.assertIsNone(self.channel._pending)

        self.cli.send.reset_mock()
        self.change(self.channel, "op!ident@host.example", "+o", "bot")
        self.assertIn("o", self.bot.channels[self.channel])
        self.cli.send.assert_called_once_with("MODE", "#game", "-qvm oldguest!*@* guest")

        # Startup cleanup remains one-shot.
        self.change(self.channel, "op!ident@host.example", "+i")
        self.cli.send.assert_called_once()

    def observe_who_end(self):
        end = Mock()
        listener = EventListener(end, listener_id="test-mode-who-end")
        listener.install("who_end")
        self.addCleanup(listener.remove, "who_end")
        return end

    def test_server_remove_absent_flag_then_voice_before_who_end(self):
        end = self.observe_who_end()
        self.change(self.channel, "irc.example", "-m+v", "guest")
        hooks.current_modes.caller(self.cli, "irc.example", "bot", self.channel.name, "+i", tags={})
        self.assertNotIn("m", self.channel.modes)
        self.finish_who(self.channel)
        self.assertIsNone(self.channel._pending)
        end.assert_called_once()
        self.assert_voice(self.channel, True)
        self.assertIn("i", self.channel.modes)
        self.cli.send.assert_called_once_with("MODE", "#game", "-mv guest")

    def test_server_voice_for_departed_and_present_member_before_who_end(self):
        end = self.observe_who_end()
        other = channels.Channel("#other", self.cli)
        channels._channels["#other"] = other
        self.join(other)
        self.change(self.channel, "irc.example", "+vv", "guest", "op")
        hooks.part_chan.caller(self.cli, "guest!ident@guest.example", self.channel.name, tags={})
        self.assertNotIn(self.channel, self.user.channels)
        self.assertIn(other, self.user.channels)
        self.finish_who(self.channel)
        self.assertIsNone(self.channel._pending)
        end.assert_called_once()
        self.assertEqual(self.channel.modes["v"], {self.op})
        self.assertIn("v", self.op.channels[self.channel])
        self.assertNotIn("v", self.user.channels[other])
        self.cli.send.assert_called_once_with("MODE", "#game", "-mv op")

    def test_server_voice_for_removed_and_present_user_before_who_end(self):
        self.change(self.channel, "irc.example", "+vv", "guest", "op")
        hooks.part_chan.caller(self.cli, "guest!ident@guest.example", self.channel.name, tags={})
        self.assertIsNone(users.get("guest", allow_none=True))
        self.finish_who(self.channel)
        self.assertIsNone(self.channel._pending)
        self.assertEqual(self.channel.modes["v"], {self.op})
        self.assertIn("v", self.op.channels[self.channel])
        self.cli.send.assert_called_once_with("MODE", "#game", "-mv op")

    def test_server_devoice_for_departed_and_present_member_before_who_end(self):
        other = channels.Channel("#other", self.cli)
        channels._channels["#other"] = other
        self.join(other)
        # Both are voiced in the initial WHO membership snapshot.
        self.channel.modes["v"] = {self.user, self.op}
        self.user.channels[self.channel].add("v")
        self.op.channels[self.channel].add("v")
        self.change(self.channel, "irc.example", "-vv", "guest", "op")
        hooks.part_chan.caller(self.cli, "guest!ident@guest.example", self.channel.name, tags={})
        self.assertNotIn(self.channel, self.user.channels)
        self.finish_who(self.channel)
        self.assertIsNone(self.channel._pending)
        self.assertNotIn("v", self.channel.modes)
        self.assertNotIn("v", self.op.channels[self.channel])
        self.cli.send.assert_called_once_with("MODE", "#game", "-m")

    def test_server_devoice_for_removed_and_present_user_before_who_end(self):
        # Both are voiced in the initial WHO membership snapshot.
        self.channel.modes["v"] = {self.user, self.op}
        self.user.channels[self.channel].add("v")
        self.op.channels[self.channel].add("v")
        self.change(self.channel, "irc.example", "-vv", "guest", "op")
        hooks.part_chan.caller(self.cli, "guest!ident@guest.example", self.channel.name, tags={})
        self.assertIsNone(users.get("guest", allow_none=True))
        self.finish_who(self.channel)
        self.assertIsNone(self.channel._pending)
        self.assertNotIn("v", self.channel.modes)
        self.assertNotIn("v", self.op.channels[self.channel])
        self.cli.send.assert_called_once_with("MODE", "#game", "-m")
