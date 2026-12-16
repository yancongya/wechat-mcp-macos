"""Report period defaults and deterministic activity charts from one local message query."""
from datetime import datetime, timedelta
from date_range import at_day_start, current_logical_day, parse_day_start

PRESETS = ("auto", "daily", "weekly", "monthly")
CHARTS = ("auto", "bar", "heatmap", "line", "dashboard")

def period_defaults(preset, day_start, now=None):
    """Date-only ends are inclusive in date_range.resolve_date_range."""
    now = now or datetime.now()
    logical = current_logical_day(now, parse_day_start(day_start))
    if preset == "daily":
        return {"yesterday": True}
    if preset == "weekly":
        return {"start_value": str(logical - timedelta(days=7)),
                "end_value": str(logical - timedelta(days=1))}
    if preset == "monthly":
        last = logical.replace(day=1) - timedelta(days=1)
        return {"start_value": str(last.replace(day=1)), "end_value": str(last)}
    return {}

def logical_span(date_range):
    boundary = parse_day_start(date_range.day_start)
    first = current_logical_day(date_range.start, boundary)
    last = current_logical_day(date_range.end - timedelta(microseconds=1), boundary)
    return boundary, first, (last-first).days + 1

def select_chart(date_range, requested="auto"):
    _, _, days = logical_span(date_range)
    if requested in ("heatmap","dashboard") and days > 31:
        raise ValueError("日期 × 小时热力图最多 31 个逻辑日；请缩短范围，或选择 line / bar。")
    if requested != "auto":
        return requested
    return "bar" if days <= 1 else ("dashboard" if days <= 31 else "line")

def activity_payload(messages, date_range, requested="auto", truncated=False):
    boundary, first, days = logical_span(date_range)
    chart = select_chart(date_range, requested)
    hour_grid = chart in ("heatmap","dashboard") or days == 1
    labels = [(datetime.combine(first,boundary)+timedelta(hours=i)).strftime("%H:%M") for i in range(24)]
    starts = [at_day_start(first+timedelta(days=i),boundary) for i in range(days)]
    matrix = [] if not hour_grid else [
        [0 if start+timedelta(hours=i)<date_range.end and start+timedelta(hours=i+1)>date_range.start else None
         for i in range(24)] for start in starts]
    counts = [0]*days
    for item in messages:
        ts = item.get("timestamp")
        if ts is None:
            continue
        moment = datetime.fromtimestamp(ts)
        if not date_range.start <= moment < date_range.end:
            continue
        row = (current_logical_day(moment,boundary)-first).days
        counts[row] += 1
        if hour_grid:
            col = int((moment-starts[row]).total_seconds()//3600)
            matrix[row][col] += 1
    if days == 1 and chart not in ("heatmap","dashboard"):
        series = [{"label":label,"hour":label,"count":n or 0,"in_range":n is not None}
                  for label,n in zip(labels,matrix[0])]
        granularity = "hour"
    else:
        series = [{"label":f"{day:%m-%d}","date":f"{day:%Y-%m-%d}","count":n}
                  for day,n in zip(starts,counts)]
        granularity = "day"
    data = {"activity":series,"activity_granularity":granularity,"activity_chart":chart,
            "activity_truncated":bool(truncated),"activity_day_start":date_range.day_start}
    if chart in ("heatmap","dashboard"):
        data["activity_heatmap"] = {"days":[r["label"] for r in series],"hours":labels,
                                    "rows":matrix,"totals":counts}
    return data
