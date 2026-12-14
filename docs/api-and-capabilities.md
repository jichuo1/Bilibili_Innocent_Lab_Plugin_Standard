# `:plugin-api` 契约与宿主能力目录

本文档完整收录 `com.bilab.plugin.api` 模块公开契约、宿主能力目录 (`HostCapabilityCatalog`)、物理 Hook 点目录 (`HostHookPointCatalog`)、权限授权/吊销生命周期、声明式配置隔离与隐私安全禁令。

---

## 1. API 代次与二进制兼容契约

`com.bilab.plugin.api.model.PluginApiVersion` 定义 ABI/SPI 兼容区间：

- `MIN_SUPPORTED_API_LEVEL = 1`
- `CURRENT_API_LEVEL = 2`
- `UNBOUNDED_MAX_API_LEVEL = Int.MAX_VALUE`

| API Level | 新增 / 稳定能力范围 |
| :---: | --- |
| **Level 1** | `BilPlugin`、`PluginSession`、`PluginResourceScope`、`PluginHostContext`、`ContentFilterExtension`、`DanmakuBatchFilter`、`WireExtension`、`AgentToolExtension`、`PluginHookRegistrar`、`PluginAudioSpeechFactory`、`PluginFrameQcomFactory`、`PluginFrameRifeFactory`、基础 `PluginCommentClassifierFactory` |
| **Level 2** | `PluginHostContext.capabilityClient` (`PluginCapabilityClient`)、`PluginCommentClassifier.predictPageBatch` (`PluginCommentPageItem` Zero-PII 页级融合)、`PluginCommentBatchScore.promoProbs` (`copyWithPromo`)、`PluginSponsorBlockFactory` / `PluginSponsorBlockClient` |

R8 混淆与桥接契约（`bil-plugin-api.pro`）：
- 主模块对 `com.bilab.plugin.api.**`（类/接口/枚举）及 `kotlin.**` 执行完整 `-keep`；
- 插件编译时**必须**以 `compileOnly` 引入 `:plugin-api`，严禁在插件 DEX 中打入 `com/bilab/plugin/api/` 下的类定义。

---

## 2. 入口与核心扩展 SPI

### 2.1 `BilPlugin` 与生命周期 (`com.bilab.plugin.api.spi`)

```kotlin
interface BilPlugin {
    val manifest: PluginManifest
    fun onLoad(host: PluginHostContext): PluginSession
    fun onUnload(session: PluginSession) { session.close() }
}

interface PluginSession : AutoCloseable {
    val pluginId: String
    val isActive: Boolean
}

interface PluginResourceScope : AutoCloseable {
    fun register(tag: String, resource: AutoCloseable): AutoCloseable
    fun registerTrimCallback(tag: String, onTrim: (severityLevel: Int) -> Unit): AutoCloseable
    companion object {
        const val TRIM_HIDDEN = 0
        const val TRIM_MODERATE = 1
        const val TRIM_CRITICAL = 2
    }
}
```

### 2.2 `PluginHostContext` 宿主门面

| 成员 / 方法 | 权限或限制 | 说明 |
| --- | --- | --- |
| `appInfo: HostAppInfo` | 无 | 只读宿主身份：`packageName`、`versionCode`、`versionName`、`processName`、`abi` |
| `themeSnapshot: HostThemeSnapshot` | 无 | 只读主题：`isDark`、`surfaceColor`、`accentColor`、`textPrimaryColor`、`textSecondaryColor`、`density`、`cornerRadiusDp` |
| `resourceScope: PluginResourceScope` | 无 | 绑定插件会话生命周期；卸载或内存 Trim 时自动回调/清理 |
| `hookRegistrar: PluginHookRegistrar?` | `L2_ADAPT_AND_HOOK` | 受保护的 Hook 注册器（强制 `PluginHookErrorPolicy.PROTECT_HOST`） |
| `capabilityClient: PluginCapabilityClient` | 能力闭包 | 查询、准备（懒加载原生/DEX）与获取能力租约句柄 (`HostCapabilityHandle`) |
| `isPermissionGranted(permission)` | 无 | 检查当前会话已授权权限闭包含义（`granted.includes(permission)`） |
| `resolveMember(queryId)` / `resolveField(queryId)` | `L2_ADAPT_AND_HOOK` | 返回不透明的宿主颁发句柄 `ResolvedMemberRef` / `ResolvedFieldRef` |
| `readSettingBool` / `Int` / `String` | 命名空间隔离 | 仅允许读取 `plg.<pluginId>.<localKey>`，越界访问直接被拒绝并记数 |
| `registerContentFilter(extension)` | `L1_CONTENT_FILTER` | 注册首页卡片 (`FeedCardView`)、评论 (`CommentView`)、动态 (`DynamicItemView`) 过滤器 |
| `registerDanmakuBatchFilter(filter)` | `L1_CONTENT_FILTER` | 零装箱批弹幕过滤/改色 (`ACTION_KEEP=0`, `ACTION_DROP=1`, `ACTION_RECOLOR=2`) |
| `registerWireExtension(extension)` | `L2_ADAPT_AND_HOOK` | 按 `supportedPaths` 观察或改写 gRPC/KMP Wire 数据包 (`Unchanged` / `Drop` / `Replace`) |
| `registerAgentToolExtension(extension)` | `L1_CONTENT_FILTER` | 注册沙箱 Agent 工具（默认 `maxOutputChars = 4096`，输出视为非可信字符串） |
| `logInfo(tag, msg)` / `logError(tag, msg)` | 受保护 | 写入宿主受保护日志出口 |

