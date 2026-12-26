# GAIA Desktop

Electron desktop application for GAIA - Your Personal AI Assistant.

## Prerequisites

- Node.js 22+
- pnpm 10+
- The web app must be built first (`mise build:web`)

## Development

```bash
# Install dependencies
mise setup:desktop

# Run in development mode (requires web dev server at localhost:3000)
mise dev:desktop
```

## Building

```bash
# Build the desktop app (includes web build)
mise build:desktop

# Package without distributing (for testing)
mise pack:desktop
```

## Distribution

```bash
# Build for current platform
mise dist:desktop

# Platform-specific builds
mise dist:desktop:mac    # macOS (DMG + ZIP)
mise dist:desktop:win    # Windows (NSIS + Portable)
mise dist:desktop:linux  # Linux (AppImage + DEB + RPM)
```

## Architecture

```
┌─────────────────────────────────────────────┐
│              Electron Main Process          │
│  ┌─────────────────────────────────────┐    │
│  │     Next.js Standalone Server       │    │
│  │         (Port 5174+)                │    │
│  └─────────────────────────────────────┘    │
└─────────────────────────────────────────────┘
                    ↓
┌─────────────────────────────────────────────┐
│           BrowserWindow (Chromium)          │
│            loads localhost:5174             │
└─────────────────────────────────────────────┘
```

The desktop app runs the Next.js standalone server on port 5174 (or next available)
to avoid conflicts with the development server on port 3000.

## Project Structure

```
apps/desktop/
├── src/
│   ├── main/           # Electron main process
│   │   ├── index.ts    # App entry, window management
│   │   └── server.ts   # Next.js server launcher
│   └── preload/        # Preload scripts for IPC
│       └── index.ts    # Exposed APIs
├── resources/          # App icons and assets
├── electron-builder.yml
├── electron.vite.config.ts
└── package.json
```

## Icons

- `resources/icons/gaia.icon` - macOS app icon, an Icon Composer file. electron-builder compiles it, which needs Xcode 26
- `resources/icons/*.png`, `icon.ico` - Windows, Linux and the default dock icon, exported from it
- `resources/icons/trayTemplate*.png` - macOS menu bar icon
- `resources/app-icons/` - the other icons people can pick in settings
- `resources/dmg/` - the installer window's background

After changing `gaia.icon`, export every size and the Windows icon again:

```bash
ICTOOL="$(dirname "$(xcode-select -p)")/Applications/Icon Composer.app/Contents/Executables/ictool"
for size in 16 24 32 48 64 128 256 512 1024; do
  "$ICTOOL" resources/icons/gaia.icon --export-image --platform macOS --rendition Default \
    --width $size --height $size --scale 1 --output-file resources/icons/${size}x${size}.png
done
uv run --no-project --with pillow python -c "from PIL import Image; Image.open('resources/icons/256x256.png').save('resources/icons/icon.ico', sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])"
```

`512x512.png` is the dock icon, so afterwards shrink its art to 80% and centre it, for the 10% margin macOS icons have.

