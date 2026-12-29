"""Offline, evidence-neutral query triage. Read UTF-8 lines or a JSON array."""
import argparse
from functools import lru_cache
import json
from pathlib import Path
import re
import sys
import unicodedata


def phrase(en, zh):
    # ASCII boundaries keep English terms recognisable next to Chinese text.
    return re.compile(r"(?a:\b(?:" + en + r")\b)|(?:" + zh + r")", re.I)


SPEC = re.compile(
    r"(?<![A-Za-z0-9])(?:\d+/\d+\s*(?:NPT|BSP[PT]?)|(?:NPT|PT|G|R|BSP[PT]?)\s*\d+/\d+|"
    r"Ø?\d+(?:[./]\d+)?(?:\s*|[-‑])(?:mm|cm|inch(?:es)?|in\.|bar|psi|kg|kpa|毫米|英寸|"
    r"m?ah|kv|mv|v|ma|a|kw|w|[kmg]?hz|gb|tb|rpm|毫升|千克|升|lit(?:re|er)s?)|"
    r"\d+(?:\.\d+)?\s*%|nl/min)(?![A-Za-z0-9])", re.I)
MODEL = re.compile(
    r"(?<![A-Za-z0-9])(?:[A-Za-z]{1,10}\s?\d+(?:[-.][A-Za-z0-9]+)+|"
    r"[A-Z]{2,5} \d+[A-Za-z]{1,3}|[A-Za-z]{1,10}-?\d+[A-Za-z]*|\d{3,}-\d+)(?![A-Za-z0-9])")
NEGATIVE = re.compile(
    r"(?:(?a:\b(?:not(?! only)|without|exclude|except|no need for|don't want)\b)|"
    r"不要|不用|不买|不需要|不考虑|排除|不是|並非|非原版)"
    r"[^,;.!?。！？；、]*?(?=$|[,;.!?。！？；、]|(?a:\b(?:but|instead|how|why|what)\b)|但|只想|而是|如何|怎么)", re.I)
DEFINITION = phrase(r"what (?:is|are|does|do|means?)|meaning|definition|define|what's", "什么是|什麼是|什么意思|的定义")
PRICE = phrase(r"prices?|costs?|pricing|fees?", "价格|價格|定价|成本|收费|收費")
EXPLANATION = phrase(r"calculat(?:ed?|ion)|breakdown|determine[ds]?|works?|factors?|"
                     r"set (?:the )?prices?|total cost of ownership|reduce|estimate|budgeting", "决定|构成|计算|定价|影响|节省|降低")
COMPARE = phrase(r"vs\.?|versus|compar(?:e|ing|ison)|differences?|tell .+? from|better than|pros and cons",
                 "区别|區別|差异|差異|比较|比較|对比|對比|哪[个個]好")
PURCHASE = phrase(r"suppliers?|manufacturers?|vendors?|factories|factory(?!\s+reset)|wholesal(?:e|ers?)|"
                  r"bulk(?!\s+density)|OEM|ODM|MOQ|RFQ|quotations?|quotes?|\d+\s*(?:pcs|pieces|units)",
                  "供应商|供應商|厂家|廠家|批发|批發|询价|詢價|报价|報價|采购|採購|起订量|打样")
TRANSACT = phrase(r"buy|purchase|order now|checkout|prices?|pricing|for sale|costs?|fees?|how much (?:is|are|for)|"
                  r"book now|(?:book|reserve|schedule) (?:a|an|my|your)|in stock|where to shop",
                  "购买|購買|买|買|订购|訂購|下单|售价|价格|價格|多少钱|预约(?!系统|平台|软件|功能)|預約(?!系統|平台|軟體|功能)|预订|預訂|哪[里裡儿]有[卖賣]|怎么收费|如何收费|收费标准|收費標準")
TRIAL = phrase(r"free trial|try for free|demo request|(?:request|schedule|book) (?:a )?demo",
               "免费试用|免費試用|申请试用|申请演示|預約演示|预约演示")
LOCAL = phrase(r"near me|nearby|in my area", "附近|周边的|周邊的")
# The surrounding task changes the meaning of these two buying modifiers.
# Suppress only the ambiguous span, leaving actual vendors and RFQs intact.
BATCH = re.compile(r"\bbulk\s+(?:[\w-]+\s+){0,2}(?:resiz|edit|renam|convert|conver[s]|upload|"
                   r"download|export|import|delet|compress|updat|process|send|migrat|replac)[a-z]*\b", re.I)
CITATION = re.compile(
    r"\b(?:(?:famous|literary|inspirational|motivational|funny|love|movie|book|positive|short|"
    r"thought.provoking)\s+quot(?:es?|ations?)|quotes? (?:about|of the day|from (?:a book|a film|a poem))|"
    r"quot(?:e|ation) marks?|quote (?:a|an|the) (?:author|source|passage|text|book|article))\b", re.I)
