#!/usr/bin/env python3
"""Grab video captions/transcript when possible.
Order:
  1) Local sidecar .srt/.vtt (path arg, CLIP_VIDEO_FILE, or open VLC/IINA file)
  2) YouTube transcript panel
  3) Vimeo captions (any site / embed)
  4) HTML5 <video> text tracks / <track src>
Falls back is handled by clip.sh (Whisper). Does not download video files.
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

CAPTION_EXTS = {".srt", ".vtt", ".webvtt"}


def run_osascript(script: str) -> str:
    r = subprocess.run(
        ["osascript", "-e", script],
        capture_output=True,
        text=True,
    )
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "osascript failed").strip())
    return (r.stdout or "").strip()


def chrome_js_on_tab(js: str, url_contains: str) -> str:
    b64 = base64.b64encode(js.encode("utf-8")).decode("ascii")
    script = f'''
tell application "Google Chrome"
  set targetTab to missing value
  repeat with w in windows
    repeat with t in tabs of w
      if (URL of t) contains "{url_contains}" then
        set targetTab to t
        exit repeat
      end if
    end repeat
    if targetTab is not missing value then exit repeat
  end repeat
  if targetTab is missing value then return "NO_TAB"
  try
    return execute targetTab javascript "eval(atob(\\"{b64}\\"))"
  on error errMsg
    return "JS_ERROR:" & errMsg
  end try
end tell
'''
    return run_osascript(script)


def chrome_js_active(js: str) -> str:
    b64 = base64.b64encode(js.encode("utf-8")).decode("ascii")
    script = f'''
tell application "Google Chrome"
  if (count of windows) is 0 then return "NO_TAB"
  set targetTab to active tab of front window
  try
    return execute targetTab javascript "eval(atob(\\"{b64}\\"))"
  on error errMsg
    return "JS_ERROR:" & errMsg
  end try
end tell
'''
    return run_osascript(script)


def chrome_active_url() -> str:
    script = '''
tell application "Google Chrome"
  if (count of windows) is 0 then return ""
  try
    return URL of active tab of front window
  on error
    return ""
  end try
end tell
'''
    try:
        return run_osascript(script)
    except Exception:
        return ""


def chrome_find_url(substr: str) -> str:
    script = f'''
tell application "Google Chrome"
  repeat with w in windows
    repeat with t in tabs of w
      set u to URL of t
      if u contains "{substr}" then return u
    end repeat
  end repeat
  return ""
end tell
'''
    try:
        return run_osascript(script)
    except Exception:
        return ""


def chrome_js_new_tab(url: str, js: str, delay: float = 3.5) -> str:
    b64 = base64.b64encode(js.encode("utf-8")).decode("ascii")
    script = f'''
tell application "Google Chrome"
  if (count of windows) is 0 then make new window
  tell front window
    set newTab to make new tab with properties {{URL:"{url}"}}
  end tell
  delay {delay}
  try
    set jsResult to execute newTab javascript "eval(atob(\\"{b64}\\"))"
  on error errMsg
    set jsResult to "JS_ERROR:" & errMsg
  end try
  close newTab
  return jsResult
end tell
'''
    return run_osascript(script)


def parse_ts(ts: str) -> int:
    parts = [int(float(p)) for p in ts.split(":")]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return int(parts[0])


def fmt_ts(seconds: float) -> str:
    s = int(seconds)
    return f"[{s // 60:02d}:{s % 60:02d}]"


def vtt_to_lines(vtt: str) -> list[str]:
    lines_out: list[str] = []
    blocks = re.split(r"\n\s*\n", vtt.strip())
    last_text = None
    for block in blocks:
        block = block.strip()
        if not block or block.startswith("WEBVTT") or block.startswith("NOTE"):
            continue
        blines = block.splitlines()
        if blines and "-->" not in blines[0]:
            blines = blines[1:]
        if not blines or "-->" not in blines[0]:
            continue
        timing = blines[0]
        if not re.match(r"(\d{1,2}:)?\d{1,2}:\d{2}[\.,]\d{3}\s*-->", timing):
            continue
        start_raw = timing.split("-->")[0].strip().replace(",", ".")
        if start_raw.count(":") == 1:
            start_raw = "00:" + start_raw
        h, mn, rest = start_raw.split(":")
        start = int(h) * 3600 + int(mn) * 60 + int(float(rest))
        text = " ".join(blines[1:]).strip()
        text = re.sub(r"<[^>]+>", "", text)
        text = re.sub(r"\s+", " ", text).strip()
        if not text or text == last_text:
            continue
        last_text = text
        lines_out.append(f"{fmt_ts(start)} {text}")
    return lines_out


def srt_to_lines(srt: str) -> list[str]:
    # Reuse VTT parser: cue numbers are stripped when the first line has no -->
    normalized = "WEBVTT\n\n" + srt.replace("\r\n", "\n").replace(",", ".")
    return vtt_to_lines(normalized)


def caption_text_to_lines(text: str, suffix: str = "") -> list[str]:
    suf = suffix.lower().lstrip(".")
    body = text.lstrip()
    if suf in {"srt"} or (not body.startswith("WEBVTT") and re.search(r"^\d+\s*$", body, re.M)):
        return srt_to_lines(text)
    return vtt_to_lines(text if body.startswith("WEBVTT") else "WEBVTT\n\n" + text)


def find_sidecar_captions(media_path: Path) -> Path | None:
    """Find .srt/.vtt next to a media file (or return the path if it is already a caption)."""
    p = media_path.expanduser().resolve()
    if not p.exists():
        return None
    if p.suffix.lower() in CAPTION_EXTS or p.suffix.lower() == ".webvtt":
        return p
    stem = p.with_suffix("")
    candidates = [
        stem.with_suffix(".srt"),
        stem.with_suffix(".vtt"),
        stem.with_suffix(".webvtt"),
        Path(str(stem) + ".en.srt"),
        Path(str(stem) + ".en.vtt"),
        Path(str(stem) + ".eng.srt"),
        Path(str(stem) + ".eng.vtt"),
    ]
    for c in candidates:
        if c.exists():
            return c
    # Same folder: any caption whose name starts with the media stem
    parent = p.parent
    prefix = stem.name.lower()
    hits = sorted(
        [
            f
            for f in parent.iterdir()
            if f.is_file()
            and f.suffix.lower() in CAPTION_EXTS | {".webvtt"}
            and f.stem.lower().startswith(prefix)
        ]
    )
    return hits[0] if hits else None


def media_player_current_file() -> Path | None:
    """Best-effort: path of the file currently open in VLC or IINA."""
    scripts = [
        # VLC
        'tell application "System Events" to if not (exists process "VLC") then return ""\n'
        'tell application "VLC" to try\n'
        "  return path of current item\n"
        "on error\n"
        '  return ""\n'
        "end try",
        # IINA (URL/path of current player core — may be file://)
        'tell application "System Events" to if not (exists process "IINA") then return ""\n'
        'tell application "IINA" to try\n'
        "  return path of document 1\n"
        "on error\n"
        '  return ""\n'
        "end try",
    ]
    for sc in scripts:
        try:
            raw = run_osascript(sc)
        except Exception:
            continue
        raw = (raw or "").strip()
        if not raw:
            continue
        if raw.startswith("file:"):
            from urllib.parse import unquote, urlparse

            raw = unquote(urlparse(raw).path)
        p = Path(raw)
        if p.exists():
            return p
    return None


def try_local_sidecar(out_path: Path, media_hint: str | None = None) -> bool:
    hint = media_hint or os.environ.get("CLIP_VIDEO_FILE") or os.environ.get("LESSON_VIDEO_FILE") or ""
    candidates: list[Path] = []
    if hint:
        candidates.append(Path(hint).expanduser())
    player = media_player_current_file()
    if player:
        print(f"Open media player file: {player}", flush=True)
        candidates.append(player)

    seen: set[str] = set()
    for c in candidates:
        key = str(c)
        if key in seen:
            continue
        seen.add(key)
        cap = find_sidecar_captions(c)
        if not cap:
            if c.exists() and c.suffix.lower() not in CAPTION_EXTS | {".webvtt"}:
                print(f"No sidecar .srt/.vtt found next to {c.name}", flush=True)
            continue
        try:
            text = cap.read_text(encoding="utf-8", errors="replace")
        except Exception as e:
            print(f"Could not read {cap}: {e}", flush=True)
            continue
        lines = caption_text_to_lines(text, cap.suffix)
        if len(lines) >= 3:
            write_transcript(out_path, lines, f"local captions ({cap.name})")
            return True
        print(f"Caption file too short: {cap}", flush=True)
    return False


def download_text(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X) clip-grab/1.0"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def write_transcript(path: Path, lines: list[str], source: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Transcript saved from {source} ({len(lines)} lines) → {path}", flush=True)


def ensure_js_ok(raw: str) -> str:
    if raw.startswith("JS_ERROR:"):
        print(raw, flush=True)
        print("Enable: Chrome → View → Developer → Allow JavaScript from Apple Events", flush=True)
        raise RuntimeError(raw)
    return raw


# --- YouTube -----------------------------------------------------------------

YT_SHOW_TRANSCRIPT_JS = r"""
(() => {
  const already = document.querySelectorAll('transcript-segment-view-model, ytd-transcript-segment-renderer').length;
  if (already >= 3) return JSON.stringify({ok:true, already:true, count:already});
  const buttons = Array.from(document.querySelectorAll('button, [role=button]'));
  const btn = buttons.find(el => {
    const a = (el.getAttribute('aria-label') || '').trim().toLowerCase();
    const t = (el.innerText || '').trim().toLowerCase();
    return a === 'show transcript' || t === 'show transcript' ||
           (a.includes('show transcript')) || (t === 'transcript' && a.includes('transcript'));
  });
  if (!btn) {
    const hints = buttons.map(b => (b.getAttribute('aria-label') || b.innerText || '').trim())
      .filter(x => /transcrip/i.test(x)).slice(0, 12);
    return JSON.stringify({ok:false, reason:'no_show_transcript_button', hints});
  }
  btn.click();
  return JSON.stringify({ok:true, clicked:(btn.getAttribute('aria-label') || btn.innerText || '').trim()});
})();
"""

YT_COLLECT_JS = r"""
(() => {
  const out = {ok:false, lines:[], mode:null};
  const modern = Array.from(document.querySelectorAll('transcript-segment-view-model'));
  if (modern.length) {
    out.mode = 'transcript-segment-view-model';
    for (const el of modern) {
      const tEl = el.querySelector('.ytwTranscriptSegmentViewModelTimestamp, div[aria-hidden="true"]');
      const textEl = el.querySelector('span[role="text"], .ytAttributedStringHost');
      const t = (tEl && tEl.textContent || '').trim();
      let text = (textEl && textEl.textContent || '').trim();
      if (!text) {
        const parts = (el.innerText || '').split('\n').map(s => s.trim()).filter(Boolean);
        text = parts.filter(s => s !== t && !/^\d+\s+seconds?$/i.test(s) && !/minute/i.test(s)).join(' ');
      }
      text = text.replace(/\s+/g, ' ').trim();
      if (/^\d{1,2}:\d{2}(?::\d{2})?$/.test(t) && text.length >= 2) out.lines.push({t, text});
    }
  }
  if (out.lines.length < 3) {
    const legacy = Array.from(document.querySelectorAll('ytd-transcript-segment-renderer'));
    if (legacy.length) out.mode = (out.mode ? out.mode + '+' : '') + 'ytd-transcript-segment-renderer';
    for (const el of legacy) {
      const tEl = el.querySelector('.segment-timestamp');
      const textEl = el.querySelector('.segment-text, yt-formatted-string.segment-text');
      const t = (tEl && tEl.textContent || '').trim();
      const text = (textEl && textEl.textContent || '').replace(/\s+/g, ' ').trim();
      if (/^\d{1,2}:\d{2}(?::\d{2})?$/.test(t) && text.length >= 2) out.lines.push({t, text});
    }
  }
  const seen = new Set();
  const dedup = [];
  for (const ln of out.lines) {
    const k = ln.t + '|' + ln.text;
    if (seen.has(k)) continue;
    seen.add(k);
    dedup.push(ln);
  }
  out.lines = dedup;
  out.ok = out.lines.length >= 3;
  return JSON.stringify(out);
})();
"""

def youtube_video_id(url: str) -> str | None:
    m = re.search(r"[?&]v=([\w-]{6,})", url)
    if m:
        return m.group(1)
    m = re.search(r"youtu\.be/([\w-]{6,})", url)
    return m.group(1) if m else None


def try_youtube(out_path: Path, url: str | None = None) -> bool:
    if url is None:
        active = chrome_active_url()
        url = active if youtube_video_id(active or "") else chrome_find_url("youtube.com/watch")
        if not url:
            url = chrome_find_url("youtu.be/")
    if not url or not youtube_video_id(url):
        return False

    vid = youtube_video_id(url)
    print(f"Found YouTube video {vid}", flush=True)
    pred = f"v={vid}" if "youtube.com/watch" in url else vid

    try:
        raw = ensure_js_ok(chrome_js_on_tab(YT_SHOW_TRANSCRIPT_JS, pred))
    except Exception as e:
        print(f"YouTube tab not readable: {e}", flush=True)
        return False
    if raw == "NO_TAB":
        return False
    try:
        shown = json.loads(raw)
    except json.JSONDecodeError:
        print(f"Unexpected YouTube response: {raw[:200]}", flush=True)
        return False
    if not shown.get("ok"):
        print(f"YouTube has no transcript button ({shown.get('reason')}).", flush=True)
        return False

    # Wait for panel segments to render
    lines_src = []
    mode = None
    for _ in range(8):
        time.sleep(0.4)
        raw2 = ensure_js_ok(chrome_js_on_tab(YT_COLLECT_JS, pred))
        try:
            data = json.loads(raw2)
        except json.JSONDecodeError:
            continue
        if data.get("ok") and len(data.get("lines") or []) >= 3:
            lines_src = data["lines"]
            mode = data.get("mode")
            break

    if len(lines_src) < 3:
        print("YouTube transcript panel did not load enough lines.", flush=True)
        return False

    lines = []
    for ln in lines_src:
        try:
            sec = parse_ts(ln["t"])
        except Exception:
            continue
        text = re.sub(r"\s+", " ", ln["text"]).strip()
        if text:
            lines.append(f"{fmt_ts(sec)} {text}")
    if len(lines) < 3:
        return False
    write_transcript(out_path, lines, f"YouTube transcript panel ({mode or 'ui'})")
    return True


# --- Vimeo (any site / direct player tab) ------------------------------------

FIND_VIMEO_JS = r"""
(() => {
  // Page itself is a Vimeo player / watch URL
  const here = location.href || '';
  let m = here.match(/player\.vimeo\.com\/video\/(\d+)/i) || here.match(/vimeo\.com\/(?:video\/)?(\d{6,})/i);
  if (m) {
    const id = m[1];
    const player = here.includes('player.vimeo.com')
      ? here
      : ('https://player.vimeo.com/video/' + id);
    return JSON.stringify({ok:true, id, player, source:'page'});
  }
  // Embedded iframe on any host
  const urls = Array.from(document.querySelectorAll('iframe'))
    .map(f => f.src || f.getAttribute('data-ghl-last-src') || '')
    .filter(Boolean);
  const hit = urls.find(u => /vimeo\.com\/video\/\d+/i.test(u));
  if (!hit) return JSON.stringify({ok:false, reason:'no_vimeo_iframe', urls:urls.slice(0,10)});
  m = hit.match(/vimeo\.com\/video\/(\d+)/i);
  return JSON.stringify({ok:true, id:m[1], player:hit, source:'iframe'});
})();
"""


def vimeo_id_from_url(url: str) -> str | None:
    if not url:
        return None
    m = re.search(r"player\.vimeo\.com/video/(\d+)", url, re.I)
    if m:
        return m.group(1)
    m = re.search(r"vimeo\.com/(?:video/)?(\d{6,})", url, re.I)
    return m.group(1) if m else None


def chrome_all_tab_urls() -> list[str]:
    script = '''
tell application "Google Chrome"
  set out to ""
  repeat with w in windows
    repeat with t in tabs of w
      set out to out & (URL of t) & linefeed
    end repeat
  end repeat
  return out
end tell
'''
    try:
        raw = run_osascript(script)
    except Exception:
        return []
    return [u.strip() for u in raw.splitlines() if u.strip()]


def find_vimeo_player_in_tabs() -> tuple[str, str] | None:
    """Return (player_url, video_id) from any open Chrome tab (direct or embed)."""
    # Direct player / vimeo.com tabs first
    for u in chrome_all_tab_urls():
        vid = vimeo_id_from_url(u)
        if vid:
            player = u if "player.vimeo.com/video/" in u else f"https://player.vimeo.com/video/{vid}"
            return player, vid

    # Scan tab pages for Vimeo iframes (any website)
    for u in chrome_all_tab_urls():
        if not u.startswith("http"):
            continue
        if "youtube.com" in u or "youtu.be/" in u:
            continue
        if "vimeo.com" in u:
            continue  # already handled as direct player above
        pred = u.split("?")[0]
        try:
            raw = chrome_js_on_tab(FIND_VIMEO_JS, pred)
        except Exception:
            continue
        if raw in ("NO_TAB",) or raw.startswith("JS_ERROR:"):
            continue
        try:
            info = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if info.get("ok") and info.get("player") and info.get("id"):
            return info["player"], str(info["id"])
    return None

EXTRACT_TRACKS_JS = r"""
(() => {
  const out = {ok:false, tracks:[], domLines:[], domLinesFromText:[]};
  const html = document.documentElement.innerHTML;
  function extractJsonArray(source, key) {
    const needle = '"' + key + '"';
    const i = source.indexOf(needle);
    if (i < 0) return null;
    const lb = source.indexOf('[', i);
    if (lb < 0) return null;
    let depth = 0, inStr = false, esc = false;
    for (let j = lb; j < source.length; j++) {
      const ch = source[j];
      if (inStr) {
        if (esc) esc = false;
        else if (ch === '\\') esc = true;
        else if (ch === '"') inStr = false;
        continue;
      }
      if (ch === '"') inStr = true;
      else if (ch === '[') depth++;
      else if (ch === ']') {
        depth--;
        if (depth === 0) return source.slice(lb, j + 1);
      }
    }
    return null;
  }
  const arr = extractJsonArray(html, 'text_tracks');
  if (arr) {
    try {
      const tracks = JSON.parse(arr);
      out.tracks = tracks.map(t => ({
        id: t.id, lang: t.lang, kind: t.kind, label: t.label,
        url: String(t.url || '').replace(/\\u0026/g, '&'),
        enabled: t.enabled, default: t.default, provenance: t.provenance
      }));
    } catch (e) {
      out.parseError = String(e);
    }
  }
  document.querySelectorAll('video').forEach(v => {
    try {
      for (const tr of v.textTracks || []) {
        if (!tr.cues) continue;
        for (const c of tr.cues) out.domLines.push({start: c.startTime, text: c.text});
      }
    } catch (e) {}
  });
  out.ok = out.tracks.length > 0 || out.domLines.length > 0;
  return JSON.stringify(out);
})();
"""

SCRAPE_TRANSCRIPT_PANEL_JS = r"""
(() => {
  const buttons = Array.from(document.querySelectorAll('button, [role=button]'));
  const tbtn = buttons.find(el => {
    const t = (el.innerText || '').trim();
    const a = el.getAttribute('aria-label') || '';
    return /^transcript$/i.test(t) || /transcript/i.test(a);
  });
  if (tbtn) { try { tbtn.click(); } catch (e) {} }
  return 'clicked';
})();
"""

COLLECT_PANEL_JS = r"""
(() => {
  const out = {ok:false, lines:[]};
  const timeNodes = [];
  document.querySelectorAll('div, span, p, li, button').forEach(el => {
    if (el.children && el.children.length > 0) return;
    const tx = (el.textContent || '').trim();
    if (/^\d{1,2}:\d{2}(\.\d+)?$/.test(tx)) timeNodes.push(el);
  });
  for (const tn of timeNodes) {
    const t = tn.textContent.trim();
    let text = '';
    const p = tn.parentElement;
    if (p) {
      const parts = Array.from(p.childNodes).map(n => (n.textContent || '').trim()).filter(Boolean);
      text = parts.filter(x => x !== t).join(' ').trim();
      if (text.length < 8 && p.parentElement) {
        text = (p.parentElement.innerText || '').replace(t, '').trim();
      }
    }
    text = text.replace(/\s+/g, ' ').trim();
    if (text.length >= 8 && !/^(Play|Pause|Settings|Fullscreen|Search transcript)/i.test(text)) {
      out.lines.push({t, text});
    }
  }
  const seen = new Set();
  const dedup = [];
  for (const ln of out.lines) {
    const k = ln.t + '|' + ln.text;
    if (seen.has(k)) continue;
    seen.add(k);
    dedup.push(ln);
  }
  out.lines = dedup;
  out.ok = out.lines.length >= 3;
  return JSON.stringify(out);
})();
"""


def try_vimeo_on_host(out_path: Path, host_substr: str) -> bool:
    try:
        raw = ensure_js_ok(chrome_js_on_tab(FIND_VIMEO_JS, host_substr))
    except Exception as e:
        print(f"Chrome tab ({host_substr}) not readable: {e}", flush=True)
        return False
    if raw == "NO_TAB":
        return False
    try:
        info = json.loads(raw)
    except json.JSONDecodeError:
        return False
    if not info.get("ok"):
        return False
    return _vimeo_from_player(out_path, info["player"], info["id"])


def try_vimeo_active(out_path: Path) -> bool:
    """If the active tab is Vimeo or embeds Vimeo (any site), grab from that."""
    try:
        raw = ensure_js_ok(chrome_js_active(FIND_VIMEO_JS))
    except Exception:
        return False
    if raw in ("NO_TAB",) or raw.startswith("JS_ERROR:"):
        return False
    try:
        info = json.loads(raw)
    except json.JSONDecodeError:
        return False
    if not info.get("ok"):
        return False
    return _vimeo_from_player(out_path, info["player"], info["id"])


def try_vimeo_any_tab(out_path: Path) -> bool:
    """Scan all Chrome tabs for a Vimeo player URL or iframe embed on any website."""
    found = find_vimeo_player_in_tabs()
    if not found:
        return False
    player_url, vid = found
    return _vimeo_from_player(out_path, player_url, vid)


def _vimeo_from_player(out_path: Path, player_url: str, vid: str) -> bool:
    print(f"Found Vimeo player {vid}", flush=True)
    # If a tab is already on this player, extract in place; else open briefly.
    pred = f"player.vimeo.com/video/{vid}"
    raw2 = None
    try:
        existing = chrome_find_url(pred)
        if existing:
            raw2 = ensure_js_ok(chrome_js_on_tab(EXTRACT_TRACKS_JS, pred))
        if not raw2 or raw2 == "NO_TAB" or raw2.startswith("JS_ERROR:"):
            raw2 = ensure_js_ok(chrome_js_new_tab(player_url, EXTRACT_TRACKS_JS, delay=4.0))
    except Exception as e:
        print(f"Could not open Vimeo player tab: {e}", flush=True)
        return False
    try:
        tracks_info = json.loads(raw2)
    except json.JSONDecodeError:
        print(f"Unexpected player response: {raw2[:300]}", flush=True)
        return False

    tracks = tracks_info.get("tracks") or []

    def score(t):
        s = 0
        lang = (t.get("lang") or "").lower()
        label = (t.get("label") or "").lower()
        if t.get("enabled") or t.get("default"):
            s += 5
        if lang.startswith("en"):
            s += 3
        if "auto" not in label:
            s += 1
        if t.get("url"):
            s += 1
        return s

    tracks = sorted([t for t in tracks if t.get("url")], key=score, reverse=True)
    for t in tracks:
        try:
            print(f"Downloading captions ({t.get('label') or t.get('lang')})…", flush=True)
            vtt = download_text(t["url"])
            lines = vtt_to_lines(vtt)
            if len(lines) >= 3:
                write_transcript(
                    out_path,
                    lines,
                    f"Vimeo captions ({t.get('label') or t.get('lang')})",
                )
                return True
        except Exception as e:
            print(f"Caption download failed: {e}", flush=True)

    cue_lines = tracks_info.get("domLines") or []
    if len(cue_lines) >= 3:
        lines = [
            f"{fmt_ts(c['start'])} {c['text'].strip()}"
            for c in cue_lines
            if c.get("text", "").strip()
        ]
        if len(lines) >= 3:
            write_transcript(out_path, lines, "player textTracks")
            return True

    print("Trying Vimeo transcript panel…", flush=True)
    b64_click = base64.b64encode(SCRAPE_TRANSCRIPT_PANEL_JS.encode()).decode()
    b64_collect = base64.b64encode(COLLECT_PANEL_JS.encode()).decode()
    script = f'''
tell application "Google Chrome"
  tell front window
    set newTab to make new tab with properties {{URL:"{player_url}"}}
  end tell
  delay 3.5
  try
    execute newTab javascript "eval(atob(\\"{b64_click}\\"))"
    delay 1.2
    set jsResult to execute newTab javascript "eval(atob(\\"{b64_collect}\\"))"
  on error errMsg
    set jsResult to "JS_ERROR:" & errMsg
  end try
  close newTab
  return jsResult
end tell
'''
    try:
        raw3 = run_osascript(script)
    except Exception as e:
        print(f"Transcript panel scrape failed: {e}", flush=True)
        return False
    if raw3.startswith("JS_ERROR:"):
        print(raw3, flush=True)
        return False
    try:
        panel = json.loads(raw3)
    except json.JSONDecodeError:
        panel = {"ok": False, "lines": []}
    lines_src = panel.get("lines") or []
    if len(lines_src) >= 3:
        lines = []
        for ln in lines_src:
            try:
                sec = parse_ts(ln["t"])
            except Exception:
                continue
            text = re.sub(r"\s+", " ", ln["text"]).strip()
            if text:
                lines.append(f"{fmt_ts(sec)} {text}")
        if len(lines) >= 3:
            write_transcript(out_path, lines, "Vimeo transcript panel")
            return True
    return False


# --- HTML5 <video> + <track> -------------------------------------------------

HTML5_TRACKS_JS = r"""
(() => {
  const out = {ok:false, videoCount:0, trackTags:[], cues:[], fetched:[]};
  const videos = Array.from(document.querySelectorAll('video'));
  out.videoCount = videos.length;
  for (const v of videos) {
    try {
      for (const tr of v.textTracks || []) {
        try { if (tr.mode === 'disabled') tr.mode = 'hidden'; } catch (e) {}
        try {
          if (tr.cues) {
            for (const c of tr.cues) {
              const text = String(c.text || '').replace(/\s+/g, ' ').trim();
              if (text) out.cues.push({start:c.startTime, text, lang:tr.language||'', label:tr.label||''});
            }
          }
        } catch (e) {}
      }
    } catch (e) {}
  }
  document.querySelectorAll('track').forEach(tr => {
    const kind = (tr.kind || '').toLowerCase();
    if (kind && kind !== 'subtitles' && kind !== 'captions' && kind !== 'descriptions') return;
    out.trackTags.push({
      kind: tr.kind, src: tr.src || '', srclang: tr.srclang || '',
      label: tr.label || '', def: !!tr.default
    });
  });
  for (const t of out.trackTags) {
    if (!t.src) continue;
    try {
      const xhr = new XMLHttpRequest();
      xhr.open('GET', t.src, false);
      xhr.send(null);
      if (xhr.status >= 200 && xhr.status < 400 && (xhr.responseText || '').length > 20) {
        out.fetched.push({
          kind: t.kind, srclang: t.srclang, label: t.label, def: t.def,
          src: t.src, body: xhr.responseText
        });
      }
    } catch (e) {
      out.fetchError = String(e);
    }
  }
  out.ok = out.cues.length >= 3 || out.fetched.length > 0;
  return JSON.stringify(out);
})();
"""


def _file_url_to_path(url: str) -> Path | None:
    if not url.startswith("file:"):
        return None
    from urllib.parse import unquote, urlparse

    path = unquote(urlparse(url).path)
    p = Path(path)
    return p if p.exists() else None


def _html5_result_to_transcript(out_path: Path, data: dict) -> bool:
    fetched = list(data.get("fetched") or [])

    # Fill track bodies Chrome couldn't fetch (file:// blocked; some http CORS).
    for t in data.get("trackTags") or []:
        src = t.get("src") or ""
        if not src or any(f.get("src") == src for f in fetched):
            continue
        body = None
        local = _file_url_to_path(src)
        if local:
            try:
                body = local.read_text(encoding="utf-8", errors="replace")
            except Exception as e:
                print(f"Could not read local track {local}: {e}", flush=True)
        elif src.startswith("http://") or src.startswith("https://"):
            try:
                body = download_text(src)
            except Exception as e:
                print(f"Could not download track {src[:80]}: {e}", flush=True)
        if body and len(body) > 20:
            fetched.append({**t, "body": body, "src": src})

    def score(t):
        s = 0
        lang = (t.get("srclang") or "").lower()
        label = (t.get("label") or "").lower()
        if t.get("def"):
            s += 5
        if lang.startswith("en") or "en" in label:
            s += 3
        return s

    for t in sorted(fetched, key=score, reverse=True):
        lines = caption_text_to_lines(t.get("body") or "", ".vtt")
        if len(lines) >= 3:
            label = t.get("label") or t.get("srclang") or "track"
            write_transcript(out_path, lines, f"HTML5 track ({label})")
            return True

    cues = data.get("cues") or []
    if len(cues) >= 3:
        lines = []
        last = None
        for c in cues:
            text = re.sub(r"\s+", " ", str(c.get("text") or "")).strip()
            if not text or text == last:
                continue
            last = text
            lines.append(f"{fmt_ts(c.get('start') or 0)} {text}")
        if len(lines) >= 3:
            write_transcript(out_path, lines, "HTML5 textTracks cues")
            return True
    return False


def _html5_data_usable(data: dict) -> bool:
    if (data.get("cues") or []) and len(data.get("cues") or []) >= 3:
        return True
    if data.get("fetched"):
        return True
    for t in data.get("trackTags") or []:
        if _file_url_to_path(t.get("src") or ""):
            return True
        if (t.get("src") or "").startswith("http"):
            return True
    return False


def try_html5_active(out_path: Path) -> bool:
    try:
        raw = ensure_js_ok(chrome_js_active(HTML5_TRACKS_JS))
    except Exception:
        return False
    if raw in ("NO_TAB",) or raw.startswith("JS_ERROR:"):
        return False
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return False
    if not _html5_data_usable(data):
        return False
    print(
        f"Found HTML5 video tracks on active tab "
        f"(videos={data.get('videoCount')}, cues={len(data.get('cues') or [])}, "
        f"files={len(data.get('fetched') or [])}, tags={len(data.get('trackTags') or [])})",
        flush=True,
    )
    return _html5_result_to_transcript(out_path, data)


def try_html5_any_tab(out_path: Path) -> bool:
    for u in chrome_all_tab_urls():
        if not u.startswith("http") and not u.startswith("file:"):
            continue
        if "youtube.com" in u or "youtu.be/" in u or "vimeo.com" in u:
            continue
        pred = u.split("?")[0]
        if len(pred) < 8:
            continue
        try:
            raw = chrome_js_on_tab(HTML5_TRACKS_JS, pred)
        except Exception:
            continue
        if raw in ("NO_TAB",) or raw.startswith("JS_ERROR:"):
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not _html5_data_usable(data):
            continue
        print(f"Found HTML5 tracks on tab: {pred[:80]}", flush=True)
        if _html5_result_to_transcript(out_path, data):
            return True
    return False


def _tab_match_key(url: str) -> str | None:
    """Stable substring for AppleScript 'URL contains …' matching."""
    key = (url or "").split("#", 1)[0].strip()
    if not key or '"' in key or "\\" in key:
        return None
    return key


def try_pinned_source(out_path: Path, url: str) -> bool:
    """Grab captions only from the tab that was open when recording started."""
    url = (url or "").strip()
    if not url:
        return False
    shown = url if len(url) <= 100 else url[:100] + "…"
    print(f"Grab locked to start tab: {shown}", flush=True)

    if youtube_video_id(url):
        return try_youtube(out_path, url)

    key = _tab_match_key(url)
    if not key:
        print("Start URL can't be matched safely; skipping pinned grab.", flush=True)
        return False

    # Vimeo embed / player on that exact tab
    try:
        raw = ensure_js_ok(chrome_js_on_tab(FIND_VIMEO_JS, key))
    except Exception as e:
        print(f"Start tab not readable for Vimeo: {e}", flush=True)
        raw = ""
    if raw and raw != "NO_TAB" and not raw.startswith("JS_ERROR:"):
        try:
            info = json.loads(raw)
        except json.JSONDecodeError:
            info = {}
        if info.get("ok") and info.get("player") and info.get("id"):
            if _vimeo_from_player(out_path, info["player"], str(info["id"])):
                return True

    # Direct Vimeo URL (no iframe needed)
    vid = vimeo_id_from_url(url)
    if vid:
        player = url if "player.vimeo.com/video/" in url else f"https://player.vimeo.com/video/{vid}"
        if _vimeo_from_player(out_path, player, vid):
            return True

    # HTML5 <video>/<track> on that exact tab
    try:
        raw = ensure_js_ok(chrome_js_on_tab(HTML5_TRACKS_JS, key))
    except Exception as e:
        print(f"Start tab not readable for HTML5: {e}", flush=True)
        return False
    if raw in ("NO_TAB",) or raw.startswith("JS_ERROR:"):
        print("Start tab is no longer open in Chrome.", flush=True)
        return False
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return False
    if not _html5_data_usable(data):
        return False
    print(
        f"Found HTML5 tracks on start tab "
        f"(videos={data.get('videoCount')}, cues={len(data.get('cues') or [])}, "
        f"files={len(data.get('fetched') or [])}, tags={len(data.get('trackTags') or [])})",
        flush=True,
    )
    return _html5_result_to_transcript(out_path, data)


def try_chrome_active_only(out_path: Path) -> bool:
    """Use only the front Chrome tab (no scanning other tabs)."""
    active = chrome_active_url()
    print(f"Chrome active tab: {active or '(none)'}", flush=True)
    if not active:
        return False
    if youtube_video_id(active):
        if try_youtube(out_path, active):
            return True
    if try_vimeo_active(out_path):
        return True
    if try_html5_active(out_path):
        return True
    return False


def try_chrome_any_tab(out_path: Path) -> bool:
    """Active tab first, then scan other Chrome tabs (used by `clip grab`)."""
    active = chrome_active_url()
    print(f"Chrome active tab: {active or '(none)'}", flush=True)

    if youtube_video_id(active or ""):
        if try_youtube(out_path, active):
            return True

    if try_vimeo_active(out_path):
        return True

    if try_html5_active(out_path):
        return True

    if chrome_find_url("youtube.com/watch") or chrome_find_url("youtu.be/"):
        if try_youtube(out_path):
            return True

    if try_vimeo_any_tab(out_path):
        return True

    if try_html5_any_tab(out_path):
        return True
    return False


def main() -> int:
    if len(sys.argv) < 2:
        print(
            "Usage: grab_transcript.py /path/to/transcript.txt [video_or_caption_file]",
            file=sys.stderr,
        )
        return 2
    out_path = Path(sys.argv[1])
    media_hint = sys.argv[2] if len(sys.argv) > 2 else (os.environ.get("CLIP_VIDEO_FILE") or os.environ.get("LESSON_VIDEO_FILE"))
    pinned = (os.environ.get("CLIP_SOURCE_URL") or "").strip()
    scope = (os.environ.get("CLIP_GRAB_SCOPE") or "").strip().lower()

    # 1) Local sidecar captions (fast, no Chrome required)
    if try_local_sidecar(out_path, media_hint):
        return 0

    # 2–4) Chrome sources
    if pinned:
        if try_pinned_source(out_path, pinned):
            return 0
        print(
            "Could not grab a transcript from the start tab "
            "(local sidecar / YouTube / Vimeo / HTML5 tracks).",
            flush=True,
        )
        return 1

    if scope in {"active", "active_only", "front"}:
        if try_chrome_active_only(out_path):
            return 0
    else:
        if try_chrome_any_tab(out_path):
            return 0

    print(
        "Could not grab a transcript (local sidecar / YouTube / Vimeo / HTML5 tracks).",
        flush=True,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
