# Cleep

**Watch with you. Capture what mattered. Hand it to your AI.**

Cleep records a video session on your Mac while you (or the player) run the lesson: **screenshots when the picture changes**, **system audio**, then a **timestamped transcript**. You get a folder ready for notes, summaries, and Q&A in Claude, ChatGPT, or anything else that can read files.

Today Cleep is a **local CLI** for Apple Silicon Macs. Next it becomes an **MCP connector / plugin** so those apps can start/stop sessions and ask questions over the capture without copy-paste.

---

## Why Cleep

Most “AI watches the video” tools need a public URL or a downloaded file. Course sites, membership players, and logged-in tabs often don’t allow that.

Cleep takes the other path: **sit with the user (or leave the player running)**, capture what’s on screen and in the speakers, prefer **captions already on the page**, and only then fall back to **local Whisper**. No video file download required for the default workflow.

| You get | Used for |
|---|---|
| `transcript.txt` — `[mm:ss]` lines | Notes, search, Q&A |
| `frames/` — e.g. `04m12s.png` | UI, slides, calendars, diagrams |

---

## Status

| Phase | What |
|---|---|
| **Now** | Local capture: screenshots + audio → caption grab or Whisper → clip folder |
| **Next** | MCP / plugin for Claude & ChatGPT: summarize, notes, answer questions from a clip |
| **Later** | Faster / more autonomous ingest where the source allows (public URLs, etc.) |

This repo is the **capture engine** and the home for that roadmap.

---

## How it works (short)

1. You open the video (Chrome, Safari, VLC, …) and set sound to a **Multi-Output Device** (speakers + BlackHole).
2. `cleep start "Lesson Name"` — recorders start when a video app is frontmost.
3. Play the video. Screenshots pause if you leave the video app; **audio keeps recording**.
4. `cleep stop` — names frames by time, grabs captions from the **Chrome tab you started on** (if any), else Whisper.
5. Point your notes agent at the new folder (or, later, call Cleep over MCP).

Caption order on stop: local `.srt`/`.vtt` → that start tab (YouTube / Vimeo / HTML5) → Whisper.

---

## Requirements

- **Apple Silicon** Mac (`arm64`)
- **Homebrew** at `/opt/homebrew`
- **ffmpeg**, **Python 3.12**, **BlackHole 2ch**
- **Google Chrome** recommended for caption grab (Allow JavaScript from Apple Events)
- Screen Recording + Microphone (+ Automation when macOS asks)

---

## Install

```bash
brew install ffmpeg python@3.12
brew install --cask blackhole-2ch
# Restart or log out/in once after BlackHole
```

```bash
git clone https://github.com/Sayek17/Cleep.git
cd Cleep

# Alias — add to ~/.zshrc (use the real path to this repo)
alias cleep="bash $HOME/path/to/Cleep/_tools/clip.sh"
# optional: alias clip="cleep"

source ~/.zshrc
cleep install
cleep doctor
cleep soundtest   # play talking audio; expect: sound is coming through
```

### Audio MIDI Setup

1. Open **Audio MIDI Setup** → **+** → **Create Multi-Output Device**.
2. Enable **BlackHole 2ch** and your speakers/headphones.
3. System Settings → **Sound** → **Output** → that Multi-Output Device.

### Permissions

For Terminal (or Cursor, if you run Cleep there): Screen Recording, Microphone, Automation.  
Chrome → **View → Developer → Allow JavaScript from Apple Events**.

Do **not** copy `_tools/venv` between machines — always `cleep install`.

---

## Commands

| Command | What it does |
|---|---|
| `cleep start "Name"` | Start screenshots + audio |
| `cleep stop` | Stop; captions if possible, else Whisper |
| `cleep status` | Recording / pause / start-tab URL |
| `cleep soundtest` | 8s BlackHole check |
| `cleep grab "Name"` | Transcript only (Chrome / local captions) |
| `cleep grab "Name" ~/Movies/talk.mp4` | Use sidecar `talk.srt` / `talk.vtt` |
| `cleep retranscribe "Name"` | Whisper again from saved `audio.wav` |
| `cleep install` | Recreate Python venv |
| `cleep doctor` | Health check for tools & devices |

Do not reload the IDE or close the recording terminal while a session is active.

---

## Output layout

```text
Cleep/                         # repo root (set CLIP_DIR to store captures elsewhere)
  README.md
  LICENSE
  _tools/
    clip.sh
    grab_transcript.py
    vocab.txt                  # optional Whisper spelling hint
  My Video Name/               # created by cleep start (gitignored by default)
    transcript.txt
    frames/
      00m00s.png
      01m12s.png
```

`audio.wav` is removed after a successful transcript unless `CLIP_KEEP_AUDIO=1`.

---

## Environment variables

| Variable | Meaning |
|---|---|
| `CLIP_DIR` | Where clip folders are saved |
| `CLIP_SENSITIVITY` | Scene threshold (default `0.06`) |
| `CLIP_MODEL` | Whisper model (default `medium.en`) |
| `CLIP_KEEP_AUDIO=1` | Keep audio after stop |
| `CLIP_VIDEO_FILE` | Local video/captions path for grab |
| `CLIP_VIDEO_APPS` | Extra front-app names (comma-separated) |
| `CLIP_PROMPT` | Whisper hint for this run (overrides `vocab.txt`; empty = none) |
| `CLIP_SOURCE_URL` | Set by `stop` from the tab saved at start |

Old `LESSON_*` names still work as fallbacks.

---

## Tips

- **Start tab lock:** captions on stop come from the Chrome tab that was front when recording started. Keep that tab open until after `stop`.
- **Pause the player:** fine. Recorders keep running; few new screenshots while the picture is frozen; Whisper would see silence if captions aren’t available.
- **Long break:** `cleep stop`, later start a new name (or leave it running if you accept a long audio gap on Whisper fallback).
- **`vocab.txt`:** optional jargon list so Whisper spells product names better. Edit or clear for other topics.

---

## Roadmap (MCP / ChatGPT / Claude)

Planned direction (not built yet):

1. **MCP server** wrapping Cleep: list clips, read transcript/frames, optional start/stop.
2. **Notes & Q&A tools** grounded in a clip folder (summarize, study notes, answer with timestamps).
3. **Extra ingest modes** where allowed (e.g. public URL caption pipelines) without abandoning co-watching capture for locked players.

Design principle: **capture and media handling stay local**; assistants should work from **transcripts and screenshots**, not redistributed video binaries.

---

## Privacy & responsible use

Cleep runs on your machine. Screen frames and system audio are processed locally; optional caption fetches use the browser session or URLs already available to you. Captured output (`transcript.txt`, `frames/`) can contain sensitive content from whatever was on screen or playing — treat clip folders as private data.

You are responsible for complying with copyright, terms of service, and privacy laws for the media you capture. Prefer platform-provided captions when available. Do not use Cleep to bypass access controls or to redistribute video content.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| Screen recorder fails | Screen Recording permission; relaunch Terminal/Cursor |
| Silent audio | Multi-Output includes BlackHole; `cleep soundtest` |
| Screenshots of the wrong app | Bring the video app front; `cleep status` |
| Grab fails | Start tab still open; JS from Apple Events enabled |
| `cleep start` waits | Bring Chrome/VLC/… to the front |

---

## License

Released under the [MIT License](LICENSE).