MEASURE = phrase(r"how much (?:weight|space|clearance|power|pressure|material|time|storage|load|torque)|weigh",
                 "多重|多大空间|多少间隙|承重多少")
EXPENSE = phrase(r"(?:is|are) .{1,100} expensive|cost of (?:making|building|assembling)", "自制成本|制作成本")
NAV = phrase(r"log ?in|sign ?in|my account|customer portal|order status", "登录|登入|登錄|客户中心|我的订单")
AFTER = phrase(r"bought|purchased|after checkout|already paid|my order|after (?:a |the )?(?:free )?trial",
               "已付|已购|已購|买完|買完|购买后|購買後|付款后|试用后|試用後")
FAULT = phrase(r"open|download|can[’']t|cannot|missing|fail(?:ed)?|find|access|error|broken|where|return|exchange", "打不开|打不開|无法|無法|失败|失敗|下载|開啟|打开|找不到|换货")
HELP = phrase(r"refunds?|returns? policy|after.sales|customer support|cancel (?:my |a |the )?(?:subscription|appointment|booking)",
              "售后|售後|退款|退货|取消订阅|取消訂閱|取消预约|取消預約")
READ = phrase(r"books?|ebooks?|novels?|fiction|series|reading (?:list|order)", "书|書|小说|小說|读物|讀物|阅读|閱讀|哪本|哪一本|精读笔记|精讀筆記")
SELECT = phrase(r"best|recommend(?:ed)?|recommendations?|beginners?|completed|translated|reading (?:order|list)|read|like|choose|similar",
                "书单|書單|推荐|推薦|入门|入門|路线|路線|看什么|先读|先讀|哪本|哪一本|选书|選書|怎么选|怎样选|阅读顺序|閱讀順序")
TECH = phrase(r"how (?:to|do|can|far|fast|long)|best way to|factory reset|dimensions?|specs?|specifications?|datasheets?|sizes?|troubleshoot(?:ing)?|"
              r"leak(?:ing|s)?|applications?|compatib(?:le|ility)|bulk density|thread(?:s|ed)?|installation|measure|fix|errors?|fail(?:ed|ure)|"
              r"calibrat(?:e|ion)|wiring|pinout|diagnos(?:e|tics)|malfunction|setup instructions|migrate|data migration",
              "如何|怎样|怎么|排查|兼容|尺寸|故障|规格|参数|安装|配置|失败|打不开|无法|重试|接线|校准|适配|維修|维修|迁移数据|数据迁移")
CHOICE = phrase(r"best(?! way to)|recommended|recommendations?|choos(?:e|ing)|select(?:ing|ion)?|which|alternatives?|suitable for|what to look for",
                "挑选|选购|選購|怎么选|怎麼選|選型|选型|推荐|推薦|适合哪|哪款|如何选择")
ATTRIBUTE = phrase(r"weight|capacity|speed|range|payloads?|durability|performance|manuals?|temperature|"
                   r"power consumption|battery life|frequency response|tolerance|resistance|runtime|output voltage|accuracy|resolution",
                   "重量|载重|容量|功率|工作温度|速度|续航|电流|电压|精度|转速|分辨率|说明书")
OPERATION = phrase(r"can (?:a|an|the|my|i|you)|repair(?! (?:lab|shop|center))|install|replace|configure|connect|mount|reset|adjust",
                   "能否|能不能|可不可以|更换|替换|裝配|装配|连接")
LEARN = phrase(r"tutorials?|guides?|why|examples?|book reviews?|explain|overview|introduction", "为什么|為什麼|原理|教程|概念|概述|书评")
BEST = phrase(r"best|top|leading", "最好|最佳")
PRODUCT = re.compile(r"[a-z]{2,}|[\u3400-\u9fff]{2,}", re.I)
FILLER = re.compile(r"\b(?:how|i|a|an|for|the|of|to|by|from|we|in|and|need|need a|request|best|local|near|me|please|want|looking|"
                    r"what|which|is|are|can|do|you|should|my|some|where|does|now|only|much|cheap|low|list|get|help|it|one|this|that|any|more|could|give|us|your|find|send)\b|"
                    r"怎么|如何|一个|请问|什么|多少|哪里|我要|我想|想要|请|有没有|需要", re.I)
INTENTS = ("support", "navigation", "procurement", "transaction", "comparison",
           "selection", "technical", "learning", "unknown")


def matches(pattern, text):
    return list(dict.fromkeys(m[0] for m in pattern.finditer(text)))


