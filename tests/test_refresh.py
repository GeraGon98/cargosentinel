from cargosentinel.web.refresh import ExternalEventsRefresher


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_refreshes_again_only_after_ttl():
    calls, clock = [], FakeClock()
    refresher = ExternalEventsRefresher(
        lambda: calls.append(clock.now), ttl_seconds=600, clock=clock, run_in_background=False
    )

    assert refresher.trigger() == "started"
    clock.now = 599
    assert refresher.trigger() == "fresh"
    clock.now = 600
    assert refresher.trigger() == "started"
    assert calls == [0.0, 600]


def test_a_failing_refresh_never_raises_and_still_waits_the_ttl():
    clock = FakeClock()

    def boom():
        raise RuntimeError("fuente caída")

    refresher = ExternalEventsRefresher(boom, clock=clock, run_in_background=False)

    assert refresher.trigger() == "started"
    clock.now = 10
    assert refresher.trigger() == "fresh"
