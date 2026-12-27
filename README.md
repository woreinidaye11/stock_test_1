# 看图五步 · Five Steps to Reading Stock Charts

[中文说明](README.zh-CN.md)

Follow a U.S. stock watchlist, inspect daily and intraday charts, and screen 261 stocks for pullbacks. The dashboard runs locally. The original practice exercises also work as a static site.

## Run the local dashboard

From the repository root, run the following command with Python 3.10 or newer. The dashboard uses only the standard library.

```sh
python tools/server.py --open
```

Open [the local dashboard](http://127.0.0.1:8765/) or use the **看图五步** desktop shortcut on the configured Windows PC. The local service starts on sign-in there. Run `python tools/server.py --stop` to stop it. Remove the shortcut from the Windows Startup folder to disable automatic startup.

- **自选看板** polls every 30 seconds during active sessions. Select a symbol to inspect daily, five-minute or one-minute charts, the pullback checks, RSI and an estimated VWAP. **编辑自选** accepts up to 20 symbols, including entries such as `NASDAQ:NVDA`.
- **批量筛选** checks the original 261-symbol list every 15 minutes during the session and again after the close. It uses the [same rules as the daily job](tools/today.py). The table lists exclusions and keeps the previous result if coverage drops below 80%. Select **加入自选** to follow a candidate.
- **看图练习** opens the [practice page](http://127.0.0.1:8765/practice/). Export your records before switching between browser origins.

The dashboard requests public [Yahoo Finance quotes](https://help.yahoo.com/kb/SLN2321.html) without an API key. Quotes can lag or be unavailable. Check the exchange timestamp, missing bars and cache warnings. Refresh intervals describe polling frequency. Session reminders use the computer's time zone, while quotes use New York time. The [NYSE calendar](https://www.nyse.com/trade/hours-calendars) is configured through 2029.

The [extended charts](https://help.yahoo.com/kb/SLN26786.html) separate pre-market, after-hours and overnight prices from regular-session signals. Missing bars and insufficient volume are flagged. The default source may omit overnight trades. The optional [Alpaca BOATS feed](https://docs.alpaca.markets/us/docs/245-trading-for-trading-api) uses the environment variables `APCA_API_KEY_ID` and `APCA_API_SECRET_KEY` for historical minute bars delayed by at least 15 minutes. Restart the service after setting them locally.

The server binds to loopback. Ticker symbols are sent to the data provider. The watchlist, cache, logs and optional phone configuration stay in the Git-ignored `.kantu-local/` folder. The service never places orders.

With [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) configured, sign in with the same account on your phone and use the private address under **手机同步**. The phone shares the watchlist and screen with the PC, while practice records and AI settings stay in each browser. The separate loopback listener on port 8766 checks the Tailscale identity and rejects remote shutdown. See the [phone setup instructions](README.zh-CN.md#手机同步).

Run `python -m unittest discover -s tools -v` for offline checks.

## Chart practice

Practice reading **204 historical U.S. stock charts** with the ticker and date hidden. Mark the levels that matter, make a decision, then see how your answer compares with the exercise rules and what happened next. The app shows those results separately, so you can see when following the rules would still have led to a loss.

The interface is in Simplified Chinese. The built-in exercises run in your browser without an account or API key.

## Try your first chart

1. Download or clone the repository, keep the files together, and open `index.html` in a browser.
2. Select **做练习** (Practice) and **回踩** (Pullbacks). Find the recent high and check whether the last candle closed back above the 21-day moving average.
3. Mark the chart with **圈** (circle), **线** (line), or **笔** (pen). Choose **买** (buy) or **不买** (pass).
4. Write down what you saw and select **交上去，看哪里错** (Submit and review). For a quick check, choose **只看答案** (Show answer only).
5. Review the marked chart, the rule checks, and the historical outcome. Select **下一张** for another chart.

## What you can practice

Start with **五步看一张图** for a guided tour of relative strength, volatility, sharp price moves, key levels, and the win rate needed to break even.

| Practice mode | Charts | What you can check after answering |
| --- | ---: | --- |
| 回踩 · Pullbacks | 40 | Which of three pullback conditions were met and how the simulated trade ended |
| 1 天图 · Daily | 84 | How a long, short, or pass decision compares with the move over the next five trading days |
| 5 分钟图 · Five-minute | 40 | Whether the two-period relative strength index (RSI) met the exercise threshold and where price went 30 minutes later |
| 1 分钟图 · One-minute | 40 | Whether a move reversed or continued over the next 30 minutes, with 14-period RSI and volume-weighted average price for context |

Each mode tracks your answers and shows patterns in your mistakes. To review your own chart, select **贴自己的截图**, then paste, drop, or choose an image and draw on it.

## Feedback and saved work

The app checks decisions and annotations on built-in charts locally. For feedback on written explanations or screenshots, you have two options.

- **Copy and paste** with **让 GPT 看一下**. Copy the prompt and any image into ChatGPT, then paste the reply back into the app.
- **Automatic review** with **接上 GPT**. The app saves an OpenAI or Anthropic API key in browser local storage and sends review text and any attached images directly to that provider. API charges may apply. Use **删掉 key** to remove the saved key. Keep keys out of the repository.

Progress stays in the current browser. Use **导出记录** to save `看图记录.json` and **导入记录** to restore it in another browser or on another device. The export can contain personal notes and chart images. It excludes the API key.

## Hosting the static practice page

Opening `index.html` directly uses the bundled snapshot. To load [today.json](today.json) separately and try offline caching, run this from the repository root with Python 3, then open [localhost:8000](http://localhost:8000/).

```sh
python -m http.server 8000 --bind 127.0.0.1
```

For GitHub Pages, use the root of `main` as the publishing source. You can install the hosted app from a supported browser or use **Add to Home Screen** in Safari on iPhone. The service worker caches the practice files for offline use. Fresh data and AI reviews require a connection.

The [每天换新图 workflow](.github/workflows/today.yml) schedules two runs of [tools/today.py](tools/today.py) each weekday after the U.S. close. It looks for pullbacks near the 21-day moving average and commits `today.json` only when the snapshot changes. To request a refresh on GitHub, choose **Actions → 每天换新图 → Run workflow**. The page shows the snapshot date and lists the next session in Adelaide time.

Daily data comes from [jiaren19/market-data](https://github.com/jiaren19/market-data) and intraday examples from [GetData samples](https://github.com/getdata-finance). Built with Claude for educational use. Historical outcomes do not predict future returns.
