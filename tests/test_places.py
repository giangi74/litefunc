"""Who runs, and who waits for its turn."""

import asyncio

import pytest

from litefunc.places import Places


@pytest.fixture
def play():
    """Runs a scenario with a way to ask for places, which gives the names of who got one, in order."""

    def _play(places, scenario):
        got, tasks = [], {}

        async def ask(*names):
            """Each name is that of a deployment, and maybe a number: a, a2, a3."""
            for name in names:

                async def take(name=name):
                    await places.take(name[0])
                    got.append(name)

                tasks[name] = asyncio.create_task(take())
            await settle()

        async def run():
            await scenario(ask, got, tasks)

        asyncio.run(asyncio.wait_for(run(), 10))

    return _play


async def settle():
    for _ in range(10):
        await asyncio.sleep(0)


def test_the_last_place_is_for_the_others(play):
    async def scenario(ask, got, tasks):
        await ask("a1", "a2", "a3", "a4", "a5")
        assert got == ["a1", "a2", "a3"]
        await ask("b")
        assert got == ["a1", "a2", "a3", "b"]

    places = Places(4, 20)
    places.shared = True
    play(places, scenario)


@pytest.mark.parametrize("concurrent, shared", [(4, False), (1, True), (1, False)])
def test_nobody_else_to_leave_a_place_to(play, concurrent, shared):
    async def scenario(ask, got, tasks):
        await ask("a1", "a2", "a3", "a4", "a5")
        assert len(got) == concurrent

    places = Places(concurrent, 20)
    places.shared = shared
    play(places, scenario)


def test_who_uses_fewer_goes_first(play):
    async def scenario(ask, got, tasks):
        await ask("a1", "a2", "a3", "b1")
        await ask("a4", "b2", "c")
        places.give_back("a")
        await settle()
        assert got[4:] == ["c"]
        places.give_back("a")
        await settle()
        assert got[4:] == ["c", "a4"]  # one each: who asked first

    places = Places(4, 20)
    places.shared = True
    play(places, scenario)


def test_equal_use_goes_by_arrival(play):
    async def scenario(ask, got, tasks):
        await ask("a", "b", "c", "d", "e")
        for name in "abcd":
            places.give_back(name)
            await settle()
        assert got == ["a", "b", "c", "d", "e"]

    places = Places(1, 20)
    places.shared = True
    play(places, scenario)


def test_a_full_queue_refuses_only_its_own():
    places = Places(4, 2)
    places.shared = True
    assert [places.admit("a") for _ in range(6)] == [True] * 5 + [False]
    assert places.admit("b")
    places.leave("a")
    places.enter("a")  # it was already in: never refused
    places.enter("a")
    assert not places.admit("a")
    for _ in range(2):
        places.leave("a")
    assert places.admit("a")


def test_a_cancelled_wait_leaves_nothing(play):
    async def scenario(ask, got, tasks):
        await ask("a1", "a2", "a3", "a4")
        assert got == ["a1"]
        tasks["a2"].cancel()
        await settle()
        assert len(places.queue) == 2
        places.give_back("a")  # a3 has its place, but has not been told yet
        tasks["a3"].cancel()
        await settle()
        assert got == ["a1", "a4"]
        places.give_back("a")
        assert (places.running.total(), places.queue) == (0, [])
        await ask("a5")
        assert got == ["a1", "a4", "a5"]

    places = Places(1, 20)
    play(places, scenario)


def test_new_limits(play):
    async def scenario(ask, got, tasks):
        await ask("a1", "a2", "a3", "a4", "a5")
        places.limit(3, 20)
        await settle()
        assert got == ["a1", "a2", "a3"]
        places.limit(1, 20)
        for _ in range(2):
            places.give_back("a")
            await settle()
            assert len(got) == 3
        places.give_back("a")
        await settle()
        assert got == ["a1", "a2", "a3", "a4"]

    places = Places(1, 20)
    play(places, scenario)
