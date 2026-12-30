"""A kernel that can say how it got to where it is."""

from unrun import guest


class TellingGuest(guest.Guest):
    async def _answer(self, stream, ident, parent):
        if parent["content"]["do"] != "tell":
            return await super()._answer(stream, ident, parent)
        watch = self._watch
        held = watch.condition if watch and watch.state == "held" else None
        said = {"cells": self._kernel.shell.user_ns["In"][1:], "held": held}
        self._kernel.session.send(stream, "unrun_reply", said, parent, ident)


if __name__ == "__main__":
    guest.Guest = TellingGuest
    guest.main()
