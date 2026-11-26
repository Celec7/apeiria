# 管理扩展

适用：安装、更新、启停、配置和卸载插件或适配器。完成后扩展应出现在「扩展 → 插件」或「扩展 → 适配器」，并在重启后加载。

## 开始前

- 准备管理员账号。
- 备份 `data/config.yaml` 和 `.apeiria/`。
- 确认扩展来源可信；安装会执行第三方包代码。
- 安装或切换来源后通常需要重启应用。

## 从商店安装

1. 打开「扩展 → 商店」。
2. 搜索或筛选目标插件/适配器。
3. 查看版本和说明，确认安装。
4. 安装完成后重启应用。
5. 回到「扩展 → 插件」或「扩展 → 适配器」，确认入口已出现并启用。

商店从配置的包索引安装；安装时由 uv 解析依赖并写入扩展环境，实际版本以安装结果为准。卡片版本来自索引列表，不是固定请求。需要固定版本、GitHub 或本地来源时，使用「其他来源」或终端命令。商店不预览依赖变化，也不承诺索引版本兼容当前应用。

## 从其他来源安装

1. 打开「扩展 → 插件」或「扩展 → 适配器」。
2. 选择「其他来源」。
3. 选择来源：
   - PyPI/index 需求；
   - GitHub 仓库，可指定分支、标签或提交；
   - 本地 wheel；
   - 本地项目，选择复制安装或 editable。
4. 多入口包会要求选择一个入口；选择后重启，并确认入口已识别。

终端等价操作：

```sh
uv run apeiria ext install <package>
uv run apeiria ext install owner/repository --github
uv run apeiria ext install ./dist/package.whl --wheel
uv run apeiria ext install ./path/to/project --editable
uv run apeiria ext install ./path/to/project --copy
```

仅安装普通依赖、不注册原生入口时使用 `--dependency`。非交互环境需要 `--yes`。

## 启停与配置

当前平台范围见[编写扩展](extension-authoring.md#平台支持)。升级前从 `nonebot.superusers` 删除已移除平台的 FQID；旧条目会让配置加载失败。未提供平台包的 Adapter 会在启动时告警，事件被隔离。

- 「扩展 → 插件」和「扩展 → 适配器」显示入口、来源、版本和加载状态。
- `enabled` 明确启动；`dependency` 只作为依赖；`disabled` 禁止导入。
- 适配器必须显式选择启用或关闭，不能保持依赖默认值。
- 入口必须登记在已确认的包组中；来源未确认的配置会在加载时被拒绝。

终端等价操作：

```sh
uv run apeiria ext status
```

- 扩展参数按包和入口保存在 `data/config.yaml` 的 `plugins` / `adapters` 块。

「扩展 → 访问控制」管理插件响应策略和超级用户，不替代 NoneBot 原生权限。

## 更新

1. 在「扩展 → 插件/适配器」点击「检查更新」。
2. 查看当前版本、候选版本和来源。
3. 确认更新；需要固定版本时使用终端：

```sh
uv run apeiria ext update <package>
uv run apeiria ext update <package> --version <version>
uv run apeiria ext update <package> --revision <git-ref>
uv run apeiria ext update <package> --follow
```

4. 重启应用，确认入口仍加载。

PyPI 版本候选不保证兼容；来源、版本范围和 extras 可通过 `ext requirement` 调整。

## 共享依赖

应用依赖变化后，`apeiria run` 会在加载扩展前按当前应用环境刷新 `.apeiria` 的共享约束、重新锁定并同步；一致时不执行 uv。

同步失败会阻止启动，并保留原清单和锁文件；按日志处理冲突后重试。需要手动修复时使用目标版本的应用入口：

```sh
uv run apeiria ext sync
```

扩展要求与新共享版本冲突时，先调整扩展版本或移除冲突包，再同步。

## 卸载

1. 在「扩展 → 插件/适配器」选择扩展并卸载。
2. 默认清理对应配置组；需要保留参数时使用 `--keep-config`。
3. 重启应用，确认入口和依赖状态。

```sh
uv run apeiria ext remove <package>
uv run apeiria ext remove <package> --keep-config
```

仍被其他扩展依赖的包可能不会被移除；命令会说明保留原因。

## 确认成功

- 「扩展 → 插件/适配器」显示预期版本、来源和启用状态。
- `uv run apeiria ext status` 没有环境或清单问题；运行期加载状态在扩展页和日志中核对。
- 重启后日志没有导入错误或入口冲突。
- 相关命令或适配器实际可用。

## 常见问题

| 现象 | 可能原因 | 处理 |
| --- | --- | --- |
| 安装后没有入口 | 包不含原生入口，或入口未选择 | 查看包元数据，必要时用 `--module` 重新安装 |
| 适配器未加载 | 加载策略仍是 dependency 或 disabled | 显式选择启用并重启 |
| 依赖冲突 | 扩展要求与锁定环境不兼容 | 查看 `ext status`，调整版本或移除冲突包 |
| 环境被锁定 | 另一个进程正在安装或更新 | 等待当前操作结束，不要手工删除锁文件 |
| 卸载后仍被保留 | 其他扩展依赖该包 | 先处理依赖方，再重试 |

## 回滚

- 扩展更新失败：恢复 `.apeiria/` 备份，运行 `uv run apeiria ext sync`，再重启。
- 配置错误：恢复 `data/config.yaml` 中对应包组，或使用 `--keep-config` 卸载后重装。
- 入口冲突：先停用冲突入口，确认来源归属，再重新启用。
- 不要在应用运行时手工替换 `.apeiria/.venv` 或删除锁文件。
