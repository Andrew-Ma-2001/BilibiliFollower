# BilibiliFollower

一个用于跟踪 B 站 UP 主动态与视频内容处理的工具。

## 当前进度

当前只实现了**第一步：UP 主动态跟随**。

功能包括：

- 按指定时间间隔轮询 UP 主动态
- 使用本地状态文件去重，避免重复处理
- 检测到新动态后将原始信息与解析结果落盘到本地
- 支持通过命令行传入 UID、轮询间隔、输出目录

## 安装

```bash
python -m venv .venv
.venv\\Scripts\\activate
pip install -r requirements.txt
```

## 使用方式

```bash
python -m bilibili_follower.watch_dynamics --uid 2 --interval 60
```

可选参数：

- `--uid`：UP 主 UID，必填
- `--interval`：轮询间隔，单位秒，默认 60
- `--data-dir`：数据目录，默认 `./data`
- `--once`：只执行一次抓取，不进入轮询
- `--cookie`：传入 B 站 cookie，某些接口场景下更稳定

示例：

```bash
python -m bilibili_follower.watch_dynamics --uid 546195 --interval 65 --data-dir ./data
```

## 输出说明

程序会在 `data/` 下生成：

- `state.json`：记录最近已处理的动态 ID
- `dynamics.jsonl`：每条新动态一行 JSON

## 说明

当前版本优先做 MVP：

- 先保证轮询、去重、落盘稳定
- 暂未接入消息通知
- 暂未实现“今日视频下载”和“语音转文字”

后续可以继续加：

1. 今日视频列表筛选
2. 视频下载
3. 音频提取
4. Whisper / faster-whisper 转写
5. 飞书 / Telegram 通知
