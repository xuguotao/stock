"""Fund tail-session advice domain logic: universe, proxies, downloads, and reports."""

from __future__ import annotations

import json
import re
import urllib.request
from datetime import date
from pathlib import Path

import pandas as pd

from src.research.fund_tail_backtest import (
    append_latest_row,
    select_proxy_series,
)
from src.research.fund_tail_opportunities import (
    FundCandidate,
    filter_eligible_candidates,
    load_candidates,
)
from src.trading.scheduler import TradingScheduler


FUNDS = {
    "001632": "天弘中证食品饮料ETF联接C",
    "017437": "华宝纳斯达克精选股票(QDII)C",
    "008888": "华夏国证半导体芯片ETF联接C",
    "007995": "华夏中证500指数增强C",
    "161604": "融通深证100指数A",
    "161005": "富国天惠成长混合(LOF)A",
    "162412": "华宝医疗ETF联接A",
    "161028": "富国中证新能源汽车指数(LOF)A",
    "000696": "汇添富环保行业股票",
    "260108": "景顺长城新兴成长混合A",
    "000977": "长城环保主题混合A",
    "012968": "广发行业严选三年持有期混合C",
    "320007": "诺安成长混合A",
    "110020": "易方达沪深300ETF联接A",
    "163406": "兴全合润混合A",
    "004851": "广发医疗保健股票A",
    "005827": "易方达蓝筹精选混合",
}

PROXY_INDEXES = {
    "001632": ("cni", "399396", "sz399396"),  # 国证食品
    "017437": ("us_sina", "QQQ"),  # Invesco QQQ ETF
    "008888": ("cni", "980017", "sz980017"),  # 国证芯片
    "007995": ("csindex", "000905", "sh000905"),  # 中证500
    "161604": ("cni", "399330", "sz399330"),  # 深证100
    "161005": ("csindex", "000300", "sh000300"),  # 主动成长混合，宽基代理
    "162412": ("csindex", "399989", "sz399989"),  # 中证医疗
    "161028": ("csindex", "399976", "sz399976"),  # 中证新能源汽车
    "000696": ("csindex", "000827", "sh000827"),  # 中证环保
    "260108": ("csindex", "000300", "sh000300"),  # 主动成长混合，宽基代理
    "000977": ("csindex", "000827", "sh000827"),  # 中证环保
    "012968": ("csindex", "000300", "sh000300"),  # 主动行业混合，宽基代理
    "320007": ("cni", "399006", "sz399006"),  # 成长/科技风格，创业板代理
    "110020": ("csindex", "000300", "sh000300"),  # 沪深300
    "163406": ("csindex", "000300", "sh000300"),  # 主动混合，宽基代理
    "004851": ("csindex", "399989", "sz399989"),  # 医疗主题
    "005827": ("csindex", "000300", "sh000300"),  # 沪深300
}

PROXY_NAMES = {
    "399396": "国证食品",
    "QQQ": "纳斯达克100/QQQ",
    "980017": "国证芯片",
    "000905": "中证500",
    "000852": "中证1000",
    "399330": "深证100",
    "000300": "沪深300",
    "000016": "上证50",
    "000688": "科创50",
    "399989": "中证医疗",
    "399976": "中证新能源汽车",
    "000827": "中证环保",
    "399006": "创业板指",
}


ProxySpec = tuple[str, str] | tuple[str, str, str]


def load_fund_universe(
    candidate_file: str | Path | None = None,
) -> tuple[dict[str, str], dict[str, ProxySpec], dict[str, str]]:
    """Load fund names and proxy mappings, defaulting to the built-in watchlist."""
    if candidate_file is None:
        return dict(FUNDS), dict(PROXY_INDEXES), dict(PROXY_NAMES)

    candidates = filter_eligible_candidates(load_candidates(candidate_file))
    funds: dict[str, str] = {}
    proxy_indexes: dict[str, ProxySpec] = {}
    proxy_names = dict(PROXY_NAMES)
    for candidate in candidates:
        funds[candidate.fund_code] = candidate.fund_name
        spec = proxy_spec_for_candidate(candidate)
        if spec is not None:
            proxy_indexes[candidate.fund_code] = spec
            proxy_names.setdefault(candidate.proxy_code, proxy_name_for(candidate))
    return funds, proxy_indexes, proxy_names


