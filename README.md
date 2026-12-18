# Local Audio Player
 
A desktop music player written in Python. It plays audio files from your computer and shows them on a CD-player-style deck: a spinning disc with the song's cover art, or a live spectrum analyzer with dB readouts.
 
Built with **tkinter** (window), **pygame** (audio), **Pillow** (graphics), **mutagen** (tags) and **numpy + soundfile** (spectrum).
 
## Overview
 
- **Play queue.** Add whole folders (optionally with subfolders) or individual files. Duplicates are skipped. The queue plays in order and loops back to the start.
- **Formats:** `.mp3`, `.wav`, `.ogg`, `.flac`.
- **Spinning disc.** The disc shows the cover art embedded in the file (or a default disc if there is none). It turns like a real CD drive: faster at the start of a song, slower toward the end, and it coasts to a stop on pause. Motion is time-based and runs at about 60 fps.
- **Spectrum view.** Switch the deck to a spectrum analyzer: frequency bars with peak markers, a dB scale (0 dB = loudest possible, dBFS), and the dB value of each bar shown as a number.
- **LCD readout.** Shows status (PLAY / PAUSE / STOP), track number, and elapsed / total time. Long titles scroll.
- **Seek bar** to jump around in the song.
- **Skins and light/dark mode.** Four skins (DEFAULT, AERO, WINAMP, WMP), each with a light and a dark variant. The first launch follows the Windows theme.
- **Remembers your choices.** Skin, light/dark mode and disc/spectrum view are saved in `player_settings.json`, next to `player.py`.
 
## Dependencies and installation
 
**Requirements:** Python 3.10 or newer (developed on 3.13, Windows). tkinter comes with the standard Windows Python installer.
 
| Package | Needed for | Required? |
|---|---|---|
| `pygame` | audio playback | yes |
| `pillow` | disc, deck and spectrum graphics | yes |
| `mutagen` | cover art and song length | recommended (without it: default disc and `--:--` length) |
| `numpy` | spectrum analysis | only for spectrum view |
| `soundfile` | decoding songs for the spectrum | recommended (falls back to pygame, which is less reliable) |
 
Install everything:
 
```
pip install pygame pillow mutagen numpy soundfile
```
 
Run it from the folder that contains `player.py`:
 
```
python player.py
```
 
In VS Code, open the folder, open `player.py` and press the Run button (or run the command above in the terminal).
 
> Windows-only touches: the dark title bar, the system theme detection and the pixel UI font. On other systems it should still run, but those may look different.
 
## Controls
 
The buttons along the bottom, left to right:
 
| Button | What it does |
|---|---|
| Folder | Add every audio file in a folder to the queue (tick **Include subfolders** first to search inside subfolders) |
| Files | Pick individual audio files to add |
| Remove | Remove the selected songs from the queue (Ctrl/Shift-click to select several) |
| Clear | Stop and empty the whole queue |
| Previous / Next | Go to the previous / next song (wraps around at the ends) |
| Play / Pause | Start the selected song (or the current one), pause, or resume |
| Stop | Stop playback |
| Skin | Cycle through DEFAULT, AERO, WINAMP, WMP |
| LIGHT / DARK | Switch between light and dark mode (the button shows the mode you will switch to) |
| SPEC / DISC | Switch between the disc and the spectrum analyzer (the button shows the view you will switch to) |
 
Other controls:
 
- **Double-click a song** in the queue to play it.
- **Seek bar** (under the deck): click or drag, then release to jump to that point.
- **VOL slider** (right of the deck): sets the volume.
- When a song ends, the next one starts automatically.
 
## Reading the spectrum view
 
- Each bar is a slice of the frequency range, low pitches on the left, high on the right (labels in Hz under the bars).
- Bar height is the loudness of that slice in **dB relative to full scale (dBFS)**: 0 dB is the loudest a file can be, and lower values are quieter (-20 dB is quieter than -10 dB).
- The number above each bar is its current dB value; the thin line floating above a bar is its recent peak.
- The bottom line shows the loudest band, for example `PEAK 250 Hz  -21 dB`.
- The song is decoded in the background when you switch to spectrum view or start a song, so you may briefly see `ANALYZING...`.
- Songs longer than 15 minutes are not analyzed (to save memory).
 
## Troubleshooting
 
| Problem | Fix |
|---|---|
| `No module named pygame` in VS Code | VS Code is using a different Python. Pick the right one with **Ctrl+Shift+P → Python: Select Interpreter**, or install with `python -m pip install pygame` |
| Spectrum says `INSTALL NUMPY` | `pip install numpy` |
| Spectrum says `CAN'T ANALYZE THIS FILE` | `pip install soundfile` (pygame's fallback can't decode every file) |
| No cover art or `--:--` length | `pip install mutagen` |
| Pixel font looks blurry or wrong | The font (Fixedsys) is Windows-only; change `UI_FONT` near the top of `player.py` |
 
## Tweaking
 
Constants near the top of `player.py` control the look and feel: disc spin speeds (`SPIN_START`, `SPIN_END`), the lowest/highest dB shown (`SPECTRUM_DB_MIN`), how fast bars fall (`SPECTRUM_FALL`) and how long peak markers hold (`SPECTRUM_PEAK_HOLD`).
 
