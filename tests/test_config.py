import pytest

from conch_device.config import load_settings

GOOD = {
    "CONCH_API_URL": "https://conch.example/",
    "CONCH_PHONE_SECRET": "s",
    "CONCH_WEB_URL": "https://site.example/",
    "LISTEN_SILENCE_SECONDS": "45",
    "ALLOWED_BOARDS": "any",
    "TIME_ZONE": "Asia/Tokyo",
}


def test_settings_are_read_from_the_environment():
    settings = load_settings(GOOD)
    assert settings.conch_api_url == "https://conch.example"
    assert settings.conch_secret == "s"
    assert settings.conch_web_url == "https://site.example"
    assert settings.listen_silence_seconds == 45
    assert settings.allowed_boards is None  # "any": every board may play
    assert settings.time_zone.key == "Asia/Tokyo"


@pytest.mark.parametrize("missing", list(GOOD))
def test_every_setting_is_required_and_named_when_missing(missing):
    env = {key: value for key, value in GOOD.items() if key != missing}
    with pytest.raises(ValueError, match=missing):
        load_settings(env)


@pytest.mark.parametrize("bad", ["0", "-3", "soon"])
def test_the_silence_limit_must_be_a_positive_number(bad):
    with pytest.raises(ValueError, match="LISTEN_SILENCE_SECONDS"):
        load_settings({**GOOD, "LISTEN_SILENCE_SECONDS": bad})


def test_the_boards_that_may_play_can_be_listed():
    env = {**GOOD, "ALLOWED_BOARDS": f" {'a' * 64}, {'B' * 64} "}
    assert load_settings(env).allowed_boards == frozenset({"a" * 64, "b" * 64})


@pytest.mark.parametrize("bad", ["yes", "a" * 63, f"{'a' * 64},oops", ","])
def test_a_list_of_boards_that_is_not_board_codes_is_refused(bad):
    with pytest.raises(ValueError, match="ALLOWED_BOARDS"):
        load_settings({**GOOD, "ALLOWED_BOARDS": bad})


def test_a_time_zone_that_does_not_exist_is_refused():
    with pytest.raises(ValueError, match="TIME_ZONE"):
        load_settings({**GOOD, "TIME_ZONE": "Mars/Olympus"})
