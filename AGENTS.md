# For coding agents (and people) working on this repository

conch-device lets a small voice board play adventures on [Conch](https://conch.ing), a platform where anyone can create interactive adventures and play them by voice. This repository is the server the board talks to. It changes nothing on the board.

Read `README.md` first, then `docs/board-setup.md` and `docs/notes-from-the-board.md`.

## Commands

```
uv sync                 # install
uv run pytest           # every test: no network, no board, about two seconds
uv run ruff check .     # lint
uv run ruff format .    # format
```

Use `uv` only, never `pip`. The tests need no settings and no secrets.

## How the code is laid out

One folder, `conch_device/`, one job per file.

| File | Its job |
|---|---|
| `app.py` | The web server: lets a board in or turns it away, starts its session |
| `web.py` | The settings answer every board asks for first, and `/health` |
| `config.py` | The six settings, read once, each one required |
| `identity.py` | Blends what a board says about itself into one lasting code |
| `board.py` | The messages a board and its server exchange. No network, no sound |
| `session.py` | One board from waking to hanging up: the visit from the host to an adventure's door, the game and back; who speaks, who listens, what is played |
| `commands.py` | The few words that are for the board itself ("louder", "status") |
| `conch.py` | Everything asked of the Conch backend, and reading its answers |
| `hearing.py` | Live speech to text |
| `sound.py` | The board's sound into the plain sound speech-to-text takes |
| `voice.py` | Conch's sound (MP3) into sound the board plays, and mixing two sounds |
| `effects.py` | Conch's sounds (intro, actions), by the list the website serves at `/api/sounds` |
| `background.py` | The sound of a place, fetched and kept ready |
| `pacing.py` | When to send the next packet of sound |
| `echo.py`, `echo_app.py` | A stand-alone test server that plays a board's voice back |

`tests/` has a file for most source files. `tests/test_app.py` drives a whole session through a pretend board, with fakes for Conch, speech-to-text and sound.

## Rules

- **Tests first.** Write the test, see it fail, then write the code. Test names are plain sentences saying what must hold.
- **No network in tests.** Conch, the speech service and the website are faked. Follow the fakes in `tests/test_app.py`.
- **No fallbacks that hide a fault.** When something fails, say so in the log and tell the board. Only extras may be skipped (a place's sound, the intro sound), and the log still says why.
- **No secrets in the repository.** Settings come from the environment. Never read or print a `.env` file. Never commit a board's code, address, or anything from a board backup: a backup holds a Wi-Fi password.
- **Values are not changed in place.** Data classes are frozen. Make a new value.
- **Small files, small functions.** A new job gets its own file.
- **Docstrings in plain English** that say why, not what. Read a few before writing one.
- **No number without a name.** Timings and levels are named constants with a comment saying where the value came from.
- **Words the player sees or hears:** call them adventures, never stories. No long dashes.

## How to add things

**A new word for the board itself** (like "louder"):

1. Add a test to `tests/test_commands.py`, then the words to `conch_device/commands.py`. Only a whole line of exactly those words counts, so the same word inside a longer line still reaches the game.
2. If it needs something new from the board, add its name to `conch_device/board.py`. The board's own list of what it can do is written to the server's log when it connects.
3. Handle it in `conch_device/session.py`, with a test in `tests/test_app.py`.

**Something new from Conch's answers** (a new kind of message in the stream):

1. Add a small frozen class for it in `conch_device/conch.py` and yield it from `_reply`, with a test in `tests/test_conch.py`.
2. Act on it in `session.py`, with a test in `tests/test_app.py`.

**A new setting:** add it to `config.py` as required with a clear error, to `.env.example`, and to the README. A setting that costs money to get wrong gets no default.

## What you cannot check from here

A passing test does not mean it works on a board. The README's status lists what was tried on a real one. When you build something, add it under "built, not yet tried on a board", and move it only when a person has heard it work.

The hosted Conch backend is a separate, closed service. Without its secret this server starts but no board can play. The echo server (`echo_app.py`) needs nothing from Conch and proves a board, its microphone and its speaker.
