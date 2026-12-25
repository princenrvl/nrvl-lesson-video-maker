"""Lesson Video Maker: topic in, narrated ManimGL video out. An NRVL product."""
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import webbrowser
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).parent  # Resources/app inside the built app
RESOURCES = ROOT.parent
PYTHON = RESOURCES / "python/bin/python3.12"
DATA = Path.home() / "Library/Application Support/Lesson Video Maker"
VIDEOS = Path.home() / "Movies/Lesson Video Maker"
VERSION = (ROOT / "VERSION").read_text().strip()
# Finder starts apps with a bare PATH. The app's own tools come first, then where claude and codex live.
os.environ["PATH"] = ":".join(str(folder) for folder in (
    RESOURCES / "bin", RESOURCES / "tex/bin/universal-darwin", Path.home() / ".local/bin",
    "/opt/homebrew/bin", "/usr/local/bin", os.environ["PATH"]))
os.environ["TEXMFVAR"] = str(DATA / "tex")
os.environ.pop("PYTHONHOME", None)  # set by the launcher for this process only

import webview  # noqa: E402
from AppKit import NSAppearance, NSApplication  # noqa: E402

import models  # noqa: E402
import updates  # noqa: E402
from models import Problem  # noqa: E402

VOICES = json.loads((ROOT / "voices/voices.json").read_text())
# Kept outside the page's folder, because any web page can read what the window's local server serves.
MY_VOICE = DATA / "recordings/my_voice.wav"
WORDS_PER_SECOND = 2.6  # measured on a finished video, pauses included
RENDER_TIMEOUT = 600
MAX_REPAIRS = 2
# Frame size in ManimGL units, and the size of the example's axes.
FRAMES = {"landscape": (14.22, 8, 7, 4), "portrait": (8, 14.22, 6, 5)}

INSTRUCTIONS = r"""
You write narrated teaching animations for data science students, using ManimGL (3b1b's manimlib), NOT Manim Community.
Return ONLY the body of construct(self): plain Python, no imports, class, def construct, markdown or comments.

Rules:
- Every visual happens inside `with self.say("...") as duration:`. The run_times in a block sum to at most duration * 0.9.
- Narration is one short sentence per block, in plain spoken English. Spell out numbers and symbols ("x squared").
- Include at least one Tex formula and one graph with a moving part. Points sit on their curve and tangents have the true slope.
- Frame is <W> wide, <H> high (<SHAPE>). Keep everything within x -<X>..<X> and y -<Y>..<Y>, and use the whole height. FadeOut old items before reusing their space. Never overlap text.
- ManimGL names: ShowCreation, Tex(R"..."), Text, axes.get_graph(f), axes.c2p(x, y), ValueTracker, always_redraw, FadeIn, FadeOut, Write, Transform. Use set_stroke/set_fill for color. No Create, MathTex, axes.plot, files or images.

Example:
axes = Axes((-3, 3), (0, 9, 3), width=<AW>, height=<AH>).shift(0.8 * DOWN)
curve = axes.get_graph(lambda x: x**2).set_stroke(BLUE, 5)
with self.say("Here is x squared.") as duration:
    self.play(ShowCreation(axes), run_time=duration * 0.4)
    self.play(ShowCreation(curve), run_time=duration * 0.5)
""".strip()


def instructions(shape):
    width, height, axes_width, axes_height = FRAMES[shape]
    text = INSTRUCTIONS
    for name, value in {"W": width, "H": height, "SHAPE": shape, "X": round(width / 2 - 0.5, 1),
                        "Y": round(height / 2 - 0.5, 1), "AW": axes_width,
                        "AH": axes_height}.items():
        text = text.replace(f"<{name}>", str(value))
    return text


def pixels(shape, short_side):
    if shape not in FRAMES or short_side not in (720, 1080, 1440, 2160):
        raise Problem("Choose a shape and a resolution first.")
    long_side = short_side * 16 // 9
    return (long_side, short_side) if shape == "landscape" else (short_side, long_side)