@lru_cache(maxsize=32)
def catalog_pattern(kind, entries):
    # Escape literal entries and prefer a complete SKU to any nested token.
    phrases = []
    for name in sorted(set(entries), key=lambda s: (-len(s), s)):
        pattern = re.escape(name)
        if kind == "products" and re.search(r"[a-z]{3}$", name, re.I):
            pattern += r"(?:es)?" if name.lower().endswith(("s", "x", "ch", "sh")) else "s?"
        if name[0].isascii() and name[0].isalnum():
            pattern = (r"(?<![a-z0-9-])" if kind == "models" else r"(?<![a-z0-9])") + pattern
        if name[-1].isascii() and name[-1].isalnum():
            pattern += r"(?![a-z0-9]|[-.][a-z0-9])" if kind == "models" else r"(?![a-z0-9])"
        phrases.append(pattern)
    return re.compile("|".join(phrases), re.I)


def compile_catalog(catalog):
    if not isinstance(catalog, dict) or set(catalog) - {"products", "models", "uses", "attributes", "brands", "titles", "services"}:
        raise ValueError("catalog requires named term lists")
    compiled = {}
    for kind, entries in catalog.items():
        if (not isinstance(entries, list) or len(entries) > 1000 or
                any(not isinstance(s, str) or not s.strip() or len(s) > 120 for s in entries)):
            raise ValueError("catalog lists allow up to 1000 strings of 1–120 characters")
        if entries:
            names = tuple(" ".join(unicodedata.normalize("NFKC", s).split()) for s in entries)
            compiled[kind] = catalog_pattern(kind, names)
    return compiled


def has_object(text):
    return bool(PRODUCT.search(FILLER.sub(" ", text)))


def classify(query, context=None):
    return _classify(query, context, {})


