# Crypto Signal Bot

Telegram bot that produces AI-assisted crypto futures/spot trade signals, back-tests them on historical candles, simulates demo accounts and can route orders to exchanges via ccxt.

## Features
- Multi-symbol signal generation (BTC, ETH, SOL, XRP, ...) driven by an LLM gateway
- Back-test engine with TP/SL ladders, break-even logic and daily/monthly reports
- Demo-account simulator with per-user state
- Exchange adapter (`exchange_trader.py`) built on ccxt with dynamic leverage and SL/BE options
- Built-in unit tests for the trade-evaluation logic

## Tech stack
Python, python-telegram-bot, ccxt, asyncio

## Setup
```bash
pip install -r requirements.txt   # if present
cp .env.example .env              # then fill in your own values
```

> All credentials, user data and session files are intentionally excluded. Configure everything through environment variables.
