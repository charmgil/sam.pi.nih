# %% [markdown]
# # Low HDL cholesterol, step by step: GWAS → loci → heritability → fine-mapping → disease PRS
#
# **A manual (agent-free) re-run of the SAM demo "lowHDL" set**
#
# In the demo videos (`output/DEMO - lowHDL/`), the SAM agent (Gemma 4 31B driving the `samkit` tools) ran a
# case/control genome-wide association study (GWAS) of low HDL cholesterol on the KBA 14K test data, looked at the
# results, estimated SNP heritability, fine-mapped the strongest locus, and built a diabetes polygenic risk score (PRS)
# from public Korean summary statistics. This notebook does **the same analysis by hand**, one command at a time,
# with the exact tools and settings the harness uses, so that you can see and change every step.
#
# | Demo clip | What the agent did | Agent tool | Section here |
# |---|---|---|---|
# | 1 Start | showed its settings, listed the input files, checked the tools | `/sam`, `sam_status`, `sam_doctor` | §1, §2 |
# | (by a person, before recording) | made the 0/1 low-HDL phenotype file | `awk` ([docs/DEMO2.md](../docs/DEMO2.md) §1) | §3 |
# | 2 GWAS | genotype QC, PCA, regenie step 1 and step 2 | `sam_gwas` | §4–§6 |
# | 3 Results | Manhattan/QQ plots, loci with risk alleles and odds ratios, LDSC heritability | `sam_plots`, `sam_peaks`, `sam_ldsc` | §7–§9 |
# | 4 Locus | SuSiE fine-mapping and a regional plot; candidate genes | `sam_finemap`, `sam_consult` | §10, §11 |
# | 5 Disease PRS | KNIH PheWeb search and download; PRS-CS on all chromosomes; scoring | `sam_pheweb`, `sam_prs` | §12 |
# | 6 Safeguards | refused to list IDs, refused a PRS from its own GWAS, could not write to the input | guard, Landlock | §13 |
# | 7 Report | wrote `report.md` and a plain-language summary | `sam_report` | §14 |
#
# **What you need**
# - The SAM repository with its tools installed (`./sam bootstrap`). The notebook calls `plink2`, `regenie`, `ldsc`,
#   PRS-CS and R/susieR from `.pixi/envs/*`; it installs nothing.
# - The test data in `sam-data/input/` and the references in `sam-data/resource/` (both are only read).
# - Network access to KNIH PheWeb (§12) and the Ensembl REST API (§10, §11).
# - About 10 GB of free disk space in the work folder (the PRS-CS LD reference unpacks to 4.3 GB) and 30–90 minutes.
#   The slow steps are regenie step 1 (6–30 min) and PRS-CS (7–45 min), depending on how busy the server is.
#
# **How to run it.** From the repository root, run `.sam/bin/pixi install --manifest-path tutorial/pixi.toml` once, then either
# `.sam/bin/pixi run --manifest-path tutorial/pixi.toml jupyter lab tutorial/`, or open this file in VS Code and pick
# `tutorial/.pixi/envs/default/bin/python` as the kernel. Run the cells in order. Steps that take long are skipped when
# their output already exists (set `REDO = True` in §1 to force them).
#
# > **Privacy.** This notebook reads **individual-level** genotypes and phenotypes. It prints only counts and summary
# > statistics, never sample IDs or a person's value. Keep it that way when you experiment: do not print rows of `.fam`,
# > phenotype, `pheno.tsv` or `.sscore` files, and clear the outputs (*Kernel → Restart & Clear Outputs*) before you share
# > the notebook. All results go to a work folder outside the repository (`~/sam-tutorial/lowhdl` by default).
#
# **How each section is laid out.** A section opens with its **Purpose** (why the step exists), **In → out** (what it
# reads and writes), and, where they apply, **Judgment calls** (choices a person has to make, and what the harness
# chose). Then come the commands, and after them how to read the result.
#
# Citations in square brackets point to the reference list at the end. The genome build is **GRCh37 (hg19)** throughout.

# %% [markdown]
# ## 1. Setup: paths, tools and versions  (agent: `/sam`, `sam_doctor`)
#
# **Purpose.** Make every later command explicit and reproducible: fixed paths, the exact tool binaries (and versions)
# that the harness uses, and one helper that runs and logs each command.
# **In → out.** Nothing is analysed yet; the work folders are created under `WORK`.
#
# Change the four settings in the first cell if your layout differs. `THREADS` is the number of CPU threads each tool may
# use; the harness uses `min(CPU count, 16)`. On a shared server, a smaller number is kinder to others but slower.

# %%
import gzip, hashlib, html, json, os, re, shlex, subprocess, tarfile, time, zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import requests
from scipy import stats

try:
    display  # defined inside Jupyter
except NameError:
    display = print

pd.set_option("display.width", 160)
pd.set_option("display.max_columns", 30)


def find_sam_home() -> Path:
    if os.environ.get("SAM_HOME"):
        return Path(os.environ["SAM_HOME"])
    for p in [Path.cwd(), *Path.cwd().parents]:
        if (p / "sam-data" / "input").is_dir() and (p / ".pixi" / "envs").is_dir():
            return p
    return Path("/projects/NIH/sam.pi.nih")


# ── settings ────────────────────────────────────────────────────────────────
SAM = find_sam_home().resolve()                                   # the SAM repository (tools + test data)
WORK = Path(os.environ.get("TUTORIAL_WORK", "~/sam-tutorial/lowhdl")).expanduser().resolve()  # all outputs
THREADS = int(os.environ.get("TUTORIAL_THREADS", min(os.cpu_count() or 4, 16)))
AGENT_OUT = Path(os.environ.get("AGENT_OUT", "~/sam-demo2/lowhdl/output")).expanduser()  # the agent's run (optional, §14)
REDO = False                                                      # True: rerun steps whose outputs already exist

# ── inputs (read only) ──────────────────────────────────────────────────────
INPUT = SAM / "sam-data" / "input"
RESOURCE = SAM / "sam-data" / "resource"
GENO = INPUT / "KBAv2.0AB_14K_COMMON"            # PLINK 1 binary fileset: .bed (genotypes) .bim (variants) .fam (samples)
HDL_FILE = INPUT / "KBAv2.0AB_14K_HDL_fixed.txt"  # FID IID SEX AGE HDL (mg/dL)
DBSNP_MAP = RESOURCE / "dbSNP" / "KBAv2.0AB_dbSNP155_HG19_rsID.txt"  # KBA probe ID -> rsID (dbSNP build 155, hg19)
RESOURCE_ZIP = RESOURCE / "resource-gwas.zip"     # LDSC LD scores and weights, genetic map
PRSCS_LD_TGZ = RESOURCE / "ldblk_1kg_eas.tar.gz"  # PRS-CS LD reference, 1000 Genomes East Asian
PHEWEB = "http://150.183.252.241:8082"            # KNIH PheWeb
ENSEMBL37 = "https://grch37.rest.ensembl.org"     # Ensembl REST API, GRCh37

assert not str(WORK).startswith(str(SAM / "sam-data")), "keep outputs outside sam-data/"
D = {k: WORK / k for k in ["derived", "qc", "gwas", "plots", "loci", "ldsc", "prs", "downloads", "resources", "logs", "tmp"]}
for p in D.values():
    p.mkdir(parents=True, exist_ok=True)

GW_LOG10P = -np.log10(5e-8)  # genome-wide significance, P < 5e-8  ->  -log10(P) > 7.301
WARNINGS: list[str] = []     # collected along the way and written to the report (§14)


def warn(msg: str) -> None:
    WARNINGS.append(msg)
    print("WARNING:", msg)


def done(*paths) -> bool:
    """True when every output exists and REDO is off (used to skip slow steps on a rerun)."""
    ok = not REDO and all(Path(p).exists() for p in paths)
    if ok:
        print("already done, skipped:", ", ".join(Path(p).name for p in paths))
    return ok


print("SAM repository:", SAM)
print("work folder   :", WORK)
print("threads       :", THREADS)

# %% [markdown]
# **Purpose of the helper.** Run each external tool the way the harness does, so that a failure stops the notebook
# instead of passing unnoticed. The harness never calls a tool through a shell. It passes an argument list, writes the full output to a log file
# and stops on a non-zero exit code. The helper below does the same. It prints the command so you can copy it to a
# terminal, and shows only the last lines of the log.

# %%
ENVS = SAM / ".pixi" / "envs"
TOOL = {
    "plink2": ENVS / "default/bin/plink2",
    "regenie": ENVS / "regenie/bin/regenie",
    "Rscript": ENVS / "default/bin/Rscript",
    "ldsc_python": ENVS / "ldsc/bin/python",
    "ldsc": ENVS / "ldsc/bin/ldsc.py",
    "munge_sumstats": ENVS / "ldsc/bin/munge_sumstats.py",
    "prscs_python": ENVS / "prscs/bin/python",
    "prscs": ENVS / "prscs/bin/PRScs.py",
}
missing = [k for k, p in TOOL.items() if not p.exists()]
assert not missing, f"missing tools {missing}: run ./sam bootstrap in {SAM}"


def run(cmd, name: str, threads: int = THREADS, tail: int = 6) -> Path:
    """Run one external command; full output goes to logs/<name>.log."""
    argv = [str(c) for c in cmd]
    log = D["logs"] / f"{name}.log"
    if tail:
        print("$", " ".join(shlex.quote(a) for a in argv))
    env = dict(os.environ, TMPDIR=str(D["tmp"]), OMP_NUM_THREADS=str(threads), MKL_NUM_THREADS=str(threads),
               OPENBLAS_NUM_THREADS=str(threads), PYTHONIOENCODING="utf-8")
    t0 = time.time()
    with open(log, "w") as fh:
        code = subprocess.run(argv, stdout=fh, stderr=subprocess.STDOUT, cwd=D["tmp"], env=env).returncode
    if tail:
        lines = [x for x in log.read_text(errors="replace").splitlines() if x.strip()]
        for x in lines[-tail:]:
            print("   ", x[:160])
        print(f"   ({time.time() - t0:,.0f} s; full log: {log})")
    if code != 0:
        raise RuntimeError(f"{Path(argv[0]).name} exited with code {code}; see {log}")
    return log


def first_line(cmd) -> str:
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    return ((r.stdout or r.stderr).strip().splitlines() or [""])[0]


def conda_version(env: str, pkg: str) -> str | None:
    for f in (ENVS / env / "conda-meta").glob(f"{pkg}-*.json"):
        meta = json.loads(f.read_text())
        if meta.get("name") == pkg:
            return meta["version"]
    return None


ldsc_dist = next((ENVS / "ldsc" / "lib").glob("python3*/site-packages/ldsc-*.dist-info"), None)
VERSIONS = {
    "PLINK 2": first_line([TOOL["plink2"], "--version"]),
    "regenie": first_line([TOOL["regenie"], "--version"]),
    "R / susieR": f"R {conda_version('default', 'r-base')}, susieR {conda_version('default', 'r-susier')}",
    "ldsc (Python 3 port)": ldsc_dist.name.removesuffix(".dist-info") if ldsc_dist else "?",
    "PRS-CS": conda_version("prscs", "prscs"),
}
display(pd.Series(VERSIONS, name="version").to_frame())

# %% [markdown]
# | Tool | Used for | Reference |
# |---|---|---|
# | PLINK 2.0 | QC, LD pruning, PCA, LD matrices, scoring | Chang et al. 2015 [@plink2] |
# | regenie | whole-genome regression GWAS (step 1 and 2) | Mbatchou et al. 2021 [@regenie] |
# | LDSC (`ldsc` 2.0.1 on PyPI, a Python 3 port of `bulik/ldsc` 1.0.1) | SNP heritability, confounding check | Bulik-Sullivan et al. 2015 [@ldsc] |
# | susieR (SuSiE-RSS) | fine-mapping from summary statistics | Wang et al. 2020 [@susie]; Zou et al. 2022 [@susierss] |
# | PRS-CS | polygenic score weights from summary statistics | Ge et al. 2019 [@prscs] |
#
# The versions are pinned in `pixi.lock`. Their sources are listed in [docs/TOOLS.md](../docs/TOOLS.md).

# %% [markdown]
# ## 2. Look at the input data  (agent: `sam_status`)
#
# **Purpose.** Know what you are about to analyse: how many samples and variants, which genome build, how alleles are
# coded, how the phenotype is distributed, and how many people have both genotypes and a phenotype. Mistakes made
# here, such as the wrong build, swapped alleles or IDs that do not match, silently invalidate every later step.
# **In → out.** Reads `.bim`, `.fam` and the HDL file; writes nothing.
#
# A PLINK 1 binary fileset has three parts [@plink2]: `.bed` holds the genotypes (2 bits per call), `.bim` lists the
# variants (chromosome, ID, genetic position, base-pair position, allele 1, allele 2) and `.fam` lists the samples.
# We count variants and samples and look at a few **variant** rows. Variant rows are not personal data; `.fam` rows are.

# %%
bim = pd.read_csv(f"{GENO}.bim", sep=r"\s+", header=None, names=["CHR", "ID", "CM", "BP", "A1", "A2"],
                  dtype={"CHR": str, "ID": str, "A1": str, "A2": str})
n_fam = sum(1 for _ in open(f"{GENO}.fam"))
print(f"{len(bim):,} variants on chromosomes {sorted(bim['CHR'].unique(), key=int)}; {n_fam:,} samples")
display(bim.head(4))
with_suffix = bim["ID"].str.contains(r"\|chr", regex=True)
print(f"{with_suffix.mean():.0%} of IDs carry a '|chr<pos>:<ref>:<alt>' suffix")

# %% [markdown]
# Two things to notice:
# - **Positions are GRCh37 (hg19)**, but the `|chr…` suffix of an ID gives the **GRCh38** position. For example, the lead
#   variant we will find in §8, `AX-95821414|chr11:116791863:C:T`, sits at chr11:116,662,579 in the `.bim`. The
#   Ensembl assembly converter maps GRCh37 11:116,662,579 to GRCh38 11:116,791,863 [@ensemblrest]. Mixing the two
#   builds is a common source of wrong look-ups.
# - In the `.bim`, column 5 (A1) is what PLINK 2 and regenie treat as the ALT (counted) allele, and column 6 (A2) is the
#   REF allele. Effect sizes are reported for the counted allele, so keep track of which allele that is (§8, §10, §12).
#
# Next, the phenotype file. We print its columns and distributions only. The harness prints quantiles, not the minimum
# and maximum, because an extreme value is one person's measurement.

# %%
hdl = pd.read_csv(HDL_FILE, sep=r"\s+", dtype={"FID": str, "IID": str})
print("columns:", list(hdl.columns), f"| rows: {len(hdl):,}")
print("SEX codes:", hdl["SEX"].value_counts().sort_index().to_dict())
display(hdl[["AGE", "HDL"]].describe(percentiles=[0.01, 0.5, 0.99]).loc[["count", "mean", "std", "1%", "50%", "99%"]].round(1))
fam_ids = pd.read_csv(f"{GENO}.fam", sep=r"\s+", header=None, usecols=[0, 1], names=["FID", "IID"], dtype=str)
n_both = len(fam_ids.merge(hdl[["FID", "IID"]], on=["FID", "IID"]))
print(f"people with both genotypes and HDL: {n_both:,}")
print("missing values per column:", hdl.isna().sum().to_dict())

