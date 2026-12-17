import hashlib
from contextlib import redirect_stdout
from io import BytesIO, StringIO
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts"), str(ROOT / "prompts")]
import report_contract as contract
import render as source_render
import summary_img


def fixture(count=1):
    return {
        "source_account": "9"*64, "wxid": "demo@chatroom", "chat": "演示群", "is_group": True, "truncated": False,
        "range": {"start": "2026-12-17 04:00:00", "end": "2026-12-17 18:18:49",
                  "start_ts": 1000, "end_ts": 2000},
        "stats": {"total": count, "sender_count": int(bool(count))}, "prompt": "合成输入",
        "report_source": [{"id": i, "name": "演示成员", "username": "demo-id", "timestamp": 1000,
                           "text": "今晚讨论校稿安排", "type": 1} for i in range(1, count+1)],
        "compressed_context": {"metrics": {"text_count": count}},
    }


def bind(ctx, run_id="run-1"):
    raw = contract.json_bytes(ctx)
    return raw, b"{}", {
        "report_run_id": run_id, "group": ctx["wxid"], "range": ctx["range"], "profile": "private",
        "context_sha256": contract.sha(raw), "pipeline_sha256": contract.sha(b"{}"),
    }


def draft(run_id="run-1"):
    return {
        "report_run_id": run_id, "header": {"title": "一则讨论", "date": "错误日期"},
        "summary": ["核对校稿安排"],
        "topics": [{"title": "校稿", "time": "晚间", "summary": "讨论校稿安排", "detail": "具体人选未定。",
                    "quotes": [{"name": "演示成员", "content": "讨论校稿"}]}],
    }


class ReportContractTest(unittest.TestCase):
    def test_sparse_group_and_second_precision(self):
        final = contract.check_private(draft(), *bind(fixture()))
        self.assertEqual(final["header"]["chat"], "演示群")
        self.assertIn("18:18:49", final["header"]["date"])
        self.assertEqual(final["topics"][0]["quotes"][0]["avatar_username"], "demo-id")
        self.assertEqual(final["topics"][0]["quotes"][0]["source_id"], 1)

    def test_wrong_run_group_window_and_facts_fail(self):
        raw, pipe, run = bind(fixture())
        for args in [(draft("run-2"), raw, pipe, run), (draft(), raw+b" ", pipe, run),
                     (draft(), raw, b"{ }", run), (draft(), raw, pipe, {**run, "group": "wrong@chatroom"}),
                     (draft(), raw, pipe, {**run, "range": None})]:
            with self.assertRaises(contract.ReportError):
                contract.check_private(*args)

    def test_wrong_quote_or_identity_and_empty_topic_fail(self):
        for key, value in [("content", "这是编造的"), ("name", "另一个成员"), ("avatar_username", "wrong-id")]:
            data = draft()
            data["topics"][0]["quotes"][0][key] = value
            with self.assertRaises(contract.ReportError):
                contract.check_private(data, *bind(fixture()))
        data = draft()
        data["topics"][0]["detail"] = "…"
        with self.assertRaises(contract.ReportError):
            contract.check_private(data, *bind(fixture()))
        ctx = fixture(2)
        ctx["report_source"][-1]["username"] = "same-name-other-id"
        with self.assertRaises(contract.ReportError):
            contract.check_private(draft(), *bind(ctx))

    def test_1201_and_boundary_stop_truncated_and_end_at_exact_second(self):
        ctx = fixture(1201)
        self.assertIn("1201条", contract.check_private(draft(), *bind(ctx))["header"]["stats"])
        ctx["truncated"] = True
        with self.assertRaises(contract.ReportError):
            contract.check_private(draft(), *bind(ctx))
        ctx["truncated"] = False
        ctx["report_source"][0]["timestamp"] = ctx["range"]["end_ts"]
        with self.assertRaises(contract.ReportError):
            contract.check_private(draft(), *bind(ctx))

    def test_empty_and_media_only_are_deterministic(self):
        media = fixture()
        media["report_source"][0].update(type=3, text="[图片]")
        media["compressed_context"]["metrics"]["text_count"] = 0
        for ctx, state in [(fixture(0), "no_messages"), (media, "no_text")]:
            with TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root/"context.json").write_bytes(contract.json_bytes(ctx))
                self.assertFalse(contract.make_run(root))
                data = contract.check_private(
                    json.loads((root/"summary.json").read_bytes()), (root/"context.json").read_bytes(),
                    (root/"pipeline.json").read_bytes(), json.loads((root/"run.json").read_bytes()))
                self.assertEqual(data["report_status"], state)
                self.assertFalse(data["topics"][0]["quotes"])

    def test_resolver_does_not_guess_similar_or_same_name_group(self):
        db = Mock()
        db.get_groups.return_value = [{"username": k, "name": "同名群"} for k in ("a@chatroom", "b@chatroom")]
        db.get_recent_sessions.return_value = []
        for name in ("同名群", "同名"):
            with self.assertRaises(ValueError):
                source_render.resolve_chat_info(db, name, strict=True)
        self.assertEqual(source_render.resolve_chat_info(db, "b@chatroom", strict=True)[0], "b@chatroom")
        db.resolve_username.assert_not_called()

    def test_avatar_account_mismatch_fails_before_key_read(self):
        with patch("wechat_mcp_macos.config.load_config", return_value={"db_dir": "/example/synthetic-account"}), patch(
                "wechat_mcp_macos.key_extractor.get_cached_keys", side_effect=AssertionError) as keys:
            with self.assertRaisesRegex(ValueError, "账户已切换"):
                summary_img.open_private_avatar_store(Path("/unused"), "9"*64)
            keys.assert_not_called()

    def test_public_demo_never_passes_private_assets_to_renderer(self):
        data = {"synthetic": True}
        with patch.object(summary_img, "open_private_avatar_store", side_effect=AssertionError), patch.object(
                summary_img, "render", return_value="mock PNG") as raster, patch.object(
                sys, "stdin", StringIO(json.dumps(data))), patch.object(sys, "argv",
                ["summary_img", "--profile", "public-demo"]), redirect_stdout(StringIO()):
            summary_img.main()
            raster.assert_called_once_with(data, "/tmp/group-summary.png", scale=2, db_dir=None, keys=None)


