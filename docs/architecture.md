# 插件系统架构规范

本文档说明 [Bilibili Innocent Lab](https://github.com/jichuo1/Bilibili_Innocent_Lab) 插件子系统的双进程运行模型、跨进程载荷交付、沙箱隔离边界、安全隔离与冲突仲裁机制。

---

## 1. 双进程与零开销冷启动模型

插件系统严格区分**管理控制面（模块进程）**与**运行执行面（宿主进程）**：

| 进程域 | 进程名 / 作用域 | 核心职责 |
| --- | --- | --- |
| **模块 UI 进程** | 主模块自身进程 | 插件市场下载、`.bilp`/`.bilgroup` 导入预审、验签、用户授权落盘 (`plugin_grants.json`)、仓库索引持久化 (`plugin_index.json`)、`PluginPayloadProvider` 只读提供 |
| **宿主主进程** | `tv.danmaku.bili` (`PluginProcessScope.MAIN`) | `HostPluginCoordinator`、`PluginBootstrap`、Tier-B 声明式过滤/适应规则、Tier-C DEX/Native 运行时、UI/评论/首页/弹幕/Wire/SponsorBlock 扩展 |
| **宿主媒体进程** | `tv.danmaku.bili:ijkservice` (`PluginProcessScope.IJK_SERVICE`) | 播放器独立进程中的音视频 SPI（例如 `host.media.audio_ort`、`host.media.frame_qcom`、`host.media.frame_interpolation`） |

### 1.1 无插件零开销快路径

在宿主冷启动初期，模块通过受验远端配置 `RemoteHookConfigContract.KEY_PLUGIN_INDEX_DIGEST` 下发插件索引摘要：

- 若不存在已启用且未隔离的插件，模块向宿主发布空摘要 `""`（由 `PluginIndexCodec.expectedRemoteDigest` 生成）。
- `HostPluginCoordinator.acceptAuthorizedConfig` 与 `PluginBootstrap.bootstrap` 检测到空摘要后**立即短路返回** `PluginBootstrapStatus.SKIPPED_NO_PLUGINS`，**不查询 ContentProvider、不读本地磁盘、不启动沙箱 ClassLoader**。

### 1.2 跨进程只读载荷交付 (`PluginPayloadProvider`)

当存在活跃插件时，宿主通过 `PluginPayloadProvider`（Authority 为 `${applicationId}.plugin.payload`）按只读方式拉取索引与包文件：

```mermaid
flowchart LR
    subgraph Module["模块 UI 进程 (Control Plane)"]
        Repo["PluginRepository<br/>plugin_index.json + packages/*.bilp"]
        Grants["PluginGrantStore<br/>plugin_grants.json"]
        Revoke["PluginRevocationStore"]
        Provider["PluginPayloadProvider<br/>(只读 ContentProvider)"]
        Repo --> Provider
        Grants --> Repo
        Revoke --> Repo
    end

    subgraph Host["宿主进程 (tv.danmaku.bili / :ijkservice)"]
        Coord["HostPluginCoordinator"]
        Source["ProviderPluginPackageSource<br/>(Unstable ContentProviderClient)"]
        Cache["HostPluginPackageCache<br/>noBackupFilesDir/bil_plugins/packages"]
        Verifier["BilpPackageVerifier<br/>签名 + 预算 + ELF 对齐"]
        Boot["PluginBootstrap"]
        TierB["TierBPluginRuntime<br/>(纯规则/适应表/主题)"]
        TierC["TierCPluginRuntime<br/>(隔离沙箱 ClassLoader)"]

        Coord --> Boot
        Boot --> Source
        Source <-->|Unstable IPC / PFD| Provider
        Source --> Cache
        Cache --> Verifier
        Verifier -->|DECLARATIVE_BUNDLE| TierB
        Verifier -->|SIGNED_CODE| TierC
    end
```

关键交付约束：
1. **条款与身份门禁**：`PluginPayloadProvider` 在 `query` 与 `openFile` 入口先通过 `HostCallerIdentityVerifier` 验证调用方 UID 属于目标宿主 `tv.danmaku.bili` 或模块自身，再检查 `UserTermsConsentStore.isAuthorized`；未授权时索引返回空、包流抛出 `FileNotFoundException`。
2. **非稳定客户端通道**：`ProviderPluginPackageSource` 使用 `acquireUnstableContentProviderClient`，防止模块进程重启或异常波及宿主进程稳定；启动拉取失败在 `INDEX_UNAVAILABLE` 时最多重试 `2` 次（`MAX_BOOTSTRAP_RETRIES = 2`，退避 `250ms`、`500ms`）。
3. **索引摘要防篡改 (`PluginIndexCodec`)**：宿主读取到的 `index_json` 必须通过 `PluginIndexCodec.verifyIndexDigest(json, pluginIndexDigest)` 常量时间摘要校验，确保启用、禁用、权限与隔离代次集合完整受验。
4. **私有原子落盘**：`HostPluginPackageFiles` 以 `0400` 只读权限和临时文件 `ATOMIC_MOVE` 落盘到宿主私有 `noBackupFilesDir/bil_plugins/packages/`，持有 `.readers` 文件锁防止运行期间被清理任务误删。

---

## 2. 执行分层：Tier-B 与 Tier-C

| 对比维度 | Tier-B (`DECLARATIVE_BUNDLE`) | Tier-C (`SIGNED_CODE`) |
| --- | --- | --- |
| **执行引擎** | `TierBPluginRuntime` | `TierCPluginRuntime` |
| **代码与原生库** | **严禁**任何 `.dex`、`.so`、`.jar`、`.apk` 与 `payloads/` | 允许 Root `classes*.dex` 及 `payloads/<capabilityId>/` 按需 DEX / `.so` / 模型资源 |
| **署名要求** | 签名可选（`UNSIGNED_DECLARATIVE` 亦可加载；带签名则按签名来源归类） | **必须**携带有效 `META-INF/BILP_SIG.json`（官方签名或带 `BILP_SIGNER.json` 的第三方自签名） |
| **允许权限** | `L0_DATA_ONLY`、`L1_CONTENT_FILTER`、`L2_ADAPT_AND_HOOK`（禁止 `L3_NATIVE_OR_PRIVILEGED`） | `L0` ～ `L3_NATIVE_OR_PRIVILEGED` |
| **运行内容** | `filter_rules.json`、`adapt_patches.json`、`dex_queries.json`、`semantic_templates.json`、`theme_recipe.json`、`settings_schema.json` | 实现 `BilPlugin` 与领域 SPI（音频/插帧/评论/SponsorBlock/Hook/Wire/Filter/AgentTool） |

---

## 3. ClassLoader 防火墙与原生库去重

### 3.1 `PluginApiBridgeClassLoader` 隔离边界

所有 Tier-C 插件的父加载器均为 `PluginApiBridgeClassLoader(parent = null)`，严格遵循**先黑名单、后白名单**的解析策略：

1. **显式拒绝前缀 (`BLOCKED_CLASS_PREFIXES`)**：
   - `com.Bilibili_Innocent_Lab.`
   - `io.github.libxposed.`
   - `io.github.jichuo1.`
   - `de.robv.android.xposed.`
   - `org.lsposed.`
   - `com.bilab.core.`
   - `com.bilab.testfixtures.`
   - 精确类及其内部类拦截：`dalvik.system.VMDebug`、`com.Bilibili_Innocent_Lab`、`io.github.libxposed`、`io.github.jichuo1`。
2. **显式拒绝资源前缀 (`BLOCKED_RESOURCE_PREFIXES`)**：
   - `META-INF/`、`com/Bilibili_Innocent_Lab/`、`io/github/libxposed/`、`io/github/jichuo1/`、`dalvik/system/VMDebug`、`de/robv.android.xposed/`、`org/lsposed/`、`com/bilab/core/`、`com/bilab/testfixtures/`、`assets/`、`res/`、`lib/`、`AndroidManifest.xml`，以及根目录裸 `*.dex` 资源。
3. **允许前缀 (`DEFAULT_ALLOWED_CLASS_PREFIXES`)**：
   - `:plugin-api` 契约包：`com.bilab.plugin.api.`
   - 标准运行时：`java.`、`javax.`、`kotlin.`、`org.jetbrains.annotations.`、`org.intellij.lang.annotations.`、`android.`、`org.json.`、`org.w3c.`、`org.xml.`、`org.xmlpull.`
   - 可选的受限宿主包前缀（`hostPackagePrefix` / `additionalAllowedPrefixes`，若命中黑名单仍直接拒绝）。
4. **生命周期可回收性**：`LoadedTierCPlugin` 仅持有插件 `ClassLoader` 与 `PluginApiBridgeClassLoader` 的 `WeakReference`，卸载时执行 `ActiveRecord.clearStrongRefs()` 以便 GC 完整回收。

### 3.2 `.bilp v2` 按需物化与跨插件 `.so` 共享

`LazyPayloadMaterializer` 配合 `SharedNativeLibraryStore` 管理 `.bilp v2` 载荷：

- **冷启动零解压**：Root `classes.dex` 仅保留轻量 `BilPlugin` 入口类；`payloads/<capabilityId>/` 下的重型 `.dex`、`.so` 与模型资产仅在能力真正被 `prepare` / `acquire` 或特定 SPI 打开时从只读归档解压。
- **内容寻址去重**：完全相同的原生库集合（例如 `audio-ort` 与 `comment-classifier` 同携 `libonnxruntime.so` + `libonnxruntime4j_jni.so`）复用到同一 `bundles/<abi>/<bundleDigest>/` 目录；部分重叠时按共享运行时家族拆分为 `bundles/<abi>/<familyDigest>/` + `blobs/<abi>/<sha256>/`。
- **同进程防混载**：若同一 `(abi, soName)` 在当前进程已加载过另一 `SHA-256` 版本，直接返回 `MaterializeStatus.RESTART_REQUIRED` 阻断混载崩溃。
- **API 兼容加载策略 (`PluginClassLoaderFactory`)**：Android API >= 29 或无原生库时优先 `dalvik.system.InMemoryDexClassLoader`；API 27–28 携带原生库时将 DEX 打包为只读 `classes.jar` 并通过 `DexClassLoader` 挂载 `librarySearchPath`。

---

## 4. 启动账本、异常隔离与自动熔断

| 保护层 | 机制与实现类 | 阈值与触发结果 | 恢复策略 |
| --- | --- | --- | --- |
| **启动崩环账本** | `PluginBootLedger` (`FileBootLedgerStore`，`FileChannel.lock()` + `ATOMIC_MOVE`，分进程持久化 `boot_ledger.json`) | 执行插件代码前通过 `recordAttempt` 开槽，正常完成才调用 `markSucceeded` 关槽；连续未关闭崩溃达到 `DEFAULT_MAX_FAILURES = 2` 次即标为 `PluginQuarantineReason.BOOT_CRASH_LOOP` | 更新包（`versionCode` 或 `packageSha256` 变更）、更新主模块 `moduleVersionCode` 或用户在 UI 解除隔离（递增 `quarantineResetEpoch`）可恢复 |
| **Hook 异常保护** | `PluginHookRegistrar` 强制 `PluginHookErrorPolicy.PROTECT_HOST` | 插件 `before`/`after` 回调抛出的异常全部被捕获隔离，绝不向宿主调用栈透传 | 单次记入故障计数器 |
| **滑动窗口熔断器** | `PluginFaultCircuitBreaker` | `DEFAULT_WINDOW_MS = 10_000L`（10 秒）内累计 `DEFAULT_MAX_FAULTS = 10` 次回调异常即跳闸，同步卸载插件并释放全部 Hook/抑制租约，记录 `CALLBACK_FAULT_STORM` | 同上（属于可恢复隔离原因） |
| **运行期安全网关** | `PluginSecurityGateway` + `RuntimeRevocationCoordinator` | 仅在命中 10 类明确恶意证据（`PluginMaliciousEvidenceCode`）时触发 `REVOKE_PLUGIN` / `REVOKE_PUBLISHER` 并写入本地不可自动清空的黑名单与单调版本下限 (`PluginVersionFloor`) | 不可通过重启或重装旧包绕过（`PERMISSION_DENIED` / `SIGNATURE_MISMATCH` 属非可自动恢复隔离） |

---

## 5. 宿主适配需求与冲突仲裁

### 5.1 Pre-flight 适配需求合并 (`PluginAdaptDemand`)

宿主在构造 `AdaptPlan` 前，由 `PluginPreflight.evaluate` 对所有已启用且未隔离的插件执行**纯元数据 Pre-flight**：

- 校验 `manifest.requires` 中的能力版本范围、目标进程与授权闭包，不加载任何插件字节码或原生库；
- 将插件需要的宿主家族（如 `host.comment.observe`）通过 `AdaptPlanCatalog.closure` 计算定位闭包并合并到 `AdaptPlan`，同时向 `DexMeguvizAssistEngine` 汇总去重后的 `DexQuerySpec`（单插件上限 `8` 条，全局上限 `32` 条，且必须声明 `uniqueOnly = true` 与至少 1 个语义锚点）；
- 即使底层依赖闭包的定位范围包含敏感点（如 `MINE_ENTRY`），`HostHookPointCatalog` 仍将未授权与 `NOT_EXPORTABLE` 点严格隔离，不顺带暴露给插件。

### 5.2 主功能冲突仲裁 (`PluginConflictArbitrator`)

当插件接管某项宿主能力时，主功能在 `CoreFeatureConflictCatalog` 中按三种模式仲裁：

1. **`HOT_GATE`**（热切换租约）：已验证的高内聚试点功能（`free_copy.comment`、`free_copy.description`、`danmaku.vip_gradient_purify`、`comment.ai_rule`），通过 `FeatureSuppressionRegistry` 颁发可撤回租约即时暂停主功能，插件卸载时自动归还控制权。
2. **`COLD_ONLY`**（冷重启生效）：绝大多数在构造期一次性接线的宿主 Hook（如 `player.sponsor_block`、`media.audio_rescue`、`media.frame_interpolation` 等），必须返回 `PermissionApplyTiming.RESTART_REQUIRED`，禁止虚报即时生效。
3. **`FORBIDDEN`**（严禁干预）：安全、条款、发布身份、签名摘要、热撤销、插件管理、诊断账本、AI 凭据与隐私基线（`core.*`），任何插件请求均直接拒绝（`DENIED_CORE_IMMUTABLE` / `FORBIDDEN`）。