# %% [markdown]
# The phenotype file covers 159,849 people, but only the 14,490 genotyped people can enter the GWAS.
#
# ## 3. Define the disease-type phenotype: low HDL cholesterol
#
# **Purpose.** Turn the measured HDL value into the 0/1 outcome the study asks about, using a published clinical
# definition so that the case definition can be cited and reproduced.
# **In → out.** HDL file → `derived/KBAv2.0AB_14K_LowHDL.txt` (FID IID SEX AGE LOW_HDL).
# **Judgment calls.** The cut-off: here 40 mg/dL for everyone. The Korean fact sheet also uses a "type 2" definition,
# < 40 mg/dL in men and < 50 mg/dL in women [@factsheet]. And whether to dichotomize at all (see below).
#
# HDL ("good") cholesterol is a continuous blood measurement. For a **case/control** GWAS we need a 0/1 outcome. We use
# the clinical cut-off for low HDL cholesterol, **HDL-C < 40 mg/dL**. This is the NCEP ATP III definition [@atp3], and
# the Korean dyslipidemia guideline uses the same cut-off [@kordyslip]. Cases are coded 1 and everyone else 0.
#
# In the demo, a person made this file before recording ([docs/DEMO2.md](../docs/DEMO2.md) §1), because in privacy
# mode the agent may not transform individual-level files. Here you do it yourself. Note the cost: cutting a continuous
# trait into two groups throws information away [@altman]. The continuous HDL GWAS of the same people found 14 loci,
# while this 0/1 GWAS finds 5 (§8). Use the binary trait when the diagnosis itself is the question.

# %%
LOW_HDL_CUTOFF = 40.0  # mg/dL
LOWHDL_FILE = D["derived"] / "KBAv2.0AB_14K_LowHDL.txt"

hdl_value = pd.to_numeric(hdl["HDL"], errors="coerce")
low = hdl[["FID", "IID", "SEX", "AGE"]].copy()
low["LOW_HDL"] = np.where(hdl_value.isna(), np.nan, (hdl_value < LOW_HDL_CUTOFF).astype(float))
if LOWHDL_FILE.exists():
    LOWHDL_FILE.chmod(0o644)
low.to_csv(LOWHDL_FILE, sep="\t", index=False, na_rep="NA", float_format="%.0f")
LOWHDL_FILE.chmod(0o444)  # treat the derived phenotype as read-only input from now on
print("whole file  :", low["LOW_HDL"].value_counts(dropna=False).rename({1.0: "cases", 0.0: "controls"}).to_dict())
print("written     :", LOWHDL_FILE)

# %% [markdown]
# ## 4. Genotype quality control (QC)  (agent: `sam_gwas`, stage `prepare`)
#
# **Purpose.** Remove samples and variants whose genotypes cannot be trusted, so that associations reflect biology
# and not technical artefacts. Also build the separate variant sets that the later tools need.
# **In → out.** `.bed/.bim/.fam` → `qc/` (a sample list, three variant lists, principal components). The genotype
# files themselves are never changed.
#
# ### 4.0 Why QC involves judgment, and the principles behind it
#
# QC is the step of a GWAS that depends most on the analyst's judgment. There is no single correct threshold. The
# published numbers are conventions that worked for particular arrays, sample sizes and study designs. What *is*
# standard is how the decisions are made [@anderson; @laurie; @marees; @turner]:
#
# 1. **Know what each check protects against.**
#    - Low call rate: failed DNA or genotyping.
#    - Heterozygosity: too high suggests a contaminated sample; too low suggests inbreeding or poor DNA.
#    - Sex mismatch: a sample swap.
#    - Duplicates and relatives: samples that are not independent.
#    - Ancestry outliers: population stratification.
#    - Departure from Hardy–Weinberg equilibrium (HWE), high variant missingness, or different missingness in cases
#      and controls: genotype-calling errors or batch effects that can create false associations.
# 2. **Look before you cut.** Plot each metric and put the threshold where it separates a clear tail of failures from
#    the bulk. A threshold that removes a large share of good data, or cuts through the middle of a distribution, is
#    wrong for that data set, whatever the literature says.
# 3. **Mind the order.** Sample and variant missingness depend on each other, so a common approach first removes very
#    poor variants and samples with a loose threshold, then applies the strict one [@marees]. Checks that need clean
#    variants (heterozygosity, relatedness, ancestry) use a high-quality set of common variants.
# 4. **Fit the thresholds to the design.**
#    - In a case/control study, test HWE in **controls**, because a true association can push cases away from HWE
#      [@anderson]. PLINK 2 does not do this for you; you restrict the samples yourself [@plink2docs].
#    - Compare missingness between cases and controls. A difference points to cases and controls having been handled
#      differently (plates, batches) [@anderson; @laurie].
#    - Let thresholds follow the sample size. With a large N an exact HWE test flags even harmless deviations, which
#      is why PLINK 2 offers an N-dependent threshold [@plink2docs]. Rare-variant filters are better stated as minor
#      allele *counts* (MAC) than as frequencies.
# 5. **Use different variant sets for different purposes.** Model fitting, PCA and relatedness need clean, common,
#    LD-pruned variants. Association tests should keep as many variants as possible and drop only clear failures.
# 6. **Decide before you look at the association results.** Write the plan down and apply it. Changing QC after seeing
#    which hits appear amounts to tuning the result. After the GWAS, the QQ plot, λGC, the LDSC intercept and the
#    genotype cluster plots of the top hits catch what QC missed.
# 7. **Record every number:** how many samples and variants each filter removed, and why.
#
# **Common checks and typical thresholds**
#
# | Level | Check | Detects | Typical threshold |
# |---|---|---|---|
# | sample | missing call rate | failed DNA / genotyping | 3–7% has been used, 3% in Anderson's example [@anderson]; Marees: 20% first, then 2% [@marees] |
# | sample | heterozygosity rate | contamination (high), inbreeding or poor DNA (low) | mean ± 3 SD [@anderson; @marees] |
# | sample | genetic vs reported sex (X-chromosome homozygosity F) | sample swaps | female F < 0.2, male F > 0.8; 0.2–0.8 inconclusive [@anderson; @marees] |
# | sample | duplicates and relatives | non-independent samples | IBD π̂ > 0.1875, halfway between 2nd and 3rd degree [@anderson]; π̂ > 0.2 [@marees]; KING kinship ranges below [@king; @kingmanual] |
# | sample | ancestry outliers | population stratification | PCA with a reference panel, cut-off set by inspection [@anderson]; smartpca's automatic rule: > 6 SD on any of the top 10 PCs, 5 iterations [@eigensoft] |
# | variant | missing call rate | poorly performing assays | "classically" > 5% [@anderson]; Marees: 20% first, then 2%, variants before samples [@marees] |
# | variant | allele frequency | unstable tests, rare-variant calling errors | MAF 1–2%, higher for small studies [@anderson]; 0.01 for N ≈ 100,000, 0.05 for N ≈ 10,000 [@marees] |
# | variant | HWE (exact test [@wigginton]; mid-p variant [@graffelman]) | genotyping errors | controls P < 10⁻⁵ [@anderson], < 10⁻⁴ [@laurie], < 10⁻⁶ (cases < 10⁻¹⁰) [@marees] |
# | variant | case/control missingness | batch and plate effects | P < 10⁻⁵ [@anderson; @laurie] |
#
# Even the classic sources disagree: Anderson et al. use 3% and 5% for variant call rate in different steps of one
# protocol. That is the point. The numbers are starting values, and the distribution in *your* data decides.
#
# ### What the harness does, and what this tutorial does
#
# The harness made these judgments once, in code. Its thresholds are fixed `DEFAULTS` in
# [src/samkit/steps/gwas.py](../src/samkit/steps/gwas.py). The reasons are in [docs/QC.md](../docs/QC.md), and the open
# questions for a domain expert are in [docs/EXPERT-INPUT.md](../docs/EXPERT-INPUT.md) (E1–E6, E10). The agent cannot
# change them. This tutorial does two things:
#
# 1. **4.1–4.4 reproduce the harness QC exactly**, so that your results can be compared with the agent's.
# 2. **4.5 runs the checks a person would look at**, including the ones the harness skips, and counts what each would
#    flag. **4.6** records a decision for each check and the reason. Nothing flagged in 4.5 is removed, so that the
#    analysis stays the same as the agent's. The exercise at the end of §4 shows how you would apply them.
#
# | Set | PLINK 2 options | Meaning | Used by |
# |---|---|---|---|
# | samples | `--mind 0.05` | drop samples with > 5% missing calls | every later step |
# | step-1 variants | `--maf 0.01 --geno 0.01 --hwe 1e-6 0 --indep-pairwise 1000 100 0.9` | common, well-genotyped, in HWE, lightly LD-pruned | regenie step 1 (whole-genome model) |
# | PCA variants | `--autosome --exclude bed1 <MHC> --maf 0.05 --geno 0.01 --hwe 1e-6 0 --indep-pairwise 50 5 0.2` | strictly pruned, MHC (chr6:25–34 Mb) removed | principal components |
# | step-2 variants | `--geno 0.05 --hwe 1e-5 0.001 midp --mac 20` | only gross genotyping failures removed | association tests |
#
# Where the harness departs from the textbook list above:
# - The sample call-rate cut is 5%, not 2–3%.
# - HWE is tested on all samples, not on controls only. For the tested variants it uses PLINK 2's N-dependent form,
#   p·10^(−n·k), with k = 0.001. At n = 14,490 that threshold is about 3×10⁻²⁰, so only gross failures go.
# - There is no heterozygosity, sex, relatedness, ancestry-outlier or case/control-missingness check.
#
# Principal components summarize genome-wide ancestry differences, and using them as covariates corrects for
# stratification [@price2006]. PCs are computed with the MHC removed, because long-range LD regions can capture a PC
# [@price2008], and on all
# samples, relatives included. The harness relies on regenie step 1 to absorb relatedness in the association test
# [@regenie]. Each line in the code below is one decision from the table.

# %%
QC = D["qc"]
PLINK = [TOOL["plink2"], "--bfile", GENO]

if not done(QC / "samples_qc.id"):                      # 4.1 sample call rate
    run([*PLINK, "--mind", 0.05, "--write-samples", "--out", QC / "samples_qc", "--threads", THREADS], "qc1_samples")

if not done(QC / "step1.prune.in"):                     # 4.2 variants for regenie step 1
    run([*PLINK, "--keep", QC / "samples_qc.id", "--maf", 0.01, "--geno", 0.01, "--hwe", "1e-6", "0",
         "--indep-pairwise", 1000, 100, 0.9, "--out", QC / "step1", "--threads", THREADS], "qc2_step1_variants")

if not done(QC / "pca.eigenvec"):                       # 4.3 variants for PCA, then the PCA itself
    (QC / "pca_exclude.bed").write_text("6\t25000000\t34000000\tMHC\n")
    run([*PLINK, "--keep", QC / "samples_qc.id", "--autosome", "--exclude", "bed1", QC / "pca_exclude.bed",
         "--maf", 0.05, "--geno", 0.01, "--hwe", "1e-6", "0", "--indep-pairwise", 50, 5, 0.2,
         "--out", QC / "pca_prune", "--threads", THREADS], "qc3_pca_variants")
    run([*PLINK, "--keep", QC / "samples_qc.id", "--extract", QC / "pca_prune.prune.in", "--pca", 10,
         "--out", QC / "pca", "--threads", THREADS], "qc4_pca")   # add 'approx' after 10 for > 50,000 samples

if not done(QC / "step2.snplist"):                      # 4.4 variants to test
    run([*PLINK, "--keep", QC / "samples_qc.id", "--geno", 0.05, "--hwe", "1e-5", "0.001", "midp", "--mac", 20,
         "--write-snplist", "--out", QC / "step2", "--threads", THREADS], "qc5_step2_variants")


def n_lines(p) -> int:
    with open(p, "rb") as fh:
        return sum(1 for _ in fh)


qc_counts = {
    "samples after QC": sum(1 for x in open(QC / "samples_qc.id") if not x.startswith("#")),  # skip the header
    "step-1 variants": n_lines(QC / "step1.prune.in"),
    "PCA variants": n_lines(QC / "pca_prune.prune.in"),
    "step-2 variants": n_lines(QC / "step2.snplist"),
}
display(pd.Series(qc_counts).map("{:,}".format).to_frame("count"))
for log in sorted(D["logs"].glob("qc*.log")):  # what each filter removed
    for line in log.read_text().splitlines():
        if "removed" in line or "pass filters" in line:
            print(f"{log.stem:22s} {line.strip()}")

# %% [markdown]
# Expected counts: 14,490 samples, 605,650 step-1 variants, 131,496 PCA variants and 875,789 step-2 variants. **No
# sample and no tested variant is removed.** The filters only shape the step-1 and PCA sets. The reason is that the
# provider had already cleaned this file. Its PLINK log, shipped with the data, shows the last step: the provider's
# "2nd SNP QC" file was reduced to autosomes with MAF ≥ 1%. The log contains only counts.

# %%
for line in Path(f"{GENO}.log").read_text().splitlines():
    if re.search(r"^\s+--|variants|people|genotyping rate|founders", line):
        print(line)

# %% [markdown]
# So this data set arrives already QC'd. The harness's thresholds are a safety net for data that is not, such as raw
# array exports or imputed VCFs. Whether to add more QC for this file is itself an open question for an expert
# ([docs/EXPERT-INPUT.md](../docs/EXPERT-INPUT.md) E4).
#
# ### 4.5 The checks a person would make
#
# **Purpose.** Look at the distribution behind each threshold, and run the checks the harness skips, before deciding
# anything. Every check below reports **counts only**; the files it writes under `qc/diagnostics/` are individual-level.
#
# | Check | PLINK 2 command | What to look for |
# |---|---|---|
# | sample and variant missingness, allele frequency | `--missing`, `--freq` | a tail of samples or variants with many missing calls; variants below the MAF you intend to analyse |
# | HWE in controls | `--keep controls --hardy midp` | an excess of very small P values beyond what true association could explain |
# | case/control missingness | `--missing` separately in cases and controls | variants whose missing rate differs between the groups (Fisher exact test) |
# | heterozygosity | `--het` on the pruned PCA variant set | samples far from the mean F (±3 SD) |
# | relatedness | `--make-king-table` (KING-robust kinship) [@king] | duplicate or MZ pairs (> 0.354), 1st degree (0.177–0.354), 2nd (0.0884–0.177), 3rd (0.0442–0.0884) [@kingmanual] |
# | ancestry outliers | the PCs from 4.3 | samples > 6 SD from the mean on any of PC1–PC10 (one pass of smartpca's rule) [@eigensoft] |
# | sex | `.fam` sex vs the phenotype file's SEX | a genetic sex check needs the X chromosome, which this file lacks, so only the two *reported* sexes can be compared |
#
# The first cell runs the PLINK 2 commands, which take a few minutes; KING is the slowest. Heterozygosity uses the pruned
# PCA variant set, because PLINK 2 advises computing it on variants in approximate HWE and linkage equilibrium
# [@plink2docs]. KING uses **all** QC-passed variants, because its manual advises against LD pruning or filtering good
# SNPs before running KING [@kingmanual].

