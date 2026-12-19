#!/bin/bash
set -eu
umask 077
cd "$(dirname "$0")"
dest="$HOME/Library/Application Support/TraceReview/local"
mkdir -p "$dest"
temp="$(mktemp "$dest/encode.XXXXXXXX")"
trap 'rm -f "$temp"' EXIT
xcrun swiftc -O encode_zh.swift -o "$temp"
test "$(printf '["本地测试"]' | "$temp" | wc -c | tr -d ' ')" = 2560
mv "$temp" "$dest/encode-zh-v1"
echo "Installed $dest/encode-zh-v1"