def proxy_spec_for_candidate(candidate: FundCandidate) -> ProxySpec | None:
    """Convert a candidate row into a downloadable proxy specification."""
    provider = candidate.proxy_provider
    proxy_code = candidate.proxy_code.strip()
    if provider in {"", "nav"} or not proxy_code:
        return None
    realtime_symbol = realtime_symbol_for(provider, proxy_code)
    if realtime_symbol:
        return provider, proxy_code, realtime_symbol
    return provider, proxy_code


def realtime_symbol_for(provider: str, proxy_code: str) -> str:
    """Return the Sina realtime symbol for index proxies when available."""
    if provider == "cni":
        return f"sz{proxy_code}"
    if provider == "csindex":
        if proxy_code.startswith(("399", "159", "160", "161", "162")):
            return f"sz{proxy_code}"
        return f"sh{proxy_code}"
    return ""


def proxy_name_for(candidate: FundCandidate) -> str:
    if candidate.proxy_code in PROXY_NAMES:
        return PROXY_NAMES[candidate.proxy_code]
    if candidate.proxy_provider == "us_sina":
        return candidate.proxy_code
    if candidate.proxy_provider == "nav":
        return "基金净值"
    return f"{candidate.proxy_provider}:{candidate.proxy_code}"


def proxy_info_for(
    code: str,
    proxy_indexes: dict[str, ProxySpec] | None = None,
    proxy_names: dict[str, str] | None = None,
) -> dict[str, object]:
    proxy_indexes = proxy_indexes or PROXY_INDEXES
    proxy_names = proxy_names or PROXY_NAMES
    spec = proxy_indexes.get(code)
    if spec is None:
        return {
            "proxy_provider": "nav",
            "proxy_code": code,
            "proxy_name": "基金净值",
        }
    provider, proxy_code, *_ = spec
    return {
        "proxy_provider": provider,
        "proxy_code": proxy_code,
        "proxy_name": proxy_names.get(proxy_code, proxy_code),
    }


def read_csv(path: Path) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"missing input file: {path}")
    return pd.read_csv(path)


