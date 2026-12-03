"""Build a Jupyter notebook from a percent-format source.

Usage: python build_nb.py <source.py> <refs.json> <out.ipynb> [--script out.py]
- '# %% [markdown]' starts a markdown cell (lines must start with '# '), '# %%' a code cell.
- [@key] / [@key1; @key2] become numbered links [n](#ref-n) in order of first citation.
- '{{REFERENCES}}' in a markdown cell becomes the numbered reference list (cited keys only).
"""

import json
import re
import sys
from pathlib import Path

src, refs_file, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
script = Path(sys.argv[sys.argv.index("--script") + 1]) if "--script" in sys.argv else None
refs = json.loads(refs_file.read_text())

cells, cur, kind = [], [], None
for line in src.read_text().splitlines():
    if line.startswith("# %%"):
        if kind:
            cells.append((kind, cur))
        kind, cur = ("markdown" if "[markdown]" in line else "code"), []
        continue
    cur.append(line)
cells.append((kind, cur))

order: list[str] = []


def cite(m):
    keys = [k.strip().lstrip("@") for k in m.group(1).split(";")]
    out = []
    for k in keys:
        if k not in refs:
            raise SystemExit(f"unknown reference key: {k}")
        if k not in order:
            order.append(k)
        n = order.index(k) + 1
        out.append(f"[{n}](#ref-{n})")
    return "[" + ", ".join(out) + "]"


nb_cells = []
for kind, lines in cells:
    while lines and not lines[-1].strip():
        lines.pop()
    while lines and not lines[0].strip():
        lines.pop(0)
    if kind == "markdown":
        text = "\n".join(re.sub(r"^# ?", "", ln) if ln.startswith("#") else ln for ln in lines)
        text = re.sub(r"\[(@[^\]]+)\]", cite, text)
        nb_cells.append({"cell_type": "markdown", "metadata": {}, "source": text})
    else:
        nb_cells.append({"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
                         "source": "\n".join(lines)})

ref_lines = [f'{i}. <a id="ref-{i}"></a>{refs[k]}' for i, k in enumerate(order, 1)]
for c in nb_cells:
    if c["cell_type"] == "markdown" and "{{REFERENCES}}" in c["source"]:
        c["source"] = c["source"].replace("{{REFERENCES}}", "\n".join(ref_lines))
unused = sorted(set(refs) - set(order))
if unused:
    print("note: references never cited:", unused)

for c in nb_cells:  # Jupyter stores sources as lists of lines
    lines = c["source"].split("\n")
    c["source"] = [ln + "\n" for ln in lines[:-1]] + [lines[-1]]

nb = {"cells": nb_cells, "metadata": {
    "kernelspec": {"display_name": "Python 3 (ipykernel)", "language": "python", "name": "python3"},
    "language_info": {"name": "python", "version": "3.12"}}, "nbformat": 4, "nbformat_minor": 5}
for i, c in enumerate(nb["cells"]):
    c["id"] = f"cell-{i:03d}"
out.write_text(json.dumps(nb, ensure_ascii=False, indent=1) + "\n")
print(f"{out}: {len(nb_cells)} cells, {len(order)} references")
if script:
    script.write_text("\n\n".join("".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code") + "\n")
