# 插件组格式规范（`.bilgroup`）

**插件组（Plugin Group）** 用于将多个已安装的 `.bilp` 插件及其组内顺序打包成单一可移植归档文件，便于备份、团队分享或按场景一键部署。本文档严格对应主模块 `PluginGroupArchive`、`PluginGroupStore`、`PluginGroupTransfers` 与 `PluginGroupInstallDialog` 实现。

---

## 1. 设计原则与边界

1. **只携带顺序与原始制品**：`.bilgroup` 归档仅保存组名（`groupName`）、成员顺序以及各成员未经修改的原始 `.bilp` 文件，**绝不**包含权限授予记录 (`plugin_grants.json`)、插件配置 (`plugin_settings_v2`)、启用状态或吊销记录。
2. **独立验签与逐项审查**：导入 `.bilgroup` 时，主模块不会整体盲信整包，而是将每个成员 `.bilp` 解压至私有临时目录，逐一执行完整的 `BilpPackageVerifier` 验包与策略审查。
3. **存储与索引解耦**：本地分组归属持久化在模块私有文件 `groups/plugin_groups.json` 中，独立于宿主加载索引 `plugin_index.json`。
4. **单插件单归属约束**：同一 `pluginId` 在本地**最多只属于一个插件组**；导入或移动成员时，已存在于旧分组中的同 ID 插件会自动迁移到目标分组。

---

## 2. 文件格式、MIME 与容量预算

| 属性 | 规范值 | 来源常量 |
| --- | --- | --- |
| **文件扩展名** | `.bilgroup` | `PluginGroupArchive.FILE_EXTENSION = "bilgroup"` |
| **SAF 导出 MIME** | `application/octet-stream` | `PluginGroupManagementActivity.createPluginGroupLauncher` |
| **容器格式** | 标准单卷经典 ZIP（非分卷、无 ZIP64 多盘） | `PluginGroupArchive.requireSafeArchive` |
| **导出压缩方式** | `Deflater.NO_COMPRESSION`（因内部 `.bilp` 本身已是 ZIP，免二次压缩） | `PluginGroupArchive.export` |
| **条目数量范围** | `2 .. 129` 个条目（1 个清单 + `1..128` 个成员 `.bilp`） | `PluginGroupStore.MAX_MEMBERS = 128` |
| **`bilgroup-manifest.json` 上限** | `64 KiB` (`65,536` B) | `PluginGroupArchive.MAX_MANIFEST_BYTES` |
| **ZIP 中央目录上限** | `1 MiB` (`1,048,576` B) | `PluginGroupArchive.MAX_CENTRAL_DIRECTORY_BYTES` |
| **单个成员 `.bilp` 上限** | `160 MiB` (`167,772,160` B) | `BilpPackageBudgets.MAX_V2_PACKAGE_BYTES` |
| **成员 `.bilp` 合计上限** | `512 MiB` (`536,870,912` B) | `PluginGroupArchive.MAX_TOTAL_PACKAGE_BYTES` |
| **`.bilgroup` 归档整包上限** | `514 MiB` (`512 MiB + 2 MiB`) | `PluginGroupArchive.MAX_ARCHIVE_BYTES` |
| **本地最大分组总数** | `128` 组 | `PluginGroupStore.MAX_GROUPS = 128` |
| **分组名称长度** | 去首尾空白后 `1 .. 80` 字符，严禁任何 ISO 控制字符 | `PluginGroupStore.MAX_NAME_LENGTH = 80` |

### 2.1 ZIP 内部目录结构

```text
example-group.bilgroup (ZIP, single-volume)
├── bilgroup-manifest.json                # [必需] 组元数据与成员哈希清单
└── packages/
    ├── com.example.plugin.a.bilp         # [必需] 原始 .bilp 包，文件名必须为 <pluginId>.bilp
    └── com.example.plugin.b.bilp
```

严格条目一致性校验：
- 归档中不允许出现目录条目（`!entry.isDirectory`）、重复条目名或非法相对路径（`ArchiveVerifier.isSafeRelativePath`）；
- 归档内全部条目键集合**必须精确等于** `{"bilgroup-manifest.json"} ∪ {"packages/<pluginId>.bilp" | pluginId ∈ manifest.plugins}`；
- 每个成员 ZIP 条目的解压压缩比须符合 `ArchiveVerifier` 有界压缩比限制，且实际流字节数与清单声明的 `sizeBytes`、`packageSha256` 完全匹配。

---

## 3. `bilgroup-manifest.json` 传输清单规范

完整 JSON Schema 见 [`schemas/plugin-group.schema.json`](../schemas/plugin-group.schema.json)。

`PluginGroupArchive.decodeManifest` 使用严格 JSON 解析器 `strictGroupJson`：
- 根对象**仅允许**包含精确 3 个键（多键、少键、未知键或末尾残留 JSON 字符均立即失败）：`schemaVersion`、`groupName`、`plugins`。
- `plugins` 数组中的每个元素**仅允许**包含精确 4 个键：`pluginId`、`versionCode`、`sizeBytes`、`packageSha256`。

