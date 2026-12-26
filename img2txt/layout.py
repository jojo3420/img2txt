"""페이지 레이아웃 분석: 꼬리말 식별, 그림 속 글자 제거, 제목 분류, 문단 시작 감지."""
from __future__ import annotations

import logging
import re
import statistics
from dataclasses import dataclass, field

from img2txt.ocr import OcrLine, Page

logger = logging.getLogger(__name__)

# 캘리브레이션 근거 (2026-07-07, scripts/dump_coords.py로 페이지 2/3/9/10/28 실측):
#   꼬리말 yc: 짝수(24/16/42)=0.067~0.068, 홀수(Chapter)=0.065~0.068 (최대 0.068)
#   본문 최저 yc: p10=0.118, p2=0.128, p28=0.112, p9=0.123 (최소 0.112)
#   꼬리말 w: 숫자형(p2/10/28)=0.217~0.225, Chapter형(p9)=0.281
#   본문 최대 w: p2/10/28/3/9 = 0.831~0.881 (평균 0.848)
#   본문 h 최대/중앙값: p2=0.026/0.023(1.13), p10=0.028/0.023(1.22), p28=0.027/0.022(1.23) (모두 1.26 미만 확인)
#   들여쓰기 x 차이: 평균 0.025, 절반=0.0125
FOOTER_BAND: float = 0.09              # 꼬리말 yc 최대(0.068) + 본문 최저 yc(0.112) 중간값
FOOTER_MAX_WIDTH_RATIO: float = 0.35   # Chapter형 꼬리말 0.281/0.848≈0.33 포함, 숫자형 0.22/0.85≈0.26
INDENT_MIN: float = 0.014              # 들여쓰기 차이(0.025) 절반, 안전 마진 적용
TITLE_HEIGHT_RATIO: float = 1.26       # 규칙: (제목h/본문h + 1.0) / 2 = (1.52+1.0)/2 = 1.26

# 그림 속 글자 캘리브레이션 근거 (2026-12-26, bench_data/book 30장 실측):
#   본문 h 0.019~0.029, 그래프 축-범례 h 0.009~0.014 (본문 대비 0.37~0.60), 폭 0.02~0.21
#   캡션 폭/본문 최대 폭 = 0.41, 각주 0.55 -> 폭 비율 0.3 미만만 후보
#   표 칸은 같은 높이에 3칸 이상 나란히 놓인다. 업로드 150장 실측에서 "3칸 이상 행에 속한 줄의 비율"은
#   표 묶음 11개가 0.93 이상, 제거된 그래프 묶음 18개가 0.63 이하였다
#   표와 그래프가 캡션만 사이에 두고 붙으면 한 묶음이 되어 표가 위험하다 -> 세로 간격으로 묶음을 나눈다
#   글자 칸으로 된 표(종목명 표, 칸 안에서 줄이 바뀌는 표)와 짧은 각주-참고문헌은 작고 짧지만 본문이다
#   -> 줄 전체가 숫자-기호인 줄이 절반 이상인 묶음만 그래프로 본다 (그래프 16묶음 실측 0.56~0.86)
WIDE_LINE_WIDTH_RATIO: float = 0.5     # 본문 줄 판정: 최대 폭의 절반 이상
SMALL_TEXT_HEIGHT_RATIO: float = 0.75  # 작은 글자: 본문 높이의 0.75배 미만
SMALL_TEXT_WIDTH_RATIO: float = 0.3    # 짧은 줄: 본문 최대 폭의 0.3배 미만
BLOCK_GAP: float = 0.05              # 묶음 분리 세로 간격: 표-캡션-그래프 사이는 떨어지고 그래프 안 라벨은 촘촘하다 (0.04~0.07에서 결과 동일)
FIGURE_MIN_LINES: int = 5              # 이보다 적은 묶음은 그림으로 보지 않는다 (각주 번호 등 보호)
TABLE_ROW_MIN_CELLS: int = 3           # 한 행에 이 수 이상 나란하면 표의 행
TABLE_ROW_FRACTION: float = 0.7        # 묶음의 이 비율 이상이 표의 행에 속하면 표로 보고 남긴다
NUMERIC_LINE_FRACTION: float = 0.5     # 묶음의 이 비율 이상이 숫자 줄이어야 그래프로 본다
_NUMERIC_LINE = re.compile(r"[-+−•.\s]*[\d.,:%/~\s-]+")


