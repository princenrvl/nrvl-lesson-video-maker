"""Finds newer releases on GitHub and replaces the app with the newest one.

A release has the full DMG and a small zip. The zip leaves out the RUNTIME folders, which rarely change, and
is named after their fingerprint: an app with the same fingerprint can reuse its own copies.
"""
import hashlib
import http.client
import os
import re
import shutil
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

from models import Problem, fetch

RELEASES = "https://api.github.com/repos/princenrvl/nrvl-lesson-video-maker/releases"
RUNTIME = ("python", "tex", "model", "bin")


def number(version):
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", version)
    return tuple(map(int, match.groups())) if match else (0,)


def changes(text):
    """The "What's new" part of a release's text, or all of it."""
    part = re.search(r"^## What's new\s*\n(.*?)(?=^## |\Z)", text or "", re.M | re.S)
    return (part[1] if part else text or "").strip()


def find(version, runtime):
    """Return the newest release and the changes since this version, or None when up to date."""
    newer = sorted((r for r in fetch(RELEASES, timeout=15)
                    if not r["draft"] and not r["prerelease"] and number(r["tag_name"]) > number(version)),
                   key=lambda r: number(r["tag_name"]), reverse=True)
    if not newer:
        return None
    files = newer[0]["assets"]
    file = (next((f for f in files if f["name"].endswith(f"-update-{runtime}.zip")), None)
            or next((f for f in files if f["name"].endswith(".dmg")), None))
    if not file or not (file.get("digest") or "").startswith("sha256:"):
        return None  # still being published
    return {"version": newer[0]["tag_name"].removeprefix("v"), "size": file["size"],
            "url": file["browser_download_url"], "sha256": file["digest"].removeprefix("sha256:"),
            "notes": [{"version": r["tag_name"].removeprefix("v"), "changes": changes(r["body"])}
                      for r in newer]}


class AnyServer(http.client.HTTPSConnection):
    """GitHub's files are on several servers. If one cannot be reached, try the next."""

    def connect(self):
        problem = OSError("no server found")
        for *_, address in socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM):
            try:
                plain = socket.create_connection(address[:2], min(self.timeout, 15))
                plain.settimeout(self.timeout)
                self.sock = self._context.wrap_socket(plain, server_hostname=self.host)
                return
            except OSError as error:
                problem = error
        raise problem


class AnyServerHandler(urllib.request.HTTPSHandler):
    def https_open(self, request):
        return self.do_open(AnyServer, request, context=self._context)


def download(update, target, progress):
    """Fetch the file, continuing where it stopped when the connection drops."""
    web = urllib.request.build_opener(AnyServerHandler)
    done, failures = 0, 0
    with open(target, "w+b") as file:
        while done < update["size"]:
            request = urllib.request.Request(update["url"], headers={
                "User-Agent": "LessonVideoMaker", "Range": f"bytes={done}-"})
            started = done
            try:
                with web.open(request, timeout=60) as source:
                    if source.status != 206:  # the server sends the whole file again
                        done = started = 0
                    file.seek(done)
                    while block := source.read(1 << 16):
                        file.write(block)
                        done += len(block)
                        progress(f"Downloading {done * 100 // update['size']}%")
                problem = OSError("the connection closed early")
            except (OSError, http.client.HTTPException) as error:
                problem = error
            if done < update["size"]:
                failures = 1 if done > started else failures + 1
                if failures > 5:
                    raise Problem("GitHub could not be reached. Check your connection and try again. "
                                  f"({problem})")
                time.sleep(failures)
        file.seek(0)
        if hashlib.file_digest(file, "sha256").hexdigest() != update["sha256"]:
            raise Problem("The download was damaged. Try again.")


def install(update, app, progress):
    """Put the new version where app is. The caller then calls restart() and quits."""
    if app.suffix != ".app" or "/AppTranslocation/" in str(app) or not os.access(app.parent, os.W_OK):
        raise Problem("Drag the app into Applications and open it from there. Then it can update itself.")
    # Next to the app, so the final swap is two renames on one disk.
    work = app.parent / f".{app.stem} update"
    shutil.rmtree(work, ignore_errors=True)
    new, old = work / "new.app", work / "old.app"
    file = work / ("update.dmg" if update["url"].endswith(".dmg") else "update.zip")

    def run(*command):
        subprocess.run(command, check=True, capture_output=True, text=True)

    try:
        work.mkdir()
        download(update, file, progress)
        progress("Preparing the new version")
        if file.suffix == ".zip":
            resources = new / "Contents/Resources"
            resources.mkdir(parents=True)
            for folder in RUNTIME:  # -c makes instant copies that share disk space
                run("/bin/cp", "-Rc", app / "Contents/Resources" / folder, resources)
            run("/usr/bin/ditto", "-x", "-k", file, new)
        else:
            disk = work / "disk"
            run("/usr/bin/hdiutil", "attach", "-quiet", "-nobrowse", "-readonly", "-noverify",
                "-mountpoint", disk, file)
            try:
                run("/usr/bin/ditto", next(disk.glob("*.app")), new)
            finally:
                run("/usr/bin/hdiutil", "detach", "-quiet", "-force", disk)
        # The signature lists every file, so this also proves that the reused folders fit.
        run("/usr/bin/codesign", "--verify", "--strict", new)
        if (new / "Contents/Resources/app/VERSION").read_text().strip() != update["version"]:
            raise Problem("The download is not the version it says it is.")
        app.rename(old)
        try:
            new.rename(app)
        except OSError:
            old.rename(app)
            raise
    except subprocess.CalledProcessError as error:
        shutil.rmtree(work, ignore_errors=True)
        raise Problem(f"The update could not be prepared: {error.stderr.strip()[-300:]}") from None
    except (OSError, StopIteration) as error:
        shutil.rmtree(work, ignore_errors=True)
        raise Problem(f"The update stopped: {error}") from None
    except Problem:
        shutil.rmtree(work, ignore_errors=True)
        raise
    return work


def restart(app, work):
    """Open the app again once this process has quit, and delete the old version."""
    subprocess.Popen(["/bin/sh", "-c", 'while kill -0 "$1" 2>/dev/null; do sleep 0.2; done\n'
                      'sleep 1; open "$2" || { sleep 3; open "$2"; }; rm -rf "$3"',
                      "sh", str(os.getpid()), app, work], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
