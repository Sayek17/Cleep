#!/bin/bash
# Cleep — watch with you; capture screenshots + system audio; timestamped transcript.
# CLI entry: alias cleep="bash …/_tools/clip.sh"  (this file name is historical)
# Usage:  cleep start "Name"   |   cleep stop   |   cleep status
#         cleep soundtest  |  cleep install  |  cleep doctor  |  cleep grab "Name"
#         cleep retranscribe "Name"
# On stop: grabs local .srt/.vtt, YouTube, Vimeo, or HTML5 tracks if available, else Whisper.
#
# Portable on Apple Silicon Macs: recordings are saved in the folder that contains _tools/
# (set CLIP_DIR=/some/folder to save them elsewhere; the tools stay in _tools/).

TOOLS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"
# ROOT = where clip folders are saved. LESSON_COURSE kept as a compatibility alias.
ROOT="${CLIP_DIR:-${LESSON_COURSE:-$(dirname "$TOOLS_DIR")}}"
STATE="$TOOLS_DIR/.current"
FRONT="$TOOLS_DIR/.front_app"
EXTRA="$TOOLS_DIR/.extra_video_app"
SENS="${CLIP_SENSITIVITY:-${LESSON_SENSITIVITY:-0.06}}"   # lower = more screenshots, higher = fewer
MODEL="${CLIP_MODEL:-${LESSON_MODEL:-medium.en}}"
# Apple Silicon Homebrew lives in /opt/homebrew
export PATH="/opt/homebrew/bin:/opt/homebrew/sbin:$HOME/.homebrew/bin:$HOME/.local/bin:$PATH"

die() { echo "Error: $*" >&2; exit 1; }

require_apple_silicon() {
  arch="$(uname -m 2>/dev/null || true)"
  if [ "$arch" != "arm64" ]; then
    echo "Warning: this setup is aimed at Apple Silicon (arm64). This Mac reports: ${arch:-unknown}" >&2
  fi
}

front_app_name() {
  osascript -e 'tell application "System Events" to get name of first application process whose frontmost is true' 2>/dev/null || true
}

# URL of Chrome's front tab (empty if Chrome isn't reachable / has no windows).
chrome_front_tab_url() {
  osascript <<'APPLESCRIPT' 2>/dev/null || true
tell application "Google Chrome"
  if (count of windows) is 0 then return ""
  try
    return URL of active tab of front window
  on error
    return ""
  end try
end tell
APPLESCRIPT
}

# True if this exact app name is installed (menu-bar / Applications name).
app_is_installed() {
  name="$1"
  [ -z "$name" ] && return 1
  if osascript -e "id of application \"$name\"" >/dev/null 2>&1; then
    return 0
  fi
  find /Applications /System/Applications "$HOME/Applications" \
    -maxdepth 3 -iname "${name}.app" 2>/dev/null | grep -q .
}