def download_proxy_index(provider: str, symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
    if provider in {"cni", "csindex"}:
        series = _download_a_index_baostock(symbol, start_date, end_date)
        if not series.empty:
            return series
        return _download_a_index_sina(symbol, start_date, end_date)
    if provider == "us_sina":
        return _download_us_daily_sina(symbol, start_date, end_date)
    raise ValueError(f"unsupported proxy provider: {provider}")


def _a_index_market(symbol: str) -> str:
    return "sz" if symbol.startswith(("399", "980")) else "sh"


def _download_a_index_baostock(symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
    from src.data.baostock.client import BaostockClient

    with BaostockClient().session() as session:
        rows = session.query(
            "query_history_k_data_plus",
            code=f"{_a_index_market(symbol)}.{symbol}",
            fields="date,close,volume",
            start_date=start_date,
            end_date=end_date,
            frequency="d",
        )
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.date
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    df["volume"] = pd.to_numeric(df["volume"], errors="coerce")
    return df.dropna(subset=["date"]).reset_index(drop=True)


def _download_a_index_sina(symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
    url = (
        "https://quotes.sina.cn/cn/api/jsonp_v2.php/x/"
        f"CN_MarketDataService.getKLineData?symbol={_a_index_market(symbol)}{symbol}"
        "&scale=240&ma=no&datalen=1023"
    )
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"},
    )
    text = urllib.request.urlopen(req, timeout=15).read().decode("utf-8")
    rows = json.loads(text[text.index("(") + 1:text.rindex(")")])
    start = pd.to_datetime(start_date).date()
    end = pd.to_datetime(end_date).date()
    records = []
    for row in rows:
        ts = pd.to_datetime(row.get("day"), errors="coerce")
        if pd.isna(ts):
            continue
        day = ts.date()
        if day < start or day > end:
            continue
        records.append({"date": day, "close": float(row["close"]), "volume": float(row["volume"])})
    if not records:
        return pd.DataFrame()
    return pd.DataFrame(records).sort_values("date").reset_index(drop=True)


def _download_us_daily_sina(symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
    url = (
        "https://stock.finance.sina.com.cn/usstock/api/jsonp_v2.php/x/"
        f"US_MinKService.getDailyK?symbol={symbol}&___qn=3"
    )
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"},
    )
    text = urllib.request.urlopen(req, timeout=15).read().decode("utf-8")
    rows = json.loads(text[text.index("(") + 1:text.rindex(")")])
    start = pd.to_datetime(start_date).date()
    end = pd.to_datetime(end_date).date()
    records = []
    for row in rows:
        ts = pd.to_datetime(row.get("d"), errors="coerce")
        if pd.isna(ts):
            continue
        day = ts.date()
        if day < start or day > end:
            continue
        records.append({"date": day, "close": float(row["c"]), "volume": float(row["v"])})
    if not records:
        return pd.DataFrame()
    return pd.DataFrame(records).sort_values("date").reset_index(drop=True)


_FUND_NAME_SEARCH_URL = "https://fund.eastmoney.com/js/fundcode_search.js"
_FUND_NAME_COLUMNS = ["基金代码", "拼音缩写", "基金简称", "基金类型", "拼音全称"]


def fetch_fund_name_rows() -> pd.DataFrame:
    """Fetch fund metadata from Eastmoney fundcode_search.js (akshare's fund_name_em source)."""
    req = urllib.request.Request(
        _FUND_NAME_SEARCH_URL,
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://fund.eastmoney.com"},
    )
    text = urllib.request.urlopen(req, timeout=15).read().decode("utf-8-sig")
    rows = json.loads(text[text.index("["):text.rindex("]") + 1])
    return pd.DataFrame(rows, columns=_FUND_NAME_COLUMNS)


def download_fund_nav(code: str) -> pd.DataFrame:
    """Download fund NAV without AKShare's py_mini_racer dependency."""
    return _download_fund_nav_from_eastmoney_js(code)


def _download_fund_nav_from_eastmoney_js(code: str) -> pd.DataFrame:
    url = f"https://fund.eastmoney.com/pingzhongdata/{code}.js"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Referer": "https://fund.eastmoney.com/",
        },
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        text = resp.read().decode("utf-8", errors="ignore")
    match = re.search(r"Data_netWorthTrend\s*=\s*(\[.*?\]);", text, flags=re.S)
    if match is None:
        raise ValueError(f"fund NAV payload missing Data_netWorthTrend for {code}")
    rows = json.loads(match.group(1))
    frame = pd.DataFrame(rows)
    if frame.empty:
        return pd.DataFrame(columns=["date", "close"])
    frame["date"] = (
        pd.to_datetime(frame["x"], unit="ms", utc=True)
        .dt.tz_convert("Asia/Shanghai")
        .dt.tz_localize(None)
    )
    frame["close"] = pd.to_numeric(frame["y"], errors="coerce")
    return frame[["date", "close"]].dropna(subset=["close"]).reset_index(drop=True)


def download_sina_realtime_index(sina_symbol: str) -> pd.DataFrame:
    url = f"https://hq.sinajs.cn/list={sina_symbol}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Referer": "https://finance.sina.com.cn",
        },
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        text = resp.read().decode("gb18030")
    payload = text.split('"', 2)[1]
    parts = payload.split(",")
    if len(parts) < 32 or not parts[30]:
        return pd.DataFrame()
    return pd.DataFrame(
        {
            "date": [parts[30]],
            "close": [float(parts[3])],
            "volume": [float(parts[8])],
        }
    )


