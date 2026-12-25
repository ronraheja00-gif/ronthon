"""Makes the narrated demo video: slides plus a real recording of the prototype being used."""
from __future__ import annotations

import base64
import shutil
import subprocess
import sys
import time
import wave
from pathlib import Path
from typing import Literal

import imageio_ffmpeg
from playwright.sync_api import Error as PWError
from pydantic import BaseModel, Field

from . import browser, config

FPS = 30


class Step(BaseModel):
    narration: str = Field(description="One or two spoken sentences describing what the viewer sees now")
    action: Literal["none", "click", "type", "select", "press", "scroll"]
    selector: str = Field(description="CSS selector matching exactly one element; empty for none")
    value: str = Field(description="Text to type, option value to select, or key to press; else empty")


class Demo(BaseModel):
    steps: list[Step]


# ---------- voice ----------

def _piper(text: str, out: Path, voice: str) -> None:
    from piper_tts import PiperVoice
    from piper_tts.download_voices import download_voice
    folder = config.path("voices")
    folder.mkdir(parents=True, exist_ok=True)
    model = folder / f"{voice}.onnx"
    if not model.exists():
        download_voice(voice, folder)
    if voice not in _voices:
        _voices[voice] = PiperVoice.load(model)
    with wave.open(str(out), "wb") as w:
        _voices[voice].synthesize_wav(text, w)


_voices: dict = {}


def _system(text: str, out: Path, _voice: str) -> None:
    txt = out.with_suffix(".txt")
    txt.write_text(text, "utf-8")
    if sys.platform == "win32":
        ps = ("Add-Type -AssemblyName System.Speech;$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
              "$s.SetOutputToWaveFile($args[1]);$s.Speak([IO.File]::ReadAllText($args[0]));$s.Dispose()")
        cmd = ["powershell", "-NoProfile", "-Command", f"& {{{ps}}} '{txt}' '{out}'"]
    elif sys.platform == "darwin":
        cmd = ["say", "-f", str(txt), "-o", str(out), "--data-format=LEI16@22050"]
    else:
        cmd = [shutil.which("espeak-ng") or "espeak-ng", "-f", str(txt), "-w", str(out)]
    subprocess.run(cmd, check=True, capture_output=True, timeout=180)


def speak(text: str, out: Path, voice: str) -> float:
    """Writes a wav and returns its length in seconds. Tries the natural voice, then the computer's own."""
    errors = []
    for engine in (_piper, _system):
        try:
            engine(text, out, voice)
            with wave.open(str(out)) as w:
                return w.getnframes() / w.getframerate()
        except Exception as e:  # engines fail in many ways (missing model, no binary, no network); try the next one
            errors.append(f"{engine.__name__}: {type(e).__name__}: {e}")
    raise RuntimeError("No voice engine works. " + " | ".join(errors))


# ---------- prototype driving ----------

CURSOR = """() => { if (document.getElementById('__cur')) return;
const c = document.createElement('div'); c.id='__cur';
c.style.cssText='position:fixed;left:0;top:0;width:26px;height:26px;margin:-13px;border-radius:50%;background:rgba(20,20,20,.28);'+
'border:2px solid #fff;box-shadow:0 1px 6px rgba(0,0,0,.45);z-index:2147483647;pointer-events:none;transform:translate(640px,360px);transition:transform .45s ease';
document.documentElement.appendChild(c); window.__cur=(x,y)=>{c.style.transform=`translate(${x}px,${y}px)`}; }"""


def do(page, s: Step, slow: bool = False) -> None:
    if s.action == "none":
        return
    if s.action == "press":
        page.keyboard.press(s.value)
        return
    el = page.locator(s.selector)
    n = el.count()
    if n != 1:
        raise PWError(f"selector {s.selector!r} matches {n} elements, expected exactly 1")
    el.scroll_into_view_if_needed()
    if slow:
        box = el.bounding_box()
        if box:
            page.evaluate("([x,y]) => window.__cur && window.__cur(x,y)", [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2])
            page.wait_for_timeout(550)
    if s.action == "click":
        el.click()
    elif s.action == "type":
        el.fill("")
        el.press_sequentially(s.value, delay=min(45, 2500 / max(1, len(s.value)))) if slow else el.fill(s.value)
    elif s.action == "select":
        el.select_option(s.value)


