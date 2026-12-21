#!/usr/bin/env bash
# Build AndroidMulti-Setup-<version>.exe on Linux (needs: mingw-w64, nsis, python3.12, unzip).
#
#   bash packaging/build_installer.sh \
#        --python   /path/to/windows-python-3.12/tools   (folder with python.exe, from the NuGet "python" package)
#        --wheels   /path/to/win_amd64-wheels            (pip download --platform win_amd64 --python-version 3.12 --only-binary=:all: -r requirements.txt)
#        --kernel   /path/to/bzImage-redroid             (from wsl/build_wsl_kernel.sh)
#        [--kernel-config /path/to/.config]
#        [--scrcpy  /path/to/scrcpy-win64-vX.Y(.zip)]    (optional: bundle scrcpy; otherwise the app downloads it on first setup)
#        [--image   /path/to/redroid.tar]                (optional: docker save output; otherwise pulled on first setup)
#        [--out     DIR]  [--version 0.10.0]
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$HERE")"
PYDIR=""; WHEELS=""; KERNEL=""; KCONFIG=""; SCRCPY=""; IMAGE=""
OUT="$ROOT/dist"; VERSION="$(sed -n 's/^VERSION = "\(.*\)"/\1/p' "$ROOT/sync/version.py")"
STAGE="${STAGE_DIR:-${TMPDIR:-/tmp}/androidmulti-stage}"

while [ $# -gt 0 ]; do
  case "$1" in
    --python) PYDIR="$2"; shift 2;;
    --wheels) WHEELS="$2"; shift 2;;
    --kernel) KERNEL="$2"; shift 2;;
    --kernel-config) KCONFIG="$2"; shift 2;;
    --scrcpy) SCRCPY="$2"; shift 2;;
    --image) IMAGE="$2"; shift 2;;
    --out) OUT="$2"; shift 2;;
    --version) VERSION="$2"; shift 2;;
    *) echo "unknown option: $1" >&2; exit 2;;
  esac
done
for v in PYDIR WHEELS KERNEL; do
  [ -n "${!v}" ] || { echo "missing --${v,,}" >&2; exit 2; }
done
[ -f "$PYDIR/python.exe" ] && [ -f "$PYDIR/pythonw.exe" ] || { echo "no python.exe/pythonw.exe in $PYDIR" >&2; exit 1; }
[ -f "$KERNEL" ] || { echo "kernel not found: $KERNEL" >&2; exit 1; }
for t in x86_64-w64-mingw32-gcc x86_64-w64-mingw32-windres makensis python3.12 unzip sha256sum; do
  command -v "$t" >/dev/null || { echo "missing tool: $t" >&2; exit 1; }
done

