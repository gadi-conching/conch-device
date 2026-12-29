# conch-device

Play a voice adventure on a small voice device: a board with a microphone, a speaker and Wi-Fi.

[Conch](https://conch.ing) is a platform where anyone can create interactive adventures and play them by voice. conch-device is a way in with no phone and no computer: you talk to the board, and the adventure answers.

It is made for ESP32-S3 boards that run the stock open [XiaoZhi firmware](https://github.com/78/xiaozhi-esp32). The firmware is not changed. The board is only told to talk to this server.

## Status

Early. Started in December 2026. One real board so far: a Spotpear ESP32S3-MAX35-TV with its seller's firmware.

**Tried on that board, and working:**

- An echo test: the board connects with no sign-up code and hears its own microphone played back.
- Waking the board is a hello to Conch's host. She answers first and talks with the player about what to play. The adventure she opens is played, in the game's own voices, and each thing the player says is played as a turn.
- Written and covered by tests, not yet tried on a board: the same visit as on the Conch website. At the door of the adventure she opens, the narrator answers about it, the player picks who to be, and he starts it or sends them back. When the host agrees to build a new adventure, an empty space opens and she builds in it what the player asks for. When an adventure ends, the host receives the player again.
- A few words are for the board itself and never reach the game. "Volume up" was tried. See "Words for the board" below.
- The board is answered the moment it connects, while signing in and the rest are got ready side by side.
- Running on a public host, with a list of the boards that may play.
- A standby screen of our own, set through the board's own page with no flashing ([board setup](docs/board-setup.md)).

**Built, not yet tried on a board:**

- A board is the same player every time, so the game it left in an adventure is still there: at that adventure's door the narrator offers to carry on. It is told apart by its hardware address and the id its firmware keeps, blended into one code. Neither is sent to Conch. A board that sends only one of the two plays as a guest and starts over.
- The short sounds for picking up, dropping and using things. The website keeps the list of Conch's sounds (`/api/sounds`), and the board plays any sound in it, so a new one needs no change here.
- A new game begins with the intro sound the website plays, then its prologue. A game carried on has none.
- When Conch, the speech service or this server fails, the board shows a line saying so before it is hung up on.
- "Brighter", "dimmer" and "status".
- A board that can change its screen's theme is asked for the dark one when it connects, so listening and speaking are not on a white screen.

**Not done yet:** cutting in while the board speaks, and pairing a board to a Conch account.

**Turned off:** the sound of the place and the door's music. The board plays one stream and goes quiet while it listens, so the sound stopped and started with every line. The code that mixes it is still here (`conch_device/background.py`), unused.

**Tried and failed:** changing the wake words. See [what we learned from the board](docs/notes-from-the-board.md).

## More to read

- [Setting up a board](docs/board-setup.md): pointing it at the server, letting it in, the standby screen.
- [What we learned from the board](docs/notes-from-the-board.md): the things that cost time to find out.
- [AGENTS.md](AGENTS.md): how the code is laid out and the rules for changing it, for coding agents and people.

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

## Playing

Wake the board and Conch's host says hello. Tell her what you feel like playing, or that you want to build an adventure of your own. At the door of the one she opens, the narrator tells you about it and starts it when you say so. The board's speech goes to the same live speech-to-text session the Conch website uses, each finished line is played as a turn, and the reply is spoken in the game's own voices.

This needs the hosted Conch backend, which is a separate, closed-source service, and its secret. Six settings, all required. Copy `.env.example` to `.env` and fill it in:

- `CONCH_API_URL`: the Conch backend's address.
- `CONCH_WEB_URL`: the Conch website's address. The list of sounds (`/api/sounds`) and the sound files are fetched from it.
- `ALLOWED_BOARDS`: who may play. `any` lets every board in, which is only right on a private network. Otherwise the codes of the boards that may, separated by commas. A board that is turned away has its code printed, so it can be added.
- `TIME_ZONE`: where the boards are, like `Europe/Paris`. The board sets the clock on its screen from this server, which may run in another part of the world.
- `CONCH_PHONE_SECRET`: the secret Conch signs players in with.
- `LISTEN_SILENCE_SECONDS`: how long a board may say nothing before it is hung up on. Listening is paid for while it is open, so there is no default.

```
uv run uvicorn --factory conch_device.app:app_from_environment --host 0.0.0.0 --port 8090 --env-file .env
```

Anyone this server lets in plays, listens and is spoken to at the cost of whoever runs it. Boards are not paired to Conch accounts yet, so keep a list in `ALLOWED_BOARDS` unless the server is on a private network.

## Words for the board

Said alone, as a whole line, these are for the board and never reach the game. Inside a longer line they are part of the adventure.

- "louder", "volume up", "turn it up"; "quieter", "softer", "volume down", "turn it down"
- "volume 50", "volume to 50"
- "brighter"; "dimmer", "darker"; "brightness 30"
- "status", "battery"

## Tests

```
uv run pytest
uv run ruff check .
```

## License

MIT, see [LICENSE](LICENSE).

## Hosting

On a host that puts its own secure address in front of the server, start it so it trusts the host's word that the visitor came in securely. Otherwise the board is sent to a plain socket and cannot connect:

```sh
uv run uvicorn --factory conch_device.app:app_from_environment --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips '*'
```

Only do this where nothing but the host's own front door can reach the server. Keep a list in `ALLOWED_BOARDS`: on the open internet `any` lets strangers play at your cost. `GET /health` answers when the server is up.
