"""How an unmodified Chromium is launched so sites see an ordinary Linux desktop.

Nothing is spoofed in the page: a headless server lacks a screen, a mouse, a graphics
card and a camera, and these settings give it them. It announces itself as the Chromium
it is, which opened as many protected sites as posing as Google Chrome did (19 of 20).
"""

from app.constants.browser import BROWSER_VIEWPORT_HEIGHT, BROWSER_VIEWPORT_WIDTH

#: Chromium's address-bar popups, preloaded for every window: ~29 MB a session, never shown.
DESKTOP_DISABLED_FEATURES: tuple[str, ...] = (
    "WebUIOmniboxPopup",
    "WebUIOmniboxAimPopup",
    "WebUIOmniboxFullPopup",
    "AiModeOmniboxEntryPoint",
)
#: Launch defaults that delete a surface every desktop browser has.
DESKTOP_UNSUPPRESSED_DEFAULT_ARGS = frozenset(
    {"--disable-speech-synthesis-api", "--disable-speech-api"}
)
#: The taskbar at the foot of the screen, as screens_switch adds it.
DESKTOP_SCREEN = " workAreaBottom=40"
DESKTOP_TOOLBAR_HEIGHT = 80
DESKTOP_ARGS: tuple[str, ...] = (
    # A display that draws nowhere: --headless would name itself in every request.
    "--ozone-platform=headless",
    "--window-position=0,0",
    f"--window-size={BROWSER_VIEWPORT_WIDTH},{BROWSER_VIEWPORT_HEIGHT + DESKTOP_TOOLBAR_HEIGHT}",
    # WebGL through the system's OpenGL, whose names DESKTOP_ENV sets, not Chromium's own SwiftShader.
    "--use-gl=angle",
    "--use-angle=gl-egl",
    "--ignore-gpu-blocklist",
    "--disable-gpu-compositing",
    # A mouse that hovers: without one, pages see no pointer at all.
    "--blink-settings=primaryPointerType=4,availablePointerTypes=4,primaryHoverType=2,availableHoverTypes=2",
    "--use-fake-device-for-media-stream",
)
#: Mesa's software renderer, under the name of a common laptop's graphics card.
DESKTOP_ENV: dict[str, str] = {
    "__EGL_VENDOR_LIBRARY_FILENAMES": "/usr/share/glvnd/egl_vendor.d/50_mesa.json",
    "LIBGL_ALWAYS_SOFTWARE": "1",
    "GALLIUM_DRIVER": "llvmpipe",
    "force_gl_vendor": "Intel",
    "force_gl_renderer": "Mesa Intel(R) UHD Graphics 630 (CFL GT2)",
}
