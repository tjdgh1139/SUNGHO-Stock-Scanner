"""Freeze a pre-open watchlist from complete, point-in-time daily market files."""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, ROUND_CEILING
from math import isfinite
from statistics import median

from atlas_market_radar import KST

@dataclass(frozen=True)
class Bar:
    session: date
    close: float
    turnover: float

@dataclass(frozen=True)
class Preopen:
    session: date
    cutoff: datetime
    generated: datetime
    observed: int
    expected: int
    eligible: int
    missing: tuple
    exclusions: dict
    top: tuple


def freeze_preopen(roster, histories, sessions, now, open_at):
    """No latest-listing substitution, intraday data or after-open backfill."""
    if now.tzinfo is None or open_at.tzinfo is None:
        raise ValueError("timezone required")
    day = open_at.astimezone(KST).date()
    if now >= open_at or now.astimezone(KST).date() != day:
        raise ValueError("must freeze before same-session opening")
    dates = tuple(sessions)
    if len(dates)<10 or dates != tuple(sorted(set(dates))) or dates[-1]>=day:
        raise ValueError("completed session dates required")
    if {x.market for x in roster.values()} != {"KOSPI","KOSDAQ"}:
        raise ValueError("both exchange lists required")
    last_dates = set(dates[-10:])
    missing, rejected, candidates = [], {}, []
    for code, symbol in roster.items():
        bars = [b for b in histories.get(code,()) if b.session in last_dates]
        lookup = {b.session:b for b in bars}
        if dates[-1] not in lookup or len(lookup)!=len(bars) or any(
                not (isfinite(b.close) and b.close>=0 and isfinite(b.turnover) and b.turnover>=0)
                for b in bars):
            missing.append(code)
            rejected[code]="직전 장 자료 미확인 또는 자료 오류"
            continue
        if set(lookup) != last_dates:
            rejected[code]="최근 10개 거래일 데이터 부족"
            continue
        a=[lookup[d] for d in dates[-10:]]
        c=[b.close for b in a]
        if min(c)<=0 or a[-1].turnover<3_000_000_000:
            rejected[code]="거래 없음 또는 거래대금 부족"
            continue
        recent=c[-1]/c[-2]-1
        if not .005<=recent<=.05:
            rejected[code]="약세 지속 또는 이미 급등"
            continue
        peak=max(c[:-2])
        idx=c[:-2].index(peak)
        low=min(c[idx+1:-1])
        dip=1-low/peak
        recovery=c[-1]/low-1
        base=median(b.turnover for b in a[:-1])
        if base<=0 or a[-1].turnover/base<1.2 or not (.035<=dip<=.22 and .015<=recovery<=.12):
            rejected[code]="거래대금 증가 또는 눌림 후 회복 미확인"
            continue
        score=30+min(a[-1].turnover/base,3)*10+min(recent,.04)*400+min(recovery,.08)*100
        candidates.append((round(score,2),code,symbol.name,c[-1]))
    ordered=tuple(sorted(candidates,key=lambda c:(-c[0],c[1]))[:5]) if not missing else ()
    return Preopen(day,open_at,now,len(roster)-len(missing),len(roster),len(candidates),
                   tuple(missing),rejected,ordered)


def sell_levels(entry, tick_at, *, fee_bps=0, tax_bps=0):
    """Round net 3/5 percent target quotes up; tick_at is venue/date-specific."""
    entry=Decimal(str(entry))
    fee=Decimal(str(fee_bps))/10000
    tax=Decimal(str(tax_bps))/10000
    if not entry.is_finite() or entry<=0 or not fee.is_finite() or not tax.is_finite() or not 0<=fee+tax<1 or min(fee,tax)<0:
        raise ValueError("invalid execution cost or price")
    result=[]
    for rate in (Decimal(".03"),Decimal(".05")):
        price=entry*(1+fee)*(1+rate)/(1-fee-tax)
        for _ in range(5):
            tick=Decimal(str(tick_at(price)))
            if not tick.is_finite() or tick<=0:
                raise ValueError("invalid venue tick")
            candidate=(price/tick).to_integral_value(rounding=ROUND_CEILING)*tick
            if Decimal(str(tick_at(candidate))) == tick:
                result.append(int(candidate))
                break
            price=candidate
        else:
            raise ValueError("tick schedule not consistent")
    return tuple(result)


KRX_DAILY_URLS = {
    "KOSPI":"https://data-dbg.krx.co.kr/svc/apis/sto/stk_bydd_trd",
    "KOSDAQ":"https://data-dbg.krx.co.kr/svc/apis/sto/ksq_bydd_trd",
}

def load_krx_day(session, auth_key, get):
    """Official KRX entitlement is required; wrong-date or mixed-market files fail closed."""
    from atlas_market_radar import CODE
    if not auth_key or not isinstance(session,date):
        raise ValueError("KRX authorized key and session date required")
    day=session.strftime("%Y%m%d")
    rows={}
    for market,url in KRX_DAILY_URLS.items():
        response=get(url,headers={"AUTH_KEY":auth_key},params={"basDd":day},timeout=8)
        response.raise_for_status()
        data=response.json()["OutBlock_1"]
        if not isinstance(data,list) or not data:
            raise ValueError("missing exchange file")
        for item in data:
            code=str(item["ISU_CD"]).strip()
            if (str(item["BAS_DD"])!=day or str(item["MKT_NM"]).strip()!=market
                or not CODE.fullmatch(code) or code in rows):
                raise ValueError("invalid or duplicate exchange row")
            rows[code]=Bar(session,float(item["TDD_CLSPRC"]),float(item["ACC_TRDVAL"]))
    return rows


def check_paper_sale(entry_at, entry_price, target, stop, ticks, deadline):
    """Only later observations can reach a modeled sell level; not an actual fill."""
    if not (0 < stop < entry_price < target and entry_at < deadline):
        raise ValueError("invalid trade hypothesis")
    seen_until=None
    for stamp,price in sorted(ticks):
        if stamp<=entry_at or not isfinite(price) or price<=0:
            continue
        seen_until=stamp
        if stamp>deadline:
            break
        if price<=stop:
            return "손절가 도달",stamp
        if price>=target:
            return "목표가 도달",stamp
    return ("시간 내 미도달",None) if seen_until is not None and seen_until>=deadline else ("시세 부족",None)
