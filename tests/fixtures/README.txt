测试用的假安装包（只有清单文件，没有代码，装不到真设备上）。用 aapt 生成：
  trichrome-lib.apk     共享库（static-library），带 x86_64 程序库
  chrome-base.apk       主程序 com.android.chrome，需要上面的共享库，带 x86_64 程序库
  chrome-split-zh.apk   com.android.chrome 的语言分包
  arm-only.apk          只带 arm64-v8a 程序库的应用
