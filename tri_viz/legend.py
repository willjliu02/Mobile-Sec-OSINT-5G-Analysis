"""Color key shared by the terminal, the map, and the README."""

LEGEND = (
    "green     GPS truth",
    "blue      method A point and uncertainty disk",
    "sky       method A+ when its point differs from A",
    "orange    method B when its point differs from A",
    "gold      method B+ when its point differs from B",
    "purple    method C ring (r_min_m to r_max_m)",
    "lavender  method C+ when it differs from C",
    "teal      method R point and uncertainty disk",
    "mint      method R+ when its point differs from R",
    "line      only one of est_lat / est_lon; horizontal means latitude, vertical means longitude, drawn through the truth's other coordinate",
)


def format_legend() -> str:
    return "legend:\n" + "\n".join(f"  {line}" for line in LEGEND)
