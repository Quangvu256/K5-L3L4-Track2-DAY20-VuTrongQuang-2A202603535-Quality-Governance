import re

from lib.types import (AccessRequest, Classification, Decision, GatewayConnection,
                       PiiSpan, PiiType, Principal)
from lib.vn_codes import PROVINCE_CODES

# Mẫu email cấp sẵn. Mẫu điện thoại và CCCD viết theo bảng trong docs/POLICY.md.
_EMAIL = r"[A-Za-z0-9!#$%&'*+/=?^_\x60{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_\x60{|}~-]+)*@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)*\.[A-Za-z]{2,63}"
_PHONE = r"(?:\+84|0)[ .-]?[35789](?:[ .-]?\d){8}"
_NATIONAL_ID = r"\d{12}"

_EMAIL_RE = re.compile(_EMAIL)
_PHONE_RE = re.compile(_PHONE)
_NATIONAL_ID_RE = re.compile(_NATIONAL_ID)

_SPAN_RE = re.compile(
    rf"(?P<EMAIL>(?<![A-Za-z0-9_.@]){_EMAIL}(?![A-Za-z0-9_@-]))"
    rf"|(?P<PHONE>(?<![A-Za-z0-9_.+-]){_PHONE}(?![A-Za-z0-9_]|[ .-]?\d))"
    rf"|(?P<NATIONAL_ID>(?<![A-Za-z0-9_.-]){_NATIONAL_ID}(?![A-Za-z0-9_]|[ .-]?\d))"
)

# Câu lệnh cố định của PEP. Tham số duy nhất là vùng lấy từ Decision.
_QUERY = ("SELECT order_id, region, order_status, amount_vnd, masked_email, delivery_note "
          "FROM serving.orders_agent WHERE region = ? ORDER BY order_id")


def detect_pii(value: str | None) -> PiiType | None:
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    if _EMAIL_RE.fullmatch(s):
        return "EMAIL"
    if _PHONE_RE.fullmatch(s):
        return "PHONE"
    if _NATIONAL_ID_RE.fullmatch(s) and s[:3] in PROVINCE_CODES:
        return "NATIONAL_ID"
    return None


def find_pii_spans(text: str) -> list[PiiSpan]:
    if not text:
        return []
    spans: list[PiiSpan] = []
    for m in _SPAN_RE.finditer(text):
        kind = m.lastgroup
        if kind == "NATIONAL_ID" and m.group()[:3] not in PROVINCE_CODES:
            continue
        spans.append(PiiSpan(m.start(), m.end(), kind))
    return spans

def classify_columns(samples: dict[str, list[str | None]],
                     threshold: float = 0.8) -> dict[str, Classification]:
    result: dict[str, Classification] = {}
    for col, vals in samples.items():
        usable = [v for v in vals if isinstance(v, str) and v.strip()]
        if not usable:
            result[col] = "restricted"
            continue
        hits = sum(1 for v in usable if detect_pii(v) is not None)
        result[col] = "restricted" if hits / len(usable) >= threshold else "internal"
    return result


def decide(principal: Principal | None, request: AccessRequest) -> Decision:
    if principal is None or principal.principal_id != request.principal_id:
        return Decision(False, "UNKNOWN_PRINCIPAL")
    if principal.role != "agent":
        return Decision(False, "ROLE_DENIED")
    if request.action != "read":
        return Decision(False, "ACTION_DENIED")
    if request.resource != "orders_agent":
        return Decision(False, "RESOURCE_DENIED")
    if not principal.region or request.region != principal.region:
        return Decision(False, "REGION_DENIED")
    return Decision(True, "ALLOW_REGION", principal.region)


def read_orders(con: GatewayConnection, decision: Decision) -> list[dict]:
    if not decision.allow or not decision.region:
        return []
    cur = con.execute(_QUERY, [decision.region])
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]