#!/usr/bin/env python3
import json
import re
import sys
from pathlib import Path


def parse_text_count(summary_text: str) -> int:
    m = re.search(r"共\s*\d+\s*条消息,\s*(\d+)\s*条文本", summary_text or "")
    return int(m.group(1)) if m else 0


def main():
    if len(sys.argv) < 2:
        print("用法: enrich_summary_json.py <summary.json> [context.json] [pipeline.json]", file=sys.stderr)
        sys.exit(1)

    strict = "--strict-private" in sys.argv
    args = [a for a in sys.argv[1:] if a != "--strict-private"]
    summary_path = Path(args[0]).resolve()
    base_dir = summary_path.parent
    context_path = Path(args[1]).resolve() if len(args) >= 2 else base_dir / "context.json"
    pipeline_path = Path(args[2]).resolve() if len(args) >= 3 else base_dir / "pipeline.json"

    data = json.loads(summary_path.read_bytes())
    context_raw = context_path.read_bytes() if context_path.exists() else b"{}"
    pipeline_raw = pipeline_path.read_bytes() if pipeline_path.exists() else b""
    if strict:
        from report_contract import check_private, load_object

        try:
            if len(args) != 1:
                raise ValueError("正式流程只允许从同一运行目录读取 context.json 和 pipeline.json")
            manifest = load_object((base_dir / "run.json").read_bytes())
            data = check_private(data, context_raw, pipeline_raw, manifest)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            sys.exit(f"[FAIL] 无法绑定本次 prepare：{exc}")
    context = json.loads(context_raw)
    pipeline_text = pipeline_raw.decode("utf-8")
    start = pipeline_text.find("{")
    end = pipeline_text.rfind("}")
    pipeline = json.loads(pipeline_text[start:end + 1]) if start != -1 and end != -1 and end > start else {}

    compressed = context.get("compressed_context", {})
    metrics = dict(compressed.get("metrics", {}))
    if pipeline:
        metrics.setdefault("message_count", pipeline.get("message_count", 0))
        metrics.setdefault("text_count", parse_text_count(pipeline.get("summary", "")))
    metrics.setdefault("sender_count", context.get("stats", {}).get("sender_count", 0))

    if metrics and not strict:
        msg_count = metrics.get("message_count", 0)
        sender_count = metrics.get("sender_count", 0)
        text_count = metrics.get("text_count", 0)
        # 只在有实际数据时覆盖 stats，避免 0 值覆盖已有内容
        if msg_count > 0 or sender_count > 0:
            data.setdefault("header", {})["stats"] = f"约{msg_count}条消息 · {sender_count}人参与 · 文本{text_count}条"

    metrics["is_group"] = bool(context.get("is_group", True))
    metrics["activity_granularity"] = compressed.get("activity_granularity", "hour")
    for key in ("activity_chart", "activity_heatmap", "activity_truncated", "activity_day_start"):
        if key in compressed:
            metrics[key] = compressed[key]
    for key in ("analysis_mode","noise_threshold"):
        if key in compressed:
            metrics[key] = compressed[key]
    if context.get("report_preset"):
        metrics["report_preset"] = context["report_preset"]
    if strict:
        metrics["delivery_profile"] = "private"
        metrics["source_account"] = context["source_account"]
        metrics["report_status"] = data["report_status"]
    data["report_meta"] = metrics
    # 新数据使用自适应 activity；兼容旧 context 的 activity_by_hour。
    if "activity" in compressed:
        data["activity"] = compressed["activity"]
    elif "activity_by_hour" in compressed:
        data["activity"] = compressed["activity_by_hour"]
    if "top_speakers" in compressed:
        # 数据层统计优先于 LLM 输出，保留 avatar_username，尤其是“我”的真实 wxid。
        data["top_speakers"] = compressed["top_speakers"][:6]
    if context.get("is_group") and "group_speaker_ranking" in compressed:
        data["top_speakers"] = compressed["group_speaker_ranking"][:10]
        metrics["speaker_display"] = "group_rank"
        if compressed.get("self_rank_outside_top"):
            data["self_rank_outside_top"] = compressed["self_rank_outside_top"]
    if "hot_words" in compressed:
        # 空数组也是合法结果，表示该区间没有稳定热词。
        data["keyword_tags"] = compressed["hot_words"][:8]

    summary_items = data.get("summary", [])
    prefix = []
    raw_chars = metrics.get("raw_chars", 0)
    compressed_chars = metrics.get("compressed_chars", 0)
    tokens_saved = metrics.get("estimated_tokens_saved", 0)
    chars_saved = metrics.get("chars_saved", 0)
    if raw_chars and compressed_chars and metrics.get("analysis_mode") != "full":
        prefix.append(f"原始文本约 {raw_chars} 字，压缩提取为 {compressed_chars} 字，减少约 {chars_saved} 字。")
    if tokens_saved and metrics.get("analysis_mode") != "full":
        prefix.append(f"按当前中文场景粗估，约减少 {tokens_saved} 个输入 tokens 消耗。")
    if prefix:
        data["summary"] = prefix + summary_items

    print(json.dumps(data, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
