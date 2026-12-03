"""Korean percent source = English code cells (comments translated) + Korean markdown cells, in the English order.

Usage: python merge_ko.py lowhdl_en.py lowhdl_ko_md.py lowhdl_ko.py
Checks that only comments/docstrings differ between the English and Korean code.
"""

import re
import sys
from pathlib import Path

COMMENTS = {
    "# defined inside Jupyter": "# Jupyter 안에서는 이미 정의되어 있음",
    "# ── settings ────────────────────────────────────────────────────────────────": "# ── 설정 ─────────────────────────────────────────────────────────────────────",
    "# the SAM repository (tools + test data)": "# SAM 저장소 (도구 + 시험 데이터)",
    "# all outputs": "# 모든 결과가 생기는 곳",
    "# the agent's run (optional, §14)": "# 에이전트가 만든 결과 (선택, 14절)",
    "# True: rerun steps whose outputs already exist": "# True: 결과가 이미 있는 단계도 다시 실행",
    "# ── inputs (read only) ──────────────────────────────────────────────────────": "# ── 입력 (읽기 전용) ─────────────────────────────────────────────────────────",
    "# PLINK 1 binary fileset: .bed (genotypes) .bim (variants) .fam (samples)": "# PLINK 1 바이너리 파일셋: .bed(유전형) .bim(변이) .fam(표본)",
    "# KBA probe ID -> rsID (dbSNP build 155, hg19)": "# KBA 프로브 ID -> rsID (dbSNP b155, hg19)",
    "# LDSC LD scores and weights, genetic map": "# LDSC LD score와 가중치, 유전 지도",
    "# PRS-CS LD reference, 1000 Genomes East Asian": "# PRS-CS LD 참조, 1000 Genomes 동아시아인",
    "# genome-wide significance, P < 5e-8  ->  -log10(P) > 7.301": "# 전장 유전체 유의수준 P < 5e-8  ->  -log10(P) > 7.301",
    "# collected along the way and written to the report (§14)": "# 단계마다 모아 두었다가 보고서(14절)에 씀",
    '"""True when every output exists and REDO is off (used to skip slow steps on a rerun)."""':
        '"""결과가 모두 있고 REDO가 꺼져 있으면 True (다시 실행할 때 느린 단계를 건너뛰는 데 씀)."""',
    '"""Run one external command; full output goes to logs/<name>.log."""':
        '"""외부 명령 하나를 실행하고, 출력 전체를 logs/<name>.log에 씀."""',
    "# treat the derived phenotype as read-only input from now on": "# 이제부터 파생 표현형도 읽기 전용 입력으로 다룸",
    "# 4.1 sample call rate": "# 4.1 표본 call rate",
    "# 4.2 variants for regenie step 1": "# 4.2 regenie step 1용 변이",
    "# 4.3 variants for PCA, then the PCA itself": "# 4.3 PCA용 변이, 이어서 PCA",
    "# add 'approx' after 10 for > 50,000 samples": "# 표본이 5만 명을 넘으면 10 뒤에 'approx'를 붙임",
    "# 4.4 variants to test": "# 4.4 검정할 변이",
    "# skip the header": "# 헤더 제외",
    "# what each filter removed": "# 필터마다 제거한 수",
    "# summary-level: no IDs of people": "# 요약 수준: 사람 ID 없음",
    '"""Genomic inflation factor: median chi-square / median of chi-square(1 df) [Devlin & Roeder]."""':
        '"""유전체 팽창 계수: 카이제곱 중앙값 / 자유도 1 카이제곱 분포의 중앙값 [Devlin & Roeder]."""',
    "# QQ plot on the -log10 scale, with a 95% band from the order statistics of uniform P values":
        "# -log10 척도의 QQ plot, 균등분포 P값의 순서통계량으로 만든 95% 구간",
    '"""Greedy distance clumping (the harness\'s distance_loci)."""': '"""거리 기준 탐욕적 clumping (하네스의 distance_loci)."""',
    "# P from -log10 P": "# -log10 P에서 P로",
    "# the value the agent used (= sample case fraction, rounded); see §9.6": "# 에이전트가 쓴 값(= 표본의 case 비율, 반올림). 9.6절 참고",
    "# try 2 for the chr16 locus": "# 2로 바꾸면 chr16 locus",
    "# same row order as the matrix": "# 행렬과 같은 행 순서",
    "# pack genes into rows so that labels do not overlap": "# 이름이 겹치지 않게 유전자를 여러 줄에 배치",
    "# cM per Mb": "# cM/Mb",
    "# agent's download, 2026-11-25": "# 에이전트가 2026-11-25에 내려받은 파일",
    '# e.g. Path("~/sam-demo2': '# 예: Path("~/sam-demo2',
    "# all autosomes; a subset gives a PARTIAL score (the agent would ask first)": "# 상염색체 전체. 일부만 쓰면 부분 점수 (에이전트는 먼저 물어봄)",
    "# ID columns deliberately not read": "# ID 열은 일부러 읽지 않음",
    "# pairs with kinship > 0.0442 (3rd degree or closer)": "# kinship > 0.0442(3촌 이내)인 쌍",
    "# case/control missingness: 2x2 table per variant (missing vs called, cases vs controls)":
        "# case/control 결측 차이: 변이마다 2x2 표 (결측 vs 호출, case vs control)",
    "# relatedness: KING-robust kinship of every pair above 0.0442": "# 친족: kinship이 0.0442를 넘는 모든 쌍의 KING-robust 값",
    "# ancestry outliers on PC1-PC10": "# PC1-PC10의 조상 이상값",
    "# reported sex: .fam column 5 (1 = male, 2 = female) vs the phenotype file's SEX":
        "# 보고된 성별: .fam 5번째 열 (1 = 남성, 2 = 여성)과 표현형 파일의 SEX",
    "# pairs: no meaningful denominator": "# 쌍: 의미 있는 분모가 없음",
    "# what pure chance would flag: n x threshold for P-value checks, the normal tail for \"3 SD\"":
        "# 우연만으로 걸릴 수: P값 점검은 n x 임계값, \"3 SD\"는 정규분포의 꼬리",
}