def _classify(query, context, defaults):
    if not isinstance(query, str) or not query.strip() or len(query) > 2000:
        raise ValueError("query must be 1–2000 characters")
    if context is None:
        context = {}
    if not isinstance(context, dict):
        raise ValueError("context must be an object")
    text = unicodedata.normalize("NFKC", query)
    compatibility_change = text != query
    review = []
    if compatibility_change:
        review.append("兼容字符发生折叠，核对原词")
    text = " ".join(text.split())
    negated = matches(NEGATIVE, text)
    positive = NEGATIVE.sub(" ", text)
    catalog = compile_catalog(context["catalog"]) if "catalog" in context else defaults
    hits = {kind: found for kind, pattern in catalog.items() if (found := matches(pattern, positive))}
    specs = matches(SPEC, positive)
    remainder = catalog["models"].sub(" ", positive) if "models" in catalog else positive
    models = list(dict.fromkeys(hits.get("models", []) + matches(MODEL, SPEC.sub(" ", remainder))))
    # Keep model case and separators in retrieval keys, including excluded models.
    model_pattern = MODEL.pattern
    if "models" in catalog:
        model_pattern = "(?i:" + catalog["models"].pattern + ")|" + model_pattern
    key = "".join(part if i % 2 else part.lower()
                  for i, part in enumerate(re.split(f"({model_pattern})", text)))
    signals = {}

    def add(name, values):
        if values:
            signals[name] = list(dict.fromkeys(signals.get(name, []) + values))

    after, fault = matches(AFTER, positive), matches(FAULT, positive)
    add("support", matches(HELP, positive) + (after + fault if after and fault else []))
    add("navigation", matches(NAV, positive))
    definition = matches(DEFINITION, positive)
    if PRICE.search(positive):
        # Asking for a price differs from asking how a price is set.
        explanation = matches(EXPLANATION, positive)
        if explanation:
            definition = explanation
        elif not re.search(r"definition|meaning|定义|什么意思", positive, re.I):
            definition = []
    comparison = matches(COMPARE, positive)
    batch = matches(BATCH, positive)
    citation = matches(CITATION, positive)
    commercial = CITATION.sub(" ", BATCH.sub(" ", positive))
    trial = matches(TRIAL, positive)
    purchase = matches(PURCHASE, commercial)
    # A naked procurement modifier does not identify a purchase object.
    object_text = TRANSACT.sub(" ", PURCHASE.sub(" ", TRIAL.sub(" ", positive)))
    if purchase and (models or has_object(object_text)):
        add("procurement", purchase)
        comparison += matches(BEST, positive)
    elif purchase:
        review.append("采购修饰词缺少明确对象")
    rfq = context.get("verified_rfq")
    if rfq:
        if (isinstance(rfq, dict) and len(models) == 1 and rfq.get("model") == models[0]
                and isinstance(rfq.get("reference"), str) and rfq["reference"].strip()):
            add("procurement", ["已核询价 " + rfq["reference"]])
        else:
            review.append("询价编号或型号未唯一匹配")
    if models or has_object(object_text):
        add("transaction", matches(TRANSACT, TRIAL.sub(" ", positive)))
        add("selection", trial)
    local = matches(LOCAL,positive) if has_object(LOCAL.sub(" ", object_text)) else []
    add("selection", local)
    add("comparison", comparison)
    if READ.search(positive):
        add("selection", matches(SELECT, positive))
    if has_object(CHOICE.sub(" ", object_text)) or models:
        add("selection", matches(CHOICE, positive))
    attributes = matches(ATTRIBUTE, positive)
    operations = matches(OPERATION, positive)
    if not (models or hits.get("products") or has_object(ATTRIBUTE.sub(" ", OPERATION.sub(" ", object_text)))):
        attributes, operations = [], []
    add("technical", models + specs + matches(TECH, positive) + attributes + operations + matches(MEASURE, positive) + batch)
    if citation and not purchase:
        definition = citation
    if EXPENSE.search(positive) and not purchase and not comparison:
        definition = matches(EXPENSE, positive)
    add("learning", definition + matches(LEARN, positive))
    weak = bool(trial or local)
    if trial:
        review.append("试用或演示不证明付费购买")
    if local:
        review.append("核实服务地点与可预约范围")
    if "attributes" in hits and (models or hits.get("products")):
        add("technical", hits["attributes"])
    objects = [s for k in ("products", "services", "titles") for s in hits.get(k, [])]
    if not signals and objects:
        add("selection", objects + hits.get("uses", []))
        weak = True
        review.append("仅从目录对象推测选型，确认具体用途与读者任务")

    if (definition and not comparison and not ({"support", "navigation"} & signals.keys())
            and not (attributes and re.search(r"\bof\b|的", positive, re.I))):
        intent = "learning"
    elif comparison and PRICE.search(positive) and not ({"support", "navigation", "procurement"} & signals.keys()):
        intent = "comparison"
    else:
        intent = next((name for name in INTENTS if name in signals), "unknown")
    if intent == "unknown":
        review.append("缺少清晰任务")
    if len(signals) > 1:
        review.append("多种意图重叠，核对主任务")
    if negated:
        review.append("确认否定范围")
    if models:
        review.append("核对料号、版本与适用范围")
        if intent == "technical" and models == [positive.strip()]:
            review.append("纯型号可能用于采购，先核对同型号的真实询价")
    if intent in ("procurement", "transaction"):
        review.append("核对市场、供货或交付权利")
    if intent == "technical" and (attributes or hits.get("attributes")) and not models and not TECH.search(positive):
        review.append("只有属性线索，核对是否确实在问规格")
        weak = True
    confidence = ("unknown" if intent == "unknown" else "tentative"
                  if weak or len(signals) > 1 or negated or models or compatibility_change else "strong")
    rationale = "命中：" + "、".join(signals[intent]) if intent in signals else "未找到明确对象与任务"
    result = {"raw": query, "key": key, "models": models, "specs": specs, "intent": intent,
              "signals": signals, "negated": negated, "review": review, "confidence": confidence,
              "catalog_hits": hits, "rationale": rationale}
    if "override" in context:
        lock = context["override"]
        if (not isinstance(lock, dict) or lock.get("intent") not in INTENTS
                or not isinstance(lock.get("reason"), str) or not lock["reason"].strip()):
            raise ValueError("override requires intent and reason")
        result.update(intent=lock["intent"], confidence="confirmed", suggested=intent, rationale=lock["reason"],
                      override={"intent": lock["intent"], "reason": lock["reason"]})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", nargs="?", default="-", help="UTF-8 file, or - for stdin")
    parser.add_argument("--json", action="store_true", help="read a JSON array")
    parser.add_argument("--catalog", type=Path, help="site vocabulary JSON file")
    args = parser.parse_args()
    try:
        defaults = compile_catalog(json.loads(args.catalog.read_text(encoding="utf-8-sig"))) if args.catalog else {}
        text = (sys.stdin.buffer.read() if args.input == "-" else Path(args.input).read_bytes()).decode("utf-8-sig")
        json_input = args.json or args.input.lower().endswith(".json")
        if json_input:
            items = json.loads(text)
            if not isinstance(items, list):
                parser.error("Expected a JSON array")
        else:
            items = text.splitlines()
        output = []
        for i, item in enumerate(items, 1):
            if not json_input and not item.strip():
                continue
            try:
                if isinstance(item, dict):
                    result = _classify(item.get("query"), item.get("context"), defaults)
                else:
                    result = _classify(item, None, defaults)
                output.append({"index": i, **result})
            except ValueError as exc:
                parser.error(f"Item {i}: {exc}")
    except (OSError, ValueError):
        parser.error("Cannot read input. Check the file, UTF-8 encoding and JSON syntax.")
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
