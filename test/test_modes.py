from unittest import TestCase
from unittest.mock import Mock, patch

from src import channels, events, hooks, users, wolfgame


class TestChannelModes(TestCase):
    def setUp(self):
        self.cli = Mock()
        self.enterContext(patch.object(users, "_users", set()))
        self.channel = channels.Channel("#game", self.cli)
        self.user = users.User(self.cli, "guest", "ident", "guest.example", "guest")
        self.enterContext(patch.object(users, "Bot", users.BotUser(self.cli, "bot", "bot", "bot.example", "bot")))
        self.enterContext(patch.object(channels, "Main", self.channel))
        self.enterContext(patch.dict(channels._channels, {"#game": self.channel}))
        self.enterContext(patch.dict(hooks.Features._features))
        hooks.Features.CHANMODES = "bq,k,l,im"
        hooks.Features.PREFIX = "(ov)@+"
        self.send = self.enterContext(patch.object(self.channel, "mode"))

    def register(self, channel):
        users._users.add(self.user)
        channel.users.add(self.user)
        self.user.channels[channel] = set()

    def join(self, channel):
        self.register(channel)
        channel.dispatch_queue()

    def change(self, actor="irc.example", mode="+v", channel="#game"):
        hooks.mode_change.func(self.cli, actor, channel, mode, "guest", tags={})

    def check_voice(self):
        self.assertIn(self.user, self.channel.modes.get("v", set()))
        self.assertIn("v", self.user.channels[self.channel])

    def test_server_voice_and_bot_echo(self):
        self.join(self.channel)
        self.change()
        self.check_voice()
        self.send.assert_called_once_with("-m", ("-v", self.user))
        self.change("bot!bot@bot.example", "-v")
        self.assertNotIn(self.user, self.channel.modes.get("v", set()))
        self.assertNotIn("v", self.user.channels[self.channel])
        self.send.assert_called_once()

    def test_queued_voice_skips_departed_first_target(self):
        self.start_bot("")
        self.register(self.channel)
        departed = users.User(self.cli, "gone", "ident", "gone.example", "gone")
        users._users.add(departed)
        # Still visible to users.get after PART through a second channel.
        other = channels.Channel("#other", self.cli)
        for channel in (self.channel, other):
            channel.users.add(departed)
            departed.channels[channel] = set()

        hooks.mode_change.func(self.cli, "irc.example", "#game", "+vv", "gone", "guest", tags={})
        hooks.part_chan.func(self.cli, "gone!ident@gone.example", "#game", tags={})
        self.assertNotIn(departed, self.channel.users)
        self.send.assert_not_called()
        hooks.end_who.func(self.cli, "irc.example", "bot", "#game", "End of WHO", tags={})

        self.assertNotIn(self.channel, departed.channels)
        self.assertEqual(departed.channels[other], set())
        self.assertEqual(self.channel.modes.get("v"), {self.user})
        self.check_voice()
        self.send.assert_called_once_with("-m", ("-v", self.user))

    def test_queued_devoice_skips_unknown_first_target(self):
        self.register(self.channel)
        self.channel.modes["v"] = {self.user}
        self.user.channels[self.channel].add("v")
        hooks.mode_change.func(self.cli, "irc.example", "#game", "-vv", "gone", "guest", tags={})
        hooks.end_who.func(self.cli, "irc.example", "bot", "#game", "End of WHO", tags={})
        self.assertNotIn("v", self.channel.modes)
        self.assertNotIn("v", self.user.channels[self.channel])
        self.send.assert_called_once_with("-m")

    def test_queued_voice_follows_nick_change(self):
        self.check_nick_change(reuse=False)

    def test_queued_voice_never_transfers_to_reused_nick(self):
        self.check_nick_change(reuse=True)

    def test_queued_voice_when_who_already_voiced_renamed_user(self):
        self.check_nick_change(reuse=True, voiced=True)

    def check_nick_change(self, reuse, voiced=False):
        self.start_bot("")
        self.register(self.channel)
        if voiced:
            self.user.channels[self.channel].add("v")
            self.channel.modes["v"] = {self.user}
        self.change()
        hooks.on_nick_change.func(self.cli, "guest!ident@guest.example", "renamed", tags={})
        renamed = users.get("renamed")
        if reuse:
            with patch.object(users.User, "update_account_data"):
                hooks.join_chan.func(self.cli, "guest!other@other.example", "#game", "other", tags={})
            replacement = users.get("guest")
        hooks.end_who.func(self.cli, "irc.example", "bot", "#game", "End of WHO", tags={})
        if reuse:
            self.assertNotIn("v", replacement.channels[self.channel])
        self.assertEqual(self.channel.modes.get("v"), {renamed})
        self.assertIn("v", renamed.channels[self.channel])
        self.send.assert_called_once_with("-m", ("-v", renamed))

    def test_queued_renames_only_retarget_status_arguments(self):
        self.register(self.channel)
        hooks.mode_change.func(self.cli, "irc.example", "#game", "+bv", "guest", "guest", tags={})
        hooks.on_nick_change.func(self.cli, "guest!ident@guest.example", "middle", tags={})
        hooks.on_nick_change.func(self.cli, "middle!ident@guest.example", "final", tags={})
        renamed = users.get("final")
        self.channel.dispatch_queue()
        self.assertEqual(set(self.channel.modes["b"]), {"guest"})
        self.assertEqual(self.channel.modes["v"], {renamed})
        self.send.assert_called_once_with("-m", ("-v", renamed))

    def test_queued_voice_expires_when_nick_is_reused_after_part(self):
        self.start_bot("")
        self.register(self.channel)
        self.change()
        hooks.part_chan.func(self.cli, "guest!ident@guest.example", "#game", tags={})
        with patch.object(users.User, "update_account_data"):
            hooks.join_chan.func(self.cli, "guest!other@other.example", "#game", "other", tags={})
        replacement = users.get("guest")
        hooks.end_who.func(self.cli, "irc.example", "bot", "#game", "End of WHO", tags={})
        self.assertNotIn("v", replacement.channels[self.channel])
        self.assertNotIn("v", self.channel.modes)
        self.send.assert_called_once_with("-m")

    def test_deferred_voice(self):
        self.change()
        self.send.assert_not_called()
        self.join(self.channel)
        self.check_voice()
        self.send.assert_called_once_with("-m", ("-v", self.user))

    def test_startup_voice(self):
        self.check_startup_voice("q")

    def test_startup_voice_without_quiet_list(self):
        self.check_startup_voice("")

    def start_bot(self, quiet_mode):
        callbacks = {name: listeners.copy() for name, listeners in events.EVENT_CALLBACKS.items()}
        self.enterContext(patch.dict(events.EVENT_CALLBACKS, callbacks))
        self.enterContext(patch.object(wolfgame.signal, "signal"))
        self.enterContext(patch.object(wolfgame, "db")).get_pre_restart_state.return_value = []
        self.enterContext(patch.object(wolfgame, "expire_tempbans"))
        self.enterContext(patch.object(wolfgame, "reset"))
        ircd = self.enterContext(patch.object(wolfgame, "get_ircd")).return_value
        ircd.quiet_mode = quiet_mode
        ircd.quiet_prefix = ""
        wolfgame.connect_callback()

    def test_missing_startup_quiet_reply(self):
        self.check_incomplete_startup(mode=True, quiet=False)

    def test_missing_startup_mode(self):
        self.check_incomplete_startup(mode=False, quiet=True)

    def test_missing_startup_both(self):
        self.check_incomplete_startup(mode=False, quiet=False)

    def check_incomplete_startup(self, *, mode, quiet):
        self.start_bot("q")
        self.register(self.channel)
        self.channel.modes["v"] = {self.user}
        self.user.channels[self.channel].add("v")
        if mode:
            hooks.mode_change.func(self.cli, "op!ident@host.example", "#game", "+m", tags={})
        if quiet:
            hooks.handle_endlistmode(self.cli, "#game", "q")
        hooks.end_who.func(self.cli, "irc.example", "bot", "#game", "End of WHO", tags={})
        self.send.assert_not_called()
        self.check_voice()
        self.assertFalse(self.user.sets)

    def test_server_voice_without_quiet_reply(self):
        self.start_bot("q")
        self.register(self.channel)
        self.change()
        hooks.end_who.func(self.cli, "irc.example", "bot", "#game", "End of WHO", tags={})
        self.check_voice()
        self.send.assert_called_once_with("-m", ("-v", self.user))
        self.change("bot!bot@bot.example", "-v")
        self.send.assert_called_once()
        self.assertFalse(self.user.sets)

    def test_late_quiet_cleanup_skips_rejoined_member(self):
        self.start_bot("q")
        self.register(self.channel)
        self.channel.modes["v"] = {self.user}
        self.user.channels[self.channel].add("v")
        hooks.end_who.func(self.cli, "irc.example", "bot", "#game", "End of WHO", tags={})
        raw = "guest!ident@guest.example"
        hooks.part_chan.func(self.cli, raw, "#game", tags={})
        with patch.object(users.User, "update_account_data"):
            hooks.join_chan.func(self.cli, raw, "#game", "guest", tags={})
        self.change("op!ident@host.example")
        hooks.handle_endlistmode(self.cli, "#game", "q")
        self.send.assert_called_once_with("-m")
        self.assertIn("v", users.get("guest").channels[self.channel])

    def test_late_quiet_cleanup_after_nick_change(self):
        self.check_late_quiet_cleanup(rename=True)

    def test_late_quiet_cleanup_after_account_change(self):
        self.check_late_quiet_cleanup(rename=False)

    def check_late_quiet_cleanup(self, rename):
        self.start_bot("q")
        hooks.Features.MODES = "3"
        self.send.side_effect = channels.Channel.mode.__get__(self.channel)
        self.register(self.channel)
        self.channel.modes["v"] = {self.user}
        self.user.channels[self.channel].add("v")
        hooks.mode_change.func(self.cli, "op!ident@host.example", "#game", "+m", tags={})
        hooks.end_who.func(self.cli, "irc.example", "bot", "#game", "End of WHO", tags={})
        self.send.assert_not_called()

        raw = "guest!ident@guest.example"
        if rename:
            hooks.on_nick_change.func(self.cli, raw, "renamed", tags={})
            current = users.get("renamed")
        else:
            hooks.on_account_change.func(self.cli, raw, "newaccount", tags={})
            current = users.get("guest", account="newaccount")
        hooks.handle_endlistmode(self.cli, "#game", "q")
        self.cli.send.assert_called_once_with("MODE", "#game", "-mv " + current.nick)
        self.assertEqual(self.channel.modes["v"], {current})
        self.assertIn("v", current.channels[self.channel])
        self.assertFalse(current.sets)
        hooks.mode_change.func(self.cli, "bot!bot@bot.example", "#game", "-mv", current.nick, tags={})
        self.assertNotIn("v", current.channels[self.channel])
        self.assertNotIn("v", self.channel.modes)
        self.send.assert_called_once()

    def test_who_before_server_mode_early_quiet_list(self):
        self.check_who_first(early=True)

    def test_who_before_server_mode_late_quiet_list(self):
        self.check_who_first(early=False)

    def check_who_first(self, early):
        self.start_bot("q")
        self.register(self.channel)
        self.channel.modes["v"] = {self.user}
        self.user.channels[self.channel].add("v")
        quiet = "guest!*@*"
        self.channel.modes["q"] = {quiet: (None, 0)}
        if early:
            hooks.handle_endlistmode(self.cli, "#game", "q")
        hooks.end_who.func(self.cli, "irc.example", "bot", "#game", "End of WHO", tags={})
        self.send.assert_not_called()

        hooks.mode_change.func(self.cli, "irc.example", "#game", "+m", tags={})
        self.send.assert_any_call("-m", ("-v", self.user))
        self.change("bot!bot@bot.example", "-v")
        if not early:
            hooks.handle_endlistmode(self.cli, "#game", "q")
        changes = [change for call in self.send.call_args_list for change in call.args]
        self.assertCountEqual(changes, ["-m", ("-v", self.user), ("-q", quiet)])

    def check_startup_voice(self, quiet_mode):
        self.start_bot(quiet_mode)

        self.change()
        if quiet_mode:
            hooks.handle_endlistmode(self.cli, "#game", quiet_mode)
        self.register(self.channel)
        self.send.assert_not_called()
        hooks.end_who.func(self.cli, "irc.example", "bot", "#game", "End of WHO", tags={})
        self.check_voice()
        self.send.assert_called_once_with("-m", ("-v", self.user))

        self.change("bot!bot@bot.example", "-v")
        self.send.reset_mock()
        self.change()
        self.send.assert_called_once_with("-m", ("-v", self.user))

    def test_server_moderation_then_human_voice_before_who(self):
        self.start_bot("")
        hooks.mode_change.func(self.cli, "irc.example", "#game", "+m", tags={})
        self.change("op!ident@host.example")
        self.register(self.channel)
        self.send.assert_not_called()

        hooks.end_who.func(self.cli, "irc.example", "bot", "#game", "End of WHO", tags={})
        self.check_voice()
        self.send.assert_called_once_with("-m")

    def test_who_already_reports_human_voice(self):
        self.start_bot("")
        hooks.mode_change.func(self.cli, "irc.example", "#game", "+m", tags={})
        self.change("op!ident@host.example")
        users._users.add(self.user)
        hooks.who_reply.func(self.cli, "irc.example", "bot", "#game", "ident", "guest.example",
                             "irc.example", "guest", "H+", "0 Guest", tags={})
        self.check_voice()
        self.send.assert_not_called()
        hooks.end_who.func(self.cli, "irc.example", "bot", "#game", "End of WHO", tags={})
        self.check_voice()
        self.send.assert_called_once_with("-m")

    def test_replay_corrects_only_server_granted_voice(self):
        self.start_bot("q")
        other = users.User(self.cli, "other", "ident", "other.example", "other")
        users._users.add(other)
        self.channel.users.add(other)
        other.channels[self.channel] = set()
        self.register(self.channel)
        self.channel.modes["v"] = {self.user}
        self.user.channels[self.channel].add("v")

        hooks.mode_change.func(self.cli, "irc.example", "#game", "+m", tags={})
        hooks.mode_change.func(self.cli, "irc.example", "#game", "+v", "other", tags={})
        self.change("op!ident@host.example", "+mv")
        hooks.end_who.func(self.cli, "irc.example", "bot", "#game", "End of WHO", tags={})
        hooks.handle_endlistmode(self.cli, "#game", "q")
        self.check_voice()
        self.assertIn(other, self.channel.modes["v"])
        self.assertIn("v", other.channels[self.channel])
        self.send.assert_called_once_with(("-v", other))

    def test_server_removes_absent_moderation(self):
        self.register(self.channel)
        hooks.mode_change.func(self.cli, "irc.example", "#game", "-m+v", "guest", tags={})
        hooks.current_modes.func(self.cli, "irc.example", "bot", "#game", "+i", tags={})
        self.assertNotIn("m", self.channel.modes)
        self.channel.dispatch_queue()
        self.assertNotIn("m", self.channel.modes)
        self.assertIn("i", self.channel.modes)
        self.check_voice()
        self.send.assert_called_once_with("-m", ("-v", self.user))

    def test_human_moderation_after_who_without_quiet_list(self):
        self.start_bot("")
        self.register(self.channel)
        hooks.end_who.func(self.cli, "irc.example", "bot", "#game", "End of WHO", tags={})
        hooks.mode_change.func(self.cli, "op!ident@host.example", "#game", "+m", tags={})
        self.assertIn("m", self.channel.modes)
        self.send.assert_not_called()

    def test_human_voice_before_who_without_quiet_list(self):
        self.start_bot("")
        self.change("op!ident@host.example")
        self.register(self.channel)
        hooks.end_who.func(self.cli, "irc.example", "bot", "#game", "End of WHO", tags={})
        self.check_voice()
        self.send.assert_not_called()

    def test_human_voice_after_who_before_quiet_list(self):
        self.start_bot("q")
        self.register(self.channel)
        hooks.end_who.func(self.cli, "irc.example", "bot", "#game", "End of WHO", tags={})
        self.change("op!ident@host.example")
        hooks.handle_endlistmode(self.cli, "#game", "q")
        self.check_voice()
        self.send.assert_called_once_with("-m")

    def test_human_voice(self):
        self.join(self.channel)
        self.change("op!ident@host.example")
        self.check_voice()
        self.send.assert_not_called()

    def test_other_channel(self):
        other = channels.Channel("#other", self.cli)
        channels._channels["#other"] = other
        self.join(other)
        self.change(channel="#other")
        self.assertIn(self.user, other.modes.get("v", set()))
        self.assertIn("v", self.user.channels[other])
        self.send.assert_not_called()
