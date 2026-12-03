# 손으로 따라 하는 분석 튜토리얼

SAM 에이전트가 시연 영상에서 한 분석을 에이전트 없이 한 단계씩 직접 실행해 보는 Jupyter 노트북입니다.
하네스(`samkit`)와 같은 도구, 같은 설정, 같은 순서를 쓰고, 각 단계에서 인용한 논문·도구·데이터의 출처를 노트북 끝의 참고문헌에 모았습니다.

| 파일 | 내용 |
|---|---|
| [lowHDL-manual-tutorial.en.ipynb](lowHDL-manual-tutorial.en.ipynb) | 영어판 (원본) |
| [lowHDL-manual-tutorial.ko.ipynb](lowHDL-manual-tutorial.ko.ipynb) | 한국어판 (설명과 코드 주석만 번역, 코드는 영어판과 같음) |
| [pixi.toml](pixi.toml), pixi.lock | 노트북용 Jupyter 환경 (Python 3.12, JupyterLab, numpy/pandas/scipy/matplotlib/requests) |
| [src/](src/) | 두 노트북의 원본(영어 percent 형식, 한국어 설명 셀, 참고문헌 `refs.json`). 고친 뒤 `src/build.sh`로 두 노트북을 함께 다시 만듭니다. 한국어판의 코드는 영어판에서 그대로 가져오고 주석만 바꿉니다 |

대상 형질은 저HDL콜레스테롤혈증(HDL-C < 40 mg/dL)이고, 시연 2([docs/DEMO2.md](../docs/DEMO2.md), `output/DEMO - lowHDL/`)의 7편을 그대로 따라갑니다.

| 절 | 단계 | 쓰는 도구 |
|---|---|---|
| 1–2 | 도구 확인, 입력 데이터 살펴보기 | — |
| 3 | 저HDL 0/1 표현형 만들기 | pandas |
| 4–6 | 유전형 QC, PCA, case/control GWAS (Firth) | PLINK 2, regenie |
| 7–8 | Manhattan·QQ plot, locus 표, 위험 대립유전자와 오즈비 | matplotlib |
| 9 | SNP 유전율 (liability 척도 변환 포함) | LDSC |
| 10–11 | 가장 강한 locus의 fine-mapping, regional plot, 주변 유전자 | PLINK 2, susieR, Ensembl REST |
| 12 | KNIH PheWeb 당뇨병 요약통계로 PRS | PRS-CS, PLINK 2 |
| 13–14 | 안전장치의 의미, 보고서, 에이전트 결과와 비교 | — |

## 실행

```bash
cd /projects/NIH/sam.pi.nih
.sam/bin/pixi install --manifest-path tutorial/pixi.toml          # 처음 한 번
.sam/bin/pixi run --manifest-path tutorial/pixi.toml jupyter lab tutorial/
```

- VS Code에서는 노트북을 열고 커널로 `tutorial/.pixi/envs/default/bin/python`을 고르면 됩니다.
- 분석 도구(plink2, regenie, ldsc, PRS-CS, R/susieR)는 `./sam bootstrap`이 설치한 `.pixi/envs/*`의 것을 부릅니다. 노트북은 아무것도 설치하지 않습니다.
- 결과는 저장소 밖 `~/sam-tutorial/lowhdl/`에 생깁니다. 바꾸려면 노트북을 열기 전에 `TUTORIAL_WORK`를, 스레드 수는 `TUTORIAL_THREADS`를 지정하세요.
- 시간과 공간: 30–90분(regenie step 1 6–30분, PRS-CS 7–45분, 서버 부하에 따라), 작업 폴더에 약 10 GB(PRS-CS LD 참조를 풀면 4.3 GB).
  오래 걸리는 단계는 결과가 있으면 건너뜁니다(`REDO = True`로 다시 실행).
- 네트워크: KNIH PheWeb(12절 다운로드 150 MB), Ensembl GRCh37 REST(10·11절 유전자 목록. 응답이 없으면 경고를 남기고 유전자 없이 진행).

