"""Render a recorded SAM agent session (demo/record.py) to an MP4 with captions.

  python demo/render.py SCENARIO.json REC_PREFIX OUT.mp4 [--max 120] [--snap 10,20,...]
  python demo/render.py ... --short [--lang en]     # 20–40 s cut (uses the scenario's "outro_short")

- Terminal output is replayed through pyte and drawn with Noto Sans Mono CJK (Korean is two cells wide).
- Time: stretches where the screen content changes (typing, streamed answers) play at real speed;
  waits with no change (tool runs) are compressed on a log scale with a "▶▶ ×N" badge, and the top-right
  clock always shows the real elapsed time. Right after each answer the screen is held so it can be read.
  Everything is fitted into --max seconds including the title and closing cards.
- Captions: the scenario step label (top bar) and the running tool (from the pi session log).
- Insets: images produced by the run (e.g. output/plots/HDL/manhattan.png) shown after a step.
- --short: everything is sped up (typing, streamed answers, tool runs) to fit --min..--max (default 20–38 s);
  each answer still gets a short hold, and the cards are brief. --lang en switches the overlay text to English
  (default: the scenario's "lang", else Korean).
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import os
import re
import subprocess
import sys
from datetime import datetime

import pyte
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H, FPS = 1920, 1080, 25
FONT_DIR = os.path.join(sys.prefix, "fonts")
MONO = os.path.join(FONT_DIR, "NotoSansMonoCJKkr-VF.ttf")
SANS = os.path.join(FONT_DIR, "NotoSansCJKkr-VF.ttf")
FALLBACK = os.path.join(FONT_DIR, "DejaVuSans.ttf")

# palette (dark)
BG_TOP, BG_BOTTOM = (13, 17, 23), (22, 28, 40)
TERM_BG = (26, 28, 36)
TERM_FG = (214, 218, 226)
CHROME = (38, 42, 54)
ACCENT = (88, 166, 255)
MUTED = (139, 148, 158)
WHITE = (240, 243, 246)
AMBER = (245, 166, 35)
GREEN = (63, 185, 80)
ANSI = {
    "black": (40, 44, 52),
    "red": (224, 108, 117),
    "green": (152, 195, 121),
    "brown": (229, 192, 123),
    "yellow": (229, 192, 123),
    "blue": (97, 175, 239),
    "magenta": (198, 120, 221),
    "cyan": (86, 182, 194),
    "white": (171, 178, 191),
    "brightblack": (110, 118, 129),
    "brightred": (240, 135, 140),
    "brightgreen": (170, 215, 140),
    "brightbrown": (240, 205, 140),
    "brightyellow": (240, 205, 140),
    "brightblue": (130, 195, 245),
    "brightmagenta": (215, 145, 235),
    "brightcyan": (110, 200, 210),
    "brightwhite": (235, 238, 242),
}

TOOL_KO = {
    "sam_status": "입력·리소스·완료 단계 확인",
    "sam_doctor": "필요한 도구·리소스 점검",
    "sam_setup": "분석 환경 설치",
    "sam_gwas": "GWAS: 표본 QC → PCA → regenie step 1·2",
    "sam_plots": "Manhattan·QQ plot",
    "sam_peaks": "독립 유의 locus 찾기",
    "sam_ldsc": "LDSC 유전율 추정",
    "sam_regional": "regional plot",
    "sam_finemap": "SuSiE fine-mapping",
    "sam_consult": "자문 모델에 질의 (Ensembl 유전자 목록 첨부)",
    "sam_pheweb": "KNIH PheWeb 검색·다운로드",
    "sam_prs": "PRS 계산",
    "sam_report": "보고서 작성",
    "bash": "셸 명령",
    "read": "파일 읽기",
    "write": "파일 쓰기",
    "edit": "파일 수정",
    "grep": "검색",
    "find": "파일 찾기",
    "ls": "목록 보기",
}

TOOL_EN = {
    "sam_status": "check inputs, resources and finished steps",
    "sam_doctor": "check the required tools and resources",
    "sam_setup": "install the analysis environment",
    "sam_gwas": "GWAS: sample QC → PCA → regenie steps 1 and 2",
    "sam_plots": "Manhattan and QQ plots",
    "sam_peaks": "find independent significant loci",
    "sam_ldsc": "LDSC heritability",
    "sam_regional": "regional plot",
    "sam_finemap": "SuSiE fine-mapping",
    "sam_consult": "ask the consultant model (with the Ensembl gene list)",
    "sam_pheweb": "KNIH PheWeb search and download",
    "sam_prs": "compute a PRS",
    "sam_report": "write the report",
    "bash": "shell command",
    "read": "read a file",
    "write": "write a file",
    "edit": "edit a file",
    "grep": "search",
    "find": "find files",
    "ls": "list files",
}

UI = {
    "ko": {
        "tools": TOOL_KO,
        "clock": "실제 경과 {}",
        "ff": "▶▶  빨리 감기 ×{:.0f}",
        "running": "도구 실행 중  {} · {}",
        "stage": "단계: {}",
        "queries": "이 영상에서 던지는 질의",
        "summary": "정리",
        "next": "다음 영상 → ",
        "inset": "생성된 결과",
        "badge": "사용자 승인 요청 — 부분 점수로 진행할지 묻는 창 (Yes 선택)",
        "chr_done": "PRS-CS: {}번 염색체 완료",
        "series": "SAM 에이전트 데모",
        "model": "Gemma 4 31B · 로컬 Ollama",
    },
    "en": {
        "tools": TOOL_EN,
        "clock": "Real time {}",
        "ff": "▶▶  Fast-forward ×{:.0f}",
        "running": "Running tool  {} · {}",
        "stage": "Stage: {}",
        "queries": "Queries in this video",
        "summary": "Summary",
        "next": "Next → ",
        "inset": "Generated output",
        "badge": "User approval — continue with a partial score? (Yes)",
        "chr_done": "PRS-CS: chromosome {} done",
        "series": "SAM agent demo",
        "model": "Gemma 4 31B · local Ollama",
    },
}


def font(path: str, size: int, weight: int | None = None) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(path, size)
    if weight is not None:
        try:
            f.set_variation_by_axes([weight])
        except Exception:
            pass
    return f


def hexcolor(c: str):
    if c == "default":
        return None
    if c in ANSI:
        return ANSI[c]
    if re.fullmatch(r"[0-9a-fA-F]{6}", c):
        return tuple(int(c[i : i + 2], 16) for i in (0, 2, 4))
    return None


def fmt_clock(sec: float) -> str:
    sec = max(0, int(sec))
    return f"{sec // 60}:{sec % 60:02d}"


# ───────────────────────── terminal drawing ─────────────────────────
class TermPainter:
    def __init__(self, cols: int, rows: int, size: int = 20, line_h: int = 25):
        self.cols, self.rows = cols, rows
        self.size = size
        self.cw = size // 2
        self.lh = line_h
        self.reg = font(MONO, size, 400)
        self.bold = font(MONO, size, 700)
        self.fb = font(FALLBACK, size - 3)
        tt = TTFont(MONO)
        self.cmap = tt.getBestCmap()
        self.hmtx = tt["hmtx"]
        self.base = round((line_h - size * 1.2) / 2 + size * 1.0)  # baseline inside the line
        self.cache: dict = {}
        self.glyph_cache: dict = {}

    def fits(self, ch: str, cells: int) -> bool:
        """True if the mono font draws ch with exactly the terminal's cell width."""
        g = self.cmap.get(ord(ch))
        return g is not None and self.hmtx[g][0] == 500 * cells

    def box(self, d: ImageDraw.ImageDraw, ch: str, x0: int, fg) -> bool:
        """Draw box-drawing characters as lines so borders stay continuous."""
        o = ord(ch)
        if not 0x2500 <= o <= 0x257F:
            return False
        heavy = ch in "━┃┏┓┗┛┣┫┳┻╋"
        lw = 2 if heavy else 1
        cx, cy = x0 + self.cw // 2, self.lh // 2
        L, R, U, D = (x0, cy, cx, cy), (cx, cy, x0 + self.cw, cy), (cx, 0, cx, cy), (cx, cy, cx, self.lh)
        parts = {
            "─━╌╍┄┅┈┉": (L, R),
            "│┃╎╏┆┇┊┋": (U, D),
            "┌╭┏": (R, D),
            "┐╮┓": (L, D),
            "└╰┗": (R, U),
            "┘╯┛": (L, U),
            "├┣": (U, D, R),
            "┤┫": (U, D, L),
            "┬┳": (L, R, D),
            "┴┻": (L, R, U),
            "┼╋": (L, R, U, D),
        }
        for chars, segs in parts.items():
            if ch in chars:
                for seg in segs:
                    d.line(seg, fill=fg, width=lw)
                return True
        return False

    def squeezed(self, ch: str, cells: int, fg, bold: bool) -> Image.Image:
        """A glyph whose font width differs from the cell width, scaled into the cells."""
        key = (ch, cells, fg, bold)
        im = self.glyph_cache.get(key)
        if im is None:
            f = (self.bold if bold else self.reg) if ord(ch) in self.cmap else self.fb
            w = max(1, int(math.ceil(f.getlength(ch))))
            tmp = Image.new("RGBA", (w, self.lh), (0, 0, 0, 0))
            ImageDraw.Draw(tmp).text((0, self.base), ch, font=f, fill=fg, anchor="ls")
            target = self.cw * cells
            if w > target:
                tmp = tmp.resize((target, self.lh), Image.LANCZOS)
            im = Image.new("RGBA", (target, self.lh), (0, 0, 0, 0))
            im.paste(tmp, ((target - tmp.width) // 2, 0))
            self.glyph_cache[key] = im
        return im

    def line_image(self, line: dict, y: int, screen) -> Image.Image:
        cells = []
        for x in range(self.cols):
            c = line[x]
            cells.append((c.data, c.fg, c.bg, c.bold, c.reverse))
        cur = None
        if not screen.cursor.hidden and screen.cursor.y == y:
            cur = screen.cursor.x
        key = (tuple(cells), cur)
        img = self.cache.get(key)
        if img is not None:
            return img
        img = Image.new("RGB", (self.cols * self.cw, self.lh), TERM_BG)
        d = ImageDraw.Draw(img)
        for x, (data, fg, bg, bold, rev) in enumerate(cells):
            if data == "":
                continue  # second half of a wide character
            fgc = hexcolor(fg) or TERM_FG
            bgc = hexcolor(bg)
            if rev:
                fgc, bgc = (bgc or TERM_BG), fgc
            wide = x + 1 < self.cols and cells[x + 1][0] == ""
            w = self.cw * (2 if wide else 1)
            if bgc is not None and bgc != TERM_BG:
                d.rectangle([x * self.cw, 0, x * self.cw + w - 1, self.lh - 1], fill=bgc)
            if cur == x:
                d.rectangle([x * self.cw, 1, x * self.cw + self.cw - 1, self.lh - 2], fill=(200, 205, 215))
                fgc = TERM_BG
            if data.strip() == "":
                continue
            ch = data[0]
            if self.box(d, ch, x * self.cw, fgc):
                continue
            if len(data) == 1 and self.fits(ch, 2 if wide else 1):
                d.text((x * self.cw, self.base), data, font=self.bold if bold else self.reg, fill=fgc, anchor="ls")
            else:
                g = self.squeezed(ch, 2 if wide else 1, fgc, bold)
                img.paste(g, (x * self.cw, 0), g)
        if len(self.cache) > 4000:
            self.cache.clear()
        self.cache[key] = img
        return img

    def render(self, screen) -> Image.Image:
        img = Image.new("RGB", (self.cols * self.cw, self.rows * self.lh), TERM_BG)
        for y in range(self.rows):
            img.paste(self.line_image(screen.buffer[y], y, screen), (0, y * self.lh))
        return img


# ───────────────────────── timeline ─────────────────────────
SPINNER = re.compile(r"[⠀-⣿]")


def screen_signature(screen) -> str:
    text = "\n".join(screen.display)
    text = SPINNER.sub("", text)
    text = re.sub(r"\d+(\.\d+)?s\b", "", text)
    text = re.sub(r"\b\d+:\d\d\b", "", text)
    return text


def load_cast(prefix: str):
    lines = open(prefix + ".cast", encoding="utf-8").read().splitlines()
    header = json.loads(lines[0])
    events = [json.loads(x) for x in lines[1:]]
    return header, events


def content_changes(header, events) -> list[float]:
    scr = pyte.Screen(header["width"], header["height"])
    st = pyte.Stream(scr)
    prev = ""
    times = []
    for t, kind, data in events:
        if kind != "o":
            continue
        st.feed(data)
        sig = screen_signature(scr)
        if sig != prev:
            prev = sig
            times.append(t)
    return times


def tool_intervals(meta: dict) -> list[tuple[float, float, str]]:
    out = []
    t0 = meta["t0"]
    for path in meta.get("sessions", []):
        pending = {}
        for line in open(path, encoding="utf-8"):
            e = json.loads(line)
            m = e.get("message") or {}
            ts = e.get("timestamp")
            if not ts:
                continue
            t = datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp() - t0
            if m.get("role") == "assistant":
                for c in m.get("content") or []:
                    if c.get("type") == "toolCall":
                        pending[c.get("id")] = (t, c.get("name", "?"))
            elif m.get("role") == "toolResult":
                tid = m.get("toolCallId")
                if tid in pending:
                    s, name = pending.pop(tid)
                    out.append((s, t, name))
    return sorted(out)


STAGES = [  # (samkit log text, Korean caption, English caption)
    ("step gwas-prepare", "준비: 표본 QC → 변이 선택 → PCA", "prepare: sample QC → variant selection → PCA"),
    ("sample QC", "표본 QC (결측률)", "sample QC (missingness)"),
    ("step-1 variant set", "step 1용 변이 집합 (QC + LD pruning)", "variant set for step 1 (QC + LD pruning)"),
    ("PCA (", "PCA: 주성분 계산 (pruning, MHC 제외)", "PCA: principal components (pruned, MHC excluded)"),
    ("step-2 variant QC", "step 2용 변이 QC", "variant QC for step 2"),
    ("step gwas-step1", "regenie step 1: 전체 유전체 ridge 회귀", "regenie step 1: whole-genome ridge regression"),
    ("step gwas-step2", "regenie step 2: 변이별 연관 검정", "regenie step 2: per-variant association tests"),
    ("step plots", "Manhattan·QQ plot 그리기", "drawing Manhattan and QQ plots"),
    ("step peaks", "독립 유의 locus 묶기", "grouping independent significant loci"),
    ("step ldsc", "LDSC: munge → h² 회귀", "LDSC: munge → h² regression"),
    ("step regional", "regional plot (LD는 GWAS 표본에서 계산)", "regional plot (LD from the GWAS sample)"),
    ("step finemap", "SuSiE-RSS fine-mapping", "SuSiE-RSS fine-mapping"),
    ("step pheweb-download", "KNIH PheWeb에서 요약통계 내려받기", "downloading summary statistics from KNIH PheWeb"),
    (
        "step prs-prscs",
        "PRS-CS 준비: LD 참조 풀기 → 요약통계·대상 변이 맞추기",
        "PRS-CS setup: LD reference → match summary statistics and targets",
    ),
    (
        "running PRS-CS on",
        "PRS-CS: 염색체별 사후 효과크기 추정 (여러 염색체 동시)",
        "PRS-CS: posterior effects per chromosome",
    ),
    ("building the target rsID map", "대상 유전형의 rsID 매핑", "rsID map of the target genotypes"),
    ("step prs", "PRS 계산", "computing the PRS"),
    ("step report", "보고서 작성", "writing the report"),
]


def stage_events(run_dir: str, t0: float, t_end: float, lang: str = "ko") -> list[tuple[float, str]]:
    """Timestamped samkit messages ("[HH:MM:SS] msg") from output/logs, in recording time."""
    logs = os.path.join(run_dir, "output", "logs")
    out = []
    if not os.path.isdir(logs):
        return out
    day = datetime.fromtimestamp(t0).strftime("%Y-%m-%d")
    for name in os.listdir(logs):
        path = os.path.join(logs, name)
        if os.path.getmtime(path) < t0 - 60:
            continue
        for line in open(path, encoding="utf-8", errors="replace"):
            m = re.match(r"\[(\d\d:\d\d:\d\d)\] (.+)", line)
            if not m or m.group(2).startswith("$"):
                continue
            t = datetime.strptime(f"{day} {m.group(1)}", "%Y-%m-%d %H:%M:%S").timestamp() - t0
            if not -1 <= t <= t_end + 1:
                continue
            msg = m.group(2)
            if msg.startswith("done in"):
                continue
            label = next((ko if lang == "ko" else en for key, ko, en in STAGES if key in msg), None)
            if (done := re.match(r"chr(\d+) done$", msg)) and "prs-prscs" in name:
                label = UI[lang]["chr_done"].format(done.group(1))
            if label:
                out.append((t, label))
    return sorted(out)


class Warp:
    """Piecewise-linear map between output time and real (recording) time."""

    def __init__(self, real0: float = 0.0):
        self.out = [0.0]
        self.real = [real0]
        self.speed = []  # per segment

    def add(self, real_end: float, out_dur: float):
        real_start = self.real[-1]
        self.speed.append((real_end - real_start) / out_dur if out_dur > 0 else 1.0)
        self.real.append(real_end)
        self.out.append(self.out[-1] + out_dur)

    @property
    def total(self) -> float:
        return self.out[-1]

    def real_at(self, tau: float) -> tuple[float, float]:
        i = max(0, min(bisect.bisect_right(self.out, tau) - 1, len(self.speed) - 1))
        a, b = self.out[i], self.out[i + 1]
        frac = 0.0 if b <= a else (tau - a) / (b - a)
        return self.real[i] + frac * (self.real[i + 1] - self.real[i]), self.speed[i]

    def out_at(self, real: float) -> float:
        i = max(0, min(bisect.bisect_right(self.real, real) - 1, len(self.speed) - 1))
        a, b = self.real[i], self.real[i + 1]
        frac = 0.0 if b <= a else (real - a) / (b - a)
        return self.out[i] + frac * (self.out[i + 1] - self.out[i])


def build_warp(
    changes,
    start: float,
    end: float,
    holds: dict[float, float],
    tools,
    budget: float,
    live_gap: float = 0.9,
    tool_factor: float = 1.0,
    keeps=(),
    typing=(),
    short: bool = False,
    min_budget: float = 0.0,
) -> Warp:
    """Map real time [start, end] into at most `budget` seconds.

    Gap kinds between consecutive key times:
      tool  a tool is running (whole run is one gap; its progress output plays fast-forward)
      hold  from the last change of an answer to the agent going idle: kept (up to the hold) for reading
      live  short gaps between screen changes (typing, streamed text): real speed
      idle  longer gaps with no change (model thinking, pauses): log-compressed
    With short=True, typing and approval dialogs get their own kinds ("type", "keep") and every kind is
    sped up (see plan_short) so that the result lands in [min_budget, budget].
    """
    runs = []
    for s0, e0, _ in tools:
        s0, e0 = max(s0, start), min(e0, end)
        if e0 - s0 > 2.5:
            if runs and s0 <= runs[-1][1]:
                runs[-1][1] = max(runs[-1][1], e0)
            else:
                runs.append([s0, e0])
    # moments that must play at real speed (approval dialogs) split the tool runs
    for ka, kb in keeps:
        split = []
        for a, b in runs:
            if kb <= a or ka >= b:
                split.append([a, b])
                continue
            if ka - a > 1.0:
                split.append([a, ka])
            if b - kb > 1.0:
                split.append([kb, b])
        runs = split
    in_keep = lambda a, b: any(ka - 1e-9 <= a and b <= kb + 1e-9 for ka, kb in keeps)  # noqa: E731
    inside = lambda t: any(a < t < b for a, b in runs)  # noqa: E731
    pts = sorted(
        set(
            [start, end]
            + [t for t in changes if start < t < end and not inside(t)]
            + [x for r in runs for x in r]
            + [x for k in keeps for x in k if start < x < end]
        )
    )
    gaps = []
    for a, b in zip(pts, pts[1:]):
        g = b - a
        if any(abs(a - r[0]) < 1e-9 and abs(b - r[1]) < 1e-9 for r in runs):
            gaps.append((b, g, "tool"))
        elif in_keep(a, b):
            gaps.append((b, g, "keep" if short else "live"))
        elif short and any(ta - 1e-9 <= a and b <= tb + 1e-9 for ta, tb in typing):
            gaps.append((b, g, "type"))
        elif a in holds:
            gaps.append((b, g, "hold"))
        elif g <= live_gap:
            gaps.append((b, g, "live"))
        else:
            gaps.append((b, g, "idle"))

    def plan(k, c_tool, s_live, hold_max):
        durs = []
        for b, g, kind in gaps:
            if kind == "tool":
                d = min(g, c_tool * (2 + math.log(1 + g / 5)))
            elif kind == "hold":
                d = min(g, holds.get(b - g, 5.0), hold_max)
            elif kind == "live":
                d = g * s_live
            else:
                d = min(g, live_gap * s_live + k * math.log(g / live_gap))
            durs.append(d)
        return durs

    if short:
        durs = plan_short(gaps, holds, budget, min_budget, live_gap, tool_factor)
        w = Warp(start)
        for (b, _g, _kind), d in zip(gaps, durs):
            w.add(b, max(d, 1e-3))
        return w

    k, c_tool, s_live, hold_max = 0.9, 1.6 * tool_factor, 1.0, 99.0
    durs = plan(k, c_tool, s_live, hold_max)
    while sum(durs) > budget and k > 0.15:
        k *= 0.85
        c_tool *= 0.9
        durs = plan(k, c_tool, s_live, hold_max)
    while sum(durs) > budget and s_live > 0.6:
        s_live *= 0.95
        durs = plan(k, c_tool, s_live, hold_max)
    while sum(durs) > budget and hold_max > 3.0:
        hold_max = min(hold_max, max(holds.values(), default=5.0)) - 0.5
        durs = plan(k, c_tool, s_live, hold_max)
    if sum(durs) > budget:  # still too long: shorten everything uniformly
        f = budget / sum(durs)
        durs = [d * f for d in durs]
    w = Warp(start)
    for (b, _g, _kind), d in zip(gaps, durs):
        w.add(b, max(d, 1e-3))
    return w


def plan_short(gaps, holds, budget, min_budget, live_gap, tool_factor) -> list[float]:
    """Durations for the short cut: start from fixed speed-ups, then tighten (or relax) all of them together
    until the total lands in [min_budget, budget]. Parameters: (start, floor, ceiling)."""
    spec = {
        "c_tool": (1.0 * tool_factor, 0.3, 2.0 * tool_factor),  # tool run: c * (1 + 0.5 ln(1 + g/5)) seconds
        "s_type": (0.25, 0.08, 0.6),  # typing: x4
        "s_live": (0.4, 0.12, 1.0),  # streamed answer: x2.5
        "s_keep": (0.6, 0.4, 1.0),  # approval dialog
        "k": (0.35, 0.08, 0.9),  # idle: log compression
        "hold": (1.0, 0.65, 1.6),  # multiplier on the (already short) holds
    }
    p = {n: v[0] for n, v in spec.items()}

    def plan():
        durs = []
        for b, g, kind in gaps:
            if kind == "tool":
                d = min(g, p["c_tool"] * (1 + 0.5 * math.log(1 + g / 5)))
            elif kind == "hold":
                d = min(g, holds.get(b - g, 3.0) * p["hold"])
            elif kind == "type":
                d = g * p["s_type"]
            elif kind == "keep":
                d = g * p["s_keep"]
            elif kind == "live":
                d = g * p["s_live"]
            else:
                d = min(g * p["s_live"], live_gap * p["s_live"] + p["k"] * math.log(g / live_gap))
            durs.append(d)
        return durs

    def step(factor):
        moved = False
        for n, (_v0, lo, hi) in spec.items():
            new = min(hi, max(lo, p[n] * (factor if n != "hold" else factor**0.5)))
            moved |= abs(new - p[n]) > 1e-9
            p[n] = new
        return moved

    durs = plan()
    while sum(durs) > budget and step(0.9):
        durs = plan()
    while sum(durs) < min_budget and step(1.1):
        durs = plan()
    if sum(durs) > budget:
        f = budget / sum(durs)
        durs = [d * f for d in durs]
    return durs


# ───────────────────────── cards and overlays ─────────────────────────
class Canvas:
    def __init__(self, scenario: dict, painter: TermPainter, series: str, model_label: str, ui: dict, outro: list[str]):
        self.sc = scenario
        self.p = painter
        self.series = series
        self.model_label = model_label
        self.ui = ui
        self.outro = outro
        self.f_small = font(SANS, 22, 400)
        self.f_small_b = font(SANS, 22, 700)
        self.f_cap = font(SANS, 30, 700)
        self.f_pill = font(SANS, 22, 500)
        self.f_title = font(SANS, 64, 800)
        self.f_sub = font(SANS, 32, 400)
        self.f_body = font(SANS, 28, 400)
        self.f_body_b = font(SANS, 28, 700)
        self.f_mono = font(MONO, 24, 400)
        self.f_query = font(SANS, 27, 500)
        self.bg = self._background()
        tw, th = painter.cols * painter.cw, painter.rows * painter.lh
        self.pad, self.bar = 14, 34
        self.win_w, self.win_h = tw + 2 * self.pad, th + 2 * self.pad + self.bar
        self.top = 92
        self.win_x = (W - self.win_w) // 2
        self.win_y = self.top + (H - self.top - 10 - self.win_h) // 2
        self.frame_bg = self._window_frame()

    def _background(self) -> Image.Image:
        img = Image.new("RGB", (W, H))
        d = ImageDraw.Draw(img)
        for y in range(H):
            f = y / H
            d.line([(0, y), (W, y)], fill=tuple(int(BG_TOP[i] * (1 - f) + BG_BOTTOM[i] * f) for i in range(3)))
        return img

    def _window_frame(self) -> Image.Image:
        img = self.bg.copy()
        shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        sd.rounded_rectangle(
            [self.win_x + 6, self.win_y + 10, self.win_x + self.win_w + 6, self.win_y + self.win_h + 10],
            radius=14,
            fill=(0, 0, 0, 150),
        )
        shadow = shadow.filter(ImageFilter.GaussianBlur(12))
        img.paste(shadow, (0, 0), shadow)
        d = ImageDraw.Draw(img)
        d.rounded_rectangle(
            [self.win_x, self.win_y, self.win_x + self.win_w, self.win_y + self.win_h],
            radius=12,
            fill=TERM_BG,
            outline=(55, 60, 75),
        )
        d.rounded_rectangle(
            [self.win_x, self.win_y, self.win_x + self.win_w, self.win_y + self.bar], radius=12, fill=CHROME
        )
        d.rectangle(
            [self.win_x, self.win_y + self.bar - 12, self.win_x + self.win_w, self.win_y + self.bar], fill=CHROME
        )
        for i, c in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
            cx = self.win_x + 22 + i * 22
            d.ellipse([cx - 7, self.win_y + 10, cx + 7, self.win_y + 24], fill=c)
        title = self.sc.get("window_title", "~/sam-demo/hdl — bash / sam agent (pi)")
        d.text(
            (self.win_x + self.win_w / 2, self.win_y + self.bar / 2), title, font=self.f_small, fill=MUTED, anchor="mm"
        )
        return img

    def pill(self, d: ImageDraw.ImageDraw, x_right: int, y: int, text: str, fg, bg, f=None) -> int:
        f = f or self.f_pill
        w = int(f.getlength(text)) + 28
        d.rounded_rectangle([x_right - w, y, x_right, y + 38], radius=19, fill=bg)
        d.text((x_right - w / 2, y + 19), text, font=f, fill=fg, anchor="mm")
        return x_right - w

    def terminal_frame(
        self,
        term: Image.Image,
        step_label: str,
        real_t: float,
        speed: float,
        tool: tuple | None,
        progress: float,
        stage: str | None = None,
        badge: bool = False,
    ) -> Image.Image:
        img = self.frame_bg.copy()
        img.paste(term, (self.win_x + self.pad, self.win_y + self.bar + self.pad))
        d = ImageDraw.Draw(img)
        # top bar: series / title, current step
        d.text(
            (40, 14),
            f"{self.series} {self.sc['index']}/{self.sc['count']} · {self.sc['title']}",
            font=self.f_small,
            fill=MUTED,
        )
        d.text((40, 42), step_label, font=self.f_cap, fill=WHITE)
        x = W - 40
        x = self.pill(d, x, 18, self.model_label, WHITE, (45, 55, 72)) - 12
        self.pill(d, x, 18, self.ui["clock"].format(fmt_clock(real_t)), WHITE, (45, 55, 72), self.f_small_b)
        # badges inside the window title bar (right side); while a tool runs the title shows its stage
        if tool:
            d.rectangle(
                [self.win_x + 84, self.win_y + 2, self.win_x + self.win_w - 6, self.win_y + self.bar - 2], fill=CHROME
            )
        bx = self.win_x + self.win_w - 16
        by = self.win_y - 2
        if speed >= 1.25:
            bx = (
                self.pill(
                    d,
                    bx,
                    by,
                    self.ui["ff"].format(speed) if speed >= 3 else f"▶▶  ×{speed:.1f}",
                    (20, 20, 20),
                    AMBER,
                    self.f_small_b,
                )
                - 10
            )
        if tool:
            name, desc, el = tool
            bx = self.pill(d, bx, by, self.ui["running"].format(name, fmt_clock(el)), WHITE, (31, 111, 235))
            text = (stage if badge else self.ui["stage"].format(stage)) if stage else desc
            while self.f_small_b.getlength(text) > bx - self.win_x - 110 and len(text) > 4:
                text = text[:-2] + "…"
            d.text((self.win_x + 92, self.win_y + self.bar / 2), text, font=self.f_small_b, fill=AMBER, anchor="lm")
        # progress bar
        d.rectangle([0, H - 5, int(W * progress), H], fill=ACCENT)
        return img

    def wrap(self, text: str, f, width: int) -> list[str]:
        out, cur = [], ""
        for word in re.split(r"(\s+)", text):
            if f.getlength(cur + word) <= width:
                cur += word
            else:
                if cur.strip():
                    out.append(cur.rstrip())
                cur = word.lstrip()
                while f.getlength(cur) > width:  # very long token (Korean without spaces)
                    cut = len(cur)
                    while cut > 1 and f.getlength(cur[:cut]) > width:
                        cut -= 1
                    out.append(cur[:cut])
                    cur = cur[cut:]
        if cur.strip():
            out.append(cur.rstrip())
        return out

    def title_card(self) -> Image.Image:
        img = self.bg.copy()
        d = ImageDraw.Draw(img)
        x0 = 160
        d.text((x0, 150), f"{self.series}  {self.sc['index']} / {self.sc['count']}", font=self.f_sub, fill=ACCENT)
        d.text((x0, 200), self.sc["title"].split(". ", 1)[-1], font=self.f_title, fill=WHITE)
        y = 300
        for line in self.wrap(self.sc.get("subtitle", ""), self.f_sub, W - 2 * x0):
            d.text((x0, y), line, font=self.f_sub, fill=(200, 208, 218))
            y += 46
        y += 30
        d.text((x0, y), self.ui["queries"], font=self.f_body_b, fill=MUTED)
        y += 50
        for st in self.sc["steps"]:
            if st["type"] not in ("prompt", "command", "shell") or st.get("hide_on_card"):
                continue
            shell = st["type"] == "shell"
            f = self.f_mono if shell else self.f_query
            d.text((x0 + 20, y), "$" if shell else "›", font=f, fill=MUTED)
            for line in self.wrap(st["text"], f, W - 2 * x0 - 80):
                d.text((x0 + 50, y), line, font=f, fill=(170, 215, 140) if shell else (150, 200, 255))
                y += 40
            y += 6
            y += 8
        d.line([(x0, H - 150), (W - x0, H - 150)], fill=(50, 58, 72), width=2)
        for i, line in enumerate(self.sc.get("setup_lines", [])):
            d.text((x0, H - 128 + i * 36), line, font=self.f_small, fill=MUTED)
        return img

    def title_card_short(self) -> Image.Image:
        img = self.bg.copy()
        d = ImageDraw.Draw(img)
        x0 = 160
        lines = self.wrap(self.sc.get("subtitle", ""), self.f_sub, W - 2 * x0)
        y = (H - (130 + 46 * len(lines))) // 2 - 40
        d.text((x0, y), f"{self.series}  {self.sc['index']} / {self.sc['count']}", font=self.f_sub, fill=ACCENT)
        d.text((x0, y + 50), self.sc["title"].split(". ", 1)[-1], font=self.f_title, fill=WHITE)
        y += 160
        for line in lines:
            d.text((x0, y), line, font=self.f_sub, fill=(200, 208, 218))
            y += 46
        return img

    def outro_card(self) -> Image.Image:
        img = self.bg.copy()
        d = ImageDraw.Draw(img)
        x0 = 160
        d.text(
            (x0, 150),
            f"{self.series}  {self.sc['index']} / {self.sc['count']} · {self.ui['summary']}",
            font=self.f_sub,
            fill=ACCENT,
        )
        d.text((x0, 200), self.sc["title"].split(". ", 1)[-1], font=self.f_title, fill=WHITE)
        y = 330
        for b in self.outro:
            lines = self.wrap(b, self.f_body, W - 2 * x0 - 50)
            d.ellipse([x0 + 4, y + 14, x0 + 16, y + 26], fill=ACCENT)
            for line in lines:
                d.text((x0 + 40, y), line, font=self.f_body, fill=(220, 226, 234))
                y += 42
            y += 18
        if self.sc.get("next"):
            d.text((x0, H - 140), self.ui["next"] + self.sc["next"], font=self.f_body_b, fill=MUTED)
        return img

    def inset(self, base: Image.Image, inset: dict, run_dir: str, alpha: float) -> Image.Image:
        key = id(inset)
        if not hasattr(self, "_inset_cache"):
            self._inset_cache = {}
        if key not in self._inset_cache:
            layer = Image.new("RGBA", (W, H), (8, 10, 14, 242))
            d = ImageDraw.Draw(layer)
            d.text((W / 2, 70), inset.get("caption", self.ui["inset"]), font=self.f_cap, fill=WHITE, anchor="mm")
            imgs = [Image.open(os.path.join(run_dir, p)).convert("RGB") for p in inset["images"]]
            max_w, max_h = W - 160, H - 230
            gap = 30
            # same height, fit total width
            hgt = max_h
            widths = [im.width * hgt / im.height for im in imgs]
            total = sum(widths) + gap * (len(imgs) - 1)
            if total > max_w:
                hgt = hgt * max_w / total
                widths = [w * max_w / total for w in widths]
                total = max_w
            x = (W - total) / 2
            y = 125 + (max_h - hgt) / 2
            for im, w, p in zip(imgs, widths, inset["images"]):
                im2 = im.resize((int(w), int(hgt)), Image.LANCZOS)
                d.rounded_rectangle([x - 8, y - 8, x + w + 8, y + hgt + 8], radius=8, fill=(255, 255, 255, 255))
                layer.paste(im2, (int(x), int(y)))
                d.text((x + w / 2, y + hgt + 30), p, font=self.f_small, fill=MUTED, anchor="mm")
                x += w + gap
            self._inset_cache[key] = layer
        layer = self._inset_cache[key]
        if alpha < 1:
            layer = layer.copy()
            layer.putalpha(layer.getchannel("A").point(lambda v: int(v * alpha)))
        out = base.convert("RGBA")
        out.alpha_composite(layer)
        return out.convert("RGB")


def blend(a: Image.Image, b: Image.Image, f: float) -> Image.Image:
    return Image.blend(a, b, max(0.0, min(1.0, f)))


# ───────────────────────── main ─────────────────────────
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario")
    ap.add_argument("rec")
    ap.add_argument("out")
    ap.add_argument("--max", type=float, default=None, help="maximum video length in seconds (118, short 38)")
    ap.add_argument("--min", type=float, default=None, help="minimum video length (short only, default 20)")
    ap.add_argument("--short", action="store_true", help="20–40 s cut using the scenario's outro_short")
    ap.add_argument("--lang", choices=sorted(UI), default=None, help="overlay language (default: scenario 'lang')")
    ap.add_argument("--snap", default="", help="comma-separated output times to save as PNG (debug)")
    ap.add_argument("--series", default=None)
    ap.add_argument("--model-label", default=None)
    ap.add_argument("--dry", action="store_true", help="only print the timeline")
    a = ap.parse_args()

    sc = json.load(open(a.scenario, encoding="utf-8"))
    lang = a.lang or sc.get("lang", "ko")
    ui = UI[lang]
    short = a.short
    max_len = a.max if a.max is not None else (38.0 if short else 118.0)
    min_len = a.min if a.min is not None else (20.0 if short else 0.0)
    outro = sc.get("outro_short") if short else sc.get("outro")
    if short and not outro:
        print("warning: no outro_short in the scenario; using outro", file=sys.stderr)
        outro = sc.get("outro")
    outro = outro or []
    header, events = load_cast(a.rec)
    meta = json.load(open(a.rec + ".events.json", encoding="utf-8"))
    run_dir = os.path.expanduser(sc["cwd"])
    painter = TermPainter(header["width"], header["height"], sc.get("font_size", 20), sc.get("line_height", 25))
    cv = Canvas(sc, painter, a.series or ui["series"], a.model_label or ui["model"], ui, outro)

    end_time = events[-1][0]
    changes = content_changes(header, events)
    steps = meta["steps"]
    # hold the screen after each agent answer so it can be read (short cut: 2.5–4 s)
    hold_of = (lambda h: max(2.5, min(4.0, 0.45 * h))) if short else (lambda h: h)  # noqa: E731
    holds = {}
    for st, spec in zip(steps, sc["steps"]):
        if "end" in st:
            before = [t for t in changes if t <= st["end"]]
            if before:
                holds[before[-1]] = hold_of(spec.get("hold", sc.get("hold", 5.0)))
    if changes:
        holds[changes[-1]] = 4.0 if short else sc.get("final_hold", 5.0)
    # typing stretches (short cut plays them faster than streamed answers)
    typing = []
    for st, spec in zip(steps, sc["steps"]):
        if "sent" in st:
            typing.append((st["start"], st["sent"]))
        elif spec["type"] == "shell":
            typing.append((st["start"], st["start"] + len(spec["text"]) / spec.get("cps", 26) * 1.3 + 0.4))
    insets = []
    for ins in sc.get("insets", []):
        st = steps[ins["after_step"]]
        insets.append((st.get("end", st["finish"]), dict(ins, seconds=3.0) if short else ins))
    if short:
        # long enough to read the closing bullets once (Korean ~22, English ~30 characters a second)
        chars = sum(len(x) for x in outro)
        title_s, outro_s = 2.5, (min(8.0, max(4.5, 2.0 + chars / (22 if lang == "ko" else 30))) if outro else 0.0)
    else:
        title_s, outro_s = sc.get("title_seconds", 5.0), (sc.get("outro_seconds", 6.0) if outro else 0.0)
    inset_total = sum(ins.get("seconds", 6.0) for _, ins in insets)
    budget = max_len - title_s - outro_s - inset_total
    tools = tool_intervals(meta)
    start = 0.0
    if "start_step" in sc:
        start = max(0.0, steps[sc["start_step"]]["start"] - sc.get("start_lead", 1.0))
    keeps = []
    for t, kind, data in events:
        if kind == "m" and data.startswith("approval:"):
            pause = next((a.get("pause", 3.0) for a in sc.get("approvals", []) if a["match"] == data[9:]), 3.0)
            badge = next(
                (a.get("badge") for a in sc.get("approvals", []) if a["match"] == data[9:] and a.get("badge")),
                ui["badge"],
            )
            keeps.append((t - 0.5, t + pause + 1.2, badge))
    warp = build_warp(
        changes,
        start,
        end_time,
        holds,
        tools,
        budget,
        tool_factor=sc.get("tool_factor", 1.0),
        keeps=[(ka, kb) for ka, kb, _ in keeps],
        typing=typing,
        short=short,
        min_budget=min_len - title_s - outro_s - inset_total,
    )
    stages = stage_events(run_dir, meta["t0"], end_time, lang)
    step_starts = [(s["start"], s.get("label") or s.get("text", "")) for s in steps]

    # output timeline: title | terminal (with inset pauses) | outro
    inset_at = sorted((warp.out_at(r), ins) for r, ins in insets)
    total = title_s + warp.total + inset_total + outro_s
    print(
        f"real {end_time:.0f}s -> terminal {warp.total:.1f}s + title {title_s} + insets {inset_total} + outro {outro_s}"
        f" = {total:.1f}s",
        file=sys.stderr,
    )
    if a.dry:
        for i in range(len(warp.speed)):
            if warp.speed[i] > 1.6:
                print(f"  ff real {warp.real[i]:.1f}-{warp.real[i + 1]:.1f} x{warp.speed[i]:.1f}", file=sys.stderr)
        return

    ff = subprocess.Popen(
        [
            os.path.join(sys.prefix, "bin", "ffmpeg"),
            "-y",
            "-loglevel",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{W}x{H}",
            "-r",
            str(FPS),
            "-i",
            "-",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            a.out,
        ],
        stdin=subprocess.PIPE,
    )
    snaps = sorted(float(x) for x in a.snap.split(",") if x)
    snap_dir = os.path.splitext(a.out)[0] + "_snaps"
    if snaps:
        os.makedirs(snap_dir, exist_ok=True)

    screen = pyte.Screen(header["width"], header["height"])
    stream = pyte.Stream(screen)
    ei = 0
    title_img = cv.title_card_short() if short else cv.title_card()
    outro_img = cv.outro_card() if outro_s else None
    nframes = int(round(total * FPS))
    first_term = None

    def term_state(real_t: float):
        nonlocal ei
        while ei < len(events) and events[ei][0] <= real_t:
            if events[ei][1] == "o":
                stream.feed(events[ei][2])
            ei += 1
        return painter.render(screen)

    def term_frame_at(tau_term: float):
        real_t, speed = warp.real_at(tau_term)
        term = term_state(real_t)
        label = ""
        for s0, lab in step_starts:
            if s0 <= real_t + 0.05:
                label = lab
        tool, stage = None, None
        for s, e, name in tools:
            if s <= real_t < e:
                tool = (name, ui["tools"].get(name, ""), real_t - s)
                for ts, lab in stages:
                    if s - 1 <= ts <= real_t:
                        stage = lab
        is_badge = False
        for ka, kb, badge in keeps:
            if ka <= real_t <= kb:
                stage, is_badge = badge, True
        return cv.terminal_frame(term, label, real_t - start, speed, tool, 0, stage, is_badge), real_t

    for n in range(nframes):
        tau = n / FPS
        progress = tau / total
        if tau < title_s:
            img = title_img
            if tau < 0.5:
                img = blend(Image.new("RGB", (W, H)), title_img, tau / 0.5)
            if tau > title_s - 0.5:
                if first_term is None:
                    first_term, _ = term_frame_at(0)
                img = blend(title_img, first_term, (tau - (title_s - 0.5)) / 0.5)
        elif tau < title_s + warp.total + inset_total:
            t = tau - title_s
            # inset pauses
            shift, active = 0.0, None
            for at, ins in inset_at:
                dur = ins.get("seconds", 6.0)
                if t < at + shift:
                    break
                if t < at + shift + dur:
                    active = (ins, t - at - shift, dur)
                    break
                shift += dur
            if active:
                ins, tin, dur = active
                base, real_t = term_frame_at(min(at, warp.total - 1e-3))
                alpha = min(1.0, tin / 0.35, (dur - tin) / 0.35)
                img = cv.inset(base, ins, run_dir, alpha)
            else:
                img, _ = term_frame_at(min(t - shift, warp.total - 1e-3))
        else:
            tin = tau - title_s - warp.total - inset_total
            last_term, _ = term_frame_at(warp.total - 1e-3)
            img = blend(last_term, outro_img, tin / 0.5) if tin < 0.5 else outro_img
            if tau > total - 0.6:
                img = blend(img, Image.new("RGB", (W, H)), (tau - (total - 0.6)) / 0.6)
        d = ImageDraw.Draw(img)
        d.rectangle([0, H - 5, int(W * progress), H], fill=ACCENT)
        ff.stdin.write(img.tobytes())
        while snaps and tau >= snaps[0]:
            img.save(os.path.join(snap_dir, f"t{snaps.pop(0):06.1f}.png"))
    ff.stdin.close()
    ff.wait()
    print(f"wrote {a.out} ({total:.1f}s)", file=sys.stderr)


if __name__ == "__main__":
    main()