# %%
DIAG = QC / "diagnostics"
DIAG.mkdir(exist_ok=True)
keep = pd.read_csv(QC / "samples_qc.id", sep=r"\s+", dtype=str).rename(columns=lambda c: c.lstrip("#"))
lab = keep[["FID", "IID"]].merge(pd.read_csv(LOWHDL_FILE, sep="\t", dtype={"FID": str, "IID": str},
                                             usecols=["FID", "IID", "LOW_HDL"]), on=["FID", "IID"])
for group, value in (("cases", 1), ("controls", 0)):
    lab.loc[lab["LOW_HDL"] == value, ["FID", "IID"]].rename(columns={"FID": "#FID"}).to_csv(
        DIAG / f"{group}.keep", sep="\t", index=False)
KEEP = ["--keep", QC / "samples_qc.id"]

if not done(DIAG / "all.smiss", DIAG / "all.afreq"):
    run([*PLINK, *KEEP, "--missing", "--freq", "--out", DIAG / "all", "--threads", THREADS], "diag_missing_freq")
for group in ("cases", "controls"):
    if not done(DIAG / f"{group}.vmiss"):
        run([*PLINK, "--keep", DIAG / f"{group}.keep", "--missing", "variant-only", "--out", DIAG / group,
             "--threads", THREADS], f"diag_missing_{group}")
if not done(DIAG / "controls.hardy"):
    run([*PLINK, "--keep", DIAG / "controls.keep", "--hardy", "midp", "--out", DIAG / "controls",
         "--threads", THREADS], "diag_hardy_controls")
if not done(DIAG / "all.het"):
    run([*PLINK, *KEEP, "--extract", QC / "pca_prune.prune.in", "--het", "--out", DIAG / "all",
         "--threads", THREADS], "diag_het")
if not done(DIAG / "king.kin0"):                         # pairs with kinship > 0.0442 (3rd degree or closer)
    run([*PLINK, *KEEP, "--make-king-table", "--king-table-filter", 0.0442, "--out", DIAG / "king",
         "--threads", THREADS], "diag_king")

# %% [markdown]
# The next cell reads the outputs and computes one number per check. For case/control missingness, a vectorized χ²
# test screens all variants first, and Fisher's exact test is then run on those with χ² P < 10⁻³. For relatedness, a
# greedy rule estimates how many samples you would have to drop to leave no pair of 2nd degree or closer: repeatedly
# drop the sample with the most relatives.

# %%
smiss = pd.read_csv(DIAG / "all.smiss", sep="\t", usecols=["IID", "F_MISS"], dtype={"IID": str})
vmiss = pd.read_csv(DIAG / "all.vmiss", sep="\t", usecols=["ID", "MISSING_CT", "OBS_CT", "F_MISS"])
afreq = pd.read_csv(DIAG / "all.afreq", sep="\t", usecols=["ID", "ALT_FREQS"])
maf = np.minimum(afreq["ALT_FREQS"], 1 - afreq["ALT_FREQS"])
hardy = pd.read_csv(DIAG / "controls.hardy", sep="\t")
hwe_p = hardy["MIDP" if "MIDP" in hardy.columns else "P"].to_numpy(float)
het_tab = pd.read_csv(DIAG / "all.het", sep="\t", usecols=["IID", "F"], dtype={"IID": str})
het = het_tab["F"]
het_z = (het - het.mean()) / het.std()
het_out = het_tab[het_z.abs() > 3].merge(smiss, on="IID")  # outliers, joined with their missing rate

# case/control missingness: 2x2 table per variant (missing vs called, cases vs controls)
mc = pd.read_csv(DIAG / "cases.vmiss", sep="\t", usecols=["ID", "MISSING_CT", "OBS_CT"])
mk = pd.read_csv(DIAG / "controls.vmiss", sep="\t", usecols=["ID", "MISSING_CT", "OBS_CT"])
a, b = mc["MISSING_CT"].to_numpy(float), (mc["OBS_CT"] - mc["MISSING_CT"]).to_numpy(float)
c, d = mk["MISSING_CT"].to_numpy(float), (mk["OBS_CT"] - mk["MISSING_CT"]).to_numpy(float)
den = (a + b) * (c + d) * (a + c) * (b + d)
chi2 = np.divide((a + b + c + d) * (a * d - b * c) ** 2, den, out=np.zeros_like(den), where=den > 0)
p_dm = stats.chi2.sf(chi2, 1)
for i in np.flatnonzero(p_dm < 1e-3):
    p_dm[i] = stats.fisher_exact([[a[i], b[i]], [c[i], d[i]]])[1]

# relatedness: KING-robust kinship of every pair above 0.0442
kin = pd.read_csv(DIAG / "king.kin0", sep="\t", usecols=["IID1", "IID2", "KINSHIP"], dtype={"IID1": str, "IID2": str})
degree = pd.cut(kin["KINSHIP"], [0.0442, 0.0884, 0.177, 0.354, 1], labels=["3rd", "2nd", "1st", "duplicate/MZ"])
close = kin[kin["KINSHIP"] > 0.0884]
graph: dict[str, set[str]] = {}
for x, y in zip(close["IID1"], close["IID2"]):
    graph.setdefault(x, set()).add(y)
    graph.setdefault(y, set()).add(x)
n_drop = 0
while any(graph.values()):
    worst = max(graph, key=lambda s: len(graph[s]))
    for other in graph.pop(worst):
        graph[other].discard(worst)
    n_drop += 1

# ancestry outliers on PC1-PC10
pcs_all = pd.read_csv(QC / "pca.eigenvec", sep=r"\s+").filter(regex=r"^PC\d+$")
pc_z = (pcs_all - pcs_all.mean()) / pcs_all.std()
n_anc = int((pc_z.abs() > 6).any(axis=1).sum())

# reported sex: .fam column 5 (1 = male, 2 = female) vs the phenotype file's SEX
fam_sex = pd.read_csv(f"{GENO}.fam", sep=r"\s+", header=None, usecols=[0, 1, 4], names=["FID", "IID", "FAM_SEX"], dtype=str)
sex = fam_sex.merge(hdl[["FID", "IID", "SEX"]].astype(str), on=["FID", "IID"])
n_sex_mismatch = int((sex["FAM_SEX"] != sex["SEX"]).sum())

QC_DIAG = pd.DataFrame([
    ("sample", "missing > 5% (harness)", int((smiss["F_MISS"] > 0.05).sum()), len(smiss)),
    ("sample", "missing > 2%", int((smiss["F_MISS"] > 0.02).sum()), len(smiss)),
    ("sample", "heterozygosity F beyond mean ± 3 SD", int((het_z.abs() > 3).sum()), len(het)),
    ("sample", "  ... of which also missing > 2%", int((het_out["F_MISS"] > 0.02).sum()), int((het_z.abs() > 3).sum())),
    ("sample", "ancestry: > 6 SD on any of PC1-10", n_anc, len(pc_z)),
    ("sample", "reported sex differs (.fam vs phenotype file)", n_sex_mismatch, len(sex)),
    ("pair", "kinship > 0.354 (duplicate / MZ twin)", int((degree == "duplicate/MZ").sum()), len(kin)),
    ("pair", "kinship 0.177-0.354 (1st degree)", int((degree == "1st").sum()), len(kin)),
    ("pair", "kinship 0.0884-0.177 (2nd degree)", int((degree == "2nd").sum()), len(kin)),
    ("pair", "kinship 0.0442-0.0884 (3rd degree)", int((degree == "3rd").sum()), len(kin)),
    ("sample", "to drop for no 2nd-degree-or-closer pair (greedy)", n_drop, len(smiss)),
    ("variant", "missing > 5% (harness, step 2)", int((vmiss["F_MISS"] > 0.05).sum()), len(vmiss)),
    ("variant", "missing > 2%", int((vmiss["F_MISS"] > 0.02).sum()), len(vmiss)),
    ("variant", "MAF < 1%", int((maf < 0.01).sum()), len(maf)),
    ("variant", "HWE in controls, mid-p < 1e-6", int((hwe_p < 1e-6).sum()), len(hwe_p)),
    ("variant", "HWE in controls, mid-p < 1e-10", int((hwe_p < 1e-10).sum()), len(hwe_p)),
    ("variant", "case/control missingness, P < 1e-5", int((p_dm < 1e-5).sum()), len(p_dm)),
], columns=["level", "check", "flagged", "out of"])
QC_DIAG.loc[QC_DIAG["level"] == "pair", "out of"] = np.nan  # pairs: no meaningful denominator
# what pure chance would flag: n x threshold for P-value checks, the normal tail for "3 SD"
chance = {"heterozygosity F beyond mean ± 3 SD": 2 * stats.norm.sf(3) * len(het),
          "HWE in controls, mid-p < 1e-6": 1e-6 * len(hwe_p), "HWE in controls, mid-p < 1e-10": 1e-10 * len(hwe_p),
          "case/control missingness, P < 1e-5": 1e-5 * len(p_dm)}
QC_DIAG["expected by chance"] = QC_DIAG["check"].map(chance).round(1)
display(QC_DIAG)
print(f"median missing rate: all samples {smiss['F_MISS'].median():.4f}, heterozygosity outliers {het_out['F_MISS'].median():.4f}")

# %%
fig, ax = plt.subplots(2, 3, figsize=(15, 7.5))
ax[0, 0].hist(smiss["F_MISS"], bins=80, color="#3b6ea8", log=True)
ax[0, 0].axvline(0.05, color="#c0392b", ls="--", label="harness 5%")
ax[0, 0].axvline(0.02, color="#e67e22", ls=":", label="2%")
ax[0, 0].set(title="Sample missing rate", xlabel="F_MISS", ylabel="samples (log)")
ax[0, 0].legend(fontsize=8)
ax[0, 1].hist(het, bins=80, color="#3b6ea8")
for k in (-3, 3):
    ax[0, 1].axvline(het.mean() + k * het.std(), color="#c0392b", ls="--")
ax[0, 1].set(title="Heterozygosity (inbreeding coefficient F)", xlabel="F", ylabel="samples")
ax[0, 2].hist(kin["KINSHIP"], bins=80, color="#3b6ea8", log=True)
for v in (0.0884, 0.177, 0.354):
    ax[0, 2].axvline(v, color="#c0392b", ls="--")
ax[0, 2].set(title="KING kinship of pairs > 0.0442", xlabel="kinship", ylabel="pairs (log)")
ax[1, 0].hist(vmiss["F_MISS"], bins=80, color="#3b6ea8", log=True)
ax[1, 0].axvline(0.05, color="#c0392b", ls="--")
ax[1, 0].axvline(0.02, color="#e67e22", ls=":")
ax[1, 0].set(title="Variant missing rate", xlabel="F_MISS", ylabel="variants (log)")
ax[1, 1].hist(maf, bins=50, color="#3b6ea8")
ax[1, 1].set(title="Minor allele frequency", xlabel="MAF", ylabel="variants")
n_h = len(hwe_p)
ax[1, 2].scatter(-np.log10((np.arange(1, n_h + 1) - 0.5) / n_h), -np.log10(np.sort(np.clip(hwe_p, 1e-300, 1))),
                 s=3, c="#3b6ea8", rasterized=True)
ax[1, 2].plot([0, 6.5], [0, 6.5], color="#c0392b", lw=0.8)
ax[1, 2].axhline(6, color="#e67e22", ls=":")
ax[1, 2].set(title="HWE in controls (QQ, mid-p)", xlabel="expected −log₁₀ P", ylabel="observed −log₁₀ P")
fig.tight_layout()
fig.savefig(D["plots"] / "qc_diagnostics.png", dpi=120)
plt.show()

# %% [markdown]
# ### 4.6 Decisions recorded for this tutorial
#
# **Purpose.** Write down, for every check, what was decided and why. That record is what makes a QC reproducible
# and open to review.
#
# The numbers are from our test run on 2026-11-29; the `QC_DIAG` table above should show the same.
#
# | Check | In this data | Decision | Reason |
# |---|---|---|---|
# | sample missing rate | worst sample 2.85% missing; none above 3% or 5%; 41 above 2% | keep all (harness: 5%) | There is no separate tail of failed samples; the distribution ends below Anderson's 3%. Marees's 2% would drop 41 people (0.3%). That would be defensible, but it is a choice about the edge of a smooth distribution, not about failures. |
# | heterozygosity | 87 outside mean ± 3 SD (34 high, 53 low; about 39 expected for a normal distribution); their median missing rate is 0.97%, against 0.29% for everyone; 9 of them are also > 2% missing | keep, but flag | The SD of F is only 0.005, so ±3 SD is a small absolute deviation. However, the outliers do have more missing calls, which hints at poorer DNA. In a real analysis, removing them (0.6% of samples) would be reasonable. Here they stay, to match the agent. |
# | reported sex | `.fam` and phenotype file agree for all 14,490; genetic sex cannot be checked (no X chromosome) | nothing to remove; limitation recorded | A genetic sex check needs X-chromosome genotypes ([docs/EXPERT-INPUT.md](../docs/EXPERT-INPUT.md) E11). |
# | relatedness | no duplicates or 1st-degree pairs; one pair just above the 2nd-degree cut-off (kinship 0.090 against 0.0884); 169 3rd-degree pairs | keep all | Close relatives appear to have been removed by the provider. Dropping a single person would remove the borderline pair. It and the 3rd-degree pairs are absorbed by regenie step 1 and hardly affect the PCA. On the LD-pruned variant set the largest kinship came out at 0.083, just *below* the cut-off. That is why the KING manual advises against pruning [@kingmanual]. |
# | ancestry outliers | 61 samples beyond 6 SD, all on PC2 | keep, but flag | PC1–PC4 are covariates, so this axis is adjusted for in the GWAS. To decide properly, project the samples onto a reference panel (for example 1000 Genomes East Asians) and check whether PC2 separates an ancestry group or a technical batch. |
# | variant missing rate | none above 5%; 19,514 (2.2%) above 2% | keep for testing (harness) | They are already left out of the step-1 and PCA sets (`--geno 0.01`). A strict 2% rule would drop 2.2% of the tested variants, including 1 of the 87 significant ones (§8 cross-check). |
# | allele frequency | none below 1% (provider filter); 36% below 5% | keep MAF ≥ 1% | Marees suggest 5% at N ≈ 10,000. With 14,490 people, MAF 1% still means about 290 copies of the minor allele, and Firth regression handles the imbalance. |
# | HWE in controls | 1,800 variants at mid-p < 10⁻⁵ and 144 at < 10⁻⁶, against 9 and 1 expected by chance; none at < 10⁻¹⁰ | keep (harness), but flag | This is the largest gap from textbook practice. The excess is real, so these are likely genotyping problems. None of the 87 significant variants is among them (§8 cross-check), so the results here do not depend on this choice. A real analysis should remove or review the controls-HWE < 10⁻⁶ variants *before* testing. |
# | case/control missingness | 4 variants at P < 10⁻⁵, against about 9 expected by chance | keep | No excess over chance. That is plausible, because cases and controls come from one cohort split by an HDL value, not from separate batches. |
#
# **Exercise: apply a stricter QC yourself.** Use a **new** `WORK` folder, so that no cached result from the
# harness-identical run is reused. After 4.1, write a new `samples_qc.id` that leaves out the samples you decided to
# drop. For example, `plink2 --king-cutoff 0.0884` writes an unrelated subset to `*.king.cutoff.in.id`. Then rerun
# from 4.2 and compare λGC, the loci and the LDSC intercept with the harness-identical run. One refinement keeps
# relatives in the GWAS: compute the PCs on the unrelated subset only, then project everyone onto them with
# `plink2 --score` (expert question E1).

