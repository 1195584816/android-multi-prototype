#!/bin/sh
# 编译设备上的注入服务 msync-inject.jar（压缩包里已经带了编好的，一般不用自己编）。
# 需要：JDK 8 以上的 javac、安卓 SDK 里的 android.jar（任意 23 以上的平台）、dx 或 d8。
# Ubuntu 上：sudo apt install default-jdk-headless dalvik-exchange android-sdk-platform-23
set -e
cd "$(dirname "$0")"
ANDROID_JAR=${ANDROID_JAR:-/usr/lib/android-sdk/platforms/android-23/android.jar}
OUT=build
rm -rf "$OUT"
mkdir -p "$OUT/classes" "$OUT/dex"
javac --release 8 -nowarn -cp "$ANDROID_JAR" -d "$OUT/classes" src/msync/*.java
if command -v d8 >/dev/null 2>&1; then
  d8 --min-api 21 --output "$OUT/dex" $(find "$OUT/classes" -name '*.class')
else
  dalvik-exchange --dex --output="$OUT/dex/classes.dex" "$OUT/classes"
fi
(cd "$OUT/dex" && jar cf ../msync-inject.jar classes.dex 2>/dev/null || zip -q ../msync-inject.jar classes.dex)
cp "$OUT/msync-inject.jar" msync-inject.jar
echo "已生成 server/msync-inject.jar"

# 电脑上的测试（不需要安卓）
mkdir -p "$OUT/test"
javac --release 8 -nowarn -d "$OUT/test" src/msync/Core.java test/msync/*.java
java -cp "$OUT/test" msync.CoreTest
