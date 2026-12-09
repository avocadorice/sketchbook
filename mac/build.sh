#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
app="${1:-$HOME/Applications/Excalidraw.app}"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
clang -fobjc-arc -fno-modules -O2 -mmacosx-version-min=14 -framework Cocoa -framework WebKit mac/Sketchbook.m -o "$app/Contents/MacOS/Sketchbook"

# Use the same upstream app artwork as the hosted web app.
icon_work="$(mktemp -d)"
trap 'rm -rf "$icon_work"' EXIT
iconset="$icon_work/Excalidraw.iconset"
mkdir "$iconset"
for size in 16 32 128 256; do
  sips -z "$size" "$size" public/excalidraw-512.png --out "$iconset/icon_${size}x${size}.png" >/dev/null
  double=$((size * 2))
  sips -z "$double" "$double" public/excalidraw-512.png --out "$iconset/icon_${size}x${size}@2x.png" >/dev/null
done
cp public/excalidraw-512.png "$iconset/icon_512x512.png"
sips -z 1024 1024 public/excalidraw-512.png --out "$iconset/icon_512x512@2x.png" >/dev/null
iconutil -c icns -o "$app/Contents/Resources/Excalidraw.icns" "$iconset"

cat > "$app/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleExecutable</key>
  <string>Sketchbook</string>
  <key>CFBundleIdentifier</key>
  <string>com.barney.sketchbook.app</string>
  <key>CFBundleName</key>
  <string>Excalidraw</string>
  <key>CFBundleDisplayName</key>
  <string>Excalidraw</string>
  <key>CFBundleAlternateNames</key>
  <array>
    <string>Caldraw</string>
    <string>Xcalidraw</string>
  </array>
  <key>CFBundleIconFile</key>
  <string>Excalidraw.icns</string>
  <key>CFBundleURLTypes</key>
  <array>
    <dict>
      <key>CFBundleURLName</key>
      <string>com.barney.sketchbook.app</string>
      <key>CFBundleURLSchemes</key>
      <array>
        <string>barney-sketchbook</string>
      </array>
    </dict>
  </array>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>1.0</string>
  <key>LSMinimumSystemVersion</key>
  <string>14.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
</dict>
</plist>
PLIST
if [ -n "${SKETCHBOOK_URL:-}" ]; then
  /usr/libexec/PlistBuddy -c "Add :SketchbookURL string $SKETCHBOOK_URL" "$app/Contents/Info.plist"
fi
codesign --force --deep --sign - "$app"
printf '%s\n' "$app"