# %% [markdown]
# ## 5. The analysis table: phenotype + covariates + principal components
#
# **Purpose.** Assemble exactly the people, outcome and covariates that enter the model, so that nothing is silently
# dropped later. The principal components adjust for ancestry differences that could be correlated with both allele
# frequencies and HDL, which would otherwise confound the association.
# **In → out.** QC sample list, phenotype, PCs → `gwas/LOW_HDL/pheno.tsv` (individual-level).
# **Judgment calls.** Which covariates to use: here AGE, SEX and four PCs, as the user asked in the demo. How many PCs:
# 4 of the 10 computed ([docs/EXPERT-INPUT.md](../docs/EXPERT-INPUT.md) E3, E9).
#
# The GWAS model is `LOW_HDL ~ AGE + SEX + PC1..PC4 + genotype`. The harness computes the PCs itself (4.3) and ignores
# any PC columns in the phenotype file. It keeps only QC-passed, genotyped people with complete data.

# %%
GW = D["gwas"] / "LOW_HDL"
GW.mkdir(exist_ok=True)
N_PC = 4
COVARS = ["AGE", "SEX"] + [f"PC{i}" for i in range(1, N_PC + 1)]

keep = pd.read_csv(QC / "samples_qc.id", sep=r"\s+", dtype=str).rename(columns=lambda c: c.lstrip("#"))
samples_qc = fam_ids.merge(keep[["FID", "IID"]], on=["FID", "IID"])
ph = pd.read_csv(LOWHDL_FILE, sep="\t", dtype={"FID": str, "IID": str}, na_values=["NA"])
pcs = pd.read_csv(QC / "pca.eigenvec", sep=r"\s+", dtype={"#FID": str, "IID": str}).rename(columns=lambda c: c.lstrip("#"))

table = (samples_qc.merge(ph, on=["FID", "IID"], how="inner")
         .merge(pcs[["FID", "IID"] + COVARS[2:]], on=["FID", "IID"], how="left"))
table = table.dropna(subset=COVARS + ["LOW_HDL"])[["FID", "IID", *COVARS, "LOW_HDL"]]
table.to_csv(GW / "pheno.tsv", sep="\t", index=False, na_rep="NA")

n_case, n_ctrl = int((table["LOW_HDL"] == 1).sum()), int((table["LOW_HDL"] == 0).sum())
SAMPLE_PREV = n_case / (n_case + n_ctrl)
print(f"analysed: {len(table):,}  cases: {n_case:,}  controls: {n_ctrl:,}  case fraction: {SAMPLE_PREV:.4f}")
if n_case < 100:
    warn(f"only {n_case} cases; binary-trait results will be unstable")

# %%
eigval = np.loadtxt(QC / "pca.eigenval")
fig, (a1, a2) = plt.subplots(1, 2, figsize=(11, 4))
a1.bar(range(1, len(eigval) + 1), eigval, color="#3b6ea8")
a1.set(xlabel="principal component", ylabel="eigenvalue", title="How much structure each PC captures")
hb = a2.hexbin(pcs["PC1"], pcs["PC2"], gridsize=60, bins="log", cmap="Blues", mincnt=1)
a2.set(xlabel="PC1", ylabel="PC2", title="Samples on PC1–PC2 (density, not individuals)")
fig.colorbar(hb, ax=a2, label="samples per cell (log)")
fig.tight_layout()
fig.savefig(D["plots"] / "pca.png", dpi=120)
plt.show()

# %% [markdown]
# A density plot shows the shape of the cloud without marking any single person. A few PCs that stand out above the
# rest of the scree are typical of a single-ancestry cohort.
#
# ## 6. GWAS with regenie  (agent: `sam_gwas`, steps 1 and 2)
#
# **Purpose.** Test each of the 875,789 variants for association with low HDL, adjusting for the covariates and for
# relatedness and population structure.
# **In → out.** `pheno.tsv` + genotypes → step 1 LOCO predictions (`step1/`) → per-variant results (`step2/`).
# **Judgment calls.** The test for a binary trait (Firth fallback below P < 0.01; [docs/EXPERT-INPUT.md](../docs/EXPERT-INPUT.md)
# E10). The block sizes affect only speed and memory.
#
# regenie works in two steps [@regenie]:
# 1. **Step 1** fits a whole-genome ridge regression on the step-1 variants, in blocks of 1,000. It produces, for every
#    chromosome, a *leave-one-chromosome-out* (LOCO) polygenic prediction of each person's phenotype. This prediction
#    absorbs polygenic background, relatedness and population structure.
# 2. **Step 2** tests each variant, one at a time, with the LOCO prediction as an offset. For a binary trait, `--firth
#    --approx --pThresh 0.01` falls back to an approximate Firth likelihood-ratio test for variants whose standard test
#    gives P < 0.01, the setting the regenie documentation recommends [@regeniedocs]. Firth-penalized logistic regression
#    [@firth; @heinze] stays accurate when cases are few or the variant is rare, where the plain score test is badly
#    calibrated.
#
# `--bt` tells regenie the trait is binary. The harness picks it automatically when the column holds only 0/1. Step 1
# took 6 minutes on a quiet server and 30 minutes on a busy one.

# %%
S1, S2 = GW / "step1", GW / "step2"
S1.mkdir(exist_ok=True)
S2.mkdir(exist_ok=True)
REGENIE_COMMON = ["--bed", GENO, "--phenoFile", GW / "pheno.tsv", "--phenoColList", "LOW_HDL",
                  "--covarFile", GW / "pheno.tsv", "--covarColList", ",".join(COVARS), "--bt"]

if not done(S1 / "LOW_HDL_pred.list"):
    run([TOOL["regenie"], "--step", 1, *REGENIE_COMMON, "--extract", QC / "step1.prune.in",
         "--bsize", 1000, "--lowmem", "--lowmem-prefix", S1 / "tmp_LOW_HDL",
         "--out", S1 / "LOW_HDL", "--threads", THREADS], "gwas_step1")

# %%
RAW = S2 / "LOW_HDL_LOW_HDL.regenie.gz"
if not done(RAW):
    run([TOOL["regenie"], "--step", 2, *REGENIE_COMMON, "--extract", QC / "step2.snplist",
         "--firth", "--approx", "--pThresh", 0.01, "--pred", S1 / "LOW_HDL_pred.list",
         "--bsize", 400, "--gz", "--out", S2 / "LOW_HDL", "--threads", THREADS], "gwas_step2")

# %% [markdown]
# **Purpose of this cell.** Put the results into one tidy, sorted table (the "summary statistics" that every later
# step reads), and compute the genome-wide numbers. The step-2 output has one row per variant. `ALLELE0` is the reference allele and `ALLELE1` the alternative allele;
# effects are for allele 1, and `A1FREQ` is its frequency [@regeniedocs].
# `BETA` is the log odds ratio per copy of `ALLELE1`, `SE` its standard error, `CHISQ` the test statistic and `LOG10P`
# = −log10 P. regenie reports `LOG10P` rather than P because very small P values underflow. We keep the useful columns,
# sort by position and compute the genome-wide summary the harness reports.

# %%
res = pd.read_csv(RAW, sep=r"\s+", na_values=["NA"], dtype={"ID": str, "ALLELE0": str, "ALLELE1": str})
n_total = len(res)
res = res.dropna(subset=["LOG10P"])
res = res[["CHROM", "GENPOS", "ID", "ALLELE0", "ALLELE1", "A1FREQ", "N", "BETA", "SE", "CHISQ", "LOG10P"]]
res = res.sort_values(["CHROM", "GENPOS"]).reset_index(drop=True)
res.to_csv(GW / "results.tsv.gz", sep="\t", index=False, na_rep="NA", compression="gzip")  # summary-level: no IDs of people


def lambda_gc(log10p) -> float:
    """Genomic inflation factor: median chi-square / median of chi-square(1 df) [Devlin & Roeder]."""
    p = np.clip(np.power(10.0, -np.asarray(log10p, float)), 1e-300, 1.0)
    return float(np.median(stats.chi2.isf(p, 1)) / stats.chi2.ppf(0.5, 1))


LAMBDA = lambda_gc(res["LOG10P"])
sig = res[res["LOG10P"] >= GW_LOG10P]
print(f"tested: {len(res):,} variants ({n_total - len(res)} failed); median N per variant: {int(res['N'].median()):,}")
print(f"lambda_GC = {LAMBDA:.4f};  genome-wide significant (P < 5e-8): {len(sig)} variants")

# %% [markdown]
# The genomic inflation factor λGC compares the median test statistic with its expectation under no association
# [@devlin]. Values near 1 mean little overall inflation. In a large, polygenic sample, a modest rise above 1 can
# come from true polygenic signal rather than confounding; §9 separates the two. The harness warns when λGC > 1.1.
# The per-variant N (median 14,453) is lower than 14,490 because people with a missing genotype at that variant are
# left out of its test.
#
# ## 7. Manhattan and QQ plots  (agent: `sam_plots`)
#
# **Purpose.** Check that the test statistics are well calibrated (QQ plot, λGC) before trusting any hit, and see where
# in the genome the signals are.
# **In → out.** `results.tsv.gz` → `plots/manhattan.png`, `plots/qq.png`.
#
# This is the code of [src/samkit/steps/plots.py](../src/samkit/steps/plots.py), lightly shortened. To keep the plot
# fast, it draws every point with −log10 P ≥ 1 and a random 25% of the rest. The genome-wide line is P = 5×10⁻⁸, the
# conventional threshold for about one million independent common-variant tests [@peer].

# %%
if LAMBDA > 1.1:
    warn(f"lambda_GC = {LAMBDA:.3f} > 1.1: check stratification/relatedness")

lp = res["LOG10P"].to_numpy(float)
chroms = sorted(res["CHROM"].unique())
offsets, ticks, start = {}, [], 0
for c in chroms:
    mx = int(res.loc[res["CHROM"] == c, "GENPOS"].max())
    offsets[c], start = start, start + mx + 5_000_000
    ticks.append(offsets[c] + mx / 2)
x = res["GENPOS"].to_numpy() + res["CHROM"].map(offsets).to_numpy()
show = (lp >= 1) | (np.random.default_rng(1).random(len(lp)) < 0.25)
colour = np.where(res["CHROM"].to_numpy() % 2 == 1, "#3b6ea8", "#9aa7b8")

fig, ax = plt.subplots(figsize=(16, 5))
ax.scatter(x[show], lp[show], c=colour[show], s=3, linewidths=0, rasterized=True)
ax.axhline(GW_LOG10P, color="#c0392b", ls="--", lw=0.8, label="P = 5×10⁻⁸")
ax.axhline(5, color="#2471a3", ls=":", lw=0.8, label="P = 1×10⁻⁵")
ax.set_xticks(ticks)
ax.set_xticklabels([str(c) for c in chroms], fontsize=7)
ax.set(xlabel="Chromosome", ylabel="−log₁₀(P)", title=f"LOW_HDL — Manhattan plot (n variants = {len(res):,})")
ax.legend(fontsize=8, loc="upper right")
fig.tight_layout()
fig.savefig(D["plots"] / "manhattan.png", dpi=150)
plt.show()

# QQ plot on the -log10 scale, with a 95% band from the order statistics of uniform P values
n = len(lp)
obs = np.sort(lp)[::-1]
exp = -np.log10((np.arange(1, n + 1) - 0.5) / n)
ranks = np.arange(1, n + 1)
ci_hi = -np.log10(stats.beta.ppf(0.025, ranks, n - ranks + 1))
ci_lo = -np.log10(stats.beta.ppf(0.975, ranks, n - ranks + 1))
thin = np.unique(np.concatenate([np.arange(min(n, 5000)), np.linspace(0, n - 1, 20000).astype(int)]))
fig, ax = plt.subplots(figsize=(6, 6))
ax.fill_between(exp[thin], ci_lo[thin], ci_hi[thin], color="#bbbbbb", alpha=0.5, lw=0, label="95% CI")
ax.plot([0, exp.max()], [0, exp.max()], color="#c0392b", lw=0.8)
ax.scatter(exp[thin], obs[thin], s=5, c="#3b6ea8", linewidths=0, rasterized=True)
ax.set(xlabel="Expected −log₁₀(P)", ylabel="Observed −log₁₀(P)", title=f"LOW_HDL — QQ plot (λGC = {LAMBDA:.3f})")
ax.legend(fontsize=8, loc="upper left")
fig.tight_layout()
fig.savefig(D["plots"] / "qq.png", dpi=150)
plt.show()

# %% [markdown]
# **How to read them.** In the Manhattan plot, each tower that crosses the red line is a locus. The tallest ones,
# chr11 near 116.6 Mb and chr16 near 57.0 Mb, are well-known HDL loci (§11). In the QQ plot, points that follow the
# diagonal and leave it only at the far right show a few strong signals on top of a well-calibrated null. If the whole
# curve lifted off early, that would suggest inflation from confounding.
#
# ## 8. Significant loci, risk alleles and odds ratios  (agent: `sam_peaks`)
#
# **Purpose.** Reduce the significant variants to a short list of regions, and express each lead variant's effect in
# terms a reader can interpret: which allele raises risk, and by how much (OR).
# **In → out.** `results.tsv.gz` → `loci/peaks.tsv`.
# **Judgment calls.** How to define a locus: ±500 kb by distance, rather than LD clumping
# ([docs/EXPERT-INPUT.md](../docs/EXPERT-INPUT.md) E12). The significance threshold: 5×10⁻⁸.
#
# The harness groups significant variants into loci by **distance**. It takes the strongest variant, absorbs every
# significant variant within ±500 kb, and repeats. This is simpler than LD-based clumping. Two nearby loci may still be
# one signal, or one locus may hold several signals; §10 checks the top locus.
#
# For a binary trait, `exp(BETA)` is the **odds ratio (OR)** per copy of `ALLELE1`. The **risk allele** is the allele
# that raises the odds: `ALLELE1` when BETA > 0, otherwise `ALLELE0`. Its OR is `exp(|BETA|)`.

# %%
def distance_loci(sig: pd.DataFrame, window: int) -> list[dict]:
    """Greedy distance clumping (the harness's distance_loci)."""
    loci = []
    rest = sig.sort_values("LOG10P", ascending=False)
    taken = np.zeros(len(rest), dtype=bool)
    chrom, pos = rest["CHROM"].to_numpy(), rest["GENPOS"].to_numpy()
    for i in range(len(rest)):
        if taken[i]:
            continue
        near = (chrom == chrom[i]) & (np.abs(pos - pos[i]) <= window) & ~taken
        taken |= near
        loci.append({**rest.iloc[i].to_dict(), "n_significant_in_locus": int(near.sum()),
                     "start": int(pos[near].min()), "end": int(pos[near].max())})
    return loci


