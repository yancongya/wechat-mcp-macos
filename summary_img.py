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
from contextlib import closing
from io import BytesIO
from tempfile import TemporaryDirectory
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
REPOSITORY_URL = "https://github.com/yancongya/wechat-mcp-macos"
REPOSITORY_QR = Path(__file__).resolve().parent / "assets" / "wechat-mcp-repository-qr.png"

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


class PrivateAvatars:
    """An isolated local avatar snapshot; never resolve by display name."""
    def __init__(self, connection):
        self.connection = connection
        self.cache = {}
        self.drawn = 0
        self.missing = {"no_identity": 0, "not_cached": 0, "unreadable": 0}

    @property
    def expected(self):
        return self.drawn + sum(self.missing.values())

    def __call__(self, username, size):
        if not username:
            self.missing["no_identity"] += 1
            return None
        key = (username, size)
        if key not in self.cache:
            row = self.connection.execute("SELECT image_buffer FROM head_image WHERE username=?", (username,)).fetchone()
            if not row or not row[0]:
                self.cache[key] = (None, "not_cached")
            else:
                try:
                    with Image.open(BytesIO(row[0])) as im:
                        icon = im.convert("RGB").resize((size,size), Image.Resampling.LANCZOS)
                    mask = Image.new("L",(size,size))
                    ImageDraw.Draw(mask).ellipse((0,0,size-1,size-1),fill=255)
                    icon.putalpha(mask)
                    self.cache[key] = (icon,None)
                except (OSError, ValueError, Image.DecompressionBombError):
                    self.cache[key] = (None,"unreadable")
        icon, error = self.cache[key]
        if error:
            self.missing[error] += 1
        else:
            self.drawn += 1
        return icon


def open_private_avatar_store(root, source_account):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from wechat_mcp_macos.config import load_config
    from wechat_mcp_macos.key_extractor import get_cached_keys
    from crypto.decrypt import full_decrypt, decrypt_wal
    account_dir = Path(load_config()["db_dir"]).resolve()
    if hashlib.sha256(os.fsencode(account_dir)).hexdigest() != source_account:
        raise ValueError("出图时本机微信账户已切换；请切回本次取数账户")
    source = account_dir / "head_image" / "head_image.db"
    keys = {k.replace(chr(92), "/"): v for k, v in (get_cached_keys() or {}).items()}
    key = bytes.fromhex(keys["head_image/head_image.db"]["enc_key"])
    snapshot = root / "avatars.sqlite3"
    full_decrypt(str(source), str(snapshot), key)
    wal = str(source) + "-wal"
    if os.path.isfile(wal):
        decrypt_wal(wal, str(snapshot), key)
    return sqlite3.connect(f"{snapshot.as_uri()}?mode=ro", uri=True)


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


def heat_color(count, peak):
    if count == 0:
        return (232, 234, 226)
    t = (count / max(1, peak)) ** .46
    palette = [(218,235,224),(150,196,180),(84,154,143),(23,102,108)]
    pos = min(3,max(0,t*3))
    left=int(pos)
    right=min(3,left+1)
    return tuple(round(a+(b-a)*(pos-left)) for a,b in zip(palette[left],palette[right]))


def month_week_breaks(activity):
    if len(activity) <= 14:
        return set()
    from datetime import date
    return {i for i,item in enumerate(activity) if i and item.get("date")
            and date.fromisoformat(item["date"]).weekday()==0}


def activity_ribbon(width, height, counts, scale):
    """Smoothly shade between date centers; fade both edges instead of drawing cells."""
    ribbon = Image.new("RGBA", (width, height))
    if not counts or width < 1 or height < 1:
        return ribbon
    low, high = (221, 232, 223), (32, 109, 111)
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


