# Models

读者：模型与协议维护者。范围：模型目录、供应商协议、生成、本地嵌入、重排、定价和调用账本。Models 不拥有 Harness，也不在导入时加载 SDK 或客户端。

## 边界

`Models` 拥有配置快照、调用准入、供应商客户端、生成、嵌入、重排和账本。调用方只依赖窄协议：

| 协议 | 用途 |
| --- | --- |
| `ModelGenerator` | 能力查询、wire compat、生成配置、流式与一次性生成 |
| `ModelEmbedder` | 本地嵌入选择、准备和批量编码 |
| `ModelReranker` | 远端重排 |
| `ModelRetrieval` | 嵌入与重排的组合视图 |
| `ModelLedgerReader` | 调用详情与日聚合读取 |
| `ModelService` | 插件和扩展可用的完整模型能力 |
| `ModelAdministration` | 管理端设置发布与快照 |

## 调用流程

```mermaid
flowchart TD
  A["GenerationRequest"] --> B["CallAdmission"]
  B --> C["账本写入调用意图"]
  C --> D["ClientRegistry 解析配置与凭据"]
  D --> E["协议适配器流式调用供应商"]
  E --> F["规范化 delta / result"]
  F --> G["单次尝试结算"]
  G --> H["逻辑调用结算"]
  H --> I["返回 assembled result"]
```

调用意图必须在向供应商发起请求前持久化；账本不可用时直接失败，不发出模型请求。

## 生成与重试

- `GenerationRequest` 携带模型、消息、工具、超时、输出上限和供应商选项；协议适配器统一为 `GenerationDelta` 与 `GenerationResult`。
- 只在尚未输出任何片段时，对显式限流拒绝做有界重试；等待时间受 `retry_wait` 和整次 deadline 限制。
- 一旦已产生片段、取消或达到 deadline，不再自动重发。取消和记录失败分别保留调用状态。
- 生成的 summary、usage、成本与错误码写入账本；正文材料由 Harness 的 Run 事实持有，不在账本重复存储。

## 协议与目录

- `protocols/` 把 Chat Completions、Responses、Anthropic 和 rerank 接口归一化为内部值；wire compat 由配置或目录元数据解析。
- `catalog/` 提供离线模型目录、供应商预设、价格书和显式远端刷新；刷新失败不覆盖已有目录。
- `pricing/` 只计算成本估算，不发起调用；账本保存实际结算时使用的费率快照。
- `credentials.Credentials` 存加密密钥版本，配置只保存不透明引用。

## 设置与生命周期

- 进程启动时捕获 `ModelSettings`；`enabled` 决定准入。未配置模型可以读取目录和能力，但不能生成。
- `apply_settings()` 发布新快照；新调用使用新快照，旧客户端在活动调用结束后退休。
- 运行中的 Harness 绑定保持到重启；停用或移除其引用的供应商/模型会被设置保存拒绝。
- Harness、记忆和检索只取得需要的协议；嵌入与重排可选，未启用时返回明确的不可用状态。
- 关闭时停止接纳、等待或取消活动调用、释放客户端和本地嵌入 worker。

## 嵌入与重排

- 本地嵌入由可选 `fastembed` 提供，模型准备和编码有批次与输入上限；未安装可选依赖时保持禁用。
- 远端重排走独立协议，不与生成共享客户端或计费语义。
- 检索能力只读取嵌入/重排协议，不看到 `Models` 内部账本或供应商客户端。

## 失败与恢复

- 账本写入失败：不发起外部调用。
- 供应商限流：仅在未输出片段时做有限重试；其他错误直接结算失败。
- 记录结算失败：返回 `RecordError`，不把未确认结果当作成功。
- 调用详情按配置保留；到期清理只删除明细，不改变已发生的日聚合事实。

## 决策

| 决策 | 内容 |
| --- | --- |
| [独立模型服务与调用结算](../agents/notes/implemented/2026-11-30-model-service.md) | 独立能力、进程级启用、账本与未知计量 |
| [模型 Transcript 与 Provider 适配器](../agents/notes/implemented/2026-11-30-model-transcript-adapters.md) | 中性 transcript、显式 compat、缓存与材料迁移 |

## 变更落点

| 需求 | 位置 |
| --- | --- |
| 新增供应商 wire 协议 | `protocols/` |
| 生成编排、重试或结算 | `generation/` |
| 准入、客户端退休或设置切换 | `runtime/` |
| 目录、预设或价格 | `catalog/`、`pricing/` |
| 本地嵌入或重排 | `embedding/`、`rerank/` |
| 账本读写或保留 | `ledger/` |
| 消费者协议 | `ports.py`、`__init__.py` |
