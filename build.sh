#!/bin/sh
# Builds the .deb from package/. Needs dpkg-deb (Debian, Ubuntu, Mint, Kubuntu).
set -eu
cd -- "$(dirname -- "$0")"
mkdir -p dist
dpkg-deb --root-owner-group --build package "dist/retro-meter_1.3.0_all.deb"
