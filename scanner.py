#!/usr/bin/env python3
"""
Heiken Ashi Daily Scanner
Scans top 30 S&P 500 stocks by market cap for HA candle signals:
  - Doji (body <= 10% of total HA range)
  - Open=High (no upper wick, bearish continuation signal)
  - Open=Low  (no lower wick, bullish continuation signal)

Sends an HTML email report with YTD anchored VWAP, 50-SMA, and 200-SMA.
"""

import os
import logging
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from datetime import datetime, date
import warnings
warnings.filterwarnings('ignore')

import numpy as np
import pandas as pd
import yfinance as yf

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s %(levelname)s %(message)s'
)
logger = logging.getLogger(__name__)

RECIPIENT_EMAIL = "avin.khurana18@gmail.com"
DOJI_THRESHOLD = 0.10       # body <= 10% of HA candle range
NO_WICK_TOLERANCE = 0.001   # 0.1% of close price — tolerance for "no wick"

# Curated pool of the largest S&P 500 components (~60 names).
# We fetch live market caps, rank, and keep the top 30.
LARGE_CAP_POOL = [
    "AAPL", "NVDA", "MSFT", "AMZN", "GOOGL", "GOOG", "META", "TSLA", "AVGO",
    "BRK-B", "JPM", "LLY", "V", "WMT", "UNH", "XOM", "MA", "ORCL", "COST",
    "HD", "NFLX", "PG", "BAC", "ABBV", "CRM", "KO", "MRK", "CVX", "AMD",
    "ACN", "TMO", "NOW", "ISRG", "QCOM", "GE", "RTX", "TXN", "GS", "SPGI",
    "AMGN", "CAT", "AXP", "MS", "BLK", "AMAT", "MU", "ADI", "LRCX", "PANW",
    "APP", "PLTR", "UBER", "DE", "PFE", "NEE", "HON", "BSX", "REGN", "VRTX",
]


# ---------------------------------------------------------------------------
# Universe selection
# ---------------------------------------------------------------------------

def get_top30_by_marketcap() -> list[str]:
    """Return the top 30 tickers from LARGE_CAP_POOL ranked by live market cap."""
    logger.info("Fetching market caps (%d candidates)...", len(LARGE_CAP_POOL))
    market_caps: dict[str, float] = {}

    for ticker in LARGE_CAP_POOL:
        try:
            mc = yf.Ticker(ticker).fast_info.market_cap
            if mc and mc > 0:
                market_caps[ticker] = mc
        except Exception as exc:
            logger.warning("Market cap unavailable for %s: %s", ticker, exc)

    ranked = sorted(market_caps.items(), key=lambda x: x[1], reverse=True)
    top30 = [t for t, _ in ranked[:30]]
    logger.info("Top 30: %s", top30)
    return top30


# ---------------------------------------------------------------------------
# Heiken Ashi
# ---------------------------------------------------------------------------

def calculate_heiken_ashi(df: pd.DataFrame) -> pd.DataFrame:
    """Compute HA candles from a standard OHLC DataFrame."""
    ha_close = (df["Open"] + df["High"] + df["Low"] + df["Close"]) / 4

    ha_open_vals = [(df["Open"].iloc[0] + df["Close"].iloc[0]) / 2]
    for i in range(1, len(df)):
        ha_open_vals.append((ha_open_vals[-1] + ha_close.iloc[i - 1]) / 2)

    ha_open = pd.Series(ha_open_vals, index=df.index)
    ha_high = pd.concat([df["High"], ha_open, ha_close], axis=1).max(axis=1)
    ha_low  = pd.concat([df["Low"],  ha_open, ha_close], axis=1).min(axis=1)

    return pd.DataFrame(
        {"HA_Open": ha_open, "HA_High": ha_high, "HA_Low": ha_low, "HA_Close": ha_close},
        index=df.index,
    )