def draw_speaker_ranking(img, draw, cy, W, PAD, s, report_meta, speakers, avatars_enabled, db_dir, keys, name_map, avatar_lookup=None):
    title=get_font(int(16*s)); body=get_font(int(13*s)); small=get_font(int(11*s))
    ink=C_TITLE; quiet=C_META
    draw.text((PAD,cy),"活跃群友 · 前十",fill=ink,font=title)
    cy+=int(23*s)
    draw.text((PAD,cy),"按消息数降序 · 同条数按先发言顺序",fill=quiet,font=small)
    cy+=int(22*s)
    palette=[((248,229,191),(150,85,25)),((233,235,237),(76,86,99)),((246,228,217),(143,77,51))]
    medals=("冠军","亚军","季军")
    def fitted(t,maxw,font):
        t=" ".join(str(t).split())
        if font.getlength(t)<=maxw:
            return t
        while t and font.getlength(t+"…")>maxw:
            t=t[:-1]
        return t+"…"
    def portrait(sp,x,y,size,color):
        key=sp.get("avatar_username") or sp.get("avatar_name") or sp["name"]
        avatar = (avatar_lookup(sp.get("avatar_username"), size) if avatar_lookup is not None
                  else load_avatar(key, db_dir, keys, size, name_map) if avatars_enabled else None)
        if avatar:
            img.paste(avatar,(x,y),avatar)
        else:
            draw_avatar_placeholder(draw,x,y,size,sp["name"],color)
    top=speakers[:3]; gap=int(9*s); span=W-2*PAD
    cw=(span-gap*(len(top)-1))//max(1,len(top))
    for i,sp in enumerate(top):
        x=PAD+i*(cw+gap); fill,color=palette[i]
        draw.rounded_rectangle((x,cy,x+cw,cy+int(82*s)),radius=int(10*s),fill=fill)
        draw.text((x+int(12*s),cy+int(10*s)),f"0{i+1}  {medals[i]}",fill=color,font=small)
        size=int(28*s); portrait(sp,x+int(12*s),cy+int(34*s),size,color)
        tx=x+int(48*s)
        draw.text((tx,cy+int(32*s)),fitted(sp["name"],cw-int(59*s),body),fill=ink,font=body)
        draw.text((tx,cy+int(55*s)),f"{sp['count']} 条",fill=color,font=small)
    cy+=int(93*s)
    for sp in speakers[3:]:
        if sp["rank"]%2==0:
            draw.rounded_rectangle((PAD,cy,W-PAD,cy+int(27*s)),radius=int(5*s),fill=C_QUOTE_BG)
        draw.text((PAD+int(10*s),cy+int(7*s)),f"{sp['rank']:02d}",fill=quiet,font=small)
        portrait(sp,PAD+int(38*s),cy+int(4*s),int(19*s),ACCENT[1])
        draw.text((PAD+int(65*s),cy+int(5*s)),fitted(sp["name"],span-int(155*s),body),fill=ink,font=body)
        count=f"{sp['count']} 条"
        draw.text((W-PAD-int(11*s)-body.getlength(count),cy+int(5*s)),count,fill=ink,font=body)
        cy+=int(29*s)
    own=report_meta.get("self_rank_outside_top")
    if own:
        draw.text((PAD+int(10*s),cy+int(4*s)),f"我 · 第 {own['rank']} 名 · {own['count']} 条（前十之外）",fill=quiet,font=small)
        cy+=int(22*s)
    return cy+int(10*s)


def calc_dashboard_height(report_meta, activity, top_speakers, keyword_tags, s):
    if not (activity or top_speakers or keyword_tags):
        return 0
    heatmap = report_meta.get("activity_heatmap")
    chart = report_meta.get("activity_chart")
    rows = len(heatmap["rows"]) if heatmap else 0
    row_height = 14 if rows > 14 else 18
    h = int((110 + row_height*rows if heatmap else 86) * s)
    if heatmap:
        h += int(4*s)*len(month_week_breaks(activity))
    if chart in ("dashboard","line") and report_meta.get("activity_granularity") == "day":
        h += int((155 if heatmap else 32)*s)
    if report_meta.get("activity_truncated"):
        h += int(18 * s)
    if top_speakers:
        if report_meta.get("speaker_display") == "group_rank":
            h += int((150+29*max(0,len(top_speakers)-3)+(22 if report_meta.get("self_rank_outside_top") else 0))*s)
        else:
            rows = (len(top_speakers) + 2) // 3
            h += rows * int(44 * s)
    if keyword_tags:
        rows = (len(keyword_tags) + 3) // 4
        h += rows * int(24 * s)
    h += int(18 * s)
    return h


