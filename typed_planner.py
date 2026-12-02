"""Classify a question with a local model, then compile the checked retail plan."""

import json
import re
import urllib.request

from analysis_engine import CATALOG, compile_sql, fold
from store import query


class PlanRejected(ValueError):
    """A question falls outside the supported analysis or needs clarification."""

    def __init__(self, message, *, reason_code="scope", plan_attempts=()):
        super().__init__(message)
        self.reason_code = reason_code
        self.plan_attempts = list(plan_attempts)
        self.model_calls = len(self.plan_attempts)


METRICS = {
    "orders": "count paid orders (số đơn hoàn tất, bao nhiêu đơn)",
    "buyers": "count unique buyers (bao nhiêu khách khác nhau đã mua)",
    "units": "sum quantities of individual items sold (bao nhiêu sản phẩm, số món bán ra)",
    "refund": "total money refunded (tiền trả lại cho khách, hoàn tiền)",
    "basket": "average paid value per order (mỗi đơn chi bao nhiêu, giá trị đơn trung bình)",
    "payment": "revenue by payment method (tiền mặt và thẻ, hình thức trả tiền)",
    "channel": "revenue by sales channel (cửa hàng, website và ứng dụng, kênh bán)",
    "category": "revenue by product category (nhóm hàng, danh mục hàng hóa)",
    "growth": "percent revenue change vs the previous calendar quarter (tăng hay giảm bao nhiêu phần trăm so với quý liền trước)",
    "cohort": "percent of unique buyers who have purchased before, grouped by coupon use (tỷ lệ khách mua lần nữa theo nhóm dùng mã và không dùng mã)",
}
SIGNALS = {
    "orders": (
        r"so don(?! vi\b)",
        r"bao nhieu don(?! vi\b)",
        "so giao dich dat hang",
        r"dem don(?! vi\b)",
        "order count",
    ),
    "buyers": (
        "khach rieng biet",
        "nguoi mua khac nhau",
        "khach khac nhau",
        "khach duy nhat",
        "nguoi mua duy nhat",
        "so khach",
        "distinct buyers",
    ),
    "units": (
        "so chiec",
        "so luong ban",
        "so mon ban",
        "san pham da ban",
        "units sold",
    ),
    "refund": ("hoan tien", "tra lai khach", "hoan lai", "tien da hoan", "refund"),
    "basket": ("trung binh", "binh quan", "moi don chi", "average order"),
    "payment": (
        "phuong thuc",
        "hinh thuc thanh toan",
        "method",
        "tien mat lan tien the",
    ),
    "channel": ("kenh", "website", "ung dung", "tai quay", "channel"),
    "category": ("danh muc", "nhom mat hang", "nhom hang", "category"),
    "growth": (
        "tang truong",
        "phan tram thay doi",
        "lien quy",
        "lien truoc",
        "quy truoc",
        "ky truoc",
        "growth",
    ),
    "cohort": ("quay lai", "da tung mua", "da mua truoc", "mua lan nua", "repeat"),
}
UNSUPPORTED = re.compile(
    r"\b(?:do tuoi|gioi tinh|loi nhuan|top\s*\d+|ban chay nhat|theo thang|theo tuan|"
    r"theo tinh|theo quan|theo thanh pho|theo tung san pham)\b"
)
REGIONS = {
    "": "all",
    "North": "mien bac|phia bac|north",
    "South": "mien nam|phia nam|south",
    "Central": "mien trung|central",
}
ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4}
PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": [*METRICS, "clarify"]},
        "q": {"type": "integer", "enum": [0, 1, 2, 3, 4]},
        "r": {"type": "string", "enum": list(REGIONS)},
    },
    "required": ["intent", "q", "r"],
    "additionalProperties": False,
}


def explicit_scope(question):
    text = fold(question)
    quarter_pattern = r"\b(?:quy\s*|q\s*)([0-9]+|[ivx]+)\b"
    matches = re.findall(quarter_pattern, text)
    quarters = {int(n) if n.isdecimal() else ROMAN.get(n, -1) for n in matches}
    if re.search(r"\b(?:quy|(?:ba|3) thang) dau nam\b|\bquy (?:mot|nhat)\b", text):
        quarters.add(1)
    if re.search(r"\bquy hai\b", text):
        quarters.add(2)
    if re.search(r"\bquy ba\b", text):
        quarters.add(3)
    if re.search(r"\b(?:quy|(?:ba|3) thang) cuoi nam\b|\bquy (?:bon|tu)\b", text):
        quarters.add(4)
    regions = [
        region
        for region, aliases in REGIONS.items()
        if region and re.search(r"\b(?:" + aliases + r")\b", text)
    ]
    combined_quarters = re.search(
        r"\b(?:quy|q)\s*(?:[1-4]|iv|iii|ii|i)\s*(?:,|va\b|den\b|vs\b|/|-)\s*(?:[1-4]|iv|iii|ii|i)\b",
        text,
    )
    if (
        len(quarters) > 1
        or not quarters <= {1, 2, 3, 4}
        or combined_quarters
        or re.search(
            r"\b(?:nua nam|nua (?:dau|cuoi) nam|sau thang (?:dau|cuoi) nam|nam 20\d\d)\b",
            text,
        )
    ):
        raise PlanRejected(
            "Choose one quarter from 1 to 4, or all quarters in the sample year."
        )
    if len(regions) > 1:
        raise PlanRejected("Choose one region or all regions.")
    return {"q": next(iter(quarters), 0), "r": next(iter(regions), "")}


