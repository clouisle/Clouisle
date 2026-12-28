# 模型供应商适配核对

本页记录 2026 年 12 月核对的接口与配置边界。模型 ID、限额和服务可用性依供应商的模型目录和账号权限而定。

产品 Harness 通过 `ModelManager` 选择对话适配器，管理端连接测试复用同一选择逻辑。独立 `clouisle-harness` 包自带 OpenAI Chat Completions 适配器，其余产品适配器由后端提供。Responses 的原生工具调用和加密推理项通过 Harness 的 `provider_parts` 保存在模型历史中，按模型配置和端点回放。

| 供应商 | 适配与配置 | 官方资料 |
| --- | --- | --- |
| OpenAI | Chat Completions 与 Responses 可分别配置。支持各模型允许的推理强度、Responses 无状态工具续轮、GPT Image 2.x、自定义图像尺寸、实时语音合成和新转录接口。 | [推理](https://developers.openai.com/api/docs/guides/reasoning) · [图像](https://developers.openai.com/api/docs/guides/image-generation) · [Realtime](https://developers.openai.com/api/docs/guides/realtime) · [转录](https://developers.openai.com/api/docs/guides/speech-to-text) |
| Azure OpenAI | 支持 `/openai/v1` 和已有的部署名与 API 版本配置。聊天、Embedding 和媒体请求使用部署名。 | [Azure OpenAI v1](https://learn.microsoft.com/en-us/azure/ai-foundry/openai/api-version-lifecycle) |
| Anthropic | Claude 支持的版本使用 adaptive thinking 和 `output_config.effort`。旧版预算配置与新版采样参数限制按模型和 API 版本处理。 | [思考配置](https://platform.claude.com/docs/en/build-with-claude/thinking/reference/configuration) · [强度](https://platform.claude.com/docs/en/build-with-claude/effort) |
| Google Gemini | 按模型选择 thinking level 或 token 预算。统一处理 API 版本路径，更新 Gemini Embedding 2 的逐条输入和 Gemini 图像配置。 | [思考模式](https://ai.google.dev/gemini-api/docs/thinking) · [Embedding](https://ai.google.dev/gemini-api/docs/embeddings) · [图像](https://ai.google.dev/gemini-api/docs/image-generation) |
| xAI | 新版 Grok 使用 Responses，旧模型或代理可使用 Chat Completions。强度按 Grok 版本配置，默认官方域名为 `api.grok.com`。 | [Grok 推理](https://docs.grok.com/developers/model-capabilities/text/reasoning) · [推理 API](https://docs.grok.com/developers/rest-api-reference/inference) |
| DeepSeek | 支持 `none`、`low`、`high`、`max` 和官方目录返回的强度。含工具的会话回传助理推理历史。对官方已下线的 `deepseek-chat`、`deepseek-reasoner`，请求映射到 `deepseek-flash` 并沿用各自默认思考模式。 | [思考模式](https://api-docs.deepseek.com/guides/thinking_mode/) · [模型目录](https://api-docs.deepseek.com/api/list-models/) · [更新记录](https://api-docs.deepseek.com/updates/) |
| Moonshot / Kimi | K3/K3.1 的强度为 `low`、`high`、`max`，K3.2 Flash 还定义了 `medium`、`xhigh`。新模型使用固定采样参数。已支持聊天图像，Kimi 视频文件上传仍需配套产品流程。 | [参数](https://platform.kimi.ai/docs/api/models-overview) · [视觉](https://platform.kimi.ai/docs/guide/use-kimi-vision-model) |
| 智谱 GLM | 更新模型级思考强度、工具流和原生 PDF 输入。Embedding 保留，`rerank` 可走原生接口。 | [思考模式](https://docs.bigmodel.cn/cn/guide/capabilities/thinking-mode) · [重排](https://docs.bigmodel.cn/cn/api/paas/rerank) |
| 阿里百炼 / Qwen | 透传思考、搜索和受支持的推理历史。支持原生重排、Embedding、OCR 和 Wan 视频。Wan 2.7 需要地域对应的业务空间端点。 | [思考模式](https://www.alibabacloud.com/help/en/model-studio/deep-thinking) · [Embedding 与重排](https://help.aliyun.com/en/model-studio/embedding-rerank-model/) · [OCR](https://help.aliyun.com/en/model-studio/qwen-vl-ocr-api-reference) · [Wan](https://help.aliyun.com/en/model-studio/text-to-video-api-reference) |
| 百川 | Baichuan4 系列使用兼容对话接口。M2/M3 使用 `thinking.budget_tokens`，预算至少为 1024，并低于输出 token 上限。 | [通用接口](https://platform.baichuan-ai.com/docs-v2/api) · [M2/M3](https://platform.baichuan-ai.com/docs/medical) |
| MiniMax | 更新 M4/M3.1 推理、语音 2.8、图片和 H3 视频。H3 默认使用国际 `/v2`，其他类型默认使用中国 `/v1`。 | [对话](https://platform.minimax.io/docs/api-reference/text-openai-api) · [语音](https://platform.minimax.cn/docs/api-reference/speech-t2a-http) · [H3](https://platform.minimax.io/docs/api-reference/video-generation-v2-create) |
| 火山引擎 | 更新方舟思考和多模态 Embedding、Seedream、Seedance、豆包 TTS 3.0 和 Seed Audio 1.5。旧 TTS 和 Seed Audio 1.0 沿用原接口。 | [对话](https://docs.volcengine.com/docs/ark/chat-api?lang=en) · [方舟模型](https://docs.volcengine.com/docs/ark/model-list?lang=en) · [Seed Audio 迁移](https://console.volcengine.com/ark/region:cn-beijing/docs/migrate-from-seed-audio-1-0) |
| SiliconFlow | 支持适用模型的思考参数、Embedding 和重排。图片使用 `images` 数组并兼容已存参考图字段，视频支持 MiniMax-H3。 | [对话](https://docs.siliconflow.cn/docs/api/chat-completions-post) · [Embedding](https://docs.siliconflow.cn/docs/api/embeddings-post) · [重排](https://docs.siliconflow.cn/docs/api/rerank-post) · [视频](https://docs.siliconflow.cn/docs/userguide/capabilities/video) |
| Mistral | 解析和回放 Chat Completions 的思考块，配置模型允许的推理强度。Embedding 使用 `output_dimension`，OCR 支持新版结构化块。 | [推理](https://docs.mistral.ai/inference/conversations/reasoning) · [Embedding](https://docs.mistral.ai/inference/embeddings) · [OCR](https://docs.mistral.ai/studio/document-processing) |
| Ollama | 兼容对话发送 `reasoning_effort` 并回传 `reasoning`。保留本地模型名和已配置代理。 | [Chat Completions](https://docs.ollama.com/api/openai-chat-completions) |
| Runway | Gen-4.5 支持文生视频和参考图，节流任务继续轮询。 | [API](https://docs.dev.runwayml.com/api/) · [更新记录](https://docs.dev.runwayml.com/api-details/api_changelog/) |
| Pika | 默认使用开发者媒体任务 API。已配置的旧服务地址和旧请求格式可继续读取，实际可用性由相应网关决定。 | [Pika 2.5](https://dev.pika.art/models/pika/pika-2.5/text-to-video) |
| Luma | Uni-1、Uni-1-Max、Ray 3.2 默认使用 Agents Generations，新旧 Dream Machine 地址按配置选择。 | [Agents](https://docs.agents.lumalabs.ai/api/) · [Dream Machine](https://docs.lumalabs.ai/reference/creategeneration) |
| 可灵 | 新模型使用区域媒体接口，旧模型可按旧请求格式提交。 | [鉴权](https://kling.ai/document-api/api/get-started/authentication) · [Kling 4.0](https://kling.ai/document-api/api/usage-guide/kling-4-0) |
| Stability AI | Stable Image 使用官方 v2beta 图片接口，处理模型参数和返回图像格式。 | [API](https://platform.stability.ai/docs/api-reference/) |
| Midjourney | 仍仅用于供应商标识。公开文档说明只有特许接入提供 API，因此模型选择器没有 Midjourney 原生生成入口。 | [平台规则](https://docs.midjourney.com/hc/en-us/articles/32013696484109-Community-Guidelines) |
| TypeSafe | 决策模型保持 System One API 合约。 | [API](https://api.typesafe.ai/docs) |
| Custom / OpenRouter | 保持自定义 Chat Completions。官方 OpenRouter 端点使用 `reasoning` 并按顺序回传 `reasoning_details`。 | [OpenRouter 推理](https://www.openrouter.ai/docs/guides/best-practices/reasoning-tokens) |

已填入的 Base URL 优先于模型默认端点。应用启动会自动更新未修改过的默认模型端点允许列表。已由管理员定制的列表保留原有授权范围，使用新的区域端点时仍由该列表决定是否放行。

协议回归测试使用 SDK 和 HTTP 模拟响应。供应商账号能力、区域配额、已退役模型实际可用性及计费结果需要相应真实账号验证。DeepSeek 文件上传与 Kimi 视频上传需要额外的资产生命周期处理。
