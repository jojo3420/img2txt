"""벤치용 후보 OCR 엔진 어댑터: 결과를 Vision과 같은 OcrLine 좌표계로 맞춘다.

좌표는 Vision 정규화 좌표(0~1, 좌하단 원점)로 변환해 layout.analyze_page를 그대로 쓴다.
엔진 패키지는 무겁고 선택 설치라 지연 임포트한다.
"""
from __future__ import annotations

import functools
import os
import time
from pathlib import Path
from typing import Callable

from img2txt.ocr import OCR_LANGUAGE, OcrLine, Page, sort_lines_top_to_bottom

# brew tesseract-lang이 kor 모델을 기본 tessdata가 아닌 자기 keg 안에 둔다
TESSDATA_DIR_ENV = "IMG2TXT_TESSDATA"
DEFAULT_TESSDATA_DIR = "/opt/homebrew/opt/tesseract-lang/share/tessdata"
TESSERACT_LANG = "kor"
EASYOCR_LANGS = ["ko", "en"]
# ocrmac LiveText는 run loop를 10초만 돌고, 넘기면 예외 없이 빈 결과를 돌려준다
LIVETEXT_TIMEOUT_S = 10.0

# CPU에서 server 검출 모델은 페이지당 약 4분이라 실사용 불가 -> mobile 검출 사용
PADDLE_DET_MODEL = "PP-OCRv5_mobile_det"
PADDLE_REC_MODEL = "korean_PP-OCRv5_mobile_rec"

ENGINE_CONFIGS: dict[str, dict[str, str]] = {
    "vision": {"lang": OCR_LANGUAGE},
    "livetext": {"lang": OCR_LANGUAGE, "unit": "line"},
    "visiondoc": {"lang": OCR_LANGUAGE, "request": "VNRecognizeDocumentsRequest", "block": "line"},
    "tesseract": {"lang": TESSERACT_LANG},
    "paddle": {"det": PADDLE_DET_MODEL, "rec": PADDLE_REC_MODEL},
    "easyocr": {"langs": ",".join(EASYOCR_LANGS)},
}

Box = tuple[float, float, float, float]  # 픽셀 좌상단 원점 (x0, y0, x1, y1)


def to_vision_line(text: str, confidence: float, box: Box, size: tuple[int, int]) -> OcrLine:
    """픽셀 박스(좌상단 원점)를 Vision 정규화 좌표(좌하단 원점) OcrLine으로 바꾼다."""
    width, height = size
    x0, y0, x1, y1 = box
    return OcrLine(
        text=text,
        confidence=confidence,
        x=x0 / width,
        y=1.0 - y1 / height,
        width=(x1 - x0) / width,
        height=(y1 - y0) / height,
    )


def _load_rgb(image_path: Path):
    from PIL import Image, ImageOps

    with Image.open(image_path) as image:
        return ImageOps.exif_transpose(image).convert("RGB")