def _contains_digit(text: str) -> bool:
    """텍스트에 숫자가 포함되어 있는지 확인.

    Args:
        text: 검사할 텍스트.

    Returns:
        숫자가 포함되어 있으면 True, 아니면 False.
    """
    return any(character.isdigit() for character in text)


def split_footer(
    lines: list[OcrLine],
    footer_band: float = FOOTER_BAND,
    footer_max_width_ratio: float = FOOTER_MAX_WIDTH_RATIO,
) -> tuple[list[OcrLine], list[OcrLine]]:
    """줄 목록을 (본문, 꼬리말)로 나눈다 (스펙 규칙 2).

    꼬리말 = 최하단 띠 안 + (숫자 포함 또는 본문 대비 짧은 폭).
    보조 조건 탓에 꼬리말이 남는 실패는 허용, 본문 오삭제는 불허.
    """
    band_outside_widths = [l.width for l in lines if l.y_center >= footer_band]
    max_body_width = max(band_outside_widths, default=0.0)
    body: list[OcrLine] = []
    footer: list[OcrLine] = []

    for line in lines:
        in_band = line.y_center < footer_band
        is_short = max_body_width > 0.0 and line.width < max_body_width * footer_max_width_ratio

        if in_band and (_contains_digit(line.text) or is_short):
            footer.append(line)
        else:
            body.append(line)

    return body, footer


def _small_text_blocks(lines: list[OcrLine]) -> list[list[OcrLine]]:
    """'작고 짧은 줄' 묶음을 위→아래 순서로 돌려준다. 본문 줄이나 세로 빈틈을 만나면 묶음을 나눈다."""
    max_width = max(line.width for line in lines)
    body_height = statistics.median(
        l.height for l in lines if l.width >= max_width * WIDE_LINE_WIDTH_RATIO
    )
    blocks: list[list[OcrLine]] = [[]]
    for line in sorted(lines, key=lambda l: l.y_center, reverse=True):
        is_small = (
            line.height < body_height * SMALL_TEXT_HEIGHT_RATIO
            and line.width < max_width * SMALL_TEXT_WIDTH_RATIO
        )
        if is_small:
            if blocks[-1] and blocks[-1][-1].y_center - line.y_center > BLOCK_GAP:
                blocks.append([])
            blocks[-1].append(line)
        elif line.width >= max_width * WIDE_LINE_WIDTH_RATIO and blocks[-1]:
            blocks.append([])
    return [block for block in blocks if block]


def _in_table_row(line: OcrLine, lines: list[OcrLine]) -> bool:
    """같은 높이에 TABLE_ROW_MIN_CELLS칸 이상 나란히 놓인 줄인지 판정한다.

    OCR이 옆 칸을 한 줄로 합치면 그 줄은 묶음에서 빠지므로, 행의 칸 수는 페이지 전체 줄로 센다.
    """
    tolerance = line.height / 2
    row_size = sum(1 for other in lines if abs(other.y_center - line.y_center) <= tolerance)
    return row_size >= TABLE_ROW_MIN_CELLS


def _is_numeric_line(text: str) -> bool:
    """줄 전체가 숫자-기호인지 판정한다 (축 눈금, 값 라벨). 글자가 섞인 각주는 해당하지 않는다."""
    return _NUMERIC_LINE.fullmatch(text) is not None


