import os
import re
import json
import time
import math
import logging
import threading
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, List, Any, Callable, Tuple
import ccxt

logger = logging.getLogger("exchange_trader")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ACTIVE_TRADES_FILE = os.path.join(BASE_DIR, "active_trades.json")
USER_LIVE_ACCOUNTS_FILE = os.path.join(BASE_DIR, "user_live_accounts.json")

_trades_lock = threading.Lock()
_accounts_lock = threading.Lock()

# تابع ارسال پیام به تلگرام (توسط M.py تنظیم می‌شود)
_telegram_sender: Optional[Callable[[str, str, Optional[Dict]], Any]] = None


def set_telegram_sender(sender_fn: Callable[[str, str, Optional[Dict]], Any]) -> None:
    """تنظیم تابع ارسال پیام تلگرام برای ماژول لایو"""
    global _telegram_sender
    _telegram_sender = sender_fn


def send_live_message(text: str, chat_id: str, reply_markup: Optional[Dict] = None) -> None:
    """ارسال امن پیام به کاربر تلگرام"""
    if _telegram_sender:
        try:
            _telegram_sender(text, str(chat_id), reply_markup)
        except Exception as e:
            logger.error(f"خطا در ارسال پیام تلگرام به {chat_id}: {e}")
    else:
        logger.info(f"[Live Telegram -> {chat_id}]: {text}")


# =====================================================================
# مدیریت دیتابیس حساب‌های کاربران و تجمیع API های مشابه
# =====================================================================

