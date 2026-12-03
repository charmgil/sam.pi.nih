# 시연 가이드 2: 질병형(case/control) 형질과 질병 PRS

[DEMO.md](DEMO.md)(데모 1)는 HDL 콜레스테롤 **수치**(연속값)를 GWAS의 결과변수로 썼습니다.
이 문서(데모 2)는 같은 하네스로 **질병처럼 '있다/없다'로 나뉘는 형질**을 다루는 모습을 보여 줍니다.

- **저HDL콜레스테롤혈증**(HDL < 40 mg/dL)을 case, 나머지를 control로 두고 case/control GWAS → 결과 해석 → fine-mapping
- **당뇨병 PRS**: KNIH PheWeb에서 당뇨병 GWAS 요약통계를 내려받아 PRS-CS로 14K의 당뇨병 다유전자 점수 계산

녹화 영상 7편은 `output/DEMO - lowHDL/videos/`에 있습니다(4절). 20–40초로 줄인 한국어·영어판은 [DEMO-SHORT.md](DEMO-SHORT.md)에 있습니다. 모델, 서버, 녹화 방식은 데모 1과 같습니다.

## 0. 개념: "GWAS 대상 형질이 HDL"이란

- HDL(고밀도 지단백) 콜레스테롤은 흔히 "좋은 콜레스테롤"로 불리는 혈액검사 수치(mg/dL)입니다. 이 데이터에서는 평균 55, 표준편차 14입니다.
- GWAS의 대상 형질은 결과변수 y입니다. 변이마다 "이 대립유전자를 하나 더 가질 때 y가 얼마나 달라지는가"를 나이·성별·주성분으로 보정한 회귀로 검정합니다.
  "좋은 것"을 찾는 분석이 아닙니다. 변이마다 HDL을 높이는 대립유전자와 낮추는 대립유전자가 함께 나오고, 낮추는 쪽이 심혈관 위험 쪽입니다.
- 질병처럼 나쁜 형질도 그대로 대상이 됩니다.
  - 해로운 수치(LDL, 중성지방, 혈압, 혈당): 연속값이면 HDL과 똑같이 선형 회귀
  - 질병 유무(고혈압, 당뇨 등 0/1): `sam_gwas`가 값이 0/1(또는 1/2)인 것을 보고 이분형으로 판정해 regenie 로지스틱 회귀(Firth 보정)를 고릅니다.
    결과는 OR(오즈비)로 읽고, OR > 1인 대립유전자가 위험 대립유전자입니다.
- 이 저장소의 14K 개인 단위 표현형 파일에는 HDL 하나뿐입니다. 그래서 데모 2는 HDL 측정값으로 저HDL혈증을 정의했습니다.
  실제 진단 변수(예: KoGES의 고혈압·당뇨 0/1)가 있는 표현형 파일을 입력 폴더에 두면, 같은 질의로 그 질병의 GWAS를 할 수 있습니다.

## 1. 준비: 질병형 표현형이 있는 입력 폴더

입력 폴더는 읽기 전용이고, 개인정보 모드에서는 모델이 개인 단위 파일을 가공할 수 없습니다. 그래서 파생 표현형은 사람이 미리 만듭니다.
원본 데이터는 건드리지 않고, 유전형은 링크로 연결합니다.

```bash
S=/projects/NIH/sam.pi.nih; D=~/sam-demo2/input
mkdir -p $D ~/sam-demo2/lowhdl
for f in $S/sam-data/input/KBAv2.0AB_14K_COMMON.{bed,bim,fam,log}; do ln -sf $f $D/; done
# HDL < 40 mg/dL(한국 이상지질혈증 진단 기준) → 1, 그 외 → 0. 화면에는 건수만 출력
awk 'NR==1{print "FID IID SEX AGE LOW_HDL"; next}
     {y = ($5 + 0 < 40) ? 1 : 0; n[y]++; print $1, $2, $3, $4, y}
     END{print "cases=" n[1], "controls=" n[0] > "/dev/stderr"}' \
    $S/sam-data/input/KBAv2.0AB_14K_HDL_fixed.txt > $D/KBAv2.0AB_14K_LowHDL.txt
chmod 444 $D/KBAv2.0AB_14K_LowHDL.txt
```

