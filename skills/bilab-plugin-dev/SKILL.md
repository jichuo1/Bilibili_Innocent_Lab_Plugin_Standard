---
name: bilab-plugin-dev
description: Build, package, self-sign, and validate compliant custom third-party plugins (.bilp v2/v1, declarative bundles, pure-DEX, or native-SO) and plugin groups (.bilgroup) for Bilibili Innocent Lab. Use whenever a user wants to create, modify, package, sign, migrate, or troubleshoot a Bilibili Innocent Lab plugin or plugin group.
---

# Bilibili Innocent Lab 插件开发规范 Skill（`bilab-plugin-dev`）

本 Skill 面向希望借助 AI 快速开发 **Bilibili Innocent Lab** 第三方插件或插件组的开发者。

> **核心原则：合规框架由本 Skill 严格约束，具体业务功能与实现完全由用户自定义。**
> 无论用户想要的是规则过滤包、弹幕/评论/动态增强、播放器扩展、原生推理引擎还是插件组集合，开发过程都必须严格对齐本仓库（`jichuo1/Bilibili_Innocent_Lab_Plugin_Standard`）收录的真实主模块契约，不得猜测字段名、权限名或签名算法。

---

## 0. 开工前必读规范地图（按需查阅，严禁凭记忆编造）

与本 `SKILL.md` 同仓库的权威规范位置（相对仓库根目录）：

| 主题 | 文档 / Schema / 示例 |
| --- | --- |
| 架构、双进程与沙箱隔离 | `docs/architecture.md` |
| `.bilp` v1/v2 容器、预算、自签名与 ELF 页对齐 | `docs/bilp-format.md` |
| `.bilgroup` 插件组归档与审计规范 | `docs/plugin-group-format.md` |
| `:plugin-api` SPI、29 项宿主能力与 Hook 点禁令 | `docs/api-and-capabilities.md` |
| Gradle / `d8` / 自签名 / 真机调试指南 | `docs/developer-guide.md` |
| `catalog.json` v1 分发目录标准 | `docs/catalog-format.md` |
| 机器可读 JSON Schema（Draft 2020-12） | `schemas/manifest.schema.json`、`schemas/settings_schema.schema.json`、`schemas/payload-index.schema.json`、`schemas/plugin-group.schema.json`、`schemas/catalog.schema.json` |
| 最小合规样例 | `examples/minimal-manifest.json`、`examples/minimal-settings-schema.json`、`examples/minimal-plugin-group.json`、`examples/minimal-catalog.json` |
| 零依赖离线合规校验脚本 | `skills/bilab-plugin-dev/scripts/check_bilp.py` |

开始写代码前，先根据用户的自定义功能需求读取对应 `docs/*.md` 与 `schemas/*.schema.json`。

---

## 1. 需求确认与插件形态选型

先向用户确认（或从需求中明确）以下 5 项输入，其余业务逻辑按用户需求自由设计：

1. **自定义功能目标**：要解决什么问题、作用在哪些页面或能力上（信息流/评论/动态/弹幕/播放器/主题/自定义工具等）。
2. **插件形态（Tier）**：
   - **`DECLARATIVE_BUNDLE`（纯规则/配置包，Tier-B）**：无需代码、无需签名（`UNSIGNED_DECLARATIVE`），仅包含 `manifest.json` 与受限声明文件（`filter_rules.json`、`adapt_patches.json`、`dex_queries.json`、`semantic_templates.json`、`theme_recipe.json`、`settings_schema.json`）。整包 `<= 4 MiB`、条目 `<= 128`；**禁止**携带 `.dex` / `.so` / `.jar` / `.apk` / `payloads/` / `payload-index.json`，且 `entryClass` 必须为 `null` 或省略，**禁止**请求 `L3_NATIVE_OR_PRIVILEGED`。
   - **`SIGNED_CODE` 纯 DEX 插件（推荐代码形态）**：实现 `BilPlugin` 并打包 `classes.dex`（可选按能力拆分 `payloads/<cap>/*.dex`），`supportedAbis` 可为空 `[]`，须附带第三方自签名 `META-INF/BILP_SIGNER.json` + `META-INF/BILP_SIG.json`。
   - **`SIGNED_CODE` 原生库 / 模型插件（`.bilp v2`）**：含 `.so` 原生库或模型权重，必须采用 v2 `payloads/<capabilityId>/` + `payload-index.json` 惰性载荷布局；`permissions` 必须包含 `L3_NATIVE_OR_PRIVILEGED`；整包 `<= 160 MiB`、条目 `<= 512`、单 `.so` `<= 64 MiB`、单模型 `<= 64 MiB`、单能力累计 `<= 96 MiB`。
   - **`.bilgroup` 插件组归档**：面向多个已打包合规 `.bilp` 的集合分发（`bilgroup-manifest.json` + `packages/<pluginId>.bilp`，成员 `1..128`，单包 `<= 160 MiB`，成员合计 `<= 512 MiB`）。
