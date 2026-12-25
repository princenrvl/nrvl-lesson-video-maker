<p align="center">
  <img src="ui/icon.png" width="128" alt="Lesson Video Maker icon">
</p>

<h1 align="center">Lesson Video Maker</h1>

<p align="center">
  <b>Type a topic and get a short maths animation, narrated from start to finish.</b><br>
  A Mac app built on ManimGL. AN NRVL Product, created by NRVL in NRVL Labs.
</p>

<p align="center">
  <a href="https://github.com/princenrvl/nrvl-lesson-video-maker/releases/latest"><img alt="Download" src="https://img.shields.io/github/v/release/princenrvl/nrvl-lesson-video-maker?label=download&color=33c7b8"></a>
  <img alt="macOS 15+" src="https://img.shields.io/badge/macOS-15%2B-111111">
  <img alt="Apple silicon only" src="https://img.shields.io/badge/Apple%20silicon-only-111111">
  <img alt="Videos from 720p to 4K" src="https://img.shields.io/badge/video-720p%20to%204K-111111">
  <a href="LICENSE"><img alt="Code under the MIT License" src="https://img.shields.io/badge/code%20license-MIT-33c7b8"></a>
  <a href="assets/NOTICE.txt"><img alt="Voice model for non-commercial use" src="https://img.shields.io/badge/voice%20model-non--commercial-111111"></a>
</p>

Voice and rendering run on this Mac. Only the script request goes out, to the AI model you choose.

![A finished lesson video in the app](docs/video.jpg)

The script stays editable before you render:

![The script editor](docs/script.jpg)

## Install

1. Download the DMG from [Releases](https://github.com/princenrvl/nrvl-lesson-video-maker/releases/latest) (1.9 GB) and open it. Opening takes about a minute.
2. Drag the app into Applications, then open it.

It needs a Mac with Apple silicon and macOS 15 or later. Python, ManimGL, LaTeX, FFmpeg and the voice model are inside.

The app is not signed with an Apple Developer ID. macOS blocks it the first time: go to System Settings, Privacy & Security, and click Open Anyway.

## Update

When a new version is out, an **Update** button appears at the top of the window. It shows what is new. Click **Update** and the app downloads the new version, checks it, and opens again by itself. Most updates are a few MB, not the full 1.9 GB.

![The update box with the changes](docs/update.jpg)

The app looks for a new version on GitHub when it opens and every 6 hours.

## Use

1. Type a topic. Choose the length, shape, resolution, voice and AI model.
2. Click **Write script**. This makes one AI call. Edit the script if you like.
3. Click **Render video**. The video is saved in `Movies/Lesson Video Maker`.

**Stop** ends the current job. With a local or online model, it takes effect once the model answers. Closing the window stops everything at once.

## AI models

| Choice | Needs |
| --- | --- |
| Claude | The `claude` command, signed in. Settings such as a gateway in `~/.claude/settings.json` are skipped. |
| Codex | The ChatGPT app or the `codex` command, signed in |
| Local | Ollama or LM Studio, running with a model |
| Free online | A free key from OpenRouter, Groq, Google Gemini, Mistral or Cerebras. The app keeps keys only until you quit. |

OpenRouter shows only its free models. The other services limit your whole account, so they stay free only while it has no billing set up. Free services may store or train on what you send.

The bar at the bottom shows the tokens each model reports. "At API prices" is Claude's own estimate, not a bill.

## Voices

The Mate, The Storyteller and The Neighbor are included. **My voice** uses 8 to 15 seconds of your speech, recorded in the app or from a file.

Voices come from the OmniVoice model, run directly by `voice.py`.

**Licence:** the model's weights are CC-BY-NC, so narration is for non-commercial use only.

## Good to know

- Check the maths before you share a video. AI models make mistakes.
- Rendering an unchanged script with the same voice makes no AI calls and no new audio.
- If rendering fails, the AI gets at most two tries to fix the script. Voice problems never trigger a retry.
- Scripts are checked before they run: no imports, files, network, `eval`/`exec` or hidden attributes. This lowers the risk but is not a full sandbox, so read any script you did not generate yourself.
- Your voice sample and the narration cache are in `~/Library/Application Support/Lesson Video Maker`. Delete either while the app is closed.
- If something goes wrong, look in `~/Library/Logs/Lesson Video Maker.log`.

## Build

Needs uv, TeX Live and Xcode's command line tools on this Mac.

```bash
./build.sh
```

The build also makes a small `-update-` zip. Add both files to the GitHub release, with the changes under a `## What's new` heading: the app shows that part to users.

`VERSION` started at 0.1.0. Each build adds 0.0.1 if a DMG with the current version already exists. The slow parts are kept in `build/`.

## Test

```bash
build/python/bin/python3.12 test_app.py
```

## Licence

The code in this repository is under the [MIT licence](LICENSE). The app it builds also includes work under other licences, listed in [NOTICE.txt](assets/NOTICE.txt). The OmniVoice model weights are for non-commercial use only.