# Only capture screenshots when a video app is frontmost (Chrome, Safari, VLC, …).
# Audio keeps recording. Needs Automation access for System Events if macOS asks.
is_video_app() {
  app_lc="$1"
  case "$app_lc" in
    google\ chrome|chromium|arc|safari|firefox|microsoft\ edge|brave\ browser|opera|vivaldi|dia|orion|comet) return 0 ;;
    vlc|iina|quicktime\ player|mpv|elmedia\ player|movist) return 0 ;;
  esac
  if [ -s "$EXTRA" ]; then
    extra_lc=$(tr '[:upper:]' '[:lower:]' < "$EXTRA" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')
    [ -n "$extra_lc" ] && [ "$app_lc" = "$extra_lc" ] && return 0
  fi
  extra_apps="${CLIP_VIDEO_APPS:-${LESSON_VIDEO_APPS:-}}"
  if [ -n "$extra_apps" ]; then
    oldifs="$IFS"
    IFS=',|'
    for name in $extra_apps; do
      name_lc=$(printf '%s' "$name" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//' | tr '[:upper:]' '[:lower:]')
      if [ -n "$name_lc" ] && [ "$app_lc" = "$name_lc" ]; then
        IFS="$oldifs"
        return 0
      fi
    done
    IFS="$oldifs"
  fi
  return 1
}

# After clip start: optional extra player, validated before recorders begin.
ask_extra_video_app() {
  rm -f "$EXTRA"
  echo "Screenshots capture only while a video app is in front."
  echo "Already allowed: Chrome, Safari, Arc, Firefox, Edge, Brave, VLC, IINA, QuickTime, mpv, …"
  if [ ! -t 0 ]; then
    echo "(no interactive terminal — using the default list only)"
    return 0
  fi
  while true; do
    printf "Add another player/app? Type the exact app name, or press Enter to skip: "
    read -r answer || answer=""
    answer=$(printf '%s' "$answer" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')
    if [ -z "$answer" ]; then
      echo "Using the default video apps only."
      return 0
    fi
    if app_is_installed "$answer"; then
      printf '%s\n' "$answer" > "$EXTRA"
      echo "OK — will also capture when '$answer' is in front."
      return 0
    fi
    echo "Couldn't find an installed app named '$answer'."
    echo "Use the exact name from /Applications (e.g. \"Elmedia Player\", \"VLC\")."
  done
}

# Do not start recorders until a allowed video app is frontmost.
wait_for_video_front() {
  echo "Bring your video app to the front to start recording (Ctrl+C to cancel)..."
  while true; do
    app=$(front_app_name)
    printf '%s\n' "${app:-unknown}" > "$FRONT"
    app_lc=$(printf '%s' "$app" | tr '[:upper:]' '[:lower:]')
    if [ -n "$app" ] && is_video_app "$app_lc"; then
      echo "Front app: $app — starting recorders."
      return 0
    fi
    sleep 0.5
  done
}

watch_front_app() {
  vpid="$1"
  ttyout="$2"
  last=""
  while kill -0 "$vpid" 2>/dev/null; do
    app=$(front_app_name)
    printf '%s\n' "${app:-unknown}" > "$FRONT"
    app_lc=$(printf '%s' "$app" | tr '[:upper:]' '[:lower:]')
    if [ -n "$app" ] && is_video_app "$app_lc"; then
      kill -CONT "$vpid" 2>/dev/null || true
      state="capturing"
    else
      kill -STOP "$vpid" 2>/dev/null || true
      state="paused"
    fi
    if [ "$state" != "$last" ]; then
      if [ "$state" = "paused" ]; then
        msg="Screenshots paused (front app: ${app:-unknown}). Audio still recording."
      else
        msg="Screenshots capturing again (front app: ${app:-unknown})."
      fi
      if [ -n "$ttyout" ] && [ -w "$ttyout" ]; then
        printf '%s\n' "$msg" > "$ttyout"
      else
        printf '%s\n' "$msg"
      fi
      last="$state"
    fi
    sleep 0.2
  done
}

start() {
  name="$1"
  [ -z "$name" ] && die 'give the recording a name, e.g. clip start "01 Introduction"'
  [ -f "$STATE" ] && die "a recording is already running. Run: clip stop"
  command -v ffmpeg >/dev/null || die "ffmpeg not found. Run: brew install ffmpeg"
  dir="$ROOT/$name"
  [ -e "$dir/transcript.txt" ] && die "'$name' already has a transcript. Use a different name."
  mkdir -p "$dir/frames"

  list=$(ffmpeg -hide_banner -f avfoundation -list_devices true -i "" 2>&1)
  screen=$(echo "$list" | grep -m1 "Capture screen 0" | sed -E 's/.*\[([0-9]+)\] Capture screen.*/\1/')
  audio=$(echo "$list" | grep -m1 "BlackHole" | sed -E 's/.*\[([0-9]+)\] BlackHole.*/\1/')
  [ -z "$screen" ] && die "couldn't find your screen. Give Terminal Screen Recording permission, then reopen Terminal."
  [ -z "$audio" ] && die "couldn't find BlackHole. Restart your Mac, or run: brew reinstall --cask blackhole-2ch"

  cancel_before_record() {
    echo ""
    echo "Cancelled before recording started."
    rm -f "$EXTRA" "$FRONT"
    rmdir "$dir/frames" 2>/dev/null
    rmdir "$dir" 2>/dev/null
    exit 1
  }
  trap cancel_before_record INT

  ask_extra_video_app
  wait_for_video_front

  trap - INT

  # two separate recorders: screenshots and sound (more reliable on macOS)
  nohup ffmpeg -nostdin -hide_banner -loglevel error \
    -f avfoundation -pixel_format nv12 -capture_cursor 0 -framerate 10 -i "${screen}:none" \
    -vf "setpts=PTS-STARTPTS,fps=1,select='eq(n,0)+eq(n,1)+gt(scene,${SENS})',scale='min(1600,iw)':-2" \
    -fps_mode vfr -frame_pts 1 "$dir/frames/%06d.png" \
    > "$dir/capture.log" 2>&1 &
  vpid=$!
  nohup ffmpeg -nostdin -hide_banner -loglevel error \
    -f avfoundation -i ":${audio}" -ac 1 -ar 16000 -c:a pcm_s16le -y "$dir/audio.wav" \
    > "$dir/audio.log" 2>&1 &
  apid=$!

  sleep 1
  if ! kill -0 "$vpid" 2>/dev/null; then
    kill -INT $apid 2>/dev/null; sleep 1; kill -9 $apid 2>/dev/null
    rm -f "$EXTRA" "$FRONT"
    cat "$dir/capture.log" "$dir/audio.log" 2>/dev/null | grep -v "not linked into application"
    die "screen recorder stopped right away. Check the message above. If it mentions permission, allow Screen Recording + Microphone for the app you run this in (System Settings > Privacy & Security) and restart that app."
  fi
  if ! kill -0 "$apid" 2>/dev/null; then
    kill -INT $vpid 2>/dev/null; sleep 1; kill -9 $vpid 2>/dev/null
    rm -f "$EXTRA" "$FRONT"
    cat "$dir/capture.log" "$dir/audio.log" 2>/dev/null | grep -v "not linked into application"
    die "audio recorder stopped right away. Was BlackHole available? Run: clip soundtest"
  fi

  ttyout=$(tty 2>/dev/null || true)
  watch_front_app "$vpid" "$ttyout" &
  wpid=$!

  # Remember Chrome's front tab so stop grabs captions from that page only.
  source_url=$(chrome_front_tab_url)
  source_url=$(printf '%s' "$source_url" | tr -d '\r\n')
  printf '%s\n%s\n%s\n%s\n' "$vpid $apid" "$dir" "$wpid" "$source_url" > "$STATE"

  echo "Recording '$name'. Play the video. When it ends, run: clip stop"
  if [ -n "$source_url" ]; then
    echo "Caption grab locked to this tab: $source_url"
  else
    echo "No Chrome tab URL saved (front app may not be Chrome). On stop: active tab / local captions only."
  fi
  if [ -s "$EXTRA" ]; then
    echo "Screenshots while Chrome/Safari/VLC/… or '$(cat "$EXTRA")' is in front. Audio always records."
  else
    echo "Screenshots while a video app is in front (Chrome, Safari, VLC, …). Audio always records."
  fi
  echo "This terminal will print when screenshots pause/resume. You can also run: clip status"
}

transcribe_dir() {
  dir="$1"
  PY="$TOOLS_DIR/venv/bin/python"
  [ -x "$PY" ] || die "transcriber not installed. Run: clip install  (audio kept at $dir/audio.wav)"
  # Optional spelling hint for Whisper (names, brands, jargon):
  # CLIP_PROMPT if set (even empty), else the text in _tools/vocab.txt, else none.
  hint="${CLIP_PROMPT-}"
  if [ -z "${CLIP_PROMPT+set}" ] && [ -s "$TOOLS_DIR/vocab.txt" ]; then
    hint=$(tr '\n' ' ' < "$TOOLS_DIR/vocab.txt")
  fi
  echo "Making the transcript with $MODEL (first time downloads the model, so it takes longer)..."
  "$PY" - "$dir/audio.wav" "$dir/transcript.txt" "$MODEL" "$hint" <<'PYEOF' || die "transcription failed. Audio kept at $dir/audio.wav"
import os, sys, wave, numpy as np
from faster_whisper import WhisperModel

# Prefer local cache so we do not hit Hugging Face (avoids the unauthenticated HF warning).
os.environ.setdefault("HF_HUB_OFFLINE", "1")

src, dst, model = sys.argv[1], sys.argv[2], sys.argv[3]
w = wave.open(src)
audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
prompt = (sys.argv[4] if len(sys.argv) > 4 else "").strip() or None
if prompt:
    print("Using vocabulary hint.", flush=True)

def load(device, ctype, local_only):
    return WhisperModel(model, device=device, compute_type=ctype, local_files_only=local_only)

m = None
for device, ctype in (("mps", "float16"), ("cpu", "int8")):
    try:
        print(f"Using {device} (local model cache)...", flush=True)
        m = load(device, ctype, True)
        break
    except Exception as e:
        print(f"{device} local load failed: {e}", flush=True)

if m is None:
    # First-time download only. Optional: export HF_TOKEN=... for higher HF rate limits.
    os.environ.pop("HF_HUB_OFFLINE", None)
    print("Model not cached yet — downloading once from Hugging Face...", flush=True)
    if not os.environ.get("HF_TOKEN"):
        print("(Tip: set HF_TOKEN in your shell to avoid the unauthenticated HF warning on first download.)", flush=True)
    try:
        m = load("mps", "float16", False)
        print("Using mps...", flush=True)
    except Exception as e:
        print(f"mps unavailable ({e}); using CPU", flush=True)
        m = load("cpu", "int8", False)

segs, _ = m.transcribe(audio, language="en", vad_filter=True, initial_prompt=prompt)
with open(dst, "w", encoding="utf-8") as f:
    for sg in segs:
        t = int(sg.start)
        line = f"[{t//60:02d}:{t%60:02d}] {sg.text.strip()}"
        print(line, flush=True)
        f.write(line + "\n")
PYEOF
}

retranscribe() {
  dir="$ROOT/$1"
  [ -s "$dir/audio.wav" ] || die "no saved audio in '$1'"
  transcribe_dir "$dir"
  [ -s "$dir/transcript.txt" ] && echo "Done. Tell your notes agent: done clip $1"
}

stop() {
  [ -f "$STATE" ] || die "nothing is recording."
  pid=$(sed -n 1p "$STATE"); dir=$(sed -n 2p "$STATE"); wpid=$(sed -n 3p "$STATE")
  source_url=$(sed -n 4p "$STATE")
  vpid=$(echo "$pid" | awk '{print $1}')
  apid=$(echo "$pid" | awk '{print $2}')

  # stop the front-app watcher first so it stops sending STOP/CONT
  [ -n "$wpid" ] && kill "$wpid" 2>/dev/null
  sleep 0.2

  for p in $vpid $apid; do
    [ -n "$p" ] || continue
    kill -0 "$p" 2>/dev/null || echo "Warning: part of the recording had already stopped early (the terminal may have been closed or restarted)."
  done
  # Kill screenshot ffmpeg while still paused so the last frame is not Cursor/Claude.
  # Audio gets a clean SIGINT so the wav finishes properly.
  kill -9 $vpid 2>/dev/null
  kill -INT $apid 2>/dev/null
  for i in $(seq 1 30); do
    kill -0 "$apid" 2>/dev/null || break
    sleep 1
  done
  for p in $vpid $apid $wpid; do
    [ -n "$p" ] || continue
    if kill -0 "$p" 2>/dev/null; then kill -9 "$p" 2>/dev/null; fi
  done
  rm -f "$STATE" "$FRONT" "$EXTRA"

  echo "Stopped. Naming screenshots by recording time..."
  for f in "$dir"/frames/[0-9]*.png; do
    [ -e "$f" ] || continue
    n=$(basename "$f" .png); n=$((10#$n))
    mv "$f" "$dir/frames/$(printf '%02dm%02ds' $((n/60)) $((n%60))).png"
  done

  grabbed=0
  if [ -n "$source_url" ]; then
    echo "Trying captions from the tab recording started on..."
    if CLIP_SOURCE_URL="$source_url" grab_transcript_into "$dir/transcript.txt"; then
      grabbed=1
    fi
  else
    echo "Trying captions from the active Chrome tab / local files only..."
    if CLIP_GRAB_SCOPE=active grab_transcript_into "$dir/transcript.txt"; then
      grabbed=1
    fi
  fi
  if [ "$grabbed" = 0 ]; then
    echo "No page/caption transcript found — falling back to Whisper from the recording..."
  fi

  if [ "$grabbed" = 0 ]; then
    [ -s "$dir/audio.wav" ] || die "no sound was recorded. Was your sound output set to the Multi-Output Device?"
    vol=$(ffmpeg -hide_banner -nostdin -i "$dir/audio.wav" -af volumedetect -f null - 2>&1 | sed -n 's/.*max_volume: \(-*[0-9.]*\) dB.*/\1/p')
    echo "Loudest sound level recorded: ${vol:-unknown} dB"
    if [ -n "$vol" ] && awk "BEGIN{exit !($vol < -50)}"; then
      die "the sound recording is silent, so no transcript was made. Run: clip soundtest  (audio kept at $dir/audio.wav)"
    fi
    transcribe_dir "$dir"
    [ -s "$dir/transcript.txt" ] || die "couldn't build transcript.txt. Audio kept at $dir/audio.wav"
  fi

  if [ -n "${CLIP_KEEP_AUDIO:-$LESSON_KEEP_AUDIO}" ]; then
    rm -f "$dir/capture.log" "$dir/audio.log"
    echo "(audio kept for checking)"
  else
    rm -f "$dir/audio.wav" "$dir/capture.log" "$dir/audio.log"
  fi
  count=$(ls "$dir"/frames/*.png 2>/dev/null | wc -l | tr -d ' ')
  if [ "$grabbed" = 1 ]; then
    echo "Done: transcript.txt (from captions) + $count screenshots saved in '$dir'."
  else
    echo "Done: transcript.txt (Whisper) + $count screenshots saved in '$dir'."
  fi
  echo "Now tell your notes agent: done clip $(basename "$dir")"
}

grab_transcript_into() {
  dest="$1"
  media="${2:-${CLIP_VIDEO_FILE:-${LESSON_VIDEO_FILE:-}}}"
  PY=""
  for v in "$TOOLS_DIR/venv/bin/python" python3.12 python3; do
    command -v "$v" >/dev/null 2>&1 && { PY="$v"; break; }
    [ -x "$v" ] && { PY="$v"; break; }
  done
  [ -n "$PY" ] || return 1
  if [ -n "$media" ]; then
    "$PY" "$TOOLS_DIR/grab_transcript.py" "$dest" "$media"
  else
    "$PY" "$TOOLS_DIR/grab_transcript.py" "$dest"
  fi
}

# Grab transcript only (no recording).
# Uses local .srt/.vtt if given, else Chrome (YouTube / Vimeo / HTML5 tracks).
grab_only() {
  name="$1"
  media="$2"
  [ -z "$name" ] && die 'give the clip folder name, e.g. clip grab "01 Intro"  or  clip grab "01 Intro" /path/to/video.mp4'
  dir="$ROOT/$name"
  mkdir -p "$dir"
  echo "Grabbing transcript for '$name'..."
  grab_transcript_into "$dir/transcript.txt" "$media" || die "could not grab transcript. Open the video in Chrome, pass a video/.srt path, or use clip start/stop with Whisper."
  echo "Done. transcript.txt saved in '$dir'."
}

install_tx() {
  require_apple_silicon
  echo "Clips folder: $ROOT"
  echo "Installing the transcriber into $TOOLS_DIR/venv ..."
  PYBIN=""
  # Prefer Homebrew Python on Apple Silicon (/opt/homebrew)
  for v in /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3.11 python3.12 python3.11 python3.13; do
    if [ -x "$v" ]; then PYBIN="$v"; break; fi
    if command -v "$v" >/dev/null 2>&1; then PYBIN="$(command -v "$v")"; break; fi
  done
  [ -z "$PYBIN" ] && die "needs Python 3.12. Run: brew install python@3.12   then run: clip install"
  echo "Using $PYBIN"
  "$PYBIN" -m venv --clear "$TOOLS_DIR/venv" || die "couldn't create the Python environment"
  # Prefer binary wheels (av) so install works without compiling on Apple Silicon
  "$TOOLS_DIR/venv/bin/pip" install -q --upgrade pip || die "pip upgrade failed"
  "$TOOLS_DIR/venv/bin/pip" install -q --only-binary=:all: faster-whisper numpy 2>/dev/null \
    || "$TOOLS_DIR/venv/bin/pip" install -q faster-whisper numpy || die "install failed"
  echo "Transcriber installed."
  echo "Next: run  clip doctor  then  clip soundtest"
}

doctor() {
  require_apple_silicon
  echo "Clips folder: $ROOT"
  echo "Arch: $(uname -m)"
  ok=1
  if [ "$(uname -m)" = "arm64" ]; then echo "OK  Apple Silicon (arm64)"; else echo "WARN  not arm64"; fi
  if command -v brew >/dev/null; then echo "OK  Homebrew ($(command -v brew))"; else echo "MISSING  Homebrew"; ok=0; fi
  if command -v ffmpeg >/dev/null; then echo "OK  ffmpeg ($(ffmpeg -version 2>/dev/null | head -1))"; else echo "MISSING  ffmpeg  → brew install ffmpeg"; ok=0; fi
  if command -v python3.12 >/dev/null || [ -x /opt/homebrew/bin/python3.12 ]; then echo "OK  python3.12"; else echo "MISSING  python3.12  → brew install python@3.12"; ok=0; fi
  if [ -x "$TOOLS_DIR/venv/bin/python" ]; then echo "OK  Whisper venv"; else echo "MISSING  Whisper venv  → clip install"; ok=0; fi
  list=$(ffmpeg -hide_banner -f avfoundation -list_devices true -i "" 2>&1 || true)
  if echo "$list" | grep -q "BlackHole"; then echo "OK  BlackHole audio device"; else echo "MISSING  BlackHole  → brew install --cask blackhole-2ch  (then restart)"; ok=0; fi
  if echo "$list" | grep -q "Capture screen"; then echo "OK  Screen capture device visible to ffmpeg"; else echo "MISSING  Screen capture  → allow Screen Recording for Terminal/Cursor, then relaunch"; ok=0; fi
  if [ -d "/Applications/Google Chrome.app" ]; then echo "OK  Google Chrome installed"; else echo "WARN  Google Chrome not found (needed for YouTube/Vimeo/HTML5 grab)"; fi
  js_test=$(osascript <<'APPLESCRIPT' 2>&1 || true
tell application "Google Chrome"
  if (count of windows) is 0 then
    return "no_win"
  else
    return "has_win"
  end if
end tell
APPLESCRIPT
)
  if echo "$js_test" | grep -qE 'has_win|no_win'; then
    echo "OK  Chrome AppleScript reachable"
  else
    echo "WARN  Chrome AppleScript (open Chrome once, or ignore if running headless): $(echo "$js_test" | tr '\n' ' ' | cut -c1-120)"
  fi
  echo "Manual checks (you confirm):"
  echo "  - Multi-Output Device = BlackHole 2ch + your speakers/headphones (Audio MIDI Setup)"
  echo "  - System Settings → Sound → Output = that Multi-Output Device"
  echo "  - Privacy: Screen Recording + Microphone for the app that runs clip (Terminal or Cursor)"
  echo "  - Chrome → View → Developer → Allow JavaScript from Apple Events (for transcript grab)"
  if [ "$ok" = 1 ]; then echo "Doctor: core tools look ready."; else echo "Doctor: fix the MISSING items above."; return 1; fi
}

soundtest() {
  list=$(ffmpeg -hide_banner -f avfoundation -list_devices true -i "" 2>&1)
  audio=$(echo "$list" | grep -m1 "BlackHole" | sed -E 's/.*\[([0-9]+)\] BlackHole.*/\1/')
  [ -z "$audio" ] && die "couldn't find BlackHole."
  echo "Make sure a video with talking is PLAYING now. Listening for 8 seconds..."
  ffmpeg -nostdin -hide_banner -loglevel error -f avfoundation -i ":${audio}" -t 8 -y /tmp/clip_soundtest.wav || die "couldn't record from BlackHole"
  vol=$(ffmpeg -hide_banner -nostdin -i /tmp/clip_soundtest.wav -af volumedetect -f null - 2>&1 | sed -n 's/.*max_volume: \(-*[0-9.]*\) dB.*/\1/p')
  rm -f /tmp/clip_soundtest.wav
  echo "Loudest sound level: ${vol:-unknown} dB"
  if [ -n "$vol" ] && awk "BEGIN{exit !($vol < -50)}"; then
    echo "RESULT: silent. No sound is reaching BlackHole."
  else
    echo "RESULT: sound is coming through. Good to go."
  fi
}

status() {
  if [ ! -f "$STATE" ]; then echo "Not recording."; return; fi
  pid=$(sed -n 1p "$STATE"); dir=$(sed -n 2p "$STATE")
  source_url=$(sed -n 4p "$STATE")
  vpid=$(echo "$pid" | awk '{print $1}')
  apid=$(echo "$pid" | awk '{print $2}')
  front=$(cat "$FRONT" 2>/dev/null || echo "unknown")
  echo "Recording: $dir"
  echo "Front app: $front"
  if [ -n "$source_url" ]; then echo "Start tab: $source_url"; else echo "Start tab: (none saved)"; fi
  if [ -s "$EXTRA" ]; then echo "Extra player: $(cat "$EXTRA")"; fi
  if kill -0 "$apid" 2>/dev/null; then echo "Audio: recording"; else echo "Audio: stopped early"; fi
  if ! kill -0 "$vpid" 2>/dev/null; then
    echo "Screenshots: stopped early"
  else
    st=$(ps -o state= -p "$vpid" 2>/dev/null | tr -d ' ')
    case "$st" in
      *T*) echo "Screenshots: paused (bring your video app to the front)" ;;
      *)   echo "Screenshots: capturing" ;;
    esac
  fi
}

case "$1" in
  start) shift; start "$*" ;;
  stop) stop ;;
  status) status ;;
  soundtest) soundtest ;;
  install) install_tx ;;
  doctor) doctor ;;
  retranscribe) shift; retranscribe "$*" ;;
  grab)
    shift
    # clip grab "Name"  OR  clip grab "Name" /path/to/video_or_captions
    gname="$1"
    shift || true
    gmedia="$*"
    grab_only "$gname" "$gmedia"
    ;;
  *) echo 'Usage: cleep start "Name" | stop | status | soundtest | doctor | install | grab "Name" [file] | retranscribe "Name"' ;;
esac