3. **唯一 `pluginId`**：
   - 必须匹配 `^[a-z0-9][a-z0-9._-]{2,63}$` 且不含 `..`（推荐反向域名，如 `io.github.<user>.<plugin>`）。
   - **硬红线**：外部自签名插件**严禁**使用保留命名空间 `com.bilab`、`com.bilab.*`、`com.bilibili_innocent_lab`、`com.bilibili_innocent_lab.*`，否则 `BilpPackageVerifier` 直接拒绝安装。
4. **目标进程与 API Level**：
   - `minApiLevel` / `maxApiLevel` 落在 `[1, 2]`（`PluginApiVersion.MIN_SUPPORTED_API_LEVEL = 1`，`CURRENT_API_LEVEL = 2`）；若使用 `PluginCapabilityClient`、评论页上下文分类或 SponsorBlock SPI，设 `minApiLevel = 2`。
   - `targetProcesses` 仅允许 `["MAIN"]`（`tv.danmaku.bili`）、`["IJK_SERVICE"]`（`tv.danmaku.bili:ijkservice`）或二者组合；遵循最小进程原则。
5. **权限最小化**：
   - `L0_DATA_ONLY`：纯数据/规则/主题。
   - `L1_CONTENT_FILTER`：内容过滤、弹幕/评论处理。
   - `L2_ADAPT_AND_HOOK`：访问 `host.hookRegistrar` 进行受保护 Hook。
   - `L3_NATIVE_OR_PRIVILEGED`：加载 `.so` 原生库或特权能力（仅 `SIGNED_CODE` 可申请）。
   - `manifest.capabilities`（最多 8 项）每项声明的 `permission` 必须被顶层 `manifest.permissions` 闭包覆盖；`manifest.requires`（最多 16 项）必须只引用 `docs/api-and-capabilities.md` 中真实存在的宿主能力 ID。

---

## 2. 编码与架构硬边界（实现自定义代码时必须遵守）

编写 `SIGNED_CODE` 自定义逻辑时，务必遵守以下红线：

1. **`:plugin-api` 严禁打入插件 DEX**：
   - 构建配置中 `:plugin-api` 必须使用 `compileOnly`；插件 `.dex` 中**绝对禁止**出现 `com/bilab/plugin/api/`（`Lcom/bilab/plugin/api/`）类定义，该 ABI 由宿主 `PluginApiBridgeClassLoader` 唯一桥接。
   - 严禁在 `.bilp` 内嵌套任何 `.apk` 或 `.jar` 文件。
2. **生命周期与资源回收**：
   - 入口类必须实现 `com.bilab.plugin.api.spi.BilPlugin`（具有无参构造器，与 `manifest.entryClass` 完全一致）。
   - 所有可关闭资源、监听器与句柄必须注册到 `host.resourceScope.register(...)`；大内存缓存或模型须注册 `host.resourceScope.registerTrimCallback(...)` 响应 `TRIM_HIDDEN` / `TRIM_MODERATE` / `TRIM_CRITICAL`。
   - `onLoad(host)` 中不得做耗时阻塞磁盘/网络 I/O 或启动后台联网探测，避免拖慢 `tv.danmaku.bili` 冷启动或触发 `PluginBootLedger` 启动崩溃隔离（连续 **2 次**未完成 `onLoad` 即崩溃将触发 `BOOT_CRASH_LOOP` 自动隔离）。
