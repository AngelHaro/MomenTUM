#!/bin/bash
# Build from reviewed inputs only. The runtime must be a self-contained arm64 executable.
set -euo pipefail
: "${SIGNING_IDENTITY:?Developer ID Application identity required}" "${NOTARY_PROFILE:?notarytool keychain profile required}"
if [[ $# != 6 ]]; then
  echo "Usage: build-release.sh model.gguf llama-cli licenses-directory system.txt version output.dmg" >&2
  exit 2
fi
model=$1
runtime=$2
licenses=$3
system_prompt=$4
version=$5
output=$6
[[ -s "$model" && -x "$runtime" && -d "$licenses" && -s "$system_prompt" && ! -e "$output" ]]
lipo -verify_arch arm64 "$runtime"
if otool -L "$runtime" | tail -n +2 | awk '{print $1}' | grep -Ev '^(/System/Library/|/usr/lib/)' ; then
  echo "Runtime has dependencies outside macOS. Supply a self-contained build." >&2
  exit 1
fi
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
app="$stage/image/MomenTUM Model.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
cp "$model" "$app/Contents/Resources/model.gguf"
cp "$runtime" "$app/Contents/MacOS/llama-cli"
cp -R "$licenses" "$app/Contents/Resources/Licenses"
cp "$system_prompt" "$app/Contents/Resources/system.txt"
swiftc -parse-as-library -O -target arm64-apple-macos13.0 "$(dirname "$0")/ModelChat.swift" -o "$app/Contents/MacOS/ModelChat"
plist="$app/Contents/Info.plist"
plutil -create xml1 "$plist"
for item in CFBundleExecutable:ModelChat CFBundleIdentifier:org.momentum.localmodel CFBundlePackageType:APPL LSMinimumSystemVersion:13.0 "CFBundleVersion:$version"; do
  plutil -insert "${item%%:*}" -string "${item#*:}" "$plist"
done
codesign --force --timestamp --options runtime -s "$SIGNING_IDENTITY" "$app/Contents/MacOS/llama-cli"
codesign --force --timestamp --options runtime -s "$SIGNING_IDENTITY" "$app"
codesign --verify --deep --strict "$app"
ditto -c -k --keepParent "$app" "$stage/app.zip"
xcrun notarytool submit "$stage/app.zip" --keychain-profile "$NOTARY_PROFILE" --wait
xcrun stapler staple "$app"
spctl --assess --type execute "$app"
hdiutil create -quiet -format UDZO -srcfolder "$stage/image" "$stage/model.dmg"
codesign --timestamp -s "$SIGNING_IDENTITY" "$stage/model.dmg"
xcrun notarytool submit "$stage/model.dmg" --keychain-profile "$NOTARY_PROFILE" --wait
xcrun stapler staple "$stage/model.dmg"
xcrun stapler validate "$stage/model.dmg"
mv "$stage/model.dmg" "$output"
