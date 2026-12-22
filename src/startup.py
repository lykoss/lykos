"""One-shot channel cleanup after the initial WHO."""

from __future__ import annotations

import re
import threading
from weakref import WeakValueDictionary

from src import channels, users
from src.context import Features
from src.events import EventListener

# Allow a short grace period for services to grant op and for list replies.
STARTUP_GRACE_SECONDS = 10


class StartupModes:
    def __init__(self, ircd):
        self.ircd = ircd
        self.channel = None
        self.finished = False
        self.voice_done = False
        self.keep_moderation = False
        self.quiets = None if ircd.quiet_mode else {}
        # Membership status sets survive nick/account swaps but not rejoining.
        self.voiced: WeakValueDictionary[int, set[str]] = WeakValueDictionary()
        self.granted: WeakValueDictionary[int, set[str]] = WeakValueDictionary()
        self.lock = threading.RLock()
        self.timer = threading.Timer(STARTUP_GRACE_SECONDS, self.close)
        self.timer.daemon = True
        self.listeners = {
            "mode_change": EventListener(self.mode_change),
            "reset": EventListener(self.reset),
            "sync_modes": EventListener(self.sync_modes, priority=0),
        }
        if ircd.quiet_mode:
            self.listeners["end_listmode"] = EventListener(self.end_listmode)
        for name, listener in self.listeners.items():
            listener.install(name)

    def close(self):
        # The timer only retires listeners. IRC writes stay on the event thread.
        with self.lock:
            if self.finished:
                return
            self.finished = True
            self.timer.cancel()
            for name, listener in self.listeners.items():
                listener.remove(name)

    def reset(self, event, var):
        if var is not None:
            self.close()

    def who_end(self, channel):
        self.channel = channel
        voice = Features.PREFIX["+"]
        for user in channel.modes.get(voice, ()):
            status = user.channels[channel]
            if id(status) not in self.granted:
                self.voiced[id(status)] = status
        self.apply()
        if not self.finished:
            self.timer.start()

    @staticmethod
    def has_op(channel):
        # PREFIX is ordered from highest rank down through operator (@).
        ranks = list(Features.PREFIX)
        if "@" not in ranks:
            return False
        op_modes = {Features.PREFIX[p] for p in ranks[:ranks.index("@") + 1]}
        return bool(op_modes.intersection(users.Bot.channels.get(channel, ())))

    def sync_modes(self, event):
        # Server MODEs trigger sync after registry updates, possibly before
        # who_end. Only let the regular sync own cleanup if it can send now.
        channel = channels.Main
        if channel.game_state is not None:
            self.close()
            return
        if self.has_op(channel):
            self.voice_done = True
            self.apply()
            return

        event.stop_processing = True
        self.voice_done = False
        self.keep_moderation = event.data.get("preserve_moderation", False)
        self.voiced.clear()
        self.granted.clear()
        for user in channel.modes.get(Features.PREFIX["+"], ()):
            status = user.channels[channel]
            if user in event.data.get("preserve_voice", ()):
                self.granted[id(status)] = status
            else:
                self.voiced[id(status)] = status

    def mode_change(self, event, actor, target):
        if target is not channels.Main or event.data["from_server"]:
            return
        for user in event.data.get("voice_grants", ()):
            status = user.channels[target]
            self.granted[id(status)] = status
            self.voiced.pop(id(status), None)
        if event.data.get("moderation_changed"):
            self.keep_moderation = True
        self.apply()

    def end_listmode(self, event, channel, mode):
        if channel is channels.Main and mode == self.ircd.quiet_mode and self.quiets is None:
            pattern = re.compile(r"^" + re.escape(self.ircd.quiet_prefix) + r".+!\*@\*$")
            self.quiets = {mask: entry for mask, entry in channel.modes.get(mode, {}).items()
                           if pattern.match(mask)}
            self.apply()

    def apply(self):
        with self.lock:
            channel = self.channel
            if self.finished or channel is None:
                return
            if channel is not channels.Main or channel.game_state is not None:
                self.close()
                return
            if self.voice_done and self.quiets == {}:
                self.close()
                return

            if not self.has_op(channel):
                return

            changes: list[str | tuple[str, users.User | str]] = []
            if not self.voice_done:
                self.voice_done = True
                if not self.keep_moderation:
                    changes.append("-m")
                voice = Features.PREFIX["+"]
                for user in channel.modes.get(voice, ()):
                    if id(user.channels[channel]) in self.voiced:
                        changes.append(("-" + voice, user))

            if self.quiets is not None:
                mode = self.ircd.quiet_mode
                # Each +q stores a fresh tuple, even for the same setter and second.
                for mask, entry in self.quiets.items():
                    if channel.modes.get(mode, {}).get(mask) is entry:
                        changes.append(("-" + mode, mask))
                self.close()
            if changes:
                channel.mode(*changes)
