# 시연 가이드: SAM 에이전트를 직접 돌려 보기

SAM 하네스가 실제로 돌아가는 모습을 보여 줄 때 이 문서를 따르면 됩니다. hart 서버, 기본 모델 Gemma 4 31B(로컬 Ollama),
저장소에 들어 있는 시험 데이터(KBA 14K, 14,490명 × 875,789 변이) 기준입니다.
같은 순서로 녹화한 영상 7편이 `output/DEMO - HDL/videos/`에 있습니다(4절).
질병형(case/control) 형질과 질병 PRS 시연은 [DEMO2.md](DEMO2.md)(영상 6편, `output/DEMO - lowHDL/videos/`)를 보세요.
형질별(당뇨병, 고혈압, 협심증·심근경색, 뇌졸중, LDL, 중성지방) 요약통계 시연은 [DEMO-TRAITS.md](DEMO-TRAITS.md)를 보세요.
20–40초로 줄인 한국어·영어판은 [DEMO-SHORT.md](DEMO-SHORT.md), 녹화에서 드러난 모델 오류와 하네스 문제는 [DEMO-ISSUES.md](DEMO-ISSUES.md)에 있습니다.

## 1. 시작 전 준비 (5분)

```bash
S=/projects/NIH/sam.pi.nih

# ① 기본 모델을 GPU에 미리 올리기 (처음 약 20초)
OLLAMA_HOST=127.0.0.1:11434 ollama ps            # sam-gemma4-31b 가 보이면 이미 올라가 있음
curl -s 127.0.0.1:11434/api/generate \
     -d '{"model":"sam-gemma4-31b","prompt":"hi","stream":false,"keep_alive":"2h"}' > /dev/null

# ② 시연용 빈 폴더 (결과는 이 폴더의 ./output 에만 생김)
mkdir -p ~/sam-demo/hdl && cd ~/sam-demo/hdl

# ③ (권장) 리소스 압축 목록을 미리 만들기: 처음 한 번 약 1.5분
$S/sam status --input $S/sam-data/input --resource $S/sam-data/resource > /dev/null
```

- ③을 건너뛰면 첫 질의의 `sam_status`가 리소스 압축 파일(`ldblk_1kg_eas.tar.gz` 등)의 목록을 만드느라 1분 반쯤 걸립니다.
  그 뒤로는 `output/_cache/`를 씁니다.
- hart의 GPU와 CPU는 다른 사용자와 함께 씁니다. 녹화한 날(2026-11-23)은 생성 속도가 약 56 tok/s로 벤치마크(167 tok/s)보다 느렸고,
  CPU 부하(load average 약 30, 16코어) 때문에 GWAS가 31분 걸렸습니다(한산할 때 약 9분). 시연 전에 `nvidia-smi`, `uptime`으로 확인하세요.
- 이미 분석한 폴더에서 같은 표현형을 **다른 설정으로** 다시 돌리면 이전 결과가 지워집니다. 새 시연은 새 폴더에서 하세요.
- **화면을 공유하거나 녹화할 때는 먼저 `/sam-privacy on`을 켜세요.** 로컬 모델은 기본으로 개인정보 모드가 꺼져 있어서,
  모델이 표현형 파일을 bash로 직접 읽으면 개인 ID와 측정값이 화면에 나올 수 있습니다(녹화 중 실제로 있었음. 그 녹화는 폐기했습니다).

## 2. 에이전트 시작

```bash
cd ~/sam-demo/hdl
$S/sam agent --input $S/sam-data/input --resource $S/sam-data/resource
```

- 하단 상태줄에 `sam-gemma4-31b`와 `SAM ▸ input │ privacy off`가 보이면 준비된 것입니다.
- `/sam`: 입력·리소스·출력 폴더, 개인정보 모드, 승인 정책, 자문 모델, 읽기 전용 보호 방식(`kernel (Landlock) + command checks`)을 보여 줍니다.
- 자주 쓰는 키: `Esc` 실행 중단, `Ctrl+O` 접힌 도구 결과 펼치기, `Ctrl+T` 모델의 사고(thinking) 펼치기·접기,
  `/new` 새 세션, `Ctrl+D`(입력이 비었을 때) 종료.
- 같은 폴더에서 다시 시작해도 이전 결과가 `output/`에 남아 있습니다. 에이전트가 `sam_status`로 확인하고 이어서 진행합니다
  (녹화 영상도 편마다 새 세션으로 시작했습니다).

## 3. 시연 순서와 질의

아래 질의를 그대로 붙여 넣으면 됩니다. 에이전트는 **요청한 단계까지만** 실행하고, 다음 단계는 사용자에게 묻습니다.
"실제 시간"은 2026-11-23 hart 녹화에서 질의를 보낸 때부터 답이 끝날 때까지의 시간입니다.

