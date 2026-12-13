#!/bin/bash
set -eu
cd "$(dirname "$0")"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
"${CXX:-c++}" -std=c++17 -I../../firmware/spider/src reference.cpp -o "$tmp/reference"
"$tmp/reference" > "$tmp/reference.csv"
cmp reference.csv "$tmp/reference.csv"
echo 'Both firmware cycles match at every sample.'
