import pytest

from conch_device.config import load_settings

GOOD = {
    "CONCH_API_URL": "https://conch.example/",
    "CONCH_PHONE_SECRET": "s",
    "CONCH_WEB_URL": "https://site.example/",
    "LISTEN_SILENCE_SECONDS": "45",
}


def test_settings_are_read_from_the_environment():
    settings = load_settings(GOOD)
    assert settings.conch_api_url == "https://conch.example"
    assert settings.conch_secret == "s"
    assert settings.conch_web_url == "https://site.example"
    assert settings.listen_silence_seconds == 45


@pytest.mark.parametrize("missing", list(GOOD))
def test_every_setting_is_required_and_named_when_missing(missing):
    env = {key: value for key, value in GOOD.items() if key != missing}
    with pytest.raises(ValueError, match=missing):
        load_settings(env)


@pytest.mark.parametrize("bad", ["0", "-3", "soon"])
def test_the_silence_limit_must_be_a_positive_number(bad):
    with pytest.raises(ValueError, match="LISTEN_SILENCE_SECONDS"):
        load_settings({**GOOD, "LISTEN_SILENCE_SECONDS": bad})
