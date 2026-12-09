"""Keep the Windows native caption in sync with the local ADS workbench."""

import ctypes
import json
import logging
import re
import sys


logger = logging.getLogger("desktop.caption")
_THEME_SCRIPT = """(() => {
    const app = new URL(%s);
    if (location.origin !== app.origin || location.pathname !== app.pathname) return;
    const root = document.documentElement;
    const sync = () => {
        const colors = getComputedStyle(root);
        window.pywebview.api.set_ads_caption(
            colors.getPropertyValue('--bg-card').trim(),
            colors.getPropertyValue('--text').trim(),
            root.dataset.theme !== 'light'
        ).catch(() => {});
    };
    new MutationObserver(sync).observe(root, {attributes: true, attributeFilter: ['data-theme']});
    sync();
})()"""


def _colorref(color):
    if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise ValueError("Expected a CSS hex color")
    red, green, blue = bytes.fromhex(color[1:])
    return red | (green << 8) | (blue << 16)


def _apply_caption(hwnd, background, foreground, dark):
    def set_attribute(attribute, value):
        value = ctypes.c_uint32(value)
        return ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd), attribute, ctypes.byref(value), ctypes.sizeof(value)
        ) == 0

    # Windows 10 supports dark captions on recent builds; Windows 11 also allows exact colors.
    if not set_attribute(20, int(dark)):
        set_attribute(19, int(dark))
    set_attribute(35, background)  # DWMWA_CAPTION_COLOR
    set_attribute(36, foreground)  # DWMWA_TEXT_COLOR


def bind_caption_theme(window, app_url):
    if sys.platform != "win32":
        return

    def apply(background, foreground, dark):
        try:
            native = window.native
            if native is not None:
                _apply_caption(native.Handle.ToInt64(), _colorref(background), _colorref(foreground), dark)
        except (AttributeError, OSError, ValueError):
            logger.debug("Native caption colors unavailable", exc_info=True)

    def set_ads_caption(background, foreground, dark):
        if type(dark) is bool and (window.get_current_url() or "").split("#", 1)[0].split("?", 1)[0] == app_url:
            apply(background, foreground, dark)

    def register_theme_observer():
        try:
            window.run_js(_THEME_SCRIPT % json.dumps(app_url))
        except Exception:
            # Navigation or shutdown can interrupt injection. The window can still be used.
            logger.debug("Caption theme observer unavailable", exc_info=True)

    def apply_loading_theme():
        apply("#181818", "#f0f0f0", True)

    window.expose(set_ads_caption)
    window.events.before_show += apply_loading_theme
    window.events.loaded += register_theme_observer
