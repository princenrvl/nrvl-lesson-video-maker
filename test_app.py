"""Checks the script safety check, audio cache and model calls. No voice, AI or rendering needed.

Run with the built Python:  build/python/bin/python3.12 test_app.py
"""
import hashlib
import json
import re
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import models
import scene_template as st
import updates

GOOD = '''
axes = Axes((-3, 3), (0, 9))
x = ValueTracker(-2)
dot = always_redraw(lambda: Dot(axes.c2p(x.get_value(), np.square(x.get_value()))))
with self.say("Roll downhill.") as duration:
    self.play(Write(Tex(R"\\frac{df}{dx} = 2x")), x.animate.set_value(0), run_time=duration * 0.8)
'''
BAD = [
    "import os",
    "from os import system",
    "open('/etc/passwd')",
    "eval('1')",
    "exec('1')",
    "getattr(self, 'play')",
    "__import__('os')",
    "os.remove('x')",
    "requests.get('http://example.com')",
    "Path('x').write_text('y')",
    "().__class__.__bases__",
    "(i for i in [1]).gi_frame.f_back.f_globals",
    "np.load('x')",
    "self.file_writer.begin()",
    "s = [self][0]",
    "'{0.__class__}'.format(1)",
    "Circle().deserialize(b'x')",
    "ImageMobject('http://example.com/x.png')",
    "SVGMobject(file_name='/etc/passwd')",
    r"Tex(R'\input{/etc/passwd}')",
    "Tex('x', **{'template': 'y'})",
]


def rejected(script):
    try:
        st.check_script(script + "\n# .say(", st.lesson_names())
    except ValueError as error:
        return "line" in str(error)
    return False


def test_safety_check():
    st.check_script(GOOD, st.lesson_names())
    for script in BAD:
        assert rejected(script), f"not blocked: {script}"
    # A local variable named os must not expose the real module at run time.
    names = st.lesson_names()
    assert not {"os", "requests", "Path", "open"} & (set(names) | set(names["__builtins__"]))


def test_audio_cache():
    def fake(job):
        Path(job["out"]).write_bytes(b"wav")

    with tempfile.TemporaryDirectory() as folder, \
            mock.patch.object(st, "AUDIO_CACHE", Path(folder)), \
            mock.patch.object(st, "speak", side_effect=fake) as speak:
        sample = Path(folder, "me.wav")
        sample.write_bytes(b"voice one")
        voice = {"sample": str(sample), "ref_text": "hello"}
        first = st.speech("Hi", voice)
        assert st.speech("Hi", voice) == first and speak.call_count == 1  # reused
        st.speech("Bye", voice)
        assert speak.call_count == 2  # new text
        sample.write_bytes(b"voice two")
        assert st.speech("Hi", voice) != first and speak.call_count == 3  # new sample, same path


def test_models():
    """Local and free models, against a stand-in server that speaks their API."""
    seen = []

    class Server(BaseHTTPRequestHandler):
        def reply(self, code, body):
            self.send_response(code)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def do_GET(self):
            self.reply(200, {"data": [{"id": n} for n in ("tiny", "models/tiny:free", "whisper-1")]})

        def do_POST(self):
            seen.append(self.headers.get("Authorization"))
            self.rfile.read(int(self.headers["Content-Length"]))
            if seen[-1] == "Bearer bad":
                return self.reply(401, {})
            self.reply(200, {"choices": [{"message": {
                "content": "<think>hm</think>Here:\n```python\nx = 1\n```\nDone"}}],
                "usage": {"prompt_tokens": 7, "completion_tokens": 3}})

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    with mock.patch.object(models, "LOCAL", {"Ollama": base}), \
            mock.patch.object(models, "ONLINE", {"OpenRouter": (base, ""), "Groq": (base, "")}):
        assert models.list_models("local")[0] [0] == "Ollama: tiny"
        script, used = models.write("local", "Ollama: tiny", "", "hi")
        assert script == "x = 1" and (used["input"], used["output"]) == (7, 3)
        assert models.list_models("online", "OpenRouter")[0] == ["OpenRouter: tiny:free"]
        assert models.list_models("online", "Groq")[0] == []  # needs a key
        assert models.list_models("online", "Groq", "k")[0] == ["Groq: tiny", "Groq: tiny:free"]
        models.write("online", "OpenRouter: tiny:free", "", "hi", "good")
        assert seen == [None, "Bearer good"]  # the key goes only to the online model
        for model, key in (
                ("OpenRouter: paid", "good"), ("OpenRouter: tiny:free", ""),
                ("Groq: tiny", "bad"), ("Elsewhere: tiny", "good")):
            try:
                models.write("online", model, "", "hi", key)
            except models.Problem:
                continue
            raise AssertionError(f"accepted {model} with key {key!r}")
    server.shutdown()


def test_stop():
    # The grandchild keeps the output open, so run() returns early only if it is stopped too.
    threading.Timer(0.5, models.stop).start()
    began = time.time()
    models.run(["/bin/sh", "-c", "sleep 20 & wait"], 30)
    assert time.time() - began < 5


def test_find_update():
    def release(tag, body="", assets=("a.dmg", "a-update-abc.zip"), **state):
        return {"tag_name": tag, "body": body, "draft": False, "prerelease": False, "assets": [
            {"name": n, "size": 1, "digest": "sha256:x", "browser_download_url": n} for n in assets], **state}
    releases = [release("v0.1.9", "Old text"), release("v0.1.10", "Hi\n## What's new\n- One\n\n## Install\nx"),
                release("v0.1.8"), release("v0.2.0", draft=True), release("v0.3.0", prerelease=True)]
    with mock.patch.object(updates, "fetch", lambda *a, **k: releases):
        found = updates.find("0.1.8", "abc")
        assert (found["version"], found["url"]) == ("0.1.10", "a-update-abc.zip")
        assert found["notes"] == [{"version": "0.1.10", "changes": "- One"}, {"version": "0.1.9", "changes": "Old text"}]
        assert updates.find("0.1.8", "other")["url"] == "a.dmg"  # other runtime: full download
        assert updates.find("0.1.10", "abc") is None
        releases[1]["assets"] = []
        assert updates.find("0.1.8", "abc") is None  # still uploading


def test_download_resumes():
    data, asked = bytes(range(256)) * 2000, []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            start = int(self.headers["Range"][6:-1])
            asked.append(start)
            self.send_response(206)
            self.send_header("Content-Length", str(len(data) - start))
            self.end_headers()
            self.wfile.write(data[start:start + 200_000])  # then drops the connection

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    update = {"url": f"http://127.0.0.1:{server.server_port}/", "size": len(data),
              "sha256": hashlib.sha256(data).hexdigest()}
    with tempfile.TemporaryDirectory() as folder, mock.patch.object(time, "sleep"):
        target = Path(folder, "file")
        updates.download(update, target, lambda text: None)
        assert target.read_bytes() == data and asked == [0, 200_000, 400_000]
        try:
            updates.download({**update, "sha256": "0"}, target, lambda text: None)
        except models.Problem:
            pass
        else:
            raise AssertionError("accepted a damaged download")
    server.shutdown()


def test_page_names():
    # pywebview runs `var keys` and `var value` in the page. The same name there silently loses every reply.
    page = Path(__file__).with_name("ui") / "app.js"
    assert not re.search(r"^(const|let|class|function) (keys|value)\b", page.read_text(), re.M)


if __name__ == "__main__":
    test_safety_check()
    test_audio_cache()
    test_models()
    test_stop()
    test_find_update()
    test_download_resumes()
    test_page_names()
    print("OK")
