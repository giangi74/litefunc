"""Who runs, and who waits for its turn: a deployment with too many calls must not stop the others."""

import asyncio
from collections import Counter


class Places:
    """
    `who` is the name of a deployment, or None for the draft of a function. Each one has its own queue. When a place is
    free, it goes to who is using fewer of them; if equal, to who has waited longer.
    """

    def __init__(self, concurrent: int, waiting: int):
        self.concurrent, self.waiting = concurrent, waiting  # how many run together, and how many of each one can wait
        self.shared = False  # with more than one deployment in service, the last place is never for who has all the others
        self.admitted: Counter[str | None] = Counter()  # the calls that are here, between those that run and those that wait
        self.running: Counter[str | None] = Counter()
        self.queue: list[tuple[str | None, asyncio.Future]] = []

    @property
    def most(self) -> int:
        """How many places one can use."""
        return max(1, self.concurrent - 1) if self.shared else self.concurrent

    def limit(self, concurrent: int, waiting: int) -> None:
        """What already runs goes on to the end."""
        self.concurrent, self.waiting = concurrent, waiting
        self._advance()

    def admit(self, who: str | None) -> bool:
        """Lets a call in, unless too many of the same deployment are here. Who gets in must `leave`."""
        if self.admitted[who] >= self.most + self.waiting:
            return False
        self.enter(who)
        return True

    def enter(self, who: str | None) -> None:
        """For who was already in: it is never refused."""
        self.admitted[who] += 1

    def leave(self, who: str | None) -> None:
        self.admitted[who] -= 1

    async def take(self, who: str | None) -> None:
        """Waits for a place, which must be given back."""
        turn = asyncio.get_running_loop().create_future()
        self.queue.append((who, turn))
        self._advance()
        try:
            await turn
        except asyncio.CancelledError:
            if turn.cancelled():
                self._advance()  # out of the queue
            else:  # the place had just arrived
                self.give_back(who)
            raise

    def give_back(self, who: str | None) -> None:
        self.running[who] -= 1
        self._advance()

    def _advance(self) -> None:
        self.queue = [(who, turn) for who, turn in self.queue if not turn.done()]
        while self.running.total() < self.concurrent:
            ready = [(self.running[who], n) for n, (who, _) in enumerate(self.queue) if self.running[who] < self.most]
            if not ready:
                return
            who, turn = self.queue.pop(min(ready)[1])
            self.running[who] += 1
            turn.set_result(None)