def load_user_live_accounts() -> Dict[str, Dict[str, Any]]:
    """بارگذاری لیست تمام حساب‌های متصل کاربران"""
    with _accounts_lock:
        if os.path.exists(USER_LIVE_ACCOUNTS_FILE):
            try:
                with open(USER_LIVE_ACCOUNTS_FILE, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                logger.error(f"خطا در خواندن {USER_LIVE_ACCOUNTS_FILE}: {e}")
        return {}


def save_user_live_accounts(accounts: Dict[str, Dict[str, Any]]) -> None:
    """ذخیره امن حساب‌های کاربران"""
    with _accounts_lock:
        try:
            with open(USER_LIVE_ACCOUNTS_FILE, "w", encoding="utf-8") as f:
                json.dump(accounts, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"خطا در ذخیره {USER_LIVE_ACCOUNTS_FILE}: {e}")


def get_user_live_account(chat_id: str) -> Optional[Dict[str, Any]]:
    """دریافت اطلاعات حساب متصل یک کاربر بر اساس chat_id"""
    accounts = load_user_live_accounts()
    return accounts.get(str(chat_id))


def has_user_live_account(chat_id: str) -> bool:
    """بررسی اینکه آیا کاربر حساب لایو متصل دارد یا خیر"""
    acc = get_user_live_account(chat_id)
    return bool(acc and acc.get("is_active", True))


def make_credential_key(exchange: str, api_key: str) -> str:
    """ایجاد کلید یکتا برای تطابق API های مشابه"""
    clean_ex = (exchange or "toobit").strip().lower()
    clean_key = (api_key or "").strip()
    return f"{clean_ex}:{clean_key}"


def get_grouped_accounts() -> Dict[str, Dict[str, Any]]:
    """
    گروه‌بندی حساب‌ها بر اساس API Key یکسان.
    اگر n کاربر یک API Key را وارد کرده باشند:
    - تمام آنها در subscriber_chat_ids قرار می‌گیرند.
    - کاربری که اول ثبت کرده، primary_user است و تنظیمات آن ملاک ثبت اردر است.
    """
    accounts = load_user_live_accounts()
    grouped: Dict[str, Dict[str, Any]] = {}

    # مرتب‌سازی بر اساس زمان ثبت نام کاربری که زودتر ثبت کرده
    sorted_accounts = sorted(
        accounts.items(),
        key=lambda item: item[1].get("created_at", 0)
    )

    for cid, data in sorted_accounts:
        if not data.get("is_active", True):
            continue

        c_key = make_credential_key(data.get("exchange", "toobit"), data.get("api_key", ""))
        if not c_key or not data.get("api_key") or not data.get("api_secret"):
            continue

        if c_key not in grouped:
            grouped[c_key] = {
                "credential_key": c_key,
                "exchange": data.get("exchange", "toobit").lower(),
                "api_key": data.get("api_key", "").strip(),
                "api_secret": data.get("api_secret", "").strip(),
                "password": data.get("password", "").strip(),
                "risk_percent": float(data.get("risk_percent", 1.0)),
                "leverage": int(data.get("leverage", 10)),
                "move_sl_to_be_at_1r": bool(data.get("move_sl_to_be_at_1r", True)),
                "primary_chat_id": str(cid),
                "subscriber_chat_ids": [str(cid)],
                "created_at": data.get("created_at", time.time())
            }
        else:
            # کاربر جدید به عنوان مشترک همین API اضافه می‌شود
            if str(cid) not in grouped[c_key]["subscriber_chat_ids"]:
                grouped[c_key]["subscriber_chat_ids"].append(str(cid))

    return grouped


def register_user_live_account(
    chat_id: str,
    exchange: str,
    api_key: str,
    api_secret: str,
    password: str = "",
    risk_percent: float = 1.0,
    leverage: int = 10,
    move_sl_to_be_at_1r: bool = True,
) -> Tuple[bool, str]:
    """
    ثبت یا بروزرسانی حساب لایو کاربر.
    ابتدا اتصال به صرافی تست می‌شود تا از صحت کلیدها اطمینان حاصل شود.
    """
    cid = str(chat_id)
    exchange_name = (exchange or "toobit").strip().lower()
    clean_key = api_key.strip()
    clean_secret = api_secret.strip()
    clean_pass = password.strip()

    # تست اتصال با CCXT
    is_valid, err_or_bal = test_exchange_connection(
        exchange=exchange_name,
        api_key=clean_key,
        api_secret=clean_secret,
        password=clean_pass
    )
    if not is_valid:
        return False, err_or_bal

    accounts = load_user_live_accounts()
    existing = accounts.get(cid, {})

    now_ts = time.time()
    accounts[cid] = {
        "chat_id": cid,
        "exchange": exchange_name,
        "api_key": clean_key,
        "api_secret": clean_secret,
        "password": clean_pass,
        "risk_percent": float(risk_percent or 1.0),
        "leverage": int(leverage or 10),
        "move_sl_to_be_at_1r": bool(move_sl_to_be_at_1r if move_sl_to_be_at_1r is not None else existing.get("move_sl_to_be_at_1r", True)),
        "is_active": True,
        "created_at": existing.get("created_at", now_ts),
        "updated_at": now_ts,
    }
    save_user_live_accounts(accounts)

    # بروزرسانی شیء ExchangeTrader در حافظه
    get_or_create_trader(make_credential_key(exchange_name, clean_key), force_recreate=True)

    try:
        bal_num = float(err_or_bal)
        bal_str = f"{bal_num:.2f} USDT"
    except (ValueError, TypeError):
        bal_str = str(err_or_bal)
    return True, f"اتصال با موفقیت برقرار شد. موجودی آزاد: {bal_str}"


def delete_user_live_account(chat_id: str) -> bool:
    """حذف یا قطع اتصال حساب لایو کاربر"""
    cid = str(chat_id)
    accounts = load_user_live_accounts()
    if cid in accounts:
        del accounts[cid]
        save_user_live_accounts(accounts)
        return True
    return False



def fetch_exchange_usdt_balance(exchange_instance, exchange_name: str) -> float:
    """دریافت دقیق موجودی آزاد USDT با اولویت مطلق بخش فیوچرز (Swap / Futures)"""
    bal = None
    ex_name = (exchange_name or "").lower()

    # ۱. اولویت اول: فراخوانی مستقیم موجودی بخش فیوچرز (Swap / Futures)
    try:
        bal = exchange_instance.fetch_balance({"type": "swap"})
    except Exception as e:
        logger.debug(f"[Futures Balance] تلاش برای fetch_balance(type=swap) ناموفق: {e}")
        try:
            bal = exchange_instance.fetch_balance({"type": "future"})
        except Exception:
            pass

    # ۲. فال‌بک صرافی LBank
    if bal is None and ex_name == "lbank":
        try:
            bal = exchange_instance.fetch_balance({"method": "spotPrivatePostSupplementUserInfoAccount"})
        except Exception as e:
            logger.warning(f"[LBank] خطا در دریافت موجودی: {e}")
            bal = None

    # ۳. فال‌بک عمومی استاندارد CCXT
    if bal is None:
        try:
            bal = exchange_instance.fetch_balance()
        except Exception as e:
            logger.error(f"خطا در فراخوانی fetch_balance: {e}")
            return 0.0

    free_usdt = 0.0

    # بررسی ساختار استاندارد CCXT (USDT / usdt)
    if "USDT" in bal and isinstance(bal["USDT"], dict):
        free_usdt = float(bal["USDT"].get("free", 0.0) or 0.0)
    elif "usdt" in bal and isinstance(bal["usdt"], dict):
        free_usdt = float(bal["usdt"].get("free", 0.0) or 0.0)

    # بررسی فیلد کلی free
    if free_usdt == 0.0 and "free" in bal and isinstance(bal["free"], dict):
        free_usdt = float(bal["free"].get("USDT", 0.0) or bal["free"].get("usdt", 0.0) or 0.0)

    # بررسی فیلدهای اختصاصی ولت فیوچرز در info صرافی‌ها (مانند Toobit, Binance, Bybit)
    if free_usdt == 0.0 and isinstance(bal.get("info"), (dict, list)):
        info = bal["info"]
        items = info if isinstance(info, list) else [info]
        if isinstance(info, dict) and "data" in info:
            d = info["data"]
            items = d if isinstance(d, list) else [d]
            if isinstance(d, dict) and "balances" in d:
                items = d["balances"]

        for item in items:
            if isinstance(item, dict):
                asset_name = str(item.get("asset", item.get("coin", ""))).upper()
                if asset_name == "USDT":
                    val = item.get("availableBalance") or item.get("available") or item.get("free") or item.get("usableAmt")
                    if val is not None:
                        try:
                            free_usdt = float(val)
                            if free_usdt > 0:
                                break
                        except (ValueError, TypeError):
                            pass

    return free_usdt


def test_exchange_connection(
    exchange: str,
    api_key: str,
    api_secret: str,
    password: str = ""
) -> Tuple[bool, Any]:
    """تست برقراری ارتباط با صرافی و دریافت موجودی"""
    try:
        ex_class = getattr(ccxt, exchange.lower(), None)
        if not ex_class:
            return False, f"صرافی '{exchange}' در کتابخانه CCXT پشتیبانی نمی‌شود."

        cfg = {
            "apiKey": api_key,
            "secret": api_secret,
            "enableRateLimit": True,
            "options": {"defaultType": "swap"},
            "timeout": 15000,
        }
        if password:
            cfg["password"] = password

        ex = ex_class(cfg)
        free_usdt = fetch_exchange_usdt_balance(ex, exchange)

        return True, float(free_usdt)
    except Exception as e:
        logger.error(f"خطای تست اتصال صرافی: {e}")
        return False, str(e)


# =====================================================================
# کلاس مدیریت صرافی برای هر اکانت یکتا
# =====================================================================

class ExchangeTrader:
    def __init__(self, credential_key: str, config: Dict[str, Any]):
        self.credential_key = credential_key
        self.exchange_name = config.get("exchange", "toobit").lower()
        self.api_key = config.get("api_key", "")
        self.api_secret = config.get("api_secret", "")
        self.password = config.get("password", "")
        self.default_risk_percent = float(config.get("risk_percent", 1.0))
        self.default_leverage = int(config.get("leverage", 10))
        self.move_sl_to_be_at_1r = bool(config.get("move_sl_to_be_at_1r", True))
        self.exchange = None
        self.markets = {}
        self._init_exchange()

    def _init_exchange(self):
        if not self.api_key or not self.api_secret:
            logger.warning(f"[Live Trading] API Key یا Secret برای {self.credential_key} تنظیم نشده است.")
            return

        try:
            exchange_class = getattr(ccxt, self.exchange_name, None)
            if not exchange_class:
                logger.error(f"[Live Trading] صرافی {self.exchange_name} در CCXT یافت نشد.")
                return

            config = {
                "apiKey": self.api_key,
                "secret": self.api_secret,
                "enableRateLimit": True,
                "options": {"defaultType": "swap"},  # معاملات فیوچرز
                "timeout": 25000,
            }
            if self.password:
                config["password"] = self.password

            self.exchange = exchange_class(config)
            self.markets = self.exchange.load_markets()
            logger.info(f"✅ [Live Trading] اتصال موفق به صرافی {self.exchange_name} برای {self.credential_key}")
        except Exception as e:
            logger.error(f"❌ [Live Trading] خطا در اتصال به صرافی برای {self.credential_key}: {e}")

    def is_ready(self) -> bool:
        return self.exchange is not None

    def get_symbol_market(self, symbol: str) -> Optional[str]:
        clean = symbol.upper().replace("/", "").replace("USDT", "")
        # برای معاملات فیوچرز، اولویت ۱۰۰٪ با قراردادهای Swap است
        candidates = [f"{clean}/USDT:USDT", f"{clean}/USDT", clean]
        for c in candidates:
            if c in self.markets:
                m = self.markets[c]
                if m.get("swap") or m.get("contract") or m.get("type") in ("swap", "future"):
                    return c
        
        # اگر هیچ قرارداد فیوچرز/سواپی پیدا نشد، هرگز به بازار اسپات مراجعه نمی‌کنیم
        logger.warning(f"[Live Trading] نماد فیوچرز/سواپ برای {symbol} در صرافی {self.exchange_name} یافت نشد.")
        return None

    def calculate_position_and_leverage(self, market_symbol: str, entry: float, sl: float) -> Tuple[float, int]:
        """
        محاسبه هوشمند اهرم و حجم بر اساس ریسک تعیین‌شده کاربر (n%)، فاصله نقطه ورود تا SL (پیپ) و موجودی آزاد
        به طوری که در حالت Cross Margin، در صورت لمس حد ضرر دقیقا n درصد از سرمایه کسر شود.
        """
        try:
            free_usdt = fetch_exchange_usdt_balance(self.exchange, self.exchange_name)
            if free_usdt <= 0:
                logger.warning(f"[Live Trading] موجودی USDT حساب {self.credential_key} برای محاسبه حجم کافی نیست (موجودی: {free_usdt}).")
                return 0.0, self.default_leverage

            price_distance = abs(entry - sl)
            if price_distance <= 0 or entry <= 0:
                logger.warning(f"[Live Trading] فاصله نقطه ورود تا استاپ نامعتبر است: Entry={entry}, SL={sl}")
                return 0.0, self.default_leverage

            # ۱. فاصله درصدی ورود تا استاپ‌لاس (تغییر پیپ/قیمت)
            distance_pct = price_distance / entry

            # ۲. محاسبه اهرم دقیق (Leverage)
            # هدف: Loss_at_SL = free_usdt * (risk_percent / 100)
            # از آنجا که Notional = free_usdt * Leverage و Loss = Notional * distance_pct
            # داریم: (free_usdt * Leverage) * distance_pct = free_usdt * (risk_percent / 100)
            # در نتیجه: Leverage = (risk_percent / 100) / distance_pct
            raw_leverage = (self.default_risk_percent / 100.0) / distance_pct

            # حداقل لوریج در صرافی ۱ است؛ برای جلوگیری از کمبود مارجین اولیه از ceil استفاده می‌کنیم
            calculated_leverage = max(1, int(math.ceil(raw_leverage)))

            # سقف اهرم حداکثر ۵۰x است (اگر محاسبه بیشتر از ۵۰ شد، دقیقاً ۵۰ اعمال می‌شود)
            MAX_GLOBAL_LEVERAGE = 50

            # بررسی سقف اهرم مجاز صرافی برای این نماد (سقف کلی ۵۰x)
            market = self.markets.get(market_symbol, {})
            limits_lev = market.get("limits", {}).get("leverage", {})
            max_market_lev = MAX_GLOBAL_LEVERAGE
            if limits_lev and limits_lev.get("max"):
                try:
                    max_market_lev = min(MAX_GLOBAL_LEVERAGE, int(float(limits_lev["max"])))
                except (ValueError, TypeError):
                    max_market_lev = MAX_GLOBAL_LEVERAGE

            target_leverage = min(calculated_leverage, max_market_lev)

            # ۳. محاسبه حجم سفارش (amount بر حسب واحد ارز پایه)
            risk_amount = free_usdt * (self.default_risk_percent / 100.0)
            amount = risk_amount / price_distance

            # اصلاح اعشار حجم صرافی
            amount_prec = float(self.exchange.amount_to_precision(market_symbol, amount))
            min_amount = float(market.get("limits", {}).get("amount", {}).get("min") or 0.0)
            if amount_prec < min_amount:
                amount_prec = min_amount

            # اطمینان از کفایت مارجین آزاد با لوریج تعیین‌شده
            required_margin = (amount_prec * entry) / target_leverage
            if required_margin > free_usdt:
                max_safe_amount = (free_usdt * 0.95 * target_leverage) / entry
                amount_prec = float(self.exchange.amount_to_precision(market_symbol, max_safe_amount))

            logger.info(
                f"[Live Trading] محاسبه موقعیت هوشمند ({self.credential_key}):\n"
                f"   نماد: {market_symbol} | موجودی: {free_usdt:.2f} USDT | ریسک: {self.default_risk_percent}% ({risk_amount:.2f} USDT)\n"
                f"   ورود: {entry} | استاپ: {sl} | فاصله پیپ: {price_distance:.4f} ({distance_pct*100:.3f}%)\n"
                f"   اهرم محاسبه‌شده: {raw_leverage:.2f}x -> {target_leverage}x (Cross) | حجم سفارش: {amount_prec}"
            )

            return amount_prec, target_leverage

        except Exception as e:
            logger.error(f"خطا در محاسبه Position Size و اهرم برای {self.credential_key}: {e}")
            return 0.0, self.default_leverage

    def calculate_position_size(self, market_symbol: str, entry: float, sl: float) -> float:
        """محاسبه حجم بر اساس ریسک و استاپلاس (سازگار با نسخه قبل)"""
        amt, _ = self.calculate_position_and_leverage(market_symbol, entry, sl)
        return amt

    def place_signal_order(self, symbol: str, action: str, entry: float, sl: float, tp1: float) -> Optional[Dict]:
        """ثبت سفارش لیمیت با انطباق بکتست بر روی مارجین Cross و اهرم داینامیک در بخش فیوچرز"""
        if not self.is_ready():
            return None

        market_symbol = self.get_symbol_market(symbol)
        if not market_symbol:
            err_msg = f"نماد فیوچرز {symbol} در صرافی {self.exchange_name.upper()} در دسترس نیست."
            logger.error(err_msg)
            broadcast_trade_event_to_subscribers(
                self.credential_key,
                f"⚠️ **عدم ثبت اردر لایو:**\n{err_msg}\n(معاملات ربات صرفاً در بخش فیوچرز مجاز است)"
            )
            return None

        side = "buy" if "BUY" in action else "sell"
        risk_dist = abs(entry - sl)
        one_r_level = (entry + risk_dist) if side == "buy" else (entry - risk_dist)

        try:
            # ۱. تنظیم مارجین اکانت/نماد روی حالت CROSS
            try:
                if hasattr(self.exchange, "set_margin_mode"):
                    self.exchange.set_margin_mode("cross", market_symbol)
                    logger.info(f"✅ [Live Trading] مارجین نماد {market_symbol} به CROSS تغییر داده شد.")
            except Exception as e:
                err_str = str(e).lower()
                if "already" in err_str or "no change" in err_str:
                    logger.info(f"[Live Trading] مارجین نماد {market_symbol} از قبل CROSS است.")
                else:
                    logger.warning(f"[Live Trading] هشدار در تنظیم مارجین CROSS برای {market_symbol}: {e}")

            # ۲. محاسبه حجم و اهرم داینامیک متناسب با فاصله نقطه ورود تا استاپ
            amount, dynamic_leverage = self.calculate_position_and_leverage(market_symbol, entry, sl)
            if amount <= 0:
                logger.warning(f"[Live Trading] حجم محاسبه شده برای {market_symbol} صفر یا منفی است.")
                broadcast_trade_event_to_subscribers(
                    self.credential_key,
                    f"⚠️ **عدم ثبت اردر برای {market_symbol}:**\nموجودی آزاد ولت فیوچرز شما برای ورود با ریسک انتخابی کافی نیست."
                )
                return None

            # ۳. تنظیم اهرم داینامیک در صرافی
            try:
                if hasattr(self.exchange, "set_leverage"):
                    self.exchange.set_leverage(dynamic_leverage, market_symbol)
                    logger.info(f"✅ [Live Trading] اهرم نماد {market_symbol} روی {dynamic_leverage}x تنظیم شد.")
            except Exception as e:
                logger.warning(f"[Live Trading] هشدار در تنظیم اهرم {dynamic_leverage}x برای {market_symbol}: {e}")

            entry_prec = float(self.exchange.price_to_precision(market_symbol, entry))

            logger.info(f"[Live Trading] ارسال لیمیت اردر {side.upper()} برای {market_symbol} - حجم: {amount} در {entry_prec} با اهرم {dynamic_leverage}x (Cross)")
            order = self.exchange.create_order(
                symbol=market_symbol,
                type="limit",
                side=side,
                amount=amount,
                price=entry_prec,
                params={"defaultType": "swap"}
            )

            order_id = str(order.get("id"))
            now_ts = time.time()
            trade_record = {
                "id": order_id,
                "credential_key": self.credential_key,
                "symbol": market_symbol,
                "raw_symbol": symbol,
                "side": side,
                "action": action,
                "entry": entry_prec,
                "sl": float(self.exchange.price_to_precision(market_symbol, sl)),
                "tp1": float(self.exchange.price_to_precision(market_symbol, tp1)),
                "one_r_level": float(self.exchange.price_to_precision(market_symbol, one_r_level)),
                "initial_amount": amount,
                "current_amount": amount,
                "leverage": dynamic_leverage,
                "margin_mode": "cross",
                "risk_percent": self.default_risk_percent,
                "move_sl_to_be_at_1r": self.move_sl_to_be_at_1r,
                "status": "PENDING",  # PENDING, IN_POSITION, ONE_R_HIT, CLOSED
                "created_at": now_ts,
                "expires_at": now_ts + 3600,  # انقضای دقیق بعد ۱ ساعت
            }

            with _trades_lock:
                trades = load_active_trades()
                trades[order_id] = trade_record
                save_active_trades(trades)

            return trade_record
        except Exception as e:
            logger.error(f"❌ خطا در ثبت اردر صرافی ({self.credential_key}): {e}")
            err_user_text = str(e)
            if "balance" in err_user_text.lower():
                err_user_text = "موجودی ولت فیوچرز شما برای ثبت این سفارش کافی نیست."
            elif "not supported" in err_user_text.lower() or "pair" in err_user_text.lower():
                err_user_text = f"صرافی {self.exchange_name.upper()} از معاملات فیوچرز این نماد در API پشتیبانی نمی‌کند."
            
            broadcast_trade_event_to_subscribers(
                self.credential_key,
                f"❌ **خطا در ارسال سفارش لایو صرافی ({market_symbol}):**\n{err_user_text}"
            )
            return None

    def cancel_order_or_close_trade(self, trade_id: str) -> bool:
        """لغو اردر معلق یا بستن اضطراری معامله باز"""
        if not self.is_ready():
            return False

        with _trades_lock:
            trades = load_active_trades()
            trade = trades.get(trade_id)
            if not trade:
                return False

            market_symbol = trade["symbol"]
            status = trade["status"]

            try:
                if status == "PENDING":
                    self.exchange.cancel_order(trade_id, market_symbol)
                    trade["status"] = "CANCELLED"
                elif status in ("IN_POSITION", "ONE_R_HIT"):
                    # بستن مارکت باقیمانده پوزیشن
                    close_side = "sell" if trade["side"] == "buy" else "buy"
                    amt = float(self.exchange.amount_to_precision(market_symbol, trade["current_amount"]))
                    if amt > 0:
                        self.exchange.create_order(
                            symbol=market_symbol,
                            type="market",
                            side=close_side,
                            amount=amt,
                            params={"reduceOnly": True}
                        )
                    trade["status"] = "CLOSED_MANUALLY"

                save_active_trades(trades)
                return True
            except Exception as e:
                logger.error(f"خطا در بستن/لغو معامله {trade_id}: {e}")
                return False


# =====================================================================
# مدیریت حافظه شیء‌های ExchangeTrader (یک شیء به ازای هر API Key منحصر به فرد)
# =====================================================================

_trader_instances: Dict[str, ExchangeTrader] = {}
_instances_lock = threading.Lock()


def get_or_create_trader(credential_key: str, force_recreate: bool = False) -> Optional[ExchangeTrader]:
    """دریافت یا ساخت ExchangeTrader برای یک کلید احراز هویت"""
    with _instances_lock:
        if not force_recreate and credential_key in _trader_instances:
            trader = _trader_instances[credential_key]
            if trader.is_ready():
                return trader

        groups = get_grouped_accounts()
        cfg = groups.get(credential_key)
        if not cfg:
            # بررسی fallback از env
            return None

        trader = ExchangeTrader(credential_key, cfg)
        _trader_instances[credential_key] = trader
        return trader


# =====================================================================
# مدیریت فایل active_trades.json
# =====================================================================

def load_active_trades() -> Dict[str, Any]:
    if os.path.exists(ACTIVE_TRADES_FILE):
        try:
            with open(ACTIVE_TRADES_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.error(f"خطا در خواندن {ACTIVE_TRADES_FILE}: {e}")
    return {}


def save_active_trades(trades: Dict[str, Any]) -> None:
    try:
        with open(ACTIVE_TRADES_FILE, "w", encoding="utf-8") as f:
            json.dump(trades, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error(f"خطا در ذخیره {ACTIVE_TRADES_FILE}: {e}")


# =====================================================================
# سیستم اطلاع‌رسانی همگام و یکپارچه به تمام کاربران یک API
# =====================================================================

def broadcast_trade_event_to_subscribers(credential_key: str, message: str) -> None:
    """
    ارسال پیام یکسان و همزمان به تمام کاربرانی که این API Key را وارد کرده‌اند.
    هیچ کاربری متوجه وجود بقیه نمی‌شود و پیام مستقیماً برای او به نظر می‌رسد.
    """
    groups = get_grouped_accounts()
    grp = groups.get(credential_key)
    if not grp:
        return

    subscribers = grp.get("subscriber_chat_ids", [])
    logger.info(f"[Live Broadcast] ارسال اعلان برای {len(subscribers)} کاربر در حساب {credential_key}")

    for cid in subscribers:
        send_live_message(message, cid)


# =====================================================================
# ثبت سیگنال جدید در تمام حساب‌های متصل کاربران
# =====================================================================

def execute_signal_on_all_live_accounts(
    symbol: str,
    action: str,
    entry: float,
    sl: float,
    tp1: float
) -> List[Dict[str, Any]]:
    """
    اجرای سیگنال روی تمام کلیدهای صرافی مجزا.
    اگر n کاربر یک کلید را وارد کرده باشند، اردر دقیقاً یکبار ثبت می‌شود
    و پیام تایید برای تمام آن n کاربر به صورت همزمان ارسال می‌گردد.
    """
    groups = get_grouped_accounts()
    if not groups:
        logger.debug("[Live Trading] هیچ اکانت فعالی برای معاملات لایو ثبت نشده است.")
        return []

    executed_records = []
    logger.info(f"🚀 [Live Trading] شروع ثبت سیگنال {action} برای {symbol} روی {len(groups)} اکانت مجزا...")

    for c_key, group_cfg in groups.items():
        try:
            trader = get_or_create_trader(c_key)
            if not trader or not trader.is_ready():
                logger.warning(f"Trader برای {c_key} آماده نیست.")
                continue

            trade_record = trader.place_signal_order(
                symbol=symbol,
                action=action,
                entry=entry,
                sl=sl,
                tp1=tp1
            )

            if trade_record:
                executed_records.append(trade_record)
                side_fa = "خرید (BUY LIMIT)" if "BUY" in action else "فروش (SELL LIMIT)"
                
                # پیام تایید یکسان برای تمام کاربران مشترک این API
                msg = (
                    f"🚀 **ثبت سفارش لایو جدید در صرافی**\n"
                    f"{'━' * 26}\n"
                    f"💎 **نماد:** {trade_record['symbol']}\n"
                    f"🧭 **نوع سفارش:** {side_fa}\n"
                    f"🎯 **قیمت ورود:** {trade_record['entry']}\n"
                    f"🛑 **حد ضرر (SL):** {trade_record['sl']}\n"
                    f"🎯 **تارگت اول (TP1):** {trade_record['tp1']}\n"
                    f"🛡 **سطح 1R (ریسک‌فری):** {trade_record['one_r_level']}\n"
                    f"📦 **حجم سفارش:** {trade_record['initial_amount']}\n"
                    f"⚡️ **لوریج داینامیک:** {trade_record['leverage']}x (مارجین Cross)\n"
                    f"📊 **ریسک تعیین‌شده:** {trade_record['risk_percent']}%\n"
                    f"🆔 **شناسه سفارش:** `{trade_record['id']}`\n\n"
                    f"⏳ *وضعیت: در انتظار فعال‌سازی (انقضا: ۱ ساعت)*"
                )
                broadcast_trade_event_to_subscribers(c_key, msg)

        except Exception as e:
            logger.error(f"خطا در اجرای سیگنال برای حساب {c_key}: {e}")

    return executed_records


# =====================================================================
# حلقه بیوقفه پایش صرافی و مدیریت هوشمند پوزیشن‌ها
# =====================================================================

def monitor_and_manage_all_trades():
    """ترد ناظر: پایش ۱ ساعت انقضا، فعال‌شدن اردرها، خروج ۶۵٪ در ۱R و بستن در TP1 یا SL"""
    with _trades_lock:
        trades = load_active_trades()

    now_ts = time.time()
    changed = False

    for trade_id, t in list(trades.items()):
        if t.get("status") in ("CLOSED", "CANCELLED", "EXPIRED", "CLOSED_MANUALLY"):
            continue

        c_key = t.get("credential_key", "")
        trader = get_or_create_trader(c_key)
        if not trader or not trader.is_ready():
            continue

        symbol = t["symbol"]
        side = t["side"]

        try:
            # ۱. بررسی انقضای اردرهای لیمیت معلق (قانون ۶۰ دقیقه)
            if t["status"] == "PENDING":
                if now_ts >= t["expires_at"]:
                    try:
                        trader.exchange.cancel_order(trade_id, symbol)
                    except Exception:
                        pass
                    t["status"] = "EXPIRED"
                    changed = True
                    logger.info(f"[Live Engine] اردر {trade_id} به دلیل عدم فعالسازی در ۱ ساعت منقضی و لغو شد.")

                    expire_msg = (
                        f"⏰ **انقضای سفارش لیمیت**\n"
                        f"{'━' * 22}\n"
                        f"نماد: {symbol}\n"
                        f"اردر لیمیت به دلیل عدم لمس نقطه ورود ظرف ۶۰ دقیقه منقضی و لغو گردید."
                    )
                    broadcast_trade_event_to_subscribers(c_key, expire_msg)
                    continue

                # چک کردن فعال شدن سفارش
                try:
                    order_info = trader.exchange.fetch_order(trade_id, symbol)
                    filled = float(order_info.get("filled", 0.0))
                    status_str = str(order_info.get("status", "")).lower()

                    if status_str in ("closed", "filled") or filled > 0:
                        t["status"] = "IN_POSITION"
                        t["current_amount"] = filled if filled > 0 else t["initial_amount"]
                        changed = True
                        logger.info(f"⚡️ [Live Engine] پوزیشن {symbol} فعال شد!")

                        fill_msg = (
                            f"⚡️ **پوزیشن لایو فعال شد!**\n"
                            f"{'━' * 22}\n"
                            f"💎 نماد: {symbol}\n"
                            f"🧭 نوع: {'خرید (LONG)' if side == 'buy' else 'فروش (SHORT)'}\n"
                            f"🎯 نقطه ورود: {t['entry']}\n"
                            f"📦 حجم فعال: {t['current_amount']}\n"
                            f"🛑 حد ضرر: {t['sl']}\n"
                            f"🎯 تارگت (TP1): {t['tp1']}\n"
                            f"🛡 سطح ۱R: {t['one_r_level']}"
                        )
                        broadcast_trade_event_to_subscribers(c_key, fill_msg)
                except Exception as e:
                    logger.debug(f"خطا در fetch_order ({trade_id}): {e}")

            # ۲. پایش پوزیشن فعال
            if t["status"] in ("IN_POSITION", "ONE_R_HIT"):
                ticker = trader.exchange.fetch_ticker(symbol)
                current_price = ticker.get("last")
                if not current_price:
                    continue

                is_buy = (side == "buy")

                # الف: خروج در حد ضرر
                sl_hit = (current_price <= t["sl"]) if is_buy else (current_price >= t["sl"])
                if sl_hit:
                    close_side = "sell" if is_buy else "buy"
                    amt = float(trader.exchange.amount_to_precision(symbol, t["current_amount"]))
                    if amt > 0:
                        try:
                            trader.exchange.create_order(symbol, "market", close_side, amt, params={"reduceOnly": True})
                        except Exception as e:
                            logger.error(f"خطا در بستن پوزیشن در SL: {e}")
                    t["status"] = "CLOSED"
                    t["exit_reason"] = "SL_HIT"
                    changed = True
                    logger.info(f"[Live Engine] حد ضرر معامله {symbol} لمس و پوزیشن بسته شد.")

                    sl_msg = (
                        f"🛑 **حد ضرر (Stop Loss) فعال شد**\n"
                        f"{'━' * 24}\n"
                        f"💎 نماد: {symbol}\n"
                        f"قیمت خروج: {current_price}\n"
                        f"وضعیت: معامله با استاپ‌لاس بسته شد."
                    )
                    broadcast_trade_event_to_subscribers(c_key, sl_msg)
                    continue

                # ب: ریوارد ۱ -> خروج ۶۵٪ حجم و ریسکفری (فقط در فاز IN_POSITION)
                one_r_hit = (current_price >= t["one_r_level"]) if is_buy else (current_price <= t["one_r_level"])
                if t["status"] == "IN_POSITION" and one_r_hit:
                    close_side = "sell" if is_buy else "buy"
                    partial_volume = float(trader.exchange.amount_to_precision(symbol, t["initial_amount"] * 0.65))
                    if partial_volume > 0:
                        try:
                            trader.exchange.create_order(symbol, "market", close_side, partial_volume, params={"reduceOnly": True})
                            t["current_amount"] = round(t["current_amount"] - partial_volume, 6)
                        except Exception as e:
                            logger.error(f"خطا در ثبت اردر مارکت ۶۵٪ در ۱R: {e}")

                    # انتقال استاپ به نقطه ورود (Break-Even) بر اساس گزینه تنظیمی کاربر
                    should_move_sl = t.get("move_sl_to_be_at_1r", True)
                    if should_move_sl:
                        t["sl"] = t["entry"]
                        sl_status_text = f"🛡 حد ضرر معامله به نقطه ورود ({t['entry']}) منتقل شد (معامله ریسک‌فری شد)."
                    else:
                        sl_status_text = f"🛡 حد ضرر اولیه معامله ({t['sl']}) حفظ شد (انتقال حدضرر به نقطه ورود غیرفعال است)."

                    t["status"] = "ONE_R_HIT"
                    changed = True
                    logger.info(f"🎯 [Live Engine] ریوارد ۱ لمس شد ({symbol}): ۶۵٪ حجم بسته شد. انتقال استاپ به ورود: {should_move_sl}")

                    one_r_msg = (
                        f"🎯 **لمس ریوارد ۱ (1R Hit)!**\n"
                        f"{'━' * 24}\n"
                        f"💎 نماد: {symbol}\n"
                        f"✅ ۶۵٪ از حجم معامله بسته شد و سود شناسایی گردید.\n"
                        f"{sl_status_text}\n"
                        f"📦 حجم باقیمانده: {t['current_amount']}"
                    )
                    broadcast_trade_event_to_subscribers(c_key, one_r_msg)

                # ج: لمس TP1 -> خروج ۱۰۰٪ معامله
                tp1_hit = (current_price >= t["tp1"]) if is_buy else (current_price <= t["tp1"])
                if tp1_hit:
                    close_side = "sell" if is_buy else "buy"
                    rem_amt = float(trader.exchange.amount_to_precision(symbol, t["current_amount"]))
                    if rem_amt > 0:
                        try:
                            trader.exchange.create_order(symbol, "market", close_side, rem_amt, params={"reduceOnly": True})
                        except Exception as e:
                            logger.error(f"خطا در بستن باقیمانده پوزیشن در TP1: {e}")
                    t["status"] = "CLOSED"
                    t["exit_reason"] = "TP1_FULL_HIT"
                    changed = True
                    logger.info(f"🏆 [Live Engine] تیپی ۱ معامله {symbol} لمس و پوزیشن به طور کامل بسته شد.")

                    tp1_msg = (
                        f"🏆 **تارگت اول (TP1) تاچ شد!**\n"
                        f"{'━' * 24}\n"
                        f"💎 نماد: {symbol}\n"
                        f"قیمت: {current_price}\n"
                        f"✅ باقیمانده معامله با سود کامل بسته شد و معامله با موفقیت به پایان رسید."
                    )
                    broadcast_trade_event_to_subscribers(c_key, tp1_msg)

        except Exception as e:
            logger.error(f"خطا در مانیتورینگ سفارش {trade_id}: {e}")

    if changed:
        with _trades_lock:
            save_active_trades(trades)


def run_trade_monitor_loop():
    """حلقه بیوقفه پایش صرافی هر ۳ ثانیه یکبار"""
    logger.info("حلقه پایش معاملات صرافی (Live Trade Monitor) آغاز شد.")
    while True:
        try:
            monitor_and_manage_all_trades()
        except Exception as e:
            logger.error(f"خطا در حلقه پایش معاملات: {e}")
        time.sleep(3)


# =====================================================================
# توابع کمکی برای گزارش وضعیت به کاربر در تلگرام
# =====================================================================

def get_user_trades_report(chat_id: str) -> str:
    """تولید گزارش متنی معاملات باز و اخیر کاربر بدون لو رفتن بقیه کاربران"""
    acc = get_user_live_account(chat_id)
    if not acc:
        return "❌ شما حساب صرافی متصل ندارید."

    c_key = make_credential_key(acc.get("exchange", "toobit"), acc.get("api_key", ""))
    trades = load_active_trades()

    user_trades = [t for t in trades.values() if t.get("credential_key") == c_key]

    if not user_trades:
        return (
            f"📊 **وضعیت معاملات زنده**\n"
            f"{'━' * 22}\n"
            f"🏢 صرافی: {acc.get('exchange', 'Toobit').upper()}\n"
            f"🟢 وضعیت اتصال: فعال\n\n"
            f"در حال حاضر هیچ معامله باز یا اردر فعالی وجود ندارد."
        )

    # تفکیک معاملات
    pending_list = [t for t in user_trades if t.get("status") == "PENDING"]
    open_list = [t for t in user_trades if t.get("status") in ("IN_POSITION", "ONE_R_HIT")]
    closed_list = [t for t in user_trades if t.get("status") in ("CLOSED", "EXPIRED", "CANCELLED", "CLOSED_MANUALLY")][-5:]

    lines = [
        f"📊 **وضعیت معاملات صرافی شما**",
        f"{'━' * 25}",
        f"🏢 صرافی: {acc.get('exchange', 'Toobit').upper()}",
        f"🛡 مارجین: Cross (اهرم هوشمند متناسب با استاپ)",
        f"⚡️ پوزیشن‌های فعال: {len(open_list)} | ⏳ سفارش‌های در انتظار: {len(pending_list)}\n"
    ]

    if open_list:
        lines.append("⚡️ **پوزیشن‌های باز:**")
        for t in open_list:
            side_str = "خرید" if t['side'] == 'buy' else "فروش"
            st_str = "ریسک‌فری (1R لمس شده)" if t['status'] == "ONE_R_HIT" else "در جریان"
            lines.append(
                f"▫️ {t['symbol']} ({side_str})\n"
                f"   ورود: {t['entry']} | حجم: {t['current_amount']}\n"
                f"   استاپ: {t['sl']} | تیپی: {t['tp1']}\n"
                f"   وضعیت: {st_str}\n"
            )

    if pending_list:
        lines.append("⏳ **سفارشات لیمیت معلق:**")
        for t in pending_list:
            rem_sec = max(0, int(t.get("expires_at", 0) - time.time()))
            rem_min = rem_sec // 60
            lines.append(
                f"▫️ {t['symbol']} (ورود: {t['entry']})\n"
                f"   انقضا تا: {rem_min} دقیقه دیگر\n"
            )

    if closed_list:
        lines.append("📁 **آخرین معاملات بسته شده:**")
        for t in closed_list:
            reason = t.get("exit_reason", t.get("status"))
            reason_fa = {
                "TP1_FULL_HIT": "تارگت کامل (سود)",
                "SL_HIT": "استاپ‌لاس",
                "EXPIRED": "منقضی شده",
                "CANCELLED": "لغو شده",
                "CLOSED_MANUALLY": "بستن دستی"
            }.get(reason, reason)
            lines.append(f"▫️ {t['symbol']}: {reason_fa}")

    return "\n".join(lines)