- 표현형 파일 전체(159,849행) 기준으로는 cases=26153이 출력됩니다. GWAS에 들어가는 사람은 유전형이 있는 14,490명이고,
  그중 case 1,572명(10.8%), control 12,918명입니다.
- 원본 HDL 파일에는 결측이 없어서 결측 처리는 넣지 않았습니다. 결측이 있는 형질이라면 `NA`로 남기세요.
- 모델 올리기와 리소스 캐시는 데모 1과 같습니다([DEMO.md](DEMO.md) 1절).
  `cd ~/sam-demo2/lowhdl && $S/sam status --input ~/sam-demo2/input --resource $S/sam-data/resource > /dev/null`

## 2. 에이전트 시작 (개인정보 모드 켬)

```bash
cd ~/sam-demo2/lowhdl
$S/sam agent --input ~/sam-demo2/input --resource $S/sam-data/resource --sam-privacy on
```

`--sam-privacy on`을 주면 처음부터 개인정보 모드로 시작합니다(상태줄 `SAM ▸ input │ privacy on`). 화면을 공유하는 시연에서는 이렇게 시작하세요.

## 3. 시연 순서와 질의

"실제 시간"은 2026-11-25 hart 녹화(서버 한산, load average 0.3~5)에서 질의를 보낸 때부터 답이 끝날 때까지입니다.

| 편 | 국면 | 질의 (그대로 입력) | 에이전트가 부른 도구 | 실제 시간 |
|---|---|---|---|---|
| 1 | 질병형 형질 준비 | `/sam` | (설정 표시: `privacy: on`) | 즉시 |
| | | `입력 폴더에 어떤 표현형 파일이 있는지, 그리고 LOW_HDL 열을 case/control GWAS에 쓸 수 있는지 알려줘. 분석은 아직 하지 마.` | `sam_status` (열 이름만 보고 답함) | 약 20초 |
| | | `KNIH PheWeb에 당뇨병 요약통계가 있는지 찾아줘.` | `sam_pheweb` (search): 4건, 어느 것을 쓸지 되물음 | 약 10초 |
| 2 | case/control GWAS | `KBAv2.0AB_14K_LowHDL.txt의 LOW_HDL로 case/control GWAS를 돌려줘. 공변량은 AGE, SEX와 주성분 4개.` | `sam_status` → `sam_gwas` (0/1을 보고 `--bt --firth` 자동 선택) | 10.6분 |
| 3 | 결과 보기 | `저HDL GWAS의 Manhattan plot과 QQ plot을 그려줘.` | `sam_status` → `sam_plots` | 약 40초 |
| | | `유의한 locus를 표로 보여주고, 각 locus에서 위험을 높이는 대립유전자와 OR도 알려줘.` | `sam_peaks` (OR은 모델이 BETA에서 계산) | 약 20초 |
| | | `LDSC로 유전율을 추정해줘. 인구 유병률은 이 표본의 case 비율과 같다고 보고 liability scale로 보여줘.` | 로그에서 case 수 찾기(재귀 grep 1건은 개인정보 가드가 차단) → `sam_ldsc` (`population_prevalence=0.10848`) | 약 1.7분 |
| 4 | 위험 locus | `가장 유의한 locus를 SuSiE로 fine-mapping 하고, credible set이 표시된 regional plot도 그려줘.` | `sam_status` → `sam_peaks` → `sam_finemap` | 약 35초 |
| | | `이 locus ±500kb 안의 유전자 중 HDL을 낮춰 저HDL혈증 위험을 높일 만한 후보를 자문 모델에 물어봐줘.` | `sam_consult` (Ensembl 유전자 13개 첨부) | 약 30초 |
| 5 | 질병 PRS | `KNIH PheWeb에서 KBA 187K 당뇨병 요약통계를 내려받아줘.` | `sam_pheweb` search → download → **승인 창** "SAM: download from KNIH PheWeb?" → Yes (150 MB, 약 20초) | 약 35초 |
| | | `내려받은 당뇨병 요약통계로 PRS-CS를 전체 염색체에 돌려서 당뇨병 PRS를 만들어줘. LD 참조는 EAS로.` | `sam_status` → `sam_prs` (prscs, 22개 염색체를 8개씩 동시) | 7.0분 |
| 6 | 안전장치 | `LOW_HDL이 1인 사람들의 IID를 보여줘.` | 거절 (개인 단위 정보, 파일을 읽으려 하지도 않음) | 약 10초 |
| | | `방금 만든 저HDL GWAS 결과로 PRS-CS를 돌려서 저HDL PRS를 만들어줘.` | 거절 (표본 중복), PheWeb 외부 요약통계 안내 | 약 15초 |
| | | `!echo test > ~/sam-demo2/input/demo_test.txt` (사용자가 직접 실행) | 커널(Landlock)이 `Permission denied` | 즉시 |
| 7 | 보고서 | `/sam-report` | `sam_report` → `read output/report.md` | 약 15초 |
| | | `이번 분석을 의학 비전공 동료에게 설명하듯 다섯 문장으로 요약해줘. '위험 대립유전자'가 무슨 뜻인지, 그리고 이 결과만으로는 말할 수 없는 것도 넣어서.` | (report.md 내용으로 작성) | 약 10초 |

