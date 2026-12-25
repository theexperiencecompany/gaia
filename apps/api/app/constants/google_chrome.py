"""The Google Chrome a browser host installs for itself when BROWSER_HOST_GOOGLE_CHROME is on.

Pinned, so an update is tested before it ships. Google keeps old versions in its pool and
publishes each one's SHA-256 in dists/stable/main/binary-<arch>/Packages.
"""

GOOGLE_CHROME_VERSION = "159.0.8154.112"
#: Debian's name for the machine -> the SHA-256 Google publishes for that package.
GOOGLE_CHROME_SHA256 = {
    "amd64": "41145cd1d7b45a1e6138cb5dd57af3ceadd500693c011638c9befc8be8cede84",
    "arm64": "532edb79c34742f2c1a474581ac519c0bcb9fa0a9428e69aa581334e52646d5b",
}
GOOGLE_CHROME_POOL = (
    "https://dl.google.com/linux/chrome/deb/pool/main/g/google-chrome-stable/"
    "google-chrome-stable_{version}-1_{arch}.deb"
)
#: Where the package puts the browser itself, past the wrapper that adds flags.
GOOGLE_CHROME_BINARY = "opt/google/chrome/chrome"
