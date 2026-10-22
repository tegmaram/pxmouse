# assets/

pxmouse ships **no manufacturer artwork**. Without anything here the UI draws a neutral mouse silhouette and
the project's own mark.

`assets/local/` (git-ignored) is where you can put your own, for your own copy only:

| file | effect |
|---|---|
| `mouse-364.png`, `mouse-728.png` | top-view photo of your mouse (1x / 2x), transparent background |
| `use-logitech-mark` (empty file) | draw the Logitech G mark in the sidebar instead of the project's mark |

`python3 tools/fetch_assets.py` downloads and prepares the official product render for you (personal use).
Set `PXMOUSE_NO_LOCAL_ASSETS=1` to ignore `assets/local/` (that is how the README screenshots are made).