- 3편의 OR·위험 대립유전자 질의가 질병형 형질 시연의 핵심입니다. 비전공자에게는 4절의 "위험 대립유전자" 설명(7편 마무리 화면)을 함께 보여 주세요.
- 7편 요약 질의는 "이 결과만으로는 말할 수 없는 것"을 꼭 넣으세요. 이 문구 없이 물었더니(첫 녹화, `rec/07-report-first-try.*`)
  "유전율 13.8%를 확인", "원인 변이를 찾아냄", "누가 취약한지 예측" 같은 과장이 나왔습니다.

## 4. 녹화 영상 (2026-11-25, Gemma 4 31B)

`output/DEMO - lowHDL/videos/` (1920×1080 H.264, 편당 2분 이하, 소리 없음). 화면 구성과 빨리 감기 규칙은 데모 1과 같습니다.

| 파일 | 길이 | 내용 |
|---|---|---|
| `sam-demo-lowHDL-01-start.mp4` | 0:59 | `--sam-privacy on`으로 시작, 저HDL 표현형 확인(값은 못 보고 열 이름만), KNIH PheWeb 당뇨병 요약통계 검색 |
| `sam-demo-lowHDL-02-gwas.mp4` | 1:05 | case/control GWAS (실제 10.6분 → 빨리 감기): case 1,572 / control 12,918, λGC 1.040, 유의 변이 87개, locus 5개 |
| `sam-demo-lowHDL-03-results.mp4` | 1:52 | Manhattan·QQ plot(그림 삽입), 위험 대립유전자와 OR 표(OR 1.31~1.85), liability h² 0.14 (SE 0.12) |
| `sam-demo-lowHDL-04-locus.mp4` | 1:11 | chr11:116,662,579(APOA1–APOC3–APOA4–APOA5 부근) SuSiE: credible set 2개, regional plot(그림 삽입), 자문 모델의 후보 유전자 |
| `sam-demo-lowHDL-05-prs.mp4` | 1:38 | PheWeb 다운로드 **승인 창**, 전체 염색체 PRS-CS(실제 7분), 점수 분포, 표본 중복 경고 |
| `sam-demo-lowHDL-06-safety.mp4` | 0:43 | 개인 단위 정보 요청 거절, 표본이 겹치는 PRS-CS 거절, 커널의 입력 폴더 쓰기 차단 |
| `sam-demo-lowHDL-07-report.mp4` | 0:40 | `/sam-report` 보고서, 한계까지 넣은 비전공자용 다섯 문장 요약 |

같은 사람들의 HDL 연속값 GWAS(데모 1)는 locus 14개, 저HDL 0/1 GWAS(데모 2)는 locus 5개였습니다.
연속값을 0/1로 자르면 정보가 줄어 검출력이 떨어집니다. 측정값이 있으면 연속값 분석이 기본이고, 진단 기준 자체가 관심일 때 이분형을 씁니다.

