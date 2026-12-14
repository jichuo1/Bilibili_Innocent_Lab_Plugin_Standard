# 插件分发目录格式规范（`catalog.json` v1）

本文档定义 `catalog.json` 的结构规范、URL 安全校验规则与自动发布同步工作流，对应主模块 `OfficialPluginCatalog.kt` 及官方插件仓库 `scripts/merge_catalog.py`。

---

## 1. 顶层结构与体积限制

完整 JSON Schema 见 [`schemas/catalog.schema.json`](../schemas/catalog.schema.json)。

- **最大体积限制**：整个 `catalog.json` UTF-8 序列化后**不得超过 `512 KiB`**（`524,288` 字节，见 `OfficialPluginCatalogConfig.MAX_CATALOG_BYTES` 与 `merge_catalog.py`）。
- **唯一性**：`plugins` 数组中不得出现重复的 `pluginId`。

| 顶层字段 | 类型 | 必需 | 说明 |
| --- | --- | :---: | --- |
| `schemaVersion` | `int` | 是 | 当前固定为 `1` |
| `generatedAt` | `string \| null` | 建议 | ISO-8601 UTC 时间戳，例如 `"2026-12-08T16:42:33Z"` |
| `repository` | `string` | 是 | GitHub 仓库路径 `<owner>/<repo>`（例如 `"jichuo1/Bilibili_Innocent_Lab_Plugins"`），须与期望仓库名完全一致 |
| `plugins` | `object[]` | 是 | 插件条目数组 |

---

## 2. 插件条目字段规范 (`plugins[]`)

| 字段 | 类型 | 必需 | 说明与校验规则 |
| --- | --- | :---: | --- |
| `pluginId` | `string` | 是 | 匹配 `^[a-z0-9][a-z0-9._-]{2,63}$` 且不含 `..` |
| `displayName` | `string` | 是 | 默认展示名称（非空） |
| `displayNameZh` | `string \| null` | 否 | 简体中文展示名称（`locale.language == "zh"` 时优先展示） |
| `displayNameZhHant` | `string \| null` | 否 | 繁体中文展示名称（`Hant`/`TW`/`HK`/`MO` 时优先展示） |
| `summary` | `string` | 建议 | 默认英文/通用简介 |
| `summaryZh` | `string \| null` | 否 | 简体中文简介 |
| `summaryZhHant` | `string \| null` | 否 | 繁体中文简介 |
| `versionCode` | `int` | 是 | 正整数（`>= 1`） |
| `versionName` | `string` | 是 | 非空展示版本号（如 `"1.0.0"`） |
| `minHostVersionCode` | `long` | 否 | 最低支持宿主版本码（`>= 1`，默认 `1`） |
| `maxHostVersionCode` | `long \| null` | 否 | 最高支持宿主版本码（若设置须 `>= minHostVersionCode`） |
| `minApiLevel` | `int` | 否 | 最低 `plugin-api` 等级（`>= 1`，默认 `1`） |
| `maxApiLevel` | `int \| null` | 否 | 最高 `plugin-api` 等级（若设置须 `>= minApiLevel`；`OfficialPluginCatalogEntry` 默认 `1`） |
| `supportedAbis` | `string[]` | 建议 | 仅允许 `"arm64-v8a"`、`"armeabi-v7a"`；纯 DEX 跨架构插件置为空数组 `[]` |
| `fileName` | `string` | 是 | 资产文件名，匹配 `^[a-zA-Z0-9._-]+\.bilp$` 且不含 `..` |
| `sizeBytes` | `long` | 是 | 精确字节大小（`1 .. 167,772,160`，即 `160 MiB`） |
| `sha256` | `string` | 是 | 64 位十六进制 `SHA-256` 校验值（建议小写） |
| `releaseTag` | `string` | 是 | GitHub Release Tag（非空，不可包含 `/`、`\` 或 `..`） |
| `downloadUrls` | `string[]` | 是 | 至少包含 1 个合法 GitHub Release 下载 URL |

---

## 3. URL 安全、镜像回落与校验规则

主模块 `OfficialPluginCatalogConfig` 与 `PluginPackageDownloader` 对目录与下载链路实施严格安全约束：

1. **下载地址白名单 (`isAllowedOfficialDownloadUrl`)**：
   - 协议必须为 `https`，主机必须为 `github.com`（默认端口 443），严禁 `userinfo`、查询参数 (`?`)、片段 (`#`)、反斜杠 `\` 或 `..`；
   - 路径必须精确匹配 `/<repository>/releases/download/<releaseTag>/<fileName>`（且以 `.bilp` 结尾）。
2. **目录读取端与镜像加速 (`CATALOG_ENDPOINTS`)**：
   - 主通道依次尝试 `raw.githubusercontent.com/<repo>/main/catalog.json` 与 `cdn.jsdelivr.net/gh/<repo>@main/catalog.json`，并自动扩展 `GitHubTransport` 内建镜像；
   - HTTP 重定向仅允许跳转至以下白名单 HTTPS 主机：
     `github.com`、`objects.githubusercontent.com`、`release-assets.githubusercontent.com`、`github-releases.githubusercontent.com`、`raw.githubusercontent.com`、`cdn.jsdelivr.net` 及 `GitHubTransport.mirrorHosts`。
3. **断点续传与落盘验证**：
   - 支持基于 HTTP `206 Partial Content` 与 `Content-Range` 校验的断点续传；
   - 下载完成后强制核对精确 `sizeBytes` 与常量时间 `SHA-256`，不一致立即删除残留文件并报错。

---

## 4. CI 自动化合并与 README 同步

官方插件仓库通过两条自动化脚本保持目录、Release 与文档严格一致：

1. **合并与校验 (`scripts/merge_catalog.py`)**：
   ```bash
   python3 scripts/merge_catalog.py --merge catalog-entries.json --catalog catalog.json --repository jichuo1/Bilibili_Innocent_Lab_Plugins
   python3 scripts/merge_catalog.py --validate catalog.json --repository jichuo1/Bilibili_Innocent_Lab_Plugins
   ```
2. **README 确定性同步 (`scripts/sync_readme.py`)**：
   ```bash
   python3 scripts/sync_readme.py \
     --catalog catalog.json \
     --readme README.md \
     --repository jichuo1/Bilibili_Innocent_Lab_Plugins \
     --standards-repo jichuo1/Bilibili_Innocent_Lab_Plugin_Standard
   ```
   PR 与 `push` CI 使用 `--check` 模式验证 `README.md` 与 `catalog.json` 零漂移。