echo "== stage: $STAGE"
case "$STAGE" in /*/androidmulti-stage) ;; *) echo "refusing odd stage path" >&2; exit 1;; esac
rm -rf -- "$STAGE"
mkdir -p "$STAGE/runtime" "$STAGE/app" "$STAGE/kernel" "$OUT"

echo "== runtime (Windows Python)"
cp -a "$PYDIR/." "$STAGE/runtime/"
rm -rf "$STAGE/runtime/include" "$STAGE/runtime/libs" "$STAGE/runtime/Lib/test" \
       "$STAGE/runtime/Lib/idlelib" "$STAGE/runtime/Lib/turtledemo" "$STAGE/runtime/Lib/ensurepip/_bundled"
mkdir -p "$STAGE/runtime/Lib/site-packages"

echo "== libraries (win_amd64 wheels)"
python3.12 -I - "$WHEELS" "$STAGE/runtime/Lib/site-packages" <<'PY'
import os, sys, zipfile, glob
src, dst = sys.argv[1], sys.argv[2]
wheels = sorted(glob.glob(os.path.join(src, "*.whl")))
if not wheels:
    sys.exit("no wheels in " + src)
for w in wheels:
    tag = os.path.basename(w)
    if not (tag.endswith("-any.whl") or "win_amd64" in tag):
        sys.exit("not a Windows x64 wheel: " + tag)
    with zipfile.ZipFile(w) as z:
        for info in z.infolist():
            name = info.filename
            if name.startswith("/") or ".." in name.split("/"):
                sys.exit("unsafe path in " + tag + ": " + name)
            parts = name.split("/")
            if parts[0].endswith(".data"):
                # purelib/platlib go to site-packages; scripts/headers/data are not needed
                if len(parts) > 2 and parts[1] in ("purelib", "platlib"):
                    name = "/".join(parts[2:])
                else:
                    continue
            if name.endswith("/"):
                continue
            out = os.path.join(dst, *name.split("/"))
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with z.open(info) as f, open(out, "wb") as g:
                g.write(f.read())
    print("  ", tag)
PY
# Qt tools we never start (designer, linguist, ...) take space; the libraries stay.
find "$STAGE/runtime/Lib/site-packages/PySide6" -maxdepth 1 -name "*.exe" -delete
rm -rf "$STAGE/runtime/Lib/site-packages/PySide6/translations/qtwebengine_locales"

echo "== app"
for d in sync manager automation tools wsl windows server browser; do
  cp -a "$ROOT/$d" "$STAGE/app/"
done
cp "$ROOT/README.md" "$ROOT/CHANGELOG.md" "$ROOT/requirements.txt" "$STAGE/app/"
mkdir -p "$STAGE/app/packaging"
cp "$HERE"/*.c "$HERE"/*.rc "$HERE"/*.nsi "$HERE"/*.sh "$HERE"/*.py "$STAGE/app/packaging/"
find "$STAGE/app" -name "__pycache__" -type d -prune -exec rm -rf {} +
rm -rf "$STAGE/app/browser/build" "$STAGE/app/server/build"
find "$STAGE/app" \( -name "*.pyc" -o -name "*.png" -o -name "*.log" \) -delete
# Windows line endings must not reach the shell scripts that run inside WSL
find "$STAGE/app/wsl" -name "*.sh" -exec sed -i 's/\r$//' {} +

echo "== precompile .pyc (CPython 3.12 bytecode is the same on Windows)"
python3.12 -I -m compileall -q -j 0 "$STAGE/runtime/Lib" "$STAGE/app" >/dev/null || true

echo "== kernel"
cp "$KERNEL" "$STAGE/kernel/bzImage-redroid"
[ -n "$KCONFIG" ] && cp "$KCONFIG" "$STAGE/kernel/config-redroid"
( cd "$STAGE/kernel" && sha256sum bzImage-redroid > SHA256SUMS.txt )

NSIS_DEFS=()
if [ -n "$SCRCPY" ]; then
  echo "== scrcpy"
  mkdir -p "$STAGE/scrcpy"
  if [ -d "$SCRCPY" ]; then
    SRC="$SCRCPY"
  else
    TMPX="$(mktemp -d)"
    unzip -q "$SCRCPY" -d "$TMPX"
    SRC="$(dirname "$(find "$TMPX" -name scrcpy-server -type f | head -n1)")"
  fi
  [ -f "$SRC/scrcpy-server" ] && [ -f "$SRC/scrcpy.exe" ] || { echo "scrcpy folder looks wrong: $SRC" >&2; exit 1; }
  cp -a "$SRC/." "$STAGE/scrcpy/"
  NSIS_DEFS+=("-DWITH_SCRCPY")
fi
if [ -n "$IMAGE" ]; then
  echo "== redroid image"
  mkdir -p "$STAGE/images"
  cp "$IMAGE" "$STAGE/images/redroid.tar"
  NSIS_DEFS+=("-DWITH_IMAGE")
fi

echo "== launchers"
B="$(mktemp -d)"
cp "$HERE/launcher.c" "$HERE/launcher.rc" "$B/"
python3.12 -I "$HERE/make_icon.py" "$B/icon.ico" >/dev/null 2>&1 \
  || "${ICON_PYTHON:-python3}" "$HERE/make_icon.py" "$B/icon.ico"
( cd "$B" && x86_64-w64-mingw32-windres launcher.rc -O coff -o res.o \
  && x86_64-w64-mingw32-gcc -municode -O2 -s -Wall launcher.c res.o -o AndroidMulti.exe -mwindows -DGUI \
  && x86_64-w64-mingw32-gcc -municode -O2 -s -Wall launcher.c res.o -o amctl.exe )
cp "$B/AndroidMulti.exe" "$B/amctl.exe" "$B/icon.ico" "$STAGE/"
cp "$ROOT/README.md" "$STAGE/README.md"
cp "$HERE/THIRD_PARTY.txt" "$STAGE/THIRD_PARTY.txt"

echo "== installer"
OUTFILE="$OUT/AndroidMulti-Setup-v$VERSION.exe"
makensis -V2 -INPUTCHARSET UTF8 -DSTAGE="$STAGE" -DOUTFILE="$OUTFILE" -DVERSION="$VERSION" \
  "${NSIS_DEFS[@]}" "$HERE/installer.nsi"
( cd "$OUT" && sha256sum "$(basename "$OUTFILE")" > "$(basename "$OUTFILE").sha256" )
echo "== done: $OUTFILE"
du -sh "$STAGE/runtime" "$STAGE/app" "$OUTFILE"
cat "$OUTFILE.sha256"
