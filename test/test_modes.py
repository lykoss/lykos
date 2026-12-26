from unittest import TestCase
from unittest.mock import Mock, patch

from src import channels, hooks, users
from src.gamestate import GameState, PregameState, set_gamemode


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
        hooks.end_who.func(self.cli, "irc.example", "bot", channel.name, "End of WHO", tags={})

    def change(self, channel, sender, mode, *targets):
        hooks.mode_change.func(self.cli, sender, channel.name, mode, *targets, tags={})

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
