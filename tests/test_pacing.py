import pytest

from conch_device.pacing import Pacer

FRAME = 0.06
LEAD = 0.6


def _send(pacer: Pacer, now: float, count: int) -> tuple[float, list[float]]:
    """Send ``count`` packets, waiting as told. Returns the time and the waits."""
    waits: list[float] = []
    for _ in range(count):
        wait = pacer.sent(now)
        waits.append(wait)
        now += wait
    return now, waits


def test_the_first_packets_go_out_at_once_to_fill_the_boards_buffer():
    _, waits = _send(Pacer(LEAD, FRAME), now=100.0, count=10)
    assert waits == pytest.approx([0.0] * 10, abs=1e-9)


def test_after_that_packets_go_out_at_playing_speed():
    _, waits = _send(Pacer(LEAD, FRAME), now=100.0, count=30)
    assert waits[10:] == pytest.approx([FRAME] * 20)


def test_the_buffer_never_holds_more_than_the_lead_even_across_lines():
    pacer = Pacer(LEAD, FRAME)
    now, _ = _send(pacer, now=100.0, count=25)  # one line
    played_until = 100.0 + 25 * FRAME
    assert played_until - now == pytest.approx(LEAD)
    now, waits = _send(pacer, now=now, count=5)  # the next line, right behind it
    assert waits == pytest.approx([FRAME] * 5)  # no second head start


def test_a_late_send_is_caught_up_not_added_to():
    pacer = Pacer(LEAD, FRAME)
    now, _ = _send(pacer, now=100.0, count=20)
    late = now + 0.2  # the server was busy for a moment
    assert pacer.sent(late) == 0.0  # the buffer ran down: send the next at once


def test_after_a_pause_the_buffer_is_filled_again():
    pacer = Pacer(LEAD, FRAME)
    now, _ = _send(pacer, now=100.0, count=20)
    _, waits = _send(pacer, now=now + 5.0, count=10)  # the board played it all out
    assert waits == pytest.approx([0.0] * 10, abs=1e-9)


def test_what_is_left_to_play_is_the_lead_then_runs_down_to_nothing():
    pacer = Pacer(LEAD, FRAME)
    now, _ = _send(pacer, now=100.0, count=25)
    assert pacer.left_to_play(now) == pytest.approx(LEAD)
    assert pacer.left_to_play(now + 0.25) == pytest.approx(LEAD - 0.25)
    assert pacer.left_to_play(now + 9.0) == 0.0
