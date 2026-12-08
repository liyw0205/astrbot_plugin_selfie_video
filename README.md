# Selfie Video 视频生成

<img src="logo.png" width="72" height="72" alt="Selfie Video">

AstrBot 视频生成插件，当前优先支持 Agnes 2.0、2.5 与 2.5 Flash；保留 OpenAI 兼容异步视频协议。

[更新日志](CHANGELOG.md)

## 安装与配置

将仓库目录安装为 `astrbot_plugin_selfie_video`。在支持插件页面扩展 API 的 AstrBot 中，可直接从插件管理进入 Dashboard，沿用 AstrBot 管理员认证，无需填写独立 Web Token，也不依赖独立 Web 服务开关。内嵌页面与独立面板使用相同的管理逻辑。

首次启动会在 AstrBot 数据目录的 `plugin_data/astrbot_plugin_selfie_video/selfie_video_config.json` 创建配置文件。在“模型渠道”中添加渠道，填写 Base URL、模型和 API Key，选择 `Agnes` 协议并保存。模型支持单独启用、停用和协议覆盖。也可参考 `config.example.json` 编辑配置文件。

独立面板默认监听 `127.0.0.1:14515`，仅回环可访问；首次启动生成随机 Token 并保存在配置文件中，不写入日志。不支持页面扩展 API 的 AstrBot 可使用独立面板。

配置示例不包含可用凭据。不要把真实 API Key 写进仓库、日志或截图。

渠道的 `provider_type` 必须明确设置为 `agnes` 或 `openai_video`；不会只根据模型名猜协议。每个渠道支持 `api_key` 或多 Key 字段 `api_keys`、`models` / `enabled_models`、代理 `proxy` 和按模型覆盖 `model_provider_types`。

## 模型管理

渠道编辑中的“拉取模型”只读取上游 `/models` 目录，不创建视频任务。模型缓存支持搜索和分页，保留上游返回的全部模型及顺序，不按名称猜测或过滤视频模型。缓存通过 `models_cache`、`models_cache_updated_at` 随渠道保存；拉取结果先进入编辑草稿，保存渠道后才持久化。拉取失败保留旧缓存；缓存模型不会自动启用。模型可手动添加、停用、排序和覆盖协议。没有启用模型的渠道自动保持关闭。

“模型渠道”页可选择渠道和模型加入优先级，支持置顶、上下移和移除，点击保存后生效。`enabled_video_model_priority` 非空时，机器人生成和任务重试只使用优先级中的启用模型；为空时使用全部启用模型。`video_model_call_mode` 支持 `sequence`（按顺序）、`random`（随机选一个）、`fixed`（仅首个）。顺序模式仍只在明确的创建阶段认证、额度或限流失败后尝试后备模型，受理后的失败和网络超时不会重复提交。面板显式指定模型的生成不受自动候选范围限制。

渠道重命名会同步更新已保存的优先级，移除模型会清理失效条目。停用渠道保留其优先级位置；所有候选均停用时不会绕过优先级使用其他模型。复制渠道由后端保留密钥，前端不会收到明文密钥。

## 指令

| 指令 | 用途 |
| --- | --- |
| `/视频 提示词 [--duration 5] [--size 16:9] [--image 图片URL]` | 创建文生视频或 URL 首帧图生视频任务 |
| `/视频任务` | 查看当前账号进行中的任务 |
| `/视频取消 任务号` | 取消当前账号的排队或运行中任务 |
| `/视频重试 任务号` | 使用当前配置重新提交已有任务 |
| `/视频记录` | 查看当前账号最近的视频生成记录 |
| `/视频帮助` | 查看指令用法 |

取消只停止本地轮询与下载；上游已受理的任务可能仍会继续运行并计费。

## 协议

- `agnes`：官方 `/v1/videos` 创建，支持 Agnes v2.0 与 v2.5 请求体，经 `agnesapi?video_id=...` 轮询，并保留 `/v1/videos/{id}` 兼容回退。Agnes 参考帧需为可公开访问的 HTTP(S) 图片 URL。
- `openai_video`：`/v1/videos/generations` 异步创建与任务轮询，兼容常见任务 ID、状态字段、任务状态和视频 URL 响应形状。

网络超时不会自动重复提交创建请求。仅明确的创建阶段认证或限流响应可以尝试后备 Key/渠道。