def rehearse(ctx, app: Path, demo: Demo, shots: Path) -> tuple[list[str], list[Path]]:
    """Runs the demo once at full speed. Returns problems found and a screenshot after each step."""
    problems, images = [], []
    with browser.clean_page(ctx) as page:
        page.on("pageerror", lambda e: problems.append(f"JavaScript error: {e}"))
        page.on("console", lambda m: problems.append(f"Console error: {m.text}") if m.type == "error" else None)
        page.goto(app.resolve().as_uri())
        for i, s in enumerate(demo.steps):
            try:
                do(page, s)
            except PWError as e:
                problems.append(f"Demo step {i + 1} ({s.action} {s.selector}): {str(e).splitlines()[0]}")
            page.wait_for_timeout(500)
            f = shots / f"shot-{i + 1:02d}.png"
            page.screenshot(path=str(f))
            images.append(f)
        if page.evaluate("document.documentElement.scrollWidth > innerWidth + 2"):
            problems.append("The page scrolls sideways at 1280px width")
    return problems, images


def record(ctx, app: Path, demo: Demo, durations: list[float], folder: Path) -> tuple[list[tuple[Path, float]], list[float]]:
    """Real-time recording. Returns frames with timestamps, and when each step's narration starts."""
    folder.mkdir(parents=True, exist_ok=True)
    with browser.clean_page(ctx) as page:
        page.goto(app.resolve().as_uri())
        page.evaluate(CURSOR)
        page.wait_for_timeout(300)
        cdp = page.context.new_cdp_session(page)
        frames: list[tuple[Path, float]] = []

        def on_frame(ev):
            f = folder / f"f{len(frames):05d}.jpg"
            f.write_bytes(base64.b64decode(ev["data"]))
            frames.append((f, time.monotonic()))
            cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]})

        cdp.on("Page.screencastFrame", on_frame)
        first = folder / "f-first.jpg"
        page.screenshot(path=str(first), type="jpeg", quality=92)
        t0 = time.monotonic()
        cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 92, "maxWidth": 1920, "maxHeight": 1080})
        starts = []
        for s, secs in zip(demo.steps, durations):
            begin = time.monotonic()
            starts.append(begin - t0)
            do(page, s, slow=True)
            page.wait_for_timeout(max(300, (secs + 0.35 - (time.monotonic() - begin)) * 1000))
        end = time.monotonic() - t0
        cdp.send("Page.stopScreencast")
    timed = [(first, 0.0)] + [(f, max(0.0, t - t0)) for f, t in frames]
    out = [(f, (timed[i + 1][1] if i + 1 < len(timed) else end) - t) for i, (f, t) in enumerate(timed)]
    return [(f, d) for f, d in out if d > 0], starts


# ---------- assembly ----------

def ffmpeg(*args: str) -> None:
    r = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", *args],
                       capture_output=True, text=True, timeout=1800)
    if r.returncode:
        raise RuntimeError(f"ffmpeg: {r.stderr[-800:]}")


def _q(p: Path) -> str:
    return str(p.resolve().as_posix()).replace("'", r"'\''")


SCALE = f"scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:-1:-1:color=white,fps={FPS},scale=out_range=tv:out_color_matrix=bt709,format=yuv420p,setsar=1"
ENC = ["-c:v", "libx264", "-preset", "medium", "-crf", "19", "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-ac", "2"]


