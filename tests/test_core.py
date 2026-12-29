"""Fast tests for the parts that need no model, GPU or network.

Run:  .venv\\Scripts\\python -m unittest discover -s tests -v
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from translator.chinese import looks_simplified, to_traditional  # noqa: E402
from translator.glossary import Glossary  # noqa: E402
from translator.hardware import recommend  # noqa: E402
from translator.languages import detect_script  # noqa: E402
from translator.subtitles import (Cue, build_cues, fix_timing, read_srt, sentences, split_long,  # noqa: E402
                                  width, wrap, write_ass, write_srt)
from translator.translate import leaks, parse_numbered  # noqa: E402


class Languages(unittest.TestCase):
    def test_detect(self):
        self.assertEqual(detect_script("まず、デバイスマネージャーを開いて"), "ja")
        self.assertEqual(detect_script("測試設備的探針卡需要每週校正一次"), "zh-TW")
        self.assertEqual(detect_script("Qt的信號與槽"), "zh-TW")
        self.assertEqual(detect_script("Make sure you don't block the main thread"), "en")
        self.assertEqual(detect_script("0x80070005 !!"), "en")  # 'x' is a letter
        self.assertIsNone(detect_script("12:30 -- 100%"))
        self.assertEqual(detect_script("안녕하세요"), "auto")


class Chinese(unittest.TestCase):
    def test_simplified_converted(self):
        self.assertTrue(looks_simplified("软件信号"))
        self.assertEqual(to_traditional("软件 信号 鼠标"), "軟體 訊號 滑鼠")

    def test_traditional_untouched(self):
        text = "請確保不要干擾主執行緒"
        self.assertFalse(looks_simplified(text))
        self.assertEqual(to_traditional(text), text)


class Wrapping(unittest.TestCase):
    def test_short_line(self):
        self.assertEqual(wrap("Hello there", 42), ["Hello there"])

    def test_english_breaks_at_comma(self):
        lines = wrap("Make sure you don't block the main thread, otherwise the UI will freeze.", 42)
        self.assertEqual(lines, ["Make sure you don't block the main thread,", "otherwise the UI will freeze."])

    def test_english_long_needs_three_lines(self):
        lines = wrap("If you connect a signal to a slot across threads, Qt will queue the call automatically.", 42)
        self.assertEqual(len(lines), 3)
        self.assertTrue(all(width(l) <= 42 for l in lines))

    def test_uneven_comma_not_used(self):
        lines = wrap("Yes, if you connect a signal to a slot across two threads it works.", 42)
        self.assertEqual(len(lines), 2)
        self.assertNotEqual(lines[0], "Yes,")

    def test_cjk_prefers_punctuation_and_kinsoku(self):
        lines = wrap("如果你在不同執行緒之間連接訊號與槽，Qt 會自動將呼叫排入佇列。", 36)
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].endswith("，"))
        for l in lines:
            self.assertNotIn(l[0], "、。，")

    def test_no_break_inside_words(self):
        for text in ("今日はドライバーのインストール方法について説明します。",
                     "如果未被識別，請更換線材或試著接在其他埠上。"):
            lines = wrap(text, 36)
            self.assertEqual(len(lines), 2, lines)
            self.assertFalse(any(a.endswith("インストー") for a in lines), lines)
        self.assertEqual(wrap("如果未被識別，請更換線材或試著接在其他埠上。", 36)[0], "如果未被識別，")

    def test_ascii_word_not_split(self):
        lines = wrap("これは管理者権限がないときによく起こる問題でエラーコード0x80070005が出ます。", 30)
        self.assertTrue(any("0x80070005" in l for l in lines))


class Cues(unittest.TestCase):
    def test_merge_fragments(self):
        segs = [(0.0, 1.5, "If you connect a signal"), (1.6, 3.0, "to a slot across threads,"),
                (3.1, 5.0, "Qt queues the call."), (6.0, 8.0, "Next sentence.")]
        cues = build_cues(segs, "en")  # the three fragments form one sentence
        self.assertEqual(len(cues), 2)
        self.assertEqual(cues[0].src, "If you connect a signal to a slot across threads, Qt queues the call.")
        self.assertEqual((cues[0].start, cues[0].end), (0.0, 5.0))

    def test_no_merge_after_sentence_end_or_pause(self):
        segs = [(0.0, 1.0, "First."), (1.1, 2.0, "Second"), (4.0, 5.0, "after a pause")]
        self.assertEqual([c.src for c in build_cues(segs, "en")], ["First.", "Second", "after a pause"])

    def test_split_long(self):
        text = "這是第一句話，內容比較長一點。這是第二句話，也有一些內容。這是第三句話，還有更多的內容要說。"
        cues = build_cues([(0.0, 12.0, text)], "zh-TW")
        self.assertGreater(len(cues), 1)
        self.assertAlmostEqual(cues[0].start, 0.0)
        self.assertAlmostEqual(cues[-1].end, 12.0)
        self.assertTrue(all(width(c.src) <= 72 for c in cues))

    def test_long_sentence_kept_whole_then_split_after_translation(self):
        src = "まず、デバイスマネージャーを開いて、USBデバイスが認識されているか確認してください。"
        cues = build_cues([(7.4, 15.2, src)], "ja")
        self.assertEqual(len(cues), 1)  # one sentence: translated as a whole
        cues[0].tgt = "First, open Device Manager and check whether the USB device is recognized by Windows correctly."
        parts = split_long(cues, "en", "ja")
        self.assertEqual(len(parts), 2)
        self.assertEqual((parts[0].start, parts[-1].end), (7.4, 15.2))
        self.assertTrue(all(width(p.tgt) <= 84 and p.src for p in parts))
        self.assertEqual("".join(p.src for p in parts), src)

    def test_source_split_at_comma_and_rejoined(self):
        src = "這個程式可以把影片裡的語音轉成文字，再翻譯成其他語言。"
        cues = build_cues([(4.9, 12.0, src)], "zh-TW")
        cues[0].tgt = ("This program can convert the audio in the video into text "
                       "and then translate it into other languages.")
        parts = split_long(cues, "en", "zh-TW")
        self.assertEqual(parts[0].src, "這個程式可以把影片裡的語音轉成文字，")
        self.assertEqual(sentences(parts, "zh-TW", "en"), [(4.9, src, cues[0].tgt)])

    def test_fix_timing_no_overlap(self):
        cues = [Cue(0.0, 0.3, "a", "很長的一句翻譯文字需要更多時間閱讀"), Cue(1.0, 2.0, "b", "b")]
        fix_timing(cues, "zh-TW")
        self.assertLessEqual(cues[0].end, 0.95 + 1e-9)
        self.assertGreater(cues[0].end, 0.3)


class Files(unittest.TestCase):
    def test_srt_roundtrip_and_ass(self):
        cues = [Cue(1.0, 2.5, "こんにちは。", "Hello."), Cue(3.0, 4.0, "さようなら。", "Goodbye.")]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "t.srt"
            write_srt(p, cues, "en")
            back = read_srt(p)
            self.assertEqual([(c.start, c.end, c.tgt) for c in back], [(1.0, 2.5, "Hello."), (3.0, 4.0, "Goodbye.")])
            a = Path(d) / "t.ass"
            write_ass(a, cues, "en", "ja", bilingual=True, width_px=1280, height_px=720)
            text = a.read_text(encoding="utf-8-sig")
            self.assertIn("PlayResX: 1280", text)
            self.assertIn("{\\rOrig}こんにちは。\\N{\\r}Hello.", text)

    def test_glossary(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "g.tsv"
            p.write_text("# comment\nen | ja | zh-TW\ndriver | ドライバー | 驅動程式\nprobe card | プローブカード | 探針卡\n",
                         encoding="utf-8")
            g = Glossary.load(p)
            self.assertEqual(g.terms_for("Install the Drivers now", "en", "zh-TW"), [("driver", "驅動程式")])
            self.assertEqual(g.terms_for("測試設備的探針卡", "zh-TW", "ja"), [("探針卡", "プローブカード")])
            self.assertEqual(g.terms_for("ドライバーを入れる", "auto", "en"), [("ドライバー", "driver")])
            self.assertEqual(g.terms_for("screwdriver", "en", "ja"), [])


class Translation(unittest.TestCase):
    def test_parse_numbered(self):
        self.assertEqual(parse_numbered("1|Hello\n2｜世界\nnoise\n 3 | x"), {1: "Hello", 2: "世界", 3: "x"})

    def test_leaks(self):
        self.assertTrue(leaks("メインスレッドをブロックしないで、否则UIが凍結します", "ja", "en"))
        self.assertTrue(leaks("好了，今天就講到這裡", "ja", "zh-TW"))
        self.assertFalse(leaks("今日はここまでです。", "ja", "zh-TW"))
        self.assertTrue(leaks("Hello 世界", "en", "zh-TW"))
        self.assertFalse(leaks("今天就到這裡。", "zh-TW", "ja"))


class Hardware(unittest.TestCase):
    def hw(self, **kw):
        base = {"ram_gb": 16, "cores": 4, "threads": 8, "gpu": "", "vram_gb": 0.0, "nvidia": False,
                "apple_silicon": False, "cuda_libs": False}
        base.update(kw)
        return base

    def test_this_laptop(self):
        r = recommend(self.hw())
        self.assertEqual((r["llm_model"], r["whisper_model"], r["whisper_device"]), ("qwen3:8b", "small", "cpu"))

    def test_tiers(self):
        self.assertEqual(recommend(self.hw(ram_gb=8))["llm_model"], "qwen3:4b")
        self.assertEqual(recommend(self.hw(ram_gb=64, cores=16))["llm_model"], "qwen3:30b")
        big = recommend(self.hw(nvidia=True, gpu="RTX 4080", vram_gb=16, cuda_libs=True))
        self.assertEqual((big["llm_model"], big["whisper_model"], big["whisper_device"]),
                         ("qwen3:14b", "large-v3-turbo", "cuda"))
        nolibs = recommend(self.hw(nvidia=True, gpu="RTX 3060", vram_gb=12, cuda_libs=False))
        self.assertEqual(nolibs["whisper_device"], "cpu")


if __name__ == "__main__":
    unittest.main()
