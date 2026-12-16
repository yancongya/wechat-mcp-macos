#!/usr/bin/env python3
"""
群聊日报长图生成器 - 纸张纹理版
将 AI 总结的结构化内容渲染为精美长图，用于分享。

用法：
  # 交互式（输入 JSON）
  python3 summary_img.py --input /tmp/summary.json --output /tmp/summary.png

  # 管道输入
  python3 summary_img.py --output /tmp/summary.png << 'EOF'
  {"header": {...}, "topics": [...]}
  EOF

输入 JSON 格式见 --schema。
"""

import argparse
import json
import sys
import os
import hashlib
import sqlite3
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont, ImageFilter
except ImportError:
    print("需要安装 Pillow: pip3 install Pillow --break-system-packages", file=sys.stderr)
    sys.exit(1)

# ── 配置 ──

BASE_W = 780
BASE_PAD = 40
BASE_CONTENT_W = BASE_W - 2 * BASE_PAD - 24

# 纸张纹理风格颜色
BG_PAPER = (245, 240, 232)        # 米黄色纸张背景
CARD_PAPER = (252, 250, 245)      # 卡片纸张色
C_TITLE = (45, 35, 25)            # 深棕色标题
C_BODY = (60, 50, 40)             # 正文深棕
C_BODY_LIGHT = (100, 90, 80)      # 浅棕色正文
C_META = (120, 110, 100)          # 元信息灰棕
C_DIV = (200, 190, 175)           # 分隔线
C_QUOTE_BG = (240, 235, 225)      # 引用背景
ACCENT = [
    (180, 83, 9),    # 棕红
    (34, 120, 85),   # 墨绿
    (59, 100, 145),  # 蓝灰
    (160, 80, 50),   # 赭石
    (100, 70, 120),  # 紫灰
]

# 字体（macOS 兼容）
FONT_PATHS = [
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Supplemental/STHeiti Medium.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
]


def get_font(size):
    for p in FONT_PATHS:
        try:
            return ImageFont.truetype(p, size, index=0)
        except Exception:
            continue
    return ImageFont.load_default()


def wrap_text(text, f, max_w):
    """中文友好的自动换行"""
    lines = []
    for para in text.split('\n'):
        if not para:
            lines.append('')
            continue
        cur = ''
        for ch in para:
            t = cur + ch
            if f.getbbox(t)[2] > max_w:
                lines.append(cur)
                cur = ch
            else:
                cur = t
        if cur:
            lines.append(cur)
    return lines