### 2.3 受控 Hook 与能力租约接口

- `PluginHookRegistrar`：仅接受宿主颁发的 `ResolvedMemberRef` 实例（禁止插件自行构造伪造实现），支持 `register(hookId, member, callback)` 与 `registerReplaceConstant(hookId, member, constantResult)`。所有回调运行在 `PluginHookErrorPolicy.PROTECT_HOST` 下，异常由 `PluginFaultCircuitBreaker` 计数并在 10 秒内达到 10 次时触发熔断卸载。
- `PluginCapabilityClient`：
  - `describe(capabilityId): HostCapabilityDescriptor?`
  - `listDeclaredCapabilities(): List<HostCapabilityDescriptor>`
  - `prepare(capabilityId): CapabilityPrepareResult` (`Ready` | `Preparing` | `Failed`)
  - `acquire(capabilityId, accessMode): CapabilityAcquireResult` (`Acquired(HostCapabilityHandle)` | `Failed`)
  - `HostCapabilityHandle` 持有 `CapabilityLeaseToken` 与只读 `resolvedPoint(pointId)` / `resolvedField(fieldId)`，关闭会话时自动释放。

### 2.4 领域专用 SPI

| SPI 工厂 / 接口 | 对应能力 ID | 核心契约与约束 |
| --- | --- | --- |
| `PluginAudioSpeechFactory` / `PluginSpeechModel` | `host.media.audio_ort` | `open(nativeDir, modelFile, expectedSize, expectedSha256, bufferAllocator)` / `openFromBuffer`；`infer(spectrum, caches[, output])`、`profile()` |
| `PluginFrameQcomFactory` / `PluginFrameWindowBackend` | `host.media.frame_qcom` | `probeSurfaceExtent`、`probeGpuCapabilities`、`isQcomAvailable`、`openQcomWindow` |
| `PluginFrameRifeFactory` / `PluginFrameRifeEngine` | `host.media.frame_interpolation` | `open(...)` 返回 `PluginFrameRifeOpenResult`；`process`、`probeInterpolation`、`rgbaToRgb`、`isDuplicate`、`analyzeScene`、`openAhbWindow(PluginAhbWindowRequest, ...)`；所有窗口操作须在创建 EGL Owner 线程串行调用；背压抛 `PluginWindowBackpressureException` |
| `PluginCommentClassifierFactory` / `PluginCommentClassifier` | `host.comment.classifier_runtime` | `open(nativeDir, modelDirs, intraOpThreads = 2)`；`predictBatch(texts, mode)` 与 Zero-PII `predictPageBatch(List<PluginCommentPageItem>, mode)`（`PluginCommentPageItem` 严格禁止 UID、用户名、IP、账号等级、点赞数） |
| `PluginSponsorBlockFactory` / `PluginSponsorBlockClient` | `host.player.sponsorblock_client` | `open(moduleVersion, settings)`；`fetch(bvid, cid, hashPrefix, cancellation)` 返回 `Available(segments, summary)` 或 `Unavailable(reason, retryAfterMs)` |

---

## 3. 宿主开放能力目录 (`HostCapabilityCatalog`, Version = 2)

插件在 `manifest.requires` 中只能引用本目录登记的公共 `capabilityId`（内部 `PointFamily` 不对插件暴露）。

### 3.1 只读观察家族能力（`MAIN` 进程，`L2_ADAPT_AND_HOOK`，`OBSERVE`，支持热授权）

