"""Render request facts as concise owner-facing text without platform markup."""

from .models import Notice, Request

TITLES = {
    "friend": "好友申请",
    "group_add": "入群申请",
    "group_invite": "入群邀请",
    "group_invited_join": "入群邀请审批",
}
STATES = {
    "pending": "待处理",
    "processing": "正在处理",
    "approved": "已同意",
    "rejected": "已拒绝",
    "failed": "未能处理",
    "unknown": "结果未确认",
    "expired": "已失效",
}
COMMENT_PREVIEW = 500


def summary(value: Request, short: str) -> str:
    """Show the concrete actor, target and outcome instead of internal kind codes."""
    person = f"{value.user_name}（{value.user}）" if value.user_name else value.user
    group = (
        f"「{value.group_name}」（{value.group}）" if value.group_name else value.group
    )
    if value.kind == "friend":
        subject = f"{person}申请添加机器人为好友"
    elif value.kind == "group_add":
        subject = f"{person}申请加入{group}"
    elif value.kind == "group_invited_join":
        subject = f"{person}邀请{value.invited}加入{group}"
    else:
        subject = (
            f"{person}邀请机器人加入" if person else "收到机器人入群邀请："
        ) + str(group)
    return f"{TITLES[value.kind]} · {short} · {STATES[value.state]}\n{subject}"


def result(
    value: Request, short: str, *, prefix: str = "", quoted: bool = False
) -> str:
    """Explain an existing disposition directly without prompting another query."""
    actor = f"（{value.actor}）" if value.actor else ""
    text = f"申请 {short} {STATES[value.state]}{actor}。"
    if value.error:
        text += "\n" + value.error
    if value.state == "unknown":
        if quoted:
            text += "\n核对平台后，引用本消息回复：已同意 / 已拒绝 / 未执行 / 已失效。"
        else:
            text += (
                f"\n核对平台后使用：{prefix}申请 核对 {short} "
                "已同意 / 已拒绝 / 未执行 / 已失效"
            )
    return text


def notification(value: Request, short: str, notice: Notice) -> str:
    """Keep normal actions compact and expose recovery instructions only on doubt."""
    if notice.stage != "initial":
        outcome = value.model_copy(
            update={
                "state": notice.outcome or value.state,
                "actor": notice.actor,
                "error": notice.detail,
            }
        )
        return result(outcome, short, quoted=True)
    text = summary(value, short)
    if value.comment:
        comment = value.comment[:COMMENT_PREVIEW]
        text += (
            "\n附言：" + comment + ("…" if len(value.comment) > COMMENT_PREVIEW else "")
        )
    if value.state in {"pending", "failed"}:
        if value.error:
            text += "\n" + value.error
        text += "\n引用本消息回复：同意 / 拒绝"
    elif value.state == "unknown":
        text += "\n核对平台后，引用本消息回复：已同意 / 已拒绝 / 未执行 / 已失效。"
    return text