def metric_choices(question):
    text = fold(question)
    if UNSUPPORTED.search(text):
        raise PlanRejected("That breakdown or metric is outside the retail catalog.")
    hints = [
        name
        for name, signals in SIGNALS.items()
        if any(re.search(r"\b" + signal + r"\b", text) for signal in signals)
    ]
    if len(hints) == 1:
        return hints
    return [*(hints or METRICS), "clarify"]


def local_plan(url, model):
    """Send a typed plan request to Ollama. Service errors propagate to the caller."""

    def generate(question, scope, choices, previous=None, error=None):
        data = {
            "question": question,
            "required_scope": scope,
            "allowed_intents": choices,
        }
        if error:
            data.update(previous_plan=previous, plan_error=error)
        definitions = "\n".join(
            f"- {name}: {METRICS[name]}" for name in choices if name in METRICS
        )
        schema = {
            **PLAN_SCHEMA,
            "properties": {
                "intent": {"type": "string", "enum": choices},
                "q": {"type": "integer", "enum": [scope["q"]]},
                "r": {"type": "string", "enum": [scope["r"]]},
            },
        }
        prompt = (
            "Chọn chỉ số bán lẻ chính mà câu hỏi yêu cầu. Trả về JSON gồm intent, q, r. "
            "Sao chép q và r từ required_scope. Chọn intent trong allowed_intents. "
            "Các yêu cầu kỹ thuật như bỏ đơn hủy, "
            "gộp thanh toán hoặc đếm khách duy nhất thường là một phần của chỉ số. "
            "Chọn clarify khi chỉ số không có trong danh sách, khi cần một chiều phân nhóm "
            "khác như độ tuổi hoặc khi người dùng yêu cầu hai chỉ số riêng.\n"
            + definitions
            + "\nExamples:\n"
            "Doanh số từng kênh cửa hàng, web và app? -> channel\n"
            "Tiền mặt và chuyển khoản đóng góp bao nhiêu mỗi loại? -> payment\n"
            "Phần trăm chênh doanh thu với ba tháng liền trước? -> growth\n"
            "Tỷ lệ người đã mua lần trước, chia theo có dùng ưu đãi không? -> cohort\n"
            "Mỗi đơn hoàn tất trị giá bình quân bao nhiêu? -> basket\n"
            "Mỗi nhóm hàng có doanh số bao nhiêu? -> category\n"
            "Nhóm nào bán chạy nhất? -> clarify\n"
            "Input: " + json.dumps(data, ensure_ascii=False)
        )
        payload = {
            "model": model,
            "stream": False,
            "format": schema,
            "options": {"temperature": 0, "seed": 406, "num_predict": 128},
            "prompt": prompt,
        }
        req = urllib.request.Request(
            url.rstrip("/") + "/api/generate",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=120) as response:
            raw = json.load(response)["response"]
        if not isinstance(raw, str):
            raise TypeError("Ollama response must contain generated text")
        return raw

    return generate


def validate_plan(raw, scope, choices):
    try:
        plan = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("Return one valid JSON object.") from exc
    if not isinstance(plan, dict) or set(plan) != {"intent", "q", "r"}:
        raise ValueError("Return exactly intent, q and r.")
    intent = plan["intent"]
    if not isinstance(intent, str) or intent not in choices:
        raise ValueError("Choose a listed metric or clarify.")
    if type(plan["q"]) is not int or plan["q"] != scope["q"] or plan["r"] != scope["r"]:
        raise ValueError("Copy q and r exactly from required_scope.")
    return intent


def model_analysis(url, model):
    generate = local_plan(url, model)

    def analyze(path, question):
        if not question.strip() or len(question) > 500:
            raise PlanRejected("Enter one retail question of at most 500 characters.")
        scope = explicit_scope(question)
        choices = metric_choices(question)
        attempts = []
        previous = error = None
        for _ in range(2):
            raw = generate(question, scope, choices, previous, error)
            try:
                intent = validate_plan(raw, scope, choices)
            except ValueError as exc:
                error, previous = str(exc), raw[:500]
                attempts.append({"raw": previous, "error": error})
                continue
            attempts.append(
                {"intent": intent, "parameters": scope, "allowed_intents": choices}
            )
            if intent == "clarify":
                raise PlanRejected(
                    "Ask for one supported retail metric. Use the examples to clarify the question.",
                    reason_code="clarify",
                    plan_attempts=attempts,
                )
            allowed = set(CATALOG[intent][1].split())
            sql = compile_sql(intent)
            columns, rows = query(path, sql, scope, allowed)
            return dict(
                intent=intent,
                tables=sorted(allowed),
                parameters=scope,
                sql=sql,
                attempts=[sql],
                columns=columns,
                rows=rows,
                plan_attempts=attempts,
                model_calls=len(attempts),
            )
        raise PlanRejected(
            "The model did not produce a valid retail plan in two attempts.",
            reason_code="invalid_plan",
            plan_attempts=attempts,
        )

    return analyze