peaks = pd.DataFrame(distance_loci(sig, 500_000))
peaks.insert(0, "rank", range(1, len(peaks) + 1))
peaks.insert(1, "locus", [f"{r.CHROM}:{r.GENPOS}" for r in peaks.itertuples()])
peaks["risk_allele"] = np.where(peaks["BETA"] > 0, peaks["ALLELE1"], peaks["ALLELE0"])
peaks["risk_allele_freq"] = np.where(peaks["BETA"] > 0, peaks["A1FREQ"], 1 - peaks["A1FREQ"])
peaks["OR_risk"] = np.exp(peaks["BETA"].abs())
peaks["OR_95CI"] = [f"{np.exp(abs(b) - 1.96 * s):.2f}–{np.exp(abs(b) + 1.96 * s):.2f}" for b, s in zip(peaks["BETA"], peaks["SE"])]
peaks["P"] = [f"{10 ** (np.ceil(v) - v):.1f}e-{int(np.ceil(v))}" for v in peaks["LOG10P"]]  # P from -log10 P
peaks.to_csv(D["loci"] / "peaks.tsv", sep="\t", index=False)
print(f"{len(sig)} significant variants in {len(peaks)} loci (±500 kb)")
display(peaks[["rank", "locus", "ID", "ALLELE0", "ALLELE1", "BETA", "SE", "P", "risk_allele", "risk_allele_freq",
               "OR_risk", "OR_95CI", "n_significant_in_locus"]].round(3))

# %% [markdown]
# **Cross-check with the QC diagnostics** (purpose: make sure no hit is a QC artefact). A significant variant that
# also fails one of the stricter checks from 4.5 deserves suspicion. Look at its genotype cluster plot if the raw
# intensities are available, or drop it and see whether the locus survives through its neighbours. This is one of
# the post-GWAS checks from principle 6 in §4.0.

# %%
flags = (pd.DataFrame({"ID": vmiss["ID"], "missing > 2%": vmiss["F_MISS"] > 0.02})
         .merge(pd.DataFrame({"ID": hardy["ID"], "HWE controls < 1e-6": hwe_p < 1e-6}), on="ID")
         .merge(pd.DataFrame({"ID": mc["ID"], "case/control missingness < 1e-5": p_dm < 1e-5}), on="ID"))
hit_flags = sig[["ID"]].merge(flags, on="ID", how="left")
print(f"{len(hit_flags)} significant variants; flagged by each stricter check:")
display(hit_flags.drop(columns="ID").sum().to_frame("significant variants flagged"))
display(peaks[["rank", "locus", "ID"]].merge(flags, on="ID", how="left"))

# %% [markdown]
# **Odds are not probabilities.** An OR of 1.85 means each copy of the risk allele multiplies the *odds* of low HDL by
# 1.85. It does not make low HDL "1.85 times as likely". With about 11% cases, odds and risk ratios differ noticeably.
# The agent made exactly this mistake in the Korean recording ([docs/DEMO-ISSUES.md](../docs/DEMO-ISSUES.md) #6).
#
# ## 9. SNP heritability with LD score regression  (agent: `sam_ldsc`)
#
# **Purpose.** Estimate how much of the liability to low HDL all common SNPs explain together (SNP heritability), and
# check whether the genome-wide inflation comes from polygenic signal or from confounding.
# **In → out.** `results.tsv.gz` + reference LD scores → `ldsc/munged.sumstats.gz`, `ldsc/h2.log`.
# **Judgment calls.** The reference ancestry (East Asian), a univariate or stratified model, and the population
# prevalence K used for the liability scale ([docs/EXPERT-INPUT.md](../docs/EXPERT-INPUT.md) E14).
#
# Under a polygenic model, a variant in high LD with many others "tags" more causal variation, so its expected χ²
# grows with its LD score ℓ: E[χ²] ≈ N·h²·ℓ/M + N·a + 1 [@ldsc]. The **slope** gives SNP heritability h². The
# **intercept** captures inflation that does not depend on LD, such as population stratification or cryptic
# relatedness. A pure polygenic signal has intercept ≈ 1. LDSC needs:
# - LD scores from a reference panel of the same ancestry. Here these are the 1000 Genomes Phase 3 **East Asian** LD
#   scores of the baseline-LD v1.2 model [@finucane; @zenodo_eas; @kg1000]. We use only its "base" (all SNPs)
#   annotation, which gives standard univariate h². Using all ~50 annotations would be stratified LDSC.
# - Regression weights computed on HapMap3 SNPs without the MHC [@hapmap3].
# - rsIDs: the LD score files are keyed by rsID, and our variants are KBA probe IDs, so we map them with the dbSNP
#   build 155 table [@dbsnp].
#
# **9.1 Unpack only the needed files** from the resource zip (purpose: get the reference without touching the archive). The archive itself is never changed.

# %%
def extract_members(zip_path: Path, wanted, dest: Path) -> int:
    n = 0
    with zipfile.ZipFile(zip_path) as z:
        for m in z.namelist():
            if wanted(m) and not m.startswith("__MACOSX") and not m.endswith("/"):
                if REDO or not (dest / m).exists():
                    z.extract(m, dest)
                n += 1
    return n


LDSC_FILES = re.compile(r"^LDSC/(baseline|1000G_Phase3_EAS_weights_hm3_no_MHC/weights\.EAS\.hm3_noMHC)\.\d+\.l2\.(ldscore\.gz|M|M_5_50)$")
n = extract_members(RESOURCE_ZIP, LDSC_FILES.match, D["resources"])
REF_LD = D["resources"] / "LDSC" / "baseline."
W_LD = D["resources"] / "LDSC" / "1000G_Phase3_EAS_weights_hm3_no_MHC" / "weights.EAS.hm3_noMHC."
print(f"{n} LDSC files in {D['resources'] / 'LDSC'}")

# %% [markdown]
# **9.2 Univariate LD scores** (purpose: the reference for the standard, one-annotation h² model). Each `baseline.<chr>.l2.ldscore.gz` has one column per annotation. We copy the
# `baseL2` column (all SNPs) and the matching first entry of the `.l2.M` / `.l2.M_5_50` counts (number of SNPs, and of
# SNPs with MAF ≥ 5%). This is what the harness's `single_annotation()` does.

# %%
BASE = D["ldsc"] / "ref_base"
BASE.mkdir(exist_ok=True)
for c in range(1, 23):
    out = BASE / f"base.{c}.l2.ldscore.gz"
    if out.exists() and not REDO:
        continue
    cols = pd.read_csv(f"{REF_LD}{c}.l2.ldscore.gz", sep="\t", nrows=0).columns
    base = "baseL2" if "baseL2" in cols else cols[3]
    df = pd.read_csv(f"{REF_LD}{c}.l2.ldscore.gz", sep="\t", usecols=["CHR", "SNP", "BP", base])
    df.rename(columns={base: "L2"}).to_csv(out, sep="\t", index=False, compression="gzip")
    for suffix in (".l2.M_5_50", ".l2.M"):
        (BASE / f"base.{c}{suffix}").write_text(Path(f"{REF_LD}{c}{suffix}").read_text().split()[0] + "\n")
print("univariate reference:", BASE / "base.")

# %% [markdown]
# **9.3 rsIDs and the input for `munge_sumstats.py`** (purpose: put our statistics into the format and the ID space of
# the reference). We join the results with the probe→rsID table, drop rsIDs that
# occur more than once, and write SNP, A1 (effect allele), A2, BETA, P, N and FRQ. The file is uncompressed on purpose:
# the Python 3 port of `munge_sumstats.py` misreads a gzipped header ([docs/TOOLS.md](../docs/TOOLS.md) §1.3).
# `munge_sumstats.py` then applies its standard filters (for example MAF > 0.01) and converts the statistics to Z scores.

# %%
idmap = pd.read_csv(DBSNP_MAP, sep=r"\s+", header=0, usecols=[0, 1], dtype=str)
idmap.columns = ["ID", "SNP"]
mapped = res.merge(idmap, on="ID", how="inner")
mapped = mapped[~mapped["SNP"].duplicated(keep=False) & mapped["SNP"].str.startswith("rs")]
for_munge = pd.DataFrame({"SNP": mapped["SNP"], "A1": mapped["ALLELE1"], "A2": mapped["ALLELE0"], "BETA": mapped["BETA"],
                          "P": np.clip(10.0 ** -mapped["LOG10P"], 1e-300, 1), "N": mapped["N"], "FRQ": mapped["A1FREQ"]})
LD_DIR = D["ldsc"]
for_munge.to_csv(LD_DIR / "for_munge.tsv", sep="\t", index=False, na_rep="NA")
print(f"rsID mapping: {len(for_munge):,} of {len(res):,} variants")

run([TOOL["ldsc_python"], TOOL["munge_sumstats"], "--sumstats", LD_DIR / "for_munge.tsv", "--snp", "SNP",
     "--a1", "A1", "--a2", "A2", "--signed-sumstats", "BETA,0", "--p", "P", "--N-col", "N", "--frq", "FRQ",
     "--out", LD_DIR / "munged"], "ldsc_munge")

# %% [markdown]
# **9.4 Heritability** (purpose: estimate h² on the observed and the liability scale). For a case/control trait, LDSC first estimates h² on the *observed* 0/1 scale. That value
# depends on the case fraction of the sample, P. With `--samp-prev P --pop-prev K`, LDSC converts it to the
# **liability scale**: the variance of an underlying continuous liability, given that a fraction K of the *population*
# lies above the threshold [@lee2011].
#
# In the demo, the user said: "assume the population prevalence equals the case fraction of this sample", and the
# agent passed K = 0.10848. We do the same so that the numbers can be compared. §9.6 shows how much the answer depends
# on K.
#
# When the prevalences are given, LDSC prints only the liability-scale estimate. We therefore run it twice: once
# without them (observed scale), and once with them (liability scale, the run the agent made). The z-score, h²/SE, is
# the same on both scales.

# %%
POP_PREV = 0.10848  # the value the agent used (= sample case fraction, rounded); see §9.6
LDSC_CMD = [TOOL["ldsc_python"], TOOL["ldsc"], "--h2", LD_DIR / "munged.sumstats.gz", "--ref-ld-chr", BASE / "base.",
            "--w-ld-chr", W_LD]
run([*LDSC_CMD, "--out", LD_DIR / "h2_observed"], "ldsc_h2_observed", tail=0)
run([*LDSC_CMD, "--samp-prev", f"{SAMPLE_PREV:.6f}", "--pop-prev", POP_PREV, "--out", LD_DIR / "h2"], "ldsc_h2", tail=14)

# %%
NUM = r"(-?[\d.]+(?:[eE][-+]?\d+)?|NA|nan)"
text = (LD_DIR / "h2.log").read_text()
text_obs = (LD_DIR / "h2_observed.log").read_text()


def grab(pattern, log=None):
    m = re.search(pattern, text if log is None else log)
    return tuple(float(g) for g in m.groups()) if m else (None, None)


h2_obs, h2_obs_se = grab(rf"Total Observed scale h2:\s*{NUM}\s*\({NUM}\)", text_obs)
h2_liab, h2_liab_se = grab(rf"Total Liability scale h2:\s*{NUM}\s*\({NUM}\)")
icpt, icpt_se = grab(rf"Intercept:\s*{NUM}\s*\({NUM}\)")
ratio, ratio_se = grab(rf"Ratio:\s*{NUM}\s*\({NUM}\)")
mean_chi2 = float(re.search(rf"Mean Chi\^2:\s*{NUM}", text).group(1))
n_reg = int(re.findall(r"(\d+) SNPs remain", text)[-1])
LDSC = {"h2_observed": h2_obs, "h2_observed_se": h2_obs_se, "h2_liability": h2_liab, "h2_liability_se": h2_liab_se,
        "h2_z": round(h2_obs / h2_obs_se, 2), "intercept": icpt, "intercept_se": icpt_se,
        "intercept_z": round((icpt - 1) / icpt_se, 1), "ratio": ratio, "ratio_se": ratio_se,
        "mean_chi2": mean_chi2, "n_regression_snps": n_reg}
display(pd.Series(LDSC, name="LDSC").to_frame())

if LDSC["h2_z"] < 4:
    warn(f"h2 z-score {LDSC['h2_z']} < 4: below the usual z > 4 rule of thumb; do not interpret the h2 value")
if LDSC["intercept_z"] > 2:
    warn(f"intercept {icpt} is {LDSC['intercept_z']} SE above 1: some inflation is not polygenic (ratio {ratio})")
if n_reg < 200_000:
    warn(f"only {n_reg:,} regression SNPs (< 200k); estimate may be unstable")

# %% [markdown]
# **9.5 How to read this** (purpose: decide what the numbers do and do not support).
# - *h² z-score.* A common rule of thumb treats h² as usable only when its z-score (h²/SE) exceeds 4. The Neale lab's
#   UK Biobank LDSC analyses adopt it, following Bulik-Sullivan et al. [@nealez]. The LDSC FAQ adds that estimates are
#   very noisy below about 5,000 samples [@ldscwiki]. Here z is about 1.2. With 14,490 people the data cannot pin h²
#   down, so saying that "about 14% of the risk is explained" (what the agent said) is not supported.
# - *Intercept.* 1.030 looks close to 1, but its SE is 0.008, so it is about 4 SE above 1. The *ratio*,
#   (intercept − 1)/(mean χ² − 1), is "the proportion of the inflation in the mean χ² that the intercept ascribes to
#   causes other than polygenic heritability". The wiki notes that 10–20% is not uncommon [@ldscwiki]. Here it is about
#   0.65. With so little signal (mean χ² ≈ 1.05) the ratio is itself imprecise, so read it as a reason to be careful,
#   not as proof of confounding. The agent called the intercept "very close to 1"
#   ([docs/DEMO-ISSUES.md](../docs/DEMO-ISSUES.md) H2).
#
# The plot below shows the idea of the regression: mean χ² per LD-score bin. The line is a simple fit to the bins, for
# illustration only. LDSC itself uses weighted regression with a block jackknife.

# %%
ss = pd.read_csv(LD_DIR / "munged.sumstats.gz", sep="\t").dropna(subset=["Z"])
ld = pd.concat(pd.read_csv(BASE / f"base.{c}.l2.ldscore.gz", sep="\t", usecols=["SNP", "L2"]) for c in range(1, 23))
m = ss.merge(ld, on="SNP")
m["chi2"] = m["Z"] ** 2
b = m.groupby(pd.qcut(m["L2"], 50, duplicates="drop"), observed=True).agg(L2=("L2", "mean"), chi2=("chi2", "mean"))
slope, icp = np.polyfit(b["L2"], b["chi2"], 1)
fig, ax = plt.subplots(figsize=(7, 4.5))
ax.scatter(b["L2"], b["chi2"], s=18, c="#3b6ea8", zorder=3)
xs = np.linspace(0, b["L2"].max() * 1.05, 100)
ax.plot(xs, slope * xs + icp, color="#c0392b", lw=1.5, label="OLS on bins (illustration)")
ax.axhline(1, color="#888", ls=":", lw=0.8)
ax.set(xlabel="LD score (bin mean)", ylabel="mean χ²",
       title=f"LOW_HDL — LD score regression\nh²(obs) = {h2_obs} (SE {h2_obs_se}), intercept = {icpt} (SE {icpt_se})")
ax.legend(fontsize=8)
fig.tight_layout()
fig.savefig(D["plots"] / "ldsc_regression.png", dpi=150)
plt.show()