def classify_ha_candle(row: pd.Series) -> str | None:
    """
    Return a signal string for the given HA candle row, or None if no signal.
    Priority: Open=High / Open=Low are checked first; Doji last.
    A candle can carry multiple labels (e.g. 'Open=High | Doji').
    """
    o, h, l, c = row["HA_Open"], row["HA_High"], row["HA_Low"], row["HA_Close"]
    total_range = h - l
    if total_range < 1e-10:
        return None

    body        = abs(c - o)
    upper_wick  = h - max(o, c)
    lower_wick  = min(o, c) - l
    tolerance   = c * NO_WICK_TOLERANCE

    signals = []
    if upper_wick <= tolerance:
        signals.append("Open=High (Bearish)")
    if lower_wick <= tolerance:
        signals.append("Open=Low (Bullish)")
    if body / total_range <= DOJI_THRESHOLD:
        signals.append("Doji")

    return " | ".join(signals) if signals else None


# ---------------------------------------------------------------------------
# Indicators
# ---------------------------------------------------------------------------

def calculate_ytd_vwap(df: pd.DataFrame) -> float | None:
    """Anchored VWAP from the first trading day of the current calendar year."""
    ytd = df[df.index.year == datetime.now().year].copy()
    if ytd.empty:
        return None
    typical = (ytd["High"] + ytd["Low"] + ytd["Close"]) / 3
    cumtp  = (typical * ytd["Volume"]).cumsum()
    cumvol = ytd["Volume"].cumsum()
    vwap_series = cumtp / cumvol
    return float(vwap_series.iloc[-1])


# ---------------------------------------------------------------------------
# Per-stock scan
# ---------------------------------------------------------------------------

def scan_stock(ticker: str) -> dict | None:
    """Download data and compute all metrics for one ticker."""
    try:
        df = yf.download(ticker, period="1y", interval="1d",
                         auto_adjust=True, progress=False)
        if df.empty or len(df) < 5:
            logger.warning("%s: insufficient data", ticker)
            return None

        # yfinance sometimes returns MultiIndex columns for a single ticker
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)

        ha = calculate_heiken_ashi(df)
        last_ha = ha.iloc[-1]
        signal  = classify_ha_candle(last_ha)

        ytd_vwap = calculate_ytd_vwap(df)
        close    = df["Close"]
        sma50    = close.rolling(50).mean().iloc[-1]
        sma200   = close.rolling(200).mean().iloc[-1] if len(df) >= 200 else None

        def fmt(v):
            return round(float(v), 2) if v is not None and not (isinstance(v, float) and np.isnan(v)) else None

        return {
            "ticker":        ticker,
            "scan_date":     df.index[-1].strftime("%Y-%m-%d"),
            "price":         fmt(close.iloc[-1]),
            "signal":        signal,
            "ha_open":       fmt(last_ha["HA_Open"]),
            "ha_high":       fmt(last_ha["HA_High"]),
            "ha_low":        fmt(last_ha["HA_Low"]),
            "ha_close":      fmt(last_ha["HA_Close"]),
            "ytd_vwap":      fmt(ytd_vwap),
            "sma50":         fmt(sma50),
            "sma200":        fmt(sma200),
        }
    except Exception as exc:
        logger.error("Error scanning %s: %s", ticker, exc)
        return None


# ---------------------------------------------------------------------------
# Email report
# ---------------------------------------------------------------------------

def _signal_css(signal: str) -> str:
    if "Bullish" in signal:
        return "bullish"
    if "Bearish" in signal:
        return "bearish"
    return "doji"


