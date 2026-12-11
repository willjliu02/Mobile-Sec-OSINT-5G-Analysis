"""Color key shared by the terminal, the map, and the README."""

LEGEND = (
    "green   GPS truth",
    "blue    method A point and uncertainty disk",
    "orange  method B when its point differs from A",
    "purple  method C ring (r_min_m to r_max_m)",
    "teal    method R point and uncertainty disk",
    "line    only one of est_lat / est_lon; horizontal means latitude, vertical means longitude, drawn through the truth's other coordinate",
)


def format_legend() -> str:
    return "legend:\n" + "\n".join(f"  {line}" for line in LEGEND)