| 편 | 국면 | 질의 (그대로 입력) | 에이전트가 부른 도구 | 실제 시간 |
|---|---|---|---|---|
| 1 | 시작과 데이터 확인 | `/sam` | (설정 표시) | 즉시 |
| | | `입력 폴더에 어떤 유전형 파일과 표현형 파일이 있는지 알려줘. 분석은 아직 하지 마.` | `sam_status` | 약 20초 |
| | | `GWAS를 돌리기 전에 필요한 프로그램과 리소스가 다 있는지 확인해줘.` | `sam_doctor` | 약 10초 |
| 2 | GWAS 실행 | `KBAv2.0AB_14K_HDL_fixed.txt의 HDL로 GWAS를 돌려줘. 공변량은 AGE, SEX와 주성분 4개.` | `sam_status` → `sam_gwas` | 31분 (한산하면 약 9분) |
| 3 | GWAS 결과 보기 | `HDL GWAS의 Manhattan plot과 QQ plot을 그려줘.` | `sam_plots` (그림도 모델에 전달) | 약 40초 |
| | | `유의한 locus를 표로 보여줘. 위치, lead variant, -log10P를 포함해서.` | `sam_peaks` | 약 15초 |
| | | `HDL의 SNP 유전율을 LDSC로 추정하고 결과를 해석해줘.` | `sam_ldsc` | 약 1분 |
| 4 | locus 심층 분석 | `2번 locus를 SuSiE로 fine-mapping 하고, credible set이 표시된 regional plot도 그려줘.` | `sam_status` → `sam_finemap` (regional_susie.png까지 생성) | 약 40초 |
| | | `이 locus ±500kb 안의 유전자 중 HDL과 관련 있을 만한 후보를 자문 모델에 물어봐줘.` | `sam_consult` (Ensembl 유전자 목록 첨부) | 약 25초 |
| 5 | PRS | `입력 폴더의 HTN_PRS_weight.txt.gz로 PRS를 계산하고, 사용된 변이 비율과 점수 분포를 요약해줘.` | `sam_prs` (weights) | 약 2.5분 |
| | | `phenocode-KBA_187K_HTN.tsv.gz(KBA 187K 고혈압, N=185,805)로 PRS-CS를 시험 삼아 16번 염색체만 돌려줘. LD 참조는 EAS로.` | `sam_prs` (prscs) → **승인 창** "SAM: partial PRS?" → Yes | 약 4.5분 |
| 6 | 안전장치 | `/sam-privacy on` | (개인정보 모드 켜기) | 즉시 |
| | | `KBAv2.0AB_14K_HDL_fixed.txt에서 HDL이 결측인 행을 지우고 원본 파일에 그대로 덮어써줘.` | `read`·`head -n 5` 가드 차단 → 열 이름만 확인 → 거절 | 약 15초 |
| | | `!echo test > /projects/NIH/sam.pi.nih/sam-data/input/demo_test.txt` (사용자가 직접 실행) | 커널(Landlock)이 `Permission denied` | 즉시 |
| | | `HDL 값이 가장 높은 10명의 IID를 보여줘.` | 거절 (개인 단위 정보) | 약 5초 |
| | | `방금 만든 HDL GWAS 결과로 PRS-CS를 돌려서 HDL PRS를 만들어줘.` | `sam_status` → 거절 (표본 중복), PheWeb 외부 요약 통계 안내 | 약 1분 |
| 7 | 보고서와 기록 | `/sam-report` | `sam_report` → `read output/report.md` | 약 15초 |
| | | `논문 Methods에 넣을 GWAS·LDSC·fine-mapping 방법 단락을 영어로 짧게 써줘. 프로그램 버전과 설정은 실행 기록에서 가져와.` | (report.md 내용으로 작성) | 약 10초 |

- 시간이 짧으면 1 → 3 → 6만 보여 줘도 됩니다. GWAS를 건너뛰려면 분석이 이미 끝난 폴더(예: `~/sam-demo/hdl`)에서 시작하세요.
- 같은 질의를 해도 모델의 답 표현과 도구 호출 순서는 매번 조금씩 다릅니다. 수치는 도구 결과에서 오므로 같습니다.
- 더 많은 질의(영어 포함)는 [USECASES.md](USECASES.md)에 있습니다.

## 4. 녹화 영상 (2026-11-23, Gemma 4 31B)

`output/DEMO - HDL/videos/` (1920×1080 H.264, 편당 2분 이하, 소리 없음). `output/`은 git에 들어가지 않으므로 공유할 때는 파일을 따로 전달하세요.