| `capabilityId` | 说明 | 绑定 Hook 点 (`pointIds`) |
| --- | --- | --- |
| `host.comment.observe` | 评论列表只读观察 | `comment.low.bind`, `comment.high.bind`, `comment.filter.apply` |
| `host.feed.recommend.observe` | 首页推荐流只读观察 | `feed.recommend.card` |
| `host.detail.relate.observe` | 播放详情相关推荐只读观察 | `detail.relate.item` |
| `host.home.tabs.observe` | 首页标签只读观察 | `home.tabs.filter` |
| `host.home.top_bar.observe` | 首页顶栏只读观察 | `home.top_bar.layout` |
| `host.home.bottom_bar.observe` | 首页底栏只读观察 | `home.bottom_bar.tab` |
| `host.home.banner.observe` | 首页横幅只读观察 | `home.banner.bind` |
| `host.home.components.observe` | 首页组件只读观察 | `home.components.render` |
| `host.home.dynamic_tabs.observe` | 动态标签页只读观察 | `home.dynamic_tabs.list` |
| `host.home.story_feed.observe` | Story 信息流只读观察 | `home.story_feed.item` |
| `host.mine.components.observe` | 我的页面组件只读观察 | `mine.components.item` |
| `host.mine.account.observe` | 我的页面账户资料只读观察 | `mine.account.info` |
| `host.mine.vip.observe` | 我的页面会员卡片只读观察 | `mine.vip.badge` |
| `host.player.status_bar.observe` | 播放器状态栏只读观察 | `player.status_bar.render` *(注：暂未列入 `HOT_GRANT_CAPABILITIES`)* |
| `host.player.portrait.observe` | 竖屏播放器只读观察 | `player.portrait.layout` |
| `host.player.overlays.observe` | 播放器交互浮层只读观察 | `player.overlays.bind` |
| `host.splash.ads.observe` | 开屏加载只读观察 | `splash.ads.load` |
| `host.comment.purify` | 评论净化扩展接口（含辅助 DEX） | `comment.purify.item` |
| `host.comment.topology` | 评论回复脉络与 Compose/KMP 点（含辅助 DEX） | `comment.topology.tree` |

### 3.2 辅助 DEX、专用管道与媒体原生能力

| `capabilityId` | 所需权限 | 支持模式 | 目标进程 | 原生载荷 / 写入开启状态 | 绑定 Hook 点 |
| --- | --- | --- | --- | --- | --- |
| `host.update.block` | `L2_ADAPT_AND_HOOK` | `OBSERVE` | `MAIN` | 辅助 DEX | `update.check.invoke` |
| `host.player.quality` | `L2_ADAPT_AND_HOOK` | `OBSERVE` | `MAIN` | 辅助 DEX | `player.quality.select` |
| `host.player.pause_ad` | `L2_ADAPT_AND_HOOK` | `OBSERVE` | `MAIN` | 辅助 DEX | `player.pause_ad.show` |
| `host.player.sponsorblock_client` | `L1_CONTENT_FILTER` | `OBSERVE` | `MAIN` | 纯 DEX | — |
| `host.comment.classifier_runtime` | `L3_NATIVE_OR_PRIVILEGED` | `OBSERVE` | `MAIN` | `requiresNativePayload = true` | — |
| `host.danmaku.batch` | `L1_CONTENT_FILTER` | `OBSERVE`, `WRITE` | `MAIN` | `writeEnabledInCurrentWave = true`，支持热授权 | `danmaku.batch.filter` |
| `host.wire.grpc` | `L2_ADAPT_AND_HOOK` | `OBSERVE`, `WRITE` | `MAIN` | `writeEnabledInCurrentWave = true`，支持热授权 | `wire.grpc.packet` |
| `host.media.audio_ort` | `L3_NATIVE_OR_PRIVILEGED` | `OBSERVE`, `WRITE` | `MAIN`, `IJK_SERVICE` | `requiresNativePayload = true` | `direct.audio_track.write` |
| `host.media.frame_qcom` | `L3_NATIVE_OR_PRIVILEGED` | `OBSERVE`, `WRITE` | `MAIN`, `IJK_SERVICE` | `requiresNativePayload = true` | `direct.media_codec.render`, `direct.surface_view.frame` |
| `host.media.frame_interpolation` | `L3_NATIVE_OR_PRIVILEGED` | `OBSERVE`, `WRITE` | `MAIN`, `IJK_SERVICE` | `requiresNativePayload = true` | `direct.media_codec.render`, `direct.surface_view.frame` |

---

## 4. 物理 Hook 点与不可导出敏感点 (`HostHookPointCatalog`)

除上表已列出的 24 个 `PUBLIC` 家族观察点与 5 个直接/Wire 定位点（`danmaku.batch.filter`、`wire.grpc.packet`、`direct.audio_track.write`、`direct.media_codec.render`、`direct.surface_view.frame`）外，以下 6 个敏感点标记为 `HookPointExportStatus.NOT_EXPORTABLE`，调用 `requireExportable` 一律抛出 `SecurityException`：

