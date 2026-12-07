#!/bin/zsh
# Run a Blender Python script headless.
#   ./scripts/blender.sh scripts/assets/example_cube.py [-- extra args]
# Open Blender's GUI instead:  ./scripts/blender.sh --gui [file.blend]

BLENDER="/Applications/Blender.app/Contents/MacOS/Blender"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

if [[ "$1" == "--gui" ]]; then
  shift
  exec "$BLENDER" "$@"
fi

[[ -z "$1" ]] && { echo "usage: $0 <script.py> [-- args]  |  $0 --gui [file.blend]"; exit 1; }

SCRIPT="$1"; shift
export ASSETS_ROOT="$ROOT"
export PYTHONDONTWRITEBYTECODE=1  # keep the workspace free of __pycache__
exec "$BLENDER" --background --python "$SCRIPT" "$@"
