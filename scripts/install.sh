#!/bin/sh
# Teletype Station installer for macOS, Linux and Raspberry Pi.
#
#   curl -LsSf https://teletype-station.vercel.app/install.sh | sh
#
# Installs uv (which brings its own Python; no admin rights needed), then the
# station itself, then offers to run the guided setup. Run the same line again
# to update to the latest version.
set -eu

SOURCE="${TTYSTATION_SOURCE:-ttystation[web] @ https://github.com/dtech982/teletype-station/archive/refs/heads/main.zip}"
STATION_HOME="${TTYSTATION_HOME:-$HOME/TeletypeStation}"

say() { printf '%s\n' "$*"; }

case "$(uname -s)" in
  Darwin|Linux) ;;
  *) say "This installer is for macOS and Linux. On Windows, see the README."; exit 1 ;;
esac

say "Installing Teletype Station..."

if ! command -v uv >/dev/null 2>&1; then
  if [ -x "$HOME/.local/bin/uv" ]; then
    PATH="$HOME/.local/bin:$PATH"
  else
    say "Installing uv, which manages Python for this program..."
    curl -LsSf https://astral.sh/uv/install.sh | sh
    PATH="$HOME/.local/bin:$PATH"
  fi
  export PATH
fi

uv tool install --force --python 3.12 "$SOURCE"
uv tool update-shell >/dev/null 2>&1 || true   # puts ttystation on the PATH of new terminals
mkdir -p "$STATION_HOME"

# Linux: opening serial ports needs the dialout group (a Raspberry Pi's
# first user has it already).
if [ "$(uname -s)" = Linux ] && ! id -nG | grep -qw dialout; then
  say ""
  say "One more step for the Teletype's port: run this, then log out and back in:"
  say "    sudo usermod -aG dialout \$USER"
fi

TTYSTATION="$(command -v ttystation 2>/dev/null || echo "$HOME/.local/bin/ttystation")"
say ""
say "Installed. Settings, logs and saved news go in $STATION_HOME."

# The script arrives through a pipe, so questions are read from the terminal.
if [ -r /dev/tty ] && [ -t 1 ]; then
  printf 'Start the guided setup now? [Y/n] '
  read -r answer < /dev/tty || answer=n
  case "$answer" in
    n|N|no|NO) ;;
    *) cd "$STATION_HOME" && exec "$TTYSTATION" setup < /dev/tty ;;
  esac
fi

say "When ready, open a new terminal window and run:"
say "    ttystation setup"
