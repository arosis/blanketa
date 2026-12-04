#!/bin/bash
# Builds "Blanketa.app" into build/: Swift shell + bundled Python server + macsign.
set -euo pipefail
# The built app takes its rights from the caller; nothing in it may be writable by everyone.
umask 022
cd "$(dirname "$0")"
VERSION=$(cat VERSION)
V=vendor/zfo-editor-src/zfo-editor-0.3.2
APP="build/Blanketa.app"
[ -x .venv/bin/dmgbuild ] || { echo "missing dmgbuild: .venv/bin/pip install --require-hashes -r requirements-mac-package.txt" >&2; exit 1; }

.venv/bin/pyinstaller --noconfirm --clean --log-level WARN --onedir --name zfo-server \
  --distpath build/dist --workpath build/work --specpath build \
  --add-data "$PWD/$V/xslt:$V/xslt" --add-data "$PWD/$V/scripts:$V/scripts" --add-data "$PWD/$V/styles:$V/styles" \
  --add-data "$PWD/ui:ui" --add-data "$PWD/vendor/pdfjs:vendor/pdfjs" --add-data "$PWD/VERSION:." \
  --collect-all pyhanko --collect-all pyhanko_certvalidator --collect-all uharfbuzz --collect-submodules fontTools --collect-data tzdata --collect-data certifi \
  --collect-submodules zfoengine --hidden-import lxml._elementpath --hidden-import pkcs11_helper --collect-all pkcs11 app.py

# The Swift parts target the oldest macOS Info.plist promises; otherwise swiftc targets the build machine's own.
MACOS_TARGET="arm64-apple-macos$(plutil -extract LSMinimumSystemVersion raw macapp/Info.plist)"
swiftc -O -suppress-warnings -target "$MACOS_TARGET" macsign/macsign.swift -o macsign/macsign
swiftc -O -suppress-warnings -target "$MACOS_TARGET" macapp/main.swift -o build/blanketa

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp macapp/Info.plist "$APP/Contents/Info.plist"
# The version shown in Finder and "About" comes from VERSION, like the package names.
plutil -replace CFBundleShortVersionString -string "$VERSION" "$APP/Contents/Info.plist"
plutil -replace CFBundleVersion -string "$VERSION" "$APP/Contents/Info.plist"
cp build/blanketa "$APP/Contents/MacOS/Blanketa"
cp macsign/macsign "$APP/Contents/Resources/macsign"
cp assets/blanketa.icns "$APP/Contents/Resources/blanketa.icns"
cp -R build/dist/zfo-server "$APP/Contents/Resources/zfo-server"
mkdir -p "$APP/Contents/Resources/update"
cp packaging/update/swap.sh "$APP/Contents/Resources/update/swap.sh"
# GPL/LGPL: licence texts and the source of the modified library travel with the app.
L="$APP/Contents/Resources/Licence"
mkdir -p "$L/zfoengine"
cp LICENSE THIRD-PARTY-NOTICES.md "$L/"
cp zfoengine/*.py zfoengine/LICENSE "$L/zfoengine/"
cp vendor/pdfjs/LICENSE "$L/pdfjs-LICENSE"
codesign --force --deep --sign - "$APP"
echo "built: $APP"

# Download packages: a zip (keeps the app's signature and attributes) and a disk image.
mkdir -p dist
rm -f "dist/Blanketa-$VERSION-macos.zip" "dist/Blanketa-$VERSION-macos.dmg"
ditto -c -k --keepParent "$APP" "dist/Blanketa-$VERSION-macos.zip"
rm -rf build/dmg && mkdir -p build/dmg
swift packaging/macos/dmg-background.swift packaging/macos/dmg-layout.json build/dmg/background.png build/dmg/background@2x.png
tiffutil -cathidpicheck build/dmg/background.png build/dmg/background@2x.png -out build/dmg/background.tiff
.venv/bin/dmgbuild -s packaging/macos/dmg_settings.py -D app="$APP" -D background=build/dmg/background.tiff \
  -D layout=packaging/macos/dmg-layout.json Blanketa "dist/Blanketa-$VERSION-macos.dmg"
echo "packaged: dist/Blanketa-$VERSION-macos.zip, dist/Blanketa-$VERSION-macos.dmg"
