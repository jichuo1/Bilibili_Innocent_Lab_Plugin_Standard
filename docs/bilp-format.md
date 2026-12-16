# `.bilp` 容器格式规范（v1 / v2）

`.bilp`（Bilibili Innocent Lab Package）是标准 ZIP 格式的插件分发包，由主模块的 `BilpPackageVerifier`、`BilpPayloadIndexCodec` 与 `PluginSignatureVerifier` 执行 fail-closed 校验（任一项不符合规范都会拒绝加载）。

---

## 1. 归档安全与路径规则

所有 `.bilp` 归档都需要通过 `ArchiveVerifier` 与 `BilpPackageVerifier` 的结构检查：

1. **ZIP 魔数校验**：前 4 字节必须为本地文件头 `50 4B 03 04`（常规 ZIP）或空归档结束标记 `50 4B 05 06`。
2. **路径规则**：
   - 只允许正斜杠 `/` 分隔的相对路径，不能出现绝对路径（`/` 开头）、反斜杠 `\`、路径穿越段 `..`、NUL 字符或控制字符；
   - 不允许重复条目名；
   - 读取条目时，实际解压字节数须与 ZIP header 声明的 `size` 一致（若声明 `>= 0`）。
3. **防压缩炸弹**：单条目未压缩大小超过 `262,144` 字节（`MIN_COMPRESSION_RATIO_CHECK_BYTES`）时，解压比 `uncompressedSize / compressedSize` 不得超过 `50.0`（`BilpPackageBudgets.MAX_COMPRESSION_RATIO`）。
4. **禁止嵌套归档与内置 API 打包**：
   - `SIGNED_CODE` 包内不允许嵌套任何 `.apk` 或 `.jar` 文件；
   - `.dex` 文件内不得包含 `com/bilab/plugin/api/` 前缀下的类定义（该 ABI 由宿主 `PluginApiBridgeClassLoader` 统一桥接）；
   - Gradle 构建任务与 `ValidateBilpPackageTask` 都会拦截上述违规条目。

---

## 2. 体积与条目上限

下表对应主仓库源码中的常量定义（`BilpPackageBudgets`、`ZipLimits.TIER_B_DEFAULTS` 与 `SIGNED_CODE_ZIP_LIMITS`）：

| 限制项 | `DECLARATIVE_BUNDLE`（Tier-B） | `SIGNED_CODE` v1 | `SIGNED_CODE` v2 |
| --- | :---: | :---: | :---: |
| **整包上限** | `4 MiB`（`4,194,304` B） | `32 MiB`（`33,554,432` B） | `160 MiB`（`167,772,160` B） |
| **最大 ZIP 条目数** | `128` | `256` | `512`（`MAX_ENTRIES_V2`） |
| **`manifest.json` 上限** | `256 KiB`（`262,144` B） | `256 KiB` | `256 KiB` |
| **其余 JSON 配置条目上限** | `2 MiB`（`2,097,152` B） | `2 MiB` | `2 MiB`（`MAX_JSON_ENTRY_BYTES`） |
| **签名 / 轮换 / 签名者文件上限** | `16 KiB`（`16,384` B） | `16 KiB` | `16 KiB`（`MAX_ENVELOPE_BYTES`） |
| **单 `.dex` 条目上限** | 禁止 | `8 MiB`（通用条目限制） | `16 MiB`（`MAX_DEX_ENTRY_BYTES`） |
| **单 `.so` 原生库上限** | 禁止 | `8 MiB` | `64 MiB`（`MAX_NATIVE_ENTRY_BYTES`） |
| **单模型 / 资源条目上限** | — | — | `64 MiB`（`MAX_MODEL_ENTRY_BYTES`） |
| **单能力载荷累计上限** | 禁止 | — | `96 MiB`（`MAX_CAPABILITY_TOTAL_BYTES`） |
| **禁用扩展名 / 目录** | `.dex`、`.so`、`.jar`、`.apk`、`payload-index.json`、`payloads/` | `.apk`、`.jar` | `.apk`、`.jar` |

> [!NOTE]
> `app/build.gradle.kts` 中的构建时 `ValidateBilpPackageTask` 允许扫描上限为 `256 MiB`，但运行时安装与在线下载均受 `BilpPackageBudgets.MAX_V2_PACKAGE_BYTES = 160 MiB` 限制，正式分发的包不要超过 `160 MiB`。

---

## 3. 容器目录布局

### 3.1 `.bilp v2`（推荐，按能力懒加载布局）

```text
example-plugin-v1.0.0.bilp (ZIP)
├── manifest.json                         # [必需] 插件元数据、权限、所需宿主能力与入口声明
├── payload-index.json                    # [有 payloads/ 时必需] v2 载荷索引清单
├── settings_schema.json                  # [可选] 声明式设置界面定义
├── filter_rules.json                     # [可选] 声明式内容过滤规则
├── adapt_patches.json                    # [可选] 声明式宿主版本成员适配表
├── dex_queries.json                      # [可选] 有界后台 DEX 查询规范 (<= 8 条)
├── semantic_templates.json               # [可选] 语义过滤模板规则
├── theme_recipe.json                     # [可选] 声明式主题配置
├── classes.dex                           # [SIGNED_CODE] 轻量入口 DEX（仅含 BilPlugin 实现）
├── classes2.dex ...                      # [可选] 根目录多 DEX（不建议放重型逻辑）
├── payloads/
│   └── <capabilityId>/
│       ├── <name>.dex                    # [可选] 能力专属延迟加载 DEX
│       ├── arm64-v8a/<lib>.so            # [可选] 16 KiB 页对齐 ELF64 原生库
│       ├── armeabi-v7a/<lib>.so          # [可选] 4 KiB 页对齐 ELF32 原生库
│       └── common/<asset>                # [可选] 架构无关模型权重或资源（如 .onnx / .bin）
└── META-INF/
    ├── BILP_SIG.json                     # [SIGNED_CODE 必需] 容器签名文件
    ├── BILP_SIGNER.json                  # [第三方自签名必需] 外部发布者公钥描述符
    └── BILP_ROTATION.json                # [密钥轮换可选] 双签名密钥轮换证明
