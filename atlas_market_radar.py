"""Read-only domestic exchange breadth scan. No fixed symbols and no orders."""
from dataclasses import dataclass
from datetime import datetime, timedelta, time
from math import isfinite
import re
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
MAX_BATCH = 30
MAX_SWEEP_SECONDS = 90
MIN_TURNOVER = 3_000_000_000
EARLY_DAY_MAX = 5.0
QUOTE_PATH = "/uapi/domestic-stock/v1/quotations/intstock-multprice"
QUOTE_TR = "FHKST11300006"
CODE = re.compile(r"[0-9][0-9A-Z]{5}", re.ASCII)

@dataclass(frozen=True)
class Symbol:
    code: str
    name: str
    market: str

@dataclass(frozen=True)
class Quote:
    code: str
    price: float
    pct: float
    turnover: float
    volume: float
    high: float
    received: datetime

@dataclass
class Sweep:
    expected: dict
    seen: dict
    reasons: dict
    started: datetime
    ended: datetime

    @property
    def complete(self):
        elapsed = (self.ended-self.started).total_seconds()
        return bool(self.expected and self.expected.keys() == self.seen.keys()
                    and 0 <= elapsed <= MAX_SWEEP_SECONDS
                    and self.started.astimezone(KST).date() == self.ended.astimezone(KST).date())

def universe(records):
    found = {}
    for row in records:
        market = str(row["Market"]).upper()
        code = str(row["Code"]).upper().strip().zfill(6)
        if market not in {"KOSPI", "KOSDAQ"}:
            continue
        if not CODE.fullmatch(code) or not str(row["Name"]).strip():
            raise ValueError("Invalid exchange symbol roster")
        entry = Symbol(code, str(row["Name"]), market)
        if code in found and entry != found[code]:
            raise ValueError("Conflicting symbol in exchange roster")
        found[code] = entry
    if {s.market for s in found.values()} != {"KOSPI", "KOSDAQ"}:
        raise ValueError("Both exchange lists required")
    return dict(sorted(found.items()))

def quote_params(codes):
    if not 0 < len(codes) <= MAX_BATCH or len(set(codes)) != len(codes):
        raise ValueError("Invalid quote batch")
    out = {}
    for index, code in enumerate(codes, 1):
        if not CODE.fullmatch(code):
            raise ValueError("Invalid code")
        out[f"FID_COND_MRKT_DIV_CODE_{index}"] = "J"
        out[f"FID_INPUT_ISCD_{index}"] = code
    return out

def parse_batch(payload, codes, received):
    if received.tzinfo is None or payload.get("rt_cd") != "0" or not isinstance(payload.get("output"), list):
        raise ValueError("KIS quote response not verified")
    requested = set(codes)
    out, invalid, seen = {}, set(), set()
    for row in payload["output"]:
        if not isinstance(row, dict):
            continue
        code = str(row.get("inter_shrn_iscd", "")).strip()
        if code not in requested:
            continue
        if code in seen:
            invalid.add(code)
            continue
        seen.add(code)
        try:
            px,pct,amount,qty,high = [float(row[key]) for key in (
                "inter2_prpr","prdy_ctrt","acml_tr_pbmn","acml_vol","inter2_hgpr")]
            if not all(map(isfinite, (px,pct,amount,qty,high))) or not (
                px > 0 and abs(pct) <= 400 and amount >= 0 and qty >= 0
                and (qty == 0 or high >= px > 0)
            ):
                raise ValueError("invalid quote")
            out[code] = Quote(code,px,pct,amount,qty,high,received)
        except (TypeError, ValueError, KeyError):
            invalid.add(code)
    for code in invalid:
        out.pop(code, None)
    return out, {code:("응답 불량" if code in invalid else "시세 미수신")
                 for code in codes if code not in out}

def sweep(expected, fetch, clock, session_open):
    """One complete pass in provider-sized batches. Count verified rows, not requests."""
    started = clock()
    if started.tzinfo is None or not session_open(started):
        raise ValueError("KRX regular session required")
    codes = list(expected)
    seen, reasons = {}, {}
    for start in range(0,len(codes),MAX_BATCH):
        batch = codes[start:start+MAX_BATCH]
        now = clock()
        if not session_open(now) or now-started >= timedelta(seconds=MAX_SWEEP_SECONDS):
            reasons.update({code:"장 종료 또는 조회 시간 초과" for code in codes[start:]})
            break
        try:
            rows = fetch(batch)
            received = clock()
            if not session_open(received) or received-started > timedelta(seconds=MAX_SWEEP_SECONDS):
                raise TimeoutError("quote arrived outside sweep")
            quotes, missing = parse_batch(rows,batch,received)
            seen.update(quotes)
            reasons.update(missing)
        except Exception as err:
            reasons.update({code:f"시세 조회 실패 ({type(err).__name__})" for code in batch})
    return Sweep(expected,seen,reasons,started,clock())

