#!/usr/bin/env bash
# Build the iOS app locally with Xcode (no EAS).
#
#   scripts/build-ios.sh sim      Release build for the iOS Simulator (used by e2e)
#   scripts/build-ios.sh device   Release build for a physical iPhone (team 7N4H4A28DG)
#
# Run `pnpm exec expo prebuild --platform ios` once first to create ios/.
# `ios/` is gitignored, so this script recreates the simulator keychain
# entitlements file it needs when missing.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IOS="$ROOT/ios"
TEAM_ID="${APPLE_TEAM_ID:-7N4H4A28DG}"
DERIVED_SIM="$IOS/build"
DERIVED_DEVICE="$IOS/build-device"
MODE="${1:-sim}"

if [ ! -d "$IOS/Gaia.xcworkspace" ]; then
  echo "ios/Gaia.xcworkspace is missing. Run: pnpm exec expo prebuild --platform ios" >&2
  exit 1
fi

write_sim_entitlements() {
  # The simulator reads entitlements from the ad-hoc signed binary. expo-secure-store
  # needs a keychain group there, so give the simulator build its own entitlements.
  cat > "$IOS/sim.entitlements" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>application-identifier</key>
  <string>io.heygaia.gaiamobile</string>
  <key>keychain-access-groups</key>
  <array>
    <string>io.heygaia.gaiamobile</string>
  </array>
</dict>
</plist>
PLIST
}

case "$MODE" in
  sim)
    write_sim_entitlements
    cd "$IOS"
    xcodebuild \
      -workspace Gaia.xcworkspace \
      -scheme Gaia \
      -configuration Release \
      -sdk iphonesimulator \
      -destination "platform=iOS Simulator,name=${MOBILE_SIM_DEVICE:-iPhone 17}" \
      -derivedDataPath "$DERIVED_SIM" \
      CODE_SIGN_ENTITLEMENTS="$IOS/sim.entitlements" \
      CODE_SIGN_IDENTITY="-" \
      build
    echo "Simulator app: $DERIVED_SIM/Build/Products/Release-iphonesimulator/Gaia.app"
    ;;
  device)
    cd "$IOS"
    xcodebuild \
      -workspace Gaia.xcworkspace \
      -scheme Gaia \
      -configuration Release \
      -destination "generic/platform=iOS" \
      -derivedDataPath "$DERIVED_DEVICE" \
      -allowProvisioningUpdates \
      DEVELOPMENT_TEAM="$TEAM_ID" \
      CODE_SIGN_STYLE=Automatic \
      build
    echo "Device app: $DERIVED_DEVICE/Build/Products/Release-iphoneos/Gaia.app"
    ;;
  *)
    echo "usage: $0 [sim|device]" >&2
    exit 2
    ;;
esac