def cells(path: Path):
    out, kind, cur = [], None, []
    for line in path.read_text().splitlines():
        if line.startswith("# %%"):
            if kind:
                out.append((kind, line_hdr, cur))
            kind, line_hdr, cur = ("md" if "[markdown]" in line else "code"), line, []
        else:
            cur.append(line)
    out.append((kind, line_hdr, cur))
    return out


def strip_comments(code: str) -> str:
    code = re.sub(r'"""[^"]*"""', '""""""', code)
    return "\n".join(re.sub(r"\s+#\s.*$|^\s*#.*$", "", ln).rstrip() for ln in code.splitlines())


en, ko_md = cells(Path(sys.argv[1])), [c for c in cells(Path(sys.argv[2])) if c[0] == "md"]
en_md = [c for c in en if c[0] == "md"]
assert len(en_md) == len(ko_md), (len(en_md), len(ko_md))
used, out, i = set(), [], 0
for kind, hdr, lines in en:
    if kind == "md":
        out.append(ko_md[i][1])
        out.extend(ko_md[i][2])
        i += 1
    else:
        code = "\n".join(lines)
        orig = code
        for a, b in COMMENTS.items():
            if a in code:
                code = code.replace(a, b)
                used.add(a)
        assert strip_comments(orig) == strip_comments(code), "code (not just comments) changed"
        out.append(hdr)
        out.extend(code.split("\n"))
missing = set(COMMENTS) - used
assert not missing, f"comment translations not applied: {missing}"
Path(sys.argv[3]).write_text("\n".join(out) + "\n")
print(f"{sys.argv[3]}: {i} markdown cells translated, {len(used)} comments translated")