| 字段路径 | 类型 | 校验规则 |
| --- | --- | --- |
| `schemaVersion` | `int` | 必须等于 `1` |
| `groupName` | `string` | `trim()` 后长度 `1..80`，不可包含 ISO 控制字符 |
| `plugins` | `object[]` | 非空数组（`1..128` 项），所有 `pluginId` 唯一且合法（`[a-z0-9][a-z0-9._-]{2,63}`，不含 `..`） |
| `plugins[].pluginId` | `string` | 成员插件 ID，同时决定包内路径为 `packages/<pluginId>.bilp` |
| `plugins[].versionCode` | `int` | 正整数（`>= 1`），须与解压后 `.bilp` 内 `manifest.json` 的 `versionCode` 一致 |
| `plugins[].sizeBytes` | `long` | `1 .. 167,772,160`（160 MiB），须与 ZIP 条目及实际字节长度一致 |
| `plugins[].packageSha256` | `string` | 64 位小写十六进制 `SHA-256`，须与 `packages/<pluginId>.bilp` 完整文件哈希一致 |

### 3.1 带注释示例 (`bilgroup-manifest.json`)

```json
{
  "schemaVersion": 1,
  "groupName": "常用净化插件组",
  "plugins": [
    {
      "pluginId": "org.example.demo.danmaku",
      "versionCode": 1,
      "sizeBytes": 18432,
      "packageSha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    }
  ]
}
```

---

## 4. 本地持久化格式（`plugin_groups.json`）

在模块私有存储 `noBackupFilesDir/bilab_plugins/groups/plugin_groups.json`（POSIX 只读/私有保护 + `.groups.lock` 文件锁）中，本地分组状态以如下结构持久化（仅模块内部维护，不属于 `.bilgroup` 归档格式）：

```json
{
  "schemaVersion": 1,
  "groups": [
    {
      "id": "550e8400-e29b-41d4-a716-446655440000",
      "name": "常用净化插件组",
      "pluginIds": [
        "org.example.demo.danmaku"
      ]
    }
  ]
}
```

> 导出的 `.bilgroup` 中不包含本地 UUID `id`，导入时由 `PluginGroupStore.importGroup` 重新生成本地 UUID。

---

## 5. 导入信任审计与冲突/隔离处理规则

`PluginGroupTransfers` 与 `PluginGroupInstallDialog` 执行两阶段 **Inspect → Review → CommitOnce** 导入流程：

1. **阶段 1：只读检查 (`PluginGroupArchive.inspect`)**
   - 校验 `.bilgroup` ZIP 尾目录结构与单卷边界，逐项核对 `sizeBytes` 与 `packageSha256` 并写入临时目录；
   - 对每个成员调用 `PluginInstallPreviewCoordinator.inspectPackageFile(..., allowExternalSelfSigned = true)` 生成只读 `PluginInstallPreview`；
   - 此时**不修改** `plugin_index.json`、`plugin_generations.json`、`plugin_grants.json` 或 `plugin_groups.json`。

2. **阶段 2：用户逐项审查 (`PluginGroupInstallDialog`)**
   - 对每个成员卡片清晰展示：
     - **信任来源标签 (`trustOrigin`)**：官方签名 (`OFFICIAL_SIGNED` / `OFFICIAL_BUILTIN`)、第三方自签名 (`EXTERNAL_SIGNED`)、纯规则包 (`UNSIGNED_DECLARATIVE`)；
     - **权限清单 (`declaredPermissions`)** 及相对已安装版本的权限/签名变更（`requiresIdentityMigration`）；
     - **核心功能冲突列表 (`conflictFeatureIds`)**；
     - 若存在阻断策略（如签名被吊销、低于反回放版本下限 `BELOW_MIN_SAFE_VERSION`、同版本不同包哈希冲突 `SAME_VERSION_DIFFERENT_PACKAGE`、降级 `DOWNGRADE_REJECTED`、类型不匹配 `TIER_MISMATCH` 等），明确显示阻断原因 (`blockedReason`) 且不提供启用开关。
   - **安全默认值**：所有可安装成员的启用开关**默认全部关闭 (`isChecked = false`)**，用户可单独切换或使用「全部启用 / 全部仅安装不启用」按钮，也可在确认前修改分组名称。

3. **阶段 3：单次提交 (`PluginGroupImportPreview.commitOnce`)**
   - 预览对象受单次状态机保护（`READY → COMMITTING → CLOSED`），防止重放提交或弹窗取消后残留临时文件；
   - 选择开启开关的成员映射为 `PluginInstallUserDecision.INSTALL_AND_AUTHORIZE`，关闭开关的成员映射为 `PluginInstallUserDecision.INSTALL_DISABLED`；
   - `PluginRepository` 在写入前会再次完整校验原始 `.bilp` 文件，确保所提交制品与审查时完全一致；
   - **局部失败隔离**：单个成员安装失败或被策略阻断（`PluginGroupImportOutcome.failure != null`）不会中断其余合法成员；只要有至少 1 个成员成功落库（即使处于禁用状态），就会按新成员顺序保存或更新该插件组；
   - **跨进程生效**：若有成员写入成功，模块提交新的 `KEY_PLUGIN_INDEX_DIGEST` 到远端配置通道，并提示用户冷重启官方哔哩哔哩（`tv.danmaku.bili`）使变更生效。