def draw_dashboard(img, draw, cy, W, PAD, s, report_meta, activity, top_speakers, keyword_tags, avatars_enabled, db_dir, keys, display_name_to_username, avatar_lookup=None):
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
        panel_bottom = cy + int((246 + row_h_units * len(heatmap["rows"]) + 4*len(month_week_breaks(activity)))*s)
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
            bottom_pad = inner_pad if day_strip else int(20*s)
            y = chart_y + chart_h - bottom_pad - ((item.get('count', 0) / max_count) * (chart_h - bottom_pad - plot_top) if max_count else 0)
            points.append((x, y))
        if report_meta.get("activity_chart") == "bar":
            baseline = chart_y+chart_h-int(20*s)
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
            draw.text((tx - label_w / 2, label_y), label, fill=C_META if item.get("in_range", True) else C_DIV, font=f_small)
        cy += chart_h + int((12 if combined else (35 if day_strip else 14)) * s)

    if heatmap:
        draw.text((PAD,cy),"分时活跃",fill=C_TITLE,font=f_sec)
        peak=max((n for row in heatmap["rows"] for n in row if n is not None),default=0)
        color_hi=heat_color(peak,peak)
        winner=next(((di,hr) for di,row in enumerate(heatmap["rows"])
                     for hr,n in enumerate(row) if n and n==peak),None)
        if winner:
            di,hr=winner
            label=f"峰值  {heatmap['days'][di]} · {heatmap['hours'][hr]}  /  {peak} 条"
            draw.text((W-PAD-f_meta.getlength(label),cy+int(3*s)),label,fill=color_hi,font=f_meta)
        cy+=int(23*s)
        boundary=report_meta.get("activity_day_start","04:00")
        note=f"{boundary} 起算 · 每格 1 小时"
        if any(n is None for row in heatmap["rows"] for n in row):
            note+=" · 空白为区间外"
        draw.text((PAD,cy),note,fill=C_META,font=f_meta)
        cy+=int(20*s)
        left=PAD+int(52*s); unit=(W-2*PAD-int(105*s))/24
        row_h=int((14 if len(heatmap["rows"])>14 else 18)*s)
        week_breaks=month_week_breaks(activity)
        right_grid=round(left+24*unit)
        for k,label in enumerate(heatmap["hours"]):
            if k%4==0 or k==23:
                x=left+unit*(k+.5)
                draw.text((x-f_small.getlength(label)/2,cy),label,fill=C_META,font=f_small)
        total_label="日合计"
        draw.text((W-PAD-f_small.getlength(total_label),cy),total_label,fill=C_META,font=f_small)
        cy+=int(16*s)
        y=cy
        for di,(day,row,total) in enumerate(zip(heatmap["days"],heatmap["rows"],heatmap["totals"])):
            if di in week_breaks:
                yy=y+int(1*s)
                draw.line((left,yy,right_grid,yy),fill=(205,210,199),width=max(1,s))
                y+=int(4*s)
            draw.text((PAD+int(1*s),y+int(1*s)),day,fill=C_META,font=f_small)
            for k,n in enumerate(row):
                if n is None:
                    continue
                # Thin seams keep local patterns readable without heavy cell outlines.
                x0=round(left+k*unit); x1=round(left+(k+1)*unit)-max(1,s)
                y1=y+row_h-max(1,s)
                shape=(x0,y,x1,y1)
                draw.rectangle(shape,fill=heat_color(n,peak))
                if winner==(di,k):
                    draw.rectangle(shape,outline=(25,68,72),width=max(1,s))
                    draw.rectangle((x0+max(1,s),y+max(1,s),x1-max(1,s),y1-max(1,s)),outline=(240,248,239),width=max(1,s))
            total_text=format(total,",")
            draw.text((W-PAD-f_small.getlength(total_text),y+int(1*s)),total_text,fill=C_TITLE,font=f_small)
            y+=row_h
        cy=y+int(10*s)
        legend_w=int(132*s)
        draw.text((PAD,cy),"0",fill=C_META,font=f_small)
        legend_x=PAD+int(16*s)
        for lx in range(legend_w):
            n=round(peak*lx/max(1,legend_w-1))
            draw.line((legend_x+lx,cy+int(3*s),legend_x+lx,cy+int(9*s)),fill=heat_color(n,peak))
        draw.text((legend_x+legend_w+int(7*s),cy),f"{peak} 条/小时",fill=C_META,font=f_small)
        cy+=int(25*s)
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

    if top_speakers and report_meta.get("speaker_display")=="group_rank":
        cy=draw_speaker_ranking(img,draw,cy,W,PAD,s,report_meta,top_speakers,avatars_enabled,db_dir,keys,display_name_to_username,avatar_lookup)
    elif top_speakers:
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
                avatar = (avatar_lookup(sp.get("avatar_username"), avatar_size) if avatar_lookup is not None
                          else load_avatar(avatar_key, db_dir, keys, avatar_size, display_name_to_username))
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
        draw.text((PAD, cy), "关键词", fill=C_TITLE, font=f_meta)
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


