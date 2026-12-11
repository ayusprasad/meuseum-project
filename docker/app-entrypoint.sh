#!/bin/sh
set -eu
python /usr/local/bin/verify-content.py
if [ ! -f /state/.content-initialized ]; then
  cp -a /opt/museum/content/. /state/
  touch /state/.content-initialized
fi
if [ ! -f /state/museum.db ]; then
  echo 'Museum data is missing from the image.' >&2
  exit 1
fi
exec python -m uvicorn backend.app.main:app --host 0.0.0.0 --port 8000