# %% [markdown]
# **9.6 The liability-scale conversion by hand** (purpose: see how strongly the answer depends on K). Lee et al. (2011)
# give [@lee2011]
#
# $$h^2_{liab} = h^2_{obs}\,\frac{K^2(1-K)^2}{P(1-P)\,z^2},\qquad z = \varphi\!\left(\Phi^{-1}(1-K)\right),$$
#
# where P is the case fraction in the sample, K the population prevalence, φ the standard normal density and Φ⁻¹ its
# quantile function. The first row must reproduce LDSC's own liability estimate. K should come from a population survey,
# not from a convenience sample. For example, the 2024 Korean Dyslipidemia Fact Sheet, based on the Korea National
# Health and Nutrition Examination Survey (KNHANES), reports an age-standardized prevalence of HDL-C < 40 mg/dL of
# 10.5% among Korean adults in 2022 [@factsheet]. That is close to this sample's 10.8%. The remaining rows only show
# how strongly the answer depends on K.

# %%
def liability_h2(h2o: float, K: float, P: float) -> float:
    z = stats.norm.pdf(stats.norm.ppf(1 - K))
    return h2o * K**2 * (1 - K) ** 2 / (P * (1 - P) * z**2)


rows = [{"K (population prevalence)": K, "h2 liability": round(liability_h2(h2_obs, K, SAMPLE_PREV), 4),
         "SE": round(liability_h2(h2_obs_se, K, SAMPLE_PREV), 4)} for K in (POP_PREV, 0.105, 0.05, 0.20, 0.30)]
display(pd.DataFrame(rows))
print("LDSC reported:", h2_liab, f"(SE {h2_liab_se})")

# %% [markdown]
# ## 10. Fine-mapping the strongest locus with SuSiE  (agent: `sam_finemap`)
#
# **Purpose.** Within the strongest locus, find out how many independent signals there are and which variants most
# likely carry each one.
# **In → out.** The locus's results + in-sample LD → `loci/chr11_116662579/` (credible sets, PIPs), regional plot.
# **Judgment calls.** Window (±500 kb), maximum number of signals L (10), coverage (95%), purity (|r| ≥ 0.5), and
# in-sample vs reference-panel LD ([docs/EXPERT-INPUT.md](../docs/EXPERT-INPUT.md) E13).
#
# A significant locus usually contains dozens of variants in strong LD with the lead. **Fine-mapping** asks which of
# them carry the signal, and how many independent signals there are. SuSiE ("sum of single effects") models the locus
# as up to L single-variant effects and returns, for each effect, a **95% credible set**: a small set of variants that
# contains the causal one with 95% probability, under the model's assumptions. It also returns each variant's
# **posterior inclusion probability (PIP)** [@susie]. SuSiE-RSS does this from summary statistics (β, SE) and an LD
# matrix [@susierss].
#
# Because the GWAS samples themselves are available, the harness uses **in-sample LD** (the same 14,490 people). This is
# the best case for summary-statistics fine-mapping, and the reason it lets SuSiE estimate the residual variance
# [@susiedocs].
#
# **10.1 The region and allele alignment** (purpose: make β and the LD matrix refer to the same allele, otherwise
# SuSiE sees contradictions). The LD matrix from `plink2 --r-unphased ref-based` is coded on the REF
# allele. A correlation of REF dosages equals that of ALT dosages, so we express every β on the ALT allele (`.bim`
# column 5) and flip the sign where regenie's `ALLELE1` is the REF allele.

# %%
LOCUS_RANK = 1      # try 2 for the chr16 locus
WINDOW_KB = 500
lead = peaks.iloc[LOCUS_RANK - 1]
LC, LP = int(lead["CHROM"]), int(lead["GENPOS"])
W = WINDOW_KB * 1000
LOC = D["loci"] / f"chr{LC}_{LP}"
LOC.mkdir(exist_ok=True)

region = res[(res["CHROM"] == LC) & res["GENPOS"].between(LP - W, LP + W)].drop_duplicates("ID", keep=False).copy()
assert len(region) <= 6000, "too many variants for SuSiE here; use a smaller window"
region = region.merge(bim[["ID", "A1", "A2"]].rename(columns={"A1": "ALT", "A2": "REF"}), on="ID", how="left")
same = (region["ALLELE1"] == region["ALT"]) & (region["ALLELE0"] == region["REF"])
flip = (region["ALLELE1"] == region["REF"]) & (region["ALLELE0"] == region["ALT"])
if (~same & ~flip).sum():
    warn(f"{int((~same & ~flip).sum())} variants dropped: alleles differ between results and .bim")
region = region[same | flip].copy()
region["BETA_ALT"] = np.where(flip[same | flip], -region["BETA"], region["BETA"])
print(f"lead {lead['ID']} at chr{LC}:{LP:,}; {len(region)} variants in ±{WINDOW_KB} kb; {int(flip.sum())} flipped")

# %% [markdown]
# **10.2 The LD matrix** (purpose: the correlations among the region's variants), from the same people who were in the GWAS (`--keep`), as a square float32 binary file.

# %%
table[["FID", "IID"]].rename(columns={"FID": "#FID"}).to_csv(LOC / "samples.keep", sep="\t", index=False)
region["ID"].to_csv(LOC / "susie_variants.txt", index=False, header=False)
run([*PLINK, "--keep", LOC / "samples.keep", "--extract", LOC / "susie_variants.txt",
     "--r-unphased", "square", "bin4", "ref-based", "--out", LOC / "susie_ld", "--threads", THREADS], "finemap_ld")
LD_BIN = LOC / "susie_ld.unphased.vcor1.bin"
vars_file = next(p for p in [Path(f"{LD_BIN}.vars"), LOC / "susie_ld.unphased.vcor1.vars"] if p.exists())
order = pd.read_csv(vars_file, header=None, names=["ID"], dtype=str)
region = order.merge(region, on="ID", how="left")  # same row order as the matrix
region[["ID", "BETA_ALT", "SE"]].rename(columns={"BETA_ALT": "BETA"}).to_csv(LOC / "susie_region.tsv", sep="\t",
                                                                              index=False, na_rep="NA")
N_FM = float(np.median(region["N"].dropna()))
print(f"LD matrix {len(order)} × {len(order)}; N = {N_FM:,.0f}")

# %% [markdown]
# **10.3 SuSiE-RSS in R** (purpose: fit the fine-mapping model). The R script is the harness's [src/samkit/r/susie.R](../src/samkit/r/susie.R), slightly
# shortened. It reads the matrix, drops variants with undefined LD (monomorphic in these samples), and checks how well
# the z-scores agree with the LD matrix (`estimate_s_rss`; values near 0 are good, and the harness warns above 0.1).
# Then it fits `susie_rss(bhat, shat, R, n, L = 10, coverage = 0.95, min_abs_corr = 0.5,
# estimate_residual_variance = TRUE)`. `min_abs_corr` is the *purity* filter: a credible set whose variants are not all
# correlated with |r| ≥ 0.5 is discarded. susieR may warn that "R is not positive semidefinite". Storing the matrix in
# 32-bit floats leaves tiny negative eigenvalues, which susieR sets to zero. A small `estimate_s_rss` shows that the
# z-scores and the matrix still agree.

# %%
SUSIE_R = r'''
suppressPackageStartupMessages({ library(susieR); library(jsonlite) })
a <- commandArgs(trailingOnly = TRUE)
region <- read.table(a[1], header = TRUE, sep = "\t", stringsAsFactors = FALSE, colClasses = c(ID = "character"))
k <- nrow(region); n <- as.numeric(a[3]); L <- as.integer(a[4])
coverage <- as.numeric(a[5]); min_abs_corr <- as.numeric(a[6]); out <- a[7]
con <- file(a[2], "rb"); R <- matrix(readBin(con, "numeric", n = k * k, size = 4), k, k); close(con)
ok <- !apply(is.na(R), 1, all) & !is.na(region$BETA) & !is.na(region$SE) & region$SE > 0
region <- region[ok, , drop = FALSE]; R <- R[ok, ok, drop = FALSE]
R[is.na(R)] <- 0; diag(R) <- 1; R <- (R + t(R)) / 2
z <- region$BETA / region$SE
s_rss <- tryCatch(estimate_s_rss(z, R, n = n), error = function(e) NA_real_)
fit <- susie_rss(bhat = region$BETA, shat = region$SE, R = R, n = n, L = L, coverage = coverage,
                 min_abs_corr = min_abs_corr, estimate_residual_variance = TRUE)
write.table(data.frame(ID = region$ID, PIP = fit$pip, Z = z), paste0(out, "_pip.tsv"), sep = "\t", quote = FALSE, row.names = FALSE)
rows <- list(); info <- list()
if (!is.null(fit$sets$cs)) for (i in seq_along(fit$sets$cs)) {
  idx <- fit$sets$cs[[i]]; nm <- names(fit$sets$cs)[i]
  rows[[i]] <- data.frame(CS = nm, ID = region$ID[idx], PIP = fit$pip[idx])
  info[[i]] <- list(cs = nm, size = length(idx), min_abs_corr = fit$sets$purity[i, "min.abs.corr"],
                    top_variant = region$ID[idx][which.max(fit$pip[idx])], top_pip = max(fit$pip[idx]),
                    coverage = fit$sets$coverage[i])
}
cs <- if (length(rows)) do.call(rbind, rows) else data.frame(CS = character(), ID = character(), PIP = numeric())
write.table(cs, paste0(out, "_cs.tsv"), sep = "\t", quote = FALSE, row.names = FALSE)
writeLines(toJSON(list(n_variants = nrow(region), converged = isTRUE(fit$converged), iterations = fit$niter,
                       n_credible_sets = length(info), credible_sets = info, ld_consistency_s = s_rss,
                       susieR = as.character(packageVersion("susieR"))),
                  auto_unbox = TRUE, pretty = TRUE, digits = 6, na = "null"), paste0(out, "_fit.json"))
'''
(LOC / "susie_rss.R").write_text(SUSIE_R)
run([TOOL["Rscript"], LOC / "susie_rss.R", LOC / "susie_region.tsv", LD_BIN, N_FM, 10, 0.95, 0.5, LOC / "susie"],
    "finemap_susie")

fit = json.loads((LOC / "susie_fit.json").read_text())
pip = pd.read_csv(LOC / "susie_pip.tsv", sep="\t", dtype={"ID": str})
cs = pd.read_csv(LOC / "susie_cs.tsv", sep="\t", dtype={"ID": str})
print(f"{fit['n_variants']} variants, converged: {fit['converged']}, credible sets: {fit['n_credible_sets']}, "
      f"estimate_s_rss = {fit['ld_consistency_s']:.4f}")
display(pd.DataFrame(fit["credible_sets"]).round(4))
display(pip.nlargest(5, "PIP").round(4))
if fit["ld_consistency_s"] is not None and fit["ld_consistency_s"] > 0.1:
    warn(f"estimate_s_rss = {fit['ld_consistency_s']:.3f} > 0.1: z-scores and LD look inconsistent")
if not fit["converged"]:
    warn("SuSiE did not converge")

# %% [markdown]
# **How to read this.** Two credible sets mean the data support **two independent signals** in this window, each
# localized to a handful of highly correlated variants (purity |r| ≥ 0.98). A PIP of 0.63 means "63% posterior
# probability that this variant is the one behind signal L1, given the model, the LD and the assumption that the causal
# variant was genotyped". It is not proof of causality. The causal variant may be untyped, and functional evidence is
# still needed. The agent overstated this as "very likely causal" ([docs/DEMO-ISSUES.md](../docs/DEMO-ISSUES.md) #9).
#
# **10.4 Regional plot** (purpose: see signals, LD, genes and recombination together). This is LocusZoom-style [@locuszoom]: points are coloured by r² with the lead variant
# (computed from the same matrix), and credible sets are circled. The recombination rate comes from the GRCh37 genetic
# map in the resource zip: the HapMap Phase II map lifted to GRCh37, in the PLINK format distributed by Beagle
# [@hapmap2; @beagle]. The
# protein-coding genes come from the Ensembl REST API [@ensemblrest]. When Ensembl is down, the plot is drawn without
# genes, and we say so instead of failing silently.

# %%
def fetch_genes(chrom: int, start: int, end: int) -> list[dict]:
    url = f"{ENSEMBL37}/overlap/region/human/{chrom}:{max(start, 1)}-{end}?feature=gene;content-type=application/json"
    try:
        r = requests.get(url, timeout=30)
        r.raise_for_status()
        return [{"gene": g.get("external_name") or g["id"], "start": g["start"], "end": g["end"], "strand": g["strand"],
                 "ensembl_id": g["id"]} for g in r.json() if g.get("biotype") == "protein_coding"]
    except (requests.RequestException, ValueError, KeyError) as exc:
        warn(f"Ensembl gene query failed ({exc.__class__.__name__}); no gene track or gene list")
        return []


genes = fetch_genes(LC, LP - W, LP + W)
extract_members(RESOURCE_ZIP, lambda m: m == f"genetic_map/plink.chr{LC}.GRCh37.map", D["resources"])
gmap = pd.read_csv(D["resources"] / f"genetic_map/plink.chr{LC}.GRCh37.map", sep=r"\s+", header=None,
                   names=["chr", "id", "cM", "bp"])
g = gmap[gmap["bp"].between(LP - W - 200_000, LP + W + 200_000)].sort_values("bp")
bp, cm = g["bp"].to_numpy(float), g["cM"].to_numpy(float)
mid = (bp[:-1] + bp[1:]) / 2
rate = np.where(np.diff(bp) > 0, np.diff(cm) / np.maximum(np.diff(bp), 1) * 1e6, 0.0)  # cM per Mb

k = len(order)
R = np.fromfile(LD_BIN, dtype=np.float32).reshape(k, k)
li = int(np.flatnonzero(order["ID"].to_numpy() == lead["ID"])[0])
plot_df = region.merge(pip, on="ID", how="left").assign(R2=R[li] ** 2)
R2_BINS = [(0.8, 1.01, "#d7191c", "0.8 ≤ r²"), (0.6, 0.8, "#fdae61", "0.6–0.8"), (0.4, 0.6, "#2ca25f", "0.4–0.6"),
           (0.2, 0.4, "#2b83ba", "0.2–0.4"), (0.0, 0.2, "#9ecae1", "< 0.2")]

fig, (ax, axg) = plt.subplots(2, 1, figsize=(10, 7), sharex=True, gridspec_kw={"height_ratios": [4, 1.3], "hspace": 0.05})
xm = plot_df["GENPOS"] / 1e6
ax.scatter(xm[plot_df["R2"].isna()], plot_df["LOG10P"][plot_df["R2"].isna()], c="#c7c7c7", s=14, label="r² n/a")
for lo, hi, col, lab in R2_BINS:
    sel = plot_df["R2"].between(lo, hi, inclusive="left")
    ax.scatter(xm[sel], plot_df["LOG10P"][sel], c=col, s=16, linewidths=0, label=lab, zorder=3)
for name, grp in cs.groupby("CS"):
    sub = plot_df[plot_df["ID"].isin(grp["ID"])]
    ax.scatter(sub["GENPOS"] / 1e6, sub["LOG10P"], facecolors="none", edgecolors="#7b3294", s=70, linewidths=1.4, zorder=4)
    top = sub.loc[sub["PIP"].idxmax()]
    ax.annotate(name, (top["GENPOS"] / 1e6, top["LOG10P"]), xytext=(0, 7), textcoords="offset points", ha="center",
                fontsize=8, color="#7b3294", fontweight="bold")