```

### 3.2 `.bilp v1`（兼容旧布局）

包内没有 `payload-index.json` 与 `payloads/` 时，自动按 v1 布局解析：
- `SIGNED_CODE` 若包含原生库，需直接放在 `lib/arm64-v8a/<name>.so` 或 `lib/armeabi-v7a/<name>.so`（单级文件名，不允许子目录）。
- 整包未压缩上限收紧为 `32 MiB`，最大条目数 `256`。

---

## 4. `manifest.json` 规范

完整 JSON Schema 见 [`schemas/manifest.schema.json`](../schemas/manifest.schema.json)。

| 字段 | 类型 | 必需 | 默认值 | 说明与校验规则 |
| --- | --- | :---: | --- | --- |
| `id` | `string` | 是 | — | 匹配 `^[a-z0-9][a-z0-9._-]{2,63}$` 且不含 `..`。外部签名不得以 `com.bilab.`、`com.bilibili_innocent_lab.` 开头，也不能等于 `com.bilab` / `com.bilibili_innocent_lab` |
| `versionCode` | `int` | 是 | — | 正整数（`>= 1`），用于升级比较与防降级下限（`PluginVersionFloor`） |
| `versionName` | `string` | 是 | — | 非空（非全空白）展示版本号 |
| `displayName` | `string` | 是 | — | 非空（非全空白）插件展示名称 |
| `tier` | `string` | 是 | — | `DECLARATIVE_BUNDLE` 或 `SIGNED_CODE` |
| `minApiLevel` | `int` | 否 | `2` | `>= 1`，须落在宿主支持区间 `[1, 2]` 内 |
| `maxApiLevel` | `int` | 否 | `2` | `>= minApiLevel` |
| `minHostVersionCode` | `long` | 否 | `0` | 最低宿主版本码（`>= 0`） |
| `maxHostVersionCode` | `long` | 否 | `Long.MAX_VALUE` | 最高宿主版本码（`>= minHostVersionCode`） |
| `permissions` | `string[]` | 否 | `[]` | 枚举：`L0_DATA_ONLY`、`L1_CONTENT_FILTER`、`L2_ADAPT_AND_HOOK`、`L3_NATIVE_OR_PRIVILEGED`。`DECLARATIVE_BUNDLE` 不能申请 `L3_NATIVE_OR_PRIVILEGED` |
| `capabilities` | `object[]` | 否 | `[]` | 最多 `8` 项（无 `capabilities` 时兼容读取旧别名 `provides`）；每项含 `localId`、`displayName`、`permission`（须被顶层 `permissions` 覆盖） |
| `entryClass` | `string \| null` | 条件 | `null` | `SIGNED_CODE` 必须提供非空类全名（实现 `BilPlugin`）；`DECLARATIVE_BUNDLE` 必须为 `null` 或省略 |
| `sha256` | `string \| null` | 否 | `null` | 可选 64 位 hex，须等于排除 `manifest.json` 和 `META-INF/BILP_SIG.json` 后其余条目的规范内容摘要（`computeContentDigest`） |
| `publicKeySha256` | `string \| null` | 否 | `null` | 可选 64 位 hex；非空时须与最终验签通过的签名者公钥 `SHA-256` 常量时间匹配 |
| `requires` | `object[]` | 否 | `[]` | 最多 `16` 项，声明所依赖的宿主能力（`capabilityId`、`minVersion`、`maxVersion`、`accessMode`、`optional`、`processes`、`requestTiming`） |
| `targetProcesses` | `string[]` | 否 | `["MAIN"]` | 非空子集：`MAIN`、`IJK_SERVICE` |

---

## 5. `payload-index.json` 规范（v2）

完整 JSON Schema 见 [`schemas/payload-index.schema.json`](../schemas/payload-index.schema.json)。当包内存在 `payloads/` 目录时必须提供该清单，且索引条目与归档文件**一一对应**（不能多写也不能漏写）：

- 顶层：`formatVersion` 必须为 `2`，`entries` 为最多 `512` 项的对象数组。
- 单条字段：
  - `path`：必须位于 `payloads/<capabilityId>/` 下，不能包含 `.apk` 或 `.jar`。
  - `capabilityId`：匹配 `[a-zA-Z0-9._-]+`。
  - `abi`：可选 `null`（省略等价于 `null`），非空时仅允许 `"arm64-v8a"` 或 `"armeabi-v7a"`。
  - `kind`：
    - `NATIVE_LIB`：必须显式指定 `abi`，路径为 `payloads/<capabilityId>/<abi>/<name>.so`（单级 `.so` 文件）；同时 `manifest.permissions` 须包含 `L3_NATIVE_OR_PRIVILEGED`。
    - `MODEL_ASSET` / `RESOURCE`：无 `abi` 时放在 `payloads/<capabilityId>/common/<file>`；指定 `abi` 时放在 `payloads/<capabilityId>/<abi>/<file>`。
    - `DEX`：必须以 `.dex` 结尾；若指定 `abi`，需位于 `payloads/<capabilityId>/<abi>/...`。
  - `size`：字节长度（整数 `>= 1`），满足单类条目上限以及单个 `capabilityId` 累计 `<= 96 MiB`。
  - `sha256`：64 位 hex（推荐小写）。

---

## 6. `settings_schema.json` 规范

完整 JSON Schema 见 [`schemas/settings_schema.schema.json`](../schemas/settings_schema.schema.json)。模块设置页由 `DeclarativePluginSettingsRenderer` 原生渲染，不加载任何第三方 `View` 或 UI 字节码。

- 顶层：`pluginId`（必须等于 `manifest.id`）、`schemaVersion`（默认 `1`，`>= 1`）、`fields`（字段数组）。
- 键名隔离（`PluginSettingKeySpace`）：每个字段 `key` 必须满足 `plg.<pluginId>.<localKey>`，其中 `<localKey>` 匹配 `[a-z0-9][a-z0-9._-]{0,63}` 且不含 `..`。
- `exportPolicy`：可选 `"EXPORTABLE"`（默认，随 `.bilpbak` 明文设置备份导出）或 `"EXPORT_NEVER"`（仅保存在本机）。
- 支持的 4 种字段 `type`（解析大小写不敏感）：

| `type` | 渲染控件（`DeclarativeSettingControl`） | 专有字段与约束 |
| --- | --- | --- |
| `bool` / `boolean` | `SwitchControl` | `defaultValue`（`boolean`，默认 `false`） |
| `int` / `integer` | `SliderOrIntControl` | `defaultValue`（必需，`int`）、`min`（`int`）、`max`（`int`），且 `min <= defaultValue <= max` |
| `text` / `string` | `TextInputControl` | `defaultValue`（`string`，默认 `""`）、`maxLength`（`int > 0`，默认 `4096`） |
| `enum` | `EnumSelectorControl` | `options`（必需，非空且无重复字符串数组）、`defaultValue`（`string`，须在 `options` 中，省略时取首项） |

---

## 7. 其他声明式 JSON 文件

`BilpPackageVerifier` 还支持在归档根目录放置以下声明文件（Tier-B 与 Tier-C 均可按需携带）：

| 文件名 | 根结构 | 字段与限制 |
| --- | --- | --- |
| `filter_rules.json` | `{rulesetId, version?, rules[]}` | `rules` 元素：`ruleId`、`surface`（`FEED` \| `COMMENT` \| `DYNAMIC` \| `DANMAKU` \| `SEARCH` \| `RELATED_VIDEO`）、`keywords[]`、`blockedAuthors[]`、`blockedAuthorIds[]`（`long[]`）、`minWeight?`、`regexPattern?`（长度 `1..512` 且为合法正则） |
| `adapt_patches.json` | `{tableId, schemaVersion?, entries[]}` | `entries` 元素：`key`、`ownerClassName`、`memberName`、`descriptor?`、`minHostVersionCode?`、`maxHostVersionCode?` |
| `dex_queries.json` | `[...]` 或 `{queries: [...]}` | 最多 `8` 项 `DexQuerySpec`：`queryId`（唯一）、`withinPackages[]`、`methodName?`、`returnType?`、`parameterTypes[]?`、`requiredStrings[]`、`invokedMethods[]`、`uniqueOnly`（`boolean`，必须为 `true` 才会合入运行期计划），且至少包含 1 个语义锚点 |
| `semantic_templates.json` | `[...]` 或 `{templates: [...]}` | 元素：`templateId`、`surface`、`displayName`、`promptTemplate`、`positiveHints[]`、`negativeHints[]`、`maxInputChars`（默认 `1024`，`> 0`） |
| `theme_recipe.json` | `{recipeId, displayName, ...}` | `preferDark?`、`surfaceArgb?`、`accentArgb?`、`textPrimaryArgb?`、`textSecondaryArgb?`、`cornerRadiusDp`（默认 `16.0`，`>= 0`）、`backdropBlurDp`（默认 `0.0`，`>= 0`） |

---

## 8. 加密签名、信任层级与密钥轮换

### 8.1 规范摘要 (`signableDigest`) 算法

`BilpPackageVerifier` 对归档中除 `META-INF/BILP_SIG.json` 外的全部非目录条目计算规范字节流摘要（使用 Java `DataOutputStream` 大端编码）：

1. 将 `(entryName, entrySizeLong, entrySha256LowerHex)` 按 `entryName` UTF-16 字典序升序排列；
2. 写入 `writeInt(count)`（4 字节大端整数）；
3. 对每个条目依次写入：
   - `writeInt(nameUtf8.size)` + `nameUtf8`；
   - `writeLong(entrySizeLong)`（8 字节大端长整数）；
   - `writeInt(shaAscii.size)`（固定 `64`）+ `shaAscii`（64 字节小写 ASCII hex）；
4. 对整个字节序列计算 `SHA-256` 并编码为 64 位小写 hex，即 `signableDigest`。
5. 待签名原文字节为 UTF-8 字符串：`"bilp.sig.v1:" + signableDigest`。

### 8.2 `META-INF/BILP_SIG.json` 格式

```json
{
  "schemaVersion": 1,
  "keyId": "publisher-ed25519-v1",
  "algorithm": "Ed25519",
  "payloadSha256": "<64-char lowercase signableDigest>",
  "signature": "<Base64 signature of 'bilp.sig.v1:' + payloadSha256>",
  "publicKeySha256": "<optional 64-char lowercase SHA-256 of X.509 SPKI publicKey bytes>"
}
```

- **支持算法**：`"Ed25519"`（44 字节 X.509 SPKI，前缀 `302a300506032b6570032100`）与 `"SHA256withECDSA"`（NIST P-256 X.509 SPKI）。
- **`publicKeySha256` 计算**：对解码后的 X.509 SubjectPublicKeyInfo（DER）公钥字节做 `SHA-256` 并转为 64 位小写 hex。

### 8.3 信任层级与第三方自签名（`META-INF/BILP_SIGNER.json`）

| 信任来源（`PluginTrustOrigin`） | 验签条件与约束 |
| --- | --- |
| `OFFICIAL_BUILTIN` | 主模块内建信任状态 |
| `OFFICIAL_SIGNED` | 由主模块 `TrustedSignerRegistry.DEFAULT_TRUSTED_SIGNERS` 中内置根公钥验签通过（`bilab-root-ecdsa-p256-v1` / `bilab-root-ed25519-v1`） |
| `EXTERNAL_SIGNED` | 当内置注册表未命中时，若存在 `META-INF/BILP_SIGNER.json` 且当前入口允许外部自签名（如本地导入、`.bilgroup` 导入、宿主装配）：<br>1. `manifest.id` 不得属于 `com.bilab`、`com.bilab.*`、`com.bilibili_innocent_lab`、`com.bilibili_innocent_lab.*`；<br>2. `META-INF/BILP_SIGNER.json` 必须包含 `keyId`、`algorithm`、`publicKeyBase64`（X.509 SPKI DER 的 Base64）、`publicKeySha256`（与 DER `SHA-256` 一致）；<br>3. 该公钥不在本地或云控撤销表 `revokedSignerSha256` 中。 |
| `UNSIGNED_DECLARATIVE` | 仅限未附带 `META-INF/BILP_SIG.json` 且未声明 `manifest.publicKeySha256` 的 `DECLARATIVE_BUNDLE`。 |

### 8.4 密钥轮换证明（`META-INF/BILP_ROTATION.json`）

当发布者需要更换签名私钥并保持同一 `pluginId` 的连续升级（避免触发签名变更提示 `requiresIdentityMigration` 或降级拦截）时，可在新公钥签名的 `.bilp` 中附带 `META-INF/BILP_ROTATION.json`（`schemaVersion = 1`）：

- 规范签名原文（UTF-8，`\n` 结尾）：
  ```text
  bilp.key_rotation.v1
  pluginId=<id>
  previousKeyId=<previousKeyId>
  previousPublicKeySha256=<64-hex>
  newKeyId=<newKeyId>
  newAlgorithm=<Ed25519|SHA256withECDSA>
  newPublicKeySha256=<64-hex>
  minSafeVersionCode=<int>
  issuedAtEpochSec=<long>
  ```
- 必须同时由旧私钥签名（`previousKeySignatureBase64`）与新私钥签名（`newKeySignatureBase64`）；
- 外部签名者轮换时需额外附带 `previousAlgorithm` 与 `previousPublicKeyBase64`，且当前包满足 `manifest.versionCode >= minSafeVersionCode`，新旧公钥不能相同，也不能命中已吊销列表。

---

## 9. ABI 与 ELF 页对齐要求

`Elf16KbVerifier` 会在容器验包和运行期解压前检查所有 `.so` 的页对齐情况，不通过直接报 `PluginQuarantineReason.ELF_ALIGNMENT_INVALID` 并隔离，不做降级回退：

| ABI 目录 | ELF 格式与架构 | 对齐与 Bionic 约束 |
| --- | --- | --- |
| `arm64-v8a` | 小端 ELF64（`EI_CLASS = 2`，`e_machine = 183` / `EM_AARCH64`） | 至少存在 1 个 `PT_LOAD` 段；每个 `PT_LOAD` 满足 `p_align >= 16384 && p_align % 16384 == 0`；`p_offset % 16384 == p_vaddr % 16384`；不同 `p_flags` 的 `PT_LOAD` 段不能共占同一个 16 KiB 虚拟页；`PT_DYNAMIC` 不含 `DT_TEXTREL` / `DF_TEXTREL` |
| `armeabi-v7a` | 小端 ELF32（`EI_CLASS = 1`，`e_machine = 40` / `EM_ARM`） | 至少存在 1 个 `PT_LOAD` 段；每个 `PT_LOAD` 满足 `p_align >= 4096 && p_align % 4096 == 0`；`p_offset % 4096 == p_vaddr % 4096`；不同 `p_flags` 不能共占同一个 4 KiB 虚拟页；无 `TEXTREL` |
