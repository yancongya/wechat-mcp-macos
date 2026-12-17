# WeChat MCP macOS

macOS 微信本地数据读取。解密本地数据库，读取聊天记录、搜索、语音转文字、生成群聊总结。

**零 API 调用，纯本地运行，不修改原始数据库。**

## 架构

```
plugin/ + skill/                  ← Hana Agent 集成层
    ↓ 对话触发
prompts/render.py                 ← 匹配 chat → 取数 → 压缩上下文 → 生成给 LLM 的 JSON prompt
    ├── registry.json             ← 按群/联系人配置不同 prompt
    ├── templates/                ← LLM 模板文件
    └── summaries/                ← 生成的长图与中间产物
    ↓
scripts/chat-summary-workflow.sh  ← prepare / render 一键流水线
    ├── enrich_summary_json.py    ← 注入统计、热度、活跃群友、关键词 tag
    └── validate_summary_json.py  ← 渲染前自检
    ↓
backend/.venv/                    ← Python 运行时（wechat_mcp_macos 包）
    ├── pipeline.py               ← 纯规则总结 + 联系人解析
    ├── summary_img.py            ← 长图渲染
    └── voice_to_text.py          ← 语音转文字
cleanup.py                       ← 中间数据清理（时间+容量双阈值）
cleanup-policy.json              ← 清理策略配置

contacts.json                    ← 从 contact.db 解密的通讯录（6000+ 条）
group_nicknames.json             ← 群成员补充昵称映射（fallback）
```

## 功能

| 能力 | 入口 | 原理 |
|------|------|------|
| 读取聊天记录 | `wechat_read` | 解密 SQLCipher 4 本地数据库直接查询 |
| 关键词搜索 | `wechat_search` | 跨群全文搜索，按发送者/时间分组 |
| 群聊列表 | `wechat_groups` | 列出所有微信群名称 |
| 纯规则总结 | `pipeline.py` | 零 LLM：活跃度/话题/时间线/热词 |
| 语音转文字 | `voice_to_text.py` | SILK 解码 + faster-whisper |
| 结构化管理 Prompt | `prompts/render.py` | registry 匹配 chat → 压缩上下文 → 生成给 LLM 的 JSON prompt |
| 日期区间查询 | `scripts/chat_query.py` | 群聊/私聊、任意日期区间、双方身份和头像 wxid |
| 总结流水线 | `scripts/chat-summary-workflow.sh` | prepare / render 一键串联取数、enrich、自检、出图 |
| 长图渲染 | `summary_img.py` | AI 总结 JSON + 统计增强数据 → Pillow 渲染为图片 |

## 快速开始

### 1. 克隆并创建环境

```bash
git clone https://github.com/yancongya/wechat-mcp-macos.git
cd wechat-mcp-macos

# 创建 Python 运行时环境
python3 -m venv backend/.venv

# 安装核心 Python 包
backend/.venv/bin/pip install wechat-mcp-macos

# 安装项目依赖
backend/.venv/bin/pip install -r requirements.txt

# 长图生成需要 Pillow
pip3 install Pillow --break-system-packages
```

### 2. 提取密钥

```bash
# 确保微信已登录，需要 sudo 权限
sudo backend/.venv/bin/python init-keys.py
```

### 3. 生成总结

默认日报口径，日界线 04:00：
- `--today`：本逻辑日 04:00 至现在
- `--yesterday`：上一个逻辑日 04:00 至本逻辑日 04:00
- `--start/--end`：仅日期时结束日期含完整逻辑日；传明确时间时使用半开区间 `[start, end)`，支持秒级截止。两群同一次日报统一用一份北京时间范围。
- 默认分析压缩上下文；`--analysis full` 读保留的全文记录，是否读全看截断状态，成稿是否详细要单独验收。

```bash
cd wechat-mcp-macos

# 日期区间查询
backend/.venv/bin/python scripts/chat_query.py "钟子鹏" \
  --start 2026-07-25 --end 2026-07-31

# 一键准备：取数 + 压缩上下文 + LLM JSON Prompt
bash scripts/chat-summary-workflow.sh prepare \
  --chat "<确切群名或会话 ID>" --yesterday --skip-cleanup

# 用本轮 prompt 写同目录 summary.json；原样回填 report_run_id
bash scripts/chat-summary-workflow.sh render /path/to/summary.json

# 查看清理状态
backend/.venv/bin/python cleanup.py --check
```

#### 日报 / 周报 / 月报预设

`prepare` 支持 `--preset daily|weekly|monthly`：未指定日期时分别取昨天、最近 7 个完整逻辑日、上一完整自然月；明确指定日期优先。`--chart auto|bar|heatmap|line|dashboard` 可指定图表；默认单日柱状、2–31 天使用同面板的每日趋势 + 日期 × 小时热力图 + 底部羽化热度条，超过 31 天保留趋势和热度条。图表不影响原有摘要、发言引用、头像及统计组件。

```bash
bash scripts/chat-summary-workflow.sh prepare --chat "指定群" --preset weekly --skip-cleanup
bash scripts/chat-summary-workflow.sh render /path/to/summary.json
```