class PrivatePngTest(unittest.TestCase):
    def fake_draft(self):
        data = contract.check_private(draft(), *bind(fixture()))
        data["report_meta"] = {"delivery_profile":"private", "activity_truncated":False, "is_group":True,
                               "activity_chart":"bar", "analysis_mode":"full", "message_count":1}
        data["activity"] = [{"count":1, "label":"04:00"}]
        data["top_speakers"] = [{"name":"未缓存的成员", "count":1, "avatar_username":"missing-id"}]
        data["topics"][0]["quotes"][0]["content"] *= 150
        return data

    def avatar_store(self, include_one):
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE head_image (username TEXT, image_buffer BLOB)")
        if include_one:
            raw = BytesIO()
            Image.new("RGB", (4,4), "blue").save(raw, "PNG")
            db.execute("INSERT INTO head_image VALUES (?,?)", ("demo-id", raw.getvalue()))
        return db

    def test_partial_avatars_emit_real_png_and_receipt(self):
        with TemporaryDirectory() as tmp, patch.object(summary_img, "open_private_avatar_store",
                                                          return_value=self.avatar_store(True)):
            png = Path(tmp) / "checked.png"
            proof = json.loads(summary_img.render_private(self.fake_draft(), png, 1).read_bytes())
            self.assertEqual(proof["avatars"]["drawn"], 1)
            self.assertEqual(proof["avatars"]["expected"], 2)
            self.assertEqual(proof["avatars"]["fallback"]["not_cached"], 1)
            self.assertEqual(proof["sha256"], hashlib.sha256(png.read_bytes()).hexdigest())
            self.assertEqual(proof["visual_review"], "pending")
            self.assertEqual(set(Path(tmp).iterdir()), {png,png.with_suffix(".receipt.json")})

    def test_all_missing_never_promotes_png(self):
        with TemporaryDirectory() as tmp, patch.object(summary_img, "open_private_avatar_store",
                                                          return_value=self.avatar_store(False)):
            with self.assertRaisesRegex(ValueError, "全部缺失"):
                summary_img.render_private(self.fake_draft(), Path(tmp)/"checked.png", 1)
            self.assertEqual(list(Path(tmp).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
