from conch_device.identity import board_code

MAC = "AA:BB:CC:00:11:22"
OWN_ID = "11111111-2222-4333-8444-555555555555"


def test_a_board_is_known_by_its_address_and_its_own_id_together():
    code = board_code({"device-id": MAC, "client-id": OWN_ID})
    assert code == board_code({"device-id": MAC.lower(), "client-id": OWN_ID.upper()})
    assert len(code) == 64
    assert "aabbcc" not in code.replace(":", "") and OWN_ID not in code


def test_another_board_or_another_own_id_is_another_player():
    code = board_code({"device-id": MAC, "client-id": OWN_ID})
    assert code != board_code({"device-id": "AA:BB:CC:00:11:23", "client-id": OWN_ID})
    assert code != board_code({"device-id": MAC, "client-id": OWN_ID[:-1] + "6"})


def test_a_board_that_does_not_say_both_cannot_be_told_apart():
    # The address alone is not secret: anyone nearby could claim it.
    assert board_code({"device-id": MAC}) is None
    assert board_code({"client-id": OWN_ID}) is None
    assert board_code({"device-id": MAC, "client-id": "  "}) is None
