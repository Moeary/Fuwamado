# 在 Android 上用 Fuwamado

**想在主屏播放，请安装文件名带 `-wallpaper` 的 APK。** 这一个包就能编辑 Spine，并在手机上用原生播放器预览和设置 Live2D、Spine 动态壁纸。基础 APK 只带离线编辑器。两者共用应用标识与数据，同时只能安装一种。使用同一把签名密钥时可以覆盖安装。切回基础版前请先换回系统壁纸。

两个版本都自带 Lumi、五套 Spine 运行时、字体和转换器，首次启动也能断网使用。需要 Android 9 或更高版本、较新的 Android System WebView 和 WebGL 2。壁纸版支持 ARM64 与 x86_64，设置主屏需系统支持动态壁纸。下载前请阅读[第三方声明](../docs/THIRD_PARTY_NOTICES.md)。

## 安装与签名

**[下载 v0.3.0 壁纸版 APK](https://github.com/Moeary/Fuwamado/releases/download/v0.3.0/Fuwamado-Android-v0.3.0-wallpaper.apk)** · [下载基础版 APK](https://github.com/Moeary/Fuwamado/releases/download/v0.3.0/Fuwamado-Android-v0.3.0.apk) · [文件 SHA-256](https://github.com/Moeary/Fuwamado/releases/download/v0.3.0/SHA256SUMS.txt)

下载一个 APK，在手机上打开文件并按系统提示安装。v0.3.0 是首次公开 Android 安装包。两款正式 APK 都用 `io.github.moeary.fuwamado` 和同一份发布证书，支持在相同版本间切换。系统是否允许覆盖安装还取决于版本号和[应用签名](https://developer.android.com/studio/publish/app-signing)。

> **此前用过调试版或自行签名的 APK** 时，请先在旧版导出重要工程、模型和素材，并确认备份可用。不同签名无法直接覆盖安装。卸载会清除本机资源库和偏好，正式版也无法迁移已删除的数据。

发布证书的 SHA-256 指纹如下。可用 [apksigner](https://developer.android.com/tools/apksigner) 的 `verify --print-certs` 核对。安装文件本身的摘要见上方校验清单。

```text
7241e6601942c8b487a4f11f42ba73719617dc48972b5cb79b4417a0381c70e8
```

## 选择播放方式

| 想做什么 | 使用方式 |
| --- | --- |
| 在本机查看或编辑 Spine | 安装 Fuwamado APK，点「试播 Lumi」，或点「添加 ZIP」打开自己的模型 |
| 离线预览 Live2D 或设置主屏 | 在壁纸版点「壁纸 → 打开壁纸播放器 → 导入 ZIP」。导入自己的模型，调整大小与高度 |
| 直接使用编辑中的 Spine 动作 | 在壁纸版从「壁纸 → 选择模型」进入舞台，选好动作后点「放置」。已在舞台时可直接点「预览动态壁纸」 |
| 在手机上编辑 Live2D | 用浏览器[扫码连接标准桌面版](../docs/web.md#手机与平板)。电脑负责渲染 |

两个版本都提供「资源库、舞台、工具、设置」。壁纸版另有「壁纸」页。点「舞台 → 编排」可在独立页面里放置多个 Spine 模型，或剪辑串联同一模型的动作。Android 主屏每次接收一个模型，编排页中的多角色画面可用「预览与导出」另存。

## 试一次导入和导出

1. 保留目录结构，将骨架、图集、纹理压成一个 ZIP。若文件都在同一层，也可以直接多选。进入资源库后点模型卡片。
2. 在舞台切换动作，点右上方的壁纸图标预览。有需要时可先点「改」编辑动作。新模型画出首帧后才会替换播放器保存的副本。第一次使用时点「设为动态壁纸」，并在系统预览中确认。已设为主屏后，更换模型或调整大小会在返回桌面时生效。
3. 要保留其他动作和工程信息，请另存完整工程。在编排、工具详情和选模型流程中，系统返回键会逐级返回。在主页面按返回会把应用移到后台，系统仍可能回收进程。模型库存放在应用私有空间，与浏览器和电脑各自独立。卸载应用或清除数据前请先导出。

如需传到别的设备，可在任一版本导出「Android 壁纸模型 ZIP」。保留 ZIP 原样，用另一部手机上的壁纸版或独立的 [FletAnim Wallpaper 0.9.0](https://github.com/Moeary/flet-anim/tree/v0.9.0/android/wallpaper) 导入。文件大小、纹理上限及所选动作见[模型包说明](../docs/studio.md#android-动态壁纸)。

## 调整主屏播放

在壁纸版打开「壁纸 → 打开壁纸播放器」。已经在舞台选好 Spine 动作时，点「预览当前动作」即可把它交给同一个播放器。横屏时预览与控件并排，竖屏时可在下方操作。

<p>
  <img src="../docs/screenshots/android-motion.png" width="23%" alt="竖屏播放设置，选择挥手动作、两倍速、30 帧和省电">
  <img src="../docs/screenshots/android-landscape.png" width="72%" alt="横屏播放器左侧预览 Lumi，右侧调节大小和高度、导入 ZIP 或设置主屏">
</p>

1. 想直接切换多个动作，请「导入 ZIP」选择含一个 Live2D 或 Spine JSON 模型的完整包，在「播放设置 → 动作」里挑选。二进制 Spine 骨架按默认动作播放，可先用舞台选好动作再发送。从舞台传来的副本和导出的壁纸 ZIP 只保留所选动作。
2. 速度可选 0.5、0.75、1、1.25、1.5 或 2 倍。帧率可选 15、24、30 帧/秒，默认 24。开启省电选项后，电池供电或系统开启省电模式时上限为 15 帧/秒。播放时每 5 秒检查一次，接电且退出省电模式后恢复所选帧率。勾选「暂停播放」可让画面停住。
3. 点「确定」，在预览中核对效果。首次点「设为动态壁纸」需经系统确认。之后调整会在回到主屏时生效。若新动作无法画出首帧，会回到可播放的动作。原 ZIP 保持不变。

v0.3.0 在 Android 14 ARM64 模拟器和 WebView 113 上验证了旧版覆盖安装、离线重开、横竖屏切换、主屏播放、暂停与省电。不同厂商的锁屏、后台限制和实际功耗仍需真机核对。

## 升级与本机数据

基础版和壁纸版共用资源库。先导出重要工程，使用同一签名覆盖安装。首次打开 v0.3.0 时，程序会读取旧版 WebView 的 IndexedDB，把已有模型、缩略图、收藏、标签与偏好迁入应用私有存储。请等资源库载入后，再打开一份模型检查。保留原始 ZIP，有助于处理升级前已经损坏或丢失的旧数据。

资源库仍用 `library.db`，全局偏好用 `config.json`。Android 用应用私有的 `editor-files.db` 保存编辑器的数据目录。重开时直接读取本机存档，保留文件修改时间，避免重复扫描模型。WebView 重建缓存不会把已有资源库覆盖为空。卸载或清除应用数据仍会删除本机副本。

修改收藏时无需重传模型。大型文件按 96 KiB 分块传输，一批改动在同一笔事务中提交。传输中断时保留上一次成功保存的版本，编辑器仍在运行时会自动重试。如果提示保存失败，请检查可用空间，并保留模型原件。

## 构建

准备 Pixi、JDK 17、Android SDK Platform 35 和 Build Tools 35.0.0。设置 `ANDROID_HOME`，将 `java`、`javac` 和 `keytool` 加入 PATH。在仓库根目录执行。

```sh
pixi install --locked -e wasm -e binaryen -e web
pixi run --locked -e web native-wasm
pixi run --locked -e web build-android
```

默认生成 `dist/Fuwamado-Android-v<版本>-debug.apk` 和对应的 `.sha256`。也可在手动运行 Build 时选中 `android`，下载 `test-Android`。这些安装包仅用于测试。正式版使用[独立的签名流程](../docs/development.md#android-签名与发布)。

**构建一体化壁纸版**。在本机的 [flet-anim v0.9.0 源码目录](https://github.com/Moeary/flet-anim/tree/v0.9.0/android/wallpaper#从仓库构建)中用自己的 Cubism Native SDK 按上游说明构建通用 APK，保留该工程 `dist/` 内的 APK 和校验文件。然后回到 Fuwamado 工程执行以下命令，最后一个参数是该源码目录。

```sh
pixi run --locked -e web build-android --wallpaper ../FletAnim
```

生成 `Fuwamado-Android-v<版本>-wallpaper-debug.apk`。脚本校验上游源码版本、APK 签名、摘要和两种 ABI，只取运行库、许可与 Lumi，重新编译 Java 代码。不会复用上游 APK 的签名、DEX 或密钥。请使用自己信任的本地构建，提交代码时不要添加 APK、SDK 或密钥。

- 本机构建使用项目内忽略的 `.native/android/fuwamado-debug.jks` 测试签名。同一把密钥可以覆盖安装。CI 每次用临时密钥，换签名前请先备份数据。
- 加 `--unsigned` 只生成对齐的未签名 APK，留给发行方签名。请勿发布测试密钥。
- 已经构建同版本、根路径的标准静态网站后，可加 `--reuse-site` 复用 `dist/web`。修改应用代码后应重新构建网站。试验性 Live2D 网站不能复用。
- 在本机运行 `pixi run --locked test android`。构建后用 `pixi run --locked -e web python scripts/tools/check_android_ui.py dist/Fuwamado-Android-*.apk` 读取一个或多个 APK，也可直接传入具体文件名。脚本用本机 Chrome 和模拟的消息端口，验证分块导入、收藏与修改时间、重开后的实际播放、编排与工具返回。对壁纸版还会模拟第二块传输失败，核对事务回滚和重试，并确认传给原生端的 ZIP 只保留选中动作。
- 在 Android 设备上断网启动，检查试播、旋转、多文件导入、取消后重新导出、后台恢复以及重启后的资源库。壁纸版还要从编辑器直达预览、独立导入 Live2D、来回旋转两次、在系统设置中确认并核对主屏。使用 `adb shell dumpsys wallpaper` 查看绑定的服务。

## 离线实现

APK 在 [WebView 本地来源](https://developer.android.com/develop/ui/views/layout/webapps/load-local-content)下运行同一份浏览器版。只响应包内文件的读取请求，未申请网络或存储权限。旧版 WebView 对 Worker 内的请求支持有限，主页面负责转交 Pyodide 和应用资源。更新 APK 后直接读取包内新版文件，不注册网页的离线缓存。

导入、导出走 [Android 系统文件选择器](https://developer.android.com/training/data-storage/shared/documents-files)。主页面通过限定来源的消息端口请求保存，Python 侧每次发送 128 KiB，待原生端确认后再发送下一块。文件写入在后台线程进行。有关第三方组件请见[许可说明](../docs/THIRD_PARTY_NOTICES.md)。

「用作动态壁纸」通过同一个端口发送当前动作，原生端自己生成私有缓存路径，不接受网页指定的文件路径。预览页不对其他应用开放，只有系统能绑定 `WallpaperService`。预览、编辑器和主屏分别运行在独立进程中。退出编辑器后主屏仍会播放。