def draw_repository_footer(img, draw, cy, W, PAD, s):
    """Link to the public source repository, never to a particular report."""
    left,right=PAD,W-PAD
    height=int(118*s)
    draw.rounded_rectangle((left,cy,right,cy+height),radius=int(11*s),fill=C_QUOTE_BG,outline=C_DIV,width=max(1,s))
    x=left+int(20*s)
    f_title=get_font(int(16*s)); f_body=get_font(int(12*s)); f_url=get_font(int(11*s))
    draw.text((x,cy+int(17*s)),"WeChat Local · 烟囱鸭",fill=C_TITLE,font=f_title)
    draw.text((x,cy+int(45*s)),"本地微信聊天总结 · 日报、周报、月报",fill=C_BODY,font=f_body)
    draw.text((x,cy+int(66*s)),"扫码查看源码、安装与使用文档",fill=C_META,font=f_body)
    draw.text((x,cy+int(89*s)),REPOSITORY_URL.removeprefix("https://"),fill=C_META,font=f_url)
    if REPOSITORY_QR.is_file():
        with Image.open(REPOSITORY_QR) as code:
            scale=max(1,int(94*s)//code.width)
            stamp=code.resize((code.width*scale,code.height*scale),Image.Resampling.NEAREST).convert("RGB")
            img.paste(stamp,(right-int(15*s)-stamp.width,cy+(height-stamp.height)//2))
    else:
        draw.text((right-int(98*s),cy+int(51*s)),"仓库地址见左侧",fill=C_META,font=f_url)
    return cy+height


def render(data, output_path, scale=2, db_dir=None, keys=None, avatar_lookup=None):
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
    if data.get("self_rank_outside_top"):
        report_meta={**report_meta,"self_rank_outside_top":data["self_rank_outside_top"]}
    activity = data.get("activity", [])
    top_speakers = data.get("top_speakers", [])
    keyword_tags = data.get("keyword_tags", [])

    # 构建显示名到用户名的映射（用于头像查找）
    display_name_to_username = {}
    if avatar_lookup is None and db_dir and keys:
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
    avatars_enabled = avatar_lookup is not None or (db_dir is not None and keys is not None)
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
    H += int(170 * s)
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
    for value in (header.get("chat"), header["date"], header["stats"]):
        for line in wrap_text(value, f_meta, CONTENT_W) if value else ():
            draw.text(((W - f_meta.getlength(line)) // 2, cy), line, fill=C_META, font=f_meta)
            cy += int(19*s)

    if report_meta:
        reduced_pct = max(0, round(100 - float(report_meta.get("compression_ratio", 0)), 1))
        raw_chars = report_meta.get('raw_chars', 0)
        compressed_chars = report_meta.get('compressed_chars', 0)
        if report_meta.get("analysis_mode") == "full":
            meta2 = f"全文输入 · 已读取 {report_meta.get('analysis_message_count',report_meta.get('message_count',0))} 条消息"
        else:
            meta2 = f"原始文本 {raw_chars} 字 → 上下文 {compressed_chars} 字"
            if raw_chars and reduced_pct:
                meta2 += f"  ·  粗估减少 {reduced_pct}% 输入 tokens"
        bb2 = f_meta.getbbox(meta2)
        draw.text(((W - (bb2[2] - bb2[0])) // 2, cy), meta2, fill=C_BODY_LIGHT, font=f_meta)
        cy += int(18 * s)

    # 热词标签
    hw = f"热词：{header['hot_word']}"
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

    cy = draw_dashboard(img, draw, cy, W, PAD, s, report_meta, activity, top_speakers, keyword_tags, avatars_enabled, db_dir, keys, display_name_to_username, avatar_lookup)

    # 省流版
    if summary_items:
        # 省流版标题
        draw.rounded_rectangle([PAD, cy, PAD + int(4 * s), cy + int(18 * s)],
                               radius=int(2 * s), fill=ACCENT[1])
        draw.text((PAD + int(10 * s), cy), "全文提要", fill=C_TITLE, font=f_sec)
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

            lines = wrap_text(q, f_quote, CONTENT_W - int(75*s) - avatar_size)
            body_height = max(avatar_size, int(20*s) + len(lines)*int(16*s))
            quote_top = cy
            draw.rounded_rectangle([PAD + int(30*s), cy, W - PAD - int(24*s), cy + body_height + int(6*s)],
                                   radius=int(4*s), fill=C_QUOTE_BG)
            cy += int(3*s)
            
            # 头像
            if avatars_enabled:
                avatar = (avatar_lookup(quote.get("avatar_username"), avatar_size) if avatar_lookup is not None
                          else load_avatar(avatar_key, db_dir, keys, avatar_size, display_name_to_username))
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
            
            for line in lines:
                draw.text((text_x, cy), line, fill=C_BODY_LIGHT, font=f_quote)
                cy += int(16 * s)
            cy = quote_top + body_height + int(14*s)

        # 分隔线
        if si < len(topics) - 1:
            cy += int(4 * s)
            draw.line([(PAD + int(30 * s), cy), (W - PAD - int(24 * s), cy)], fill=C_DIV, width=s)
            cy += int(12 * s)

    # 底部
    cy += int(8 * s)
    draw.line([(PAD + int(24 * s), cy), (W - PAD - int(24 * s), cy)], fill=C_DIV, width=s)
    cy += int(14 * s)
    
    if avatar_lookup is not None and avatar_lookup.expected > avatar_lookup.drawn:
        message = f"头像：{avatar_lookup.drawn}/{avatar_lookup.expected} 张来自本机，其余以占位显示。"
        draw.text((PAD+int(24*s), cy), message, fill=C_META, font=f_footer)
        cy += int(18*s)
    cy = draw_repository_footer(img, draw, cy, W, PAD, s)

    # 根据实际内容计算最终高度（基于底部装饰位置 + 留白）
    padding = int(20 * s)
    final_h = cy + padding
    if final_h > H and report_meta.get("delivery_profile") == "private":
        raise ValueError("版面超过预排画布，避免裁切，不生成正式交付")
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

def render_private(data, output, scale=2):
    meta = data.get("report_meta", {})
    if meta.get("delivery_profile") != "private" or not data.get("report_run_id") or meta.get("activity_truncated") is not False:
        raise ValueError("正式私有模式只能渲染已通过同次取数校验的稿件")
    if output.suffix.lower() != ".png" or not 1 <= scale <= 4:
        raise ValueError("正式交付只支持 PNG，缩放限 1–4")
    expected = (len(data.get("top_speakers", [])) + bool(data.get("self_rank_outside_top"))
                + sum(len(topic.get("quotes", [])) for topic in data["topics"]))
    receipt = output.with_suffix(".receipt.json")
    with TemporaryDirectory(prefix=".wechat-render-", dir=output.parent.resolve()) as tmp:
        root = Path(tmp)
        png = root / "summary.png"
        proof = root / "receipt.json"
        if expected:
            try:
                connection = open_private_avatar_store(root, meta.get("source_account"))
            except (OSError, KeyError, ImportError, RuntimeError, SystemExit) as exc:
                raise ValueError("本机头像库未成功载入；未生成正式日报") from exc
            with closing(connection):
                lookup = PrivateAvatars(connection)
                render(data, png, scale=scale, avatar_lookup=lookup)
            if lookup.expected != expected or not lookup.drawn:
                raise ValueError("头像槽位未完整验证或全部缺失；未生成正式日报")
            counts = {"expected": expected, "drawn": lookup.drawn, "fallback": lookup.missing}
        else:
            render(data, png, scale=scale)
            counts = {"expected": 0, "drawn": 0, "fallback": {}}
        with Image.open(png) as image:
            width, height = image.size
            if image.format != "PNG" or width != BASE_W * scale or height < width // 2:
                raise ValueError("PNG 格式或尺寸不符合正式交付")
            image.verify()
        proof.write_text(json.dumps({
            "profile": "private",
            "report_run_id": data["report_run_id"],
            "report_status": data["report_status"],
            "png": output.name,
            "sha256": hashlib.sha256(png.read_bytes()).hexdigest(),
            "width": width, "height": height,
            "avatars": counts,
            "visual_review": "pending",
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(png, output)
        os.replace(proof, receipt)
    return receipt


def main():
    parser = argparse.ArgumentParser(description="群聊日报长图生成器 - 纸张纹理版")
    parser.add_argument("--input", "-i", help="输入 JSON 文件路径")
    parser.add_argument("--output", "-o", default="/tmp/group-summary.png", help="输出图片路径")
    parser.add_argument("--scale", "-s", type=int, default=2, help="缩放倍数，默认 2（2x 高清）")
    parser.add_argument("--schema", action="store_true", help="输出 JSON schema")
    parser.add_argument("--no-avatars", action="store_true", help="兼容离线渲染，不读取头像或微信配置")
    parser.add_argument("--profile", choices=("private", "public-demo"), help="正式私有交付 / 合成公开演示")
    args = parser.parse_args()

    if args.schema:
        print(SCHEMA)
        return

    if args.input:
        with open(args.input) as f:
            data = json.load(f)
    else:
        data = json.load(sys.stdin)

    if args.profile == "private":
        if args.no_avatars:
            parser.error("正式私有日报不能关闭头像")
        try:
            receipt = render_private(data, Path(args.output), args.scale)
        except (ValueError, OSError, TypeError, KeyError, sqlite3.Error) as exc:
            parser.exit(1, f"[FAIL] {exc}\n")
        print(f"已验证 PNG：{args.output}；本机交付凭据：{receipt}（交付前看图复核）")
        return
    if data.get("report_meta", {}).get("delivery_profile") == "private" or data.get("report_run_id"):
        parser.error("正式私有日报不能通过演示或非正式入口渲染")
    if args.profile == "public-demo" and data.get("synthetic") is not True:
        parser.error("公开演示仅接受明确标记 synthetic=true 的合成数据")

    # 尝试加载数据库配置
    db_dir = None
    keys = None
    
    if not args.no_avatars and args.profile != "public-demo":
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