def radar(current, previous=None):
    """Compare current positive momentum and interval turnover, not absolute won."""
    candidates = []
    if not current.complete:
        return candidates
    for code,q in current.seen.items():
        if q.volume <= 0 or q.turnover < MIN_TURNOVER:
            continue
        old = previous.seen.get(code) if previous and previous.complete else None
        change, rate = None, None
        if old and old.received.astimezone(KST).date() == q.received.astimezone(KST).date():
            elapsed = (q.received-old.received).total_seconds()
            if 20 <= elapsed <= 180 and q.turnover >= old.turnover and q.volume >= old.volume:
                change = (q.price/old.price-1)*100
                rate = (q.turnover-old.turnover)/elapsed*60
        moving = change is not None and change >= 0.25 and rate >= 150_000_000
        near_high = q.high > 0 and q.price / q.high >= .995
        if not moving and not (q.pct >= .2 and near_high):
            continue
        classification = ("이미 강하게 상승" if q.pct > EARLY_DAY_MAX else
                          "급등 전조 관찰" if moving and q.pct >= .2 else "초기 움직임 관찰")
        score = max(0,min(q.pct,5))*3 + (8 if near_high else 0)
        if moving:
            score += 12+min(rate/150_000_000,12)
        candidates.append((round(score,1),q.turnover,code,classification,q,rate))
    return sorted(candidates,key=lambda x:(-x[0],-x[1],x[2]))

def rebound_context(daily, quote, session_day, prior_session):
    """Only completed daily bars known on the day. Market session calendar supplied by caller."""
    before = sorted(((d, float(c)) for d,c in daily if d < session_day),reverse=True)
    if not before or before[0][0] != prior_session:
        return "일봉 최신성 미확인"
    bars = before[:10]
    if len(bars) < 4 or len({d for d,_ in bars}) != len(bars) or not all(isfinite(c) and c > 0 for _,c in bars):
        return "일봉 부족 또는 불량"
    peak = max(c for _,c in bars)
    peak_at = next(i for i,(_,c) in enumerate(bars) if c == peak)
    # Include the quote only as current session price; never use final today's bar.
    if peak_at < 1:
        return "최근 고점권" if quote.price >= peak*.98 else "눌림 여부 관찰"
    trough = min(c for _,c in bars[:peak_at])
    retrace = 1 - trough/peak
    recovery = quote.price/trough-1
    if retrace >= .035 and recovery >= .025 and quote.price >= bars[0][1]:
        return "눌림 뒤 재상승 · 이전 고점 회복" if quote.price >= peak else "눌림 뒤 재상승 · 이전 고점 아래"
    return "뚜렷한 재상승 패턴 없음"


def fresh_krx_trade(exchange_trade_at, when):
    """The same time gate applies to confirmation and to first/subsequent display."""
    return (isinstance(exchange_trade_at, datetime) and isinstance(when, datetime)
            and exchange_trade_at.utcoffset() is not None and when.utcoffset() is not None
            and exchange_trade_at.astimezone(KST).date() == when.astimezone(KST).date()
            and 0 <= (when-exchange_trade_at).total_seconds() <= 12)


def early_rows_for_display(rows, visible_at):
    """Never promote or keep a row as actionable after its verified trade expires."""
    early, other = [], []
    for row in rows:
        visible = dict(row)
        trade_at = visible.pop("_krx_trade_at", None)
        if visible.get("전조 확인 KST") and fresh_krx_trade(trade_at, visible_at):
            early.append(visible)
            continue
        if visible.get("전조 확인 KST"):
            visible.update({"장중 분류": "체결 시각 만료·미검증",
                            "전조 확인 KST": None, "전조 기준가": None})
        other.append(visible)
    return early, other


def confirm_early(candidate, fresh, when, *, exchange_trade_at=None):
    """Require a separately matched KRX execution timestamp, not local receipt time."""
    if (not fresh_krx_trade(exchange_trade_at, when)
            or fresh.received.utcoffset() is None
            or not exchange_trade_at <= fresh.received <= when):
        return None
    if candidate[3] != "급등 전조 관찰" or candidate[2] != fresh.code:
        return None
    base = candidate[4]
    if not (base.received.astimezone(KST).date() == when.astimezone(KST).date()
            and 0 <= (when-fresh.received).total_seconds() <= 12
            and 0 <= (fresh.received-base.received).total_seconds() <= 90
            and .2 <= fresh.pct <= EARLY_DAY_MAX
            and fresh.turnover >= base.turnover
            and .995 <= fresh.price/base.price < 1.012):
        return None
    return (when,fresh.price)


def first_followthrough(signal_time, signal_price, later_ticks, *, horizon_minutes=30, target_pct=3):
    """Measure an offline alert's lead time; unknown when no final horizon data exists."""
    cutoff = signal_time+timedelta(minutes=horizon_minutes)
    valid = sorted((t,p) for t,p in later_ticks if t > signal_time and isfinite(p) and p>0)
    threshold = signal_price*(1+target_pct/100)
    for t,p in valid:
        if t > cutoff:
            break
        if p >= threshold:
            return "적중", (t-signal_time).total_seconds()
    return ("미달",None) if valid and valid[-1][0]>=cutoff else ("미확인",None)
