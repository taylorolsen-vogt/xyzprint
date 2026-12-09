#!/bin/zsh
# Builds xyzprint.app into ~/Applications (like Clien). Run again after changing xyzprint.swift or icon.swift;
# changes to the Python server or the page need no rebuild (Restart Server in the app's menu, or quit and reopen).
set -euo pipefail
here=${0:A:h}
project=${here:h}
app="$HOME/Applications/xyzprint.app"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
swiftc -O -o "$app/Contents/MacOS/xyzprint" "$here/xyzprint.swift" -framework Cocoa -framework WebKit

swiftc -O -o "$work/icon" "$here/icon.swift" -framework Cocoa
"$work/icon" "$work/icon-1024.png" > /dev/null
mkdir "$work/xyzprint.iconset"
for size in 16 32 128 256 512; do
  sips -z $size $size "$work/icon-1024.png" --out "$work/xyzprint.iconset/icon_${size}x${size}.png" > /dev/null
  sips -z $((size * 2)) $((size * 2)) "$work/icon-1024.png" --out "$work/xyzprint.iconset/icon_${size}x${size}@2x.png" > /dev/null
done
iconutil -c icns -o "$app/Contents/Resources/xyzprint.icns" "$work/xyzprint.iconset"
cp "$work/icon-1024.png" "$here/icon-1024.png"

cat > "$app/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>xyzprint</string>
  <key>CFBundleDisplayName</key><string>xyzprint</string>
  <key>CFBundleIdentifier</key><string>io.github.xyzprint</string>
  <key>CFBundleExecutable</key><string>xyzprint</string>
  <key>CFBundleIconFile</key><string>xyzprint</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>XYZPrintProjectPath</key><string>$project</string>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict></plist>
PLIST

codesign --force --sign - "$app" > /dev/null 2>&1 || true
touch "$app"
echo "$app"