3. **Hook、能力与异常隔离**：
   - 如需 Hook 宿主，仅通过 `host.hookRegistrar`（强制 `PROTECT_HOST` 错误策略），**严禁**绕过宿主能力目录尝试触碰 `docs/api-and-capabilities.md` 中标记为 `NOT_EXPORTABLE` 的 6 个敏感物理 Hook 点。
   - 所有运行期回调做好防御性异常捕获与空值保护，避免触发 `PluginFaultCircuitBreaker`（10 秒内 10 次故障即自动熔断）。
4. **声明式设置页与键空间隔离**：
   - 模块设置 UI 由 `DeclarativePluginSettingsRenderer` 原生渲染，**不加载任何插件自定义 `View` 或 UI 字节码**。
   - 如插件有配置项，提供 `settings_schema.json`：`pluginId` 必须等于 `manifest.id`；每个字段 `key` 必须严格符合 `plg.<pluginId>.<localKey>`（`<localKey>` 匹配 `[a-z0-9][a-z0-9._-]{0,63}` 且不含 `..`）；仅使用 `bool`、`int`、`text`、`enum` 四种原生类型；敏感或本机私有配置标记 `"exportPolicy": "EXPORT_NEVER"`。
5. **原生库（`.so`）页对齐硬要求**：
   - `arm64-v8a`：小端 ELF64（`EM_AARCH64`），每个 `PT_LOAD` 段须满足 `p_align >= 16384 && p_align % 16384 == 0`、`p_offset % 16384 == p_vaddr % 16384`、不同 `p_flags` 的 `PT_LOAD` 不得共占同一个 16 KiB 虚拟页、无 `DT_TEXTREL`/`DF_TEXTREL`（NDK 链接加 `-Wl,-z,max-page-size=16384`）。
   - `armeabi-v7a`：小端 ELF32（`EM_ARM`），对应 4 KiB 页对齐与无 `TEXTREL` 约束。
   - `.bilp v2` 中原生库路径必须为 `payloads/<capabilityId>/<abi>/<name>.so`（单级文件名）且在 `payload-index.json` 中 1:1 声明 `kind: "NATIVE_LIB"` 与显式 `abi`。
6. **隐私与合规边界**：
   - 严禁未经用户明确授权收集、外传用户 Cookie/Token/UID/评论正文或私密数据；遥测与诊断信息不得携带 PII。

---

## 3. 编译、打包与第三方自签名步骤

### 3.1 DEX 编译（`SIGNED_CODE`）
- 目标最低 API 为 `27`（Android 8.1+）：
  ```bash
  java -cp "$ANDROID_HOME/build-tools/37.0.0/lib/d8.jar" com.android.tools.r8.D8 \
    --release --min-api 27 \
    --output build/entry-dex \
    --lib "$ANDROID_HOME/platforms/android-37/android.jar" \
    --lib plugin-api.jar \
    build/entry-classes/**/*.class
  ```
- 若有按能力懒加载的扩展 DEX，分别编译并放入 `payloads/<capabilityId>/<name>.dex`，同步登记进 `payload-index.json`（`kind: "DEX"`）。

### 3.2 `payload-index.json`（存在 `payloads/` 时必需）
- `formatVersion` 必须为 `2`；`entries` 与 ZIP 内 `payloads/` 全部非目录文件必须 **1:1 精确一致**（路径、字节 `size`、64 位小写 `sha256`、`capabilityId`、`abi`、`kind`）。

