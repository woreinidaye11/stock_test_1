# 看图五步

拿 204 张真实的美股图练看图：在图上圈关键点、画线，选做不做，写为什么。交上去马上知道哪里对、哪里错。也能贴自己的看盘截图。

## 打开

1. 仓库的 **Settings → Pages**，Branch 选 `main`，点 **Save**。
2. 等一两分钟，打开 `https://你的用户名.github.io/仓库名/`。

免费账号要公开的仓库才能开网页。不开网页也行：下载下来，双击 `index.html`。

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
| `index.html` | 页面、画笔、对错的算法 |
| `outside.js` | 记录、GPT 和 Claude 的点评、设置 |
| `pools.js` | 204 张练习图 |
| `today.json` | 最近一天的回踩图，自动更新 |
| `tools/today.py` | 每天找回踩的程序 |
| `sw.js`、`app.webmanifest`、`icon-*.png` | 让它能装成 app、没网也能用 |

## 数据

日线来自 [jiaren19/market-data](https://github.com/jiaren19/market-data)，分钟线来自 [GetData 的公开样本](https://github.com/getdata-finance)。

只用来练习。历史成绩不保证以后，这里也不是投资建议。