## 개인정보

노트북은 개인 단위 유전형·표현형을 읽지만 화면에는 건수와 요약 통계만 냅니다. 실습하면서도 `.fam`, 표현형, `pheno.tsv`, `.sscore`의 행을 출력하지 마세요.
노트북을 공유하거나 커밋하기 전에는 출력을 지우세요(저장소의 노트북은 출력 없이 들어 있습니다).

## 각 절의 구성

모든 절과 하위 단계는 **목적**(왜 하는지), **입력 → 출력**, 그리고 해당하면 **판단할 것**(사람이 정해야 하는 것과 하네스가 정한 값)으로 시작합니다.
4절(QC)은 판단이 가장 많이 들어가는 단계라 따로 길게 다룹니다.

- 4.0: QC 판단의 원칙 7가지, 흔한 점검과 기준값(Anderson 2010, Marees 2018, Laurie 2010, KING, EIGENSOFT 원문 확인), 하네스가 교과서적 관행과 다른 점
- 4.1–4.4: 하네스 QC를 그대로 재현(에이전트 결과와 비교하려고)
- 4.5: 사람이 확인할 점검(표본·변이 결측, 이형접합도, control의 HWE, case/control 결측 차이, KING 친족, 조상 이상값, 성별)과 분포 그림, 우연히 걸릴 기대 수
- 4.6: 점검마다 이 데이터에서 나온 수, 결정, 이유. 4.5에서 걸린 것은 빼지 않고(에이전트와 같게 유지), 더 엄격한 QC를 적용하는 연습을 둡니다
- 8절 끝: 유의 변이가 4.5의 엄격한 점검에 걸리는지 교차 확인

## 검증

2026-11-29 hart에서 두 노트북을 처음부터 끝까지 실행했습니다(`jupyter nbconvert --execute`, 오류 없음, 16 스레드).
영어판은 빈 작업 폴더에서 한 번에 24분 걸렸습니다(QC 점검 약 4분, regenie step 1 6.5분, PRS-CS 5.4분, 서버 부하 약 1.6).
한국어판은 이어서 같은 폴더에서 2분 걸렸습니다(오래 걸리는 6단계는 결과를 다시 씀).
에이전트 실행(`~/sam-demo2/lowhdl/output`, 시연 2)과 비교한 결과는 모두 같았습니다.

| 항목 | 노트북 | 에이전트 |
|---|---|---|
| case / control | 1,572 / 12,918 | 1,572 / 12,918 |
| λGC, 유의 변이, locus | 1.0399, 87, 5 | 1.0399, 87, 5 |
| 1위 locus P, 위험 대립유전자 OR | 4.4×10⁻²⁷, C, 1.57 | 같음 |
| LDSC liability h² (SE), 절편 (SE), ratio | 0.1377 (0.1196), 1.0304 (0.0078), 0.6486 | 같음 |
| SuSiE credible set, 최고 PIP | 2개, 0.6329 | 같음 |
| PRS 변이 수, 평균, SD | 201,669, 0.106577, 0.121491 | 같음 |
| 당뇨병 요약통계 SHA-256 | 에이전트가 2026-11-25에 받은 파일과 같음 | |

- 노트북 출력에 개인 ID가 없는지 확인했습니다(`grep -cE 'NIH1[0-9][0-9A-Z][0-9]{5,}'` = 0).
- 인용 53건(논문 42건과 소프트웨어 문서·데이터 출처 11건)은 Crossref·PubMed·출판사·공식 문서와 대조했습니다. QC 기준값은 원문의 문장으로 확인했습니다.
- 확인 중에 찾은 하네스 문제: 이분형 형질에 유병률을 주면 LDSC 로그에 관측 척도 h²가 없어서, `ldsc.py`의 "h² z < 4" 경고가 계산되지 않습니다
  (저HDL 녹화에서 이 경고가 빠진 이유). 노트북은 LDSC를 두 번(관측·liability) 돌려 이 문제를 피합니다.