def still(img: Path, wav: Path, secs: float, out: Path) -> Path:
    ffmpeg("-loop", "1", "-i", str(img), "-i", str(wav), "-t", f"{secs + 0.6:.3f}", "-vf", SCALE,
           "-af", "adelay=200:all=1,apad", *ENC, str(out))
    return out


def demo_clip(frames, starts, wavs: list[Path], out: Path) -> Path:
    listing = out.with_suffix(".txt")
    lines = [f"file '{_q(f)}'\nduration {d:.4f}" for f, d in frames]
    listing.write_text("ffconcat version 1.0\n" + "\n".join(lines) + f"\nfile '{_q(frames[-1][0])}'\n", "utf-8")
    total = sum(d for _, d in frames)
    inputs, chain = [], []
    for i, (w, t) in enumerate(zip(wavs, starts)):
        inputs += ["-i", str(w)]
        chain.append(f"[{i + 1}:a]aresample=44100,adelay={int(t * 1000) + 150}:all=1[a{i}]")
    mix = "".join(f"[a{i}]" for i in range(len(wavs))) + f"amix=inputs={len(wavs)}:normalize=0,apad[a]"
    ffmpeg("-f", "concat", "-safe", "0", "-i", str(listing), *inputs, "-filter_complex",
           f"[0:v]{SCALE}[v];" + ";".join(chain) + ";" + mix, "-map", "[v]", "-map", "[a]", "-t", f"{total:.3f}", *ENC, str(out))
    return out


def length(path: Path) -> float:
    _, secs = imageio_ffmpeg.count_frames_and_secs(str(path))
    return secs


def make(ctx, app: Path, demo: Demo, slides: list, frames: list[Path], folder: Path, voice: str, max_seconds: int) -> Path:
    """Slides before the last one or two open the video, then the demo, then the rest."""
    work = folder / "video"
    work.mkdir(parents=True, exist_ok=True)
    s_wav = [work / f"s{i}.wav" for i in range(len(slides))]
    s_len = [speak(s.narration, w, voice) for s, w in zip(slides, s_wav)]
    d_wav = [work / f"d{i}.wav" for i in range(len(demo.steps))]
    d_len = [speak(s.narration, w, voice) for s, w in zip(demo.steps, d_wav)]

    # Screenshot slides repeat the live demo, so the video leaves them out; then drop from the middle until it fits.
    keep = [i for i, s in enumerate(slides) if s.kind != "screenshot"]
    demo_time = sum(max(x + 0.35, 2.0) for x in d_len)
    while keep and demo_time + sum(s_len[i] + 0.6 for i in keep) > max_seconds - 4:
        middle = [i for i in keep if slides[i].kind in ("points", "flow")] or keep[1:-1] or keep
        keep.remove(middle[-1])
    if demo_time > max_seconds - 4:
        raise RuntimeError(f"The demo alone runs {demo_time:.0f}s; the limit is {max_seconds}s")

    opening = [i for i in keep if slides[i].kind in ("title", "statement")]
    clips = [still(frames[i], s_wav[i], s_len[i], work / f"a{i}.mp4") for i in opening]
    clips.append(demo_clip(*record(ctx, app, demo, d_len, work / "frames"), d_wav, work / "demo.mp4"))
    clips += [still(frames[i], s_wav[i], s_len[i], work / f"b{i}.mp4") for i in keep if i not in opening]
    # Joined by re-encoding: a plain stream copy drops clips whose encoder settings differ slightly.
    n = len(clips)
    out = folder / "demo.mp4"
    ffmpeg(*[x for c in clips for x in ("-i", str(c))], "-filter_complex",
           "".join(f"[{i}:v][{i}:a]" for i in range(n)) + f"concat=n={n}:v=1:a=1[v][a]", "-map", "[v]", "-map", "[a]", *ENC,
           "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
           "-movflags", "+faststart", str(out))
    if length(out) > max_seconds:
        raise RuntimeError(f"Video is longer than the {max_seconds}s limit")
    shutil.rmtree(work, ignore_errors=True)
    return out
