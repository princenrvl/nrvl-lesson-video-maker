"""Copies the parts of the installed TeX Live that ManimGL needs into the folder given."""
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ARCH = "universal-darwin"
# Found by name, because the template loads them only when a script uses them.
EXTRA = ["latex-bin", "dvisvgm", "amsmath", "amsfonts", "cm", "cm-super", "ec", "mathtools", "cancel"]


def ask(*command, **options):
    return subprocess.run(command, capture_output=True, text=True, check=True, **options).stdout


def main(target):
    root = Path(ask("kpsewhich", "-var-value", "TEXMFROOT").strip())
    files, needs, owner = {}, {}, {}
    for block in (root / "tlpkg/texlive.tlpdb").read_text().split("\n\n"):
        name = re.search(r"^name (.+)$", block, re.M)
        if not name:
            continue
        name = name[1]
        needs[name] = [d.replace("ARCH", ARCH) for d in re.findall(r"^depend (.+)$", block, re.M)]
        # Skip documentation and sources, which have their own sections.
        files[name] = [line for part in re.findall(r"^(?:run|bin)files.*\n((?: .+\n?)*)", block, re.M)
                       for line in re.findall(r"^ (\S+)", part, re.M)]
        owner.update({file: name for file in files[name]})

    # Let LaTeX itself say which files ManimGL's template opens.
    template = yaml.safe_load(Path(sys.argv[2]).read_text())["default"]["preamble"]
    with tempfile.TemporaryDirectory() as folder:
        Path(folder, "t.tex").write_text(
            "\\documentclass[preview]{standalone}\n" + template + "\n\\begin{document}"
            r"$\mathscr{A}\mathds{1}\frac{x^2}{\sqrt 2}\mathbb{R}\sum\int$ text \textbf{b} \emph{i}"
            r"{\calligra c}\ding{51}\textipa{@}\sun\end{document}")
        ask("latex", "-recorder", "-interaction=batchmode", "t.tex", cwd=folder)
        opened = re.findall(rf"^INPUT {re.escape(str(root))}/(.+)$", Path(folder, "t.fls").read_text(), re.M)
    wanted, todo = set(), EXTRA + [owner[f] for f in opened if f in owner]
    while todo:
        name = todo.pop()
        if name in wanted or name not in files or name.startswith(("collection-", "scheme-")):
            continue
        wanted.add(name)
        todo += needs[name]

    for name in wanted:
        for file in files[name]:
            source, copy = root / file, Path(target, file)
            if source.exists():
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, copy, follow_symlinks=False)
    # Generated files: the LaTeX format, the font maps and the settings.
    for file in ("texmf.cnf", "texmf-var/web2c/pdftex/latex.fmt",
                 "texmf-var/fonts/map/pdftex/updmap/pdftex.map",
                 "texmf-var/fonts/map/dvips/updmap/ps2pk.map",
                 "texmf-var/fonts/map/dvips/updmap/psfonts.map"):
        copy = Path(target, file)
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2((root / file).resolve(), copy)
    for tree in ("texmf-dist", "texmf-var"):
        ask("mktexlsr", str(Path(target, tree)))
    print(len(wanted), "packages")


main(sys.argv[1])
