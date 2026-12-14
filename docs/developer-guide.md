# 第三方插件开发指南

本指南说明如何从零开发、打包、签名并验证面向 [Bilibili Innocent Lab](https://github.com/jichuo1/Bilibili_Innocent_Lab) 的第三方 `.bilp` 插件包。

---

## 1. 开发环境与工程配置

主项目工具链基线（核自 `gradle.properties`、`plugin-api/build.gradle.kts`、`build-media-plugins.yml`）：

| 组件 | 版本 / 要求 |
| --- | --- |
| **JDK** | Java 25（`JavaVersion.VERSION_25` / `JvmTarget.JVM_25`） |
| **Android SDK** | `compileSdk = 37`（`platforms;android-37.2`）、`minSdk = 27`、`buildToolsVersion = "37.0.0"` |
| **NDK & CMake**（仅含原生库插件） | NDK `30.0.16248370`、CMake `4.1.2` |

### 1.1 Gradle 依赖约束

插件工程（Android Library 或 JVM 模块 + `d8`）必须仅以 **`compileOnly`** 方式依赖 `:plugin-api`：

```kotlin
dependencies {
    compileOnly(project(":plugin-api")) // 或 compileOnly 对应的 plugin-api.jar
    testImplementation(project(":plugin-api"))
}
```

Kotlin 编译建议关闭运行期空安全断言以缩小 DEX 体积（与官方 `sponsorblock` / `audio-ort` 一致）：

```kotlin
tasks.withType<org.jetbrains.kotlin.gradle.tasks.KotlinJvmCompile>().configureEach {
    compilerOptions {
        jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_25)
        freeCompilerArgs.addAll(
            "-Xno-param-assertions",
            "-Xno-call-assertions",
            "-Xno-receiver-assertions"
        )
    }
}
```

> [!CAUTION]
> **严禁**将 `com/bilab/plugin/api/**` 或 `kotlin/**`（stdlib）打入最终 `.dex`！主模块通过 `PluginApiBridgeClassLoader` 统一桥接 `:plugin-api` 与 Kotlin 运行时；打包任务在拷贝 `.class` 时必须过滤 `com/bilab/plugin/api/`。

---

## 2. 选择插件形态与分包模式

### 2.1 纯规则包 (`DECLARATIVE_BUNDLE`)

适合仅通过关键词、UP 主、正则、主题令牌或版本适配表工作、无需自定义逻辑的场景：
- 仅包含 `manifest.json`（`tier = "DECLARATIVE_BUNDLE"`、`entryClass = null`）以及 `filter_rules.json` / `adapt_patches.json` / `dex_queries.json` / `semantic_templates.json` / `theme_recipe.json` / `settings_schema.json`；
- 总大小 `<= 4 MiB`，可不签名（`UNSIGNED_DECLARATIVE`）或自签名分发。

### 2.2 纯 DEX 插件 (`SIGNED_CODE`, 无 `.so`)

参考官方 `plugins/sponsorblock/`：
1. **薄 Root `classes.dex`**：只放 `BilPlugin` 实现类（例如 `DemoPluginEntry`），不引入 `HttpURLConnection`、重型模型或业务解析器，确保宿主冷启动零开销。
2. **按能力拆分延迟 DEX**：将核心逻辑（如实现 `ContentFilterExtension`、`DanmakuBatchFilter` 或能力工厂）编译到 `payloads/<capabilityId>/<name>.dex`，在 `payload-index.json` 中标记 `"kind": "DEX"`。
3. **声明式设置**：附带 `settings_schema.json`，键名统一置于 `plg.<pluginId>.<localKey>` 下。

### 2.3 原生库插件 (`SIGNED_CODE`, 含 `.so`)

参考官方 `plugins/audio-ort/` 与 `plugins/frame-rife/`：
1. 在 `manifest.json` 的 `permissions` 中包含 `"L3_NATIVE_OR_PRIVILEGED"`，并在 `targetProcesses` 声明所需进程（如 `["MAIN", "IJK_SERVICE"]`）。
2. 为 `arm64-v8a` 编译 **16 KiB 页对齐** ELF64（NDK r28+ 默认开启；若自定义链接脚本请显式传入 `-Wl,-z,max-page-size=16384`），为 `armeabi-v7a` 编译 **4 KiB 页对齐** ELF32，禁止 `DT_TEXTREL`。
3. 将 `.so` 放置于 `payloads/<capabilityId>/arm64-v8a/<name>.so` 与 `payloads/<capabilityId>/armeabi-v7a/<name>.so`，并在 `payload-index.json` 显式填写 `"abi"` 与 `"kind": "NATIVE_LIB"`。
4. 若使用跨插件共享运行时（如 ONNX Runtime），遵循薄入口 + 按能力懒加载原生库，由宿主 `SharedNativeLibraryStore` 自动去重。

---

## 3. 实现 `BilPlugin` 入口示例

```kotlin
package org.example.demo.danmaku

import com.bilab.plugin.api.model.*
import com.bilab.plugin.api.spi.*

class DemoDanmakuPlugin : BilPlugin {
    override val manifest = PluginManifest(
        id = "org.example.demo.danmaku",
        versionCode = 1,
        versionName = "1.0.0",
        displayName = "示例弹幕过滤器",
        tier = PluginTier.SIGNED_CODE,
        minApiLevel = 2,
        maxApiLevel = 2,
        minHostVersionCode = 1L,
        permissions = setOf(PluginPermission.L1_CONTENT_FILTER),
        entryClass = DemoDanmakuPlugin::class.java.name,
        requires = listOf(
            PluginCapabilityRequirement(
                capabilityId = "host.danmaku.batch",
                versionRange = CapabilityVersionRange(1, 1),
                accessMode = PluginCapabilityAccessMode.WRITE
            )
        ),
        targetProcesses = setOf(PluginProcessScope.MAIN)
    )

    override fun onLoad(host: PluginHostContext): PluginSession {
        val enabled = host.readSettingBool("plg.org.example.demo.danmaku.enabled", true)
        val minWeight = host.readSettingInt("plg.org.example.demo.danmaku.min_weight", 3)
        var handle: AutoCloseable? = null
        if (enabled && host.isPermissionGranted(PluginPermission.L1_CONTENT_FILTER)) {
            handle = host.registerDanmakuBatchFilter(object : DanmakuBatchFilter {
                override fun filterBatch(
                    view: DanmakuBatchView,
                    actionsOut: ByteArray,
                    colorsOut: IntArray
                ): Boolean {
                    var changed = false
                    for (i in 0 until view.count) {
                        if (view.hasWeightAt(i) && view.weightAt(i) < minWeight) {
                            actionsOut[i] = DanmakuBatchFilter.ACTION_DROP
                            changed = true
                        }
                    }
                    return changed
                }
            })
        }
        return object : PluginSession {
            override val pluginId: String = manifest.id
            @Volatile override var isActive: Boolean = true
            override fun close() {
                isActive = false
                handle?.close()
            }
        }
    }
}
```

---

## 4. 编译 DEX、打包与第三方自签名

### 4.1 使用 `d8` 编译 DEX

```bash
java -cp "$ANDROID_HOME/build-tools/37.0.0/lib/d8.jar" com.android.tools.r8.D8 \
  --release \
  --min-api 27 \
  --output build/entry-dex \
  --lib "$ANDROID_HOME/platforms/android-37/android.jar" \
  --lib plugin-api.jar \
  build/entry-classes/**/*.class
```

### 4.2 生成第三方自签名 (`META-INF/BILP_SIGNER.json` + `META-INF/BILP_SIG.json`)

1. 生成 **Ed25519**（推荐）或 **ECDSA P-256** 密钥对：
   ```bash
   openssl genpkey -algorithm Ed25519 -out publisher-key.pem
   openssl pkey -in publisher-key.pem -pubout -outform DER -out publisher-pub.der
   ```
2. 计算公钥指纹：`publicKeySha256 = sha256(publisher-pub.der)`（64 位小写 hex），`publicKeyBase64 = base64(publisher-pub.der)`。
3. 写入 `META-INF/BILP_SIGNER.json`（注意 `manifest.id` 不得以 `com.bilab.` / `com.bilibili_innocent_lab.` 开头）：
   ```json
   {
     "keyId": "org-example-ed25519-v1",
     "algorithm": "Ed25519",
     "publicKeyBase64": "<Base64 X.509 SPKI DER>",
     "publicKeySha256": "<64-char lowercase hex>"
   }
   ```
4. 对归档内除 `META-INF/BILP_SIG.json` 外的全部非目录条目（**必须包含 `META-INF/BILP_SIGNER.json`**），按 [`.bilp` 容器格式规范 §8.1](bilp-format.md#81-规范摘要-signabledigest-算法) 计算 `signableDigest`。
5. 使用私钥对 UTF-8 字符串 `"bilp.sig.v1:" + signableDigest` 签名并写入 `META-INF/BILP_SIG.json`。
6. 将所有条目按确定性时间戳打包为标准 ZIP 并命名为 `<name>.bilp`。

---

## 5. 验证、导入与调试清单

### 5.1 使用主工程 Gradle 验证任务

在主仓库 `Bilibili_Innocent_Lab/` 下运行构建与容器验证任务（无需真机即可拦截路径穿越、包体积超限、`com/bilab/plugin/api/` 污染、缺失签名与 `payload-index.json` 结构错误）：

```powershell
cd Bilibili_Innocent_Lab
.\gradlew.bat :app:validateBilpPackage -Pbilp.file=path\to\your-plugin.bilp --console=plain --no-daemon
```

### 5.2 真机导入与调试排查清单

| 检查项 | 说明 |
| --- | --- |
| **本地导入** | 打开主模块「设置主页 → 插件管理 → 导入 .bilp」，在预览弹窗核对信任来源（第三方自签名显示为外部签名）、权限和冲突列表后确认安装与启用 |
| **冷重启生效** | 插件仅在官方客户端 `tv.danmaku.bili` 冷启动时装配；每次安装、升级、开关变更或解除隔离后须**强行停止并重新打开哔哩哔哩** |
| **诊断状态** | 在模块诊断页查看各插件状态：`ACTIVE` / `DISABLED` / `UNLOADED` / `QUARANTINED` 及 `quarantine_reason`、`faults`、`hooks` |
| **BootLedger 连续崩溃陷阱** | 若测试版在 `onLoad` 阶段未完成即崩溃达 **2 次**，会触发 `BOOT_CRASH_LOOP` 自动隔离；修复后请递增 `versionCode`（改变包哈希）或在 UI 手动点击「解除隔离」后重试 |
| **版本演进** | `PluginVersionFloor` 强制单调 `versionCode` 反回放，已安装过的最高版本之后不可直接降级；更换签名密钥时附带双签名 `META-INF/BILP_ROTATION.json` |
