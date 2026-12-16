# 插件系统架构规范

本文说明 [Bilibili Innocent Lab](https://github.com/jichuo1/Bilibili_Innocent_Lab) 插件子系统的进程分工、跨进程包交付、ClassLoader 隔离、崩溃保护与冲突仲裁机制。

---

## 1. 进程分工与冷启动跳过

插件系统把**管理面（模块进程）**与**执行面（宿主进程）**分开：

| 进程域 | 进程名 / 作用域 | 职责 |
| --- | --- | --- |
| **模块 UI 进程** | 主模块自身进程 | 插件市场下载、`.bilp`/`.bilgroup` 导入审查、验签、用户授权落盘（`plugin_grants.json`）、仓库索引持久化（`plugin_index.json`）以及 `PluginPayloadProvider` 只读提供 |
| **宿主主进程** | `tv.danmaku.bili`（`PluginProcessScope.MAIN`） | `HostPluginCoordinator`、`PluginBootstrap`、Tier-B 声明式过滤/适配规则、Tier-C DEX/Native 运行时，以及 UI/评论/首页/弹幕/Wire/SponsorBlock 扩展 |
| **宿主媒体进程** | `tv.danmaku.bili:ijkservice`（`PluginProcessScope.IJK_SERVICE`） | 播放器独立进程中的音视频 SPI（如 `host.media.audio_ort`、`host.media.frame_qcom`、`host.media.frame_interpolation`） |

### 1.1 未启用插件时的快路径

宿主冷启动初期，模块通过受验远端配置 `RemoteHookConfigContract.KEY_PLUGIN_INDEX_DIGEST` 下发插件索引摘要：

- 如果当前没有已启用且未隔离的插件，模块会下发空摘要 `""`（由 `PluginIndexCodec.expectedRemoteDigest` 生成）。
- `HostPluginCoordinator.acceptAuthorizedConfig` 与 `PluginBootstrap.bootstrap` 看到空摘要后会直接返回 `PluginBootstrapStatus.SKIPPED_NO_PLUGINS`，跳过 ContentProvider 查询、本地磁盘读取与沙箱 ClassLoader 初始化。

### 1.2 跨进程只读交付（`PluginPayloadProvider`）

存在活跃插件时，宿主通过 `PluginPayloadProvider`（Authority 为 `${applicationId}.plugin.payload`）以只读方式拉取索引和包文件：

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
        TierB["TierBPluginRuntime<br/>(纯规则/适配表/主题)"]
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

交付约束：
1. **条款与调用方校验**：`PluginPayloadProvider` 在 `query` 与 `openFile` 入口先通过 `HostCallerIdentityVerifier` 校验调用方 UID 是否属于 `tv.danmaku.bili` 或模块自身，再检查 `UserTermsConsentStore.isAuthorized`；未通过时索引返回空，打开包流抛出 `FileNotFoundException`。
2. **非稳定客户端通道**：`ProviderPluginPackageSource` 使用 `acquireUnstableContentProviderClient`，避免模块进程重启或异常牵连宿主；拉取索引遇到 `INDEX_UNAVAILABLE` 时最多重试 `2` 次（`MAX_BOOTSTRAP_RETRIES = 2`，退避 `250ms`、`500ms`）。
3. **索引摘要校验（`PluginIndexCodec`）**：宿主读到的 `index_json` 必须通过 `PluginIndexCodec.verifyIndexDigest(json, pluginIndexDigest)` 常量时间摘要核对，确保启用状态、权限和隔离代次没有被篡改。
4. **私有原子落盘**：`HostPluginPackageFiles` 以 `0400` 只读权限和临时文件 `ATOMIC_MOVE` 写入宿主私有目录 `noBackupFilesDir/bil_plugins/packages/`，并持有 `.readers` 文件锁防止运行期间被清理任务删掉。

---

## 2. 执行分层：Tier-B 与 Tier-C

| 对比项 | Tier-B（`DECLARATIVE_BUNDLE`） | Tier-C（`SIGNED_CODE`） |
| --- | --- | --- |
| **执行引擎** | `TierBPluginRuntime` | `TierCPluginRuntime` |
| **代码与原生库** | 不允许包含任何 `.dex`、`.so`、`.jar`、`.apk` 或 `payloads/` | 允许根目录 `classes*.dex` 及 `payloads/<capabilityId>/` 下的按需 DEX / `.so` / 模型资源 |
| **签名要求** | 签名可选（`UNSIGNED_DECLARATIVE` 也可加载；带签名则按签名来源归类） | 必须附带有效 `META-INF/BILP_SIG.json`（官方签名或带 `BILP_SIGNER.json` 的第三方自签名） |
| **允许权限** | `L0_DATA_ONLY`、`L1_CONTENT_FILTER`、`L2_ADAPT_AND_HOOK`（不允许 `L3_NATIVE_OR_PRIVILEGED`） | `L0` ～ `L3_NATIVE_OR_PRIVILEGED` |
| **承载内容** | `filter_rules.json`、`adapt_patches.json`、`dex_queries.json`、`semantic_templates.json`、`theme_recipe.json`、`settings_schema.json` | 实现 `BilPlugin` 及领域 SPI（音频/插帧/评论/SponsorBlock/Hook/Wire/Filter/AgentTool） |

---

## 3. ClassLoader 隔离与原生库去重

### 3.1 `PluginApiBridgeClassLoader` 隔离边界

所有 Tier-C 插件的父加载器均为 `PluginApiBridgeClassLoader(parent = null)`，按**先黑名单、后白名单**的顺序加载类与资源：

1. **拒绝类前缀（`BLOCKED_CLASS_PREFIXES`）**：
   - `com.Bilibili_Innocent_Lab.`
   - `io.github.libxposed.`
   - `io.github.jichuo1.`
   - `de.robv.android.xposed.`
   - `org.lsposed.`
   - `com.bilab.core.`
   - `com.bilab.testfixtures.`
   - 精确类及其内部类拦截：`dalvik.system.VMDebug`、`com.Bilibili_Innocent_Lab`、`io.github.libxposed`、`io.github.jichuo1`。
2. **拒绝资源前缀（`BLOCKED_RESOURCE_PREFIXES`）**：
   - `META-INF/`、`com/Bilibili_Innocent_Lab/`、`io/github/libxposed/`、`io/github/jichuo1/`、`dalvik/system/VMDebug`、`de/robv/android/xposed/`、`org/lsposed/`、`com/bilab/core/`、`com/bilab/testfixtures/`、`assets/`、`res/`、`lib/`、`AndroidManifest.xml`，以及根目录裸 `*.dex` 资源。
3. **放行类前缀（`DEFAULT_ALLOWED_CLASS_PREFIXES`）**：
   - `:plugin-api` 契约包：`com.bilab.plugin.api.`
   - 标准运行时：`java.`、`javax.`、`kotlin.`、`org.jetbrains.annotations.`、`org.intellij.lang.annotations.`、`android.`、`org.json.`、`org.w3c.`、`org.xml.`、`org.xmlpull.`
   - 可选的受限宿主包前缀（`hostPackagePrefix` / `additionalAllowedPrefixes`；若同时命中黑名单仍会被拒绝）。
4. **卸载回收**：`LoadedTierCPlugin` 仅持有插件 `ClassLoader` 与 `PluginApiBridgeClassLoader` 的 `WeakReference`，卸载时调用 `ActiveRecord.clearStrongRefs()` 释放强引用，便于 GC 回收。

### 3.2 `.bilp v2` 按需解压与跨插件 `.so` 共享

`LazyPayloadMaterializer` 配合 `SharedNativeLibraryStore` 管理 `.bilp v2` 的懒加载载荷：

- **冷启动不解压重型载荷**：根目录 `classes.dex` 只保留轻量 `BilPlugin` 入口类；`payloads/<capabilityId>/` 下的扩展 `.dex`、`.so` 与模型文件仅在对应能力调用 `prepare` / `acquire` 或打开特定 SPI 时才从只读包解压。
- **内容寻址去重**：原生库集合相同时（例如 `audio-ort` 与 `comment-classifier` 都携带 `libonnxruntime.so` + `libonnxruntime4j_jni.so`），直接复用同一 `bundles/<abi>/<bundleDigest>/` 目录；部分重叠时按共享运行时家族拆成 `bundles/<abi>/<familyDigest>/` + `blobs/<abi>/<sha256>/`。
- **同进程防混载**：若同一 `(abi, soName)` 在当前进程已加载过另一 `SHA-256` 版本，直接返回 `MaterializeStatus.RESTART_REQUIRED`，避免混载崩溃。
- **按 API 版本选择加载器（`PluginClassLoaderFactory`）**：Android API >= 29 或无原生库时优先用 `dalvik.system.InMemoryDexClassLoader`；API 27–28 且含原生库时，将 DEX 打包为只读 `classes.jar`，再通过 `DexClassLoader` 挂载 `librarySearchPath`。

---

## 4. 启动记录、异常隔离与自动熔断

| 保护层 | 机制与实现类 | 阈值与触发行为 | 恢复方式 |
| --- | --- | --- | --- |
| **启动崩溃记录** | `PluginBootLedger`（`FileBootLedgerStore`，`FileChannel.lock()` + `ATOMIC_MOVE`，分进程保存 `boot_ledger.json`） | 执行插件代码前先调用 `recordAttempt` 记下尝试，加载正常完成后再调用 `markSucceeded` 清除未完成标记；连续 `DEFAULT_MAX_FAILURES = 2` 次启动中断即标为 `PluginQuarantineReason.BOOT_CRASH_LOOP` 并隔离 | 更新插件包（`versionCode` 或 `packageSha256` 变化）、更新主模块 `moduleVersionCode`，或在 UI 手动解除隔离（递增 `quarantineResetEpoch`） |
| **Hook 异常保护** | `PluginHookRegistrar` 强制启用 `PluginHookErrorPolicy.PROTECT_HOST` | 插件 `before`/`after` 回调抛出的异常全部被捕获隔离，不会抛到宿主调用栈 | 单次记入故障计数 |
| **滑动窗口熔断器** | `PluginFaultCircuitBreaker` | `DEFAULT_WINDOW_MS = 10_000L`（10 秒）内累计 `DEFAULT_MAX_FAULTS = 10` 次回调异常即触发熔断，同步卸载插件并释放全部 Hook 与抑制租约，记录 `CALLBACK_FAULT_STORM` | 同上（属于可恢复隔离原因） |
| **运行期安全网关** | `PluginSecurityGateway` + `RuntimeRevocationCoordinator` | 仅在命中 10 类明确恶意证据（`PluginMaliciousEvidenceCode`）时触发 `REVOKE_PLUGIN` / `REVOKE_PUBLISHER`，写入本地不可自动清空的黑名单与单调版本下限（`PluginVersionFloor`） | 无法通过重启或重装旧包绕过（`PERMISSION_DENIED` / `SIGNATURE_MISMATCH` 同样不可自动恢复） |

---

## 5. 宿主适配需求与冲突仲裁

### 5.1 Pre-flight 适配需求合并（`PluginAdaptDemand`）

宿主构造 `AdaptPlan` 之前，由 `PluginPreflight.evaluate` 对所有已启用且未隔离的插件做纯元数据预检：

- 检查 `manifest.requires` 中的能力版本范围、目标进程与权限要求，此阶段不加载任何插件字节码或原生库；
- 将插件所需的宿主家族（如 `host.comment.observe`）通过 `AdaptPlanCatalog.closure` 展开定位依赖并合并进 `AdaptPlan`，同时向 `DexMeguvizAssistEngine` 汇总去重后的 `DexQuerySpec`（单插件上限 `8` 条，全局上限 `32` 条，且必须声明 `uniqueOnly = true` 与至少 1 个语义锚点）；
- 即使底层定位依赖经过敏感点（如 `MINE_ENTRY`），`HostHookPointCatalog` 仍会隔离未授权点和 `NOT_EXPORTABLE` 点，不会顺带暴露给插件。

### 5.2 主功能冲突仲裁（`PluginConflictArbitrator`）

当插件接管某项宿主能力时，主功能在 `CoreFeatureConflictCatalog` 中按三种模式处理：

1. **`HOT_GATE`（热切换租约）**：当前支持热切换的功能（`free_copy.comment`、`free_copy.description`、`danmaku.vip_gradient_purify`、`comment.ai_rule`）会通过 `FeatureSuppressionRegistry` 颁发可撤回租约，即时暂停主功能，插件卸载后自动归还控制权。
2. **`COLD_ONLY`（冷重启生效）**：大多数在构造期一次性接线的宿主 Hook（如 `player.sponsor_block`、`media.audio_rescue`、`media.frame_interpolation` 等）必须返回 `PermissionApplyTiming.RESTART_REQUIRED`，不会报告为即时生效。
3. **`FORBIDDEN`（不可干预）**：安全、条款、发布身份、签名摘要、热撤销、插件管理、诊断账本、AI 凭据与隐私基线（`core.*`），任何插件请求均直接拒绝（`DENIED_CORE_IMMUTABLE` / `FORBIDDEN`）。
