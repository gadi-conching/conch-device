# conch-device

Play a voice adventure on a small voice device: a board with a microphone, a speaker and Wi-Fi.

[Conch](https://conch.ing) is a platform where anyone can create interactive adventures and play them by voice. conch-device is a way in with no phone and no computer: you talk to the board, and the adventure answers.

It is made for ESP32-S3 boards that run the stock open [XiaoZhi firmware](https://github.com/78/xiaozhi-esp32). The firmware is not changed. The board is only told to talk to this server.

## Status

Early. Started in December 2026.

- **Works today,** tried on one real board (a Spotpear ESP32S3-MAX35-TV with its factory firmware):
  - An echo test. The board connects to this server with no sign-up code, and hears its own microphone played back.
  - Listening. The board's speech is turned into text and shown on its screen.
- **Not done yet:** the game and the game's voices.

## How the board finds this server

On every start the board asks one settings address where to connect. Out of the box that is the XiaoZhi cloud. The board's Wi-Fi setup page has a "Custom OTA URL" field: put this server's address there and the board asks this server instead.

```
board
  |  POST /device/ota/      "where do I connect?"
  |  WebSocket /device/ws   Opus sound both ways, small JSON messages
conch-device (this repository)
```

## Echo test

You need [uv](https://docs.astral.sh/uv/), and the board on the same Wi-Fi as your computer.

```
uv run uvicorn --factory conch_device.echo_app:create_echo_app --host 0.0.0.0 --port 8090
```

1. Put the board in Wi-Fi setup and open its setup page.
2. In "Custom OTA URL" enter `http://<your computer's address>:8090/device/ota/` and save.
3. The board restarts and shows no sign-up code.
4. Wake it and talk for three seconds. It plays your voice back.

The echo server accepts any board that reaches it. Never run it on a public server.

## Listening test

The board's speech goes to the same live speech-to-text session the Conch website uses, and each finished line is shown on the board's screen. The player is a guest: a new player each time, with no saved game.

This needs the hosted Conch backend, which is a separate, closed-source service. Three settings, all required:

- `CONCH_API_URL`: the Conch backend's address.
- `CONCH_PHONE_SECRET`: the secret Conch signs guests in with.
- `LISTEN_SILENCE_SECONDS`: how long a board may say nothing before it is hung up on. Listening is paid for while it is open, so there is no default.

```
uv run uvicorn --factory conch_device.app:app_from_environment --host 0.0.0.0 --port 8090 --env-file .env
```

Anyone who can reach this server gets a guest and listening time on that Conch account. Until boards are paired to accounts, run it on a private network only.

## Tests

```
uv run pytest
uv run ruff check .
```

## License

MIT, see [LICENSE](LICENSE).
