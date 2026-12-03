import json
import os.path

app = defines["app"]  # noqa: F821 - dmgbuild runs this file with its -D values as `defines`
with open(defines["layout"], encoding="utf-8") as layout_file:  # noqa: F821
    layout = json.load(layout_file)

format = "UDZO"
files = [app]
symlinks = {"Aplikace": "/Applications"}
hide_extensions = [os.path.basename(app)]
background = defines["background"]  # noqa: F821
window_rect = ((200, 120), (layout["width"], layout["height"]))
icon_size = layout["icon_size"]
text_size = 13
icon_locations = {os.path.basename(app): (layout["app_x"], layout["row_y"]),
                  "Aplikace": (layout["shortcut_x"], layout["row_y"])}
show_status_bar = False
show_tab_view = False
show_toolbar = False
show_pathbar = False
show_sidebar = False
