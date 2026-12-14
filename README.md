<div align="center">

[![主项目](https://img.shields.io/badge/%E4%B8%BB%E9%A1%B9%E7%9B%AE-Bilibili%20Innocent%20Lab-00AEEC?style=flat-square&logo=github&labelColor=2d3a55)](https://github.com/jichuo1/Bilibili_Innocent_Lab)
[![官方插件仓库](https://img.shields.io/badge/%E5%AE%98%E6%96%B9%E6%8F%92%E4%BB%B6-Bilibili%20Innocent%20Lab%20Plugins-FB7299?style=flat-square&logo=github&labelColor=2d3a55)](https://github.com/jichuo1/Bilibili_Innocent_Lab_Plugins)
[![Plugin API](https://img.shields.io/badge/plugin--api-Level%201%20%7C%202-00AEEC?style=flat-square&labelColor=2d3a55)](docs/api-and-capabilities.md)
[![容器格式](https://img.shields.io/badge/.bilp-v1%20%7C%20v2-2d3a55?style=flat-square&labelColor=2d3a55)](docs/bilp-format.md)
[![插件组格式](https://img.shields.io/badge/.bilgroup-v1-2d3a55?style=flat-square&labelColor=2d3a55)](docs/plugin-group-format.md)
[![Agent Skill](https://img.shields.io/badge/AI%20Skill-bilab--plugin--dev-FB7299?style=flat-square&labelColor=2d3a55)](#ai-辅助开发agent-skill)
[![License](https://img.shields.io/badge/License-GPL--3.0-00AEEC?style=flat-square&labelColor=2d3a55)](LICENSE)

### 面向 Bilibili Innocent Lab 的第三方插件开发标准与格式规范

`.bilp` 容器格式 · `plugin-api` SPI 契约 · 宿主能力与 Hook 点目录 · `.bilgroup` 插件组规范 · `catalog.json` 分发标准

[主仓库](https://github.com/jichuo1/Bilibili_Innocent_Lab) · [官方插件仓库](https://github.com/jichuo1/Bilibili_Innocent_Lab_Plugins) · [提交问题](https://github.com/jichuo1/Bilibili_Innocent_Lab/issues) · [交流群组](https://t.me/Bilibili_Innocent_Lab)

</div>

---

## 仓库定位

本仓库为 **[Bilibili Innocent Lab](https://github.com/jichuo1/Bilibili_Innocent_Lab)** 插件生态的权威开发标准与格式参考仓库，所有规范均直接对应主仓库 `:plugin-api` 与宿主插件子系统真实实现，适用于：

- 构建面向官方客户端 `tv.danmaku.bili` 的第三方 **纯规则包**（`DECLARATIVE_BUNDLE`）、**纯 DEX 插件** 与 **原生库插件**（`SIGNED_CODE`）；
- 打包与自签名 `.bilp` v2 扩展容器、声明声明式设置面板 (`settings_schema.json`) 与按需加载载荷索引 (`payload-index.json`)；
- 制作与分发可独立审计成员信任来源的 `.bilgroup` 插件组归档，或搭建兼容 `catalog.json` v1 协议的第三方镜像/插件仓库。

> [!IMPORTANT]
> 第三方开发者可使用 `META-INF/BILP_SIGNER.json` + `META-INF/BILP_SIG.json` 进行自签名分发，但主模块强制阻止外部签名声明保留命名空间 `com.bilab.*` 或 `com.bilibili_innocent_lab.*`（含精确包名 `com.bilab` / `com.bilibili_innocent_lab`）。

---

## AI 辅助开发（Agent Skill）

本仓库内置可直接导入 AI 编程助手的标准 Agent Skill：**[`skills/bilab-plugin-dev/SKILL.md`](skills/bilab-plugin-dev/SKILL.md)**（并附带零依赖离线合规校验脚本 [`check_bilp.py`](skills/bilab-plugin-dev/scripts/check_bilp.py)）。

通过加载该 Skill，你可以直接用自然语言描述想要实现的功能，**快速让 AI 按本仓库规范开发、打包、自签名并校验一个完全合规的第三方插件或 `.bilgroup` 插件组**——Skill 仅负责兜底容器格式、SPI 契约、权限边界、键空间隔离、ELF 页对齐与自签名合规性，**具体功能与业务实现完全由你自定义**。

### 使用方式

1. **导入 Skill（任选一种）**：
   - 使用 `skills` CLI 一键安装到 Antigravity / Claude Code / Codex / Cursor 等支持 Agent Skills 的工具：
     ```bash
     npx skills add jichuo1/Bilibili_Innocent_Lab_Plugin_Standard
     ```
   - 或克隆本仓库后，将 [`skills/bilab-plugin-dev/`](skills/bilab-plugin-dev/) 目录复制到对应 AI 工具的 `skills/` 目录（建议同时保留本仓库中的 `docs/`、`schemas/` 与 `examples/` 供 AI 查阅）。
2. **向 AI 描述你的自定义插件需求**（示例）：
   > 「使用 `bilab-plugin-dev` skill，帮我开发一个纯 DEX 的第三方插件，实现 `<你的自定义功能>`，附带 `settings_schema.json` 开关配置，完成 `.bilp` v2 打包、Ed25519 自签名并用 `check_bilp.py` 完成合规自检。」
3. **离线自检产物**：
   ```bash
   python3 skills/bilab-plugin-dev/scripts/check_bilp.py path/to/your-plugin.bilp
   # 校验插件组：
   python3 skills/bilab-plugin-dev/scripts/check_bilp.py path/to/your-group.bilgroup
   ```

---

## 快速导航

| 分类 | 文档 / 目录 | 说明 |
| --- | --- | --- |
| **AI 开发 Skill** | [skills/bilab-plugin-dev/SKILL.md](skills/bilab-plugin-dev/SKILL.md) | 标准 Agent Skill + 零依赖校验器 `check_bilp.py`，引导 AI 快速开发合规的自定义插件 / 插件组 |
| **架构设计** | [docs/architecture.md](docs/architecture.md) | 双进程模型、ContentProvider 交付、ClassLoader 防火墙、BootLedger 崩环隔离、熔断与冲突仲裁 |
| **容器格式** | [docs/bilp-format.md](docs/bilp-format.md) | `.bilp` v1/v2 ZIP 布局、体积预算、`manifest.json`、`payload-index.json`、`settings_schema.json`、验签与 16 KiB ELF 对齐 |
| **插件组规范** | [docs/plugin-group-format.md](docs/plugin-group-format.md) | `.bilgroup` 容器格式、`bilgroup-manifest.json`、成员信任审计、默认关停开关与合并分组语义 |
| **API 与能力目录** | [docs/api-and-capabilities.md](docs/api-and-capabilities.md) | `PluginApiVersion`、SPI 接口、`HostCapabilityCatalog`、`HostHookPointCatalog`、权限与隐私红线 |
| **开发指南** | [docs/developer-guide.md](docs/developer-guide.md) | Gradle (`compileOnly :plugin-api`)、d8 拆包、自签名流程、`validateBilpPackage` 验证、调试与版本演进 |
| **分发目录规范** | [docs/catalog-format.md](docs/catalog-format.md) | `catalog.json` v1 Schema、HTTPS 重定向白名单与发布同步机制 |
| **JSON Schema** | [schemas/](schemas/) | Draft 2020-12 校验模式：`manifest`、`settings_schema`、`payload-index`、`plugin-group`、`catalog` |
| **最小示例** | [examples/](examples/) | 与各 JSON Schema 严格匹配的最小示例文件 |

---

## 兼容性矩阵

主模块 `:plugin-api` 通过 `PluginApiVersion` 与主工程 Gradle 属性共同定义兼容边界：

| 维度 | 规范值 / 要求 | 说明 |
| --- | --- | --- |
| **最低 API Level** | `PluginApiVersion.MIN_SUPPORTED_API_LEVEL = 1` | API Level 1 覆盖基础 `BilPlugin`、内容过滤、`audio-ort` / `frame-rife` 等媒体 SPI |
| **当前 API Level** | `PluginApiVersion.CURRENT_API_LEVEL = 2` | API Level 2 扩展 `PluginCapabilityClient`、评论页上下文分类 (`PluginCommentPageItem`)、SponsorBlock SPI (`PluginSponsorBlockFactory`) 与 `promoProbs` |
| **目标宿主包名** | `tv.danmaku.bili` | 主进程 `MAIN`（`tv.danmaku.bili`）与媒体进程 `IJK_SERVICE`（`tv.danmaku.bili:ijkservice`） |
| **Android SDK / JVM** | `minSdk = 27`（Android 8.1+）/ `compileSdk = 37` / `JVM 25` | d8 降糖最低目标 `--min-api 27`；`:plugin-api` 保持字节码与 R8 `-keep` 契约 |
| **支持原生 ABI** | `arm64-v8a`、`armeabi-v7a` | 纯 DEX 插件可置空 `supportedAbis: []`；含 `.so` 时 `arm64-v8a` 强制 16 KiB ELF64 对齐，`armeabi-v7a` 强制 4 KiB ELF32 对齐 |
| **信任等级** | `DECLARATIVE_BUNDLE` / `SIGNED_CODE` | 对应运行期来源 `UNSIGNED_DECLARATIVE`、`EXTERNAL_SIGNED`、`OFFICIAL_SIGNED`、`OFFICIAL_BUILTIN` |

---

## 生态仓库关联

| 仓库 | 地址 | 职责 |
| --- | --- | --- |
| **主模块仓库** | [jichuo1/Bilibili_Innocent_Lab](https://github.com/jichuo1/Bilibili_Innocent_Lab) | Xposed/LSPosed 主模块、`plugin-api` 源码、容器校验器与沙箱运行时 |
| **官方插件仓库** | [jichuo1/Bilibili_Innocent_Lab_Plugins](https://github.com/jichuo1/Bilibili_Innocent_Lab_Plugins) | 官方签名插件（`audio-ort`、`frame-rife`、`comment-classifier`、`sponsorblock`）发布与 `catalog.json` |
| **第三方开发标准（本仓库）** | [jichuo1/Bilibili_Innocent_Lab_Plugin_Standard](https://github.com/jichuo1/Bilibili_Innocent_Lab_Plugin_Standard) | 容器格式、SPI 契约、JSON Schema 与开发验收规范 |

---

## 许可协议

本仓库文档与 Schema 采用与主项目一致的 [GNU General Public License v3.0 (GPL-3.0)](LICENSE) 协议发布。
