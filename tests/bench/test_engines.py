from img2txt.bench.engines import to_vision_line


def test_to_vision_line_flips_to_bottom_left_origin() -> None:
    line = to_vision_line("가", 0.9, (100, 50, 300, 150), (1000, 500))

    assert (line.x, line.width) == (0.1, 0.2)
    assert line.height == 0.2
    assert abs(line.y - 0.7) < 1e-9
    assert abs(line.y_center - 0.8) < 1e-9


def test_top_box_sorts_above_bottom_box() -> None:
    top = to_vision_line("위", 1.0, (0, 0, 10, 10), (100, 100))
    bottom = to_vision_line("아래", 1.0, (0, 80, 10, 90), (100, 100))

    assert top.y_center > bottom.y_center