def download_inputs(
    data_dir: Path,
    start_date: str,
    end_date: str,
    *,
    funds: dict[str, str] | None = None,
    proxy_indexes: dict[str, ProxySpec] | None = None,
) -> None:
    funds = funds or FUNDS
    proxy_indexes = proxy_indexes or PROXY_INDEXES
    data_dir.mkdir(parents=True, exist_ok=True)
    for code in funds:
        nav_series = download_fund_nav(code)
        nav_series.to_csv(data_dir / f"{code}_nav.csv", index=False)

        proxy_spec = proxy_indexes.get(code)
        if proxy_spec is None:
            nav_series.to_csv(data_dir / f"{code}_proxy.csv", index=False)
            continue

        provider, proxy_code, *realtime = proxy_spec
        try:
            proxy_series = download_proxy_index(provider, proxy_code, start_date, end_date)
        except Exception as exc:
            print(
                f"Warning: proxy index {provider}:{proxy_code} failed for {code}, "
                f"using fund NAV as proxy: {exc}"
            )
            proxy_series = None
        selected_proxy = select_proxy_series(nav=nav_series, proxy=proxy_series)
        if realtime and selected_proxy is not nav_series:
            try:
                selected_proxy = append_latest_row(
                    selected_proxy,
                    download_sina_realtime_index(realtime[0]),
                )
            except Exception as exc:
                print(f"Warning: realtime index {realtime[0]} failed for {code}: {exc}")
        selected_proxy.to_csv(
            data_dir / f"{code}_proxy.csv",
            index=False,
        )

    try:
        benchmark = append_latest_row(
            download_proxy_index("csindex", "000300", start_date, end_date),
            download_sina_realtime_index("sh000300"),
        )
        benchmark.to_csv(
            data_dir / "benchmark.csv",
            index=False,
        )
    except Exception as exc:
        print(f"Warning: benchmark index 000300 failed, running without benchmark: {exc}")


def pct(value: object) -> str:
    if isinstance(value, str) and value.strip().endswith("%"):
        return value.strip()
    return f"{float(value) * 100:.2f}%"


def _row_value(row: pd.Series, key: str, default: object = "") -> object:
    return row[key] if key in row and pd.notna(row[key]) else default


def _sell_rows(report: pd.DataFrame) -> pd.DataFrame:
    if "卖出建议" not in report.columns:
        return report.iloc[0:0]
    return report[report["卖出建议"].isin(["止盈减仓", "小比例止盈", "止损减仓", "分批减仓"])]


def next_trading_day_label(trade_date: str) -> str:
    """Return the next A-share trading day label for report wording."""
    scheduler = TradingScheduler()
    next_day = scheduler.next_trading_day(date.fromisoformat(trade_date))
    return next_day.isoformat()