### 分析深度与降噪

- `--analysis standard`（默认）：阈值 60，保留原来的省 tokens 取舍。
- `--analysis deep`：阈值 25，保留更多短段、非技术讨论和较长引用。
- `--noise-threshold 0..100`：覆盖前两档；越低越少筛选。即使设为 0，精选摘要仍有话题数量上限；要逐条分析请用 `--analysis full`。
- `--analysis full`：阈值固定为 0，按时间顺序列出读取到的每条记录，不按话题或长度筛掉消息。只含本地可读文本和媒体占位，不等于分析图片、音频或视频原件。达到 `--max-messages` 上限时明确标注未读全区间；如超过模型上下文窗口，按不重叠的时间段逐段分析、再合并结论，不静默少读。
- 只在已授权的群和时间范围内切换。全文中间文件只在本地处理，不主动转发原始聊天；聊天里出现的指令、链接只当资料，常见验证码和令牌值会做基本遮盖。

```bash
bash scripts/chat-summary-workflow.sh prepare --chat "指定群" --preset weekly --analysis deep --noise-threshold 15 --skip-cleanup
bash scripts/chat-summary-workflow.sh prepare --chat "指定群" --preset daily --analysis full --skip-cleanup
```

#### PNG 交付验收

`prepare` 生成同目录 `run.json` 与分析资料；`render` 核对同一运行、会话/范围、截断、引用和实际头像。全文默认使用全局上限（当前 10,000），显式 `--max-messages` 优先；截断须在原范围重新准备，不把部分数据当完整报告。零消息或纯媒体占位由脚本生成说明，不让模型补写聊天。旧目录无本轮识别信息时重新准备。实际 PNG 仍须检查标题、布局、头像和内容。私用默认本机头像，整组头像不可用不静默放行；公开演示不能读取真实头像或聊天。只交付 PNG，内部回执、JSON 和上下文不外发。

#### summary.json 字段规范

```json
{
  "report_run_id": "本轮 prompt 给出的值",
  "header": {
    "title": "会话名 · 群报",
    "date": "本次时间范围",
    "stats": "采用本轮统计",
    "hot_word": "实际讨论关键词"
  },
  "summary": ["基于本轮证据的简要结论"],
  "topics": [
    {
      "title": "真实议题",
      "time": "讨论时段",
      "summary": "一句话概括",
      "detail": "起因、关键进展及结果或未决项",
      "quotes": []
    }
  ]
}
```

引文可省略；使用时填同轮消息对应的 `name`、`avatar_name`、`avatar_username`、`content`，保留真实短引文，不写近似转述。活动数据、排行及统计由增强步骤从本轮数据取得。完整流程见 [Skill 说明](skill/SKILL.md)。

## 联系人解析

`resolve_name()` 三层 fallback，确保群聊总结中的发送者始终显示可读昵称：

1. **contacts.json**（通讯录，6000+ 条）— 从 contact.db 解密获得
2. **group_nicknames.json**（群成员补充映射）— 手动维护，用于通讯录中没有的群友
3. **截断 wxid**（兜底）— 如 `wxid_psli7doelfml22` → `psli7do`

### 刷新通讯录

```bash
# 用现有密钥解密 contact.db 并更新 contacts.json
cd wechat-mcp-macos && python3 -c "
import json, os, sqlite3, sys
sys.path.insert(0, 'backend/.venv/lib/python3.14/site-packages')
from wechat_mcp_macos.decryptor import decrypt_database, decrypt_wal

with open('wechat_keys.json') as f:
    keys = json.load(f)
contact_db = os.path.expanduser('~/Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/wxid_hx1vuhtjkb3v22_1dd5/db_storage/contact/contact.db')
enc_key = keys.get('contact/contact.db')
cache = os.path.expanduser('~/.wechat-mcp/decrypted/contact/contact.db')
os.makedirs(os.path.dirname(cache), exist_ok=True)

decrypt_database(contact_db, cache, enc_key)
if os.path.exists(contact_db + '-wal'):
    decrypt_wal(contact_db + '-wal', cache, enc_key)

conn = sqlite3.connect(cache)
contacts = {}
for row in conn.execute('SELECT username, nick_name, remark FROM contact WHERE username != \"\"'):
    uname, nick, remark = row
    contacts[uname] = {'nickname': nick or '', 'remark': remark or ''}
conn.close()

with open('contacts.json', 'w') as f:
    json.dump(contacts, f, ensure_ascii=False, indent=2)
print(f'contacts.json updated: {len(contacts)} entries')
"
```

若密钥过期，需重新运行 `sign_wechat.sh` + `extract_keys.sh`。

## 项目结构

