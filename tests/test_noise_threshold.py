import contextlib
import io
import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"prompts"))
import render

def fixture(base):
    texts=[
        (0,"行"),(1,"好"),(2,"验证码：123456"),(3,"password=abcsecret"),
        (20,"这周活动怎么约"),(21,"周日见"),
        (40,"Blender 材质导出"),(41,"模型节点操作记录"),
        (42,"渲染前保存工程"),(43,"用 MCP 检查节点"),
        (71,"https://example.invalid/?token=abc-only-test"),
    ]
    return [dict(timestamp=(base+timedelta(minutes=i)).timestamp(),
        time_str=(base+timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M"),
        text=q,type=1,sender="测试",sender_username="synthetic") for i,q in texts]

class ContextModes(unittest.TestCase):
    def test_lower_threshold_retains_new_topics_and_std_default(self):
        msgs=fixture(datetime(2026,12,15,6))
        stats=render.compute_stats(msgs)
        standard=render.build_compressed_context(msgs,stats)
        explicit=render.build_compressed_context(msgs,stats,noise_threshold=60)
        deep=render.build_compressed_context(msgs,stats,noise_threshold=25)
        zero=render.build_compressed_context(msgs,stats,noise_threshold=0)
        self.assertEqual(standard,explicit)
        n=lambda x:len(x["top_segments"])
        self.assertLess(n(standard),n(deep))
        self.assertLessEqual(n(deep),n(zero))
        self.assertIn("周日见",render.format_messages_text(msgs))

    def test_full_transcript_and_truncation(self):
        msgs=fixture(datetime(2026,12,15,6))
        stats=render.compute_stats(msgs)
        c=render.build_compressed_context(list(reversed(msgs)),stats,raw_message_chars=len(render.format_messages_text(msgs)),noise_threshold=0)
        answer=render.expanded_context(c,list(reversed(msgs)),"full",0,True)
        text=answer["context_text"]
        lines=text.split("【按时间排列的已读取消息】")[1]
        self.assertEqual(lines.count("] 测试:"),len(msgs))
        self.assertLess(lines.index("测试: 行"),lines.index("测试: 好"))
        self.assertNotIn("123456",text)
        self.assertNotIn("abcsecret",text)
        self.assertNotIn("abc-only-test",text)
        self.assertNotIn("abc-only-test",json.dumps(answer,ensure_ascii=False))
        self.assertIn("达到读取上限",text)
        self.assertEqual(answer["metrics"]["analysis_message_count"],len(msgs))

    def test_cli_json_flags_and_prompt(self):
        out=io.StringIO()
        with patch.object(sys,"argv",["render.py","模拟群","--date","2026-12-15","--analysis","full","--json"]), \
             patch.object(render,"get_db_handle",return_value=object()), \
             patch.object(render,"resolve_chat_info",return_value=("fixture@chatroom","模拟群",True)), \
             patch.object(render,"get_messages",return_value=(fixture(datetime(2026,12,15,6)),False)), \
             contextlib.redirect_stdout(out):
            render.main()
        obj=json.loads(out.getvalue())
        self.assertEqual(obj["compressed_context"]["noise_threshold"],0)
        self.assertIn("按时间排列",obj["prompt"])
        self.assertNotIn("123456",obj["prompt"])

    def test_invalid_options_rejected_before_io(self):
        for flags in (["--noise-threshold","101"],["--analysis","full","--noise-threshold","10"]):
            with patch.object(sys,"argv",["render.py","模拟群",*flags]),contextlib.redirect_stderr(io.StringIO()),self.assertRaises(SystemExit) as e:
                render.main()
            self.assertEqual(e.exception.code,2)

if __name__=="__main__":
    unittest.main()
