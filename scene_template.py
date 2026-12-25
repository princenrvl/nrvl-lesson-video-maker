"""Runs a generated lesson script in ManimGL with narration kept in sync.

app.py starts this file in its own process and passes the script and voice through
environment variables. The script is the body of construct(). It is checked, then run
with only the names in lesson_names() available.
"""
import ast
import builtins
import hashlib
import json
import os
import re
import subprocess
import sys
import textwrap
from contextlib import contextmanager
from pathlib import Path
from types import FunctionType, SimpleNamespace

from manimlib import *
from pydub import AudioSegment

AUDIO_CACHE = Path(os.environ.get("LESSON_CACHE", "audio_cache"))
PAUSE = 0.25  # silence after each line, in seconds
CHARS_PER_SECOND = 13  # normal teaching pace


# ---------- Voice ----------

class VoiceError(Exception):
    """The voice engine failed. The script is not at fault, so app.py must not ask for a repair."""


def speak(job, engine=[]):
    """Send one job to voice.py, starting it on first use: loading takes about 15 seconds."""
    if not engine:
        engine.append(subprocess.Popen([sys.executable, Path(__file__).with_name("voice.py")],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True))
    try:
        print(json.dumps(job), file=engine[0].stdin, flush=True)
        answer = json.loads(engine[0].stdout.readline())
    except (OSError, ValueError):
        raise VoiceError("The voice engine stopped. The reason is in Library/Logs, in Lesson Video Maker.log.") from None
    if "error" in answer:
        raise VoiceError(answer["error"])


def speech(text, voice):
    """Return a WAV of text, reusing the cached one if text and voice are unchanged.

    voice is {"sample": path, "ref_text": the exact words in the sample}.
    """
    # The engine copies the pace of the voice sample, pauses included, so set the length here.
    # shortcut: digits and symbols count as single characters, so scripts must spell numbers out
    fields = {"text": text, "ref_text": voice["ref_text"],
              "duration": round(max(1, len(text) / CHARS_PER_SECOND), 2)}
    audio = Path(voice["sample"]).read_bytes()
    key = hashlib.sha256(json.dumps(fields, sort_keys=True).encode() + audio).hexdigest()
    path = AUDIO_CACHE / f"{key}.wav"
    if not path.exists():
        AUDIO_CACHE.mkdir(exist_ok=True)
        # Write then rename, so an interrupted run never leaves a broken clip in the cache.
        partial = path.with_suffix(".part")
        speak({**fields, "sample": voice["sample"], "out": str(partial)})
        partial.replace(path)
    return path


# ---------- Safety check ----------

NUMPY = """abs arange arccos arcsin arctan arctan2 argmax argmin array ceil clip concatenate cos
cosh cross cumsum diff dot e exp eye floor full inf isclose linspace log log10 log2 max maximum
mean median meshgrid min minimum ones outer pi polyfit polyval power round sign sin sinh sort
sqrt square std sum tan tanh transpose var vstack hstack where zeros""".split()
NUMPY_RANDOM = "choice default_rng normal permutation rand randint randn seed uniform".split()
BUILTINS = """abs all any bool dict enumerate filter float int isinstance len list map max min
range reversed round set sorted str sum tuple zip""".split()
SCENE_METHODS = {"add", "bring_to_back", "bring_to_front", "clear", "frame", "mobjects", "play",
                 "remove", "say", "time", "wait"}
FUNCTION_MODULES = {f"manimlib.{m}" for m in (
    "mobject.mobject_update_utils", "utils.bezier", "utils.color", "utils.rate_functions",
    "utils.space_ops")}
# Attributes and arguments that reach files, pickled data or interpreter internals.
BLOCKED = {"additional_preamble", "compiler", "deserialize", "dump", "dumps", "file_name",
           "file_name_to_svg_string", "filename", "format", "format_map", "image_file",
           "dark_image_file", "save_to_file", "load", "serialize", "svg_string", "template",
           "tofile"}