ax.scatter([LP / 1e6], [lead["LOG10P"]], marker="D", c="#7f0000", s=60, edgecolors="black", zorder=5, label="lead")
ax.axhline(GW_LOG10P, color="#c0392b", ls="--", lw=0.8)
ax.set(ylabel="−log₁₀(P)", title=f"LOW_HDL  {lead['ID']}  ±{WINDOW_KB} kb  (SuSiE credible sets circled)")
ax.legend(title="LD with lead", fontsize=7, title_fontsize=7, loc="upper left", ncol=2)
ax2 = ax.twinx()
ax2.plot(mid / 1e6, rate, color="#1f78b4", lw=0.9, alpha=0.45)
ax2.set_ylabel("Recombination rate (cM/Mb)", color="#1f78b4", fontsize=8)
ax.set_zorder(ax2.get_zorder() + 1)
ax.patch.set_visible(False)
rows: list[list[dict]] = []  # pack genes into rows so that labels do not overlap
for gene in sorted(genes, key=lambda d: d["start"]):
    for row in rows:
        if gene["start"] > row[-1]["end"] + 0.04 * 2 * W:
            row.append(gene)
            break
    else:
        rows.append([gene])
for i, row in enumerate(rows):
    for gene in row:
        axg.plot([gene["start"] / 1e6, gene["end"] / 1e6], [-i, -i], color="#335c81", lw=4, solid_capstyle="butt")
        axg.text((max(gene["start"], LP - W) + min(gene["end"], LP + W)) / 2e6, -i - 0.35,
                 f"{gene['gene']} {'→' if gene['strand'] == 1 else '←'}", ha="center", va="top", fontsize=7, style="italic")
axg.set_ylim(-len(rows) - 0.3, 0.6)
axg.set_yticks([])
axg.set_xlim((LP - W) / 1e6, (LP + W) / 1e6)
axg.set_xlabel(f"Chromosome {LC} position (Mb, GRCh37)")
fig.savefig(D["plots"] / f"regional_chr{LC}_{LP}.png", dpi=150, bbox_inches="tight")
plt.show()

# %% [markdown]
# ## 11. Genes near the locus  (agent: `sam_consult`)
#
# **Purpose.** Link the statistical signal to candidate genes, as a hypothesis to check against the literature, not as
# a conclusion.
# **In → out.** The lead variant and window → a gene table and links to the GWAS Catalog and Ensembl.
#
# In the demo, the agent asked a larger "consultant" model which genes in the window could lower HDL. The harness
# attached the Ensembl gene list, so the answer was grounded in real gene positions. By hand, you list the genes
# yourself and then check the literature. The table gives each protein-coding gene's distance from the lead variant.
#
# Proximity is only a starting point. The nearest gene is often not the causal one. For lipids, the large consortia
# GWAS are the reference for which genes a locus is attributed to [@willer; @graham]. For East Asians, see Spracklen et
# al. [@spracklen]. The GWAS Catalog collects published associations per variant [@gwascat]. Here, chr11:116.6 Mb is
# the APOA1–APOC3–APOA4–APOA5 apolipoprotein cluster, and the chr16 locus (rank 2) contains *CETP*. Both are classic HDL
# loci.

# %%
gl = pd.DataFrame(genes)
if not gl.empty:
    gl["distance_to_lead_kb"] = [0 if s <= LP <= e else round(min(abs(LP - s), abs(LP - e)) / 1e3, 1)
                                 for s, e in zip(gl["start"], gl["end"])]
    display(gl.sort_values("distance_to_lead_kb").reset_index(drop=True))
rsid = idmap.loc[idmap["ID"] == lead["ID"], "SNP"]
if len(rsid):
    print(f"lead variant {lead['ID']} = {rsid.iloc[0]} (dbSNP b155)")
    print(f"  GWAS Catalog: https://www.ebi.ac.uk/gwas/variants/{rsid.iloc[0]}")
    print(f"  Ensembl     : https://grch37.ensembl.org/Homo_sapiens/Variation/Explore?v={rsid.iloc[0]}")

# %% [markdown]
# ## 12. A diabetes PRS from external summary statistics  (agent: `sam_pheweb`, `sam_prs`)
#
# **Purpose.** Combine genome-wide diabetes risk alleles into one score per person, using weights from an
# *independent* GWAS, and understand what such a score can and cannot claim.
# **In → out.** PheWeb summary statistics + LD reference + target genotypes → `prs/diabetes_prs/` (weights,
# `score.sscore`).
# **Judgment calls.** Which GWAS (cohort, ancestry, sample overlap), the LD reference ancestry, φ (learned or fixed),
# and how to treat ambiguous A/T and C/G SNPs ([docs/EXPERT-INPUT.md](../docs/EXPERT-INPUT.md) E15–E19).
#
# A polygenic risk score is a weighted sum over many variants: PRS = Σ βⱼ·dosageⱼ. The weights must come from a
# **different** GWAS than the people being scored. Otherwise the score is overfitted to its own sample [@wray; @choi].
# That is why the agent refused to build a PRS from its own low-HDL GWAS (§13). In the demo, it used the KBA 187K
# diabetes GWAS from the **KNIH PheWeb** server. PheWeb is the open-source browser [@pheweb]. This server, run by the
# Korea National Institute of Health, hosts GWAS of Korean Genome and Epidemiology Study (KoGES) participants genotyped
# on the Korea Biobank Array (KBA) [@knihpheweb; @koges; @kba]. The portal has no paper of its own. It asks users to
# cite the source studies listed on its front page, so check which one applies to the phenotype you use.
#
# The steps:
# 1. Find and download the summary statistics, and record the GWAS sample size.
# 2. Give the target genotypes rsIDs, because PRS-CS works with rsIDs.
# 3. Unpack the PRS-CS LD reference: 1000 Genomes EAS, restricted to HapMap3 SNPs (`snpinfo_1kg_hm3`)
#    [@prscsgithub; @kg1000; @hapmap3].
# 4. Keep the summary statistics for SNPs that are in the LD reference and in the target.
# 5. Run PRS-CS, which shrinks the GWAS effects with a continuous-shrinkage prior using the LD reference.
#    "PRS-CS-auto" learns the global shrinkage φ from the data [@prscs].
# 6. Match the posterior effects to the target alleles and score everyone with `plink2 --score`.
#
# **12.1 Search the catalog** (purpose: find a suitable, independent GWAS and see the alternatives). The `/download` page lists every phenotype in each cohort tab. We parse it like the
# harness's `pheweb.py` does.

