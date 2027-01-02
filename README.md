# 看图五步 · Five Steps to Reading Stock Charts

[中文说明](README.zh-CN.md)

**v74** adds [Long or short?](http://127.0.0.1:8765/?ask=MU#direction) on desktop and mobile. Ask about one US ticker, including stocks outside the watchlist. The answer separates directional bias from a regular-session retest, shows what would invalidate it and identifies the quote source and time. Weekend contracts are for observation only. [Rules and local API](docs/direction.md)

**v73** keeps reports of military strikes [pinned for 24 hours](http://127.0.0.1:8765/#marketNews). Optional [Claude phone alerts](docs/phone.md) can run on weekends and during quiet hours. The service needs an awake, connected PC. [Check dispatch status](http://127.0.0.1:8765/#messages).

**v72** adds [market breadth, sector breakdowns, relative leaders and daily reviews](http://127.0.0.1:8765/#leadership). Compare two hypothetical EMA exits through 10R and 20R without changing the original cash plan. During closures, [the top panel](http://127.0.0.1:8765/#riskPulse) separates weekend perpetual contracts from stock prices. [News](http://127.0.0.1:8765/#marketNews) keeps regional conflicts separate. [Data sources, timing and limits](docs/market-review.md).

The [Martin Luk October case study](docs/luk-rejection.md) checks the reported monthly return and tests failed bounces, re-entry after stops and inverse ETF execution. See the [five-minute replay results](docs/luk-rejection.csv). Live alerts are unchanged.

The [monthly return study](docs/monthly-50.md) compares the v71 cash rules, adding to winners, sector rotation and individual leaders. The [monthly CSV](docs/monthly-50.csv) covers 200 complete months for funds and 131 for individual leaders. This offline study leaves dashboard signals unchanged.

[Martin Luk · First-hour setups](http://127.0.0.1:8765/#luk) reviews three long and three short patterns, shows failed filters, and tracks timely observations separately from late discoveries. The [replay notes](docs/luk-opening.md) cover entry delays, costs, cash risk examples and a post hoc volatility, trend and volume filter. Research only. No broker orders or changes to cash picks.

Open [Kantu locally](http://127.0.0.1:8765/). Select **中文 / EN** at the top of the watchlist, practice page or memory-sector review. Each browser remembers its choice for that address. Original headlines, personal notes and older Chinese-only reports stay in their source language. New Claude reports request both versions in one call.

The [cash comparison](http://127.0.0.1:8765/#gearing) names one trade for the next session: the best combined rank of win rate and average net return in the same kind of market. In a weak market half is sold at the planned exit and the rest is [trailed](docs/trailing.md). [Selection, costs and limitations](docs/cash-pick.md) include inverse ETF tests and a missed-scan example. The [Martin Luk study](docs/martin-luk-playbook.md) links to [144 video timestamps](docs/martin-luk-streams.csv).

The [hourly scanner](http://127.0.0.1:8765/#leaders) displays three gainers and three decliners independently of the six setup candidates. Optional phone alerts start with what to do, at what price and how many shares. Tapping one opens the full text, and the [alert record](http://127.0.0.1:8765/#messages) keeps them all. [What is sent and when](docs/phone.md)

[Claude reports](http://127.0.0.1:8765/#claude) use the signed-in local Claude Code CLI for overnight, premarket, opening, hourly, closing and post-close reviews. Run `python tools/claude_reports.py enable` to opt in on this computer. Use `status` to check upcoming runs or `disable` to stop new requests. This sends market snapshots and model signal history to Claude and consumes plan usage. [Schedule and privacy details](docs/briefings.md#claude-简报)

[Scheduled market reviews](http://127.0.0.1:8765/#briefings) capture eight sector baskets, watchlist quotes, relative strength and signal outcomes at 11:30 and 19:30 Adelaide time and 15 minutes before the US open and after the close. Browse recent snapshots and export CSV on the same local dashboard. [Schedule and coverage notes in Chinese](docs/briefings.md)

[Surge analysis](http://127.0.0.1:8765/#surge) follows stocks that trade at least 5% above the prior close, including those that subsequently fade. It compares long and short returns at identical entry and exit prices. [Study design and limitations](docs/surge.md) cover costs, sample selection and the risk of shorting.

[Cross-sector watch](http://127.0.0.1:8765/#leaders) scans US equities after the open, hourly during the session, near the close and after settlement of the daily bar. Compare up to six selloffs, rebounds and leaders, browse every covered sector, and review first-seen prices against later snapshots. [Method and limits](docs/strength.md) cover delayed prices, missed runs and the Moderna replay.

The [position calculator](http://127.0.0.1:8765/#lvCalc) compares 1×, 1.25×, 1.5× and 2× sizing with editable margin and financing assumptions. It leaves cash positions and manual order entry untouched.

Follow a U.S. stock watchlist, compare bullish and bearish setups across some 300 stocks plus SOXL and SOXS, and review subsequent price moves in a local signal journal. The original practice exercises also work as a static site.

## Run the local dashboard

[v47 exit comparison](http://127.0.0.1:8765/#hybrid) replays identical entries under the original exit and five alternatives. Compare mark-to-market returns including cash days, drawdown, days gaining or losing 2%, and trade outcomes by prior market regime. The study did not establish a consistent daily 2% return. [Method, data gaps and results in Chinese](docs/hybrid.md).

The [exit tracker](http://127.0.0.1:8765/#exits) estimates risk, protective stops and profit targets for six trade types. Enter a price and share count to track a manual scenario across the PC and phone. Closed regular-session bars drive this separate study. The original rules remain active. See [v46 mechanics and paired results in Chinese](docs/exits.md) for evidence of the trade-off between earlier exits and average returns.

The [daily review](http://127.0.0.1:8765/#dailyReview) archives named setups on this computer, including losing, unfilled and backfilled signals. Checkpoints use closed candles. The board shows after-close outcomes separately from the model's exits and flags risk before suggesting new entries. See [scope, limitations and retrospective comparisons in Chinese](docs/daily-review.md). No brokerage orders are sent.

From the repository root, run the following command with Python 3.10 or newer. The dashboard uses only the standard library.

```sh
python tools/server.py --open
```

Open [the local dashboard](http://127.0.0.1:8765/) or use the **看图五步** desktop shortcut on the configured Windows PC. The Windows Startup shortcut runs the same `--open` command at sign-in, starts the service and opens the dashboard in the default browser. Opening it with updated code replaces an older running service. Run `python tools/server.py --stop` to stop it. Remove the shortcut from the Windows Startup folder to disable automatic startup.

Keep the dashboard open to see updates without reloading. **推送已连接** means the browser has a live connection to the local service. The PC and phone share one set of data requests. The service sends updates over [server-sent events](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events/Using_server-sent_events) at `/api/events`. If the connection drops, the page polls while reconnecting and requests current data on return. Keep the PC awake and online. Closing the page leaves the background service running.

- **美股自选** checks the symbol selected in each connected tab about every 5 seconds. SOXL and SOXS share this priority while on the watchlist. Other watchlist quotes refresh about every 15 seconds. Overnight, the faster interval requires a quote from the current session within two minutes. With no connected pages, checks run about every 30 seconds during active sessions. The header shows current-session coverage and the latest valid US quote time. A previous close shown for reference never enters extended-session breadth.
- Select a symbol to inspect daily, 15-, five- or one-minute charts, which zoom with the wheel or two fingers, scroll back when dragged and return on a double click. Days reach back ten years, five-minute bars about three months and one-minute bars about a week, as far as the local archive holds them. EMAs, the 200-day average, VWAP, anchored VWAPs, our order levels, volume, estimated order flow and RSI switch on and off one by one, and every line carries its name on the price scale. Order flow is an estimate from where each bar closes within its range, not from trades. The panel also shows the pullback checks, RSI and an estimated VWAP. **编辑自选** accepts up to 24 symbols, including entries such as `NASDAQ:NVDA`.
- **选栏目**, at the right end of the row of links, switches the parts of the page on and off. A part that is off disappears together with its link. A browser starts with the parts of the current strategy only. One click brings everything back, another returns to the short page. The choice stays in that browser, and a link from elsewhere to a hidden part still opens it.
- **批量筛选** checks the original 261 symbols and the automatic list of the round plan every 15 minutes during the session and again after the close. It names [the twenty most traded stocks after a sharp fall](docs/scan.md), 1,416 purchases in ten years of which 65% won, looks for smaller strong stocks after one and names the close each one is waiting for. The pullback tab keeps the [rules of the daily job](tools/today.py). The table lists exclusions and keeps the previous result if coverage drops below 80%. Select **加入自选** to follow a candidate.
- **看图练习** opens the [practice page](http://127.0.0.1:8765/practice/). Export your records before switching between browser origins.

The dashboard requests public [Yahoo Finance quotes](https://help.yahoo.com/kb/SLN2321.html) without an API key. Quotes can lag or be unavailable. Check the exchange timestamp, missing bars and cache warnings. Refresh intervals describe polling frequency. Session reminders use the computer's time zone, while quotes use New York time. The [NYSE calendar](https://www.nyse.com/trade/hours-calendars) is configured through 2029.

The [extended charts](https://help.yahoo.com/kb/SLN26786.html) separate pre-market, after-hours and overnight prices from regular-session signals. Missing bars and insufficient volume are flagged. Yahoo's minute bars usually omit the overnight session, so the dashboard samples the latest BOATS trade shown on each Yahoo quote page, about every 20 to 60 seconds while a page is open and every five minutes otherwise. Samples carry no volume and never feed the reversal signals or the signal log. Yahoo shows no overnight trade for SOXL and SOXS, so the chip panel estimates them from three times the move of SOXX and labels the result as an estimate. Over 2,529 sessions to December 2026, the opening gap of SMH had a 0.03 correlation with its move from open to close, so read overnight prices as the likely opening level only. The optional [Alpaca BOATS feed](https://docs.alpaca.markets/us/docs/245-trading-for-trading-api) uses the environment variables `APCA_API_KEY_ID` and `APCA_API_SECRET_KEY` for historical minute bars delayed by at least 15 minutes. Restart the service after setting them locally.

The server binds to loopback. Ticker symbols are sent to the data provider. The watchlist, cache, logs and optional phone configuration stay in the Git-ignored `.kantu-local/` folder. The service never places orders.

With [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) configured, sign in with the same account on your phone and use the private address under **手机同步**. The phone shares the watchlist and screen with the PC, while practice records and AI settings stay in each browser. The separate loopback listener on port 8766 checks the Tailscale identity and rejects remote shutdown. See the [phone setup instructions](README.zh-CN.md#手机同步).

Run `python -m unittest discover -s tools -v` for offline checks.

### News and strategy

Expand **新闻与策略** to compare chip and macro headlines with market moves and confirmed daily signals. When the scanner supplies a rebound model, the panel also shows its closing conditions. The comparison against QQQ requires quotes at most two minutes old and no more than a minute apart. Only direct quotes are shown for SOXL and SOXS. News does not change orders, strategy rules or trade alerts.

About every three minutes the server checks three fixed Google News RSS searches and CNBC without submitting holdings or the watchlist. It groups selected publishers' English headlines by keyword, showing the newest matching story per topic from the last 48 hours. Regular headlines use US Eastern time. Pinned alerts use Adelaide time for both publication and first local observation. Coverage can lag, change or miss events. Coincident price moves do not establish causality.

The local archive at `.kantu-local/market-news.sqlite3` keeps 90 days of headlines, links and available quote and signal snapshots. Use `seen` as the earliest time the information was available on this PC. Missing prices stay missing. The panel tracks changes within the same session only. Existing backtests exclude news.

### Scanning both directions

Open [批量筛选](http://127.0.0.1:8765/#screen). **强势急跌** lists stocks up 30% in half a year, over their 50- and 200-day averages and moving at least 3% on a usual day, with a two-day RSI under 10, **快到价** those that would get there and at which close. Over ten years 66% of 1,253 such purchases won while QQQ was over its 200-day average, +1.06% on average. Below it there were only 80, so the page says whether to act. **弱势反抽** is the mirror for shorts and only watched. The original pullback and next-session count sit under **回踩**. [All results](docs/scan.md). ETF signals follow each fund's own price. SOXL and SOXS stay outside the original breadth count and sector benchmark.

Select one of eight overlapping [theme baskets](tools/setups.py) to inspect its stocks. Each theme ranks by equal-weight daily return less the equal-weight return of all valid stocks. Five-day relative returns are also in percentage points. The turnover ratio compares estimated dollar volume against the prior 20 sessions. Partial days and short sessions affect this proxy. It cannot identify net fund flows.

**分钟反转** shows completed one- and five-minute candles from the selected session. A reversal must close past the previous opposite candle's extreme, trade at least 1.5 times the preceding five candles' mean volume and close on the corresponding side of the anchored VWAP. Each line starts at the latest low or high of the last 30 complete minutes. Missing minutes or volume suspend confirmation. Select a period to see the anchors.

### US semiconductor signals and overseas context

The [SOXL and SOXS cards](http://127.0.0.1:8765/#semis) follow fresh watchlist quotes independently. **扫描回看** marks a snapshot from the last batch scan. The screen table and sector rankings update after a completed scan. The progress indicator updates as each group finishes.

Either an SOXL bearish pattern or an SOXS bullish pattern can indicate sector weakness. The opposite patterns indicate strength. Conflicting signs have no preferred observation symbol. These [opposite daily exposures](https://www.direxion.com/product/daily-semiconductor-bull-bear-3x-etfs) count as one sector observation. Each ETF retains its own signal and price levels. Korean data never triggers US alerts or orders.

Expand [海外参考](http://127.0.0.1:8765/#korea) below the US results to compare SK hynix and Samsung Electronics with KOSPI. During Korean trading, expanding the panel on a connected page enables the slower of the two Naver Finance [stock](https://polling.finance.naver.com/api/realtime/domestic/stock/005930) and [index](https://polling.finance.naver.com/api/realtime/domestic/index/KOSPI) polling intervals, with a seven-second minimum. Background checks normally run every 30 seconds during the Korean business day. Missing, failed, stale or unsynchronized quotes suspend intraday comparisons.

Run `python tools/korea_study.py --fetch` to cache Yahoo Finance daily data and compare US opening gaps and open-to-close changes after both Korean stocks gap down and underperform KOSPI at the open. Repeat without `--fetch` for offline use. It matches current and prior session dates across markets. A US opening gap includes time before the Korean open. See [the sample and limitations](README.zh-CN.md#韩股与半导体方向).

### Watchlist candles and signal history

[自选行情](http://127.0.0.1:8765/#journal) displays the latest completed 1-minute, 5-minute or daily bar for each watchlist symbol. Select a ticker for its history, with filters for Eastern trading day and session. Missing volume is marked. Minutes with no data break the moving averages and RSI. Overnight price samples are listed separately from candles and excluded from indicator calculations.

The local service keeps collecting while browsers are closed. It stores bars in `.kantu-local/watch-bars.sqlite3` by symbol, frame, session and close time. Adding a ticker schedules a backfill. Removing one preserves its history. The service also refreshes history after the close. It requests roughly five days of minute bars, 60 days of 5-minute bars and one year of daily bars, subject to availability. A complete run of five closed 1-minute bars takes priority over the historical 5-minute feed. Reconstructed signals go to replay. Both signal tabs default to the current watchlist and can show the entire universe.

[信号追踪](http://127.0.0.1:8765/#journal) reads the local `.kantu-local/signals.sqlite3` database. **上线后记录** captures confirmed daily patterns and fresh watchlist reversals while the service is running. **历史回放** holds historical observations, including delayed BOATS data when configured. Use the filters for symbol, direction, timeframe, session and stop or loss outcomes. These records do not send notifications or orders.

Daily observations start at the signal close and cover the next five trading days. Minute observations cover the next 30 minutes or the rest of that session, whichever is shorter. The journal records direction-adjusted price moves, maximum favorable and adverse excursions and the first observed stop touch. It continues measuring after a stop. Incomplete windows remain visible and are excluded from summary rates. Observations can overlap. No fills, spreads, borrowing costs or dividends are modeled.

After caching the daily snapshot below, run `python tools/replay_signals.py` for 2026 daily signals and recent Yahoo Finance minute data for the watchlist. Missing ETF files use Yahoo daily history. Use `--minutes-only --symbols SOXL SOXS` for just those minute series. With local Alpaca credentials, `--minutes-only --sip-date 2026-12-24 --symbols NVDA` requests one [completed SIP session](https://docs.alpaca.markets/us/reference/stockbars) at least 15 minutes old. Use `--db PATH` for independent source comparisons. Repeated runs preserve existing signal identities.

### Using market signals with manual IBKR orders

**实盘参考** shows a directional reading during the regular session for every watchlist symbol, including SOXL and SOXS. A positive reading requires positive five- and thirty-minute changes and a price above the estimated VWAP. The opposite conditions give a negative reading. The display pauses for missing data, a stale quote or minute bar (over two minutes), a gap in the last 31 bars, or a disconnected feed. This is a descriptive indicator. Check executable prices, spreads and positions in IBKR. There is no broker login, simulated order book or order submission.

**仓位压力测试** estimates the loss and subsequent recovery needed for an adverse move in a portfolio, one stock, or the benchmark of SOXL / SOXS. The 100% weight is a stress scenario. For the ETFs, enter an adverse **one-day index move**. The estimate uses [Direxion's daily targets](https://www.direxion.com/product/daily-semiconductor-bull-bear-3x-etfs), excludes taxes and fees and assumes unchanged FX and other holdings.

**次日观察** is an additional filter on the automatic list described below. It counts confirmed rebounds over the last three completed trading sessions, including separate dates for the same ticker. At least three occurrences qualify the final day's rebounds for observation. Only the following regular session can touch the signal high. The watchlist tracks qualifying names between scans. Extended quotes never trigger it. Expand the rules to review the latest completed session. Touching both levels does not reveal their order in daily data.

### Classic short-term rule

Below the sharp-fall panel the page follows the RSI 25 of Connors and Alvarez (2009) on SPY, DIA, IWM, XLK, XLF, XLE and XBI. After a close above the 200-day average with a 4-day RSI under 25 the leveraged fund is bought at the next open, and sold once the RSI closes over 55 or the price is 3% under the average. Since 2010 there were 666 signals, 74% of them profitable, with a mean of +1.8% and a worst loss of −39%. It only uses money the sharp-fall rule leaves free, 25% a trade and two trades at most. See the [results and risks](docs/classic.md) (Chinese).

### Three funds, one list

The top of the page turns the sharp-fall rule, the breakout and the morning trend into one line each for SOXL, TQQQ and LABU: whether to act tonight, at what price and with how much money, with a timetable in Adelaide time. The same card sets the size of a sharp-fall trade and whether idle money waits in QQQ or in Treasury bills, and says how that choice has done since 2010. [docs/improve.md](docs/improve.md) compares the choices and lists what was tried without success. [docs/strong.md](docs/strong.md) shows why it is these three and not the strongest stocks. Both are in Chinese.

### SOXL, all or nothing

[SOXL 翻倍单](http://127.0.0.1:8765/#double) is for the wish to double quickly. It only applies after a crash of the chip stocks while they still move a lot. Half of the account buys SOXL, the rest follows once the account is up 10%, and everything is sold after a double or a loss of 15%. At such times about 18% of the tries doubled within half a year and most others lost about 15%. Going all in at once gave about 30%, at the price of losing 30% in most other cases. The best time is the breadth thrust described by Martin Zweig, when nearly all stocks fall and then nearly all rise within ten sessions: going all in then doubled in about 40% of the cases and made money in 60%. It came 14 times from 1971 to 2025. After every close the service reads the [advance and decline counts of McClellan](https://www.mcoscillator.com/) and says when it has come or is close enough to wait for. The panel says whether now is such a time, works out the prices of the two resting orders from what the owner types in, and pauses the other rules. The typed amounts stay in `.kantu-local`. See the [odds, costs and limits](docs/double.md) (Chinese).

### Breakout

[突破单](http://127.0.0.1:8765/#breakout) covers SOXL and LABU after a lower close, and TQQQ with half the size while QQQ is not over its 200-day average. In such a market a jump of QQQ also buys [SQQQ, the short side](docs/bounce.md). Warnings about stretched or fallen funds stand next to the order instead of hiding it. A buy stop at the opening price plus half of the last range works all session, and what was bought is sold at the next opening. The owner places the orders in IBKR. Idle money is not sold for it, the night is borrowed on margin. Results are in [docs/breakout.md](docs/breakout.md), [other methods](docs/masters.md) are compared in Chinese too. 研究记录 at the end of the page tracks three other conditions during the first two hours and compares account returns and drawdowns by allocation. See the [study and limitations](docs/watching-study.md).

Under it, a trial rule applies the same order to the most traded US stocks: up 40% or more within 21 sessions, near their half-year high, and lower on the last close. It picks one stock a night with an eighth of the account and keeps its own record. See the [rule, results and limits](docs/hot.md) (Chinese).

The dashboard marks backfilled trial signals as review only. The [LABU and ANT review](docs/entry-review.md) compares breakout entries with limit orders after daily, 15-minute and 5-minute confirmation. It also tests long and short trades after broad rallies in cybersecurity stocks. [Download the results](docs/entry-review.csv).

[v42 multi-timeframe research](http://127.0.0.1:8765/#parallel) tracks the original v41 breakouts alongside simulated pullback limits. It also records separate long and short setups, with completed candles, sector comparisons, failure reasons and fill rates. The [method and replay results](docs/v42.md) explain why the new filters remain observational. The watchlist chart now includes 15-minute candles.

The [v43 MU and MUU closing review](http://127.0.0.1:8765/#muReview) compares the last two completed sessions. Select a rejected MU setup to compare a delayed short with a resting limit, or enter a MUU reference price to check the first touch and subsequent rebound. See the [519-session study](docs/mu-review.md).

### Opening gaps, overnight context and longer horizons

[开盘与长线](http://127.0.0.1:8765/#opening), folded under 研究记录 at the end of the page, compares recent US opens, gaps, first half-hours and regular-session returns. The fixed 20:00–01:00 ET NQ window is a futures proxy. Direct overnight ETF samples stay separate. The dashboard adds the actual open when available and a separate SOXL estimate after 10:00. Missing inputs and synthetic overnight prices never substitute for observed prices.

The [walk-forward study](docs/open-fit.md) compares daily, next-open, 63-session and 252-session estimates and replays the sharp-fall portfolio with and without sizing changes. The [entry-delay study](docs/execution.md) compares fixed waits and retests. Both are research panels. Existing trading signals, allocations, quiet hours and manual IBKR execution remain in place.

### Morning trend

The [late-session volume study](docs/closing-volume.md) compares green and red candles, relative volume, repeated flips and next-open exits using actual ETF prices. See the [aggregate win rates and returns](docs/closing-volume.csv).

The [expanded study](docs/closing-all.md) uses the same execution times across historical minutes and recent five-minute bars. It also checks the watchlist, movers, overnight context and VWAP. Both intraday ETF pairs lost money on average. The live rules remain unchanged. [Download grouped results](docs/closing-all.csv).

The [VWAP and account-stop review](docs/vwap-revisit.md) compares intraday signals using actual TQQQ and SQQQ minute bars, delayed manual execution and alternative fees. A separate cash-only study starts flat, reserves funds before breakout orders trigger, and measures next-open proceeds after an account threshold is crossed. Both studies run offline.

The [storage review](http://127.0.0.1:8765/storage.html) replays the two tops and two lows of the memory fund DRAM, Micron, SanDisk, Western Digital and Seagate between May and December 2026. It shows what could be seen on each evening, the news of the day, what selling under the 21-day line saved, and the prices and dates to watch in January. [Method, history since 1990 and limits](docs/storage-cycle.md) (Chinese).

The [order flow panel](http://127.0.0.1:8765/#orderFlow) estimates rising and falling volume from completed minutes. It is only for watching and changes no signal. [What order flow is and how it tested](docs/order-flow.md) (Chinese).

[早盘顺势](http://127.0.0.1:8765/#intraday) checks completed QQQ minutes every half hour from 10:00 through noon in New York, skipping entries from 03:00 until 07:00 in Adelaide. The panel shows at most one TQQQ or SQQQ setup per day and warns when the manual exit falls during quiet hours. No orders are sent. A Nasdaq futures proxy from January 2015 to July 2025 yielded 1,174 trades, 47.8% profitable, a mean of +1.82% per quarter and a −7.65% drawdown. This assumes an exit at the close. The original five-check rule lost 1.7% in an October–December 2026 replay using five-minute candles. See the [schedule comparison and limitations](docs/trend.md) (Chinese).

### Older intraday watch on quiet days

A [folded part of the same panel](http://127.0.0.1:8765/#intraday) looks for a VWAP pullback or an opening-range breakout on the US watchlist. It needs a complete scan with no next-session candidates, both dip rules waiting, and no conflicting round or recorded position. Keep QQQ in the watchlist. The server records at most one setup per session even with the browser closed. The PC and phone share up to 90 records in `.kantu-local/daytrade.json`. The feature sends no orders or trade alerts.

The direction table shows a completed five-minute range, a later one-minute close, both timestamps, VWAP, and the condition still missing. The upside screen needs a QQQ reading for the same minute and reverses the index test for inverse ETFs. After hours the table labels the regular close as a review. Over ten years buying a 3x Nasdaq fund on the first agreement each day gave 2,396 trades, 44% profitable, with a mean of −0.04% after costs. Direction alone is observational.

In a [60-session study](docs/daytrade.md), the combined rule produced 14 modeled entries on 26 estimated quiet days. Six were profitable and mean return after costs was −0.01%. This is an observation tool. There is no demonstrated trading advantage.

### Buying sharp falls

**急跌反弹** tracks two independent signals. If QQQ or SMH closes at or below its 5-day average with 2-day RSI below 5, the model buys TQQQ or SOXL respectively at the next regular open. It exits at the open after a close above the 5-day average or after 10 sessions. Other money is in QQQ above its 200-day average and in cash below it. The panel says what the rule holds and whether the next open changes that, without knowing the account. Choose 50%, 33% or 25% of the money for each fund, and enter a total to see amounts. The browser saves only the percentage. The budget stays on the page.

| Each fund | Quarters up | Average quarter | Worst full quarter | 2026Q4 to Dec 24 | Deepest fall |
|---|---:|---:|---:|---:|---:|
| 50% | 51 of 66 | +7.3% | −20% | −26% | −36% |
| 33% | 51 of 66 | +6.0% | −17% | −22% | −27% |
| 25% | 51 of 66 | +5.4% | −16% | −20% | −25% |
| Holding QQQ | 49 of 66 | +4.9% | −23% | −8% | −35% |

From April 2010 through Dec 24, 2026, 70% of 210 historical trades made money after 0.05% per side. The model never doubled in any of 4,148 overlapping 63-session windows. Buying on ordinary days as well, with the same exit, averages +10.0% a quarter, but its worst quarter lost 55% and it fell 77% from a high. The [research note in Chinese](docs/bounce.md) covers results, limits, what changed since the first draft, and the stops, short trades and overnight trades that were turned down.

While nothing is held, the panel says at which SOXL and TQQQ price the next purchase would come, and how a 1% fall in this session moves that level. With QQQ under its 200-day average the rule bought 56 times since 2010, 77% won, with a mean of +6.0%. The [price level note in Chinese](docs/rebound.md) compares resting limits at several depths, buying at the first touch, single chip stocks and same-day reversals. None of those beat waiting for the close.

### Position size and leverage

The [sizing panel](http://127.0.0.1:8765/#gearing) compares four ways to size the dip rule and the breakouts in a cash account since 2010. It never borrows, and money from a sale waits for the next session. Picking one shows shares and typical losses, and the first card uses the same amounts. Risk labels stay, and a pick never changes a signal. A folded table covers margin accounts up to twice the usual size. A 3x fund needs 75% equity, so an account can hold about 1.33 times its worth in them, and using idle cash first gained nearly as much as borrowing to 2x with a much smaller fall. The [note in Chinese](docs/leverage.md) also covers five entry ideas that did not hold up: first pullbacks of leaders, gap continuation, shorting failed rallies, 15-minute trends with limit orders, and switching by market direction.

### The current round

**本轮计划**, above the watchlist, turns fixed rules into orders a person can place. Choose **开始第一轮**, pick one of two ways, and enter the net liquidation value shown by the broker. Equity, share counts and prices stay in `.kantu-local/plan.json`, shared by the PC and the phone. Only ticker symbols go to the data provider. The service still has no broker connection and places no orders.

A round lasts 63 sessions, about a quarter, with up to twice the equity invested and a double as the goal. Both ways pick from an automatic list: technology stocks that trade at least $50 million a day, chosen again every quarter by [tools/universe.py](tools/universe.py). The panel also names the 2x fund for each stock.

| Way | What it does | Rounds that doubled | Lost 20% or more | Median |
|---|---|---:|---:|---:|
| 回踩 | Buys up to two strong stocks as they turn up after a dip, sells at their stops | 4% | 4% | 0% |
| 冲刺 | Buys the four largest half-year gains with the owner's money, borrows to twice the size after a 10% gain, sells all at −15% | 10% | 19% | −14% |

- **冲刺** buys at the open during the first five sessions of a round. After the first close at +10% the panel lists the shares to add. After a close at a double, at −15%, or after 63 sessions, everything is sold at the next open.
- New **冲刺** rounds can optionally raise the exit line after a recorded addition. A close back at or below starting equity then calls for an exit at the next open. In 2,336 overlapping historical windows, losses of 20% or more fell from 18.8% to 8.0%, while net doubles fell from 8.3% to 5.8%.
- **回踩** lists the trigger, limit, stop and share count after the close. It asks for no purchase when fewer than three rebounds appeared over three sessions. It sells at the stop, after a close below EMA10, or after a double, and pauses new purchases at −10%.
- Every listed order has to be answered before new ones appear: bought, not bought, or already sold again. That also holds after days without opening the page. Nothing new appears during a session.
- The plan gives up after four traded rounds without a double, or once 30% (回踩) or 25% (冲刺) of the first round's money is gone.
- Recorded positions join the watchlist, a fund together with its stock. Correct the equity from the broker after deposits, distributions or fees. Advice pauses when prices look rescaled by a split.

Neither way earns steadily. A year of 回踩 made money from 37% of the starting days and lost it from 49%. Doubles cluster in a few market episodes and mostly come from volatility, not from stock picking. The [research note in Chinese](docs/round-plan.md) covers results, costs, limits and how to reproduce them.

For day trades, **实盘参考** suggests a trailing stop of one third of the average daily range. It trades more small losses for fewer large ones and does not raise the average. Single-stock leveraged funds show whether the underlying stock has a buy signal, and the daily panel shows the 200-day average. Run `python tools/holding_study.py --fetch` for the evidence.

### Replaying the daily signals

Run `python tools/backtest.py --fetch` once to cache the [pinned public snapshot](https://github.com/jiaren19/market-data/tree/23e004a0bcba936f5ca2c73b89a6a44110330f78) in `.kantu-local/`. Run `python tools/backtest.py` offline thereafter. Use `--data DIR` for the same CSVs in another folder or `--fee-bps 25` for a 0.25% one-way cost. The script emits JSON with fractional returns, drawdowns, closed trades and overlapping two-month results. It runs separately from the dashboard.

The study spans November 30, 2016 through November 30, 2026. It compares the baseline, the three-session count, the next-day high trigger, both conditions together and buy-and-hold QQQ. It uses the current list and prior-close rankings, five slots, at most 20% per new position, no leverage, no cash yield and 0.10% per side by default. Baseline entry is the next open. A trigger entry uses the higher of that open and the signal high. The signal low is the stop, with gaps filled at the lower open. An ambiguous same-day bar assumes entry before the stop. A close below EMA10 exits at the following open. Dividends use adjusted prices. The last open positions are marked to market.

This retrospective study has selection and survivorship bias. Its results do not validate the intraday indicator, leveraged ETFs or concentrated positions. See the [Chinese notes and sample results](README.zh-CN.md#日线策略回测).

After caching the snapshot, run `python tools/luk_study.py` to compare pullback timing, candidate ranking, a QQQ trend filter and a 0.3% planned risk budget. The [research note in Chinese](docs/martin-luk.md) separates [Martin Luk's competition data](docs/martin-luk-usic.csv) from our daily simulations and five-day observations of weak stocks. These experiments run offline and leave live signals unchanged.

### Optional Claude phone notifications

The [evening, order and hourly alerts](docs/phone.md) come from the dashboard service and keep the same quiet hours. The manual watch suppresses pushes from 03:00 inclusive to 07:00 exclusive in Australia/Adelaide, including tests, startup and outage messages. A running watch continues to record events without replaying them at 07:00. This affects only this project. Use `python tools/claude_alerts.py --can-push` to check the clock without sending anything.

Open this repository in a **local Code session** in Claude Desktop. On Windows, install Git Bash and Python. Use the same Claude account and organization on the phone, allow notifications and enable [Remote Control and proactive pushes](https://code.claude.com/docs/en/remote-control#mobile-push-notifications). Enter `/rc`, then `/kantu-alerts test`. Confirm arrival on the phone before starting with `/kantu-alerts`. Use `/kantu-alerts stop` to end the watch. Keep the local dashboard, computer, network and Claude session running. Claude Mem is separate.

The [project command](.claude/skills/kantu-alerts/SKILL.md) requests Claude notifications for new next-day high/low events in the watchlist during regular trading. Momentum alerts are off by default; set `MOMENTUM_ALERTS = True` in `tools/claude_alerts.py` to send them. Outside regular hours it checks for moves of at least 2% from the regular close, or 6% for SOXL and SOXS, skipping quotes older than two minutes. It samples the local dashboard every 30 seconds and suppresses initial readings and repeats by symbol, phase and event type. Symbol, condition, price and Eastern time may be sent to Claude and displayed on the lock screen. Local state stays in `.kantu-local/`. Use `python tools/claude_alerts.py --check` to check the data source without pushing.

Claude usage may apply. Each [Monitor](https://code.claude.com/docs/en/tools-reference#monitor-tool) has a 30-minute limit. Renewal is requested within the same session for at most 14 hours per watch. The command pre-approves renewals until you send another message in that session; after that a renewal may wait for approval, and entering `/kantu-alerts` again restores it without starting a second watch. Interruptions, permission requests, usage limits or notification settings can prevent delivery. Verify prices and manage orders in IBKR independently.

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

**练盯盘** plays the first two hours of a real SOXL session. You decide whether and in which minute to buy, everything is sold at the next opening, and the answer shows how that kind of moment paid in the past. See [docs/watching.md](docs/watching.md) (in Chinese). **短线形态** shows the two short-term setups that held up in the replays, each with a real winning and a losing trade. **练一个季度** then deals 63 consecutive SOXL sessions with the year hidden. You decide after every close, see at once what the rule would have done, and compare your quarter with the rule at the end. **纳指夜盘** lists how the usual ways of trading Nasdaq futures up and down tested, then lets you trade a recent night of real five-minute bars, long or short, with costs.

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