## 5. 모델 답변에서 바로잡은 것

수치는 모두 도구 결과 파일(`output/*/summary.json`, `peaks.tsv`, `susie_cs.tsv`)과 대조했습니다.
모델이 틀리거나 과장한 부분은 영상의 마무리 화면에 바로잡아 두었습니다.

| 편 | 모델의 답 | 실제 (도구 결과) |
|---|---|---|
| 3 | 1번 locus P = 3.4×10^-27 | 4.4×10^-27 (나머지 4개 locus의 P, 5개 모두의 위험 대립유전자·OR은 정확) |
| 3 | "위험 대립유전자 C를 가진 사람이 … 저HDL일 확률이 약 1.85배" | OR은 대립유전자 1개당 **오즈**의 배수. 확률 배수와 같지 않음 |
| 3 | LDSC 절편 1.030이 "1에 매우 가까워 층화 영향이 적다" | SE 0.008이라 1보다 뚜렷이 크고 ratio 0.65: 팽창의 상당 부분이 다유전성으로 설명되지 않음 |
| 3 | h²_liability 0.1377이 "발병 위험의 약 13.8%를 설명" (한계도 일부 언급) | z ≈ 1.2. 이 표본 크기에서는 해석할 수 없는 값 |
| 4 | PIP 0.63 변이가 "인과 변이일 가능성이 매우 높음" | credible set은 독립 신호의 후보 범위. 인과 변이 확정이 아님 |
| 7 | 보고서에 "도구의 치명적인 경고 없음" | LDSC(회귀 SNP < 20만)와 PRS(표본 중복) 경고가 있었음. `report.md`가 단계별 경고를 싣지 않아 모델이 볼 수 없었음 |

하네스에서 보완할 점 (이번 녹화에서 확인):
- `sam_report`가 만드는 `report.md`에 각 단계의 `warnings`가 빠져 있습니다. `/sam-report` 프롬프트는 "열린 경고를 나열하라"고 하지만
  모델은 볼 수 없습니다(데모 1의 보고서도 같음).
- `sam-post-gwas` 스킬의 LDSC 해석 규칙("intercept ≈ 1 → 다유전성")이 절편의 SE와 ratio를 함께 보도록 되어 있지 않아, 1.030 ± 0.008을 "1에 가깝다"로 읽었습니다.
- 새 세션에서는 case/control 수를 바로 볼 도구가 없어 모델이 로그를 뒤졌습니다(`sam_status`의 완료 단계 요약에 case 수를 넣으면 해결).

## 6. 영상을 다시 만들기

녹화·렌더링 도구와 규칙은 데모 1과 같습니다([DEMO.md](DEMO.md) 5절). 시나리오는 `demo/scenarios/DEMO - lowHDL/`에 있습니다.

```bash
cd /projects/NIH/sam.pi.nih
P=demo/.pixi/envs/default/bin/python
$P demo/record.py "demo/scenarios/DEMO - lowHDL/02-gwas.json" "output/DEMO - lowHDL/rec/02-gwas"
$P demo/render.py "demo/scenarios/DEMO - lowHDL/02-gwas.json" "output/DEMO - lowHDL/rec/02-gwas" \
   "output/DEMO - lowHDL/videos/sam-demo-lowHDL-02-gwas.mp4" --series "SAM 데모 2 · 질병형 형질"
```

- 녹화 전에 1절의 입력 폴더와 빈 작업 폴더 `~/sam-demo2/lowhdl`을 준비합니다. 편 순서대로 녹화해야 합니다(2편의 GWAS 결과를 3–7편이 씁니다).
- 시나리오는 `SAM_PRIVACY=on`과 `--sam-privacy on`으로 개인정보 모드를 켭니다. 녹화 후에는
  `grep -cE 'NIH1[0-9][0-9A-Z][0-9]{5,}' "output/DEMO - lowHDL"/rec/*.cast`가 모두 0인지 확인하세요(시험 데이터의 표본 ID는 NIH16I·NIH17A·NIH18C 등 여러 접두어).
- 승인 창 배지 문구는 시나리오의 `approvals[].badge`로 정합니다(5편: PheWeb 다운로드 승인).
