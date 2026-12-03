#!/usr/bin/env bash
# Rebuild both notebooks from these sources (run from anywhere):
#   lowhdl_en.py     English notebook, percent format ('# %% [markdown]' / '# %%' cells)
#   lowhdl_ko_md.py  Korean markdown cells, same order as the English ones
#   merge_ko.py      English code cells + Korean markdown (+ translated comments) -> Korean source
#   refs.json        reference list; [@key] in markdown becomes a numbered link
set -euo pipefail
cd "$(dirname "$0")"
tmp=$(mktemp --suffix=.py)
trap 'rm -f "$tmp"' EXIT
python3 merge_ko.py lowhdl_en.py lowhdl_ko_md.py "$tmp"
python3 build_nb.py lowhdl_en.py refs.json ../lowHDL-manual-tutorial.en.ipynb
python3 build_nb.py "$tmp" refs.json ../lowHDL-manual-tutorial.ko.ipynb