### 3.3 第三方自签名（`SIGNED_CODE` 必需）
1. 准备 **Ed25519**（推荐）或 **ECDSA P-256**（`SHA256withECDSA`）密钥对，导出 X.509 SPKI DER 公钥。
2. 写入 `META-INF/BILP_SIGNER.json`：
   ```json
   {
     "keyId": "your-publisher-ed25519-v1",
     "algorithm": "Ed25519",
     "publicKeyBase64": "<Base64 of X.509 SPKI DER>",
     "publicKeySha256": "<64-char lowercase SHA-256 of DER bytes>"
   }
   ```
3. 先将除 `META-INF/BILP_SIG.json` 外的全部文件（**必须已包含 `manifest.json` 与 `META-INF/BILP_SIGNER.json`**）打入暂存 ZIP，用本 Skill 校验脚本直接计算精确规范摘要：
   ```bash
   python3 skills/bilab-plugin-dev/scripts/check_bilp.py --print-signable-digest unsigned.bilp
   ```
   （其实现严格遵循 `docs/bilp-format.md §8.1` 的 Java `DataOutputStream` 大端编码规则。）
4. 使用私钥对 UTF-8 字符串 `"bilp.sig.v1:" + signableDigest` 签名，Base64 编码后写入 `META-INF/BILP_SIG.json`：
   ```json
   {
     "schemaVersion": 1,
     "keyId": "your-publisher-ed25519-v1",
     "algorithm": "Ed25519",
     "payloadSha256": "<64-char lowercase signableDigest>",
     "signature": "<Base64 signature>",
     "publicKeySha256": "<64-char lowercase SHA-256 of DER bytes>"
   }
   ```
5. 将 `META-INF/BILP_SIG.json` 加入最终 `.bilp` ZIP（使用正斜杠相对路径、无重复条目、确定性时间戳）。
6. 若后续更换签名私钥并保持同一 `pluginId` 升级连续性，按 `docs/bilp-format.md §8.4` 附带双签名 `META-INF/BILP_ROTATION.json`。

### 3.4 `.bilgroup` 插件组打包（可选）
- 若用户需要发布插件组：
  - 每个成员原样存放于 `packages/<pluginId>.bilp`（保留原始签名与字节，不重新打包成员 `.bilp`）；
  - 根目录放置严格模式的 `bilgroup-manifest.json`（`schemaVersion: 1`、`groupName`、`plugins: [{pluginId, versionCode, sizeBytes, packageSha256}]`，不允许额外未定义字段）。

---

## 4. 交付前强制合规验收（缺一不可）

每次生成或修改完 `.bilp` / `.bilgroup` 后，**必须**执行以下验证并向用户如实报告结果：

1. **运行本 Skill 自带零依赖合规检查器**（拦截 ZIP 安全、体积预算、保留命名空间、`com/bilab/plugin/api/` 泄漏、`manifest.json` / `settings_schema.json` / `payload-index.json` 规范、`signableDigest` 与 `BILP_SIGNER.json` 指纹一致性、ELF 16 KiB / 4 KiB 页对齐、`.bilgroup` 成员校验）：
   ```bash
   python3 skills/bilab-plugin-dev/scripts/check_bilp.py path/to/your-plugin.bilp
   # 或校验插件组：
   python3 skills/bilab-plugin-dev/scripts/check_bilp.py path/to/your-group.bilgroup
   ```
2. **主工程构建器二次核验**（若工作区存在 `Bilibili_Innocent_Lab/`）：
   ```powershell
   cd Bilibili_Innocent_Lab
   .\gradlew.bat :app:validateBilpPackage -Pbilp.file=path\to\your-plugin.bilp --console=plain --no-daemon
   ```
3. **如实区分验收层级**：静态脚本/Gradle 校验通过不等于真机运行通过；明确提示用户在设备上通过主模块「设置主页 → 插件管理 → 导入 `.bilp`（或导入插件组）」核对信任来源与权限预览，并在启用后**强行停止并冷重启官方哔哩哔哩（`tv.danmaku.bili`）**验证实际运行与诊断状态（`ACTIVE` / 无 `QUARANTINED`）。