def create_paper_texture(w, h):
    """创建纸张纹理背景"""
    import random
    img = Image.new('RGB', (w, h), BG_PAPER)
    draw = ImageDraw.Draw(img)
    
    # 添加纸张纹理噪点
    random.seed(42)  # 固定种子保证一致性
    for _ in range(w * h // 8):
        x = random.randint(0, w - 1)
        y = random.randint(0, h - 1)
        # 随机颜色偏移
        r = BG_PAPER[0] + random.randint(-8, 8)
        g = BG_PAPER[1] + random.randint(-8, 8)
        b = BG_PAPER[2] + random.randint(-8, 8)
        draw.point((x, y), fill=(r, g, b))
    
    # 添加轻微的纹理线条
    for i in range(0, h, 3):
        offset = random.randint(-2, 2)
        draw.line([(0, i + offset), (w, i + offset)], fill=(0, 0, 0, 3), width=1)
    
    return img


def create_card_texture(w, h):
    """创建卡片纸张纹理"""
    import random
    img = Image.new('RGB', (w, h), CARD_PAPER)
    draw = ImageDraw.Draw(img)
    
    # 添加卡片纹理
    random.seed(123)
    for _ in range(w * h // 12):
        x = random.randint(0, w - 1)
        y = random.randint(0, h - 1)
        r = CARD_PAPER[0] + random.randint(-5, 5)
        g = CARD_PAPER[1] + random.randint(-5, 5)
        b = CARD_PAPER[2] + random.randint(-5, 5)
        draw.point((x, y), fill=(r, g, b))
    
    return img


def load_avatar(username, db_dir, keys, size=48, display_name_to_username=None):
    """加载用户头像"""
    try:
        head_enc = os.path.join(db_dir, 'head_image/head_image.db')
        if not os.path.exists(head_enc):
            return None
            
        head_key = bytes.fromhex(keys['head_image/head_image.db']['enc_key'])
        head_tmp = '/tmp/head_image_avatar.db'
        
        # 简化解密（假设已解密或使用缓存）
        if not os.path.exists(head_tmp):
            from crypto.decrypt import full_decrypt, decrypt_wal
            full_decrypt(head_enc, head_tmp, head_key)
            wal = head_enc + '-wal'
            if os.path.exists(wal):
                decrypt_wal(wal, head_tmp, head_key)
        
        # 如果传入了显示名到用户名的映射，尝试转换
        actual_username = username
        if display_name_to_username and username in display_name_to_username:
            actual_username = display_name_to_username[username]
        
        conn = sqlite3.connect(head_tmp)
        c = conn.cursor()
        c.execute("SELECT image_buffer FROM head_image WHERE username=?", (actual_username,))
        row = c.fetchone()
        conn.close()
        
        if row and row[0]:
            # 保存为临时文件
            import tempfile
            with tempfile.NamedTemporaryFile(suffix='.jpg', delete=False) as f:
                f.write(row[0])
                tmp_path = f.name
            
            # 加载并调整大小
            avatar = Image.open(tmp_path)
            avatar = avatar.resize((size, size), Image.LANCZOS)
            
            # 创建圆形遮罩
            mask = Image.new('L', (size, size), 0)
            mask_draw = ImageDraw.Draw(mask)
            mask_draw.ellipse([0, 0, size - 1, size - 1], fill=255)
            
            # 应用圆形遮罩
            result = Image.new('RGBA', (size, size), (0, 0, 0, 0))
            result.paste(avatar, mask=mask)
            
            # 清理临时文件
            os.unlink(tmp_path)
            
            return result
    except Exception as e:
        pass
    
    return None


def draw_avatar_placeholder(draw, x, y, size, name, color):
    """绘制头像占位符（首字母）"""
    # 圆形背景
    draw.ellipse([x, y, x + size, y + size], fill=color)
    
    # 首字母
    font = get_font(size // 2)
    first_char = name[0] if name else '?'
    bbox = font.getbbox(first_char)
    char_w = bbox[2] - bbox[0]
    char_h = bbox[3] - bbox[1]
    draw.text((x + (size - char_w) // 2, y + (size - char_h) // 2 - 2), 
              first_char, fill=(255, 255, 255), font=font)


# ── JSON Schema ──

SCHEMA = """{
  "header": {
    "title": "群名称",
    "date": "2026-05-29",
    "stats": "23 人参与 · 206 条消息 · 文本 151 · 图片 27",
    "hot_word": "强的可怕"
  },
  "summary": [
    "一句话总结第一条",
    "一句话总结第二条",
    "一句话总结第三条"
  ],
  "report_meta": {
    "message_count": 763,
    "sender_count": 40,
    "text_count": 561,
    "raw_chars": 26034,
    "compressed_chars": 2049,
    "chars_saved": 23985,
    "estimated_tokens_saved": 21805,
    "compression_ratio": 7.9
  },
  "activity": [
    {"hour": "10", "count": 20},
    {"hour": "11", "count": 100}
  ],
  "top_speakers": [
    {"name": "群友A", "avatar_name": "真实昵称", "count": 73}
  ],
  "keyword_tags": ["blender", "qwen", "Codex"],
  "topics": [
    {
      "title": "话题标题",
      "time": "10:00 - 11:00",
      "summary": "一句话摘要",
      "detail": "详细分析段落，可以多段用换行分隔。",
      "quotes": [
        {
          "name": "群友A",
          "avatar_name": "真实昵称",
          "content": "引用内容"
        },
        {
          "name": "群友B",
          "avatar_username": "wxid_xxx",
          "content": "引用内容2"
        }
      ]
    }
  ]
}"""


def normalize_quote(quote):
    """兼容旧版 [name, content] 和新版对象格式。"""
    if isinstance(quote, dict):
        name = quote.get("name") or quote.get("display_name") or quote.get("speaker") or "群友"
        content = quote.get("content") or quote.get("text") or quote.get("quote") or ""
        avatar_key = quote.get("avatar_username") or quote.get("avatar_name") or quote.get("avatar") or name
        return name, content, avatar_key

    if isinstance(quote, (list, tuple)) and len(quote) >= 2:
        name = quote[0] or "群友"
        content = quote[1] or ""
        avatar_key = quote[2] if len(quote) >= 3 and quote[2] else name
        return name, content, avatar_key

    return "群友", str(quote), "群友"


# ── 渲染 ──

def calc_topic_height(topic, f_body, f_quote, f_name, content_w, s, avatars_enabled):
    """计算话题高度"""
    h = int(28 * s)
    h += int(20 * s)
    h += int(4 * s)
    detail_lines = wrap_text(topic["detail"], f_body, content_w - int(16 * s))
    h += len(detail_lines) * int(18 * s)
    h += int(10 * s)
    
    avatar_size = int(32 * s) if avatars_enabled else 0
    
    for quote in topic.get("quotes", []):
        name, q, _avatar_key = normalize_quote(quote)
        h += int(18 * s)
        ql = wrap_text(q, f_quote, content_w - int(60 * s) - avatar_size)
        h += len(ql) * int(16 * s)
        h += int(8 * s)
    h += int(16 * s)
    return h


def calc_summary_height(summary_items, f_summary, content_w, s):
    """计算省流版高度"""
    h = int(24 * s)  # 标题
    h += int(8 * s)   # 间隔
    for item in summary_items:
        lines = wrap_text(item, f_summary, content_w - int(20 * s))
        h += len(lines) * int(16 * s)
        h += int(6 * s)  # 行间距
    h += int(8 * s)  # 底部间隔
    return h


def activity_ribbon(width, height, counts, scale):
    """Smoothly shade between date centers; fade both edges instead of drawing cells."""
    ribbon = Image.new("RGBA", (width, height))
    if not counts or width < 1 or height < 1:
        return ribbon
    low, high = (220, 194, 163), (112, 45, 30)
    peak = max(counts) or 1
    stops = [(n / peak) ** .65 for n in counts]
    def smooth(t):
        t = max(0, min(1, t))
        return t*t*(3-2*t)
    pixels=[]
    for y in range(height):
        edge_y = min(y + .5, height - y - .5)
        ay = smooth(edge_y / max(2,3*scale))
        for x in range(width):
            t=max(0,min(len(stops)-1,(x+.5)*len(stops)/width-.5))
            left=int(t); frac=smooth(t-left)
            amount=stops[left]+(stops[min(len(stops)-1,left+1)]-stops[left])*frac
            rgb=tuple(round(a+(b-a)*amount) for a,b in zip(low,high))
            ax=smooth(min(x+.5,width-x-.5)/max(2,7*scale))
            pixels.append((*rgb,round(255*ax*ay)))
    ribbon.putdata(pixels)
    return ribbon


def calc_dashboard_height(report_meta, activity, top_speakers, keyword_tags, s):
    if not (activity or top_speakers or keyword_tags):
        return 0
    heatmap = report_meta.get("activity_heatmap")
    chart = report_meta.get("activity_chart")
    rows = len(heatmap["rows"]) if heatmap else 0
    row_height = 14 if rows > 14 else 18
    h = int((110 + row_height*rows if heatmap else 86) * s)
    if chart in ("dashboard","line") and report_meta.get("activity_granularity") == "day":
        h += int((155 if heatmap else 32)*s)
    if report_meta.get("activity_truncated"):
        h += int(18 * s)
    if top_speakers:
        rows = (len(top_speakers) + 2) // 3
        h += rows * int(44 * s)
    if keyword_tags:
        rows = (len(keyword_tags) + 3) // 4
        h += rows * int(24 * s)
    h += int(18 * s)
    return h


def draw_dashboard(img, draw, cy, W, PAD, s, report_meta, activity, top_speakers, keyword_tags, avatars_enabled, db_dir, keys, display_name_to_username):
    if not (activity or top_speakers or keyword_tags):
        return cy
    f_sec = get_font(int(16 * s))
    f_body = get_font(int(12 * s))
    f_meta = get_font(int(11 * s))
    f_small = get_font(int(10 * s))

    if report_meta.get("activity_truncated"):
        draw.text((PAD,cy), "只显示本次采样；消息达到读取上限，计数不是完整总量。", fill=ACCENT[0], font=f_meta)
        cy += int(18*s)
    heatmap = report_meta.get("activity_heatmap")
    combined = bool(heatmap and report_meta.get("activity_chart") == "dashboard" and activity)
    default_pad = PAD
    if combined:
        row_h_units = 14 if len(heatmap["rows"]) > 14 else 18
        panel_bottom = cy + int((246 + row_h_units * len(heatmap["rows"]))*s)
        draw.rounded_rectangle((PAD,cy,W-PAD,panel_bottom),radius=int(12*s),fill=(250,245,236),outline=C_DIV,width=max(1,s))
        PAD += int(16*s)
        cy += int(12*s)
    if activity and (not heatmap or report_meta.get("activity_chart") == "dashboard"):
        granularity = report_meta.get("activity_granularity", "hour")
        day_strip = granularity == "day" and report_meta.get("activity_chart") in ("dashboard","line")
        section_title = "每日热度" if granularity == "day" else "分时消息量"
        chart_title = "消息数" if combined else ("每日消息量" if granularity == "day" else "时间段热度")
        if not combined:
            draw.text((PAD, cy), section_title, fill=C_TITLE, font=f_sec)
            cy += int(22 * s)
        chart_h = int(64 * s)
        chart_x = PAD
        chart_y = cy
        chart_w = W - 2 * PAD
        if not combined:
            draw.rounded_rectangle([chart_x, chart_y, chart_x + chart_w, chart_y + chart_h], radius=int(8 * s), fill=C_QUOTE_BG)
        counts = [a.get('count', 0) for a in activity]
        max_count = max(counts) if counts else 1
        points = []
        inner_pad = int(10 * s)
        denominator = max(len(activity) - 1, 1)
        slot_w = (chart_w-inner_pad*2)/max(1,len(activity))
        def x_for(idx):
            if day_strip:
                return chart_x+inner_pad+(idx+.5)*slot_w
            return chart_x+inner_pad+idx*((chart_w-inner_pad*2)/denominator)
        for idx, item in enumerate(activity):
            x = x_for(idx)
            plot_top = int(21*s) if day_strip else inner_pad
            y = chart_y + chart_h - inner_pad - ((item.get('count', 0) / max_count) * (chart_h - inner_pad - plot_top) if max_count else 0)
            points.append((x, y))
        if report_meta.get("activity_chart") == "bar":
            baseline = chart_y+chart_h-inner_pad
            width = min(int(14*s),max(s,int((chart_w-2*inner_pad)/max(len(points),1)*.55)))
            for item,(px,py) in zip(activity,points):
                if item.get("in_range",True) and item.get("count",0)>0:
                    draw.rounded_rectangle((px-width/2,py,px+width/2,baseline),radius=min(s,width//2),fill=ACCENT[1])
        else:
            # Do not connect unobserved slots in partial-day reports.
            for i in range(1,len(points)):
                if activity[i-1].get("in_range",True) and activity[i].get("in_range",True):
                    draw.line(points[i-1:i+1],fill=ACCENT[1],width=max(2,s))
            marker_step = 1 if len(points)<=10 else max(1,len(points)//6)
            for i in range(0,len(points),marker_step):
                if activity[i].get("in_range",True):
                    px,py=points[i]
                    draw.ellipse((px-2*s,py-2*s,px+2*s,py+2*s),fill=ACCENT[1])
        draw.text((chart_x + int(10 * s), chart_y + int(6 * s)), chart_title, fill=C_TITLE, font=f_meta)
        label_y = chart_y+chart_h-int(14*s)
        if day_strip and not combined:
            strip_y=chart_y+chart_h+int(6*s)
            bar=activity_ribbon(chart_w-2*inner_pad,int(10*s),counts,s)
            img.paste(bar,(chart_x+inner_pad,strip_y),bar)
            label_y=strip_y+int(13*s)
        tick_count = min(len(activity), 7)
        tick_indices = sorted({round(i * (len(activity) - 1) / max(tick_count - 1, 1)) for i in range(tick_count)})
        for tick in tick_indices:
            item = activity[tick]
            label = str(item.get('label') or item.get('date') or item.get('hour') or tick)
            tx = x_for(tick)
            label_w = f_small.getbbox(label)[2]
            draw.text((tx - label_w / 2, label_y), label, fill=C_META, font=f_small)
        cy += chart_h + int((12 if combined else (35 if day_strip else 14)) * s)

    if heatmap:
        draw.text((PAD, cy), "群聊热力图｜日期 × 小时" if report_meta.get("is_group",True) else "对话热力图｜日期 × 小时", fill=C_TITLE, font=f_sec)
        cy += int(23*s)
        boundary=report_meta.get("activity_day_start","04:00")
        draw.text((PAD,cy), f"每格为 1 小时的消息数，从 {boundary} 起算；空白为区间外，右侧为当天合计", fill=C_META,font=f_meta)
        cy += int(22*s)
        left=PAD+int(54*s)
        unit=(W-2*PAD-int(101*s))/24
        row_h=int((14 if len(heatmap["rows"])>14 else 18)*s)
        palette=[(238,230,219),(232,202,160),(215,157,99),(188,107,60),(151,72,43),(107,43,29)]
        thresholds=[1,5,15,40,80]
        hi=max((n for row in heatmap["rows"] for n in row if n is not None),default=0)
        for k,label in enumerate(heatmap["hours"]):
            if k%3==0 or k==23:
                draw.text((left+unit*(k+.5)-f_small.getbbox(label)[2]/2,cy),label,fill=C_META,font=f_small)
        draw.text((W-PAD-int(35*s),cy),"合计",fill=C_META,font=f_small)
        cy += int(16*s)
        for di,(day,row,total) in enumerate(zip(heatmap["days"],heatmap["rows"],heatmap["totals"])):
            y=cy+di*row_h
            draw.text((PAD+int(2*s),y+int(2*s)),day,fill=C_META,font=f_meta)
            for k,n in enumerate(row):
                if n is None:
                    continue
                a=left+k*unit; color=palette[sum(n>=v for v in thresholds)]
                draw.rounded_rectangle((round(a),y,round(a+unit)-int(2*s),y+row_h-int(3*s)),radius=int(2*s),fill=color)
                if n==hi and n:
                    lab=str(n); ink=(255,255,255) if n>=15 else C_TITLE
                    if f_small.getbbox(lab)[2] < unit-int(2*s):
                        draw.text((a+(unit-f_small.getbbox(lab)[2])/2,y+int(1*s)),lab,fill=ink,font=f_small)
            draw.text((W-PAD-int(35*s),y+int(2*s)),str(total),fill=C_TITLE,font=f_meta)
        cy += len(heatmap["rows"])*row_h+int(10*s)
        x=PAD
        for k,label in enumerate(("0","1–4","5–14","15–39","40–79","80+")):
            draw.rounded_rectangle((x,cy,x+int(11*s),cy+int(11*s)),radius=int(2*s),fill=palette[k])
            draw.text((x+int(15*s),cy),label,fill=C_META,font=f_small)
            x += int(42*s)+f_small.getbbox(label)[2]
        cy += int(26*s)
    if combined:
        draw.text((PAD,cy), "本期日活跃度  ·  色深表示消息更多", fill=C_META,font=f_meta)
        strip_y=cy+int(15*s)
        bar=activity_ribbon(chart_w-2*inner_pad,int(12*s),counts,s)
        img.paste(bar,(chart_x+inner_pad,strip_y),bar)
        labels=sorted({round(i*(len(activity)-1)/max(min(len(activity),7)-1,1)) for i in range(min(len(activity),7))})
        for k in labels:
            label=activity[k]["label"]
            tw=f_small.getbbox(label)[2]
            draw.text((x_for(k)-tw/2,strip_y+int(16*s)),label,fill=C_META,font=f_small)
        PAD=default_pad
        cy=panel_bottom+int(15*s)

    if top_speakers:
        participant_label = "🙋 活跃群友" if report_meta.get("is_group", True) else "🙋 对话参与者"
        draw.text((PAD, cy), participant_label, fill=C_TITLE, font=f_meta)
        cy += int(18 * s)
        avatar_size = int(26 * s)
        col_w = int((W - 2 * PAD) / 3)
        for idx, sp in enumerate(top_speakers):
            row = idx // 3
            col = idx % 3
            x = PAD + col * col_w
            y = cy + row * int(44 * s)
            name = sp.get('name', '群友')
            avatar_key = sp.get('avatar_username') or sp.get('avatar_name') or name
            if avatars_enabled:
                avatar = load_avatar(avatar_key, db_dir, keys, avatar_size, display_name_to_username)
                if avatar:
                    img.paste(avatar, (x, y), avatar)
                else:
                    draw_avatar_placeholder(draw, x, y, avatar_size, name, ACCENT[idx % len(ACCENT)])
            else:
                draw_avatar_placeholder(draw, x, y, avatar_size, name, ACCENT[idx % len(ACCENT)])
            draw.text((x + avatar_size + int(6 * s), y), name[:8], fill=C_TITLE, font=f_body)
            draw.text((x + avatar_size + int(6 * s), y + int(14 * s)), f"{sp.get('count', 0)} 条", fill=C_META, font=f_small)
        cy += ((len(top_speakers) + 2) // 3) * int(44 * s)

    if keyword_tags:
        draw.text((PAD, cy), "🏷️ 关键词", fill=C_TITLE, font=f_meta)
        cy += int(18 * s)
        x = PAD
        row_h = int(22 * s)
        max_x = W - PAD
        for idx, tag in enumerate(keyword_tags):
            tag_text = str(tag)
            tag_w = f_meta.getbbox(tag_text)[2] + int(20 * s)
            if x + tag_w > max_x:
                x = PAD
                cy += row_h
            color = ACCENT[idx % len(ACCENT)]
            draw.rounded_rectangle([x, cy, x + tag_w, cy + int(18 * s)], radius=int(8 * s), fill=(color[0], color[1], color[2]))
            draw.text((x + int(10 * s), cy + int(3 * s)), tag_text, fill=(255, 255, 255), font=f_small)
            x += tag_w + int(8 * s)
        cy += row_h

    cy += int(10 * s)
    draw.line([(PAD + int(24 * s), cy), (W - PAD - int(24 * s), cy)], fill=C_DIV, width=s)
    cy += int(16 * s)
    return cy


def render(data, output_path, scale=2, db_dir=None, keys=None):
    """scale: 缩放倍数，2=2x 高清"""
    import random
    
    s = scale
    W = BASE_W * s
    PAD = BASE_PAD * s
    CONTENT_W = BASE_CONTENT_W * s

    f_title = get_font(int(22 * s))
    f_meta = get_font(int(13 * s))
    f_sec = get_font(int(16 * s))
    f_body = get_font(int(13 * s))
    f_quote = get_font(int(12 * s))
    f_name = get_font(int(12 * s))
    f_footer = get_font(int(11 * s))
    f_tag = get_font(int(11 * s))

    header = data["header"]
    topics = data["topics"]
    report_meta = data.get("report_meta", {})
    activity = data.get("activity", [])
    top_speakers = data.get("top_speakers", [])
    keyword_tags = data.get("keyword_tags", [])

    # 构建显示名到用户名的映射（用于头像查找）
    display_name_to_username = {}
    if db_dir and keys:
        try:
            contact_enc = os.path.join(db_dir, 'contact/contact.db')
            contact_key = bytes.fromhex(keys['contact/contact.db']['enc_key'])
            contact_tmp = '/tmp/contact_avatar_map.db'
            
            if not os.path.exists(contact_tmp):
                from crypto.decrypt import full_decrypt, decrypt_wal
                full_decrypt(contact_enc, contact_tmp, contact_key)
                wal = contact_enc + '-wal'
                if os.path.exists(wal):
                    decrypt_wal(wal, contact_tmp, contact_key)
            
            import sqlite3
            conn = sqlite3.connect(contact_tmp)
            c = conn.cursor()
            c.execute("SELECT username, nick_name, remark FROM contact")
            for r in c.fetchall():
                username, nick_name, remark = r
                display_name = remark if remark else (nick_name if nick_name else username)
                if display_name and display_name != username:
                    display_name_to_username[display_name] = username
            conn.close()
        except Exception:
            pass

    # 计算高度（带 50% 安全余量，防止预计算偏差导致内容写出画布）
    avatars_enabled = db_dir is not None and keys is not None
    H = int(60 * s)
    H += int(32 * s) + int(8 * s) + int(20 * s) + int(24 * s) + int(16 * s)
    
    # 省流版高度
    summary_items = data.get("summary", [])
    if summary_items:
        f_summary = get_font(int(12 * s))
        H += calc_summary_height(summary_items, f_summary, CONTENT_W, s)
        H += int(8 * s)  # 额外间隔

    H += calc_dashboard_height(report_meta, activity, top_speakers, keyword_tags, s)
    
    for t in topics:
        H += calc_topic_height(t, f_body, f_quote, f_name, CONTENT_W, s, avatars_enabled)
    H += int(50 * s)
    # 安全余量：2x，防止预计算偏差导致内容画出画布
    H = int(H * 2)

    # 创建纸张纹理背景
    img = create_paper_texture(W, H)
    draw = ImageDraw.Draw(img)

    y = 20
    
    # 创建卡片纹理
    card_img = create_card_texture(W - 40, H - 40)
    card_mask = Image.new('L', (W - 40, H - 40), 0)
    card_draw = ImageDraw.Draw(card_mask)
    card_draw.rounded_rectangle([0, 0, W - 41, H - 41], radius=16, fill=255)
    
    # 粘贴卡片
    img.paste(card_img, (20, y), card_mask)
    
    cy = y + int(36 * s)

    # 标题
    t = header["title"]
    bb = f_title.getbbox(t)
    title_w = bb[2] - bb[0]
    
    # 标题装饰线
    draw.rounded_rectangle([(W - title_w - int(24 * s)) // 2, cy - int(2 * s), 
                           (W + title_w + int(24 * s)) // 2, cy + int(4 * s)], 
                          radius=int(2 * s), fill=ACCENT[0])
    
    draw.text(((W - title_w) // 2, cy + int(8 * s)), t, fill=C_TITLE, font=f_title)
    cy += int(40 * s)

    # 日期和统计
    m = f"📅 {header['date']}  ·  {header['stats']}"
    bb = f_meta.getbbox(m)
    draw.text(((W - (bb[2] - bb[0])) // 2, cy), m, fill=C_META, font=f_meta)
    cy += int(20 * s)

    if report_meta:
        reduced_pct = round(100 - float(report_meta.get('compression_ratio', 0)), 1)
        raw_chars = report_meta.get('raw_chars', 0)
        compressed_chars = report_meta.get('compressed_chars', 0)
        meta2 = f"原始文本 {raw_chars} 字 → 压缩 {compressed_chars} 字  ·  约减少 {reduced_pct}% 的 tokens"
        bb2 = f_meta.getbbox(meta2)
        draw.text(((W - (bb2[2] - bb2[0])) // 2, cy), meta2, fill=C_BODY_LIGHT, font=f_meta)
        cy += int(18 * s)

    # 热词标签
    hw = f"🔥 热词：{header['hot_word']}"
    bb = f_tag.getbbox(hw)
    hw_w = bb[2] - bb[0] + int(20 * s)
    
    # 标签阴影
    draw.rounded_rectangle([(W - hw_w) // 2 + 1, cy + 1, (W + hw_w) // 2 + 1, cy + int(22 * s) + 1],
                           radius=int(8 * s), fill=(0, 0, 0, 8))
    draw.rounded_rectangle([(W - hw_w) // 2, cy, (W + hw_w) // 2, cy + int(22 * s)],
                           radius=int(8 * s), fill=(239, 68, 68))
    draw.text(((W - (bb[2] - bb[0])) // 2, cy + int(4 * s)), hw, fill=(255, 255, 255), font=f_tag)
    cy += int(34 * s)

    # 分隔线
    draw.line([(PAD + int(24 * s), cy), (W - PAD - int(24 * s), cy)], fill=C_DIV, width=s)
    cy += int(16 * s)

    cy = draw_dashboard(img, draw, cy, W, PAD, s, report_meta, activity, top_speakers, keyword_tags, avatars_enabled, db_dir, keys, display_name_to_username)

    # 省流版
    if summary_items:
        # 省流版标题
        draw.rounded_rectangle([PAD, cy, PAD + int(4 * s), cy + int(18 * s)],
                               radius=int(2 * s), fill=ACCENT[1])
        draw.text((PAD + int(10 * s), cy), "📌 省流版", fill=C_TITLE, font=f_sec)
        cy += int(24 * s)
        
        # 省流版内容（过滤掉压缩技术指标行）
        for item in summary_items:
            if item.startswith("原始文本约") or "tokens 消耗" in item or item.startswith("按当前中文场景"):
                continue
            # 圆点
            draw.ellipse([PAD + int(10 * s), cy + int(6 * s), 
                         PAD + int(14 * s), cy + int(10 * s)], fill=C_META)
            
            for line in wrap_text(item, f_summary, CONTENT_W - int(20 * s)):
                draw.text((PAD + int(20 * s), cy), line, fill=C_BODY, font=f_summary)
                cy += int(16 * s)
            cy += int(6 * s)
        
        cy += int(8 * s)
        draw.line([(PAD + int(24 * s), cy), (W - PAD - int(24 * s), cy)], fill=C_DIV, width=s)
        cy += int(16 * s)

    # 话题
    avatar_size = int(32 * s) if avatars_enabled else 0
    
    for si, topic in enumerate(topics):
        color = ACCENT[si % len(ACCENT)]

        # 编号徽章
        nt = str(si + 1)
        badge = int(22 * s)
        
        # 徽章阴影
        draw.rounded_rectangle([PAD + 1, cy + 1, PAD + badge + 1, cy + badge + 1], 
                               radius=int(6 * s), fill=(0, 0, 0, 8))
        draw.rounded_rectangle([PAD, cy, PAD + badge, cy + badge], radius=int(6 * s), fill=color)
        
        nb = f_name.getbbox(nt)
        draw.text((PAD + (badge - (nb[2] - nb[0])) // 2,
                   cy + (badge - (nb[3] - nb[1])) // 2 - s),
                  nt, fill=(255, 255, 255), font=f_name)

        # 话题标题
        draw.text((PAD + int(30 * s), cy + s), topic["title"], fill=C_TITLE, font=f_sec)

        # 时间标签
        tw = f_sec.getbbox(topic["title"])[2]
        draw.text((PAD + int(30 * s) + tw + int(10 * s), cy + int(5 * s)), topic["time"], fill=C_META, font=f_tag)
        cy += int(28 * s)

        # 一句话摘要
        draw.text((PAD + int(30 * s), cy), topic["summary"], fill=color, font=f_body)
        cy += int(20 * s)

        # 详细分析
        cy += int(4 * s)
        for line in wrap_text(topic["detail"], f_body, CONTENT_W - int(16 * s)):
            draw.text((PAD + int(30 * s), cy), line, fill=C_BODY, font=f_body)
            cy += int(18 * s)
        cy += int(8 * s)

        # 关键引用
        for quote in topic.get("quotes", []):
            name, q, avatar_key = normalize_quote(quote)

            # 引用条背景
            draw.rounded_rectangle([PAD + int(30 * s), cy, W - PAD - int(24 * s), cy + int(20 * s)],
                                   radius=int(4 * s), fill=C_QUOTE_BG)
            
            # 头像
            if avatars_enabled:
                avatar = load_avatar(avatar_key, db_dir, keys, avatar_size, display_name_to_username)
                if avatar:
                    img.paste(avatar, (PAD + int(30 * s), cy), avatar)
                else:
                    draw_avatar_placeholder(draw, PAD + int(30 * s), cy, avatar_size, name, color)
                text_x = PAD + int(30 * s) + avatar_size + int(8 * s)
            else:
                draw.rounded_rectangle([PAD + int(30 * s), cy, PAD + int(34 * s), cy + int(16 * s)],
                                       radius=2, fill=C_DIV)
                text_x = PAD + int(42 * s)
            
            draw.text((text_x, cy + int(2 * s)), name, fill=color, font=f_name)
            cy += int(20 * s)
            
            for line in wrap_text(q, f_quote, CONTENT_W - int(60 * s) - avatar_size):
                draw.text((text_x, cy), line, fill=C_BODY_LIGHT, font=f_quote)
                cy += int(16 * s)
            cy += int(8 * s)

        # 分隔线
        if si < len(topics) - 1:
            cy += int(4 * s)
            draw.line([(PAD + int(30 * s), cy), (W - PAD - int(24 * s), cy)], fill=C_DIV, width=s)
            cy += int(12 * s)

    # 底部
    cy += int(8 * s)
    draw.line([(PAD + int(24 * s), cy), (W - PAD - int(24 * s), cy)], fill=C_DIV, width=s)
    cy += int(14 * s)
    
    footer = "烟囱鸭 · 群聊日报自动生成"
    bb = f_footer.getbbox(footer)
    footer_w = bb[2] - bb[0]
    
    # 底部装饰
    draw.rounded_rectangle([(W - footer_w - int(16 * s)) // 2, cy - int(4 * s), 
                           (W + footer_w + int(16 * s)) // 2, cy + int(18 * s)], 
                          radius=int(8 * s), fill=C_QUOTE_BG)
    draw.text(((W - footer_w) // 2, cy), footer, fill=C_META, font=f_footer)

    # 根据实际内容计算最终高度（基于底部装饰位置 + 留白）
    padding = int(20 * s)
    final_h = cy + padding
    if final_h > H:
        # 如果超出画布，需要扩展
        import random
        new_img = Image.new('RGB', (W, final_h), BG_PAPER)
        new_img.paste(img, (0, 0))
        random.seed(42)
        new_draw = ImageDraw.Draw(new_img)
        for _ in range((final_h - H) * W // 8):
            x = random.randint(0, W - 1)
            y = random.randint(H, final_h - 1)
            r = BG_PAPER[0] + random.randint(-8, 8)
            g = BG_PAPER[1] + random.randint(-8, 8)
            b = BG_PAPER[2] + random.randint(-8, 8)
            new_draw.point((x, y), fill=(r, g, b))
        img = new_img
    elif final_h < H:
        # 裁剪掉多余空白
        img = img.crop((0, 0, W, final_h))

    img.save(output_path, "PNG")
    return f"{output_path} ({W}x{final_h})"


# ── 入口 ──

def main():
    parser = argparse.ArgumentParser(description="群聊日报长图生成器 - 纸张纹理版")
    parser.add_argument("--input", "-i", help="输入 JSON 文件路径")
    parser.add_argument("--output", "-o", default="/tmp/group-summary.png", help="输出图片路径")
    parser.add_argument("--scale", "-s", type=int, default=2, help="缩放倍数，默认 2（2x 高清）")
    parser.add_argument("--schema", action="store_true", help="输出 JSON schema")
    parser.add_argument("--no-avatars", action="store_true", help="不显示头像")
    args = parser.parse_args()

    if args.schema:
        print(SCHEMA)
        return

    if args.input:
        with open(args.input) as f:
            data = json.load(f)
    else:
        data = json.load(sys.stdin)

    # 尝试加载数据库配置
    db_dir = None
    keys = None
    
    if not args.no_avatars:
        try:
            # 尝试从当前目录加载
            sys.path.insert(0, os.getcwd())
            from crypto.config import load_config
            cfg, keys_file = load_config()
            db_dir = cfg['db_dir']
            with open(keys_file) as f:
                keys = json.load(f)
        except Exception:
            pass

    result = render(data, args.output, scale=args.scale, db_dir=db_dir, keys=keys)
    print(f"Saved: {result}")


if __name__ == "__main__":
    main()
