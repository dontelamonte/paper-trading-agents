# Paper trading agents

Three paper trading agents for the top 3 asymmetric strategies from the trading bot research file. **Paper only: nothing here places real orders.** Every decision is logged to `data/ledger.csv` and can be exported in the same column order as the tracker sheet's Log tab.

| Agent | Command | Strategy | Data (all free, no API keys) | Run when |
| --- | --- | --- | --- | --- |
| Weather | `python -m paper_agents weather` | Buy cheap Kalshi daily-high brackets when the forecast ensemble says they are underpriced | Kalshi public market data, Open-Meteo ensemble API (GFS + ECMWF members) | 8 AM and 10:30 AM Eastern |
| BTC Swing | `python -m paper_agents btc` | 50-day trend filter + 20-day breakout, long or short, 1% risk per trade | Binance.US public daily candles | Once a day after 8 PM Eastern (daily close) |
| Data Release | `python -m paper_agents data-release` | Buy Kalshi CPI / jobs / Fed brackets priced below the forecast model, 1 to 7 days before the release | Kalshi public market data + your forecast inputs in `config.json` | Once a day |

`python -m paper_agents summary` prints P&L, open exposure and calibration. `python -m paper_agents export > log.csv` gives rows for the tracker's Log tab.

## Setup

On macOS use `python3` (run `xcode-select --install` if it is missing). After `source .venv/bin/activate`, plain `python` works in that window.

```bash
git clone https://github.com/dontelamonte/paper-trading-agents
cd paper-trading-agents
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp config.example.json config.json   # then edit
python -m paper_agents weather
```

Run on a schedule with cron (`crontab -e`), adjusting the path:

```
0 8,10,14,18 * * * cd ~/paper-trading-agents && .venv/bin/python -m paper_agents weather   >> data/weather.log 2>&1
15 9 * * *    cd ~/paper-trading-agents && .venv/bin/python -m paper_agents calibrate    >> data/weather.log 2>&1
30 10 * * *   cd ~/paper-trading-agents && .venv/bin/python -m paper_agents data-release >> data/release.log 2>&1
5 20 * * *    cd ~/paper-trading-agents && .venv/bin/python -m paper_agents btc          >> data/btc.log 2>&1
```

Your Mac has to be awake for cron to run. If it sleeps at night, the morning run catches up, but the 8 PM BTC run is skipped on nights the lid is closed. A small always-on server fixes that later.

## Weather calibration

Forecast models often run a few degrees warm or cold at the exact station Kalshi settles on (Central Park, Chicago Midway, and so on). So each city starts in **watch only** mode:

1. Every weather run saves the next day's forecast to `data/weather_forecasts.csv`.
2. `python -m paper_agents calibrate` pulls each station's official high from the National Weather Service daily climate report (the same source Kalshi settles on) and compares it with the saved forecast.
3. After 7 days of comparisons, the city gets a measured bias and spread in `data/weather_bias.json` and starts paper betting with them.

`python -m paper_agents check-cities` prints each city's settlement rule from Kalshi so you can confirm the station and coordinates. To bet before calibration anyway, set `"require_calibration": false` in config.json.

## How each agent decides

**Weather.** For each open Kalshi high-temperature event, it pulls every ensemble member's forecast daily high for the station, widens each member by `spread_f` degrees (raw ensembles are over-confident), adds a per-city `bias`, and computes each bracket's probability. It buys Yes when the model probability is at least 2x the ask, or 10 points above it, and the ask is 60 cents or less. Two safety checks come first: if the model's middle temperature is more than 2.5°F from the market's (`max_median_gap_f`), the whole event goes to the watch list instead, and contracts under 3 cents are skipped (`min_price`), since penny long shots lose money on average. Same-day markets stop after 11 AM local time, when faster traders know the morning readings. Settles automatically from Kalshi results.

**BTC Swing.** On each new daily close: long when price closes above its 50-day average and above the prior 20-day high; short when below both. Two exit variants run side by side so you can compare them:
- `partial_trail` (main): 2x ATR stop, sell half at 2R, trail the rest at 3x ATR from the best close.
- `ratchet` (test): the YouTube comment's profit-locking ratchet (3x ATR, lock 50% at +2.5%, 65% at +5%, trail tightens to 0.8x / 0.6x ATR). Logged as `2. BTC swing (ratchet test)`.
Shorts are simulated (Binance.US is spot only) and credit an estimated daily funding rate from the config.

**Data Release.** For each release in `config.json`, it treats the outcome as normal around `forecast_mean` with `forecast_sd` (the typical size of past forecast misses), rounds to the reporting step, and applies the same edge rule. You update the forecast before each run, for example from the Cleveland Fed inflation nowcast for CPI.

## Risk caps (in code, per agent)

- Max stake per bet: $20 weather, $25 data release; BTC risks 1% of the account per trade, max 2x leverage on shorts.
- Max open: 15% of the account in total, $60 per city-day, $100 per release.
- Daily loss stop: no new bets after a 2% realized loss in a day.
- Kill switch: any data error stops the run with no trades.

## Before trusting results

1. **Confirm market rules.** Each Kalshi market names its resolving station and source. Check the station coordinates in `config.json` match, and that the series tickers are right (only `KXHIGHNY` is filled in).
2. **Calibrate.** After 50 to 100 settled bets, compare model probability to hit rate (`summary`). Tune `bias` and `spread_f` per city.
3. **Fees.** Kalshi taker fee is `0.07 x contracts x P x (1 - P)`, rounded up to the cent; maker orders are free on most markets. The paper fills assume you take the ask.

Not financial or tax advice.

## Dashboard

See everything on one page:

```
python -m paper_agents dashboard
```

This builds `data/dashboard.html` from your trade log and opens it in your browser. It shows total P&L, a card per agent with a health check (red if a run failed or hasn't run in 26 hours), a P&L chart, open positions, calibration (is the model's 30% really 30%?), the weather watch list and recent trades. The page refreshes itself every 5 minutes, so to keep it current, add `--no-open` to your cron schedule after the agent runs:

```
*/30 * * * * cd ~/paper-trading-agents && .venv/bin/python -m paper_agents dashboard --no-open
```

## Public dashboard on Vercel

`python -m paper_agents dashboard --no-open --publish` builds the page and uploads it to the Vercel project `paper-trading-dashboard` as a public production site at https://paper-trading-dashboard-lyart.vercel.app. It needs a Vercel token in `config.json` under `"vercel"` (create one at vercel.com/account/settings/tokens). config.json is git-ignored, so the token stays on your Mac. Add `--publish` to the dashboard line in your schedule to keep the public page current.