INTERNALS = re.compile(r"_|(gi|cr|ag|tb|f|co|func)_(frame|code|back|globals|builtins|locals|next)")
TEX_FILE_COMMANDS = re.compile(
    r"\\(input|include|write|openin|openout|read|catcode|csname|usepackage|special|def|let)"
    r"(?![a-z])|\^\^")


def lesson_names():
    """Everything a lesson script may use."""
    names = {"np": SimpleNamespace(
        **{n: getattr(np, n) for n in NUMPY},
        random=SimpleNamespace(**{n: getattr(np.random, n) for n in NUMPY_RANDOM}))}
    for name, value in globals().items():
        if name.startswith("_"):
            continue
        if isinstance(value, type):
            reads_files = (issubclass(value, (ImageMobject, TexturedSurface))
                           or issubclass(value, SVGMobject) and not issubclass(value, StringMobject))
            allowed = issubclass(value, (Mobject, Animation)) and not reads_files
        elif isinstance(value, FunctionType):
            allowed = value.__module__ in FUNCTION_MODULES
        else:
            allowed = name.isupper() and value.__class__.__module__ in ("builtins", "numpy")
        if allowed:
            names[name] = value
    for ours in ("AUDIO_CACHE", "NUMPY", "NUMPY_RANDOM", "BUILTINS",
                 "SCENE_METHODS", "FUNCTION_MODULES", "BLOCKED"):
        names.pop(ours, None)
    names["__builtins__"] = {n: getattr(builtins, n) for n in BUILTINS}
    return names


def check_script(script, names):
    """Parse script and raise ValueError if it uses anything a lesson does not need."""
    tree = ast.parse(textwrap.dedent(script))
    known = set(names) | set(BUILTINS) | {"self"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            known.add(node.id)
        elif isinstance(node, ast.arg):
            known.add(node.arg)
        elif isinstance(node, ast.FunctionDef):
            known.add(node.name)
    scene_uses = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Attribute)}

    def reject(node, why):
        raise ValueError(f"Script rejected, line {getattr(node, 'lineno', '?')}: {why}")

    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            reject(node, "imports are not allowed")
        if isinstance(node, (ast.ClassDef, ast.Global, ast.Nonlocal)):
            reject(node, f"{type(node).__name__} is not allowed")
        if isinstance(node, ast.Name):
            if node.id not in known or node.id.startswith("__"):
                reject(node, f"unknown or blocked name '{node.id}'")
            if node.id == "self" and id(node) not in scene_uses:
                reject(node, "self can only be used as self.method")
        if isinstance(node, ast.Attribute):
            if node.attr in BLOCKED or INTERNALS.match(node.attr):
                reject(node, f"blocked attribute '{node.attr}'")
            if (isinstance(node.value, ast.Name) and node.value.id == "self"
                    and (node.attr not in SCENE_METHODS or not isinstance(node.ctx, ast.Load))):
                reject(node, f"self.{node.attr} is not available")
        if isinstance(node, ast.keyword) and (node.arg is None or node.arg in BLOCKED):
            reject(node.value, f"blocked argument '{node.arg or '**'}'")
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if TEX_FILE_COMMANDS.search(node.value):
                reject(node, "this LaTeX command is not allowed")
    if ".say(" not in script:
        raise ValueError("Script rejected: it has no narration")
    return tree


# ---------- Scene ----------

class Lesson(Scene):
    @contextmanager
    def say(self, text):
        self.lines = getattr(self, "lines", 0) + 1
        Path(os.environ["LESSON_PROGRESS"]).write_text(str(self.lines))
        clip = speech(text, json.loads(os.environ["LESSON_VOICE"]))
        duration = AudioSegment.from_file(clip).duration_seconds
        end = self.time + duration + PAUSE
        self.add_sound(str(clip))
        yield duration
        if end > self.time:
            self.wait(end - self.time)

    def construct(self):
        names = lesson_names()
        tree = check_script(Path(os.environ["LESSON_SCRIPT"]).read_text(), names)
        exec(compile(tree, "script", "exec"), {**names, "self": self})
