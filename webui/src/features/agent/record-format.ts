import type { RunObservation, RunTraceEvent } from "./types";

/** Translate persisted execution outcomes into concise interface labels. */
export function outcomeLabel(value: string): string {
  const labels: Record<string, string> = {
    completed: "执行完成",
    finished: "已完成",
    silent: "未发送回复",
    failed: "失败",
    interrupted: "中断",
    cancelled: "已取消",
    complete: "生成完成",
    truncated: "达到输出上限",
    filtered: "内容被过滤",
    success: "成功",
    not_executed: "未执行",
    partial: "部分完成",
    unknown: "结果未确认",
    sent: "已发送",
    stop: "正常结束",
    tool_calls: "请求工具",
    length: "达到容量上限",
    allow: "允许执行",
    deny: "未获准执行",
    running: "进行中",
  };
  return labels[value] ?? value;
}

/** Translate the trigger recorded for an execution. */
export function triggerLabel(value: RunObservation["trigger"]): string {
  return {
    message: "消息触发",
    interaction: "互动触发",
    scheduled: "定时任务",
    mixed: "多种触发",
  }[value];
}

/** Translate an execution timeline event into a readable label. */
export function eventLabel(event: RunTraceEvent): string {
  const labels: Record<string, string> = {
    "run.started": "收到输入",
    "run.ended": "执行结束",
    "run.steered": "加入新输入",
    "step.started": "开始生成",
    "step.finished": "生成结束",
    "step.failed": "生成未完成",
    "batch.rejected": "工具请求未通过校验",
    "tool.reviewed": "工具请求已审查",
    "tool.started": "开始运行工具",
    "tool.finished": "工具已返回",
    "tool.task.started": "后台任务已接收",
    "tool.task.completed": "后台任务已结束",
    "outbound.requested": "请求发送回复",
    "delivery.observed": "发送结果已记录",
    "watchdog.requested": "执行检查已开始",
    "watchdog.observed": "执行检查已结束",
  };
  return labels[event.kind] ?? event.kind;
}

/** Format a persisted millisecond timestamp for display. */
export function timestamp(value: number): string {
  return new Intl.DateTimeFormat("zh-CN", {
    dateStyle: "medium",
    timeStyle: "medium",
  }).format(value);
}
