# 看图五步 · Five Steps to Reading Stock Charts

[中文说明](README.zh-CN.md)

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

## Hosting and recent charts

Opening `index.html` directly uses the bundled snapshot. To load [today.json](today.json) separately and try offline caching, run this from the repository root with Python 3, then open [localhost:8000](http://localhost:8000/).

```sh
python -m http.server 8000 --bind 127.0.0.1
```

For GitHub Pages, use the root of `main` as the publishing source. You can install the hosted app from a supported browser or use **Add to Home Screen** in Safari on iPhone. The service worker caches the practice files for offline use. Fresh data and AI reviews require a connection.

The [每天换新图 workflow](.github/workflows/today.yml) schedules two runs of [tools/today.py](tools/today.py) each weekday after the U.S. close. It looks for pullbacks near the 21-day moving average and commits `today.json` only when the snapshot changes. To request a refresh on GitHub, choose **Actions → 每天换新图 → Run workflow**. The page shows the snapshot date and lists the next session in Adelaide time.

Daily data comes from [jiaren19/market-data](https://github.com/jiaren19/market-data) and intraday examples from [GetData samples](https://github.com/getdata-finance). Built with Claude for educational use. Historical outcomes do not predict future returns.