def build_markdown_report(report: pd.DataFrame, trade_date: str) -> str:
    """Build a concise human-facing Markdown report from the Chinese CSV."""
    next_trade_label = next_trading_day_label(trade_date)
    actionable = report[report["最终操作建议"].isin(["尾盘加仓", "小额试探"])]
    if actionable.empty:
        summary = "总判断：今天不适合大额尾盘加仓，整体以观察和等待企稳为主。"
    else:
        names = "、".join(actionable["基金名称"].astype(str).tolist())
        summary = f"总判断：今天不适合大额尾盘加仓；可关注 {names} 的小额试探机会。"

    lines = [
        f"# 基金尾盘操作建议 - {trade_date}",
        "",
        summary,
        "",
        "| 基金 | 代码 | 今日代理涨跌 | 操作等级 | 最终建议 | 建议原因 |",
        "|---|---:|---:|---:|---|---|",
    ]

    for _, row in report.iterrows():
        lines.append(
            "| {name} | {code} | {daily} | {grade} | {action} | {reason} |".format(
                name=_row_value(row, "基金名称"),
                code=str(_row_value(row, "基金代码")).zfill(6),
                daily=pct(_row_value(row, "今日代理涨跌率", 0.0)),
                grade=_row_value(row, "操作等级"),
                action=_row_value(row, "最终操作建议"),
                reason=_row_value(row, "建议原因"),
            )
        )

    sell_rows = _sell_rows(report)
    if not sell_rows.empty:
        lines.extend(
            [
                "",
                "## 尾盘卖出/减仓关注",
                "",
                "| 基金 | 代码 | 卖出等级 | 卖出建议 | 卖出原因 | 卖出评分 |",
                "|---|---:|---:|---|---|---:|",
            ]
        )
        for _, row in sell_rows.iterrows():
            lines.append(
                "| {name} | {code} | {grade} | {action} | {reason} | {score} |".format(
                    name=_row_value(row, "基金名称"),
                    code=str(_row_value(row, "基金代码")).zfill(6),
                    grade=_row_value(row, "卖出等级"),
                    action=_row_value(row, "卖出建议"),
                    reason=_row_value(row, "卖出原因"),
                    score=_row_value(row, "卖出评分", "-"),
                )
            )

    lines.extend(["", "## 逐只依据", ""])
    for _, row in report.iterrows():
        name = _row_value(row, "基金名称")
        code = str(_row_value(row, "基金代码")).zfill(6)
        lines.extend(
            [
                f"### {name} `{code}`",
                (
                    f"- 今日代理涨跌：{pct(_row_value(row, '今日代理涨跌率', 0.0))}；"
                    f"技术信号：{_row_value(row, '技术信号')}；"
                    f"信号原因：{_row_value(row, '信号原因')}"
                ),
                (
                    f"- 代理：{_row_value(row, '代理标的', '-')}；"
                    f"匹配度：{pct(_row_value(row, '代理匹配度', 0.0))}；"
                    f"匹配等级：{_row_value(row, '代理匹配等级', '-')}"
                ),
                (
                    f"- 同类次日上涨/下跌概率：{pct(_row_value(row, '同类次日上涨概率', 0.0))} / "
                    f"{pct(_row_value(row, '同类次日下跌概率', 0.0))}；"
                    f"样本数：{int(float(_row_value(row, '同类样本数', 0)))}"
                ),
                (
                    f"- 同类次日平均/中位数收益：{pct(_row_value(row, '同类次日平均收益', 0.0))} / "
                    f"{pct(_row_value(row, '同类次日中位数收益', 0.0))}；"
                    f"跌超1%/2%概率：{pct(_row_value(row, '同类次日跌超1%概率', 0.0))} / "
                    f"{pct(_row_value(row, '同类次日跌超2%概率', 0.0))}"
                ),
                (
                    f"- 预测：3日上涨概率 {pct(_row_value(row, '3日预测上涨概率', 0.0))}，"
                    f"5日上涨概率 {pct(_row_value(row, '5日预测上涨概率', 0.0))}，"
                    f"5日中位数收益 {pct(_row_value(row, '5日预测中位数收益', 0.0))}，"
                    f"5日跌超2%概率 {pct(_row_value(row, '5日预测跌超2%概率', 0.0))}，"
                    f"评分 {_row_value(row, '预测加仓评分', '-')}"
                ),
                f"- 操作：{_row_value(row, '最终操作建议')}（{_row_value(row, '建议原因')}）",
                (
                    f"- 卖出：{_row_value(row, '卖出建议', '不卖出')}；"
                    f"等级：{_row_value(row, '卖出等级', '-')}；"
                    f"原因：{_row_value(row, '卖出原因', '卖出信号未触发')}"
                ),
                "",
            ]
        )

    lines.extend(
        [
            f"## 下一交易日观察（{next_trade_label}）",
            "",
            "- 高开不追；只有回踩不破且放量修复时，再考虑第二笔。",
            "- 若中间隔周末或节假日，周末消息只作为风险变量，不把非交易日涨跌当成验证信号。",
            "- 连续弱势品种先等企稳，不在贴近日内低位时连续摊平。",
            "- 技术信号和预测结果冲突时，以未来 3-5 日预测胜率、收益和回撤风险为准。",
            "",
            "这不是保证收益的投资建议，只用于辅助你做尾盘加仓和卖出节奏判断。",
            "",
        ]
    )
    return "\n".join(lines)
