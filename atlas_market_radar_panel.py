"""Opt-in staging panel; one whole-roster worker per configured app instance."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import threading
import time

import pandas as pd
import streamlit as st

from atlas_market_radar import KST, QUOTE_PATH, QUOTE_TR, confirm_early, early_rows_for_display, parse_batch, quote_params, radar, rebound_context, sweep, universe

KIS = "https://openapi.koreainvestment.com:9443"
DAILY_PATH = "/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice"
DAILY_TR = "FHKST03010100"
ENRICH_LIMIT = 10

@st.cache_resource(show_spinner=False)
def _state():
    return ({"future":None,"last":None,"result":None,"failure":None,
             "next":0.0,"history":{}}, threading.Lock(), ThreadPoolExecutor(max_workers=1))

def _now():
    return datetime.now(timezone.utc)

def _krx_calendar():
    import exchange_calendars as xc
    return xc.get_calendar("XKRX")

def _open(cal, now):
    when = pd.Timestamp(now)
    day = when.tz_convert(KST).date()
    if not cal.is_session(str(day)):
        return False
    return cal.session_open(str(day)) <= when < cal.session_close(str(day))

def _prior(cal, now):
    day = now.astimezone(KST).date()
    return cal.previous_session(str(day)).date()

def _job(roster, request, cal, previous, cache):
    allowed = lambda t: _open(cal,t)
    result = sweep(roster,lambda codes:request(QUOTE_PATH,QUOTE_TR,quote_params(codes)),_now,allowed)
    if not result.complete:
        return result, []
    rows = []
    ranked = radar(result,previous)
    early = [item for item in ranked if item[3] == "급등 전조 관찰"][:ENRICH_LIMIT]
    early_codes = [item[2] for item in early]
    rechecked = {}
    if early_codes and allowed(_now()):
        try:
            payload = request(QUOTE_PATH,QUOTE_TR,quote_params(early_codes))
            now = _now()
            quotes,_ = parse_batch(payload,early_codes,now)
            if allowed(now):
                for item in early:
                    code = item[2]
                    if code in quotes:
                        # This endpoint supplies receipt time only. Leave the
                        # candidate unverified until a KRX trade is matched.
                        exchange_trade_at = None  # No exchange trade timestamp in this batch.
                        confirmed = confirm_early(
                            item, quotes[code], now, exchange_trade_at=exchange_trade_at)
                        if confirmed:
                            rechecked[code] = (*confirmed, exchange_trade_at)
        except Exception:
            pass
    today = result.started.astimezone(KST).date()
    prior = _prior(cal,result.started)
    ordered = ([item for item in early if item[2] in rechecked] +
               [item for item in ranked if item[2] not in rechecked])[:ENRICH_LIMIT]
    for score,_,code,state,q,rate in ordered:
        if not allowed(_now()):
            break
        history_key = (code,prior)
        if history_key not in cache:
            try:
                payload = request(DAILY_PATH,DAILY_TR,{
                    "FID_COND_MRKT_DIV_CODE":"J","FID_INPUT_ISCD":code,
                    "FID_INPUT_DATE_1":(prior-timedelta(days=24)).strftime("%Y%m%d"),
                    "FID_INPUT_DATE_2":prior.strftime("%Y%m%d"),
                    "FID_PERIOD_DIV_CODE":"D","FID_ORG_ADJ_PRC":"0"})
                if payload.get("rt_cd") != "0":
                    raise ValueError("KIS daily rejected")
                bars = [(datetime.strptime(x["stck_bsop_date"],"%Y%m%d").date(),float(x["stck_clpr"]))
                        for x in payload.get("output2",[])]
                if bars and max(d for d,_ in bars) == prior:
                    cache[history_key] = bars
            except Exception:
                pass
        if state == "급등 전조 관찰" and code not in rechecked:
            state = "체결 시각 미검증"
        signal = rechecked.get(code)
        context = rebound_context(cache.get(history_key,[]),q,today,prior)
        rows.append({"종목":roster[code].name,"코스피·코스닥":roster[code].market,"코드":code,
                     "현재가":int(q.price),"등락률%":q.pct,
                     "분당 거래대금(억)":round(rate/1e8,2) if rate is not None else None,
                     "레이더 점수":score,"장중 분류":state,"일봉 흐름":context,
                     "전조 확인 KST":signal[0].astimezone(KST).strftime("%H:%M:%S") if signal else None,
                     "전조 기준가":int(signal[1]) if signal else None,
                     "_krx_trade_at":signal[2] if signal else None})
    return result, rows

def render_market_radar(listing_fn, kis_get, key, secret):
    """Show measured roster coverage. KIS authentication remains the app's responsibility."""
    st.markdown("### 🇰🇷 코스피·코스닥 장중 레이더 · 검증판")
    st.caption("명단 전체를 먼저 조회한 뒤 후보를 고릅니다. 시세 수신 기준이며 체결시각·매수 신호는 아닙니다.")
    if not key or not secret:
        st.warning("KIS 읽기 전용 시세 연결이 필요합니다.")
        return
    try:
        cal = _krx_calendar()
        frame = listing_fn()
        roster = universe(frame.to_dict("records"))
        # Basic guard against accepting a tiny/fallback subset as an exchange list.
        counts = {m:sum(s.market==m for s in roster.values()) for m in ("KOSPI","KOSDAQ")}
        if counts["KOSPI"] < 700 or counts["KOSDAQ"] < 1200:
            raise ValueError("Partial domestic roster")
    except Exception:
        st.warning("양 시장 종목 목록 또는 거래소 달력을 확인하지 못했습니다. 완료 판정을 내리지 않습니다.")
        return

    def request(path,tr,params):
        return kis_get(KIS+path,{"appkey":key,"appsecret":secret,"tr_id":tr,"custtype":"P"},
                       params,key,secret,timeout=4).json()

    @st.fragment(run_every="3s")
    def live():
        state, lock, pool = _state()
        moment = _now()
        with lock:
            future = state["future"]
            if future is not None and future.done():
                state["future"] = None
                try:
                    result, rows = future.result()
                    state.update(result=(result,rows),failure=None)
                    if result.complete:
                        state["last"] = result
                except Exception as err:
                    state.update(result=None,failure=type(err).__name__)
                state["next"] = time.monotonic()+3
            market_open = _open(cal,moment)
            if market_open and state["future"] is None and time.monotonic() >= state["next"]:
                day = _prior(cal,moment)
                cache = {k:v for k,v in state["history"].items() if k[1]==day}
                state["history"] = cache
                state["future"] = pool.submit(_job,roster,request,cal,state["last"],cache)
            latest,failure = state["result"],state["failure"]
        if not market_open:
            st.info("KRX 정규장 밖입니다. 새 후보를 표시하지 않습니다.")
            return
        if failure:
            st.warning("직전 회차가 실패했습니다. 전체 조회를 확인하지 못했습니다.")
        if latest is None:
            st.info(f"첫 시장 회차 조회 중 · 코스피 {counts['KOSPI']:,} / 코스닥 {counts['KOSDAQ']:,}")
            return
        result, rows = latest
        age = (moment-result.started).total_seconds()
        elapsed = (result.ended-result.started).total_seconds()
        st.caption(f"이번 회차 {len(result.seen):,}/{len(result.expected):,} 응답 · "
                   f"{elapsed:.1f}초 · 시작 {result.started.astimezone(KST):%H:%M:%S} KST")
        if not result.complete or not 0 <= age <= 90 or result.expected.keys()!=roster.keys():
            st.warning("미수신·지연·목록 변경으로 현재 회차를 전체 완료로 표시할 수 없습니다.")
            if result.reasons:
                with st.expander("미확인 종목과 이유"):
                    st.dataframe([{"종목":result.expected[c].name,"코드":c,"사유":reason}
                                  for c,reason in result.reasons.items()],hide_index=True)
            return
        st.caption("공급자 목록 기준 전체 시세 수신 · 실제 상장종목 일치와 공급자 장중 성능은 별도 검증")
        early, other = early_rows_for_display(rows, _now())
        if early:
            st.subheader("급등 전조 · 재확인 통과")
            st.dataframe(early,hide_index=True)
        elif rows:
            st.info("별도 KRX 체결 시각이 확인되지 않아 전조 확정은 표시하지 않습니다.")
        if other:
            with st.expander("이미 상승했거나 전조가 미확인된 종목"):
                st.dataframe(other,hide_index=True)
        if not rows:
            st.info("이번 회차의 관찰 조건을 통과한 종목이 없습니다.")
    live()