## Agnes 生成

| 模型系列 | 生成模式 | 参数与限制 |
| --- | --- | --- |
| `agnes-video-v2.0` | 文生视频、首尾关键帧 | 支持帧率、推理步数及旧版关键帧请求 |
| `agnes-video-2.5` | 文生视频、首尾关键帧、参考媒体 | 4 至 12 秒；图片、音频、视频参考；720P、1080P、1K、2K |
| `agnes-video-2.5-flash` | 文生视频、首尾关键帧、参考媒体 | 4 至 12 秒，720P；最多 5 张图片、3 段音频，不支持视频参考 |

`agnes-video-v2.5` 等历史别名沿用同系列处理。参考媒体使用可公开访问的 HTTP(S) URL。前端根据模型能力显示可用模式与参数，后端在提交上游前再次校验。渠道的 `model_extra` 可配置默认参数，单次任务显式填写的参数优先。

页面复用 Selfie Image 的选择器与移动导航，并提供同系列的渠道编辑、生成设置、任务分页及备份操作；插件运行时不依赖安装 Selfie Image。内嵌视频通过管理员认证的分块接口播放，下载与备份上传走 AstrBot 页面桥接。

管理页直接使用 Selfie Image 的通用 CSS 与 Bento 主题副本，统一侧栏、按钮、双列表单、渠道开关、模型列表和弹窗；视频专用规则单独放在 `styles.css`，不再维护另一套基础配色与布局。

Web 面板使用 Token 认证，提供渠道编辑、任务筛选、取消、重试、MP4 播放和下载。生成设置可维护账号允许/禁止名单；允许名单留空时，所有账号均可使用。默认全局最多保留 20 个待处理任务、同一用户每 5 秒提交一次，并保留最近 100 个生成视频文件；插件启动和新任务完成时会清理超额的最旧 MP4，SQLite 中的任务记录仍保留。以上设置均可在“生成设置”中调整。备份页可创建、下载、删除最近 5 份任务数据库与关联 MP4 的 ZIP 快照，也可从备份恢复或上传恢复；单份归档展开上限为 2 GiB，配置与密钥不进入归档，恢复需等待任务结束并重启插件。“检查能力”只读取上游模型目录，不创建任务；“生成测试”会建立真实上游生成任务，可能产生费用。轮询与下载在后台任务中完成，任务状态会写入 SQLite。插件重启时遗留的排队/运行中记录会标记为状态未知的失败，重试必须手动触发。检测到损坏的 JSON 配置时，插件会先以仅所有者可读的权限备份，再创建默认配置。

## 开发与验证

编辑 `pages/dashboard/index.source.html`、`pages/dashboard/source/` 或根目录 `logo.png` 后运行 `python scripts/build_dashboard.py`，将源码和 Logo 生成到 AstrBot 可直接加载的 `index.html`。Logo 复用同系列生图插件的图片，构建时内嵌，独立面板与受限内嵌页均无需额外图片请求。公共模块的来源为同系列生图插件；本地 Lucide 图标附有许可证，不依赖外部 CDN。

同步同系列样式：运行 `python scripts/sync_dashboard_styles.py --image-root ../astrbot_plugin_selfie_image`，然后重新构建页面；加 `--check` 可检查与当前生图仓库是否一致。`shared-dashboard.json` 记录来源和文件指纹，测试会检查副本完整性。同步只读取生图插件，不修改它的工作区。

运行 `pytest -q` 验证后端；运行 `python scripts/build_dashboard.py --check` 检查页面源码与产物一致。浏览器测试需 Node.js、Playwright Chromium 和 ffmpeg：`npm ci`、`npx playwright install chromium`、`npm run test:dashboard`。也可设置 `SELFIE_VIDEO_TEST_CLIP` 指向已有 MP4，跳过 ffmpeg。

本地预览：`python scripts/dev_dashboard.py --port 14516`，开发口令为 `offline-dashboard`。预览使用临时数据与回环模拟 Agnes 服务，不会联系真实渠道；退出后删除临时数据。

测试覆盖本地模拟创建、轮询、下载、播放及 AstrBot 扩展接口。真实 Agnes 服务的生成结果尚未验收；兼容渠道的具体模型支持仍以服务商实际接口为准。`docs/` 仅保存本地开发记录，不提交到 Git。
