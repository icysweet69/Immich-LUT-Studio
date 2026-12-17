#!/usr/bin/env sh
# (Re)start LUT Studio at the version in VERSION.
# Default: pull the published image for that version from the GitHub Container Registry;
# if there is none (or you run ./update.sh --build), build the image here instead.
set -e
cd "$(dirname "$0")"
[ -f .env ] || { echo "No .env found: copy .env.example to .env and fill it in first."; exit 1; }
export APP_VERSION="$(cat VERSION)"
IMAGE="${LUT_STUDIO_IMAGE:-ghcr.io/icysweet69/immich-lut-studio}:$APP_VERSION"
if [ "$1" != "--build" ] && echo "Pulling $IMAGE ..." && docker pull "$IMAGE"; then
  docker compose up -d --no-build
else
  echo "Building immich-lut-studio v$APP_VERSION locally ..."
  docker compose up -d --build
fi
echo "Running: v$APP_VERSION  ->  http://$(hostname -I 2>/dev/null | awk '{print $1}'):8080"
