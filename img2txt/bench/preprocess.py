"""OCR 전처리 레버 (스펙 6절): 대비-확대-deskew 등 화질 레버와 합성 기울기 실험 레버.

설정값은 상수로 고정한다 (재현성). 각 레버는 독립 적용 전제.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

logger = logging.getLogger(__name__)

CONTRAST_FACTOR: float = 1.5
UPSCALE_FACTOR: float = 2.0
DESKEW_MAX_DEGREES: float = 3.0
DESKEW_STEP_DEGREES: float = 0.5
# 각도 탐색은 축소본에서 수행 (속도) — 판정 각도만 원본에 적용
DESKEW_SEARCH_WIDTH: int = 500
DESKEW_MIN_IMPROVEMENT: float = 1.05
BINARIZE_THRESHOLD: int = 128
WHITE: int = 255
EXIF_ORIENTATION_TAG: int = 0x0112
AUTOCONTRAST_CUTOFF: float = 1.0
UNSHARP_RADIUS: float = 2.0
UNSHARP_PERCENT: int = 150
MEDIAN_SIZE: int = 3
# 기울기 민감도 실험용 합성 기울기 (deskew 탐색 범위 3도 안)
SYNTHETIC_SKEW_DEGREES: float = 2.0


def _contrast(image: Image.Image) -> Image.Image:
    """대비 향상: 중간 톤을 벌려 글자-배경 경계를 강화한다."""
    return ImageEnhance.Contrast(image).enhance(CONTRAST_FACTOR)


def _upscale(image: Image.Image) -> Image.Image:
    """해상도 업스케일: LANCZOS 보간으로 UPSCALE_FACTOR배 확대."""
    new_size = (int(image.width * UPSCALE_FACTOR), int(image.height * UPSCALE_FACTOR))
    return image.resize(new_size, Image.Resampling.LANCZOS)


def _row_variance(image: Image.Image) -> float:
    """이진화된 행 합의 분산 — 텍스트 행이 수평일수록 커진다."""
    binary = image.point(lambda p: 0 if p < BINARIZE_THRESHOLD else 1)
    data = binary.tobytes()
    width, height = binary.size
    rows = [sum(data[y * width : (y + 1) * width]) for y in range(height)]
    mean = sum(rows) / len(rows)
    return sum((r - mean) ** 2 for r in rows) / len(rows)


def estimate_skew_degrees(image: Image.Image) -> float:
    """projection profile로 기울기 각도를 추정한다.

    후보 각도(-DESKEW_MAX~+DESKEW_MAX, DESKEW_STEP 간격)로 회전해 보고
    행 분산이 최대가 되는 각도를 반환한다 (그 각도만큼 회전하면 반듯해짐).

    저신뢰 필터: 0도 점수 대비 DESKEW_MIN_IMPROVEMENT(5%) 이상 개선되지 않으면
    원본 유지를 위해 0.0을 반환한다.
    """
    gray = image.convert("L")
    if gray.width > DESKEW_SEARCH_WIDTH:
        ratio = DESKEW_SEARCH_WIDTH / gray.width
        gray = gray.resize((DESKEW_SEARCH_WIDTH, max(1, int(gray.height * ratio))))

    zero_score = _row_variance(gray)
    best_angle = 0.0
    best_score = zero_score
    steps = int(DESKEW_MAX_DEGREES / DESKEW_STEP_DEGREES)
    for i in range(-steps, steps + 1):
        angle = i * DESKEW_STEP_DEGREES
        if angle == 0.0:
            continue
        candidate = gray.rotate(angle, expand=False, fillcolor=WHITE)
        score = _row_variance(candidate)
        if score > best_score:
            best_score = score
            best_angle = angle

    # 개선율 기준: 최고 점수가 0도 대비 DESKEW_MIN_IMPROVEMENT배 이상 아니면 원본 유지
    if best_score < zero_score * DESKEW_MIN_IMPROVEMENT:
        return 0.0
    return best_angle


def _deskew(image: Image.Image) -> Image.Image:
    """deskew: 추정 각도만큼 회전. 각도 0이면 원본 유지 (글자 잘림 방지)."""
    angle = estimate_skew_degrees(image)
    if angle == 0.0:
        return image
    logger.info("deskew 적용: %.1f도", angle)
    # 정수 255는 RGB에서 빨강(255, 0, 0)으로 해석된다
    return image.rotate(angle, expand=True, fillcolor="white")


def _autocontrast(image: Image.Image) -> Image.Image:
    """회색조로 바꾼 뒤 히스토그램 양끝을 잘라 명암 범위를 넓힌다 (바랜 옛 문서 대상)."""
    return ImageOps.autocontrast(image.convert("L"), cutoff=AUTOCONTRAST_CUTOFF)


def _sharpen(image: Image.Image) -> Image.Image:
    """언샤프 마스크로 흐린 글자 윤곽을 세운다."""
    return image.filter(ImageFilter.UnsharpMask(radius=UNSHARP_RADIUS, percent=UNSHARP_PERCENT))


def _denoise(image: Image.Image) -> Image.Image:
    """중앙값 필터로 점 잡음을 지운다."""
    return image.filter(ImageFilter.MedianFilter(size=MEDIAN_SIZE))


def _binarize(image: Image.Image) -> Image.Image:
    """고정 임계값 흑백 이진화."""
    return image.convert("L").point(lambda p: 0 if p < BINARIZE_THRESHOLD else WHITE)


def _skew(image: Image.Image) -> Image.Image:
    """실험용: 반듯한 표본을 일부러 기울여 OCR의 기울기 민감도를 잰다."""
    return image.rotate(SYNTHETIC_SKEW_DEGREES, expand=True, fillcolor="white")


def _skew_deskew(image: Image.Image) -> Image.Image:
    """실험용: 합성 기울기를 deskew가 되돌리는지 잰다."""
    return _deskew(_skew(image))


LEVERS: dict[str, Callable[[Image.Image], Image.Image]] = {
    "contrast": _contrast,
    "upscale": _upscale,
    "deskew": _deskew,
    "autocontrast": _autocontrast,
    "sharpen": _sharpen,
    "denoise": _denoise,
    "binarize": _binarize,
    "skew": _skew,
    "skew_deskew": _skew_deskew,
}

DESKEW_CONFIG: dict[str, float] = {
    "deskew_max_degrees": DESKEW_MAX_DEGREES,
    "deskew_step_degrees": DESKEW_STEP_DEGREES,
    "deskew_min_improvement": DESKEW_MIN_IMPROVEMENT,
}

LEVER_CONFIGS: dict[str, dict[str, float]] = {
    "contrast": {"contrast_factor": CONTRAST_FACTOR},
    "upscale": {"upscale_factor": UPSCALE_FACTOR},
    "deskew": DESKEW_CONFIG,
    "autocontrast": {"autocontrast_cutoff": AUTOCONTRAST_CUTOFF},
    "sharpen": {"unsharp_radius": UNSHARP_RADIUS, "unsharp_percent": UNSHARP_PERCENT},
    "denoise": {"median_size": MEDIAN_SIZE},
    "binarize": {"binarize_threshold": BINARIZE_THRESHOLD},
    "skew": {"synthetic_skew_degrees": SYNTHETIC_SKEW_DEGREES},
    "skew_deskew": {"synthetic_skew_degrees": SYNTHETIC_SKEW_DEGREES, **DESKEW_CONFIG},
}


def apply_lever(lever: str, image_path: Path, work_dir: Path) -> Path:
    """레버를 적용한 이미지를 work_dir에 저장하고 경로를 반환한다.

    Args:
        lever: LEVERS 키 중 하나.
        image_path: 원본 이미지 경로.
        work_dir: 전처리본 저장 디렉터리 (없으면 생성).

    Returns:
        전처리된 이미지 경로. 레버가 이미지를 바꾸지 않았으면 원본 경로.

    Raises:
        ValueError: 미등록 레버.
    """
    if lever not in LEVERS:
        raise ValueError(f"알 수 없는 전처리 레버: {lever} (지원: {sorted(LEVERS)})")
    work_dir.mkdir(parents=True, exist_ok=True)
    # 무손실 PNG로 저장한다: JPEG 재저장은 baseline에 없는 압축 손상을 섞는다
    out_path = work_dir / f"{image_path.stem}.png"
    with Image.open(image_path) as image:
        # PNG 저장은 EXIF 방향 태그를 버리므로 레버 적용 전에 바로 세운다
        already_upright = image.getexif().get(EXIF_ORIENTATION_TAG, 1) == 1
        upright = image if already_upright else ImageOps.exif_transpose(image)
        processed = LEVERS[lever](upright)
        if processed is image:
            return image_path
        processed.save(out_path)
    return out_path
