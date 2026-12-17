#!/usr/bin/env python3
"""Private report source and draft checks; context, run and receipts stay local."""
import argparse
import hashlib
import json
from pathlib import Path
import unicodedata
from uuid import uuid4


class ReportError(ValueError):
    pass


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def load_object(raw):
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ReportError("需要 JSON 对象")
    return data


def json_bytes(data):
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()


def has_content(text):
    return isinstance(text, str) and any(c.isalnum() for c in text)


def normalized(text):
    return " ".join(unicodedata.normalize("NFC", text).split())


def read_source(context):
    if context.get("truncated") is not False:
        raise ReportError("未确认区间读取完整。请保持原时间窗，提高 --max-messages 后重跑。")
    if not has_content(context.get("wxid")) or not has_content(context.get("chat")):
        raise ReportError("缺少准确会话身份")
    account = context.get("source_account")
    if not isinstance(account, str) or len(account) != 64 or any(c not in "0123456789abcdef" for c in account):
        raise ReportError("缺少本次取数账户标识")
    window = context["range"]
    start, end = window["start_ts"], window["end_ts"]
    if type(start) is not int or type(end) is not int or start >= end:
        raise ReportError("无效报告区间")
    rows = context["report_source"]
    if not isinstance(rows, list) or len(rows) != context["stats"]["total"]:
        raise ReportError("原始消息条数与统计不一致")
    for i, row in enumerate(rows, 1):
        if (row.get("id") != i or type(row.get("timestamp")) is not int
                or not start <= row["timestamp"] < end):
            raise ReportError("原始消息超出本次会话报告区间")
    return rows


def exact_window(context):
    window = context["range"]
    return f"{window['start']} 至 {window['end']}（北京时间，不含结束时刻）"


def usable_text(rows):
    return [row for row in rows if row.get("type") == 1 and has_content(row.get("text"))]


def make_run(run_dir):
    raw = (run_dir / "context.json").read_bytes()
    context = load_object(raw)
    rows = read_source(context)
    metrics = context["compressed_context"]["metrics"]
    run_id = uuid4().hex
    pipeline = {
        "group": context["wxid"],
        "message_count": context["stats"]["total"],
        "summary": f"共 {context['stats']['total']} 条消息, {metrics.get('text_count', 0)} 条文本, "
                   f"{context['stats']['sender_count']} 人参与",
        "range": context["range"],
        "truncated": False,
    }
    pipeline_raw = json_bytes(pipeline)
    (run_dir / "pipeline.json").write_bytes(pipeline_raw)
    manifest = {
        "report_run_id": run_id,
        "profile": "private",
        "context_sha256": sha(raw),
        "pipeline_sha256": sha(pipeline_raw),
        "group": context["wxid"],
        "range": context["range"],
    }
    (run_dir / "run.json").write_bytes(json_bytes(manifest))
    text_rows = usable_text(rows)
    intro = (
        f"本次私有日报：{context['chat']}；{exact_window(context)}。\n"
        f"输出 JSON 顶层必须原样带上 \"report_run_id\": \"{run_id}\"。"
        "只在实际讨论到的内容上写清起因、进展、结论/待确认事项，不凑话题。"
        "quotes[].content 必须是本次消息的原文连续片段，不要改写或加入省略号；"
        "quotes[].name 必须是原始发言显示名。来源/同名身份不清楚则不要引用。\n\n"
    )
    if text_rows and not context.get("prompt"):
        raise ReportError("本次缺少真实总结模板，不能用统计占位作为日报")
    (run_dir / "prompt.txt").write_text(intro + (context.get("prompt") or ""), encoding="utf-8")
    if not text_rows:
        # The deterministic empty/media-only result requires no invented Agent draft.
        (run_dir / "summary.json").write_bytes(json_bytes({"report_run_id": run_id}))
    return bool(text_rows)


