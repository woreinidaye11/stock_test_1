"""Keep user-visible names, templates and the offline bundle consistent."""
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]


class LanguageTests(unittest.TestCase):
    def test_numbered_arguments_and_labels(self):
        src = (ROOT / "english.js").read_text(encoding="utf8")
        labels = json.loads(src.split("Object.freeze(", 1)[1].rsplit(");", 1)[0])
        for key, text in labels.items():
            self.assertNotRegex(text, r"[\u3400-\u9fff]", key)
            self.assertEqual(sorted(re.findall(r"\{\d+\}", key)),
                             sorted(re.findall(r"\{\d+\}", text)), key)
        for key in ["看图五步", "自选看板", "信号追踪", "批量筛选", "涨幅前三", "跌幅前三",
                    "平均净收益", "偏空观察 · 反向 ETF", "给我提示", "胜率第一", "仅观察"]:
            self.assertTrue(labels.get(key), key)

    def test_pages_and_offline_bundle(self):
        for name in ("live.html", "storage.html", "index.html"):
            page = (ROOT / name).read_text(encoding="utf8")
            self.assertEqual(page.count('data-lang="en"'), 1)
            self.assertEqual(page.count('data-lang="zh-CN"'), 1)
            self.assertLess(page.index('src="english.js"'),page.index('src="language.js"'))
        for asset in ("english.js", "language.js", "language.css"):
            self.assertIn(asset,(ROOT / "sw.js").read_text(encoding="utf8"))
