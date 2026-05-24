# Heiken Ashi Daily Scanner

Scans the **top 30 S&P 500 stocks by market cap** every weekday after market close for key Heiken Ashi candle signals, then emails an HTML report to your inbox.

---

## Signals Detected

| Signal | Definition | Interpretation |
|--------|-----------|----------------|
| **Doji** | HA body ≤ 10% of total HA candle range | Indecision / potential reversal |
| **Open=High (Bearish)** | No upper wick — HA Open = HA High | Strong bearish continuation |
| **Open=Low (Bullish)** | No lower wick — HA Open = HA Low | Strong bullish continuation |

A candle can carry multiple labels (e.g. `Open=High | Doji`).

---

## Report Contents

For every stock with a signal:

- **Ticker** and **Signal type**
- **Current price**
- **HA Open / High / Low / Close** values
- **YTD Anchored VWAP** — cumulative VWAP anchored from the first trading day of the current year
- **50-day SMA**
- **200-day SMA**

Stocks with no signal are shown in a secondary table with price and indicator values.

---

## How Heiken Ashi Is Calculated

```
HA Close  = (Open + High + Low + Close) / 4
HA Open   = (Previous HA Open + Previous HA Close) / 2
HA High   = max(High, HA Open, HA Close)
HA Low    = min(Low,  HA Open, HA Close)
```

Computed from 1 year of daily OHLC data sourced from Yahoo Finance via `yfinance`.

---

## Universe Selection

The script maintains a curated pool of ~60 known large-cap S&P 500 names. On every run it fetches live market caps via `yfinance` and dynamically selects the **top 30 by market cap**. This keeps the universe current without requiring a full S&P 500 data feed.

---

## Schedule

The GitHub Actions workflow runs **Monday–Friday at 21:30 UTC**:

| Season | UTC | US Eastern |
|--------|-----|-----------|
| Summer (EDT, UTC−4) | 21:30 | 5:30 PM ET |
| Winter (EST, UTC−5) | 21:30 | 4:30 PM ET |

Market closes at 4:00 PM ET, so the daily candle is always fully formed by the time the scan runs.

You can also trigger a run manually from the **Actions** tab → **Run workflow**.

---

## Setup

### Prerequisites

- A GitHub repository with Actions enabled
- A Gmail account with 2-Step Verification turned on

---

### Step 1 — Create a Gmail App Password

1. Go to [myaccount.google.com](https://myaccount.google.com) → **Security** → **2-Step Verification** → **App passwords**
2. Create a new app password — name it `HA Scanner`
3. Copy the 16-character password (you won't see it again)

---

### Step 2 — Add GitHub Secrets

In your repo: **Settings → Secrets and variables → Actions → New repository secret**

| Secret name | Value |
|---|---|
| `GMAIL_USER` | Your Gmail address e.g. `you@gmail.com` |
| `GMAIL_APP_PASSWORD` | The 16-char app password from Step 1 |

---

### Step 3 — Push to GitHub

```bash
git init
git add .
git commit -m "Initial Heiken Ashi scanner"
git remote add origin https://github.com/YOUR_USERNAME/heiken-ashi-scanner.git
git push -u origin master
```

---

### Step 4 — Test a Manual Run

Go to **Actions → Heiken Ashi Daily Scanner → Run workflow** to verify the scan and email work before the first scheduled run.

---

## Local Development

```bash
# Install dependencies
pip install -r requirements.txt

# Set environment variables
export GMAIL_USER="you@gmail.com"
export GMAIL_APP_PASSWORD="your-app-password"

# Run the scanner
python scanner.py
```

---

## Project Structure

```
heiken-ashi-scanner/
├── scanner.py                        # Main scanner and email logic
├── requirements.txt                  # Python dependencies
├── README.md                         # This file
└── .github/
    └── workflows/
        └── heiken_ashi_scan.yml      # GitHub Actions schedule
```

---

## Dependencies

| Package | Purpose |
|---------|---------|
| `yfinance` | Daily OHLC + volume data from Yahoo Finance |
| `pandas` | Data manipulation |
| `numpy` | Numerical calculations |

All standard library — no paid data API required.

---

## Email Report Preview

**Subject:** `HA Scanner | 2026-05-24 | 3 signal(s) found`

The HTML body contains:
1. A header with scan date, universe, and signal count
2. A highlighted table of stocks with signals (color-coded: green = bullish, red = bearish, amber = doji)
3. A secondary table of all other scanned stocks with their indicator values

---

## Notes

- **GOOG vs GOOGL** — Both share classes are in the candidate pool; whichever ranks higher by market cap is included.
- **BRK-B** — Ticker uses a hyphen as required by Yahoo Finance (not a dot).
- **200 SMA** — Shown as `N/A` if fewer than 200 trading days of data are available for a stock.
- **Weekends / holidays** — The cron only fires on weekdays (`1-5`). If a US holiday falls on a weekday, `yfinance` will return the last available candle and the scan will run normally.