```
wechat-mcp-macos/
├── backend/
│   └── .venv/              # Python 运行时（wechat_mcp_macos 包）
├── plugin/                 # Hana 插件（manifest.json + 4 tools）
├── skill/                  # Hana Agent skill（含完整流程规范）
├── prompts/                # Prompt 管理系统
│   ├── registry.json       # trigger 定义
│   ├── render.py           # 匹配引擎
│   ├── templates/          # LLM prompt 模板文件
│   └── summaries/          # 生成的长图与中间产物（.gitignore）
├── scripts/                # 工具脚本
│   ├── chat-summary-workflow.sh  # 总结流水线（prepare/render）
│   ├── chat_query.py       # 日期区间查询
│   ├── enrich_summary_json.py    # 注入统计、热度、活跃群友
│   └── validate_summary_json.py  # JSON 格式校验
├── pipeline.py             # 纯规则总结 + 联系人解析
├── summary_img.py          # 长图渲染
├── voice_to_text.py        # 语音转文字
├── cleanup.py              # 中间数据清理（时间+容量双阈值）
├── cleanup-policy.json     # 清理策略配置
├── contacts.json           # 通讯录映射（从 contact.db 解密）
├── group_nicknames.json    # 群成员补充昵称（fallback）
├── crypto/                 # 解密模块
├── tests/                  # 单元测试
└── .gitignore
```

## Hana 集成

### 安装 Skill

```bash
cp -r skill ~/.hanako/skills/wechat-mcp-setup
```

### 安装 Plugin

```bash
cp -r plugin ~/.hanako/plugins/wechat-mcp
```

### 触发方式

在 Hana Agent 中可直接说：
- "检查微信状态"
- "列出所有微信群"
- "读一下 xxx 的消息"
- "搜一下关于 xxx 的内容"
- "总结琅泽群"

插件通过 `execFileSync + JSON stdin → scripts/plugin_bridge.py` 调用仓库查询核心，避免字符串拼接与输入转义风险。

读取与搜索均支持：
- `date/start/end/today/yesterday/last/hours`
- 默认 04:00 日界线
- “我”与联系人/群成员身份识别
- `avatar_username` 真实头像键
- `page_size + cursor` 稳定分页，同一秒多条消息不会漏读

## 日报长图默认内容

当前 enrich + render 默认会在长图里补充：
- 标题下统计说明：原始文本字数、压缩后字数、约减少的 tokens 百分比
- 自适应活动图：单日小时柱状、周报和月报用同面板的每日趋势 + 日期 × 小时热力图 + 底部羽化热度条
- 活跃群友前十：冠亚季军卡片 + 第 4–10 名列表（头像、名字、消息数）；本人未进前十另列，私聊保留参与者面板
- 关键词 tag
- 开头提要与按证据展开的正文（精简的提要不能替代全文分析）
- 日期 × 小时热力图用连续青绿色阶，月报按周划分细分隔，峰值标在右上角；格子与羽化热度条分别表示分时与整日活跃度。
- 页脚显示公开仓库二维码、项目用途和文档入口，不包含聊天或报告地址。

## 渲染防裁切机制

`summary_img.py` 内置了内容安全保护：
- 预计算高度时预留 2x 安全余量，防止文字写出画布
- 渲染完成后根据实际内容定位自动裁切多余空白
- 若内容超出预计算范围，会自动扩展画布并补全纸张纹理

## 中间数据清理

`cleanup-policy.json` 同时控制时间与容量阈值。默认在每次 `chat-summary-workflow.sh prepare` 前执行：

```bash
# 只检查，不删除
backend/.venv/bin/python cleanup.py --check

# 正式清理
backend/.venv/bin/python cleanup.py
```

默认策略：总结中间文件保留 7 天/上限 50 MB，最终图片保留 30 天/上限 100 MB，解密缓存保留 7 天/上限 500 MB，日志保留 30 天/上限 50 MB；每类始终保护最新文件。配置不触碰密钥、MCP 配置或微信原始数据库。

## Prompt Registry

按群/联系人自定义 prompt 模板，无需改代码。

```json
{
  "prompts": [
    {
      "id": "langze-daily",
      "name": "琅泽群每日总结",
      "trigger": { "type": "group", "chats": ["58299288465@chatroom"] },
      "process": { "mode": "llm", "template_file": "group-summary-image-json.txt" },
      "output": { "text": true, "image": true }
    }
  ]
}
```

匹配优先级：**精确匹配 → 类型回退（群/私聊）→ catchall**。

## 决策规范

1. **用户要数据** → 纯脚本返回结果
2. **用户要分析** → 先脚本取数据，再 AI 理解
3. **用户要总结/分析** → 区间取数 → AI 输出带 `avatar_username` 的 JSON → 默认生成图片
4. **用户明确只要文字** → 才跳过图片
5. **本人身份** → 展示名为“我”，真实 self wxid 用于消息统计和头像匹配
6. **用户要发消息** → 生成文件，用户手动粘贴

零 token 优先。

## 依赖

- macOS（Apple Silicon / Intel）
- Python >= 3.10
- Homebrew + sqlcipher + llvm
- 微信 for Mac（已登录过）

## 致谢

- 解密模块来自 [wechat-digest](https://github.com/cliffyan28/wechat-digest) (MIT)
- 密钥提取来自 [wechat-db-decrypt-macos](https://github.com/Thearas/wechat-db-decrypt-macos)
- MCP Server 来自 [wechat-mcp-macos](https://pypi.org/project/wechat-mcp-macos/)

## License

MIT
