"""Saves the voice model in half precision, which is how the app runs it, into the folder given."""
import shutil
import sys
from pathlib import Path

from huggingface_hub import snapshot_download
from safetensors.torch import load_file, save_file

source, target = Path(snapshot_download("k2-fsa/OmniVoice", revision="c5fdb5ccb189668d56333f77ba2629f4cd7535f4")), Path(sys.argv[1])
shutil.copytree(source, target, ignore=lambda folder, names: (
    {"model.safetensors"} if Path(folder) == source else set()))
weights = load_file(source / "model.safetensors")
save_file({name: w.half() if w.is_floating_point() else w for name, w in weights.items()},
          target / "model.safetensors", metadata={"format": "pt"})
