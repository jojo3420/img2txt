# OCR 엔진 비교 실측 — Vision 대 로컬 무료 엔진 (AI Hub 공공문서 4세트 x 50페이지)

작성일: 2026-12-25
근거: `docs/superpowers/specs/2026-07-12-public-service-roadmap-design.md` 서브프로젝트 A (OCR 엔진/배포 결정)

## 판정

**Apple Vision 유지 (macOS 호스팅).** 로컬 무료 엔진 3종은 모두 탈락했다.

판정 규칙은 실측 전에 고정했다.

> 후보의 놓침률이 4세트 모두 Vision 대비 +1%p 이내면 교체 가능, 아니면 Vision 유지.
> 추가율과 처리 시간은 기록만 하고 판정에 쓰지 않는다.

- PaddleOCR: 2010 세트만 통과(+0.5%p). 나머지 3세트는 +2.6 ~ +11.2%p로 탈락.
- EasyOCR: 4세트 모두 탈락(+6.5 ~ +16.1%p).
- Tesseract: 4세트 모두 탈락(놓침률 30 ~ 71%).

같은 Mac 안의 다른 Apple 인식기인 LiveText도 쟀다. Vision과 ±1%p 안에서 엇갈려 우열이 없다. 바꿀 이유가 없어 기본 엔진은 Vision 그대로 둔다.

## 결과 (원시 OCR 지점, micro 집계)

놓침률 = 정답 글자 중 못 읽은 비율(순서 무관). 괄호는 Vision 대비 차이(%p).

| 세트 | Vision | LiveText | PaddleOCR | EasyOCR | Tesseract |
|------|--------|----------|-----------|---------|-----------|
| 2010 | 0.98% | 1.17% (+0.19) | 1.53% (+0.55) | 7.54% (+6.56) | 49.41% (+48.43) |
| 1990 | 4.36% | 4.82% (+0.46) | 7.03% (+2.67) | 12.95% (+8.59) | 44.36% (+40.00) |
| 1980 | 4.80% | 4.47% (-0.33) | 7.60% (+2.80) | 13.69% (+8.89) | 29.61% (+24.81) |
| b1980 | 17.77% | 16.89% (-0.88) | 29.01% (+11.24) | 33.86% (+16.09) | 70.83% (+53.06) |

추가율 = 정답에 없는 글자를 만들어 낸 비율 (정답 글자 수 대비).

| 세트 | Vision | LiveText | PaddleOCR | EasyOCR | Tesseract |
|------|--------|----------|-----------|---------|-----------|
| 2010 | 3.67% | 3.81% | 3.89% | 8.97% | 18.52% |
| 1990 | 9.17% | 9.61% | 9.52% | 15.21% | 16.47% |
| 1980 | 7.22% | 7.02% | 5.65% | 14.97% | 12.54% |
| b1980 | 19.85% | 20.14% | 16.13% | 37.94% | 24.45% |

페이지당 처리 시간(초, 참고용): Vision 0.6~0.8 / LiveText 0.4~0.5 / PaddleOCR 8.8~11.6 / EasyOCR 15.8~25.6 / Tesseract 0.7~1.0.

- 전 실행 오류 0건, LiveText 빈 출력 페이지 0건.
- Vision 놓침률은 2026-07-17 재측정값(0.0098 / 0.0436 / 0.0480 / 0.1777)과 일치한다.

## 실행 조건

- 데이터: AI Hub dataSetSn=71299 Validation 4세트, 각 앞 50페이지 (`--limit 50 --label-format aihub`). dataset_hash는 엔진 간 동일(2010 `7332652ce152`, 1990 `ac394b157e98`, 1980 `b32da7416aa7`, b1980 `dd369ed77f6e`).
- 명령: `python scripts/bench_ocr.py <이미지> <라벨> --label-format aihub --limit 50 --engine <엔진> -o <리포트>`
- 환경: macOS 26.5, Python 3.13.0, CPU 실행(GPU 없음). 전부 로컬 실행이라 외부 전송 없음.
- 엔진 버전과 설정:
  - Vision: ocrmac 1.0.1, VNRecognizeTextRequest 리비전 3(이 OS의 최신), accurate, `ko-KR`
  - LiveText: ocrmac 1.0.1 `framework="livetext"`, `ko-KR`, 줄 단위
  - PaddleOCR 3.8.0 (paddlepaddle 3.3.1): `PP-OCRv5_mobile_det` + `korean_PP-OCRv5_mobile_rec`, 방향 분류와 문서 펴기 끔
  - EasyOCR 1.7.2 (torch 2.16.0): `["ko", "en"]`, CPU
  - Tesseract 5.5.1: `kor` (brew tesseract-lang 4.1.0, tessdata_fast)
- 원본 리포트: `bench_data/reports/engine-compare/<엔진>-<세트>.jsonl` (gitignore). run_id는 각 파일 첫 줄 run_meta에 있다.

## 한계 (결론을 읽을 때 주의)

1. **속도는 엄밀한 비교가 아니다.** Vision, Tesseract, PaddleOCR, EasyOCR 4종은 동시에 돌려 서로 느려졌다. LiveText만 단독 실행이다.
2. **PaddleOCR server 검출 모델은 재지 않았다.** CPU에서 페이지당 231~277초(3장 실측)라 50페이지 실측에서 뺐다. GPU 서버에서는 속도와 정확도가 달라질 수 있다. 이번 판정은 "CPU에서 돌릴 수 있는 무료 엔진"에 한정된다.
3. **엔진별 설정은 기본값 1개씩만 시험했다.** 전처리, 해상도 조정, 모델 변형(Tesseract tessdata_best 등)은 시험하지 않았다.
4. **표본은 공공문서 양식이다.** 제품의 실제 입력인 한글 책 본문에서 같은 순위가 나오는지는 확인하지 못했다(책 정답셋 없음).
5. **세트별 앞 50페이지**라 무작위 표본이 아니다. 놓침률은 순서 무관 지표라 위치가 틀린 오인식을 놓친다(2026-07-17 지표 설계의 알려진 한계).

## 다음 단계

- 호스팅은 macOS(Vision 유지)를 전제로 로드맵 서브프로젝트 A를 진행한다.
- Vision 위에서 개선할 여지: 최신 문서(놓침 1%)는 여유가 작고, 옛 문서(b1980 놓침 18%)가 크다.
  - 후보 1: `VNRecognizeDocumentsRequest`(이 OS의 Vision에 존재 확인, ocrmac 미지원이라 직접 호출 필요).
  - 후보 2: 전처리 재평가(#13) — 재압축 교란 제거 후 기울어진/저화질 표본으로.
  - 후보 3: LLM 보정 가성비 실측(#15).
