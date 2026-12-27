# 看图五步

用本机看板跟踪自选美股，从 261 只股票中筛选日线回踩。也可以进入「看图练习」，在 204 张历史图上圈关键点、画线、写理由，提交后对照规则和实际走势。

## 打开本机看板

已部署的 Windows 电脑登录时会在后台启动服务。双击桌面的 **看图五步**，或访问 [本机看板](http://127.0.0.1:8765/)。点顶部「看图练习」可以回到原来的练习页。

在其他电脑上，从仓库根目录用 Python 3.10 或更高版本运行下面的命令。看板只用标准库。

```sh
python tools/server.py --open
```

服务只监听 `127.0.0.1:8765`。运行 `python tools/server.py --stop` 可停止服务。要取消登录启动，在 Windows 的「启动」文件夹中移除「看图五步」快捷方式。移动仓库后需更新快捷方式的目标和工作目录。

### 自选股

- 默认关注 NVDA、TSLA、AAPL、MSFT、AMD、SPY、MU、ORCL、HOOD、QQQ、SOXL 和 SOXS。后两只分别以半导体指数**单日**表现的 +3 倍和 −3 倍为目标，详情见 [Direxion 基金说明](https://www.direxion.com/product/daily-semiconductor-bull-bear-3x-etfs)。
- 用「编辑自选」增删或调整顺序，最多 20 只。可以粘贴 `NASDAQ:NVDA, NYSE:ORCL`。选中股票后切换日线、5 分钟或 1 分钟，把鼠标移到图上查看对应价格和成交量。
- 各交易时段每 30 秒请求一次行情。日线检查涨幅、均线排列、回踩位置、回升及量价条件。盘中最后一根日线还在变化。分钟走势展示 5 分钟和 30 分钟涨跌、14 期 RSI 及用分钟线估算的 VWAP。
- 报价和分时横轴用美东时间，开收盘提醒和获取时间用电脑本地时间。休市时保留最近交易日数据。报价超过两分钟未更新、缺少分钟线或断网都会提示。

### 批量筛选

点「批量筛选」查看原名单中已回升和待回升的股票。选「全部」可搜索其他有效代码，点「加入自选」查看分钟图。扫描分批读取，交易时段每 15 分钟启动一轮，切换时段后重新核对。手动扫描间隔至少 3 分钟。

至少需要 131 根日线。未参与的代码和原因列在表格下方。有效覆盖率低于 80% 时保留上次结果。看板与原版收盘筛选共用 [回踩规则](tools/today.py)，两边的数据源和采集时间不同，结果可能不同。

### 盘前、盘后与隔夜

在价格下方切换交易时段。主标题保留常规盘报价，盘外图表单独显示该时段高低点、相对最近一次常规收盘的涨跌、与 EMA21 的距离，以及分钟走势。批量筛选表也把盘外报价与常规盘结果分列。量不足时不计算 VWAP。没有该时段数据时显示「无数据」。

美东时间按[美股交易时段](https://docs.alpaca.markets/us/docs/245-trading-for-trading-api)划分。盘前为 04:00 到 09:30，正常交易日收盘后至 20:00 为盘后，前一晚 20:00 到当日 04:00 为隔夜。半日市提前收盘。隔夜行情归到第二天的交易日，周末与假日按交易日历处理。

[Yahoo Finance](https://help.yahoo.com/kb/SLN26786.html) 通常提供盘前、盘后，隔夜成交可能缺失。如需补充隔夜数据，可在运行服务的 Windows 账户中将 Alpaca 行情凭据设为用户环境变量 `APCA_API_KEY_ID` 和 `APCA_API_SECRET_KEY`，在加载新环境的会话中重启服务。仅在本机配置，切勿提交凭据。程序只读 [BOATS 历史分钟线](https://docs.alpaca.markets/us/reference/stockbars)，按免费权限预留至少 15 分钟延迟，不会将指示价当作成交价。

### 手机同步

电脑服务运行期间，手机登录与电脑相同的 Tailscale 账号并开启连接，在 Safari 打开看板顶部「手机同步」给出的私网地址。手机和电脑共用自选列表、行情和批量结果。练习记录、AI 设置与当前图表选择仍按浏览器分别保存。关闭标签页或锁屏不会停止已启动的服务。电脑睡眠、关机或断网时，手机无法连接。

本机在 `127.0.0.1:8765` 提供电脑入口。可选的手机入口使用独立的 `127.0.0.1:8766`，经 [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) 转发。只接受与本机配置相符的登录身份，远程请求不能停止服务。私网中使用 HTTP，由 Tailscale 加密设备间传输。取消分享可运行 `tailscale serve --http=8765 off`。

在新电脑配置时，在 `.kantu-local/phone.json` 中保存三个字符串字段。用 `name` 保存电脑的完整 Tailscale DNS 名称（去掉末尾的点），`ip` 保存其 Tailscale IPv4 地址，`login` 保存本人 Tailscale 登录名。重启看板后执行 `tailscale serve --bg --http=8765 http://127.0.0.1:8766`。不要使用公网 Funnel。

### 数据和本机记录

看板默认使用 [Yahoo Finance 公开行情](https://help.yahoo.com/kb/SLN2321.html)，无需密钥，可能延迟、限流或缺少数据。刷新间隔不能保证报价时效。[交易日历](https://www.nyse.com/trade/hours-calendars) 已配置到 2029 年。TradingView 链接用于另开图表。看板无需登录 IBKR，也不会下单。

请求行情时会把股票代码发送给行情源。自选列表、行情缓存、扫描结果和运行日志存在本机 `.kantu-local/`，Git 忽略此目录。练习记录按浏览器和网址分别保存，从其他网址迁移时请先导出。

## 单独打开练习页

1. 仓库的 **Settings → Pages**，Branch 选 `main`，点 **Save**。
2. 等一两分钟，打开 `https://你的用户名.github.io/仓库名/`。

也可以下载仓库后双击 `index.html`。静态页面保留练习和收盘快照。需要自动刷新的自选和批量筛选时，请使用上面的本机服务。

## 装成 app

- iPhone：用 Safari 打开网址，点分享，点“添加到主屏幕”。
- 安卓、电脑：用 Chrome 打开网址，在菜单里点安装。

装好以后没有网也能做题。

## 接上 GPT

画得对不对、选得对不对，页面自己会算。写的理由和贴的截图，要 GPT 来看，有两种办法：

- **不用 key**：点“让 GPT 看一下”，复制问题，贴到 ChatGPT，再把回答贴回来。
- **有 key**：在页面的“接上 GPT”那一段贴上 OpenAI 的 key，点评会自己出来。Claude 的 key 也能用。钱由 OpenAI 或 Anthropic 按次另算。

**不要把 key 写进这里的任何文件。** 它只该贴在页面里，存在你自己的浏览器里。

## 记录在哪

做过的题、画的线、写的理由，都存在你自己的浏览器里，不会传到 GitHub。换手机或电脑：在旧的上面“导出记录”，到新的上面“导入记录”。

## 每天换新图

“最近的回踩”那一段，美股每个交易日收盘后自动更新，由 `.github/workflows/today.yml` 跑，不用管。想马上换一次：**Actions → 每天换新图 → Run workflow**。

## 文件

| 文件 | 做什么 |
|---|---|
| `live.html`、`live.css`、`live.js`、`screen.js` | 本机自选、图表与批量筛选 |
| `tools/server.py`、`tools/market.py`、`tools/screener.py` | 本机服务、行情分析、批量任务 |
| `index.html` | 页面、画笔、对错的算法 |
| `outside.js` | 记录、GPT 和 Claude 的点评、设置 |
| `pools.js` | 204 张练习图 |
| `today.json` | 最近一天的回踩图，自动更新 |
| `tools/today.py` | 每天找回踩的程序 |
| `sw.js`、`app.webmanifest`、`icon-*.png` | 让它能装成 app、没网也能用 |

## 数据

日线来自 [jiaren19/market-data](https://github.com/jiaren19/market-data)，分钟线来自 [GetData 的公开样本](https://github.com/getdata-finance)。

只用来练习。历史成绩不保证以后，这里也不是投资建议。
