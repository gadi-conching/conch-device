# What we learned from the board

Things that cost time to find out, so nobody has to find them out twice. All of it is from one board (a Spotpear ESP32S3-MAX35-TV, seller's XiaoZhi build 2.1.0). Where something was not checked, it says so.

## Connecting

- **`https`, with the `s`.** A hosted server's address in "Custom OTA URL" must start with `https`. With plain `http` the host answers "go to the secure address" and the board does not follow.
- **Behind a host's own front door,** start the server with `--proxy-headers` (see the README, Hosting). Without it the board is told to connect to a plain socket and cannot.
- **The board asks again on every start.** Changing the server's address takes effect at the next restart.

## Sound

- **The first second or two of speech is lost unless the server waits.** After it is told speech is coming, the board needs a moment before it plays. The server holds the first packet back for that (`STARTUP_SECONDS` in `conch_device/pacing.py`).
- **Sound sent faster than it plays is thrown away.** The board keeps only a little ahead. `conch_device/pacing.py` sends a little ahead and then holds steady.
- **One stream only.** The board cannot play a voice and a second sound at once, so the sound of a place is mixed into the voice here (`conch_device/voice.py`).
- **It does not listen while it plays.** Nothing the player says during speech arrives.

## What the board can be asked to do

When it connects, the board is asked what it can do, and its answer is written to the server's log. On this board the list holds: its status (battery, volume, brightness), set the volume, set the brightness, set the screen's theme, take a photo, play music from its card, reminders, and going back into Wi-Fi setup.

- **Tried and working:** setting the volume (`self.audio_speaker.set_volume`, with `volume` from 0 to 100).
- **Built, not yet tried:** the dark screen (`self.screen.set_theme`, with `theme` as `light` or `dark`; the name of that one setting is our guess), setting the brightness (`self.screen.set_brightness`) and reading the status (`self.get_device_status`).
- **It cannot show a picture sent to it.** Pictures on the screen come from the board's own storage only.

## Reaching the board over USB

- **The cable matters.** Many USB-C cables only charge. With a data cable the board shows up as a serial port (on a Mac, `/dev/cu.usbmodem…`).
- **Back it up before writing anything to it.** With [esptool](https://github.com/espressif/esptool): `esptool --port <port> read-flash 0 0x1000000 backup.bin` reads the whole 16 MB. Check the size matches your board.
- **Keep the backup private.** It holds the board's saved Wi-Fi name and password. Never put it in a repository or send it to anyone.
- **A board stuck restarting** makes its USB port come and go, so nothing can be written to it. Holding BOOT while switching it on keeps it quiet and reachable.

## Changing the wake words: tried, failed

The aim was "Hi, Conch" in place of "Hi, ESP".

The open XiaoZhi firmware can wake on a phrase given as text, when a phrase model sits in the board's assets storage and the assets list names the phrase. Adding the chip maker's English phrase model and that entry to this board's assets made the seller's 2.1.0 build crash on every start, right after it loaded the models, in a loop with sound. Writing the original assets back fixed it.

So on this build the wake words cannot be changed by changing the assets. The route left is building the firmware from the seller's source with the phrase feature on. That was not tried.

If you try anything like it: back the board up first, expect a restart loop, and know how to write the original back before you start.
