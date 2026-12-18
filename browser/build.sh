#!/bin/sh
# 编译内置浏览器 am-browser.apk（压缩包里已经带了编好的，一般不用自己编）。
# 需要：JDK、android.jar（平台 23 以上）、aapt、dx 或 d8、zipalign、apksigner、keytool。
# Ubuntu 上：sudo apt install default-jdk-headless android-sdk-platform-23 dalvik-exchange aapt zipalign apksigner
set -e
cd "$(dirname "$0")"
ANDROID_JAR=${ANDROID_JAR:-/usr/lib/android-sdk/platforms/android-23/android.jar}
OUT=build
rm -rf "$OUT"
mkdir -p "$OUT/gen" "$OUT/classes" "$OUT/dex"
aapt package -f -m -J "$OUT/gen" -M AndroidManifest.xml -S res -I "$ANDROID_JAR" -F "$OUT/unsigned.apk"
javac --release 8 -nowarn -cp "$ANDROID_JAR" -d "$OUT/classes" $(find src "$OUT/gen" -name '*.java')
if command -v d8 >/dev/null 2>&1 && d8 --version >/dev/null 2>&1; then
  d8 --min-api 23 --lib "$ANDROID_JAR" --output "$OUT/dex" $(find "$OUT/classes" -name '*.class')
else
  dalvik-exchange --dex --output="$OUT/dex/classes.dex" "$OUT/classes"
fi
(cd "$OUT/dex" && aapt add ../unsigned.apk classes.dex >/dev/null)
zipalign -f 4 "$OUT/unsigned.apk" "$OUT/aligned.apk"
# 签名用的测试密钥放在 browser/signing.keystore（不是什么秘密，只是让以后的新版能覆盖安装）
if [ ! -f signing.keystore ]; then
  keytool -genkeypair -keystore signing.keystore -storepass androidmulti -keypass androidmulti \
    -alias am -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=AndroidMulti test key" >/dev/null 2>&1
fi
apksigner sign --ks signing.keystore --ks-pass pass:androidmulti --key-pass pass:androidmulti \
  --ks-key-alias am --out am-browser.apk "$OUT/aligned.apk"
apksigner verify am-browser.apk
rm -f am-browser.apk.idsig
echo "已生成 browser/am-browser.apk"