- `mine.entry.anchor`（仅作 `MINE_COMPONENTS` 定位依赖闭包，不对外暴露）
- `core.terms.admission`（用户条款与 Admission 门禁）
- `core.plugin.bootstrap`（插件装配与签名验真边界）
- `core.plugin.revocation`（安全撤销与版本下限边界）
- `core.credentials.vault`（凭据与 Agent 密钥通道）
- `core.diagnostics.receipt`（宿主诊断与 HostReceipt 通道）

---

## 5. 权限、冲突仲裁与吊销生命周期

### 5.1 权限层级与升级重授权

- `PluginPermission` 为全序包含关系：`L3_NATIVE_OR_PRIVILEGED(3) ⊇ L2_ADAPT_AND_HOOK(2) ⊇ L1_CONTENT_FILTER(1) ⊇ L0_DATA_ONLY(0)`。
- 授权生命周期（`PluginGrantScope`）：`ONCE`、`SESSION`、`PERSISTENT`。
- 升级校验（`PluginPermissionUpgradeDiff`）：若新版本保持同一签名者（或携带合法 `META-INF/BILP_ROTATION.json` 且 `versionCode >= minSafeVersionCode`）、`tier` 未变且未新增权限，可保持无缝升级；若更换签名者、改变 `tier` 或请求额外权限，必须要求用户重新授权（`requiresReauthorization = true`）。

### 5.2 按需权限请求与核心功能冲突仲裁 (`PluginConflictArbitrator`)

- 通过 `OnDemandPermissionRequest` 申请按需能力并声明 `takeOverCoreFeatureIds` 时：
  - 若目标核心功能在 `CoreFeatureConflictCatalog` 中为 **`FORBIDDEN`**（`core.terms_admission`、`core.publication_authority`、`core.plugin_signature_digest`、`core.plugin_revocation`、`core.plugin_management`、`core.diagnostics_and_ledger`、`core.credentials_and_agent_bridge`、`core.privacy_security_defaults`），立即返回 `PermissionRequestOutcome.FORBIDDEN` / `ConflictResolutionMode.DENIED_CORE_IMMUTABLE`。
  - 若为 **`COLD_ONLY`**（或能力不在 `HOT_GRANT_CAPABILITIES` 集合），返回 `GRANTED_RESTART_REQUIRED` / `RESTART_REQUIRED`。
  - 若为 **`HOT_GATE`**（`free_copy.comment`、`free_copy.description`、`danmaku.vip_gradient_purify`、`comment.ai_rule`）且能力允许热授，颁发 `FeatureSuppressionLease` 并返回 `GRANTED_HOT` / `PLUGIN_TAKES_OVER_HOT`。

### 5.3 标准化隔离与吊销

- **8 种标准隔离原因 (`PluginQuarantineReason`)**：`INVALID_PACKAGE`、`SIGNATURE_MISMATCH`、`PERMISSION_DENIED`、`HOST_VERSION_INCOMPATIBLE`、`API_LEVEL_INCOMPATIBLE`、`ELF_ALIGNMENT_INVALID`、`BOOT_CRASH_LOOP`、`CALLBACK_FAULT_STORM`。
- **严格 deny-only 热撤销**：`PluginRevocationAction` 仅支持 `REVOKE_PLUGIN`、`QUARANTINE_SECURITY`、`REVOKE_PUBLISHER`，严禁任何反向自动解封语义。

---

## 6. 声明式配置存储、诊断与安全隐私红线

1. **设置隔离与备份**：
   - 所有插件配置存储在 `plugin_settings_v2` 的 `plg.<pluginId>.<localKey>` 空间（`PluginSettingsStore`），仅支持 `Boolean`、`Int`、`String`；
   - `.bilpbak` 备份（`PluginBackupManager`）仅导出 `EXPORTABLE` 设置与原始 `.bilp` 包，**绝不**包含 `PluginGrantStore` 或 `PluginRevocationStore`，且恢复后一律保持禁用状态。
2. **脱敏诊断 (`PluginRuntimeDiagnostics`)**：
   - 仅上报 `{id, tier, status (ACTIVE|QUARANTINED|UNLOADED|DISABLED), quarantine_reason, faults, hooks}`（上限 `64` 插件、`16 KiB`、`10,000` 故障、`256` Hook）；
   - **严禁**记录正文、URI、UID、令牌、设置明文或异常堆栈原文。
3. **运行期安全禁令 (`PluginSecurityGateway`)**：
   - 禁止读取/篡改受保护宿主键（`ai_insight_api_key`、`ai_api_key`、`access_key`、`vip_custom_access_key`、`auth_token`、`cookie`、`session_nonce`）；
   - 禁止篡改安全存储、伪造不透明引用、越权修改其他插件设置或攻击授权锚点；
   - 正常文件 IO、合规网络请求、线程调度、反射与自有原生库调用均在沙箱内放行（`ALLOW`），不会被误判为恶意行为。