def build_html_report(results: list[dict], scan_date: str) -> str:
    signals    = [r for r in results if r["signal"]]
    no_signals = [r for r in results if not r["signal"]]

    def money(v):
        return f"${v:,.2f}" if v is not None else "N/A"

    rows_signals = ""
    for r in signals:
        css = _signal_css(r["signal"])
        rows_signals += f"""
        <tr>
          <td><strong>{r['ticker']}</strong></td>
          <td class="{css}">{r['signal']}</td>
          <td>{money(r['price'])}</td>
          <td>{money(r['ha_open'])}</td>
          <td>{money(r['ha_close'])}</td>
          <td>{money(r['ha_high'])}</td>
          <td>{money(r['ha_low'])}</td>
          <td>{money(r['ytd_vwap'])}</td>
          <td>{money(r['sma50'])}</td>
          <td>{money(r['sma200'])}</td>
        </tr>"""

    signal_table = f"""
    <h2>&#9888; Stocks with HA Signals ({len(signals)})</h2>
    <table>
      <tr>
        <th>Ticker</th><th>Signal</th><th>Price</th>
        <th>HA Open</th><th>HA Close</th><th>HA High</th><th>HA Low</th>
        <th>YTD VWAP</th><th>50 SMA</th><th>200 SMA</th>
      </tr>
      {rows_signals}
    </table>""" if signals else "<p><em>No HA signals today.</em></p>"

    rows_other = ""
    for r in no_signals:
        rows_other += f"""
        <tr>
          <td><strong>{r['ticker']}</strong></td>
          <td>{money(r['price'])}</td>
          <td>{money(r['ytd_vwap'])}</td>
          <td>{money(r['sma50'])}</td>
          <td>{money(r['sma200'])}</td>
        </tr>"""

    other_table = f"""
    <h2>Other Stocks — No Signal ({len(no_signals)})</h2>
    <table>
      <tr><th>Ticker</th><th>Price</th><th>YTD VWAP</th><th>50 SMA</th><th>200 SMA</th></tr>
      {rows_other}
    </table>""" if no_signals else ""

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  body      {{ font-family: Arial, sans-serif; font-size: 14px; color: #222; background: #f4f4f4; }}
  .wrapper  {{ max-width: 1000px; margin: 20px auto; background: #fff; padding: 24px 30px;
               border-radius: 6px; box-shadow: 0 2px 8px rgba(0,0,0,.12); }}
  h1        {{ color: #1a1a2e; margin-bottom: 4px; }}
  h2        {{ color: #16213e; border-bottom: 2px solid #e94560; padding-bottom: 4px; margin-top: 28px; }}
  .summary  {{ font-size: 15px; color: #555; margin-bottom: 20px; }}
  .count    {{ font-size: 22px; font-weight: bold; color: #e94560; }}
  table     {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
  th        {{ background: #1a1a2e; color: #fff; padding: 9px 11px; text-align: left; white-space: nowrap; }}
  td        {{ padding: 7px 11px; border-bottom: 1px solid #e8e8e8; }}
  tr:hover  {{ background: #fafafa; }}
  .bullish  {{ color: #2d6a4f; font-weight: bold; }}
  .bearish  {{ color: #c1121f; font-weight: bold; }}
  .doji     {{ color: #d4a017; font-weight: bold; }}
  .footer   {{ font-size: 11px; color: #aaa; margin-top: 28px; border-top: 1px solid #eee; padding-top: 10px; }}
</style>
</head>
<body>
<div class="wrapper">
  <h1>Heiken Ashi Daily Scanner</h1>
  <div class="summary">
    Date: <strong>{scan_date}</strong> &nbsp;|&nbsp;
    Universe: <strong>Top 30 S&amp;P 500 by Market Cap</strong> &nbsp;|&nbsp;
    Signals: <span class="count">{len(signals)}</span> / {len(results)}
  </div>
  {signal_table}
  {other_table}
  <div class="footer">
    Data: Yahoo Finance via yfinance &nbsp;|&nbsp;
    Doji threshold: body &le; 10% of HA range &nbsp;|&nbsp;
    VWAP anchored from first trading day of {scan_date[:4]}
  </div>
</div>
</body>
</html>"""


def send_email(html_body: str, scan_date: str, signal_count: int) -> None:
    gmail_user = os.environ["GMAIL_USER"]
    gmail_pass = os.environ["GMAIL_APP_PASSWORD"]

    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"HA Scanner | {scan_date} | {signal_count} signal(s) found"
    msg["From"]    = gmail_user
    msg["To"]      = RECIPIENT_EMAIL
    msg.attach(MIMEText(html_body, "html"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(gmail_user, gmail_pass)
        server.sendmail(gmail_user, RECIPIENT_EMAIL, msg.as_string())

    logger.info("Email sent to %s", RECIPIENT_EMAIL)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    scan_date = date.today().strftime("%Y-%m-%d")
    logger.info("=== Heiken Ashi scan starting: %s ===", scan_date)

    top30   = get_top30_by_marketcap()
    results = []
    for ticker in top30:
        logger.info("Scanning %s...", ticker)
        result = scan_stock(ticker)
        if result:
            results.append(result)

    signal_count = sum(1 for r in results if r["signal"])
    logger.info("Scan complete — %d signal(s) across %d stocks", signal_count, len(results))

    html = build_html_report(results, scan_date)
    send_email(html, scan_date, signal_count)


if __name__ == "__main__":
    main()
