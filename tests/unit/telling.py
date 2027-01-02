"""A kernel that can say how it got to where it is."""

from unrun import guest


class TellingGuest(guest.Guest):
    def __init__(self, kernel):
        super().__init__(kernel)
        # What was asked in which cell, for those that were held or went on with a fix.
        self._asked = []
        self._fixed = {}

    def _clear_up(self, result):
        super()._clear_up(result)
        if any(asked.get("fix") for asked in self._asked):
            self._fixed[self._cell()] = self._asked
        self._asked = []

    def _cell(self):
        return len(self._kernel.shell.user_ns["In"]) - 1

    async def _answer(self, stream, ident, parent):
        content = parent["content"]
        if content["do"] in ("watch", "go"):
            self._asked.append(content)
        if content["do"] != "tell":
            return await super()._answer(stream, ident, parent)
        asked = dict(self._fixed)
        if self._watch and self._watch.state in ("held", "ready"):
            asked[self._cell()] = self._asked
        said = {"cells": self._kernel.shell.user_ns["In"][1:], "asked": asked}
        self._kernel.session.send(stream, "unrun_reply", said, parent, ident)


if __name__ == "__main__":
    guest.LIBRARIES += (__file__,)
    guest.Guest = TellingGuest
    guest.main()
