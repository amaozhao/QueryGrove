import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts.intent import classify


ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "tests/fixtures/intent.json"


def cases():
    return json.loads(CASES.read_text(encoding="utf-8"))


class IntentTests(unittest.TestCase):
    def test_cold_start_catalog(self):
        catalog = {"products":["bench vise", "vise", "防静电工作台", "soldering station", "humidity sensor"],
                   "models":["Orbit 7X", "Orbit 300", "HK-04B", "水星 A12"], "uses":["repair lab", "车间"],
                   "attributes":["thermal drift", "耐腐蚀"], "brands":["Orbit"]}
        for word, expected in [
            ("bench vises", "selection"), ("vise for a repair lab", "selection"),
            ("防静电工作台怎么选", "selection"), ("bench vise 耐腐蚀", "technical"),
            ("humidity sensor thermal drift", "technical"), ("ORBIT 7x", "technical"),
            ("Orbit 300", "technical"), ("水星 A12 怎么接线", "technical"),
            ("HK-04B manual", "technical"), ("Orbit 7X vs Orbit 300", "comparison"),
            ("bench vise supplier", "procurement"), ("how to install a bench vise", "technical"),
            ("how to select a soldering station", "selection"), ("what is a bench vise", "learning"),
            ("where can I buy a bench vise", "transaction"), ("soldering station tutorial", "learning"),
            ("not a bench vise, how to measure the flange", "technical"),
            ("repair lab", "unknown"), ("Orbit", "unknown"), ("revise", "unknown"),
            ("not a bench vise", "unknown"), ("thermal drift", "unknown"),
        ]:
            with self.subTest(word=word):
                item = classify(word, {"catalog":catalog})
                self.assertEqual(item["intent"], expected)
                self.assertTrue(item["rationale"])
        self.assertEqual(classify("bench vises")["intent"], "unknown")
        guess = classify("Bench vises", {"catalog":catalog})
        self.assertEqual(guess["catalog_hits"]["products"], ["Bench vises"])
        self.assertEqual(guess["confidence"],"tentative")
        self.assertEqual(classify("ORBIT 7x", {"catalog":catalog})["models"],["ORBIT 7x"])
        self.assertEqual(classify("水星 A12", {"catalog":catalog})["models"], ["水星 A12"])
        self.assertEqual(classify("not a bench vise", {"catalog":catalog})["catalog_hits"], {})

    def test_general_tasks_and_ambiguous_phrases(self):
        for query, expected in [
            ("ZX 42B operating temperature", "technical"), ("lens 85mm aperture", "technical"),
            ("router 12V 2A", "technical"), ("mass flow meter calibration", "technical"),
            ("flowmeter specifications", "technical"), ("microphone frequency response", "technical"),
            ("which backpack should I choose", "selection"), ("best portable microscope", "selection"),
            ("如何挑选扫描仪", "selection"), ("SATA 硬盘读写速度", "technical"),
            ("how much does a drum kit cost", "transaction"), ("how to reduce printing costs", "learning"),
            ("OEM", "unknown"), ("2026", "unknown"), ("best", "unknown"), ("7X", "unknown"),
            ("price", "unknown"), ("which", "unknown"), ("speed", "unknown"),
            ("sleeve 15cm", "technical"), ("can a tablet read EPUB files", "technical"),
            ("盆栽缺水怎么办", "technical"), ("塑料件采购渠道", "procurement"),
            ("can I get a quote?", "unknown"), ("best supplier near me", "unknown"),
            ("can you help", "unknown"), ("how much does it cost", "unknown"),
            ("which one is best", "unknown"), ("bulk price", "unknown"),
            ("What is the speed of the motor?", "technical"),
            ("how to return a speaker I bought", "support"),
            ("compare laser printer costs", "comparison"),
            ("best way to clean a valve", "technical"),
        ]:
            with self.subTest(query=query):
                self.assertEqual(classify(query)["intent"], expected)
        self.assertEqual(classify("router 12V 2A")["specs"], ["12V","2A"])
        self.assertEqual(classify("a 5-inch display")["models"], [])
        self.assertEqual(classify("a 5-inch display")["specs"], ["5-inch"])
        self.assertIn("ZX 42B", classify("ZX 42B specifications")["models"])
        for catalog in ("wrong", {"products":"one"}, {"brands":[""]}, {"other":["bad"]}):
            with self.assertRaises(ValueError):
                classify("query", {"catalog":catalog})

    def test_catalog_cli(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / "catalog.json"
            p.write_text(json.dumps({"products":["contact lens"]}))
            cli = [sys.executable, "-B", str(ROOT / "scripts/intent.py"), "--catalog", str(p)]
            run = subprocess.run(cli,input="contact lens\n",capture_output=True,text=True,check=True)
            self.assertEqual(json.loads(run.stdout)[0]["intent"], "selection")
            p.write_text('{"products":"private"}')
            run = subprocess.run(cli,input="private\n",capture_output=True,text=True)
            self.assertNotEqual(run.returncode,0)
            self.assertNotIn("private",run.stderr)

    def test_documented_cases(self):
        rows = list(cases())
        self.assertEqual([k for k, _, _ in rows],
                         [f"{n:02}" for n in range(1, 51)] + [f"N{n:02}" for n in range(1, 13)])
        results = {}
        for code, query, expected in rows:
            context = {}
            if code == "N05":
                context = {"verified_rfq": {"reference": "Q1", "model": "PKG12-10"}}
            with self.subTest(code=code, query=query):
                r = results[code] = classify(query, context)
                self.assertEqual(r["raw"], query)
                self.assertEqual(r["intent"], expected)
                if expected != "unknown":
                    self.assertTrue(r["signals"][expected])
        self.assertEqual(results["03"]["models"], ["1507-3"])
        self.assertIn("procurement", results["12"]["signals"])
        for code in ("13", "26", "N01"):
            self.assertNotIn("procurement", results[code]["signals"])
        self.assertEqual(results["17"]["models"], ["PKG12-10"])
        self.assertNotEqual(results["19"]["key"], results["20"]["key"])
        self.assertNotEqual(results["19"]["models"], results["21"]["models"])
        self.assertEqual(results["22"]["specs"], ["1/4 NPT", "G1/4"])
        self.assertFalse(results["25"]["models"])
        self.assertIn("c++", results["48"]["key"])
        self.assertEqual(results["N07"]["models"], ["PL8-02"])
        self.assertIn("PL8-03", results["N07"]["negated"][0])
        self.assertIn("原书", results["N10"]["negated"][0])
        self.assertTrue(results["N01"]["negated"])
        self.assertTrue(results["50"]["review"])

    def test_synthetic_purchase_signals(self):
        labels = "supplier manufacturer factory wholesale bulk OEM".split()
        examples = [f"model D{n:03} drone case {labels[(n-1) % 6]}" for n in range(1, 57)]
        examples.append("stainless steel pneumatic fittings manufacturer")
        self.assertEqual(len(examples), 57)
        for text in examples:
            with self.subTest(text=text):
                self.assertEqual(classify(text)["intent"], "procurement")

    def test_other_products_and_negative_phrases(self):
        checks = {
            "OEM titanium bolts": "procurement",
            "Best bearing SUPPLIERS for distributors": "procurement",
            "how to compare two motor drivers": "comparison",
            "not a buyer, how to measure cylinder stroke": "technical",
            "book review": "learning",
            "bulk density of sand": "technical",
            "factory reset sensor": "technical",
            "Best books on embedded systems for beginners": "selection",
            "为什么需要类型检查": "learning",
            "已购买的课程无法打开": "support",
            "固件下载失败如何排查": "technical",
            "气缸密封圈厂家批发": "procurement",
            "訂購電子書": "transaction",
            "怎样选择入门书籍": "selection",
            "单元测试和集成测试的区别": "comparison",
            "What is a supplier?": "learning",
            "supplier": "unknown",
            "bulk": "unknown",
            "RFQ": "unknown",
            "mapping": "unknown",
            "what is the price of a steel tube": "transaction",
            "how is the price of a steel tube calculated": "learning",
            "如何确定价格构成": "learning",
            "空压机价格": "transaction",
        }
        for query, expected in checks.items():
            with self.subTest(query=query):
                self.assertEqual(classify(query)["intent"], expected)

    def test_binding_override_and_units(self):
        context = {"verified_rfq": {"model":"MR5-02", "reference":"lead-1"}}
        self.assertEqual(classify("MR5-02", context)["intent"], "procurement")
        for other in ("MR5-03", "mr5-02", "MR 5-02"):
            self.assertEqual(classify(other, context)["intent"], "technical")
        self.assertEqual(classify("MR5-02")["intent"], "technical")
        self.assertEqual(classify("MR5-02", {"verified_rfq":True})["intent"], "technical")
        self.assertNotEqual(classify("MR5-02")["key"], classify("mr5-02")["key"])
        self.assertEqual(classify("ＰＬ８－０２")["raw"], "ＰＬ８－０２")
        self.assertTrue(classify("ＰＬ８－０２")["review"])
        self.assertEqual(classify("12/10 mm, 8 inch, PT1/4")["specs"], ["12/10 mm","8 inch","PT1/4"])
        override = {"override":{"intent":"selection","reason":"Reader confirmed"}}
        tagged = classify("AI handbook", override)
        self.assertEqual(tagged["intent"], "selection")
        self.assertEqual(tagged["confidence"], "confirmed")
        self.assertEqual(tagged["override"], override["override"])
        with self.assertRaises(ValueError):
            classify("AI handbook", {"override":{"intent":"selection"}})

    def test_cli(self):
        def run(data, *flags):
            return subprocess.run([sys.executable, "-B", str(ROOT / "scripts/intent.py"), *flags],
                                  input=data, text=True, capture_output=True)
        text = run("  AI\n\nbook review\n")
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertEqual([row["raw"] for row in json.loads(text.stdout)], ["  AI", "book review"])
        self.assertEqual([row["index"] for row in json.loads(text.stdout)], [1, 3])
        structured = run('["AI", {"query":"8 mm"}]', "--json")
        self.assertEqual(structured.returncode, 0, structured.stderr)
        self.assertEqual(len(json.loads(structured.stdout)), 2)
        invalid = run('[{"query":"private"},42]', "--json")
        self.assertNotEqual(invalid.returncode, 0)
        self.assertFalse(invalid.stdout)
        self.assertNotIn("private", invalid.stderr)


class QuantityTests(unittest.TestCase):
    def test_cost_estimation_and_non_price_questions(self):
        for query, expected in [
            ("how much weight can a camera mount hold", "technical"),
            ("how much does a lens weigh", "technical"),
            ("how much space is required for a classroom kit","technical"),
            ("how much does a drum kit cost","transaction"),
            ("is building a home server expensive","learning"),
            ("how much is a filter","transaction"),
        ]:
            with self.subTest(query=query):
                self.assertEqual(classify(query)["intent"],expected)


class CrossDomainTests(unittest.TestCase):
    def test_reader_consumer_service_and_software_tasks(self):
        for query, intent in [
            ("红楼梦阅读顺序", "selection"), ("奇幻系列閱讀順序", "selection"),
            ("recommended reading order for a trilogy", "selection"),
            ("CRM 免费试用", "selection"), ("payroll software free trial", "selection"),
            ("request a demo of the scheduling app", "selection"),
            ("项目排期系统申请演示", "selection"), ("nearby bicycle rental", "selection"),
            ("附近上门保洁预约", "transaction"), ("book a consultation", "transaction"),
            ("schedule a haircut", "transaction"), ("洗衣机维修收费标准", "transaction"),
            ("搬家怎么收费", "transaction"), ("收费是如何计算的", "learning"),
            ("搬家收费是如何计算的", "learning"), ("compare storage fees", "comparison"),
            ("猫粮哪里有卖", "transaction"), ("哪里可以买到植物奶", "transaction"),
            ("濾芯哪裡有賣", "transaction"), ("is a linen apron in stock", "transaction"),
            ("find yoga classes near me", "selection"), ("附近的自习室", "selection"),
            ("如何取消订阅", "support"), ("cancel my subscription", "support"),
            ("免费试用后无法登录", "support"), ("how to migrate calendar data", "technical"),
            ("从旧系统迁移数据", "technical"), ("not looking for a free trial, how do I export my notes", "technical"),
        ]:
            with self.subTest(query=query):
                self.assertEqual(classify(query)["intent"], intent)
        for query in ("app free trial", "附近的书店", "calendar software demo request"):
            self.assertEqual(classify(query)["confidence"], "tentative")
        for query in ("near me", "book now", "哪里有卖", "免费试用", "request a demo", "预约", "预约系统"):
            self.assertEqual(classify(query)["intent"], "unknown", query)

    def test_noncommercial_homonyms_preserve_real_procurement(self):
        for query, intent in [
            ("bulk image resizer", "technical"), ("software for bulk file renaming", "technical"),
            ("bulk export of customer records", "technical"), ("bulk email sender", "technical"),
            ("bulk convert PDF files", "technical"), ("bulk upload tutorial", "technical"),
            ("inspirational quotes for students", "learning"), ("famous quotes about courage", "learning"),
            ("best literary quotations", "learning"), ("quote of the day", "learning"),
            ("how to quote a source", "learning"), ("quotation marks in English", "learning"),
            ("wholesale coffee beans", "procurement"), ("bulk coffee beans", "procurement"),
            ("bulk order of photo frames", "procurement"), ("request a quote for custom boxes", "procurement"),
            ("bulk email software vendor", "procurement"), ("repair quotations for a printing press", "procurement"),
            ("bulk density definition", "learning"),
        ]:
            with self.subTest(query=query):
                result = classify(query)
                self.assertEqual(result["intent"], intent)
                if intent != "procurement":
                    self.assertNotIn("procurement", result["signals"])
        self.assertIn("vendor", classify("bulk email software vendor")["signals"]["procurement"])

    def test_optional_title_and_service_vocabulary(self):
        context={"catalog":{"services":["恢复训练","home tutoring"], "titles":["深海奇旅", "Last Spring"]}}
        for query in ("恢复训练","home tutoring", "深海奇旅","Last Spring"):
            row=classify(query,context)
            self.assertEqual((row["intent"],row["confidence"]),("selection","tentative"))
        self.assertEqual(classify("Last Spring price",context)["intent"],"transaction")
        self.assertEqual(classify("如何预约恢复训练",context)["intent"],"transaction")
        self.assertEqual(classify("not home tutoring",context)["intent"],"unknown")
