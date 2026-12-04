#!/bin/bash
cd "$(dirname "$0")" || exit 1

python=.venv/bin/python
if [[ ! -x "$python" ]]; then
  python3 -m venv .venv || exit 1
fi
if ! "$python" -c 'import flask, requests, bs4, pandas, openpyxl, tldextract, ddgs' 2>/dev/null; then
  "$python" -m pip install -r requirements.txt || exit 1
fi

url="http://127.0.0.1:${LISTINGFINDER_PORT:-8765}"
if curl --noproxy '*' --silent --max-time 1 "$url/" >/dev/null; then
  echo "Port already in use. Close the running server before starting ListingFinder again."
  exit 1
fi

(
  server_pid=$$
  for ((attempt=0; attempt<40; attempt++)); do
    kill -0 "$server_pid" 2>/dev/null || exit 0
    if curl --noproxy '*' --fail --silent --max-time 1 "$url/" >/dev/null; then
      open "$url/"
      exit
    fi
    sleep 0.25
  done
  echo "Open $url/ once ListingFinder has started."
) &
exec "$python" server.py