def _is_figure_block(block: list[OcrLine], lines: list[OcrLine]) -> bool:
    """작고 짧은 줄 묶음이 그래프 속 글자인지 판정한다. 애매하면 본문에 남긴다."""
    if len(block) < FIGURE_MIN_LINES:
        return False
    numeric_fraction = sum(1 for line in block if _is_numeric_line(line.text)) / len(block)
    if numeric_fraction < NUMERIC_LINE_FRACTION:
        return False
    row_fraction = sum(1 for line in block if _in_table_row(line, lines)) / len(block)
    return row_fraction < TABLE_ROW_FRACTION


def split_figure_text(lines: list[OcrLine]) -> tuple[list[OcrLine], list[OcrLine]]:
    """줄 목록을 (본문, 그래프-도표 속 글자)로 나눈다.

    그래프의 축 숫자와 범례는 작고 짧은 숫자 위주의 줄이 흩어진 묶음으로 나타난다.
    행이 가지런하거나 글자 위주인 묶음은 표일 수 있으므로 본문에 남긴다 (본문 오삭제 불허).
    """
    if not lines:
        return [], []
    figure_ids: set[int] = set()
    for block in _small_text_blocks(lines):
        if _is_figure_block(block, lines):
            figure_ids.update(id(line) for line in block)
    body = [line for line in lines if id(line) not in figure_ids]
    figure = [line for line in lines if id(line) in figure_ids]
    return body, figure


@dataclass
class PageLayout:
    """레이아웃 분석이 끝난 페이지: 꼬리말 제거 + 페이지 내 문단 복원 결과."""

    number: int
    paragraphs: list[str]
    first_is_continuation: bool
    footer_lines: list[OcrLine] = field(default_factory=list)
    is_empty: bool = False
    figure_lines: list[OcrLine] = field(default_factory=list)


def analyze_page(
    page: Page,
    footer_band: float = FOOTER_BAND,
    footer_max_width_ratio: float = FOOTER_MAX_WIDTH_RATIO,
    indent_min: float = INDENT_MIN,
    title_height_ratio: float = TITLE_HEIGHT_RATIO,
) -> PageLayout:
    """페이지 하나를 분석한다: 꼬리말 제거, 제목 분류, 문단 그룹화 (스펙 규칙 2~4, 6)."""
    if not page.lines:
        return PageLayout(page.number, [], False, [], is_empty=True)
    body, footer = split_footer(page.lines, footer_band, footer_max_width_ratio)
    if not footer:
        logger.warning("페이지 %d: 꼬리말 후보 미감지, 제거 생략", page.number)
    body, figure = split_figure_text(body)
    if figure:
        logger.info("페이지 %d: 그림 속 글자 %d줄 제외", page.number, len(figure))
    if not body:
        return PageLayout(page.number, [], False, footer, is_empty=True, figure_lines=figure)

    median_height = statistics.median(line.height for line in body)
    title_flags = [line.height > median_height * title_height_ratio for line in body]
    # 여백 추정에 제목이 섞이면 기준이 왜곡된다 (스펙 규칙 3) — 제목 제외 최소 x
    non_title_x = [line.x for line, is_title in zip(body, title_flags) if not is_title]
    margin_x = min(non_title_x) if non_title_x else body[0].x

    paragraphs: list[str] = []
    current: list[str] = []
    current_is_title = False
    first_is_continuation = False
    for index, (line, is_title) in enumerate(zip(body, title_flags)):
        starts_new = is_title or line.x >= margin_x + indent_min
        if index == 0:
            first_is_continuation = not starts_new
        elif (starts_new and not (is_title and current_is_title)) or (is_title != current_is_title):
            # 문단 시작이거나 제목<->본문 전환이면 현재 문단을 닫는다.
            # 연속된 제목 줄(두 줄짜리 장 제목)은 하나의 제목 문단으로 합친다.
            paragraphs.append(" ".join(current))
            current = []
        current.append(line.text)
        current_is_title = is_title
    paragraphs.append(" ".join(current))
    return PageLayout(
        page.number, paragraphs, first_is_continuation, footer, is_empty=False, figure_lines=figure
    )
