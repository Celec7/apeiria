# 管理面

读者：管理端与协议维护者。范围：Web 管理、WebChat 和 WebTools。管理面读取 owner 投影并提交显式操作，不直接访问内部表或平台对象。

## Web

- `web.app.mount()` 把认证路由、各领域路由和静态资源挂到 NoneBot 的 FastAPI 应用；`/healthz` 返回轻量健康状态。
- `Auth` 读取 `data/admin.json`，校验 scrypt 密码摘要，只持久化会话 token 摘要；会话默认 12 小时，登录按来源限流。
- `web.deps` 从 `app.state.runtime` 解析 owner；路由按领域一文件一端点，不拥有业务事实。
- SSE 使用有限、可恢复的事件流；单次发送有超时，游标来自持久事实，断线后从游标恢复。
- 文件响应在退出时关闭拥有的句柄；更新状态页在停服窗口由 updater 临时提供，成功后由新实例接管。
- 设置表单按 revision 保存，凭据以不透明引用提交；模型、WebTools 和扩展配置共享同一配置主源。
- 设置页在所属 owner 内以目录卡片进入分节详情；目录和详情共享草稿，字段文本来自配置模型，只清理 RST 标记。
- 静态界面只读取当前源码树构建出的 `webui/dist`；构建缺失时返回明确错误，不伪造页面。
- 维护区域只保留系统更新和高级配置；存储、数据库、备份和消息清理不提供用户入口。附件 TTL 与管理界面无关。

## WebChat

- `webchat.Adapter` 把 WebChat 会话接入 NoneBot；`Chat` 拥有会话、归档、发送和分发结算。
- 会话有私有/群聊模式和稳定路由身份，使用 `webchat` Bot 命名空间；名称可改，路由和模式不可改。
- 输入先持久化为 Messaging 消息，再异步派发。`request_id` 保证重复提交幂等；分发状态为 recorded、dispatching、processed、unknown。
- 发送文本和附件；附件先由 `Attachments` 暂存，再由 `Messages.record` 建立消息引用；消费者不删除内容。
- 分发受 Harness 超时约束；启动或关闭时，未认领的 recorded 和中断的 dispatching 结算为 unknown，不重放原生处理。
- 分发结果未知时保留 unknown，页面可核对原消息与运行日志；读取状态不会重发消息。
- 统一消息页读取 `/messages/channels`，WebChat 的显示名称与归档状态来自 `Chat`。
- 外部会话发送由 `/messages/channels/{channel_id}/send` 解析会话与引用，再委派 `Sender`；`Sender` 继续负责平台能力、Alconna `UniMessage` 导出、Adapter 投递和持久消息关联。WebChat 仍使用 `/webchat/send` 与 `Chat`。

## WebTools

`WebTools` 是 Harness 可选的外部搜索/阅读能力：

- 搜索后端：DeepSeek、Tavily、Exa；阅读后端：DeepSeek、Tavily、Exa、Jina。
- 每次调用限制查询数、查询长度、结果数、响应字节、页面字符和并发；请求有超时和一次瞬时重试。
- URL 只允许 http/https，拒绝私有地址。
- 凭据从加密凭据库按引用读取；未配置或未启用时返回明确不可用状态。
- 搜索结果和页面规范化为稳定值，不把供应商响应直接交给 Harness。

## 失败与恢复

- 认证失败不区分用户名和密码；会话失效要求重新登录。
- 设置保存冲突要求重新读取 revision；凭据引用失效时拒绝发布。
- SSE 或文件传输断开时释放拥有的迭代器/句柄；持久事实保留，客户端从游标恢复。
- WebChat 分发未知不重发；WebTools 失败不伪造空结果。

## 变更落点

| 需求 | 位置 |
| --- | --- |
| 认证、会话或密码 | `web/auth.py`、`admin.py` |
| 管理路由 | `web/routes/<domain>.py` |
| owner 依赖解析 | `web/deps.py` |
| SSE 或文件响应 | `web/sse.py`、`web/files.py` |
| 设置表单 | `web/settings.py`、`settings_save.py` |
| WebChat 会话或分发 | `webchat/chat.py`、`webchat/adapter.py` |
| WebTools 供应商或边界 | `webtools/` |