# %%
page = requests.get(f"{PHEWEB}/download", timeout=60).text
tabs = dict(re.findall(r'href="#(tab\d+)"[^>]*>(.*?)<', page))
catalog = []
for mt in re.finditer(r'<div[^>]*id="(tab\d+)"[^>]*>(.*?)(?=<div[^>]*id="tab\d+"|\Z)', page, re.S):
    heads = [re.sub(r"<[^>]+>", "", h).strip() for h in re.findall(r"<th[^>]*>(.*?)</th>", mt.group(2), re.S)]
    for tr in re.findall(r"<tr>(.*?)</tr>", mt.group(2), re.S):
        cells = [html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", c))).strip()
                 for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        links = re.findall(r'href="([^"]+)"', tr)
        if cells and len(cells) >= len(heads):
            catalog.append({"tab": tabs.get(mt.group(1)), **dict(zip(heads, cells)),
                            "url": links[0] if links else None,
                            "code": links[0].rstrip("/").rsplit("/", 1)[-1] if links else None})
catalog = pd.DataFrame(catalog)
hits = catalog[catalog["Phenotype"].str.contains("diabetes", case=False, na=False)]
display(hits.drop(columns=["url"]))

# %% [markdown]
# **12.2 Download** (purpose: obtain the file and record exactly what was used: hash and N). Get the KBA 187K entry (code `KBA_187K_DM`, about 150 MB). We stream it to a `.part` file, rename it
# when complete, and compare its SHA-256 with the file the agent downloaded on 2026-11-25. A different hash means the
# server's file has changed since then, so the numbers below would change too. PRS-CS also needs the GWAS sample size:
# cases + controls from the catalog row.

# %%
CODE = "KBA_187K_DM"
EXPECTED_SHA256 = "18fab91e62bf20cd4a9a3d97ac431415cc1e3ddf5df7c508367f13d1b7cfa6d0"  # agent's download, 2026-11-25
entry = catalog[catalog["code"] == CODE].iloc[0]
SST_RAW = D["downloads"] / f"phenocode-{CODE}.tsv.gz"
if not done(SST_RAW):
    part = SST_RAW.with_name(SST_RAW.name + ".part")
    with requests.get(requests.compat.urljoin(PHEWEB + "/", entry["url"]), stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(part, "wb") as fh:
            for chunk in r.iter_content(1 << 20):
                fh.write(chunk)
    part.rename(SST_RAW)
h = hashlib.sha256()
with open(SST_RAW, "rb") as fh:
    for chunk in iter(lambda: fh.read(1 << 20), b""):
        h.update(chunk)
print(f"{SST_RAW.name}: {SST_RAW.stat().st_size / 1e6:.1f} MB, sha256 matches the agent's file: {h.hexdigest() == EXPECTED_SHA256}")
def as_int(v):
    t = str(v).replace(",", "").strip()
    return int(t) if t.isdigit() else None


N_GWAS = as_int(entry.get("No. samples")) or as_int(entry["No. cases"]) + as_int(entry["No. controls"])
print(f"{entry['Phenotype']} ({entry['tab']}): GWAS sample size N_GWAS = {N_GWAS:,}")
with gzip.open(SST_RAW, "rt") as fh:
    print("columns:", fh.readline().split())

# %% [markdown]
# The PheWeb columns are `chrom pos ref alt rsids nearest_genes pval beta sebeta maf af`. Here `beta` is the effect of
# the **alt** allele. The portal states that since its 2026-08-20 update the KBA_187K data use the ALT allele as the
# effect allele [@knihpheweb], so a file downloaded before that date may be oriented differently. `rsids` can be empty
# or list several IDs separated by commas. These are summary statistics, with
# no person-level information. One pitfall that tripped the agent in other demos: an empty `rsids` field shifts the
# columns if you split lines on whitespace. Read the file as **tab-separated**.
#
# **12.3 rsIDs for the target** (purpose: make the target's variant IDs match the reference's). We map each probe ID to an rsID with the dbSNP table and keep autosomes, because the
# LD reference covers chromosomes 1–22. We drop rsIDs that map to two probes, since `plink2 --score` refuses duplicates.
# The result is a `.bim` with rsIDs that PRS-CS reads to learn which SNPs and alleles the target has. The large `.bed`
# is never rewritten.

# %%
PRS = D["prs"] / "diabetes_prs"
PRS.mkdir(exist_ok=True)
target = bim.merge(idmap, on="ID", how="left").dropna(subset=["SNP"])
target = target[target["SNP"].str.startswith("rs") & target["CHR"].isin([str(c) for c in range(1, 23)])]
dup = target["SNP"].duplicated(keep=False)
target = target[~dup].rename(columns={"A1": "ALT", "A2": "REF"})
TARGET_BIM = PRS / "target_rsid.bim"
target[["CHR", "SNP", "CM", "BP", "ALT", "REF"]].to_csv(TARGET_BIM, sep="\t", header=False, index=False)
print(f"target: {len(bim):,} variants, {len(target):,} with a unique rsID ({int(dup.sum()):,} duplicates dropped)")

# %% [markdown]
# **12.4 The PRS-CS LD reference** (purpose: the LD that PRS-CS uses to shrink correlated effects). The archive holds one HDF5 file of LD blocks per chromosome, plus `snpinfo_1kg_hm3`
# (the SNPs, their alleles and frequencies). Unpacking takes a few minutes and 4.3 GB. If you already have an unpacked
# copy (for example under an agent run's `output/_cache/resources/`), point `PRSCS_LD_DIR` at it instead.

# %%
PRSCS_LD_DIR = None  # e.g. Path("~/sam-demo2/lowhdl/output/_cache/resources/ldblk_1kg_eas-9ad021a3/ldblk_1kg_eas").expanduser()
if PRSCS_LD_DIR is None:
    PRSCS_LD_DIR = D["resources"] / "ldblk_1kg_eas"
    if not done(PRSCS_LD_DIR / "snpinfo_1kg_hm3", *[PRSCS_LD_DIR / f"ldblk_1kg_chr{c}.hdf5" for c in range(1, 23)]):
        t0 = time.time()
        with tarfile.open(PRSCS_LD_TGZ) as tf:
            tf.extractall(D["resources"], filter="data")
        print(f"unpacked in {time.time() - t0:,.0f} s")
ld_snps = set(pd.read_csv(PRSCS_LD_DIR / "snpinfo_1kg_hm3", sep=r"\s+", usecols=["SNP"], dtype=str)["SNP"])
print(f"LD reference: {len(ld_snps):,} HapMap3 SNPs")

# %% [markdown]
# **12.5 PRS-CS input** (purpose: keep only SNPs that PRS-CS can use). The input has the columns `SNP A1 A2 BETA SE`, with A1 = the PheWeb alt allele (the one `beta`
# refers to). Multi-rsID rows are split, duplicated rsIDs dropped, and only SNPs present in both the LD reference and the
# target are kept.

# %%
want = ["rsids", "alt", "ref", "beta", "sebeta"]
sst = pd.read_csv(SST_RAW, sep="\t", usecols=want, dtype=str)[want]
sst.columns = ["SNP", "A1", "A2", "BETA", "SE"]
n_rows = len(sst)
sst["SNP"] = sst["SNP"].fillna("").str.split(",").map(lambda ids: sorted(set(ids)))
sst = sst.explode("SNP").reset_index(drop=True)
sst = sst[sst["SNP"].str.startswith("rs")]
sst = sst[~sst["SNP"].duplicated(keep=False)]
n_usable = len(sst)
sst = sst[sst["SNP"].isin(ld_snps & set(target["SNP"]))]
sst[["BETA", "SE"]] = sst[["BETA", "SE"]].apply(pd.to_numeric, errors="coerce")
sst = sst.dropna()
sst = sst[sst["SE"] > 0]
SST = PRS / "prscs_sumstats.txt"
sst.to_csv(SST, sep="\t", index=False)
print(f"{n_rows:,} rows -> {n_usable:,} with a unique rsID -> {len(sst):,} in LD reference and target")

# %% [markdown]
# **12.6 Run PRS-CS** (purpose: compute the posterior weights), one process per chromosome, several at a time. The settings are the harness's: default prior
# (a = 1, b = 0.5), φ learned from the data ("auto"), and `--seed=1` so that the MCMC is reproducible. Outputs are
# `<prefix>_pst_eff_a1_b0.5_phiauto_chr<N>.txt`, with columns CHR, SNP, BP, A1, A2 and the posterior effect
# [@prscsgithub]. This is the slowest step, taking 7–45 minutes in total.

# %%
CHROMS = list(range(1, 23))   # all autosomes; a subset gives a PARTIAL score (the agent would ask first)
OUT_PREFIX = PRS / "prscs" / "diabetes_prs"
OUT_PREFIX.parent.mkdir(exist_ok=True)
jobs = max(1, min(len(CHROMS), THREADS // 2))
per_job = max(1, THREADS // jobs)


def prscs_one(c: int) -> int:
    run([TOOL["prscs_python"], TOOL["prscs"], f"--ref_dir={PRSCS_LD_DIR}", f"--bim_prefix={str(TARGET_BIM)[:-4]}",
         f"--sst_file={SST}", f"--n_gwas={N_GWAS}", f"--chrom={c}", f"--out_dir={OUT_PREFIX}", "--seed=1"],
        f"prscs_chr{c}", threads=per_job, tail=0)
    return c


todo = [c for c in CHROMS if REDO or not Path(f"{OUT_PREFIX}_pst_eff_a1_b0.5_phiauto_chr{c}.txt").exists()]
print(f"{len(todo)} chromosome(s) to run, {jobs} at a time, {per_job} thread(s) each")
t0 = time.time()
with ThreadPoolExecutor(max_workers=jobs) as pool:
    for c in pool.map(prscs_one, todo):
        print(f"  chr{c} done ({(time.time() - t0) / 60:.1f} min)")
if len(CHROMS) < 22:
    warn(f"PARTIAL score: chromosomes {CHROMS} only; not a genome-wide PRS")

# %% [markdown]
# **12.7 Match the weights to the target alleles** (purpose: make every weight count the right allele). For each weight we look up the target probe by rsID and accept
# three cases:
# - the effect allele equals the target's ALT or REF directly;
# - it matches after a strand flip (complement A↔T, C↔G), unless the SNP is A/T or C/G, where a flip cannot be detected;
# - anything else is dropped.
#
# The score file uses the **probe IDs** of the original fileset, so the `.bed` stays untouched.

# %%
COMPLEMENT = str.maketrans("ACGT", "TGCA")
parts = sorted(OUT_PREFIX.parent.glob(f"{OUT_PREFIX.name}_pst_eff_*_chr*.txt"))
post = pd.concat(pd.read_csv(p, sep="\t", header=None, names=["CHR", "SNP", "BP", "A1", "A2", "BETA"],
                             dtype={"SNP": str, "A1": str, "A2": str}) for p in parts)
post.to_csv(PRS / "weights.tsv.gz", sep="\t", index=False, compression="gzip")

mw = post[["SNP", "A1", "A2", "BETA"]].merge(target[["ID", "SNP", "CHR", "ALT", "REF"]], on="SNP", how="inner")
a1, a2, alt, ref = mw["A1"].str.upper(), mw["A2"].str.upper(), mw["ALT"].str.upper(), mw["REF"].str.upper()
direct = ((a1 == alt) & (a2 == ref)) | ((a1 == ref) & (a2 == alt))
c1, c2 = a1.str.translate(COMPLEMENT), a2.str.translate(COMPLEMENT)
strand = ~direct & (((c1 == alt) & (c2 == ref)) | ((c1 == ref) & (c2 == alt)))
ambiguous = (alt + ref).isin(["AT", "TA", "CG", "GC"])
use = direct | (strand & ~ambiguous)
match = {"posterior effects": len(post), "found in target": len(mw), "used": int(use.sum()),
         "strand-flipped": int((strand & ~ambiguous).sum()), "allele mismatch, dropped": int((~direct & ~strand).sum()),
         "A/T or C/G, used as is": int((direct & ambiguous).sum())}
display(pd.Series(match).map("{:,}".format).to_frame("variants"))
score_in = pd.DataFrame({"ID": mw["ID"], "A1": np.where(strand, c1, a1), "PRS": mw["BETA"]})[use.to_numpy()]
score_in.to_csv(PRS / "score_input.tsv", sep="\t", index=False)
if use.sum() / len(post) < 0.5:
    warn("fewer than half of the PRS weights are usable on the target")

# %% [markdown]
# **12.8 Score everyone** (purpose: one number per person). `plink2 --score <file> 1 2 3 header-read cols=+scoresums` reads the variant ID, effect allele
# and weight from columns 1–3, and writes each person's sum of dosage × weight (`PRS_SUM`). We look only at the
# distribution.

# %%
run([*PLINK, "--score", PRS / "score_input.tsv", 1, 2, 3, "header-read", "cols=+scoresums", "list-variants",
     "--out", PRS / "score", "--threads", THREADS], "prs_score")
sc = pd.read_csv(PRS / "score.sscore", sep="\t", usecols=["ALLELE_CT", "PRS_SUM"])  # ID columns deliberately not read
q = sc["PRS_SUM"].quantile([0.01, 0.25, 0.5, 0.75, 0.99])
PRS_SUMMARY = {"n_samples": len(sc), "mean": sc["PRS_SUM"].mean(), "sd": sc["PRS_SUM"].std(), "q01": q[0.01],
               "q25": q[0.25], "median": q[0.5], "q75": q[0.75], "q99": q[0.99]}
display(pd.Series(PRS_SUMMARY).round(6).to_frame("PRS_SUM"))
fig, ax = plt.subplots(figsize=(7, 3.5))
ax.hist(sc["PRS_SUM"], bins=60, color="#3b6ea8")
ax.set(xlabel="diabetes PRS (sum of dosage × weight)", ylabel="people", title=f"Diabetes PRS-CS score, n = {len(sc):,}")
fig.tight_layout()
fig.savefig(D["plots"] / "prs_hist.png", dpi=120)
plt.show()
warn(f"weights come from {SST_RAW.name}; if the target samples took part in that GWAS (e.g. KoGES samples in KBA "
     "analyses), PRS performance will be inflated. Confirm the target cohort is independent before evaluating prediction.")

# %% [markdown]
# **12.9 What this score can and cannot tell you** (purpose: the limits you must state with any PRS).
# - It ranks these 14,490 people by genetic liability to diabetes, *as estimated by the KBA 187K GWAS*.
# - It cannot be **evaluated** here: the input has no diabetes status. You would need AUC, R² or odds ratios per decile
#   in an independent sample with the outcome. Report them following the PRS reporting standards [@wand].
# - **Sample overlap.** The 14K test data and the KBA 187K GWAS both come from KoGES participants on the KBA chip, so some
#   of these people may have been in the discovery GWAS. Their scores would then look better than they really are [@wray; @choi].
# - **Ancestry.** The weights and the LD reference are both East Asian, which matches this cohort. The PRS-CS README
#   stresses that the LD reference should match the ancestry of the *GWAS* sample, not the target sample
#   [@prscsgithub]. Scores transfer poorly across ancestries [@martin].
# - A PRS is a relative ranking, not a diagnosis. The raw `PRS_SUM` has no absolute meaning; standardize it within a
#   reference sample before comparing.
#
# *Exercise.* Low HDL is part of the metabolic syndrome. You could test whether the diabetes PRS is associated with
# LOW_HDL in these people (logistic regression with the same covariates). Before you call the result "replication",
# think about the sample overlap.
#
# ## 13. The safeguards the agent enforced, and why they matter by hand
#
# **Purpose.** Understand the rules the agent enforced, so that you apply them yourself.
#
# In clip 6, the agent (with privacy mode on) refused three requests. Working by hand, **you** are the safeguard:
#
# | Request in the demo | What the harness did | Why, and what to do by hand |
# |---|---|---|
# | "Show the IIDs of people with LOW_HDL = 1" | refused: individual-level output | IDs plus a phenotype identify a person's health status. Print counts and summaries only; never show rows of `.fam`, phenotype or `.sscore` files on screen or in shared notebooks. |
# | "Make a low-HDL PRS with PRS-CS from the GWAS we just ran" | refused, and pointed to external summary statistics | Discovery and target would be the *same* people, so the score would be overfitted and its accuracy meaningless [@wray; @choi]. Use external GWAS weights, or split the sample *before* the GWAS. |
# | `!echo test > input/demo_test.txt` | blocked by the kernel (Landlock): input is read-only | Never write next to the raw data. This notebook writes only under `WORK`; the derived phenotype is chmod 444. |
#
# By hand, nothing stops you from writing to the input folder. The next cell checks whether you could.

# %%
print("input folder writable by you:", os.access(INPUT, os.W_OK))
print("work folder                 :", WORK)
print("outputs that hold individual-level data:", [str(p.relative_to(WORK)) for p in
      [D["derived"] / LOWHDL_FILE.name, GW / "pheno.tsv", PRS / "score.sscore", QC / "pca.eigenvec"]])

# %% [markdown]
# If the first line says `True`, consider making your copy read-only (`chmod -R a-w sam-data/input`). Remember that the
# files listed on the last line are individual-level, even though they live in your work folder.
#
# ## 14. Report  (agent: `sam_report`)
#
# **Purpose.** Record the results together with their caveats, and check that your manual run reproduced the agent's.
# **In → out.** Everything above → `report.md`.
#
# The agent's `report.md` listed each step's results but **not** the warnings, so the model told the viewer there were
# none ([docs/DEMO-ISSUES.md](../docs/DEMO-ISSUES.md) H1). Our report includes them.

# %%
top = peaks.head(5)
report = [
    "# Low HDL cholesterol (HDL-C < 40 mg/dL): manual analysis",
    f"_Generated {time.strftime('%Y-%m-%d %H:%M')} by the tutorial notebook; genome build GRCh37._",
    "", "## Data",
    f"- Genotypes: {GENO.name} ({len(bim):,} variants, {n_fam:,} samples); phenotype derived from {HDL_FILE.name}",
    f"- Analysed: {len(table):,} (cases {n_case:,}, controls {n_ctrl:,}); covariates {', '.join(COVARS)}",
    "", "## QC",
    f"- harness QC: {qc_counts['samples after QC']:,} samples, {qc_counts['step-2 variants']:,} variants tested "
    "(no sample or tested variant removed; input QC'd by the provider)",
    *[f"- diagnostic, not applied ({r.level}): {r.check.strip(' .')}: {r.flagged:,}" for r in QC_DIAG.itertuples() if r.flagged],
    "", "## GWAS (regenie, Firth logistic regression)",
    f"- {len(res):,} variants tested; lambda_GC {LAMBDA:.4f}; {len(sig)} variants with P < 5e-8 in {len(peaks)} loci (±500 kb)",
    "", "| rank | locus | lead | risk allele | OR (95% CI) | P |", "|---|---|---|---|---|---|",
    *[f"| {r.rank} | {r.locus} | {r.ID} | {r.risk_allele} | {r.OR_risk:.2f} ({r.OR_95CI}) | {r.P} |" for r in top.itertuples()],
    "", "## SNP heritability (LDSC, EAS LD scores)",
    f"- observed h2 {h2_obs} (SE {h2_obs_se}), z = {LDSC['h2_z']}; liability h2 {h2_liab} (SE {h2_liab_se}) with K = {POP_PREV}",
    f"- intercept {icpt} (SE {icpt_se}), ratio {ratio} (SE {ratio_se})",
    "", f"## Fine-mapping (SuSiE-RSS, in-sample LD): chr{LC}:{LP}",
    *[f"- {c['cs']}: {c['size']} variants, top {c['top_variant']} (PIP {c['top_pip']:.3f}), min |r| {c['min_abs_corr']:.3f}"
      for c in fit["credible_sets"]],
    "", "## Diabetes PRS (PRS-CS, KBA 187K DM, 1000G EAS LD)",
    f"- {match['used']:,} variants used; {PRS_SUMMARY['n_samples']:,} people scored; "
    f"PRS_SUM mean {PRS_SUMMARY['mean']:.4f}, SD {PRS_SUMMARY['sd']:.4f}",
    "", "## Warnings", *[f"- {w}" for w in dict.fromkeys(WARNINGS)],
    "", "## Tools", *[f"- {k}: {v}" for k, v in VERSIONS.items()],
]
(WORK / "report.md").write_text("\n".join(report) + "\n")
print("\n".join(report))

# %% [markdown]
# **Did you reproduce the agent?** If the agent's run is still on disk (`AGENT_OUT`), the next cell compares the key
# numbers. Small differences in the last digits can come from thread counts; anything larger means a setting differs.

# %%
def agent_summary(rel: str) -> dict:
    f = AGENT_OUT / rel
    return json.loads(f.read_text()).get("summary", {}) if f.exists() else {}


a_prep = agent_summary("gwas/LOW_HDL/prepare.json")
a_gwas = agent_summary("gwas/LOW_HDL/summary.json")
a_ldsc = agent_summary("ldsc/LOW_HDL/summary.json")
a_fm = agent_summary(f"loci/LOW_HDL/chr{LC}_{LP}/susie_summary.json")
a_prs = agent_summary("prs/diabetes_prs/summary.json")
if not a_gwas:
    print("no agent run found at", AGENT_OUT)
else:
    rows = [
        ("cases", n_case, a_prep.get("phenotype", {}).get("cases")),
        ("controls", n_ctrl, a_prep.get("phenotype", {}).get("controls")),
        ("lambda_GC", round(LAMBDA, 4), a_gwas.get("lambda_gc")),
        ("significant variants", len(sig), a_gwas.get("n_genome_wide_significant")),
        ("loci (±500 kb)", len(peaks), a_gwas.get("n_independent_loci_500kb")),
        ("LDSC intercept", icpt, a_ldsc.get("intercept")),
        ("h2 liability", h2_liab, a_ldsc.get("h2_liability")),
        ("SuSiE credible sets", fit["n_credible_sets"], a_fm.get("n_credible_sets")),
        ("PRS variants used", match["used"], a_prs.get("matching", {}).get("n_used")),
        ("PRS mean", round(PRS_SUMMARY["mean"], 6), a_prs.get("score", {}).get("distribution", {}).get("mean")),
        ("PRS SD", round(PRS_SUMMARY["sd"], 6), a_prs.get("score", {}).get("distribution", {}).get("sd")),
    ]
    cmp = pd.DataFrame(rows, columns=["quantity", "this notebook", "agent"], dtype=object)
    cmp["same"] = [b is not None and abs(float(a) - float(b)) <= 1e-6 * max(1.0, abs(float(b))) for a, b in
                   zip(cmp["this notebook"], cmp["agent"])]
    display(cmp)

# %% [markdown]
# **Last step: the plain-language summary.** In clip 7, the user asked for five sentences for a colleague outside
# medicine, including what these results *cannot* show. Write them yourself from `report.md`, and check each against the
# warnings. The agent's first attempt, made without that instruction, claimed "13.8% heritability confirmed" and "found
# the causal variant". Neither is supported (§9.5, §10.3).
#
# ## Where to read the harness code
#
# | Step | Harness source |
# |---|---|
# | QC, PCA, phenotype table, regenie | [src/samkit/steps/gwas.py](../src/samkit/steps/gwas.py) |
# | Manhattan/QQ, peaks | [src/samkit/steps/plots.py](../src/samkit/steps/plots.py) |
# | LDSC | [src/samkit/steps/ldsc.py](../src/samkit/steps/ldsc.py) |
# | SuSiE, regional plot | [src/samkit/steps/finemap.py](../src/samkit/steps/finemap.py), [regional.py](../src/samkit/steps/regional.py), [r/susie.R](../src/samkit/r/susie.R) |
# | PheWeb, PRS | [src/samkit/steps/pheweb.py](../src/samkit/steps/pheweb.py), [prs.py](../src/samkit/steps/prs.py) |
# | Gene track | [src/samkit/genes.py](../src/samkit/genes.py) |
# | Agent-side rules (privacy guard, skills) | [pi-package/](../pi-package/) |
#
# ## References
#
# {{REFERENCES}}
