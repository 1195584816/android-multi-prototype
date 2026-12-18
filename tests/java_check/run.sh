#!/usr/bin/env bash
# 用 scrcpy 官方服务端的 ControlMessageReader 解析我们编码的消息，核对字节格式。
# 需要 git、JDK、python3。用法：bash tests/java_check/run.sh [scrcpy 标签，默认 v5.1]
set -euo pipefail
TAG="${1:-v5.1}"
HERE="$(cd "$(dirname "$0")" && pwd)"
W="$(mktemp -d)"
git clone -q --depth 1 --branch "$TAG" https://github.com/Genymobile/scrcpy.git "$W/scrcpy"
S="$W/scrcpy/server/src/main/java/com/genymobile/scrcpy"
B="$W/src/com/genymobile/scrcpy"
mkdir -p "$B/control" "$B/model" "$B/util" "$W/src/check"
cp "$S"/control/{ControlMessage,ControlMessageReader,ControlProtocolException}.java "$B/control/"
cp "$S"/model/{Position,Point}.java "$B/model/"
cp "$S"/util/Binary.java "$B/util/"
cp "$HERE/Size.java.stub" "$B/model/Size.java"
cp "$HERE/Check.java" "$W/src/check/"
javac -d "$W/out" $(find "$W/src" -name '*.java')
python3 -I - "$W/msgs.bin" "$HERE/../../sync" <<'PY'
import sys; sys.path.insert(0, sys.argv[2])
import scrcpy_proto as P
b = (P.encode_touch(P.ACTION_DOWN, 100, 200, 720, 1280) + P.encode_touch(P.ACTION_MOVE, 359, 1279, 720, 1280)
     + P.encode_touch(P.ACTION_UP, 0, 0, 720, 1280) + P.encode_key_press(P.KEYCODE_BACK)
     + P.encode_scroll(10, 20, 720, 1280, 0, 1))
open(sys.argv[1], "wb").write(b)
PY
java -cp "$W/out" check.Check "$W/msgs.bin"
rm -rf "$W"
