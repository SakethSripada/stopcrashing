#!/bin/sh
# Runs before every shell command Claude makes, so it has to be quick. Commands that
# mention no heavy tool stop here, in a few milliseconds. The rest go to hook.py.
here=$(dirname "$0")
call=$(cat)
printf '%s' "$call" | grep -qiFf "$here/heavy-words.txt" || exit 0

python=$(command -v python3) || exit 0
# Without Apple's developer tools, /usr/bin/python3 only opens a window offering to install them.
if [ "$python" = /usr/bin/python3 ] && [ "$(uname)" = Darwin ] && ! xcode-select -p >/dev/null 2>&1; then
  exit 0
fi
printf '%s' "$call" | "$python" -I -S "$here/hook.py"
