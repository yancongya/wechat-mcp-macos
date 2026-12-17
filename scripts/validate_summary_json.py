#!/usr/bin/env python3
import json
import re
import sys
from pathlib import Path

REQUIRED_ROOT = ["header", "summary", "topics"]
REQUIRED_HEADER = ["title", "date", "stats", "hot_word"]
REQUIRED_TOPIC = ["title", "time", "summary", "detail", "quotes"]
REQUIRED_QUOTE = ["name", "content"]


def fail(msg: str):
    print(f"[FAIL] {msg}", file=sys.stderr)
    sys.exit(1)


def warn(msg: str):
    print(f"[WARN] {msg}", file=sys.stderr)


def main():
    if len(sys.argv) < 2:
        fail("用法: validate_summary_json.py <summary.enriched.json>")

    path = Path(sys.argv[1]).resolve()
    if not path.exists():
        fail(f"文件不存在: {path}")

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        fail(f"JSON 解析失败: {e}")

    strict = data.get("report_meta", {}).get("delivery_profile") == "private"
    if strict and (not data.get("report_run_id") or data["report_meta"].get("activity_truncated") is not False):
        fail("正式日报缺少本次运行标识或读取完整性")
    for key in REQUIRED_ROOT:
        if key not in data:
            fail(f"缺少根字段: {key}")

    if not isinstance(data["summary"], list):
        fail("summary 必须是数组")
    if not isinstance(data["topics"], list) or not data["topics"]:
        fail("topics 必须是非空数组")

    if strict and (not data["summary"] or any(not isinstance(item, str) or not item.strip() for item in data["summary"])):
        fail("正式日报必须包含非空提要")
    header = data["header"]
    for key in REQUIRED_HEADER:
        if key not in header or not str(header[key]).strip():
            fail(f"header 缺少字段或为空: {key}")

    for i, topic in enumerate(data["topics"], 1):
        for key in REQUIRED_TOPIC:
            if key not in topic or (strict and key != "quotes"
                                     and (not isinstance(topic[key], str) or not topic[key].strip())):
                fail(f"topics[{i}] 缺少字段: {key}")
        if not isinstance(topic["quotes"], list):
            fail(f"topics[{i}].quotes 必须是数组")
        for j, quote in enumerate(topic["quotes"], 1):
            if isinstance(quote, dict):
                for key in REQUIRED_QUOTE:
                    if key not in quote or not str(quote[key]).strip():
                        fail(f"topics[{i}].quotes[{j}] 缺少字段或为空: {key}")
                if strict and (not quote.get("avatar_username") or type(quote.get("source_id")) is not int):
                    fail(f"topics[{i}].quotes[{j}] 缺少可核对的发言人或证据")
                if "avatar_name" not in quote and "avatar_username" not in quote:
                    warn(f"topics[{i}].quotes[{j}] 未提供 avatar_name/avatar_username，可能退回占位头像")
            elif isinstance(quote, list) and not strict:
                if len(quote) < 2:
                    fail(f"topics[{i}].quotes[{j}] 旧格式长度不足")
                warn(f"topics[{i}].quotes[{j}] 仍是旧数组格式，建议改成对象格式")
            else:
                fail(f"topics[{i}].quotes[{j}] 格式非法")

    report_meta = data.get("report_meta")
    if not report_meta:
        fail("缺少 report_meta，说明未经过 enrich 流程")

    activity = data.get("activity")
    if not isinstance(activity, list) or not activity:
        fail("activity 必须是非空数组，说明热度数据异常")
    if strict and (any(type(item.get("count")) is not int or item["count"] < 0 for item in activity)
                   or sum(item["count"] for item in activity) != report_meta.get("message_count")):
        fail("消息图表总量与本次读取量不一致")
    granularity = report_meta.get("activity_granularity", "hour")
    if granularity not in ("hour", "day"):
        fail("report_meta.activity_granularity 必须是 hour 或 day")
    if granularity == "hour" and len(activity) != 24:
        fail("小时热度 activity 必须包含 24 个点")
    if granularity == "day" and not all(item.get("date") for item in activity):
        fail("每日热度 activity 必须为每个点提供 date")
    if granularity == "day" and len(activity) < 2 and report_meta.get("activity_chart") not in ("heatmap","dashboard"):
        warn("每日热度不足 2 天，建议改用小时热度")

    if report_meta.get("activity_chart") in ("heatmap","dashboard"):
        hm=report_meta.get("activity_heatmap",{})
        days,hours,rows,totals=(hm.get(k,[]) for k in ("days","hours","rows","totals"))
        if not (1<=len(days)==len(rows)==len(totals)==len(activity)<=31 and len(hours)==24):
            fail("热力图维度必须是逻辑日 × 24 小时")
        if any(len(row)!=24 or any(n is not None and (type(n) is not int or n<0) for n in row) for row in rows):
            fail("热力图格子必须是非负计数或空值")
        if [sum(n or 0 for n in row) for row in rows]!=totals or [a["count"] for a in activity]!=totals:
            fail("热力图每行合计必须与日统计一致")
        if sum(totals)!=report_meta.get("message_count"):
            fail("热力图总量必须与消息统计一致")
    non_zero = [x for x in activity if x.get("count", 0) > 0]
    if not non_zero and not (strict and report_meta.get("report_status") == "no_messages"):
        warn("activity 全为 0，可能当天确实无消息，也可能统计异常")

    top_speakers = data.get("top_speakers")
    if top_speakers is None:
        fail("缺少 top_speakers，说明 enrich 数据不完整")

    if report_meta.get("speaker_display") == "group_rank":
        if not isinstance(top_speakers,list) or len(top_speakers)>10:
            fail("群聊排行榜只允许前十")
        for i,sp in enumerate(top_speakers,1):
            if sp.get("rank")!=i or type(sp.get("count")) is not int or sp["count"]<=0:
                fail("群聊排行榜名次或消息数无效")
            if i>1 and top_speakers[i-2]["count"]<sp["count"]:
                fail("群聊排行榜必须按消息数降序")
        own=data.get("self_rank_outside_top")
        if own and (own.get("sender_type")!="self" or own.get("rank",0)<=10):
            fail("本人未上榜才允许显示榜外排名")

    keyword_tags = data.get("keyword_tags")
    if keyword_tags is None:
        fail("缺少 keyword_tags，说明 enrich 数据不完整")

    stats_line = header.get("stats", "")
    if "文本" not in stats_line or "人参与" not in stats_line:
        warn("header.stats 口径看起来不像标准统计行")

    summary_text = " ".join(str(x) for x in data.get("summary", []))
    if not strict and report_meta.get("analysis_mode") != "full" and ("减少" not in summary_text or "tokens" not in summary_text):
        warn("省流版里未检测到 token 节省说明")

    print(f"[OK] 校验通过: {path}")


if __name__ == "__main__":
    main()
