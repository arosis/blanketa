import os.path

app = defines["app"]  # noqa: F821 - dmgbuild runs this file with its -D values as `defines`

format = "UDZO"
files = [app]
symlinks = {"Applications": "/Applications"}
background = defines["background"]  # noqa: F821
window_rect = ((200, 120), (640, 400))
icon_size = 128
text_size = 13
icon_locations = {os.path.basename(app): (160, 190), "Applications": (480, 190)}
show_status_bar = False
show_tab_view = False
show_toolbar = False
show_pathbar = False
show_sidebar = False