def _quad_to_box(points) -> Box:
    xs = [float(p[0]) for p in points]
    ys = [float(p[1]) for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _tesseract_lines(image) -> list[tuple[str, float, Box]]:
    import pytesseract

    tessdata_dir = os.environ.get(TESSDATA_DIR_ENV, DEFAULT_TESSDATA_DIR)
    data = pytesseract.image_to_data(
        image,
        lang=TESSERACT_LANG,
        config=f'--tessdata-dir "{tessdata_dir}"',
        output_type=pytesseract.Output.DICT,
    )
    grouped: dict[tuple[int, int, int], list[int]] = {}
    for i, word in enumerate(data["text"]):
        if word.strip() and float(data["conf"][i]) >= 0:
            key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
            grouped.setdefault(key, []).append(i)
    return [_merge_tesseract_words(data, idx) for idx in grouped.values()]


def _merge_tesseract_words(data: dict, idx: list[int]) -> tuple[str, float, Box]:
    text = " ".join(data["text"][i] for i in idx)
    conf = sum(float(data["conf"][i]) for i in idx) / len(idx) / 100.0
    box = (
        min(data["left"][i] for i in idx),
        min(data["top"][i] for i in idx),
        max(data["left"][i] + data["width"][i] for i in idx),
        max(data["top"][i] + data["height"][i] for i in idx),
    )
    return text, conf, box


@functools.cache
def _paddle_engine():
    os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
    from paddleocr import PaddleOCR

    return PaddleOCR(
        text_detection_model_name=PADDLE_DET_MODEL,
        text_recognition_model_name=PADDLE_REC_MODEL,
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
    )


def _paddle_lines(image) -> list[tuple[str, float, Box]]:
    import numpy as np

    # PaddleOCR은 OpenCV 관례(BGR) 배열을 받는다
    result = _paddle_engine().predict(np.asarray(image)[:, :, ::-1])[0]
    return [
        (text, float(score), tuple(float(v) for v in box))
        for text, score, box in zip(result["rec_texts"], result["rec_scores"], result["rec_boxes"])
        if text.strip()
    ]


@functools.cache
def _easyocr_engine():
    import easyocr

    return easyocr.Reader(EASYOCR_LANGS, gpu=False, verbose=False)


def _easyocr_lines(image) -> list[tuple[str, float, Box]]:
    import numpy as np

    return [
        (text, float(conf), _quad_to_box(quad))
        for quad, text, conf in _easyocr_engine().readtext(np.asarray(image))
        if text.strip()
    ]


def _livetext_page(image, page_number: int) -> Page:
    from ocrmac import ocrmac

    # LiveText는 이미 Vision 정규화 좌표를 돌려주고 신뢰도는 항상 1.0이다
    started = time.monotonic()
    annotations = ocrmac.OCR(
        image, framework="livetext", language_preference=[OCR_LANGUAGE], unit="line"
    ).recognize()
    if not annotations and time.monotonic() - started >= LIVETEXT_TIMEOUT_S * 0.9:
        raise TimeoutError("LiveText 타임아웃으로 빈 결과")
    lines = [
        OcrLine(text=text, confidence=conf, x=x, y=y, width=w, height=h)
        for text, conf, (x, y, w, h) in annotations
        if text.strip()
    ]
    return Page(number=page_number, lines=sort_lines_top_to_bottom(lines))


# VNRecognizeDocumentsRequest는 ObjC 공개 헤더에 없는 클래스라 줄 블록 유형 값을 실측으로 확인했다
VISION_DOC_LINE_BLOCK_TYPE = 1 << 3
FULL_REGION = ((0.0, 0.0), (1.0, 1.0))


def _visiondoc_page(image, page_number: int) -> Page:
    import io

    import Vision
    from Foundation import NSData

    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    request = Vision.VNRecognizeDocumentsRequest.alloc().init()
    request.setRecognitionLanguages_([OCR_LANGUAGE])
    data = NSData.dataWithBytes_length_(buffer.getvalue(), len(buffer.getvalue()))
    handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, {})
    ok, error = handler.performRequests_error_([request], None)
    if not ok:
        raise RuntimeError(f"VNRecognizeDocumentsRequest 실패: {error}")
    lines = [
        line
        for document in request.results() or []
        for block in document.blocksWithTypes_inRegion_(VISION_DOC_LINE_BLOCK_TYPE, FULL_REGION)
        if (line := _visiondoc_line(block)) is not None
    ]
    return Page(number=page_number, lines=sort_lines_top_to_bottom(lines))


def _visiondoc_line(block) -> OcrLine | None:
    candidates = block.topCandidates_(1)
    if not candidates or not candidates[0].string().strip():
        return None
    box = block.boundingBox()
    return OcrLine(
        text=str(candidates[0].string()),
        confidence=float(candidates[0].confidence()),
        x=box.origin.x,
        y=box.origin.y,
        width=box.size.width,
        height=box.size.height,
    )


_PAGE_READERS: dict[str, Callable] = {"livetext": _livetext_page, "visiondoc": _visiondoc_page}

_LINE_READERS: dict[str, Callable] = {
    "tesseract": _tesseract_lines,
    "paddle": _paddle_lines,
    "easyocr": _easyocr_lines,
}


def recognize_with(engine: str, image_path: Path, page_number: int) -> Page:
    """후보 엔진으로 이미지 1장을 OCR해 위→아래로 정렬된 Page를 반환한다."""
    image = _load_rgb(image_path)
    if engine in _PAGE_READERS:
        return _PAGE_READERS[engine](image, page_number)
    lines = [
        to_vision_line(text, conf, box, image.size)
        for text, conf, box in _LINE_READERS[engine](image)
    ]
    return Page(number=page_number, lines=sort_lines_top_to_bottom(lines))
