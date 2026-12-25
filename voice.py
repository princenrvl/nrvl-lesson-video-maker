"""Narration engine: reads one JSON request per line, answers with one JSON line each.

scene_template.py starts this as its own process, and only when a line is not in the audio cache.
It stops by itself when the render ends and its input closes.
"""
import json
import os
import sys
from pathlib import Path

# Libraries print progress to stdout, so keep the real stdout for answers only.
answers = os.fdopen(os.dup(1), "w")
os.dup2(2, 1)

MODEL = Path(__file__).parent.parent / "model"
os.environ["HF_HUB_OFFLINE"] = "1"  # everything is in the app, so stay off the network


def main():
    import soundfile
    import torch
    from omnivoice import OmniVoice

    device = "mps" if torch.backends.mps.is_available() else "cpu"
    model = OmniVoice.from_pretrained(
        MODEL, device_map=device, dtype=torch.float16 if device == "mps" else torch.float32)
    prompts = {}
    for line in sys.stdin:
        job = json.loads(line)
        try:
            voice = (job["sample"], job["ref_text"])
            if voice not in prompts:
                prompts[voice] = model.create_voice_clone_prompt(
                    ref_audio=job["sample"], ref_text=job["ref_text"])
            torch.manual_seed(42)
            audio = model.generate(text=job["text"], voice_clone_prompt=prompts[voice],
                                   language="English", duration=job["duration"])[0]
            soundfile.write(job["out"], audio.squeeze(), model.sampling_rate, format="WAV")
            answer = {}
        except Exception as error:
            answer = {"error": f"{type(error).__name__}: {error}"}
        print(json.dumps(answer), file=answers, flush=True)


if __name__ == "__main__":
    main()