def add_usage(total, used):
    """Sum two usages. The cost stays unknown unless a model reported one."""
    costs = [u["cost"] for u in (total, used) if u["cost"] is not None]
    return {**{k: total[k] + used[k] for k in ("input", "output", "cached")},
            "cost": sum(costs) if costs else None}


class Api:
    """What the page can call. Errors reach the page as rejected promises."""

    def __init__(self):
        self._window = None
        self._progress = None  # file the running scene writes its narration line number to
        self._my_words = ""
        self._stopped = False
        self._update = None
        self._update_progress = ""

    def start(self):
        return {"version": VERSION, "voices": VOICES, "services": list(models.ONLINE)}

    def list_models(self, provider, service, key):
        names, hint = models.list_models(provider, service, key)
        return {"models": names, "hint": hint}

    def get_key(self, service):
        """Open the page where the user can make a free key."""
        webbrowser.open(models.ONLINE[service][1])

    def find_update(self):
        runtime = ROOT / "RUNTIME"  # written by build.sh
        self._update = updates.find(VERSION, runtime.read_text().strip() if runtime.exists() else "")
        return self._update and {key: self._update[key] for key in ("version", "size", "notes")}

    def update_progress(self):
        return self._update_progress

    def install_update(self):
        """Swap in the new version, then quit. The new version opens by itself."""
        app = ROOT.parents[2]
        work = updates.install(self._update, app, lambda text: setattr(self, "_update_progress", text))
        updates.restart(app, work)
        models.stop()
        os._exit(0)

    def stop(self):
        self._stopped = True
        models.stop()

    def _write(self, *args):
        """One model call, or a Problem if the user pressed Stop meanwhile."""
        try:
            return models.write(*args)
        finally:
            self._check_stopped()

    def _check_stopped(self):
        if self._stopped:
            raise Problem("Stopped.")

    def write_script(self, topic, seconds, shape, provider, model, key):
        if not topic.strip():
            raise Problem("Type a topic first.")
        self._stopped = False
        words = int(seconds * WORDS_PER_SECOND)
        started = time.monotonic()
        script, used = self._write(
            provider, model, instructions(shape),
            f"Topic: {topic}\nTotal narration: about {words} words.", key)
        return {"script": script, "usage": used, "seconds": time.monotonic() - started}

    def pick_sample(self):
        """Choose a voice sample file. Returns its name, or None if cancelled."""
        picked = self._window.create_file_dialog(
            webview.FileDialog.OPEN, file_types=("Audio (*.wav;*.mp3;*.m4a;*.aac;*.aiff;*.flac)",))
        if not picked:
            return None
        self._keep_sample(picked[0])
        return Path(picked[0]).name

    def save_recording(self, data):
        with tempfile.NamedTemporaryFile() as file:
            file.write(base64.b64decode(data))
            file.flush()
            self._keep_sample(file.name)

    def _keep_sample(self, source):
        MY_VOICE.parent.mkdir(parents=True, exist_ok=True)
        done = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", source, "-t", "20", "-vn", "-ac",
                               "1", "-ar", "24000", MY_VOICE], capture_output=True, text=True)
        if done.returncode:
            raise Problem("That file could not be read as audio.")

    def use_my_voice(self, words, permission):
        if not MY_VOICE.exists():
            raise Problem("Record or choose a voice sample first.")
        if not words.strip():
            raise Problem("Type the exact words spoken in the sample.")
        if not permission:
            raise Problem("Tick the permission box first.")
        self._my_words = words.strip()

    def _voice(self, name):
        if name in VOICES:
            return {"sample": str(ROOT / "voices" / VOICES[name]["file"]),
                    "ref_text": VOICES[name]["text"]}
        if not self._my_words:
            raise Problem("Set up your voice first.")
        return {"sample": str(MY_VOICE), "ref_text": self._my_words}

    def progress(self):
        """The narration line being made now, or 0."""
        try:
            return int(self._progress.read_text())
        except (AttributeError, OSError, ValueError):
            return 0

    def render(self, script, voice, shape, short_side, provider, model, key):
        """Render, asking the model for at most MAX_REPAIRS repairs if the script fails."""
        if not script.strip():
            raise Problem("Write a script first.")
        voice = self._voice(voice)
        size = pixels(shape, short_side)
        self._stopped = False
        used = models.usage(0, 0)
        started = time.monotonic()
        for repairs in range(MAX_REPAIRS + 1):
            video, error = self._render_once(script, voice, shape, size)
            self._check_stopped()
            # A voice problem is not the script's fault, so a repair would waste tokens.
            if video or "VoiceError" in error or repairs == MAX_REPAIRS:
                break
            try:
                script, extra = self._write(
                    provider, model, instructions(shape),
                    f"Fix this script. Return all of it.\n\n{script}\n\nError:\n{error}", key)
            except Problem as problem:
                self._check_stopped()
                error += f"\n\nThe repair failed too. {problem}"
                break
            used = add_usage(used, extra)
        return {"video": video, "error": error, "script": script, "usage": used,
                "repairs": repairs, "seconds": time.monotonic() - started}

    def _render_once(self, script, voice, shape, size):
        """Render in a separate process. Returns (video name, None) or (None, error text)."""
        with tempfile.TemporaryDirectory() as folder:
            files = {name: Path(folder, name) for name in ("script.py", "progress", "config.yml")}
            files["script.py"].write_text(script)
            files["config.yml"].write_text(f"sizes:\n  frame_height: {FRAMES[shape][1]}\n")
            self._progress = files["progress"]
            env = {**os.environ, "LESSON_SCRIPT": str(files["script.py"]),
                   "LESSON_VOICE": json.dumps(voice), "LESSON_PROGRESS": str(self._progress),
                   "LESSON_CACHE": str(DATA / "audio_cache")}
            try:
                code, _, err = models.run(
                    [PYTHON, "-m", "manimlib", ROOT / "scene_template.py", "Lesson", "-w",
                     "-r", f"{size[0]}x{size[1]}", "--config_file", files["config.yml"],
                     "--video_dir", folder, "--file_name", "lesson"],
                    RENDER_TIMEOUT, cwd=folder, env=env)
            except subprocess.TimeoutExpired:
                raise Problem("Rendering passed 10 minutes and was stopped. Try again, because the "
                              "finished narration is kept, or choose a lower resolution.") from None
            if code:
                print(err, file=sys.stderr, flush=True)  # the whole story goes to the log
                lines = err.replace("\r", "\n").strip().splitlines()
                return None, "\n".join(lines[-15:])
            name = f"lesson_{datetime.now():%Y%m%d_%H%M%S}.mp4"
            shutil.move(Path(folder, "lesson.mp4"), VIDEOS / name)
        return name, None

    def save_copy(self, name):
        """Save a copy of a finished video. Returns False if cancelled."""
        name = Path(name).name
        target = self._window.create_file_dialog(webview.FileDialog.SAVE, save_filename=name)
        if not target:
            return False
        shutil.copyfile(VIDEOS / name, target if isinstance(target, str) else target[0])
        return True


def prepare_page():
    """Copy the page next to links to the videos, so its small local server can play them."""
    page = DATA / "page"
    shutil.rmtree(page, ignore_errors=True)
    shutil.copytree(ROOT / "ui", page)
    VIDEOS.mkdir(parents=True, exist_ok=True)
    (page / "videos").symlink_to(VIDEOS)
    (page / "voices").symlink_to(ROOT / "voices")
    return str(page / "index.html")


if __name__ == "__main__":
    NSApplication.sharedApplication().setAppearance_(  # a dark title bar to match the page
        NSAppearance.appearanceNamed_("NSAppearanceNameDarkAqua"))
    (DATA / "audio_cache").mkdir(parents=True, exist_ok=True)
    api = Api()
    api._window = webview.create_window(
        f"Lesson Video Maker {VERSION}", prepare_page(), js_api=api, width=1280, height=860,
        min_size=(800, 640), background_color="#26335C")
    webview.start()  # returns when the window closes
    models.stop()
    os._exit(0)  # skip waiting for worker threads, which could start a repair call
