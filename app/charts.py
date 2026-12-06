from __future__ import annotations

from typing import Sequence


def line_chart(
    values: Sequence[tuple[str, int | float]],
    *,
    max_scale: int | float | None = None,
    has_data: bool | None = None,
) -> dict[str, object]:
    if not values:
        return {
            "points": "",
            "points_list": [],
            "ticks": [],
            "scale_ticks": [],
            "has_data": False,
        }

    left = 44
    right = 704
    top = 18
    bottom = 176
    max_value = max((value for _, value in values), default=0)
    scale = max(max_value if max_scale is None else max_scale, 1)
    denominator = max(len(values) - 1, 1)

    plotted = []
    for index, (label, value) in enumerate(values):
        x = left + (right - left) * index / denominator
        y = bottom - (bottom - top) * value / scale
        plotted.append(
            {
                "x": round(x, 1),
                "y": round(y, 1),
                "value": value,
                "label": label,
            }
        )

    tick_indices = sorted({0, len(plotted) // 2, len(plotted) - 1})
    return {
        "points": " ".join(f"{point['x']},{point['y']}" for point in plotted),
        "points_list": plotted,
        "ticks": [plotted[index] for index in tick_indices],
        "scale_ticks": [
            {"y": top, "value": scale},
            {"y": (top + bottom) / 2, "value": round(scale / 2)},
            {"y": bottom, "value": 0},
        ],
        "has_data": any(value for _, value in values) if has_data is None else has_data,
    }


def comparison_bars(
    values: Sequence[tuple[str, int | float]],
    *,
    max_scale: int | float | None = None,
) -> list[dict[str, object]]:
    maximum = max_scale or max((value for _, value in values), default=0)
    return [
        {
            "label": label,
            "value": value,
            "width": round(value / maximum * 100) if maximum else 0,
        }
        for label, value in values
    ]
