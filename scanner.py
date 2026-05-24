#!/usr/bin/env python3
"""
Heiken Ashi Daily Scanner
Scans top 30 S&P 500 stocks by market cap for a 2-candle HA reversal pattern:

  Candle N-1 (yesterday): Doji  (body <= 20% of HA range, any color)
  Candle N   (today):     Open=High (bearish) OR Open=Low (bullish)

Email is sent only when at least one stock matches the pattern.
Report includes HA values for both candles plus YTD VWAP, 50-SMA, 200-SMA.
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
DOJI_THRESHOLD = 0.20       # body <= 20% of HA candle range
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


def _is_doji(row: pd.Series) -> bool:
    """True when the HA candle body is <= DOJI_THRESHOLD of the total range."""
    h, l = row["HA_High"], row["HA_Low"]
    total_range = h - l
    if total_range < 1e-10:
        return False
    return abs(row["HA_Close"] - row["HA_Open"]) / total_range <= DOJI_THRESHOLD


def _no_wick_signal(row: pd.Series) -> str | None:
    """Return 'Open=High (Bearish)', 'Open=Low (Bullish)', both joined, or None."""
    o, h, l, c = row["HA_Open"], row["HA_High"], row["HA_Low"], row["HA_Close"]
    tolerance = c * NO_WICK_TOLERANCE
    upper_wick = h - max(o, c)
    lower_wick = min(o, c) - l

    parts = []
    if upper_wick <= tolerance:
        parts.append("Open=High (Bearish)")
    if lower_wick <= tolerance:
        parts.append("Open=Low (Bullish)")
    return " | ".join(parts) if parts else None


def detect_reversal_pattern(ha: pd.DataFrame) -> tuple[str | None, pd.Series | None]:
    """
    Check the last two HA candles for the reversal pattern:
      N-1: Doji
      N  : Open=High or Open=Low

    Returns (signal_string, doji_row) if pattern found, else (None, None).
    """
    if len(ha) < 2:
        return None, None

    doji_row   = ha.iloc[-2]
    today_row  = ha.iloc[-1]

    if not _is_doji(doji_row):
        return None, None

    signal = _no_wick_signal(today_row)
    if signal is None:
        return None, None

    return f"Doji → {signal}", doji_row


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

        ha       = calculate_heiken_ashi(df)
        today    = ha.iloc[-1]
        signal, doji_row = detect_reversal_pattern(ha)

        ytd_vwap = calculate_ytd_vwap(df)
        close    = df["Close"]
        sma50    = close.rolling(50).mean().iloc[-1]
        sma200   = close.rolling(200).mean().iloc[-1] if len(df) >= 200 else None

        def fmt(v):
            return round(float(v), 2) if v is not None and not (isinstance(v, float) and np.isnan(v)) else None

        result = {
            "ticker":        ticker,
            "scan_date":     df.index[-1].strftime("%Y-%m-%d"),
            "price":         fmt(close.iloc[-1]),
            "signal":        signal,
            # Today's candle (the open=high / open=low confirmation)
            "ha_open":       fmt(today["HA_Open"]),
            "ha_high":       fmt(today["HA_High"]),
            "ha_low":        fmt(today["HA_Low"]),
            "ha_close":      fmt(today["HA_Close"]),
            "ytd_vwap":      fmt(ytd_vwap),
            "sma50":         fmt(sma50),
            "sma200":        fmt(sma200),
        }

        # Doji candle (N-1) — only present when pattern matched
        if doji_row is not None:
            result["doji_date"]  = ha.index[-2].strftime("%Y-%m-%d")
            result["doji_open"]  = fmt(doji_row["HA_Open"])
            result["doji_high"]  = fmt(doji_row["HA_High"])
            result["doji_low"]   = fmt(doji_row["HA_Low"])
            result["doji_close"] = fmt(doji_row["HA_Close"])

        return result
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
    return "neutral"


def build_html_report(results: list[dict], scan_date: str) -> str:
    signals = [r for r in results if r["signal"]]

    def money(v):
        return f"${v:,.2f}" if v is not None else "N/A"

    rows = ""
    for r in signals:
        css = _signal_css(r["signal"])
        rows += f"""
        <tr>
          <td><strong>{r['ticker']}</strong></td>
          <td class="{css}">{r['signal']}</td>
          <td>{money(r['price'])}</td>
          <td class="subhead" colspan="4">Doji candle ({r.get('doji_date', '—')})</td>
          <td class="subhead" colspan="4">Today's candle ({r['scan_date']})</td>
          <td>{money(r['ytd_vwap'])}</td>
          <td>{money(r['sma50'])}</td>
          <td>{money(r['sma200'])}</td>
        </tr>
        <tr class="detail">
          <td colspan="3"></td>
          <td>{money(r.get('doji_open'))}</td>
          <td>{money(r.get('doji_high'))}</td>
          <td>{money(r.get('doji_low'))}</td>
          <td>{money(r.get('doji_close'))}</td>
          <td>{money(r['ha_open'])}</td>
          <td>{money(r['ha_high'])}</td>
          <td>{money(r['ha_low'])}</td>
          <td>{money(r['ha_close'])}</td>
          <td colspan="3"></td>
        </tr>"""

    signal_table = f"""
    <h2>&#9888; Reversal Pattern Stocks ({len(signals)})</h2>
    <p style="font-size:13px;color:#555;">Pattern: <strong>Doji (N-1) &rarr; Open=High or Open=Low (today)</strong></p>
    <table>
      <tr>
        <th rowspan="2">Ticker</th>
        <th rowspan="2">Signal</th>
        <th rowspan="2">Price</th>
        <th colspan="4" style="background:#2a2a4a;text-align:center;">Doji Candle (N-1)</th>
        <th colspan="4" style="background:#16213e;text-align:center;">Today's Candle (N)</th>
        <th rowspan="2">YTD VWAP</th>
        <th rowspan="2">50 SMA</th>
        <th rowspan="2">200 SMA</th>
      </tr>
      <tr>
        <th>HA Open</th><th>HA High</th><th>HA Low</th><th>HA Close</th>
        <th>HA Open</th><th>HA High</th><th>HA Low</th><th>HA Close</th>
      </tr>
      {rows}
    </table>"""

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  body      {{ font-family: Arial, sans-serif; font-size: 14px; color: #222; background: #f4f4f4; }}
  .wrapper  {{ max-width: 1100px; margin: 20px auto; background: #fff; padding: 24px 30px;
               border-radius: 6px; box-shadow: 0 2px 8px rgba(0,0,0,.12); }}
  h1        {{ color: #1a1a2e; margin-bottom: 4px; }}
  h2        {{ color: #16213e; border-bottom: 2px solid #e94560; padding-bottom: 4px; margin-top: 28px; }}
  .summary  {{ font-size: 15px; color: #555; margin-bottom: 20px; }}
  .count    {{ font-size: 22px; font-weight: bold; color: #e94560; }}
  table     {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
  th        {{ background: #1a1a2e; color: #fff; padding: 9px 11px; text-align: left; white-space: nowrap; }}
  td        {{ padding: 7px 11px; border-bottom: 1px solid #e8e8e8; }}
  tr.detail td {{ padding: 4px 11px 10px; border-bottom: 2px solid #ccc; color: #555; font-size: 12px; }}
  tr:hover  {{ background: #fafafa; }}
  .subhead  {{ font-size: 11px; color: #888; font-style: italic; text-align: center; }}
  .bullish  {{ color: #2d6a4f; font-weight: bold; }}
  .bearish  {{ color: #c1121f; font-weight: bold; }}
  .neutral  {{ color: #d4a017; font-weight: bold; }}
  .footer   {{ font-size: 11px; color: #aaa; margin-top: 28px; border-top: 1px solid #eee; padding-top: 10px; }}
</style>
</head>
<body>
<div class="wrapper">
  <h1>Heiken Ashi Reversal Scanner</h1>
  <div class="summary">
    Date: <strong>{scan_date}</strong> &nbsp;|&nbsp;
    Universe: <strong>Top 30 S&amp;P 500 by Market Cap</strong> &nbsp;|&nbsp;
    Signals: <span class="count">{len(signals)}</span> / {len(results)}
  </div>
  {signal_table}
  <div class="footer">
    Data: Yahoo Finance via yfinance &nbsp;|&nbsp;
    Pattern: Doji (body &le; 20% of HA range) followed by Open=High or Open=Low &nbsp;|&nbsp;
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

    if signal_count == 0:
        logger.info("No reversal patterns found today — email not sent.")
        return

    html = build_html_report(results, scan_date)
    send_email(html, scan_date, signal_count)


if __name__ == "__main__":
    main()
