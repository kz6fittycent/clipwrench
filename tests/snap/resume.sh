#!/bin/sh
# usage: resume.sh <project folder name under ~/Videos/ClipWrench> <pieces before the kill>
script="$(cd "$(dirname "$0")" && pwd)/resume.py"
exec snap run --shell clipwrench -c \
  'export PATH=$SNAP/usr/bin:$PATH PYTHONPATH=$SNAP/app PYTHONDONTWRITEBYTECODE=1; exec $SNAP/usr/bin/python3.14 "$@"' \
  sh "$script" "$@"
