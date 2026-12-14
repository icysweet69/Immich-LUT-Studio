#!/usr/bin/env sh
# Build and (re)start LUT Studio, tagging the image with the version in VERSION.
set -e
cd "$(dirname "$0")"
[ -f .env ] || { echo "No .env found: copy .env.example to .env and fill it in first."; exit 1; }
export APP_VERSION="$(cat VERSION)"
echo "Building immich-lut-studio v$APP_VERSION ..."
docker compose up -d --build
echo "Running: v$APP_VERSION  ->  http://$(hostname -I 2>/dev/null | awk '{print $1}'):8080"
