#!/bin/bash
# Screenshots of the real program in a real terminal, with made-up projects. Run it in devbox:
#     store/shoot.sh
# Needs Xvfb, xterm, xdotool, ImageMagick and the Ubuntu Mono font.
set -euo pipefail
step() { echo "$SECONDS s: $1"; }
cd "$(dirname "$0")/.."
HOME_=/home/alex   # a made-up user, so that no real name is in the pictures
sudo mkdir -p $HOME_ && sudo chown "$USER" $HOME_
W=$(mktemp -d)
export CLIPWRENCH_MEDIA=$HOME_/Videos/ClipWrench SNAP_USER_COMMON=$W/common SNAP=/ \
    SNAP_INSTANCE_NAME=clipwrench TERM=xterm-256color COLORTERM=truecolor DISPLAY=:77
rm -rf "$CLIPWRENCH_MEDIA"; mkdir -p "$CLIPWRENCH_MEDIA" "$W/bin"
ln -s "$PWD/.venv/bin/clipwrench" "$W/bin/clipwrench"; export PATH=$W/bin:$PATH
[ -d "${CLIPWRENCH_TEST_MODELS:-}" ] && { mkdir -p "$W/common"; ln -s "$CLIPWRENCH_TEST_MODELS" "$W/common/models"; }
Xvfb :77 -screen 0 1600x1000x24 >/dev/null 2>&1 & X=$!
trap 'kill $X ${WORK:-} 2>/dev/null || true; rm -rf "$W" "$CLIPWRENCH_MEDIA"' EXIT
sleep 1

term() {  # term <command>: a terminal that fills the display
    xterm -geometry 1600x1000+0+0 -b 14 -bw 0 -fa "Ubuntu Mono" -fs "${SIZE:-17}" -bg '#0f1720' \
        -fg '#dfe7ec' +sb -e env TERM=xterm-256color COLORTERM=truecolor bash -c "$1" & T=$!
    sleep 0.5; xdotool search --class xterm windowsize 1600 1000 windowmove 0 0 >/dev/null 2>&1 || true
}
shot() { step "$1"; import -window root "store/screenshots/$1.png"; }
close() { kill $T 2>/dev/null || true; wait $T 2>/dev/null || true; }

term clipwrench; sleep 4; shot 2-connect; close                     # nobody has connected yet
.venv/bin/python store/demo.py "$CLIPWRENCH_MEDIA"; step "projects made"
.venv/bin/python store/demo.py "$CLIPWRENCH_MEDIA" work > "$W/log" & WORK=$!
until grep -q ready "$W/log"; do kill -0 $WORK; sleep 0.3; done
term clipwrench; sleep 4; xdotool key w; sleep 1; shot 1-work
close
kill $WORK; wait $WORK 2>/dev/null || true
SIZE=15 term 'export TERMINAL_WIDTH=120; for c in "clipwrench --help" "clipwrench jobs" "clipwrench pacing"; do printf "\e[1;32malex@desk\e[0m:~\$ %s\n" "$c"; $c; echo; done; sleep 60'
sleep 6; shot 5-commands; close
echo "in store/screenshots:"; ls store/screenshots
