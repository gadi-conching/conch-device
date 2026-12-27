# Setting up a board

Everything here was done on one board: a Spotpear ESP32S3-MAX35-TV (ESP32-S3, 3.5 inch 480x320 screen) with the seller's build of the XiaoZhi firmware, version 2.1.0. Other boards that run XiaoZhi firmware should connect the same way. The screen pages in step 3 belong to this seller's build and may be missing on yours.

Nothing here flashes the board. The firmware is not changed.

## 1. Point the board at the server

1. Put the board in Wi-Fi setup. On this board: press BOOT once right after switching it on.
2. Join the Wi-Fi network the board opens and load its setup page.
3. On the Advanced tab, in "Custom OTA URL", enter the server's address ending in `/device/ota/`.
   - A server on your own computer: `http://<your computer's address>:8090/device/ota/`
   - A hosted server: `https://<its address>/device/ota/`
4. Save. The board restarts and asks this server where to connect.

For a hosted server the address must start with `https`. A host that answers plain `http` by sending the visitor on to `https` does not work: the board does not follow it and never connects.

## 2. Let the board in

A server with a list in `ALLOWED_BOARDS` turns away a board it does not know, and writes this to its log:

```
Turned away a board that is not listed: <a long code>
```

Add that code to `ALLOWED_BOARDS` (codes are separated by commas), restart the server, and wake the board again. The code is made from two things the board says about itself, blended so that neither can be read back from it (`conch_device/identity.py`).

## 3. The standby screen (this seller's build)

While it waits, the board shows a picture with a clock, the weather and a line of text over it. The board serves a small page for these at `http://<board address>:8080/wallpaper`, on your own network. The board's address is in your router's list of devices.

**A picture of your own.** The board keeps seven pictures and moves between them, so the same one goes in all seven places. It takes a plain JPEG of 480x320.

```
uv run tools/standby_picture.py logo.png standby.jpg
for n in 0 1 2 3 4 5 6; do
  curl -F "wallpaper=@standby.jpg" "http://<board address>:8080/upload_wallpaper?index=$n"
done
```

`tools/standby_picture.py` makes a black screen with a logo in white in the top-left corner, from a picture of the logo drawn dark on light. Any 480x320 JPEG works in its place.

**The seller's picture back:** `curl "http://<board address>:8080/delete_wallpaper?index=<0 to 6>"`.

**The writing over the picture.** The page has no switch for it and no choice of language. Its colour can be set, so on a black picture it is hidden by making it black:

```
curl "http://<board address>:8080/set_idle_font_color?color=%23000000"
```

The page always shows white as the colour, whatever was set, so look at the board to see the result.

**The clock.** The board takes its time zone from the server (`TIME_ZONE`), each time it connects.

## 4. What cannot be changed without new firmware

- **The wake words.** This build wakes on "Hi, ESP" and on a Chinese phrase. See [what we learned](notes-from-the-board.md) before trying to change them.
- **The face** shown while the board listens and speaks. The white screen behind it is another matter: the server asks the board for its dark theme each time it connects.
- **Hearing the player while the board speaks.** The board stops listening while it plays sound. Saying the wake words, or pressing BOOT, cuts it off.
