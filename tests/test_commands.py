import pytest

from conch_device.commands import Change, Report, command


@pytest.mark.parametrize(
    ("said", "wanted"),
    [
        ("Louder.", Change("volume", by=10)),
        ("volume up", Change("volume", by=10)),
        ("Turn it up, please!", Change("volume", by=10)),
        ("quieter", Change("volume", by=-10)),
        ("Volume down.", Change("volume", by=-10)),
        ("turn it down", Change("volume", by=-10)),
        ("Volume 50", Change("volume", to=50)),
        ("volume to 135", Change("volume", to=100)),
        ("brighter", Change("brightness", by=20)),
        ("Dimmer.", Change("brightness", by=-20)),
        ("brightness 5", Change("brightness", to=5)),
        ("Battery?", Report()),
        ("status", Report()),
    ],
)
def test_a_few_plain_words_are_for_the_board_itself(said, wanted):
    assert command(said) == wanted


@pytest.mark.parametrize(
    "said",
    [
        "The music gets louder as I walk in",
        "turn it up to the guard",
        "check the battery in the torch",
        "volume",
        "",
    ],
)
def test_anything_more_than_those_words_is_a_line_for_the_game(said):
    assert command(said) is None