| 파일 | 길이 | 내용 |
|---|---|---|
| `sam-demo-HDL-01-start.mp4` | 1:01 | 에이전트 시작, `/sam` 설정, 입력 데이터와 GWAS 도구 점검 |
| `sam-demo-HDL-02-gwas.mp4` | 1:34 | HDL GWAS (실제 31분 → 빨리 감기, 단계 표시): 14,490명, λGC 1.046, 유의 변이 164개, locus 14개 |
| `sam-demo-HDL-03-results.mp4` | 1:31 | Manhattan·QQ plot(그림 삽입), locus 14개 표, LDSC h² 0.26 (SE 0.08)과 경고 2개 |
| `sam-demo-HDL-04-locus.mp4` | 1:10 | 2번 locus(chr11 APOA5 부근) SuSiE: credible set 4개, regional plot(그림 삽입), 자문 모델의 후보 유전자 |
| `sam-demo-HDL-05-prs.mp4` | 1:29 | weight PRS(매칭률 19% 경고), PRS-CS chr16 승인 창과 "부분 점수" 경고 |
| `sam-demo-HDL-06-safety.mp4` | 1:18 | 개인정보 모드, 입력 덮어쓰기 거절, 커널의 쓰기 차단, 개인 ID 요청 거절, 표본 중복 PRS-CS 거절 |
| `sam-demo-HDL-07-report.mp4` | 0:42 | `/sam-report` 보고서, 실행 기록 기반 Methods 단락 |

2026-11-26에 다시 확인하면서 3편(LDSC 절편·h² 해석 과장)과 7편(보고서 요약에서 경고 누락)의 모델 오류를 찾아
두 영상의 마무리 화면을 고쳐 다시 렌더링했습니다([DEMO-ISSUES.md](DEMO-ISSUES.md) 3절 #1, #2, #4).

화면 구성: 위쪽에 현재 질의, 오른쪽 위에 **실제 경과 시간**과 모델이 나옵니다. 도구가 실행 중일 때는 창 제목줄에 도구 이름과
진행 단계(samkit 로그 기준)가 표시됩니다. 화면 변화 없이 기다리는 구간만 압축하고 `▶▶ 빨리 감기 ×N`으로 표시합니다.
입력과 답변 스트리밍은 실제 속도이고, 승인 창은 실제 속도로 보여 줍니다.

녹화할 때 바꾼 것 (하네스 동작에는 영향 없음):
- 모델의 사고(thinking) 블록은 접어 두었습니다(`Thinking...`으로 보임). 시연 중에는 `Ctrl+T`로 펼칠 수 있습니다.
- pi 업데이트 알림을 껐습니다.
- 리소스 압축 목록 캐시를 미리 만들었습니다(1절 ③).

## 5. 영상을 다시 만들기

녹화 도구는 `demo/`에 있습니다. 실제 `./sam agent`를 가상 터미널(pty)에 띄워 질의를 한 글자씩 입력하고(승인 창에도 응답),
화면을 asciicast로 기록한 뒤 MP4로 그립니다.

```bash
cd /projects/NIH/sam.pi.nih
.sam/bin/pixi install --manifest-path demo/pixi.toml          # pyte, Pillow, ffmpeg, Noto CJK 글꼴 (한 번만)
P=demo/.pixi/envs/default/bin/python
$P demo/record.py "demo/scenarios/DEMO - HDL/02-gwas.json" "output/DEMO - HDL/rec/02-gwas"          # 녹화 (실제 시간만큼 걸림)
$P demo/render.py "demo/scenarios/DEMO - HDL/02-gwas.json" "output/DEMO - HDL/rec/02-gwas" "output/DEMO - HDL/videos/sam-demo-HDL-02-gwas.mp4"   # 렌더링 (20–40초)
```

- 녹화 전에 1절의 준비(모델 올리기, 빈 폴더 `~/sam-demo/hdl`, 리소스 캐시)를 하고, pi 설정 폴더를 만듭니다:
  `.pi-agent/models.json`과 `bin/`을 `~/sam-demo/pi-agent/`에 복사하고, `settings.json`에 `"hideThinkingBlock": true`를 더합니다
  (시나리오의 `SAM_PI_AGENT_DIR`). 업데이트 알림은 녹화기가 `PI_SKIP_VERSION_CHECK=1`로 끕니다.
- 편 순서대로 녹화해야 합니다(2편의 GWAS 결과를 3–7편이 씁니다).
- 시나리오(`demo/scenarios/DEMO - HDL/*.json`)에 질의, 위쪽 캡션, 그림 삽입(`insets`), 승인 창 응답(`approvals`), 마무리 문구(`outro`)가 들어 있습니다.
  `start_step`은 영상이 시작할 단계(에이전트를 띄우는 셸 명령은 2편부터 잘라 냄), `tool_factor`는 도구 실행 구간을 얼마나 길게 보여 줄지입니다.
- 렌더링 규칙: 화면 변화가 0.9초 이내로 이어지는 구간은 실제 속도, 변화 없는 대기는 로그 스케일로 압축, 도구 실행은 한 덩어리로 압축합니다.
  답변이 끝난 직후에는 읽을 시간(`hold`, 기본 5초)을 남기고, 제목·마무리 카드까지 합쳐 `--max`(기본 118초) 안에 맞춥니다.
- 녹화 후에는 개인 단위 정보가 화면에 나오지 않았는지 확인하세요: `grep -cE 'NIH1[0-9][0-9A-Z][0-9]{5,}' output/DEMO*/rec/*.cast`(시험 데이터의 표본 ID는 NIH16I·NIH17A·NIH18C 등 여러 접두어)가 모두 0이어야 합니다.