def ground_quote(quote, by_name):
    if not isinstance(quote, dict) or not has_content(quote.get("name")) or not has_content(quote.get("content")):
        raise ReportError("引文必须包含原文和发言显示名")
    name, content = normalized(quote["name"]), normalized(quote["content"])
    username, source_id = quote.get("avatar_username"), quote.get("source_id")
    matched = [r for r in by_name.get(name, ())
               if content in normalized(r["text"])
               and (not username or r["username"] == username)
               and (source_id is None or source_id == r["id"])]
    if not matched:
        raise ReportError("找不到本次区间内与引文和发言人一致的原文")
    if len({r["username"] for r in matched}) != 1 or not matched[0]["username"]:
        raise ReportError("引文发言身份不唯一；请核对或移除该引文")
    row = matched[0]
    return {"name": row["name"], "content": quote["content"].strip(),
            "avatar_username": row["username"], "source_id": row["id"]}


def check_private(draft, context_raw, pipeline_raw, manifest):
    context = load_object(context_raw)
    if (manifest.get("profile") != "private" or not has_content(draft.get("report_run_id"))
            or draft["report_run_id"] != manifest.get("report_run_id")
            or sha(context_raw) != manifest.get("context_sha256")
            or sha(pipeline_raw) != manifest.get("pipeline_sha256")
            or context.get("wxid") != manifest.get("group")
            or context.get("range") != manifest.get("range")):
        raise ReportError("稿件、群、时间窗与本次 prepare 不匹配，请用同一运行目录的稿件")
    rows = read_source(context)
    text_rows = usable_text(rows)
    header = draft.get("header") or {}
    if not text_rows:
        status = "no_messages" if not rows else "no_text"
        title = "本次区间没有消息" if not rows else "本次区间没有可供归纳的文本消息"
        detail = "消息查询正常结束；不生成不存在的话题或引文。" if not rows else "仅展示可核对的消息统计；没有分析媒体或链接原件。"
        header = {"title": "群聊日报" if context["is_group"] else "聊天日报", "hot_word": "暂无"}
        items = [title]
        topics = [{"title": title, "time": "本次区间", "summary": title, "detail": detail, "quotes": []}]
    else:
        status = "grounded_draft"
        if not isinstance(header, dict) or not has_content(header.get("title")):
            raise ReportError("有可读消息时须提供有内容的标题")
        items, topics = draft.get("summary"), draft.get("topics")
        if not isinstance(items, list) or not items or not all(map(has_content, items)):
            raise ReportError("提要不能为空或只有占位符")
        if not isinstance(topics, list) or not topics:
            raise ReportError("有可读消息时须有具体的话题分析")
        by_name = {}
        for row in text_rows:
            by_name.setdefault(normalized(row["name"]), []).append(row)
        for topic in topics:
            if (not isinstance(topic, dict)
                    or not all(has_content(topic.get(key)) for key in ("title", "time", "summary", "detail"))
                    or normalized(topic["summary"]) == normalized(topic["detail"])):
                raise ReportError("话题标题、时段、摘要和详情必须有内容，详情不能只是重复摘要")
            if not isinstance(topic.get("quotes"), list):
                raise ReportError("引文必须为数组；无可信引文时使用空数组")
            topic["quotes"] = [ground_quote(q, by_name) for q in topic["quotes"]]
    header = {"title": header["title"], "hot_word": header.get("hot_word") or "暂无",
              "chat": context["chat"], "date": exact_window(context),
              "stats": f"{len(rows)}条消息 · {context['stats']['sender_count']}人参与 · "
                       f"文本{context['compressed_context']['metrics'].get('text_count', 0)}条"}
    return {"report_run_id": manifest["report_run_id"], "report_status": status,
            "header": header, "summary": items, "topics": topics}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("run_dir", type=Path)
    args = p.parse_args()
    try:
        if not make_run(args.run_dir):
            print("无可归纳的文本，已创建同目录的确定性 summary.json。")
    except (KeyError, TypeError, ValueError, OSError) as exc:
        p.exit(1, f"[FAIL] {exc}\n")


if __name__ == "__main__":
    main()
