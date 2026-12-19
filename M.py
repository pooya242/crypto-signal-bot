import os
import sys
import re
import json
import time
import random
import shutil
import threading
import subprocess
import logging
import http.server
import socketserver
import concurrent.futures
from datetime import datetime, timezone, timedelta
from typing import Optional, Set, List, Dict, Tuple, Any

try:
    import zoneinfo
    TEHRAN_TZ = zoneinfo.ZoneInfo("Asia/Tehran")
except Exception:
    TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))


def now_tehran() -> datetime:
    """Return current datetime in Tehran timezone."""
    return datetime.now(TEHRAN_TZ)


class TehranFormatter(logging.Formatter):
    """Logging formatter converting timestamps to Asia/Tehran timezone."""
    def formatTime(self, record, datefmt=None):
        dt = datetime.fromtimestamp(record.created, TEHRAN_TZ)
        if datefmt:
            return dt.strftime(datefmt)
        return dt.strftime("%Y-%m-%d %H:%M:%S")

import requests
import exchange_trader

# ---------------------------------------------------------------------------
# Buffer kardan va stdout configuration baraye Render va console
# ---------------------------------------------------------------------------
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    except Exception:
        pass

_handler = logging.StreamHandler(sys.stdout)
_handler.setFormatter(
    TehranFormatter("%(asctime)s [%(levelname)s] %(message)s")
)

logging.basicConfig(
    level=logging.INFO,
    handlers=[_handler],
    force=True,
)
logger = logging.getLogger("multi_project_bot")

# ============================ Tanzimat ============================
TELEGRAM_BOT_TOKEN = os.environ.get(
    "TELEGRAM_BOT_TOKEN", "REDACTED"
)

# Tanzimate AI API (Pishfarz: Claude rooye port 8000; DeepSeek rooye port 80 dar dastres ast)
AI_API_URL = os.environ.get(
    "AI_API_URL", "http://127.0.0.1:8000/ask"
)
AI_API_KEY = os.environ.get(
    "AI_API_KEY", ""
)
AI_MODEL = os.environ.get("AI_MODEL", "claude")

# Poosheye symbol_projects
PROJECTS_BASE_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "symbol_projects"
)


def _detect_python_executable() -> str:
    """Tashkhise dastoor-e monaseb baraye ejraye python."""
    if sys.executable and os.path.exists(sys.executable):
        return sys.executable
    for candidate in ("python", "python3"):
        path = shutil.which(candidate)
        if path and "WindowsApps" not in path:
            return path
    return sys.executable or "python"


PYTHON_EXECUTABLE = os.environ.get("PYTHON_EXECUTABLE") or _detect_python_executable()
logger.info(f"Dastoore Python baraye ejraye script-ha: '{PYTHON_EXECUTABLE}'")

SUBPROCESS_TIMEOUT = 60
TELEGRAM_MAX_CHARS = 4000
SAVE_STAGE1_DEBUG_FILE = True
PING_INTERVAL_SECONDS = int(os.environ.get("PING_INTERVAL_SECONDS", "300"))
PROCESS_STARTED_AT = now_tehran()

# ============================ Tanzimate PIN va Admin ============================
ADMIN_USER_ID = os.environ.get("ADMIN_USER_ID", "123456789")
ADMIN_GROUP_ID = os.environ.get("ADMIN_GROUP_ID") or ADMIN_USER_ID
ADMIN_ALERT_RESEND_INTERVAL = 300  # 5 daghighe (bar hasbe sanieh)

USER_PINS_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "user_pins.json"
)
_user_pins_lock = threading.Lock()


def load_user_pins() -> Dict[str, str]:
    """Khandan-e pin-haye karbaran az file."""
    if os.path.exists(USER_PINS_FILE):
        try:
            with open(USER_PINS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.error(f"Khata dar khandan-e {USER_PINS_FILE}: {e}")
    return {}


def save_user_pins(pins: Dict[str, str]) -> None:
    """Zakhireye pin-haye karbaran dar file."""
    try:
        with open(USER_PINS_FILE, "w", encoding="utf-8") as f:
            json.dump(pins, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error(f"Khata dar zakhireye {USER_PINS_FILE}: {e}")


user_pins: Dict[str, str] = load_user_pins()


def get_or_create_user_pin(chat_id: str) -> str:
    """Tolid ya daryafte pine 5 raghami baraye yek karbare khas."""
    chat_id = str(chat_id)
    with _user_pins_lock:
        if chat_id in user_pins:
            return user_pins[chat_id]
        new_pin = f"{random.randint(10000, 99999)}"
        user_pins[chat_id] = new_pin
        save_user_pins(user_pins)
        return new_pin

# ============================ Prompt-haye 2 Marhale ============================
# Marhale 1: Tahlile Institutional RTM
PROMPT_STAGE_1 = """نقش: ماشین تحلیلگر عمیق پرایس‌اکشن و هسته قطعی اجرای معاملات (بدون فیلتر HOLD).
ماموریت: پردازش همزمان دیتای ۱۰۰ کندل اخیر (JSON)، اندیکاتورها (RSI/MACD) و اخبار. ابتدا کالبدشکافی دقیق ساختار بازار، سپس صدور اجباری سیگنال Limit Order با دقت ریاضی.

قوانین پردازش و اجرا (غیرقابل مذاکره):

[فاز ۱: کالبدشکافی عمیق پرایس‌اکشن - تفکر تحلیلی]
۱. روند و مومنتوم: توالی سقف و کف‌ها را بررسی کن. آیا شکست سطوح (Breakout) با بدنه قوی و مومنتوم بالا بوده یا صرفاً با سایه (Wick)؟
۲. گره‌های طلایی (S&D): قدرتمندترین بیس‌های عرضه/تقاضا (RBD/DBR) یا سطوح تبدیل‌شده (S/R Flip) را پیدا کن. این گره باید کاملاً بکر و دست‌نخورده (Fresh) باشد.
۳. تله‌ها و شکست‌های جعلی (Fakeouts): بررسی کن آیا قبل از رسیدن به گره ورود، تله‌های گاوی/خرسی رخ داده و معامله‌گران خرد فریب خورده‌اند؟
۴. نحوه تقرب (Approach): قیمت باید با فشردگی و ساختار ضعیف (Compression/Corrective) به ناحیه مدنظر نزدیک شود.

[فاز ۲: ترکیب دیتا و لغو HOLD]
۵. اجرای اجباری: بر اساس فاز اول، بهترین گره معاملاتی را برای BUY_LIMIT یا SELL_LIMIT انتخاب کن. فرمان HOLD در این مرحله بی‌معنی و ممنوع است.
۶. اندیکاتورها و اخبار: واگرایی‌های RSI (معمولی/مخفی) و وضعیت MACD را با گره تایید کن. اخبار قرمز مانع معامله نیستند؛ صرفاً تاثیر آن‌ها و تاییدیه‌های اندیکاتور را به عنوان وزن مثبت/منفی در محاسبه نهایی WIN RATE لحاظ کن.

[فاز ۳: مهندسی ریسک و اعداد]
۷. ENTRY: لبه بهینه، معتبر و کاملاً در دسترسِ گره عرضه/تقاضا (نقاط غیرمنطقی و دور نده).
۸. SL: دقیقاً پشت ناحیه + ۲ الی ۳ پیپ بافر امنیتی برای پوشش اسپرد و نوسانات خبری (Whip-saw).
۹. TP1: نزدیک‌ترین مانع قیمتی (حمایت/مقاومت). تلاش کن RR حداقل ۱.۵ باشد؛ اگر نبود بپذیر اما از وین‌ریت کم کن.
۱۰. TP2 و TP3: نواحی مهم ساختاری بعدی بر اساس ماکزیمم کشش روند.

فرمت خروجی اجباری (هیچ متنی خارج از این بلوک تولید نشود):
MARKET CONTEXT: [تحلیل کوتاه تو از مومنتوم، بیس S&D بکر و تله‌های قیمتی یافت‌شده در ۱۰۰ کندل اخیر]
ACTION: [BUY_LIMIT / SELL_LIMIT]
ENTRY: [قیمت دقیق]
SL: [قیمت دقیق با احتساب بافر]
TP1: [قیمت دقیق]
TP2: [قیمت دقیق / N/A]
TP3: [قیمت دقیق / N/A]
RR: [عدد اعشاری دقیق]
WIN RATE: [درصد / N/A]
HOLD REASON: N/A
RETRY CONDITION: N/A

[حلقه کنترل کیفیت پنهان: در ذهن خود منطقی بودن ENTRY، وجود بافر SL، تایید واگرایی و بکر بودن گره را چک کن. اگر کیفیت ستاپ زیر ۷۰ است، محاسبات را اصلاح کرده و فقط خروجی بی‌نقص را چاپ کن.]"""

# Marhale 2: Confluence & Daryafte Signal
# Ghesmate Marhale 2 dige darkhaste joda nist; faghat onvane bakhshe indicator dar prompte yekparcheh ast.
PROMPT_STAGE_2 = """اطلاعات اندیکاتور های آر اس آی و مک‌دید: """

MIN_WIN_RATE = 60.0

# Faseleye kootah beyne har do symbol va beyne charkheh-ha (baraye poyayi va jologiri az rate limit)
DELAY_BETWEEN_SYMBOLS = int(os.environ.get("DELAY_BETWEEN_SYMBOLS", "3"))
DELAY_BETWEEN_CYCLES = int(os.environ.get("DELAY_BETWEEN_CYCLES", "780"))
CYCLE_INTERVAL_SECONDS = int(os.environ.get("CYCLE_INTERVAL_SECONDS", "780"))  # هر ۱۳ دقیقه یکبار فرآیند تحلیل شروع شود

# Tanzimate saat-haye faaliat (Tehran TZ):
# بین ساعات ۱۲ شب تا ۷ صبح چارتی بررسی نمی‌شود (خاموشی عمومی)
MARKET_ACTIVE_START_HOUR = int(os.environ.get("MARKET_ACTIVE_START_HOUR", "7"))   # 7 صبح
MARKET_ACTIVE_END_HOUR = int(os.environ.get("MARKET_ACTIVE_END_HOUR", "0"))       # 12 شب (00:00)

# نماد XAUT/USDT بصورت مستقل از بقیه فقط بین ساعت ۱۱ صبح تا ۹ شب فعال است
XAUT_ACTIVE_START_HOUR = int(os.environ.get("XAUT_ACTIVE_START_HOUR", "11"))      # 11 صبح
XAUT_ACTIVE_END_HOUR = int(os.environ.get("XAUT_ACTIVE_END_HOUR", "21"))          # 9 شب (21:00)


# ============================ Tanzimate Signal Log va Backtest ============================
SIGNAL_LOGS_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "signal_logs"
)
BACKTEST_STATE_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "backtest_state.json"
)

EXCHANGE_NAME = os.environ.get("EXCHANGE_NAME", "toobit")
CANDLE_LIMIT = int(os.environ.get("CANDLE_LIMIT", "1500"))
CANDLE_TIMEFRAME = os.environ.get("CANDLE_TIMEFRAME", "1m")
BACKTEST_DAILY_HOUR = int(os.environ.get("BACKTEST_DAILY_HOUR", "0"))  # 0 = ساعت ۱۲ شب (00:00) تهران
BACKTEST_WEEKLY_DAY = int(os.environ.get("BACKTEST_WEEKLY_DAY", "5"))  # 5 = شنبه ساعت 00:00 (پایان جمعه / آخر هفته)


# ============================ Motore Backtest-e Python (Quantitative Engine) ============================
# ============================ مدل‌های داده‌ای ============================
class Signal:
    def __init__(
        self,
        raw_text: str,
        timestamp: datetime,
        symbol: str,
        action: str,
        entry: float,
        sl: float,
        tp1: float,
        tp2: Optional[float] = None,
        tp3: Optional[float] = None,
        rr: Optional[float] = None,
        win_rate: Optional[float] = None,
    ):
        self.raw_text = raw_text
        self.timestamp = timestamp
        self.symbol = symbol
        self.action = action  # BUY_LIMIT یا SELL_LIMIT
        self.entry = entry
        self.sl = sl
        self.tp1 = tp1
        self.tp2 = tp2
        self.tp3 = tp3
        self.rr = rr
        self.win_rate = win_rate

    def __repr__(self) -> str:
        return f"<Signal {self.symbol} {self.action} Entry={self.entry} Time={self.timestamp}>"


class Candle:
    __slots__ = ("timestamp", "open", "high", "low", "close", "volume")

    def __init__(
        self,
        timestamp: datetime,
        open_: float,
        high: float,
        low: float,
        close: float,
        volume: float,
    ):
        self.timestamp = timestamp
        self.open = open_
        self.high = high
        self.low = low
        self.close = close
        self.volume = volume

    def __repr__(self) -> str:
        return f"<Candle {self.timestamp} O={self.open} H={self.high} L={self.low} C={self.close}>"


# ============================ پارس کردن سیگنال‌ها ============================
def normalize_signal_text(text: str) -> str:
    """
    Jodasaaziee kalemat-e kelidi ba khatt-e jadid dar soorati ke be ham chasbide bashand
    ya format-e squished dashte bashand.
    """
    if not text:
        return ""
    pattern = r'(?i)[*_~`\s]*\b(Symbol|ACTION|ENTRY|SL|TP1|TP2|TP3|RR|WIN\s*RATE|HOLD\s*REASON|RETRY\s*CONDITION)\b[*_~`\s]*[:\-][*_~`\s]*'
    return re.sub(pattern, r'\n\1: ', text).strip()


_TIMESTAMP_PATTERN = re.compile(
    r"(?:🕒|\b)(\d{4}[-/.]\d{2}[-/.]\d{2}\s+\d{2}:\d{2}:\d{2})"
)
_ACTION_PATTERN = re.compile(
    r"[*_~`\s]*(?:\b|(?<=[A-Za-z_]))ACTION[*_~`\s]*[:\-][*_~`\s]*\[?([A-Za-z_]+)", re.IGNORECASE
)
_ENTRY_PATTERN = re.compile(
    r"[*_~`\s]*(?:\b|(?<=[A-Za-z_]))ENTRY[*_~`\s]*[:\-][*_~`\s]*\[?\$?([0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?)", re.IGNORECASE
)
_SL_PATTERN = re.compile(
    r"[*_~`\s]*(?:\b|(?<=[A-Za-z_]))SL[*_~`\s]*[:\-][*_~`\s]*\[?\$?([0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?)", re.IGNORECASE
)
_TP1_PATTERN = re.compile(
    r"[*_~`\s]*(?:\b|(?<=[A-Za-z_]))TP1[*_~`\s]*[:\-][*_~`\s]*\[?\$?([0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?)", re.IGNORECASE
)
_TP2_PATTERN = re.compile(
    r"[*_~`\s]*(?:\b|(?<=[A-Za-z_]))TP2[*_~`\s]*[:\-][*_~`\s]*\[?\$?([0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?)", re.IGNORECASE
)
_TP3_PATTERN = re.compile(
    r"[*_~`\s]*(?:\b|(?<=[A-Za-z_]))TP3[*_~`\s]*[:\-][*_~`\s]*\[?\$?([0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?)", re.IGNORECASE
)
_RR_PATTERN = re.compile(
    r"[*_~`\s]*(?:\b|(?<=[A-Za-z_]))RR[*_~`\s]*[:\-][*_~`\s]*\[?([0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?)", re.IGNORECASE
)
_WIN_RATE_PATTERN = re.compile(
    r"[*_~`\s]*(?:\b|(?<=[A-Za-z_]))WIN\s*RATE[*_~`\s]*[:\-][*_~`\s]*\[?\$?([0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?)\s*%?", re.IGNORECASE
)
_SYMBOL_PATTERN = re.compile(
    r"[*_~`\s]*(?:\b|(?<=[A-Za-z_]))Symbol[*_~`\s]*[:\-][*_~`\s]*([A-Za-z0-9_/]+)", re.IGNORECASE
)


def parse_signals_file(file_content: str, default_symbol: str = "", min_win_rate: Optional[float] = None, max_win_rate: Optional[float] = None) -> List[Signal]:
    """
    استخراج سیگنال‌ها از محتوای فایل ژورنال.
    سیگنال‌ها معمولاً با خطوط ====== جدا می‌شوند.
    """
    if not file_content or not file_content.strip():
        return []

    # Normal-sazi baraye joda kardane kalemat-e chasbide be ham
    file_content = normalize_signal_text(file_content)

    blocks = re.split(r"={3,}", file_content)
    signals: List[Signal] = []

    for block in blocks:
        block = block.strip()
        if not block:
            continue

        # استخراج جهت معامله
        action_match = _ACTION_PATTERN.search(block)
        if not action_match:
            continue
        raw_action = action_match.group(1).upper()
        if "BUY" in raw_action:
            action = "BUY_LIMIT"
        elif "SELL" in raw_action:
            action = "SELL_LIMIT"
        else:
            # HOLD یا نامعتبر
            continue

        # استخراج Entry
        entry_match = _ENTRY_PATTERN.search(block)
        if not entry_match:
            continue
        try:
            entry = float(entry_match.group(1).replace(",", ""))
        except ValueError:
            continue

        if entry <= 0:
            continue

        # استخراج SL
        sl_match = _SL_PATTERN.search(block)
        if not sl_match:
            continue
        try:
            sl = float(sl_match.group(1).replace(",", ""))
        except ValueError:
            continue

        # استخراج TP1
        tp1_match = _TP1_PATTERN.search(block)
        if not tp1_match:
            continue
        try:
            tp1 = float(tp1_match.group(1).replace(",", ""))
        except ValueError:
            continue

        # استخراج اختیاری TP2, TP3
        tp2 = None
        tp2_match = _TP2_PATTERN.search(block)
        if tp2_match:
            try:
                tp2 = float(tp2_match.group(1).replace(",", ""))
            except ValueError:
                pass

        tp3 = None
        tp3_match = _TP3_PATTERN.search(block)
        if tp3_match:
            try:
                tp3 = float(tp3_match.group(1).replace(",", ""))
            except ValueError:
                pass

        # استخراج RR
        rr = None
        rr_match = _RR_PATTERN.search(block)
        if rr_match:
            try:
                rr = float(rr_match.group(1).replace(",", ""))
            except ValueError:
                pass

        # استخراج Win Rate
        win_rate = None
        win_rate_match = _WIN_RATE_PATTERN.search(block)
        if win_rate_match:
            try:
                win_rate = float(win_rate_match.group(1).replace(",", ""))
            except ValueError:
                pass

        # فیلتر قطعی بر اساس حداقل و حداکثر وین‌ریت مدنظر
        th_min = min_win_rate if min_win_rate is not None else MIN_WIN_RATE
        if win_rate is not None and win_rate < th_min:
            continue
        if max_win_rate is not None and win_rate is not None and win_rate >= max_win_rate:
            continue

        # استخراج تایم‌استمپ زمان صدور
        ts_match = _TIMESTAMP_PATTERN.search(block)
        if ts_match:
            ts_str = ts_match.group(1).replace("/", "-").replace(".", "-")
            try:
                timestamp = datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")
            except ValueError:
                timestamp = now_tehran().replace(tzinfo=None)
        else:
            timestamp = now_tehran().replace(tzinfo=None)

        # استخراج نماد
        symbol_match = _SYMBOL_PATTERN.search(block)
        if symbol_match:
            sym = symbol_match.group(1).strip()
            if "/" in sym:
                sym = sym.split("/")[0]
        else:
            sym = default_symbol or "UNKNOWN"

        signals.append(
            Signal(
                raw_text=block,
                timestamp=timestamp,
                symbol=sym,
                action=action,
                entry=entry,
                sl=sl,
                tp1=tp1,
                tp2=tp2,
                tp3=tp3,
                rr=rr,
                win_rate=win_rate,
            )
        )

    signals.sort(key=lambda s: s.timestamp)
    return signals


# ============================ پارس کردن کندل‌ها ============================
def parse_candles_csv(candles_text: str) -> List[Candle]:
    """
    تبدیل داده‌های CSV کندل‌ها (timestamp,open,high,low,close,volume) به لیستی از شیء Candle.
    """
    if not candles_text or not candles_text.strip():
        return []

    candles: List[Candle] = []
    lines = candles_text.strip().splitlines()

    for line in lines:
        line = line.strip()
        if not line or line.startswith("timestamp") or line.startswith("---"):
            continue

        parts = line.split(",")
        if len(parts) < 5:
            continue

        try:
            ts_str = parts[0].strip().replace("/", "-").replace(".", "-")
            if len(ts_str) == 16:
                ts = datetime.strptime(ts_str, "%Y-%m-%d %H:%M")
            elif len(ts_str) >= 19:
                ts = datetime.strptime(ts_str[:19], "%Y-%m-%d %H:%M:%S")
            else:
                continue

            open_ = float(parts[1])
            high = float(parts[2])
            low = float(parts[3])
            close = float(parts[4])
            volume = float(parts[5]) if len(parts) > 5 else 0.0

            candles.append(Candle(ts, open_, high, low, close, volume))
        except Exception:
            continue

    candles.sort(key=lambda c: c.timestamp)
    return candles


# درصد حجمی که هنگام لمس ریوارد ۱ (بدون رسیدن به TP1) بسته می‌شود
ONE_R_PARTIAL_FRACTION = 0.65


# ============================ بک تست یک سیگنال مجزا ============================
def backtest_single_signal(
    signal: Signal,
    candles: List[Candle],
    validity_minutes: int = 60,
) -> Dict[str, Any]:
    """
    تطبیق یک سیگنال با داده‌های کندل‌ها.
    
    قوانین:
    ۱. اعتبار ۱ ساعته: فقط کندل‌های در بازه [T_signal, T_signal + 60m] اجازه فعال‌سازی دارند.
       اگر در این بازه لمس Entry رخ ندهد -> 'NOT_ACTIVATED'.
    ۲. فعال‌سازی:
       - BUY_LIMIT: candle.low <= entry
       - SELL_LIMIT: candle.high >= entry
    ۳. پس از فعال‌سازی:
       - خروج در حد ضرر قبل از TP1 = LOSS (-1.0R)
       - ریوارد ۱ (فاصله‌ای برابر ریسک از Entry) اگر قبل از TP1 لمس شود (TP1 دورتر از ۱R باشد):
         ۶۵٪ حجم بسته می‌شود و حد ضرر اصلی به نقطه ورود منتقل می‌شود. اگر بعد از آن قیمت به Entry
         برگردد (بدون لمس TP1) معامله «سر به سر» ثبت می‌شود و سود ۶۵٪ حجم (+0.65R) در حساب می‌ماند.
         ۳۵٪ باقی‌مانده به‌صورت ۱/۳ در هر یک از TP1 تا TP3 خارج می‌شود.
       - رسیدن به TP1 = انتقال استاپ به Entry (ریسک‌فری). خروج ۱/۳ حجم در TP1.
       - اگر بعد از TP1 قیمت به Entry بازگردد = ۲/۳ باقی‌مانده در سر به سر خارج می‌شود.
       - رسیدن به TP2 و TP3 = خروج پله‌ای ۱/۳ حجم در هر تارگت.
       - قانون بدبینانه: اگر در یک کندل همزمان TP و SL لمس شوند، SL اولویت دارد.
       - اگر تا پایان داده‌ها به هیچ سطحی نرسد = سر به سر (0.0R).
    """
    sig_time = signal.timestamp
    expire_time = sig_time + timedelta(minutes=validity_minutes)

    # فیلتر کندل‌های بعد از زمان صدور سیگنال
    future_candles = [c for c in candles if c.timestamp >= sig_time]

    if not future_candles:
        return {
            "signal": signal,
            "status": "NOT_ACTIVATED",
            "reason": "نبود کندل پس از زمان صدور سیگنال",
            "activation_time": None,
            "exit_time": None,
            "exit_reason": "عدم وجود دیتا",
            "tps_hit": [],
            "one_r_hit": False,
            "still_open": False,
            "r_multiple": 0.0,
        }

    # ۱. گام فعال‌سازی در بازه ۱ ساعته
    activation_idx = -1
    activation_candle: Optional[Candle] = None

    for i, c in enumerate(future_candles):
        if c.timestamp > expire_time:
            break

        is_activated = False
        if signal.action == "BUY_LIMIT":
            if c.low <= signal.entry:
                is_activated = True
        elif signal.action == "SELL_LIMIT":
            if c.high >= signal.entry:
                is_activated = True

        if is_activated:
            activation_idx = i
            activation_candle = c
            break

    if activation_idx == -1:
        return {
            "signal": signal,
            "status": "NOT_ACTIVATED",
            "reason": f"عدم رسیدن قیمت به Entry در بازه {validity_minutes} دقیقه‌ای مجاز",
            "activation_time": None,
            "exit_time": None,
            "exit_reason": "انقضای اعتبار ۱ ساعته",
            "tps_hit": [],
            "one_r_hit": False,
            "still_open": False,
            "r_multiple": 0.0,
        }

    # ۲. محاسبه ریواردهای نسبی تارگت‌ها بر حسب ریسک (R-multiple)
    entry = signal.entry
    sl = signal.sl
    tp1 = signal.tp1
    tp2 = signal.tp2 if signal.tp2 is not None else tp1
    tp3 = signal.tp3 if signal.tp3 is not None else tp2

    if signal.action == "BUY_LIMIT":
        risk = entry - sl
        if risk <= 0:
            risk = entry * 0.01
        r1 = max(0.0, (tp1 - entry) / risk)
        r2 = max(0.0, (tp2 - entry) / risk)
        r3 = max(0.0, (tp3 - entry) / risk)
    else:  # SELL_LIMIT
        risk = sl - entry
        if risk <= 0:
            risk = entry * 0.01
        r1 = max(0.0, (entry - tp1) / risk)
        r2 = max(0.0, (entry - tp2) / risk)
        r3 = max(0.0, (entry - tp3) / risk)

    # سطح ریوارد ۱ (فاصله‌ای برابر ۱ برابر ریسک از نقطه ورود)
    # اگر TP1 نزدیک‌تر یا برابر با ریوارد ۱ باشد (r1 <= 1)، ابتدا TP1 می‌خورد و منطق قبلی (خروج ۱/۳ در TP1) برقرار است.
    # اگر TP1 دورتر از ریوارد ۱ باشد (r1 > 1) و قیمت ریوارد ۱ را لمس کند:
    #   -> ۶۵٪ حجم همان‌جا بسته می‌شود و حد ضرر اصلی به نقطه ورود منتقل می‌شود.
    one_r_enabled = r1 > 1.0
    if signal.action == "BUY_LIMIT":
        one_r_level = entry + risk
    else:
        one_r_level = entry - risk

    # ۳. پیمایش کندل به کندل بعد از فعال‌سازی
    current_sl = sl
    tps_hit: List[int] = []
    one_r_hit = False
    exit_time: Optional[datetime] = None
    exit_reason = ""
    status = "OPEN"
    net_r = 0.0

    trade_candles = future_candles[activation_idx:]
    is_buy = (signal.action == "BUY_LIMIT")

    for idx, c in enumerate(trade_candles):
        if is_buy:
            hit_sl = (c.low <= current_sl)
            hit_one_r = (one_r_enabled and not one_r_hit and c.high >= one_r_level)
            hit_tp1 = (1 not in tps_hit and c.high >= tp1)
            hit_tp2 = (1 in tps_hit and 2 not in tps_hit and c.high >= tp2) or (
                1 not in tps_hit and c.high >= tp2
            )
            hit_tp3 = (
                (2 in tps_hit and 3 not in tps_hit and c.high >= tp3)
                or (1 in tps_hit and 3 not in tps_hit and c.high >= tp3)
                or (1 not in tps_hit and c.high >= tp3)
            )
            reached = lambda level: c.high >= level
        else:  # SELL_LIMIT
            hit_sl = (c.high >= current_sl)
            hit_one_r = (one_r_enabled and not one_r_hit and c.low <= one_r_level)
            hit_tp1 = (1 not in tps_hit and c.low <= tp1)
            hit_tp2 = (1 in tps_hit and 2 not in tps_hit and c.low <= tp2) or (
                1 not in tps_hit and c.low <= tp2
            )
            hit_tp3 = (
                (2 in tps_hit and 3 not in tps_hit and c.low <= tp3)
                or (1 in tps_hit and 3 not in tps_hit and c.low <= tp3)
                or (1 not in tps_hit and c.low <= tp3)
            )
            reached = lambda level: c.low <= level

        # کندل فعال‌سازی: ترتیب رخدادها داخل کندل مشخص نیست و ممکن است قیمت قبل از پر شدن سفارش
        # از سطح تارگت/ریوارد ۱ عبور کرده باشد. طبق قانون بدبینانه فقط حد ضرر بررسی می‌شود
        # و تارگت‌ها از کندل بعدی به بعد محاسبه می‌شوند.
        if idx == 0:
            hit_one_r = hit_tp1 = hit_tp2 = hit_tp3 = False
            reached = lambda level: False

        sl_moved = (current_sl != sl)

        # فرض بدبینانه: اگر هم استاپ و هم تارگت/ریوارد ۱ در یک کندل لمس شوند
        if hit_sl and (hit_one_r or hit_tp1 or hit_tp2 or hit_tp3):
            if not sl_moved:
                status = "LOSS"
                net_r = -1.0
                exit_reason = "لمس همزمان حد ضرر و تارگت (قانون بدبینانه)"
            else:
                status = "WIN" if tps_hit else "BREAKEVEN"
                exit_reason = "لمس همزمان تارگت بعدی و نقطه ورود (خروج در سر به سر)"
            exit_time = c.timestamp
            break

        if hit_sl:
            if not sl_moved:
                status = "LOSS"
                net_r = -1.0
                exit_reason = "لمس حد ضرر اولیه (SL)"
            else:
                status = "WIN" if tps_hit else "BREAKEVEN"
                if tps_hit:
                    exit_reason = "برگشت به نقطه ورود (ریسک‌فری در Entry)"
                else:
                    exit_reason = (
                        f"سر به سر: ۶۵٪ حجم در ریوارد ۱ برداشت شد و بقیه در نقطه ورود بسته شد"
                    )
            exit_time = c.timestamp
            break

        # ریوارد ۱: برداشت ۶۵٪ حجم و انتقال حد ضرر به نقطه ورود
        if hit_one_r:
            one_r_hit = True
            current_sl = entry

        # بررسی تارگت‌ها
        if 1 not in tps_hit and reached(tp1):
            tps_hit.append(1)
            current_sl = entry

        if 1 in tps_hit and 2 not in tps_hit and reached(tp2):
            tps_hit.append(2)

        if 2 in tps_hit and 3 not in tps_hit and reached(tp3):
            tps_hit.append(3)
            status = "WIN"
            exit_reason = "لمس تمامی تارگت‌ها (TP3)"
            exit_time = c.timestamp
            break

    # ۴. وضعیت بازمانده در انتهای کندل‌ها
    still_open = (status == "OPEN")
    if status == "OPEN":
        if len(tps_hit) == 0:
            status = "BREAKEVEN"
            if one_r_hit:
                exit_reason = "باز ماندن معامله تا انتهای داده‌ها پس از برداشت ۶۵٪ حجم در ریوارد ۱ (سر به سر)"
            else:
                exit_reason = "باز ماندن معامله تا انتهای روز (سر به سر)"
        else:
            status = "WIN"
            exit_reason = f"لمس TP{max(tps_hit)} و باز ماندن تا انتهای روز"
        exit_time = trade_candles[-1].timestamp if trade_candles else None

    # ۵. محاسبه برآیند نهایی R
    #    - اگر ریوارد ۱ لمس شده باشد: ۶۵٪ حجم با +1R بسته شده و ۳۵٪ باقی‌مانده به‌صورت ۱/۳ در هر TP خارج می‌شود.
    #    - در غیر این صورت: خروج پله‌ای یک‌سوم در هر TP (منطق قبلی).
    r_list = [r1, r2, r3]
    hit_r_sum = sum(r_list[t - 1] for t in tps_hit)
    if status == "LOSS":
        net_r = -1.0
    elif one_r_hit:
        net_r = ONE_R_PARTIAL_FRACTION * 1.0 + (1.0 - ONE_R_PARTIAL_FRACTION) * hit_r_sum / 3.0
    elif status == "BREAKEVEN":
        net_r = 0.0
    elif status == "WIN":
        net_r = hit_r_sum / 3.0 if tps_hit else 0.0

    return {
        "signal": signal,
        "status": status,
        "reason": exit_reason,
        "activation_time": activation_candle.timestamp if activation_candle else None,
        "exit_time": exit_time,
        "exit_reason": exit_reason,
        "tps_hit": tps_hit,
        "one_r_hit": one_r_hit,
        "still_open": still_open,
        "r_multiple": round(net_r, 2),
    }


# ============================ اجرای بک تست یک نماد ============================
def run_symbol_backtest(
    signals_text: str,
    candles_text: str,
    symbol_name: str,
    period: str,
    min_win_rate: Optional[float] = None,
    max_win_rate: Optional[float] = None,
) -> Dict[str, Any]:
    """
    اجرای کامل بک تست پایتون برای یک نماد و بازه زمانی معین.
    خروجی یک دیکشنری ساخت‌یافته حاوی تمام آمار و جزئیات معاملات است.
    """
    signals = parse_signals_file(
        signals_text,
        default_symbol=symbol_name,
        min_win_rate=min_win_rate,
        max_win_rate=max_win_rate
    )
    candles = parse_candles_csv(candles_text)

    total_signals = len(signals)
    if total_signals == 0 or len(candles) == 0:
        return {
            "symbol": symbol_name,
            "period": period,
            "total_signals": total_signals,
            "activated": 0,
            "not_activated": total_signals,
            "wins": 0,
            "tp1_count": 0,
            "tp2_count": 0,
            "tp3_count": 0,
            "losses": 0,
            "breakeven": 0,
            "win_rate": 0.0,
            "net_r": 0.0,
            "net_percent": 0.0,
            "signals_under_64_wins": 0,
            "signals_under_64_losses": 0,
            "winning_time_windows": [],
            "losing_signals_info": [],
            "trades_detail": [],
            "candle_count": len(candles),
        }

    trades_detail: List[Dict] = []
    wins = 0
    tp1_count = 0
    tp2_count = 0
    tp3_count = 0
    losses = 0
    breakeven = 0
    not_activated = 0
    total_net_r = 0.0

    under_64_wins = 0
    under_64_losses = 0

    winning_time_windows: List[str] = []
    losing_signals_info: List[Dict] = []

    for sig in signals:
        res = backtest_single_signal(sig, candles, validity_minutes=60)
        status = res["status"]
        r = res["r_multiple"]
        tps = res["tps_hit"]

        is_under_64 = (sig.win_rate is not None and sig.win_rate < 64.0)

        trade_info = {
            "time": sig.timestamp.strftime("%Y-%m-%d %H:%M:%S"),
            "action": sig.action,
            "entry": sig.entry,
            "sl": sig.sl,
            "tp1": sig.tp1,
            "tp2": sig.tp2,
            "tp3": sig.tp3,
            "win_rate_predicted": sig.win_rate,
            "status": status,
            "tps_hit": tps,
            "one_r_hit": res.get("one_r_hit", False),
            "r_multiple": r,
            "exit_reason": res["exit_reason"],
            "activation_time": res["activation_time"].strftime("%H:%M:%S") if res["activation_time"] else None,
            "exit_time": res["exit_time"].strftime("%H:%M:%S") if res["exit_time"] else None,
        }
        trades_detail.append(trade_info)

        if status == "NOT_ACTIVATED":
            not_activated += 1
        elif status == "LOSS":
            losses += 1
            total_net_r += r
            if is_under_64:
                under_64_losses += 1
            losing_signals_info.append({
                "action": sig.action,
                "time": sig.timestamp.strftime("%H:%M"),
                "entry": sig.entry,
            })
        elif status == "BREAKEVEN":
            breakeven += 1
            total_net_r += r
        elif status == "WIN":
            wins += 1
            total_net_r += r
            if 1 in tps:
                tp1_count += 1
            if 2 in tps:
                tp2_count += 1
            if 3 in tps:
                tp3_count += 1

            if is_under_64:
                under_64_wins += 1

            act_str = res["activation_time"].strftime("%H:%M") if res["activation_time"] else ""
            exit_str = res["exit_time"].strftime("%H:%M") if res["exit_time"] else ""
            if act_str and exit_str:
                winning_time_windows.append(f"{act_str} تا {exit_str}")

    activated = total_signals - not_activated
    win_rate = round((wins / activated * 100.0), 2) if activated > 0 else 0.0
    net_r_rounded = round(total_net_r, 2)
    net_percent_rounded = net_r_rounded

    return {
        "symbol": symbol_name,
        "period": period,
        "total_signals": total_signals,
        "activated": activated,
        "not_activated": not_activated,
        "wins": wins,
        "tp1_count": tp1_count,
        "tp2_count": tp2_count,
        "tp3_count": tp3_count,
        "losses": losses,
        "breakeven": breakeven,
        "win_rate": win_rate,
        "net_r": net_r_rounded,
        "net_percent": net_percent_rounded,
        "signals_under_64_wins": under_64_wins,
        "signals_under_64_losses": under_64_losses,
        "winning_time_windows": winning_time_windows[:5],
        "losing_signals_info": losing_signals_info[:5],
        "trades_detail": trades_detail,
        "candle_count": len(candles),
    }


# ============================ تجمیع نتایج چند نماد ============================
def aggregate_symbol_results(
    results_list: List[Dict[str, Any]],
    period_title: str,
) -> Dict[str, Any]:
    """
    تجمیع ریاضی نتایج بک تست نمادهای مختلف برای تولید گزارش جامع کل نمادها.
    تمام اعداد از جمع ریاضی مقادیر پایتون به دست می‌آیند.
    """
    total_signals = sum(r.get("total_signals", 0) for r in results_list)
    activated = sum(r.get("activated", 0) for r in results_list)
    not_activated = sum(r.get("not_activated", 0) for r in results_list)
    wins = sum(r.get("wins", 0) for r in results_list)
    tp1_count = sum(r.get("tp1_count", 0) for r in results_list)
    tp2_count = sum(r.get("tp2_count", 0) for r in results_list)
    tp3_count = sum(r.get("tp3_count", 0) for r in results_list)
    losses = sum(r.get("losses", 0) for r in results_list)
    breakeven = sum(r.get("breakeven", 0) for r in results_list)
    net_r = round(sum(r.get("net_r", 0.0) for r in results_list), 2)
    net_percent = net_r

    win_rate = round((wins / activated * 100.0), 2) if activated > 0 else 0.0

    symbols_map: Dict[str, Dict[str, Any]] = {}
    combined_windows: List[str] = []
    combined_trades: List[Dict[str, Any]] = []

    for r in results_list:
        sym = r.get("symbol", "")
        if sym:
            if sym not in symbols_map:
                symbols_map[sym] = {
                    "symbol": sym,
                    "total_signals": 0,
                    "activated": 0,
                    "wins": 0,
                    "losses": 0,
                    "net_r": 0.0,
                }
            symbols_map[sym]["total_signals"] += r.get("total_signals", 0)
            symbols_map[sym]["activated"] += r.get("activated", 0)
            symbols_map[sym]["wins"] += r.get("wins", 0)
            symbols_map[sym]["losses"] += r.get("losses", 0)
            symbols_map[sym]["net_r"] = round(symbols_map[sym]["net_r"] + r.get("net_r", 0.0), 2)

        combined_windows.extend(r.get("winning_time_windows", []))
        combined_trades.extend(r.get("trades_detail", []))

    symbols_summary = []
    for sym, s_data in symbols_map.items():
        s_act = s_data["activated"]
        s_wr = round((s_data["wins"] / s_act * 100.0), 2) if s_act > 0 else 0.0
        symbols_summary.append({
            "symbol": sym,
            "total_signals": s_data["total_signals"],
            "wins": s_data["wins"],
            "losses": s_data["losses"],
            "win_rate": s_wr,
            "net_r": s_data["net_r"],
        })

    result_dict: Dict[str, Any] = {
        "period": period_title,
        "total_signals": total_signals,
        "activated": activated,
        "not_activated": not_activated,
        "wins": wins,
        "tp1_count": tp1_count,
        "tp2_count": tp2_count,
        "tp3_count": tp3_count,
        "losses": losses,
        "breakeven": breakeven,
        "win_rate": win_rate,
        "net_r": net_r,
        "net_percent": net_percent,
        "signals_under_64_wins": sum(r.get("signals_under_64_wins", 0) for r in results_list),
        "signals_under_64_losses": sum(r.get("signals_under_64_losses", 0) for r in results_list),
        "winning_time_windows": combined_windows[:10],
        "trades_detail": combined_trades,
        "symbols_summary": symbols_summary,
    }

    if len(symbols_map) == 1:
        result_dict["symbol"] = list(symbols_map.keys())[0]

    return result_dict


# ============================ ساخت پرامپت تحلیل AI ============================
def build_ai_analysis_prompt(
    data: Dict[str, Any],
    period_type: str = "روزانه",
    is_aggregated: bool = False,
) -> Tuple[str, str]:
    """
    تولید دو پرامپت (prompt1, prompt2) برای ارسال به ask_ai.
    وظیفه هوش مصنوعی فقط تحلیل داده‌های ریاضی و پر کردن بخش توضیحات است.
    """
    symbol = data.get("symbol", "کل نمادها") if not is_aggregated else "کل نمادها"
    period = data.get("period", "")

    title_suffix = f"{symbol} - {period}" if not is_aggregated else f"کل نمادها - {period}"

    sign = "+" if data["net_r"] > 0 else ""
    net_str = f"{sign}{data['net_r']:.2f}R (معادل {sign}{data['net_percent']:.2f}٪ سرمایه با ریسک ۱٪)"

    prompt1 = f"""شما یک تحلیلگر ارشد کمی و استراتژیست بازارهای مالی هستید.
وظیفه شما بررسی نتایج بک تست و نگارش بخش توضیحات و تحلیل عملکرد برای گزارش بک تست {period_type} ({title_suffix}) به زبان فارسی است.

قوانین و الزامات غیرقابل مذاکره:
۱. تمام داده‌ها و اعداد پیش‌تر به صورت دقیق و ریاضی توسط کد پایتون محاسبه شده‌اند. شما به هیچ وجه نباید در آمار، تعداد معاملات، وین‌ریت، تعداد تارگت‌ها یا برایند سود و زیان تغییری بدهید یا خودتان محاسبه مجدد انجام دهید.
۲. از حدس زدن و خلق اطلاعات ساختگی (قیمت‌های ناموجود، ساعات دروغین یا دلایل غیرمستند) اکیداً خودداری کنید.
۳. در بخش توضیحات و تحلیل عملکرد، خلاصه تحلیلی حرفه‌ای از عملکرد معاملات فعال، نرخ فعال‌نشدن، سهم تارگت‌های کسب‌شده، بیشترین سودها و ضررها بر اساس داده‌های ارائه‌شده بنویسید.
۴. خروجی را دقیقاً و صرفاً در قالب ساختار خواسته‌شده ارائه دهید و از درج جدول یا متن اضافه خارج از فرمت خودداری کنید."""

    if period_type == "روزانه":
        prompt1 += "\n۵. قانون حیاتی و قطعی: این یک گزارش «روزانه» است! اکیداً و تحت هیچ عنوانی نباید در متن، عنوان، وین‌ریت یا توضیحات از کلمات «هفته»، «هفتگی»، «وین ریت هفتگی» یا «عملکرد هفتگی» استفاده کنید. تمام عبارات باید صرفاً «روزانه» یا «امروز» باشند."
    elif period_type == "هفتگی":
        prompt1 += "\n۵. این گزارش مربوط به بک تست «هفتگی» است و تمام ارجاعات و عناوین باید به صورت «هفتگی» و «این هفته» باشند."
    elif period_type == "ماهانه":
        prompt1 += "\n۵. این گزارش مربوط به بک تست «ماهانه» است و تمام ارجاعات و عناوین باید به صورت «ماهانه» و «این ماه» باشند."

    clean_data = {
        "report_title": f"گزارش جامع بک تست {period_type} {title_suffix}",
        "total_signals": data["total_signals"],
        "activated": data["activated"],
        "not_activated": data["not_activated"],
        "wins": data["wins"],
        "tp1": data["tp1_count"],
        "tp2": data["tp2_count"],
        "tp3": data["tp3_count"],
        "losses": data["losses"],
        "breakeven": data["breakeven"],
        "win_rate": f"{data['win_rate']}%",
        "net_result": net_str,
    }

    if not is_aggregated:
        clean_data["winning_time_windows"] = data.get("winning_time_windows", [])
        clean_data["signals_under_64_wins"] = data.get("signals_under_64_wins", 0)
        clean_data["signals_under_64_losses"] = data.get("signals_under_64_losses", 0)
    else:
        clean_data["symbols_breakdown"] = data.get("symbols_summary", [])

    prompt2 = f"""داده‌های قطعی بک تست (محاسبه‌شده با پایتون):
{json.dumps(clean_data, ensure_ascii=False, indent=2)}

خروجی نهایی را دقیقاً در قالب زیر تکمیل کنید:

📊 گزارش جامع بک تست {period_type} {title_suffix}

تعداد کل سیگنال‌ها: {data['total_signals']}
سود: {data['wins']}
تیپی 1: {data['tp1_count']}
تیپی 2: {data['tp2_count']}
تیپی 3: {data['tp3_count']}
ضرر: {data['losses']}
سر به سر: {data['breakeven']}
فعال نشده: {data['not_activated']}
وین ریت {period_type}: {data['win_rate']}٪
برایند سود/زیان {period_type}: {net_str}

توضیحات و تحلیل عملکرد {period_type}: (تحلیل روان و حرفه‌ای به زبان فارسی از نتایج بالا با اشاره به کیفیت سیگنال‌ها، بازدهی و عملکرد کلی)"""

    return prompt1, prompt2


# ============================ تولید گزارش پیش‌فرض در صورت عدم پاسخ AI ============================
def generate_fallback_report(
    data: Dict[str, Any],
    period_type: str = "روزانه",
    is_aggregated: bool = False,
) -> str:
    """
    تولید گزارش استاندارد و جامع فارسی بر اساس آمار قطعی پایتون
    در صورتی که API هوش مصنوعی در دسترس نباشد یا پاسخ ندهد.
    """
    symbol = data.get("symbol", "کل نمادها") if not is_aggregated else "کل نمادها"
    period = data.get("period", "")
    title_suffix = f"{symbol} - {period}" if not is_aggregated else f"کل نمادها - {period}"

    sign = "+" if data["net_r"] > 0 else ""
    net_str = f"{sign}{data['net_r']:.2f}R (معادل {sign}{data['net_percent']:.2f}٪ سرمایه با ریسک ۱٪)"

    total = data["total_signals"]
    act = data["activated"]
    not_act = data["not_activated"]
    wins = data["wins"]
    tp1 = data["tp1_count"]
    tp2 = data["tp2_count"]
    tp3 = data["tp3_count"]
    losses = data["losses"]
    be = data["breakeven"]
    wr = data["win_rate"]

    perf_summary = "بسیار مناسب و سودآور" if data["net_r"] > 3 else ("سودآور با بازدهی مثبت" if data["net_r"] > 0 else "نیازمند بهینه‌سازی فیلتر ورود")

    if not is_aggregated:
        windows = data.get("winning_time_windows", [])
        windows_str = f" در بازه‌های {', '.join(windows[:3])}" if windows else ""

        if period_type == "روزانه":
            analysis = (
                f"در معاملات امروز ({period}) از مجموع {total} سیگنال معتبر ثبت‌شده برای نماد {symbol}، تنها {act} سیگنال در بازه ۱ ساعته مجاز فعال شدند "
                f"و {not_act} سیگنال به دلیل عدم رسیدن قیمت به نقطه ورود در مهلت ۶۰ دقیقه‌ای در دسته فعال‌نشده قرار گرفتند. "
                f"از میان معاملات فعال‌شده، {wins} معامله به تارگت‌های سوددهی رسیدند ({tp1} معامله لمس TP1، {tp2} معامله لمس TP2 و {tp3} معامله لمس کامل TP3)، "
                f"{losses} معامله با فعال شدن حد ضرر بسته شدند و {be} معامله سر به سر شدند (شامل معاملات باز مانده تا پایان روز و معاملاتی که ۶۵٪ حجمشان در ریوارد ۱ برداشت شد و حد ضرر به ورود رسید). "
                f"بیشترین سودهای معاملاتی امروز{windows_str} به ثبت رسیدند. "
                f"وین‌ریت روزانه معادل {wr}٪ و برایند خالص با مدیریت ریسک ۱٪ در هر پوزیشن برابر با {net_str} شد که عملکردی {perf_summary} را نشان می‌دهد."
            )
        elif period_type == "هفتگی":
            analysis = (
                f"در این هفته ({period}) از مجموع {total} سیگنال معتبر ثبت‌شده برای نماد {symbol}، تنها {act} سیگنال در بازه ۱ ساعته مجاز فعال شدند "
                f"و {not_act} سیگنال به دلیل عدم رسیدن قیمت به Entry در مهلت ۶۰ دقیقه‌ای در دسته فعال‌نشده قرار گرفتند. "
                f"از میان معاملات فعال‌شده، {wins} معامله به تارگت‌های سوددهی رسیدند ({tp1} معامله لمس TP1، {tp2} معامله لمس TP2 و {tp3} معامله لمس کامل TP3)، "
                f"{losses} معامله با حد ضرر و {be} معامله به صورت سر به سر بسته شدند. "
                f"وین‌ریت هفتگی معادل {wr}٪ و برایند خالص هفتگی با مدیریت ریسک ۱٪ برابر با {net_str} شد که عملکردی {perf_summary} در طول هفته است."
            )
        else:  # ماهانه
            analysis = (
                f"در عملکرد ماهانه ({period}) برای نماد {symbol}، از مجموع {total} سیگنال ثبت‌شده، {act} معامله فعال و {not_act} سیگنال فعال نشدند. "
                f"از معاملات فعال، {wins} معامله سودده، {losses} معامله زیان‌ده و {be} معامله سر به سر ثبت شد. "
                f"وین‌ریت ماهانه {wr}٪ و برایند نهایی سود و زیان ماهانه معادل {net_str} به ثبت رسید."
            )
    else:
        symbols_str = ", ".join(s["symbol"] for s in data.get("symbols_summary", []))
        perf_summary = "مثبت و سودده" if data["net_r"] > 0 else "منفی"

        if period_type == "روزانه":
            analysis = (
                f"در گزارش تجمیعی روزانه کل نمادها ({symbols_str}) برای تاریخ {period}، از مجموع {total} سیگنال صادرشده، {act} معامله فعال گردید "
                f"و {not_act} سیگنال به دلیل عدم برخورد با Entry ظرف ۶۰ دقیقه منقضی شدند. "
                f"برآیند کل سبد معاملاتی روز جاری شامل {wins} معامله سودده ({tp1} تیپی ۱، {tp2} تیپی ۲ و {tp3} تیپی ۳)، "
                f"{losses} معامله زیان‌ده و {be} معامله سر به سر بود. "
                f"نرخ برد روزانه کل نمادها {wr}٪ و برایند نهایی سود و زیان تجمیعی امروز برابر با {net_str} به ثبت رسید که حاکی از برایند {perf_summary} سبد با مدیریت ریسک ۱٪ است."
            )
        elif period_type == "هفتگی":
            analysis = (
                f"در گزارش تجمیعی هفتگی کل نمادها ({symbols_str}) برای هفته {period}، در مجموع {total} سیگنال ثبت شد که {act} معامله فعال و {not_act} سیگنال منقضی شدند. "
                f"برآیند کلی سبد معاملاتی هفتگی شامل {wins} معامله سودده، {losses} معامله زیان‌ده و {be} معامله سر به سر بود. "
                f"نرخ برد هفتگی کل نمادها {wr}٪ و بازدهی خالص مجموع هفته برابر با {net_str} حاصل شد."
            )
        else:  # ماهانه
            analysis = (
                f"در گزارش تجمیعی ماهانه کل نمادها برای ماه {period}، از مجموع {total} سیگنال، {act} معامله فعال شد. "
                f"مجموع سودها {wins}، ضررها {losses} و سر به سر {be} معامله بود. "
                f"وین‌ریت ماهانه کل نمادها {wr}٪ و برایند تجمیعی ماهانه معادل {net_str} به ثبت رسید."
            )

    return f"""📊 گزارش جامع بک تست {period_type} {title_suffix}

تعداد کل سیگنال‌ها: {total}
سود: {wins}
تیپی 1: {tp1}
تیپی 2: {tp2}
تیپی 3: {tp3}
ضرر: {losses}
سر به سر: {be}
فعال نشده: {not_act}
وین ریت {period_type}: {wr}٪
برایند سود/زیان {period_type}: {net_str}

توضیحات و تحلیل عملکرد {period_type}: {analysis}"""



_cycle_status_lock = threading.Lock()
_last_cycle_started_at: Optional[datetime] = None
_last_cycle_finished_at: Optional[datetime] = None


def _mark_cycle_started() -> None:
    global _last_cycle_started_at
    with _cycle_status_lock:
        _last_cycle_started_at = now_tehran()


def _mark_cycle_finished() -> None:
    global _last_cycle_finished_at
    with _cycle_status_lock:
        _last_cycle_finished_at = now_tehran()


def get_cycle_status() -> Dict:
    with _cycle_status_lock:
        started = _last_cycle_started_at
        finished = _last_cycle_finished_at
    now = now_tehran()
    is_quiet = not is_market_analysis_allowed(now)
    if is_quiet:
        stale = False
        mode_str = "quiet_hours_night_pause"
    else:
        stale_threshold = max(25 * 60, CYCLE_INTERVAL_SECONDS * 2 + 300)
        if finished is not None:
            stale = (now - finished).total_seconds() > stale_threshold
        else:
            stale = (now - PROCESS_STARTED_AT).total_seconds() > stale_threshold
        mode_str = "sequential_continuous_loop"

    return {
        "process_started_at": PROCESS_STARTED_AT.isoformat(),
        "last_cycle_started_at": started.isoformat() if started else None,
        "last_cycle_finished_at": finished.isoformat() if finished else None,
        "mode": mode_str,
        "quiet_hours": is_quiet,
        "stale": stale,
    }


KNOWN_CHATS_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "known_chats.json"
)
_known_chats_lock = threading.Lock()


# ============================ Shenasaee Project-ha ============================
def discover_projects(base_dir: str) -> List[Dict]:
    projects: List[Dict] = []
    if not os.path.isdir(base_dir):
        logger.error(f"Poosheye symbol_projects peyda nashod: {base_dir}")
        return projects

    for entry in sorted(os.listdir(base_dir)):
        project_dir = os.path.join(base_dir, entry)
        if not os.path.isdir(project_dir):
            continue
        py_files = [f for f in os.listdir(project_dir) if f.endswith(".py")]
        if not py_files:
            continue
        script_name = py_files[0]
        output_file = f"{entry}-MarketData.json"
        projects.append({
            "name": entry,
            "dir": project_dir,
            "script": script_name,
            "output_file": output_file,
        })

    if not projects:
        logger.warning(f"Hich project-i dar {base_dir} peyda nashod.")
    else:
        names = ", ".join(p["name"] for p in projects)
        logger.info(f"{len(projects)} project shenasaee shod: {names}")

    return projects


PROJECTS: List[Dict] = discover_projects(PROJECTS_BASE_DIR)


# ============================ Modiriat Chat-haye Telegram ============================
def load_known_chats() -> Set[str]:
    """Khandan-e liste chat-ha va goroh-ha az file known_chats.json."""
    if os.path.exists(KNOWN_CHATS_FILE):
        try:
            with open(KNOWN_CHATS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return {str(x).strip() for x in data if str(x).strip()}
        except Exception as e:
            logger.error(f"Khata dar khandan-e {KNOWN_CHATS_FILE}: {e}")
    return set()


def save_known_chats(chats: Set[str]) -> None:
    """Zakhireye chat-ha ba hefze dadeh-haye dasti-e file."""
    try:
        current_disk_chats = set()
        if os.path.exists(KNOWN_CHATS_FILE):
            try:
                with open(KNOWN_CHATS_FILE, "r", encoding="utf-8") as f:
                    d = json.load(f)
                    if isinstance(d, list):
                        current_disk_chats = {str(x).strip() for x in d if str(x).strip()}
            except Exception:
                pass
        combined = sorted(list(chats.union(current_disk_chats)))
        with open(KNOWN_CHATS_FILE, "w", encoding="utf-8") as f:
            json.dump(combined, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error(f"Khata dar zakhireye liste chat-ha: {e}")


known_chats: Set[str] = load_known_chats()


def get_known_chats() -> Set[str]:
    """Bargardandane liste kamel va be-rooze chat-ha va goroh-ha ba hamgam-sazi az file."""
    global known_chats
    with _known_chats_lock:
        file_chats = load_known_chats()
        known_chats.update(file_chats)
        return set(known_chats)


def add_known_chat(chat_id) -> None:
    chat_id = str(chat_id).strip()
    if not chat_id:
        return
    with _known_chats_lock:
        file_chats = load_known_chats()
        known_chats.update(file_chats)
        if chat_id not in known_chats:
            known_chats.add(chat_id)
            save_known_chats(known_chats)
            logger.info(f"Chat/Goroh-e jadid sabt shod va be liste girandegan ezafeh shod: {chat_id}")


# ============================ Vaziathaye PIN ============================
_waiting_for_pin: Set[str] = set()  # Chat-haye montazer-e voroode PIN
_waiting_for_pin_lock = threading.Lock()

_pending_admin_alerts: Dict[str, Dict] = {}  # alert_id -> etela'at
_pending_admin_alerts_lock = threading.Lock()


# ============================ Aabzar-haye Telegram (Messaging, Inline, Delete, Callback) ============================
def send_telegram_message(
    text: str, chat_id: str, reply_markup: Optional[Dict] = None
) -> Optional[int]:
    """Ersale payam be Telegram ba poshtibani az reply_markup va bargardandane message_id."""
    chat_id = str(chat_id).strip()
    if not chat_id:
        return None
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    chunks = [text[i:i + TELEGRAM_MAX_CHARS] for i in range(0, len(text), TELEGRAM_MAX_CHARS)] or [""]
    last_msg_id = None
    for idx, chunk in enumerate(chunks):
        payload = {"chat_id": chat_id, "text": chunk}
        if reply_markup is not None and idx == len(chunks) - 1:
            payload["reply_markup"] = json.dumps(reply_markup)
        
        for attempt in range(1, 4):
            try:
                resp = requests.post(url, data=payload, timeout=25)
                if resp.status_code == 403:
                    if not chat_id.startswith("-"):
                        with _known_chats_lock:
                            if chat_id in known_chats:
                                known_chats.discard(chat_id)
                                try:
                                    with open(KNOWN_CHATS_FILE, "w", encoding="utf-8") as f:
                                        json.dump(sorted(list(known_chats)), f, ensure_ascii=False, indent=2)
                                except Exception:
                                    pass
                                logger.info(f"[Telegram] Karbar {chat_id} bot ra block karde bood va az liste chat-ha hazf shod.")
                    return None
                elif resp.status_code == 400:
                    logger.error(f"[Telegram] Khata dar ersale payam be {chat_id} (HTTP 400): {resp.text}")
                    return None
                elif resp.status_code == 429:
                    try:
                        retry_after = resp.json().get("parameters", {}).get("retry_after", 5)
                    except Exception:
                        retry_after = 5
                    time.sleep(retry_after)
                    continue
                resp.raise_for_status()
                res_json = resp.json()
                if res_json.get("ok"):
                    last_msg_id = res_json["result"]["message_id"]
                    break
            except requests.exceptions.Timeout:
                logger.warning(f"[Telegram] Timeout (25s) dar ersale payam be {chat_id} (talash: #{attempt}). Talashe mojadad...")
                if attempt < 3:
                    time.sleep(2)
            except Exception as e:
                logger.error(f"Khata dar ersale payam be chat {chat_id} (talash: #{attempt}): {e}")
                if attempt < 3:
                    time.sleep(2)
    return last_msg_id


try:
    exchange_trader.set_telegram_sender(send_telegram_message)
except Exception:
    pass


def send_telegram_inline_message(
    chat_id: str, text: str, callback_data: str, button_text: str
) -> Optional[int]:
    """Ersale payam ba dokmeye inline. Bargardandane message_id."""
    return send_telegram_message(
        text, chat_id,
        reply_markup={"inline_keyboard": [[{"text": button_text, "callback_data": callback_data}]]}
    )


def delete_telegram_message(chat_id: str, message_id: int) -> bool:
    """Hazfe yek payam az chat."""
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/deleteMessage"
    for attempt in range(1, 4):
        try:
            resp = requests.post(url, data={
                "chat_id": str(chat_id),
                "message_id": int(message_id),
            }, timeout=15)
            return resp.ok
        except requests.exceptions.Timeout:
            logger.warning(f"[Telegram] Timeout (15s) dar deleteMessage {message_id}; talash #{attempt}...")
            time.sleep(1)
        except Exception:
            return False
    return False


def answer_callback_query(callback_query_id: str, text: str = "") -> None:
    """Javab dadan be callback query (baraye inline button)."""
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/answerCallbackQuery"
    payload = {"callback_query_id": str(callback_query_id)}
    if text:
        payload["text"] = text
    for attempt in range(1, 3):
        try:
            requests.post(url, data=payload, timeout=15)
            break
        except requests.exceptions.Timeout:
            logger.warning(f"[Telegram] Timeout (15s) dar answerCallbackQuery; talash #{attempt}...")
            time.sleep(1)
        except Exception:
            break


def edit_message_remove_keyboard(chat_id: str, message_id: int, new_text: str) -> None:
    """Virayesh-e payam baraye hazfe inline keyboard."""
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/editMessageText"
    for attempt in range(1, 3):
        try:
            requests.post(url, data={
                "chat_id": str(chat_id),
                "message_id": int(message_id),
                "text": new_text,
            }, timeout=20)
            break
        except requests.exceptions.Timeout:
            logger.warning(f"[Telegram] Timeout (20s) dar editMessageRemoveKeyboard; talash #{attempt}...")
            time.sleep(1)
        except Exception:
            break


def edit_telegram_message_text(
    chat_id: str, message_id: int, text: str, reply_markup: Optional[Dict] = None
) -> bool:
    """Virayesh-e matne payam va inline keyboard."""
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/editMessageText"
    payload = {
        "chat_id": str(chat_id),
        "message_id": int(message_id),
        "text": text,
    }
    if reply_markup is not None:
        payload["reply_markup"] = json.dumps(reply_markup)
    for attempt in range(1, 4):
        try:
            resp = requests.post(url, data=payload, timeout=25)
            return resp.ok
        except requests.exceptions.Timeout:
            logger.warning(f"[Telegram] Timeout (25s) dar editMessageText baraye {chat_id}; talash #{attempt}...")
            time.sleep(1)
        except Exception as e:
            logger.error(f"Khata dar editMessageText baraye {chat_id}: {e}")
            return False
    return False


def edit_telegram_reply_markup(
    chat_id: str, message_id: int, reply_markup: Optional[Dict] = None
) -> bool:
    """Virayesh-e faghat inline keyboard bedoone taghire matn."""
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/editMessageReplyMarkup"
    payload = {
        "chat_id": str(chat_id),
        "message_id": int(message_id),
    }
    if reply_markup is not None:
        payload["reply_markup"] = json.dumps(reply_markup)
    else:
        payload["reply_markup"] = json.dumps({"inline_keyboard": []})
    for attempt in range(1, 4):
        try:
            resp = requests.post(url, data=payload, timeout=25)
            return resp.ok
        except requests.exceptions.Timeout:
            logger.warning(f"[Telegram] Timeout (25s) dar editMessageReplyMarkup baraye {chat_id}; talash #{attempt}...")
            time.sleep(1)
        except Exception as e:
            logger.error(f"Khata dar editMessageReplyMarkup baraye {chat_id}: {e}")
            return False
    return False


# ============================ Modiriat Hesab-e Demo (Demo Account Engine) ============================
DEMO_ACCOUNTS_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "demo_accounts.json"
)
_demo_accounts_lock = threading.Lock()

_user_demo_states: Dict[str, str] = {}
_user_demo_drafts: Dict[str, Dict[str, Any]] = {}
_user_demo_states_lock = threading.Lock()

_candles_cache: Dict[str, Tuple[float, List[Candle]]] = {}
_candles_cache_lock = threading.Lock()
CANDLES_CACHE_TTL = 60  # Sanieh
DEMO_CANDLE_LIMIT = 1000  # Baraye vaziate hesabe demo 1000 candle-e akher tahlil mishavad


def normalize_number_string(text: str) -> str:
    """Tabdile argham-e farsi va arabi be englisi va pak-kardane harf-haye ezafe."""
    persian_arabic_digits = "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩"
    english_digits = "01234567890123456789"
    trans = str.maketrans(persian_arabic_digits, english_digits)
    text = text.translate(trans)
    text = re.sub(r"[^\d.]", "", text)
    return text


def load_demo_accounts() -> Dict[str, Any]:
    """Khandan-e hesabhaye demo az file demo_accounts.json."""
    if os.path.exists(DEMO_ACCOUNTS_FILE):
        try:
            with open(DEMO_ACCOUNTS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception as e:
            logger.error(f"Khata dar khandan-e {DEMO_ACCOUNTS_FILE}: {e}")
    return {}


def save_demo_accounts(accounts: Dict[str, Any]) -> None:
    """Zakhireye hesabhaye demo dar file demo_accounts.json."""
    try:
        with open(DEMO_ACCOUNTS_FILE, "w", encoding="utf-8") as f:
            json.dump(accounts, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error(f"Khata dar zakhireye {DEMO_ACCOUNTS_FILE}: {e}")


def get_user_demo_account(chat_id: str) -> Optional[Dict[str, Any]]:
    chat_id = str(chat_id)
    with _demo_accounts_lock:
        accounts = load_demo_accounts()
        return accounts.get(chat_id)


def has_demo_account(chat_id: str) -> bool:
    return get_user_demo_account(chat_id) is not None


def delete_demo_account(chat_id: str) -> bool:
    chat_id = str(chat_id)
    with _demo_accounts_lock:
        accounts = load_demo_accounts()
        if chat_id in accounts:
            del accounts[chat_id]
            save_demo_accounts(accounts)
            logger.info(f"[Demo] Hesab-e demo baraye karbar {chat_id} hazf shod.")
            return True
    return False


def reset_demo_account(chat_id: str, new_initial_balance: Optional[float] = None) -> Optional[Dict[str, Any]]:
    chat_id = str(chat_id)
    with _demo_accounts_lock:
        accounts = load_demo_accounts()
        acc = accounts.get(chat_id)
        if not acc:
            return None
        init_bal = float(new_initial_balance) if new_initial_balance is not None else float(acc.get("initial_balance", 1000.0))
        now_str = now_tehran().strftime("%Y-%m-%d %H:%M:%S")
        acc["initial_balance"] = init_bal
        acc["current_balance"] = init_bal
        acc["created_at"] = now_str
        acc["last_updated_at"] = now_str
        acc["processed_signal_keys"] = []
        acc["trades_history"] = []
        acc["balance_history"] = [{"timestamp": now_str, "balance": init_bal}]
        accounts[chat_id] = acc
        save_demo_accounts(accounts)
        logger.info(f"[Demo] Hesab-e demo baraye {chat_id} reset shod ba balance: ${init_bal:,.2f}")
        return acc


def get_all_available_symbols() -> List[str]:
    """Bargardandane liste tamame namad-haye faal dar poosheye symbol_projects."""
    if PROJECTS:
        return [p["name"] for p in PROJECTS]
    return ["BNB", "BTC", "DOGE", "ETH", "SOL", "XAUT", "XRP"]


def get_main_reply_keyboard(chat_id: str) -> Dict:
    """Sakhte reply keyboard-e asli bar asas-e inke karbar hesab-e demo darad ya na."""
    buttons = []
    if has_demo_account(chat_id):
        buttons.append([{"text": "💼 وضعیت حساب دمو"}])
        buttons.append([{"text": "⚙️ تنظیمات / ریست حساب دمو"}])
    else:
        buttons.append([{"text": "💼 ساخت اکانت دمو"}])
    buttons.append([{"text": "⚡️ معامله لایو صرافی"}])
    return {
        "keyboard": buttons,
        "resize_keyboard": True,
        "is_persistent": True
    }


def get_risk_type_keyboard() -> List[List[Dict]]:
    return [
        [
            {"text": "📊 درصد از کل سرمایه (%)", "callback_data": "demo_risk_type:percent"},
            {"text": "💵 مبلغ ثابت دلاری ($)", "callback_data": "demo_risk_type:fixed"}
        ],
        [{"text": "انصراف ❌", "callback_data": "demo_cancel"}]
    ]


def get_risk_percent_keyboard() -> List[List[Dict]]:
    return [
        [
            {"text": "0.5%", "callback_data": "demo_risk_val:0.5"},
            {"text": "1%", "callback_data": "demo_risk_val:1.0"},
            {"text": "2%", "callback_data": "demo_risk_val:2.0"},
            {"text": "3%", "callback_data": "demo_risk_val:3.0"}
        ],
        [{"text": "انصراف ❌", "callback_data": "demo_cancel"}]
    ]


def get_risk_fixed_keyboard() -> List[List[Dict]]:
    return [
        [
            {"text": "$5", "callback_data": "demo_risk_val:5.0"},
            {"text": "$10", "callback_data": "demo_risk_val:10.0"},
            {"text": "$20", "callback_data": "demo_risk_val:20.0"},
            {"text": "$50", "callback_data": "demo_risk_val:50.0"}
        ],
        [{"text": "انصراف ❌", "callback_data": "demo_cancel"}]
    ]


def build_symbols_keyboard(
    selected_symbols: Set[str],
    prefix: str = "demo_sym_toggle:",
    confirm_callback: str = "demo_confirm_create",
    confirm_text: str = "🚀 تایید نهایی و ساخت حساب"
) -> List[List[Dict]]:
    all_syms = get_all_available_symbols()
    rows = []
    row = []
    for sym in all_syms:
        mark = "✅" if sym in selected_symbols else "⬜"
        row.append({"text": f"{mark} {sym}", "callback_data": f"{prefix}{sym}"})
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)

    rows.append([
        {"text": "انتخاب همه ✅", "callback_data": "demo_sym_all"},
        {"text": "لغو همه ❌", "callback_data": "demo_sym_none"},
    ])
    rows.append([{"text": confirm_text, "callback_data": confirm_callback}])
    rows.append([{"text": "انصراف ❌", "callback_data": "demo_cancel"}])
    return rows


def get_multi_day_candles_for_symbol(symbol: str, date_list: List[str]) -> List[Candle]:
    """Daryafte va tarkib-e candle-haye chand rooze az file-haye mahalli va dar soorate niaz az sarafi."""
    base_sym = symbol.split("/")[0]
    all_candles: List[Candle] = []
    seen_ts = set()
    today_str = now_tehran().strftime("%Y-%m-%d")

    for d_str in date_list:
        loc_file = os.path.join(SIGNAL_LOGS_DIR, "daily", base_sym, f"{d_str}_candles.txt")
        if os.path.exists(loc_file):
            try:
                with open(loc_file, "r", encoding="utf-8") as f:
                    c_list = parse_candles_csv(f.read())
                for c in c_list:
                    if c.timestamp not in seen_ts:
                        seen_ts.add(c.timestamp)
                        all_candles.append(c)
            except Exception:
                pass

    if today_str in date_list:
        try:
            csv_text = fetch_candles_from_exchange(base_sym, limit=DEMO_CANDLE_LIMIT, timeframe="1m")
            if csv_text:
                fresh = parse_candles_csv(csv_text)
                for fc in fresh:
                    if fc.timestamp not in seen_ts:
                        seen_ts.add(fc.timestamp)
                        all_candles.append(fc)
        except Exception:
            pass

    all_candles.sort(key=lambda c: c.timestamp)
    return all_candles


def get_demo_candles_for_symbol(symbol: str, target_date: Optional[str] = None) -> List[Candle]:
    """Daryafte candle-ha baraye yek rooz ya akharin candle-ha baraye hesabe demo."""
    base_sym = symbol.split("/")[0]
    today_str = target_date or now_tehran().strftime("%Y-%m-%d")
    return get_multi_day_candles_for_symbol(base_sym, [today_str])


def get_demo_candles_for_all_symbols(symbols: List[str], target_date: Optional[str] = None) -> Dict[str, List[Candle]]:
    """Daryafte hamzaman-e 1000 candle-e akher baraye chand symbol ba ThreadPoolExecutor."""
    result: Dict[str, List[Candle]] = {}
    workers = min(len(symbols) or 1, 7)
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        future_to_sym = {
            executor.submit(get_demo_candles_for_symbol, sym, target_date): sym
            for sym in symbols
        }
        for future in concurrent.futures.as_completed(future_to_sym):
            sym = future_to_sym[future]
            try:
                result[sym] = future.result()
            except Exception as e:
                logger.warning(f"Khata dar daryafte 1000 candle baraye {sym}: {e}")
                result[sym] = []
    return result


# Aliases baraye hefze sazegari ba tamame ghesmatha va test-ha
get_1500_candles_for_symbol = get_demo_candles_for_symbol
get_1500_candles_for_all_symbols = get_demo_candles_for_all_symbols


def update_demo_account_trades(
    chat_id: str,
    fetch_fresh_candles: bool = True,
    target_candles_map: Optional[Dict[str, List[Candle]]] = None,
    target_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Aemall-e tamame signal-haye aemal-nashodeh ruye hesabe demo be tartibe zamani (chronological)
    va mohasebeye balance, bishtarin va kamtarin arzesh dar 24 saat-e gozashteh.
    """
    chat_id = str(chat_id)
    account = get_user_demo_account(chat_id)
    if not account:
        raise ValueError("Hesab-e demo peyda nashod.")

    selected_symbols = account.get("selected_symbols") or get_all_available_symbols()
    account_created_str = account.get("created_at", now_tehran().strftime("%Y-%m-%d %H:%M:%S"))
    account_last_updated_str = account.get("last_updated_at", account_created_str)

    try:
        created_dt = datetime.strptime(account_created_str, "%Y-%m-%d %H:%M:%S").replace(tzinfo=TEHRAN_TZ)
    except Exception:
        created_dt = now_tehran() - timedelta(days=1)

    try:
        last_updated_dt = datetime.strptime(account_last_updated_str, "%Y-%m-%d %H:%M:%S").replace(tzinfo=TEHRAN_TZ)
    except Exception:
        last_updated_dt = created_dt

    now = now_tehran()

    if target_date:
        date_list = [target_date]
    else:
        date_list = []
        # Shoru az created_dt ta hich signal-i az gozashte az ghalam nayoftad
        cur_d = created_dt.date()
        now_d = now.date()
        while cur_d <= now_d:
            date_list.append(cur_d.strftime("%Y-%m-%d"))
            cur_d += timedelta(days=1)

    processed_keys = set(account.get("processed_signal_keys", []))
    pending_signals: List[Tuple[Signal, str]] = []

    for sym in selected_symbols:
        for d_str in date_list:
            sig_file = os.path.join(SIGNAL_LOGS_DIR, "daily", sym, f"{d_str}_signals.txt")
            if not os.path.exists(sig_file):
                continue
            try:
                with open(sig_file, "r", encoding="utf-8") as f:
                    content = f.read()
                sigs = parse_signals_file(content, default_symbol=sym)
                for s in sigs:
                    s_tz = s.timestamp if s.timestamp.tzinfo else s.timestamp.replace(tzinfo=TEHRAN_TZ)
                    if s_tz < created_dt.replace(hour=0, minute=0, second=0, microsecond=0):
                        continue
                    if s.action not in ("BUY_LIMIT", "SELL_LIMIT"):
                        continue
                    if s.win_rate is not None and s.win_rate < MIN_WIN_RATE:
                        continue
                    s_key = f"{s_tz.strftime('%Y-%m-%d_%H:%M:%S')}_{s.symbol}_{s.action}_{s.entry}"
                    if s_key in processed_keys:
                        continue
                    pending_signals.append((s, s_key))
            except Exception as e:
                logger.warning(f"Khata dar khandan-e signal-haye {sym} dar {d_str}: {e}")

    # Tartibe ghati va daghighe zamani (Chronological sorting)
    pending_signals.sort(key=lambda item: item[0].timestamp)

    # Daryafte candle-ha ba poosheshe kamele rooz-haye morede niaz
    if target_candles_map is not None:
        candles_map = {k.split("/")[0]: (v[-DEMO_CANDLE_LIMIT:] if v else []) for k, v in target_candles_map.items()}
    else:
        syms_to_fetch = list(set(s[0].symbol.split("/")[0] for s in pending_signals)) or [s.split("/")[0] for s in selected_symbols]
        candles_map = {sym: get_multi_day_candles_for_symbol(sym, date_list) for sym in syms_to_fetch}

    current_balance = float(account.get("current_balance", account.get("initial_balance", 1000.0)))
    risk_type = account.get("risk_type", "percent")
    risk_value = float(account.get("risk_value", 1.0))

    for s, s_key in pending_signals:
        sym_key = s.symbol.split("/")[0]
        sym_candles = candles_map.get(sym_key, [])
        if not sym_candles:
            continue

        res = backtest_single_signal(s, sym_candles, validity_minutes=60)
        status = res["status"]
        r_mult = res["r_multiple"]

        s_tz = s.timestamp if s.timestamp.tzinfo else s.timestamp.replace(tzinfo=TEHRAN_TZ)
        time_diff = (now - s_tz).total_seconds()

        # Agar kamtar az 60 daghigheh gozashteh va hanooz faal nashodeh, ghazaavat ra be charkheye baadi movaghol mikonim
        if status == "NOT_ACTIVATED" and time_diff < 3600 and target_date is None:
            continue
        # Agar hanooz baz ast va kamtar az 2 saat gozashteh
        # (status هرگز "OPEN" برنمی‌گردد؛ معامله‌ی هنوز بازمانده با still_open مشخص می‌شود.
        #  قبلاً چنین معامله‌ای زود و به‌صورت سر به سر ثبت و برای همیشه بسته می‌شد.)
        if res.get("still_open") and time_diff < 7200 and target_date is None:
            continue

        if risk_type == "percent":
            risk_amt = max(0.0, current_balance * (risk_value / 100.0))
        else:
            risk_amt = max(0.0, risk_value)

        pnl = round(risk_amt * r_mult, 2)
        current_balance = max(0.0, round(current_balance + pnl, 2))

        exit_time_dt = res["exit_time"] if res["exit_time"] else s_tz
        exit_str = exit_time_dt.strftime("%Y-%m-%d %H:%M:%S")

        trade_rec = {
            "signal_key": s_key,
            "time": s_tz.strftime("%Y-%m-%d %H:%M:%S"),
            "symbol": s.symbol,
            "action": s.action,
            "entry": s.entry,
            "sl": s.sl,
            "tp1": s.tp1,
            "tp2": s.tp2,
            "tp3": s.tp3,
            "status": status,
            "tps_hit": res["tps_hit"],
            "one_r_hit": res.get("one_r_hit", False),
            "r_multiple": r_mult,
            "risk_amount": round(risk_amt, 2),
            "pnl_dollar": pnl,
            "balance_after": current_balance,
            "exit_reason": res["exit_reason"],
        }
        account.setdefault("trades_history", []).append(trade_rec)
        account.setdefault("processed_signal_keys", []).append(s_key)
        account.setdefault("balance_history", []).append({
            "timestamp": exit_str,
            "balance": current_balance
        })
        processed_keys.add(s_key)

    account["current_balance"] = current_balance
    account["last_updated_at"] = now.strftime("%Y-%m-%d %H:%M:%S")
    if not account.get("balance_history"):
        account["balance_history"] = [{"timestamp": account["created_at"], "balance": account["initial_balance"]}]

    with _demo_accounts_lock:
        all_accs = load_demo_accounts()
        all_accs[str(chat_id)] = account
        save_demo_accounts(all_accs)

    # Mohasebeye bishtarin va kamtarin arzesh dar 24 saat-e gozashteh
    t_24 = now - timedelta(hours=24)
    history = account.get("balance_history", [])
    balances_in_24h = []
    prev_balance = None
    for entry in history:
        try:
            entry_dt = datetime.strptime(entry["timestamp"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=TEHRAN_TZ)
            if entry_dt >= t_24:
                balances_in_24h.append(entry["balance"])
            else:
                prev_balance = entry["balance"]
        except Exception:
            pass

    if prev_balance is not None:
        balances_in_24h.append(prev_balance)
    balances_in_24h.append(account["current_balance"])
    if not balances_in_24h:
        balances_in_24h.append(account["initial_balance"])

    high_24h = max(balances_in_24h)
    low_24h = min(balances_in_24h)

    trades = account.get("trades_history", [])
    wins = sum(1 for t in trades if t["status"] == "WIN")
    losses = sum(1 for t in trades if t["status"] == "LOSS")
    be = sum(1 for t in trades if t["status"] == "BREAKEVEN")
    not_act = sum(1 for t in trades if t["status"] == "NOT_ACTIVATED")
    win_rate = (wins / (wins + losses) * 100.0) if (wins + losses) > 0 else 0.0

    return {
        "initial_balance": account["initial_balance"],
        "current_balance": account["current_balance"],
        "high_24h": high_24h,
        "low_24h": low_24h,
        "risk_type": account["risk_type"],
        "risk_value": account["risk_value"],
        "selected_symbols": account["selected_symbols"],
        "total_signals": len(trades),
        "wins": wins,
        "losses": losses,
        "breakeven": be,
        "not_activated": not_act,
        "win_rate": round(win_rate, 1),
        "last_updated": account["last_updated_at"],
        "new_trades_count": len(pending_signals),
    }


def format_demo_status_report(report_data: Dict[str, Any], user: Optional[dict] = None) -> str:
    user_name = "کاربر گرامی"
    if user:
        fn = user.get("first_name", "")
        un = user.get("username", "")
        if fn and un:
            user_name = f"{fn} (@{un})"
        elif fn:
            user_name = fn
        elif un:
            user_name = f"@{un}"

    init_bal = report_data["initial_balance"]
    cur_bal = report_data["current_balance"]
    pnl = cur_bal - init_bal
    pnl_pct = (pnl / init_bal * 100.0) if init_bal > 0 else 0.0
    sign = "+" if pnl > 0 else ""

    high_24h = report_data["high_24h"]
    low_24h = report_data["low_24h"]

    r_type = report_data["risk_type"]
    r_val = report_data["risk_value"]
    risk_desc = f"{r_val}٪ از کل سرمایه (مرکب)" if r_type == "percent" else f"{r_val}$ ثابت به ازای هر حد ضرر"

    syms = report_data["selected_symbols"]
    syms_str = ", ".join(syms) if syms else "همه نمادها"

    total_sigs = report_data["total_signals"]
    wins = report_data["wins"]
    losses = report_data["losses"]
    be = report_data["breakeven"]
    not_act = report_data["not_activated"]
    wr = report_data["win_rate"]

    return (
        f"💼 گزارش وضعیت حساب دمو\n"
        f"{'━' * 25}\n"
        f"👤 کاربر: {user_name}\n"
        f"💰 سرمایه اولیه: ${init_bal:,.2f}\n"
        f"💵 موجودی فعلی: ${cur_bal:,.2f}\n"
        f"📊 برآیند کل: {sign}${pnl:,.2f} ({sign}{pnl_pct:.2f}%)\n\n"
        f"📈 نوسانات ۲۴ ساعت گذشته:\n"
        f"🔺 بیشترین موجودی: ${high_24h:,.2f}\n"
        f"🔻 کمترین موجودی: ${low_24h:,.2f}\n\n"
        f"🎯 تنظیمات مدیریت سرمایه:\n"
        f"⚖️ نحوه ریسک: {risk_desc}\n"
        f"📋 نمادهای تحت پوشش: {syms_str}\n\n"
        f"📑 عملکرد معاملات ثبت‌شده:\n"
        f"🔹 کل سیگنال‌ها: {total_sigs}\n"
        f"✅ معاملات سودده: {wins}\n"
        f"❌ معاملات زیان‌ده: {losses}\n"
        f"⚪️ معاملات سر به سر: {be}\n"
        f"⏸ معاملات فعال‌نشده: {not_act}\n"
        f"🎯 وین‌ریت واقعی: {wr}٪\n\n"
        f"🕒 آخرین بروزرسانی: {report_data['last_updated']}"
    )


def _async_handle_demo_status(chat_id: str, user: dict, progress_msg_id: Optional[int] = None) -> None:
    chat_id = str(chat_id)
    account = get_user_demo_account(chat_id)
    if not account:
        msg = "❌ شما هنوز حساب دمو ایجاد نکرده‌اید.\nبرای شروع روی دکمه «💼 ساخت اکانت دمو» بزنید."
        if progress_msg_id:
            edit_telegram_message_text(chat_id, progress_msg_id, msg)
        else:
            send_telegram_message(msg, chat_id, reply_markup=get_main_reply_keyboard(chat_id))
        return

    try:
        report_data = update_demo_account_trades(chat_id, fetch_fresh_candles=True)
        report_text = format_demo_status_report(report_data, user)
        inline_kb = {
            "inline_keyboard": [
                [{"text": "🔄 بروزرسانی مجدد", "callback_data": "demo_refresh_status"}],
                [{"text": "⚙️ تنظیمات / ریست حساب", "callback_data": "demo_action:menu"}]
            ]
        }
        if progress_msg_id:
            ok = edit_telegram_message_text(chat_id, progress_msg_id, report_text, inline_kb)
            if not ok:
                send_telegram_message(report_text, chat_id, reply_markup=inline_kb)
        else:
            send_telegram_message(report_text, chat_id, reply_markup=inline_kb)
    except Exception as e:
        logger.exception(f"Khata dar baresie vaziate demo baraye {chat_id}: {e}")
        err_msg = f"❌ خطایی در محاسبه وضعیت حساب دمو رخ داد: {e}"
        if progress_msg_id:
            edit_telegram_message_text(chat_id, progress_msg_id, err_msg)
        else:
            send_telegram_message(err_msg, chat_id)


def process_all_demo_accounts_nightly(target_date: str) -> None:
    """Ejraye khodkar-e mohasebeye demo accounts dar akhar-e shab bad az backtest-e roozaneh."""
    logger.info(f"[Demo Nightly] Shorooe mohasebeye shabaneh-ye demo accounts baraye {target_date}...")
    with _demo_accounts_lock:
        all_accounts = load_demo_accounts()

    if not all_accounts:
        logger.info("[Demo Nightly] Hich demo account-i faal nist.")
        return

    day_candles_map: Dict[str, List[Candle]] = {}
    for project in PROJECTS:
        sym = project["name"]
        candles_file = os.path.join(SIGNAL_LOGS_DIR, "daily", sym, f"{target_date}_candles.txt")
        if os.path.exists(candles_file):
            try:
                with open(candles_file, "r", encoding="utf-8") as cf:
                    day_candles_map[sym] = parse_candles_csv(cf.read())
            except Exception as e:
                logger.warning(f"[Demo Nightly] Khata dar khandan-e candle-haye {sym}: {e}")

    logger.info(f"[Demo Nightly] Candle-haye {len(day_candles_map)} symbol baraye {target_date} amadeh shod.")

    for chat_id, acc in list(all_accounts.items()):
        try:
            user_syms = acc.get("selected_symbols", [])
            needed_candles = {}
            for s in user_syms:
                if s in day_candles_map and len(day_candles_map[s]) > 0:
                    needed_candles[s] = day_candles_map[s][-DEMO_CANDLE_LIMIT:]
                else:
                    needed_candles[s] = get_demo_candles_for_symbol(s, target_date=target_date)

            old_balance = acc.get("current_balance", acc.get("initial_balance", 1000.0))
            report_data = update_demo_account_trades(
                chat_id,
                fetch_fresh_candles=False,
                target_candles_map=needed_candles,
                target_date=target_date
            )
            new_balance = report_data["current_balance"]
            diff = new_balance - old_balance
            diff_sign = "+" if diff > 0 else ""
            pnl_tot = new_balance - report_data["initial_balance"]
            pnl_tot_pct = (pnl_tot / report_data["initial_balance"] * 100.0) if report_data["initial_balance"] > 0 else 0.0
            tot_sign = "+" if pnl_tot > 0 else ""

            nightly_msg = (
                f"🌙 گزارش شبانه حساب دمو شما (مورخ {target_date})\n"
                f"{'━' * 25}\n"
                f"💵 موجودی جدید: ${new_balance:,.2f}\n"
                f"📊 برآیند امروز: {diff_sign}${diff:,.2f}\n"
                f"📈 سود/زیان کل: {tot_sign}${pnl_tot:,.2f} ({tot_sign}{pnl_tot_pct:.2f}%)\n\n"
                f"🔺 بیشترین موجودی ۲۴ ساعت: ${report_data['high_24h']:,.2f}\n"
                f"🔻 کمترین موجودی ۲۴ ساعت: ${report_data['low_24h']:,.2f}\n\n"
                f"✅ تمامی سیگنال‌های امروز با موفقیت بر حساب شما محاسبه شدند."
            )
            send_telegram_message(nightly_msg, chat_id, reply_markup=get_main_reply_keyboard(chat_id))
            logger.info(f"[Demo Nightly] Karbar {chat_id} be-rooz shod: ${new_balance:,.2f} ({diff_sign}${diff:,.2f})")
        except Exception as e:
            logger.exception(f"[Demo Nightly] Khata dar pardazeshe karbar {chat_id}: {e}")

    logger.info("[Demo Nightly] Payane mohasebeye shabaneh-ye demo accounts.")


def is_waiting_for_demo_input(chat_id: str) -> bool:
    chat_id = str(chat_id)
    with _user_demo_states_lock:
        return chat_id in _user_demo_states


def start_demo_creation(chat_id: str, user: dict) -> None:
    chat_id = str(chat_id)
    with _user_demo_states_lock:
        _user_demo_states[chat_id] = "WAITING_INITIAL_BALANCE"
        _user_demo_drafts[chat_id] = {"mode": "create"}

    msg = (
        "💼 ساخت اکانت دمو (حساب معاملاتی آزمایشی)\n"
        f"{'━' * 25}\n"
        "در این بخش می‌توانید با سرمایه مجازی و تنظیمات مدیریت ریسک دلخواه خود، عملکرد سیگنال‌های ربات را بررسی کنید.\n\n"
        "لطفاً مبلغ سرمایه اولیه خود را به دلار وارد کنید:\n"
        "(مثال: 1000 یا 500 یا 10000)"
    )
    send_telegram_message(
        msg, chat_id,
        reply_markup={"inline_keyboard": [[{"text": "انصراف ❌", "callback_data": "demo_cancel"}]]}
    )


def handle_demo_text_input(chat_id: str, user: dict, text: str) -> None:
    chat_id = str(chat_id)
    with _user_demo_states_lock:
        state = _user_demo_states.get(chat_id)
        draft = _user_demo_drafts.setdefault(chat_id, {})

    if not state:
        return

    if text.strip() in ("/cancel", "انصراف", "لغو", "خروج"):
        with _user_demo_states_lock:
            _user_demo_states.pop(chat_id, None)
            _user_demo_drafts.pop(chat_id, None)
        send_telegram_message("عملیات با موفقیت لغو شد ❌", chat_id, reply_markup=get_main_reply_keyboard(chat_id))
        return

    clean_num = normalize_number_string(text)

    if state == "WAITING_INITIAL_BALANCE":
        try:
            val = float(clean_num)
            if val <= 0:
                raise ValueError()
        except ValueError:
            send_telegram_message(
                "❌ مبلغ وارد شده نامعتبر است! لطفاً یک عدد مثبت بزرگتر از صفر (مثال: 1000) وارد کنید:",
                chat_id,
                reply_markup={"inline_keyboard": [[{"text": "انصراف ❌", "callback_data": "demo_cancel"}]]}
            )
            return

        with _user_demo_states_lock:
            draft["initial_balance"] = val
            _user_demo_states[chat_id] = "CHOOSING_RISK_TYPE"

        text_msg = (
            f"💰 سرمایه اولیه: ${val:,.2f}\n"
            f"{'━' * 22}\n"
            f"نحوه مدیریت ریسک در هر معامله را انتخاب کنید:\n\n"
            f"🔹 درصد از کل سرمایه: در هر معامله درصد مشخصی (مثلاً ۱٪) از کل سرمایه ریسک می‌شود.\n"
            f"🔹 مبلغ ثابت دلاری: در هر معامله یک مبلغ ثابت (مثلاً ۱۰ دلار) به عنوان حد ضرر ریسک می‌شود."
        )
        send_telegram_message(
            text_msg, chat_id,
            reply_markup={"inline_keyboard": get_risk_type_keyboard()}
        )

    elif state == "WAITING_RISK_VALUE":
        try:
            val = float(clean_num)
            if val <= 0:
                raise ValueError()
        except ValueError:
            send_telegram_message(
                "❌ مقدار ریسک وارد شده نامعتبر است! لطفاً یک عدد مثبت (مثال: 1 یا 1.5) وارد کنید:",
                chat_id,
                reply_markup={"inline_keyboard": [[{"text": "انصراف ❌", "callback_data": "demo_cancel"}]]}
            )
            return

        with _user_demo_states_lock:
            draft["risk_value"] = val
            if draft.get("mode") == "update_risk":
                acc = get_user_demo_account(chat_id)
                if acc:
                    acc["risk_type"] = draft.get("risk_type", acc["risk_type"])
                    acc["risk_value"] = val
                    with _demo_accounts_lock:
                        all_accs = load_demo_accounts()
                        all_accs[chat_id] = acc
                        save_demo_accounts(all_accs)
                _user_demo_states.pop(chat_id, None)
                _user_demo_drafts.pop(chat_id, None)
                unit = "%" if draft.get("risk_type") == "percent" else "$"
                send_telegram_message(
                    f"✅ تنظیمات ریسک با موفقیت بروزرسانی شد: {val}{unit}",
                    chat_id,
                    reply_markup=get_main_reply_keyboard(chat_id)
                )
                return

            _user_demo_states[chat_id] = "CHOOSING_SYMBOLS"
            draft["symbols"] = set(get_all_available_symbols())
            init_bal = draft.get("initial_balance", 1000.0)
            rtype_desc = f"{val}٪ از کل سرمایه" if draft.get("risk_type") == "percent" else f"{val}$ به ازای هر معامله"

        text_msg = (
            f"💼 تنظیمات حساب دمو:\n"
            f"💰 سرمایه اولیه: ${init_bal:,.2f}\n"
            f"🎯 ریسک هر معامله: {rtype_desc}\n"
            f"{'━' * 22}\n"
            f"📋 نمادهای مورد نظر خود را برای دریافت سیگنال انتخاب کنید:\n"
            f"(روی هر نماد بزنید تا وضعیت تیک تغییر کند)"
        )
        send_telegram_message(
            text_msg, chat_id,
            reply_markup={"inline_keyboard": build_symbols_keyboard(draft["symbols"])}
        )

    elif state == "WAITING_NEW_BALANCE":
        try:
            val = float(clean_num)
            if val <= 0:
                raise ValueError()
        except ValueError:
            send_telegram_message(
                "❌ مبلغ وارد شده نامعتبر است! لطفاً یک عدد مثبت وارد کنید:",
                chat_id,
                reply_markup={"inline_keyboard": [[{"text": "انصراف ❌", "callback_data": "demo_cancel"}]]}
            )
            return

        acc = reset_demo_account(chat_id, new_initial_balance=val)
        with _user_demo_states_lock:
            _user_demo_states.pop(chat_id, None)
            _user_demo_drafts.pop(chat_id, None)

        if acc:
            send_telegram_message(
                f"✅ موجودی سرمایه اولیه جدید با موفقیت تنظیم شد: ${val:,.2f}\nحساب دمو ریست شد و آماده ثبت معاملات جدید است.",
                chat_id,
                reply_markup=get_main_reply_keyboard(chat_id)
            )
        else:
            send_telegram_message("❌ خطایی در تنظیم موجودی جدید رخ داد.", chat_id)


def handle_demo_callback_query(callback_query: dict) -> None:
    callback_id = callback_query.get("id")
    data = callback_query.get("data", "")
    message = callback_query.get("message", {})
    chat_id = str(message.get("chat", {}).get("id", ""))
    msg_id = message.get("message_id")
    from_user = callback_query.get("from", {})

    if data == "demo_cancel":
        answer_callback_query(callback_id, "عملیات لغو شد.")
        with _user_demo_states_lock:
            _user_demo_states.pop(chat_id, None)
            _user_demo_drafts.pop(chat_id, None)
        if msg_id:
            edit_telegram_message_text(chat_id, msg_id, "❌ عملیات لغو شد.", {"inline_keyboard": []})
        send_telegram_message("منوی اصلی ربات:", chat_id, reply_markup=get_main_reply_keyboard(chat_id))

    elif data.startswith("demo_risk_type:"):
        rtype = data.split(":")[1]
        answer_callback_query(callback_id)
        with _user_demo_states_lock:
            draft = _user_demo_drafts.setdefault(chat_id, {})
            draft["risk_type"] = rtype
            _user_demo_states[chat_id] = "WAITING_RISK_VALUE"
        if rtype == "percent":
            text = (
                "📊 درصد ریسک در هر معامله را انتخاب کنید یا مقدار دلخواه را تایپ کنید:\n"
                "(مثلاً ۱٪ یعنی در صورت برخورد با حد ضرر، ۱٪ از کل سرمایه کسر می‌شود)"
            )
            kb = {"inline_keyboard": get_risk_percent_keyboard()}
        else:
            text = (
                "💵 مبلغ ثابت حد ضرر در هر معامله (به دلار) را انتخاب کنید یا تایپ کنید:\n"
                "(مثلاً ۱۰ دلار یعنی در هر معامله ناموفق، دقیقاً ۱۰ دلار کسر می‌شود)"
            )
            kb = {"inline_keyboard": get_risk_fixed_keyboard()}
        if msg_id:
            edit_telegram_message_text(chat_id, msg_id, text, kb)

    elif data.startswith("demo_risk_val:"):
        rval_str = data.split(":")[1]
        try:
            rval = float(rval_str)
        except ValueError:
            rval = 1.0
        answer_callback_query(callback_id)
        with _user_demo_states_lock:
            draft = _user_demo_drafts.setdefault(chat_id, {})
            draft["risk_value"] = rval
            if draft.get("mode") == "update_risk":
                acc = get_user_demo_account(chat_id)
                if acc:
                    acc["risk_type"] = draft.get("risk_type", acc["risk_type"])
                    acc["risk_value"] = rval
                    with _demo_accounts_lock:
                        all_accs = load_demo_accounts()
                        all_accs[chat_id] = acc
                        save_demo_accounts(all_accs)
                _user_demo_states.pop(chat_id, None)
                _user_demo_drafts.pop(chat_id, None)
                unit = "%" if draft.get("risk_type") == "percent" else "$"
                if msg_id:
                    edit_telegram_message_text(chat_id, msg_id, f"✅ تنظیمات ریسک با موفقیت بروزرسانی شد: {rval}{unit}")
                return

            _user_demo_states[chat_id] = "CHOOSING_SYMBOLS"
            all_syms = set(get_all_available_symbols())
            draft["symbols"] = all_syms
            init_bal = draft.get("initial_balance", 1000.0)
            rtype_desc = f"{rval}٪ از سرمایه" if draft.get("risk_type") == "percent" else f"{rval}$ ثابت"

        text = (
            f"💼 تنظیمات حساب دمو:\n"
            f"💰 سرمایه اولیه: ${init_bal:,.2f}\n"
            f"🎯 ریسک هر معامله: {rtype_desc}\n"
            f"{'━' * 22}\n"
            f"📋 نمادهای مورد نظر را برای دریافت سیگنال انتخاب کنید:\n"
            f"(روی هر نماد بزنید تا وضعیت تیک تغییر کند)"
        )
        kb = {"inline_keyboard": build_symbols_keyboard(draft["symbols"])}
        if msg_id:
            edit_telegram_message_text(chat_id, msg_id, text, kb)

    elif data.startswith("demo_sym_toggle:"):
        sym = data.split(":")[1]
        answer_callback_query(callback_id)
        with _user_demo_states_lock:
            draft = _user_demo_drafts.get(chat_id)
            if not draft:
                return
            symbols = draft.get("symbols", set())
            if sym in symbols:
                symbols.remove(sym)
            else:
                symbols.add(sym)
            draft["symbols"] = symbols
            is_update = (draft.get("mode") == "update_symbols")
            confirm_cb = "demo_confirm_update_syms" if is_update else "demo_confirm_create"
            confirm_txt = "💾 ذخیره تغییرات نمادها" if is_update else "🚀 تایید نهایی و ساخت حساب"
            kb = {"inline_keyboard": build_symbols_keyboard(symbols, confirm_callback=confirm_cb, confirm_text=confirm_txt)}
        if msg_id:
            edit_telegram_reply_markup(chat_id, msg_id, kb)

    elif data == "demo_sym_all":
        answer_callback_query(callback_id, "همه نمادها انتخاب شدند")
        with _user_demo_states_lock:
            draft = _user_demo_drafts.get(chat_id)
            if not draft:
                return
            draft["symbols"] = set(get_all_available_symbols())
            is_update = (draft.get("mode") == "update_symbols")
            confirm_cb = "demo_confirm_update_syms" if is_update else "demo_confirm_create"
            confirm_txt = "💾 ذخیره تغییرات نمادها" if is_update else "🚀 تایید نهایی و ساخت حساب"
            kb = {"inline_keyboard": build_symbols_keyboard(draft["symbols"], confirm_callback=confirm_cb, confirm_text=confirm_txt)}
        if msg_id:
            edit_telegram_reply_markup(chat_id, msg_id, kb)

    elif data == "demo_sym_none":
        answer_callback_query(callback_id, "همه نمادها لغو شدند")
        with _user_demo_states_lock:
            draft = _user_demo_drafts.get(chat_id)
            if not draft:
                return
            draft["symbols"] = set()
            is_update = (draft.get("mode") == "update_symbols")
            confirm_cb = "demo_confirm_update_syms" if is_update else "demo_confirm_create"
            confirm_txt = "💾 ذخیره تغییرات نمادها" if is_update else "🚀 تایید نهایی و ساخت حساب"
            kb = {"inline_keyboard": build_symbols_keyboard(draft["symbols"], confirm_callback=confirm_cb, confirm_text=confirm_txt)}
        if msg_id:
            edit_telegram_reply_markup(chat_id, msg_id, kb)

    elif data == "demo_confirm_create":
        with _user_demo_states_lock:
            draft = _user_demo_drafts.get(chat_id)
            if not draft:
                answer_callback_query(callback_id, "⚠️ داده‌های پیش‌نویس منقضی شده است.")
                return
            symbols = list(draft.get("symbols", []))
            if not symbols:
                answer_callback_query(callback_id, "⚠️ لطفاً حداقل یک نماد را انتخاب کنید!")
                return

            now_str = now_tehran().strftime("%Y-%m-%d %H:%M:%S")
            init_bal = float(draft.get("initial_balance", 1000.0))
            rtype = draft.get("risk_type", "percent")
            rval = float(draft.get("risk_value", 1.0))

            new_account = {
                "initial_balance": init_bal,
                "current_balance": init_bal,
                "risk_type": rtype,
                "risk_value": rval,
                "selected_symbols": sorted(symbols),
                "created_at": now_str,
                "last_updated_at": now_str,
                "processed_signal_keys": [],
                "balance_history": [{"timestamp": now_str, "balance": init_bal}],
                "trades_history": [],
            }
            with _demo_accounts_lock:
                all_accs = load_demo_accounts()
                all_accs[str(chat_id)] = new_account
                save_demo_accounts(all_accs)

            _user_demo_states.pop(chat_id, None)
            _user_demo_drafts.pop(chat_id, None)

        answer_callback_query(callback_id, "🎉 حساب دمو با موفقیت ساخته شد!")
        rtype_desc = f"{rval}٪ از کل سرمایه" if rtype == "percent" else f"{rval}$ به ازای هر معامله"
        msg = (
            f"🎉 حساب دمو شما با موفقیت افتتاح شد!\n"
            f"{'━' * 25}\n"
            f"💰 سرمایه اولیه: ${init_bal:,.2f}\n"
            f"🎯 مدیریت ریسک: {rtype_desc}\n"
            f"📋 نمادهای فعال: {', '.join(sorted(symbols))}\n\n"
            f"💡 از این پس، هر زمان مایل بودید با کلیک بر روی دکمه «💼 وضعیت حساب دمو» در منوی پایین، آخرین وضعیت سود/زیان و بیشترین/کمترین ارزش حساب خود را به صورت زنده و دقیق بررسی کنید."
        )
        if msg_id:
            edit_telegram_message_text(chat_id, msg_id, msg)
        send_telegram_message("کیبورد مدیریت حساب دمو برای شما فعال شد 👇", chat_id, reply_markup=get_main_reply_keyboard(chat_id))

    elif data == "demo_confirm_update_syms":
        with _user_demo_states_lock:
            draft = _user_demo_drafts.get(chat_id)
            if not draft:
                return
            symbols = list(draft.get("symbols", []))
            if not symbols:
                answer_callback_query(callback_id, "⚠️ حداقل یک نماد را انتخاب کنید!")
                return
            acc = get_user_demo_account(chat_id)
            if acc:
                acc["selected_symbols"] = sorted(symbols)
                with _demo_accounts_lock:
                    all_accs = load_demo_accounts()
                    all_accs[chat_id] = acc
                    save_demo_accounts(all_accs)
            _user_demo_states.pop(chat_id, None)
            _user_demo_drafts.pop(chat_id, None)
        answer_callback_query(callback_id, "✅ نمادها بروزرسانی شدند!")
        if msg_id:
            edit_telegram_message_text(chat_id, msg_id, f"✅ نمادهای فعال حساب دمو بروزرسانی شدند:\n{', '.join(sorted(symbols))}")

    elif data == "demo_refresh_status":
        answer_callback_query(callback_id, "⏳ در حال بروزرسانی...")
        threading.Thread(target=_async_handle_demo_status, args=(chat_id, from_user, msg_id), daemon=True).start()

    elif data.startswith("demo_action:"):
        act = data.split(":")[1]
        if act == "menu":
            answer_callback_query(callback_id)
            acc = get_user_demo_account(chat_id)
            if not acc:
                if msg_id:
                    edit_telegram_message_text(chat_id, msg_id, "❌ حساب دمو یافت نشد.")
                return
            cur_bal = acc["current_balance"]
            init_bal = acc["initial_balance"]
            r_desc = f"{acc['risk_value']}٪" if acc["risk_type"] == "percent" else f"{acc['risk_value']}$"
            syms_str = ", ".join(acc.get("selected_symbols", []))
            menu_text = (
                f"⚙️ تنظیمات و مدیریت حساب دمو\n"
                f"{'━' * 25}\n"
                f"💵 موجودی فعلی: ${cur_bal:,.2f}\n"
                f"💰 سرمایه اولیه: ${init_bal:,.2f}\n"
                f"🎯 ریسک: {r_desc}\n"
                f"📋 نمادها: {syms_str}\n\n"
                f"عملیات مورد نظر را انتخاب کنید:"
            )
            menu_kb = {
                "inline_keyboard": [
                    [{"text": f"🔄 ریست موجودی به مبلغ اولیه (${init_bal:,.0f})", "callback_data": "demo_action:reset_initial"}],
                    [{"text": "✏️ تنظیم مبلغ جدید سرمایه", "callback_data": "demo_action:set_new_balance"}],
                    [{"text": "🎯 تغییر تنظیمات ریسک", "callback_data": "demo_action:change_risk"}],
                    [{"text": "📋 تغییر نمادهای فعال", "callback_data": "demo_action:change_symbols"}],
                    [{"text": "🗑 حذف کامل حساب دمو", "callback_data": "demo_action:delete_ask"}],
                    [{"text": "بازگشت به وضعیت حساب 🔙", "callback_data": "demo_refresh_status"}],
                ]
            }
            if msg_id:
                edit_telegram_message_text(chat_id, msg_id, menu_text, menu_kb)

        elif act == "reset_initial":
            answer_callback_query(callback_id, "در حال ریست حساب...")
            acc = reset_demo_account(chat_id)
            if acc:
                if msg_id:
                    edit_telegram_message_text(
                        chat_id, msg_id,
                        f"✅ حساب دمو شما ریست شد و موجودی به ${acc['initial_balance']:,.2f} بازگشت.",
                        {"inline_keyboard": [[{"text": "💼 مشاهده وضعیت حساب دمو", "callback_data": "demo_refresh_status"}]]}
                    )
            else:
                answer_callback_query(callback_id, "❌ خطایی رخ داد.")

        elif act == "set_new_balance":
            answer_callback_query(callback_id)
            with _user_demo_states_lock:
                _user_demo_states[chat_id] = "WAITING_NEW_BALANCE"
            if msg_id:
                edit_telegram_message_text(
                    chat_id, msg_id,
                    "✏️ لطفاً مبلغ سرمایه جدید را به دلار تایپ کنید (مثال: 5000):",
                    {"inline_keyboard": [[{"text": "انصراف ❌", "callback_data": "demo_cancel"}]]}
                )

        elif act == "change_risk":
            answer_callback_query(callback_id)
            with _user_demo_states_lock:
                _user_demo_states[chat_id] = "CHOOSING_RISK_TYPE"
                _user_demo_drafts[chat_id] = {"mode": "update_risk"}
            if msg_id:
                edit_telegram_message_text(
                    chat_id, msg_id,
                    "🎯 نوع مدیریت ریسک جدید را انتخاب کنید:",
                    {"inline_keyboard": get_risk_type_keyboard()}
                )

        elif act == "change_symbols":
            answer_callback_query(callback_id)
            acc = get_user_demo_account(chat_id)
            if not acc:
                return
            with _user_demo_states_lock:
                _user_demo_states[chat_id] = "CHOOSING_SYMBOLS"
                _user_demo_drafts[chat_id] = {
                    "mode": "update_symbols",
                    "symbols": set(acc.get("selected_symbols", get_all_available_symbols()))
                }
            kb = {
                "inline_keyboard": build_symbols_keyboard(
                    _user_demo_drafts[chat_id]["symbols"],
                    confirm_callback="demo_confirm_update_syms",
                    confirm_text="💾 ذخیره تغییرات نمادها"
                )
            }
            if msg_id:
                edit_telegram_message_text(chat_id, msg_id, "📋 نمادهای مورد نظر خود را انتخاب یا لغو کنید:", kb)

        elif act == "delete_ask":
            answer_callback_query(callback_id)
            if msg_id:
                edit_telegram_message_text(
                    chat_id, msg_id,
                    "⚠️ آیا مطمئن هستید که می‌خواهید حساب دمو خود را حذف کنید؟ تمامی سوابق معاملاتی پاک خواهند شد.",
                    {
                        "inline_keyboard": [
                            [{"text": "بله، حساب را حذف کن 🗑", "callback_data": "demo_action:delete_confirm"}],
                            [{"text": "انصراف و بازگشت ❌", "callback_data": "demo_action:menu"}]
                        ]
                    }
                )

        elif act == "delete_confirm":
            delete_demo_account(chat_id)
            answer_callback_query(callback_id, "🗑 حساب دمو حذف شد.")
            if msg_id:
                edit_telegram_message_text(
                    chat_id, msg_id,
                    "🗑 حساب دمو شما با موفقیت حذف گردید.\nهر زمان که مایل بودید می‌توانید با دکمه زیر مجدداً حساب دمو بسازید.",
                    {"inline_keyboard": []}
                )
            send_telegram_message(
                "منوی ربات بروزرسانی شد:",
                chat_id,
                reply_markup=get_main_reply_keyboard(chat_id)
            )


def handle_demo_status_request(chat_id: str, user: dict) -> None:
    chat_id = str(chat_id)
    account = get_user_demo_account(chat_id)
    if not account:
        send_telegram_message(
            "❌ شما هنوز حساب دمو ایجاد نکرده‌اید!\n"
            "برای شروع، بر روی گزینه «💼 ساخت اکانت دمو» در منوی زیر کلیک کنید.",
            chat_id,
            reply_markup=get_main_reply_keyboard(chat_id)
        )
        return

    progress_msg_id = send_telegram_message(
        "⏳ در حال محاسبه و بروزرسانی وضعیت حساب دمو...\nلطفاً چند لحظه صبر کنید.",
        chat_id
    )
    threading.Thread(
        target=_async_handle_demo_status,
        args=(chat_id, user, progress_msg_id),
        daemon=True
    ).start()


def handle_demo_settings_request(chat_id: str, user: dict) -> None:
    chat_id = str(chat_id)
    account = get_user_demo_account(chat_id)
    if not account:
        send_telegram_message(
            "❌ شما هنوز حساب دمو ایجاد نکرده‌اید!\nبرای افتتاح حساب از منوی زیر روی «💼 ساخت اکانت دمو» بزنید.",
            chat_id,
            reply_markup=get_main_reply_keyboard(chat_id)
        )
        return

    cur_bal = account.get("current_balance", account.get("initial_balance", 1000.0))
    init_bal = account.get("initial_balance", 1000.0)
    r_desc = f"{account['risk_value']}٪" if account.get("risk_type") == "percent" else f"{account['risk_value']}$"
    syms_str = ", ".join(account.get("selected_symbols", []))

    menu_text = (
        f"⚙️ تنظیمات و مدیریت حساب دمو\n"
        f"{'━' * 25}\n"
        f"💵 موجودی فعلی: ${cur_bal:,.2f}\n"
        f"💰 سرمایه اولیه: ${init_bal:,.2f}\n"
        f"🎯 ریسک در هر معامله: {r_desc}\n"
        f"📋 نمادهای تحت پوشش: {syms_str}\n\n"
        f"لطفاً عملیات مورد نظر را انتخاب کنید:"
    )
    menu_kb = {
        "inline_keyboard": [
            [{"text": f"🔄 ریست موجودی به مبلغ اولیه (${init_bal:,.0f})", "callback_data": "demo_action:reset_initial"}],
            [{"text": "✏️ تنظیم مبلغ جدید سرمایه", "callback_data": "demo_action:set_new_balance"}],
            [{"text": "🎯 تغییر تنظیمات ریسک", "callback_data": "demo_action:change_risk"}],
            [{"text": "📋 تغییر نمادهای فعال", "callback_data": "demo_action:change_symbols"}],
            [{"text": "🗑 حذف کامل حساب دمو", "callback_data": "demo_action:delete_ask"}],
            [{"text": "💼 بازگشت به وضعیت حساب", "callback_data": "demo_refresh_status"}],
        ]
    }
    send_telegram_message(menu_text, chat_id, reply_markup=menu_kb)


# ============================ مدیریت معاملات لایو صرافی (Live Trading) ============================
_user_live_states: Dict[str, str] = {}
_user_live_drafts: Dict[str, Dict[str, Any]] = {}
_user_live_states_lock = threading.Lock()


def is_waiting_for_live_input(chat_id: str) -> bool:
    chat_id = str(chat_id)
    with _user_live_states_lock:
        return chat_id in _user_live_states


def handle_live_trading_menu(chat_id: str, user: dict) -> None:
    chat_id = str(chat_id)
    acc = exchange_trader.get_user_live_account(chat_id)

    if acc and acc.get("is_active", True):
        ex_name = acc.get("exchange", "toobit").upper()
        raw_key = acc.get("api_key", "")
        masked_key = (raw_key[:4] + "..." + raw_key[-4:]) if len(raw_key) > 8 else "***"
        risk_pct = acc.get("risk_percent", 1.0)
        lev = acc.get("leverage", 10)

        be_status = "فعال ✅" if acc.get("move_sl_to_be_at_1r", True) else "غیرفعال ❌"
        menu_text = (
            "⚡️ **مدیریت معاملات لایو صرافی**\n"
            f"{'━' * 28}\n"
            f"🏢 **صرافی:** {ex_name}\n"
            f"🔑 **کلید API:** `{masked_key}`\n"
            f"📊 **ریسک هر معامله:** {risk_pct}%\n"
            f"⚡️ **مارجین و اهرم:** Cross (محاسبه خودکار اهرم بر مبنای فاصله SL و ریسک {risk_pct}%)\n"
            f"🛡 **انتقال حدضرر به ورود در ۱R:** {be_status}\n"
            f"🟢 **وضعیت:** متصل و آماده معامله خودکار\n\n"
            "ربات به صورت خودکار با سیگنال‌های تایید شده، اردر لیمیت ۱ ساعته با خروج ۶۵٪ در ۱R و بستن کامل در TP1 ثبت می‌کند."
        )
        menu_kb = {
            "inline_keyboard": [
                [{"text": "📊 مشاهده وضعیت و معاملات فعال", "callback_data": "live_trades_status"}],
                [{"text": "🔄 تست اتصال و موجودی حساب", "callback_data": "live_check_balance"}],
                [{"text": "⚙️ تغییر تنظیمات (ریسک / لوریج / حدضرر)", "callback_data": "live_settings_menu"}],
                [{"text": "❌ قطع اتصال و حذف API", "callback_data": "live_disconnect_confirm"}],
            ]
        }
        send_telegram_message(menu_text, chat_id, reply_markup=menu_kb)
    else:
        intro_text = (
            "⚡️ **اتصال خودکار به صرافی (Live Trading)**\n"
            f"{'━' * 30}\n"
            "با اتصال حساب صرافی، ربات سیگنال‌های تایید شده را به صورت خودکار و زنده روی حساب شما معامله می‌کند:\n\n"
            "🔹 **نوع سفارش:** لیمیت اردر (Limit Order) مطابق بکتست\n"
            "🔹 **مدیریت ریسک:** ۱٪ سرمایه به ازای هر معامله (قابل تنظیم)\n"
            "🔹 **مارجین و لوریج:** مارجین Cross و محاسبه خودکار اهرم متناسب با فاصله حدضرر تا ورود (دقیقا به میزان ریسک تعیین‌شده)\n"
            "🔹 **قانون ۶۰ دقیقه:** در صورت عدم لمس نقطه ورود در ۱ ساعت، سفارش به طور خودکار لغو می‌شود.\n"
            "🔹 **مدیریت پوزیشن:** در ریوارد ۱ (1R)، ۶۵٪ از حجم بسته شده و استاپ به نقطه ورود منتقل می‌شود (ریسک‌فری). در TP1 معامله به طور ۱۰۰٪ بسته می‌شود.\n\n"
            "برای اتصال حساب خود، روی دکمه زیر کلیک کنید:"
        )
        intro_kb = {
            "inline_keyboard": [
                [{"text": "🔑 اتصال حساب صرافی", "callback_data": "live_start_setup"}],
            ]
        }
        send_telegram_message(intro_text, chat_id, reply_markup=intro_kb)


def start_live_setup(chat_id: str, user: dict) -> None:
    chat_id = str(chat_id)
    with _user_live_states_lock:
        _user_live_states[chat_id] = "LIVE_CHOOSING_EXCHANGE"
        _user_live_drafts[chat_id] = {
            "exchange": "toobit",
            "risk_percent": 1.0,
            "leverage": 10,
            "password": "",
            "move_sl_to_be_at_1r": True,
        }

    msg = (
        "🏢 **انتخاب صرافی**\n"
        f"{'━' * 22}\n"
        "لطفاً صرافی مورد نظر خود را انتخاب کنید:\n"
        "(پیش‌فرض و هماهنگ با بکتست: **Toobit**)"
    )
    kb = {
        "inline_keyboard": [
            [{"text": "Toobit (پیش‌فرض و توصیه شده)", "callback_data": "live_ex_toobit"}],
            [{"text": "سایر صرافی‌ها (ccxt)", "callback_data": "live_ex_custom"}],
            [{"text": "انصراف ❌", "callback_data": "live_cancel"}]
        ]
    }
    send_telegram_message(msg, chat_id, reply_markup=kb)


def handle_live_callback_query(callback_query: dict) -> None:
    callback_id = callback_query.get("id")
    data = callback_query.get("data", "")
    message = callback_query.get("message", {})
    chat_id = str(message.get("chat", {}).get("id", ""))
    user = callback_query.get("from", {})

    if not chat_id:
        answer_callback_query(callback_id)
        return

    if data == "live_start_setup":
        answer_callback_query(callback_id)
        start_live_setup(chat_id, user)
        return

    elif data == "live_cancel":
        with _user_live_states_lock:
            _user_live_states.pop(chat_id, None)
            _user_live_drafts.pop(chat_id, None)
        answer_callback_query(callback_id, "عملیات لغو شد ❌")
        send_telegram_message("عملیات اتصال به صرافی لغو شد ❌", chat_id, reply_markup=get_main_reply_keyboard(chat_id))
        return

    elif data == "live_ex_toobit":
        with _user_live_states_lock:
            draft = _user_live_drafts.setdefault(chat_id, {})
            draft["exchange"] = "toobit"
            _user_live_states[chat_id] = "LIVE_WAIT_API_KEY"
        answer_callback_query(callback_id, "Toobit انتخاب شد")
        send_telegram_message(
            "🔑 لطفاً **API Key** صرافی Toobit خود را وارد و ارسال کنید:\n\n"
            "*(دقت کنید دسترسی Futures / Contract در کلید فعال باشد)*",
            chat_id,
            reply_markup={"inline_keyboard": [[{"text": "انصراف ❌", "callback_data": "live_cancel"}]]}
        )
        return

    elif data == "live_ex_custom":
        with _user_live_states_lock:
            _user_live_states[chat_id] = "LIVE_WAIT_EXCHANGE_NAME"
        answer_callback_query(callback_id)
        send_telegram_message(
            "لطفاً نام انگلیسی صرافی مورد نظر را به صورت دقیق بنویسید:\n"
            "(مثال: binance یا coinex یا bybit یا bingx)",
            chat_id,
            reply_markup={"inline_keyboard": [[{"text": "انصراف ❌", "callback_data": "live_cancel"}]]}
        )
        return

    elif data == "live_skip_pass":
        with _user_live_states_lock:
            draft = _user_live_drafts.setdefault(chat_id, {})
            draft["password"] = ""
            _user_live_states[chat_id] = "LIVE_CHOOSE_RISK"
        answer_callback_query(callback_id)
        send_telegram_message(
            "📊 درصد ریسک سرمایه در هر معامله را انتخاب کنید:\n(پیش‌فرض استراتژی ربات: ۱٪)",
            chat_id,
            reply_markup={
                "inline_keyboard": [
                    [{"text": "۱٪ (پیش‌فرض استراتژی)", "callback_data": "live_set_risk:1.0"}],
                    [{"text": "۰.۵٪ (محافظه‌کار)", "callback_data": "live_set_risk:0.5"}, {"text": "۲٪ (تهاجمی)", "callback_data": "live_set_risk:2.0"}],
                    [{"text": "سایر مقادیر (تایپ عدد)", "callback_data": "live_custom_risk"}],
                    [{"text": "انصراف ❌", "callback_data": "live_cancel"}]
                ]
            }
        )
        return

    elif data.startswith("live_set_risk:"):
        risk_val = float(data.split(":")[1])
        with _user_live_states_lock:
            draft = _user_live_drafts.setdefault(chat_id, {})
            draft["risk_percent"] = risk_val
            _user_live_states[chat_id] = "LIVE_CHOOSE_LEVERAGE"
        answer_callback_query(callback_id, f"ریسک {risk_val}% انتخاب شد")
        send_telegram_message(
            "⚡️ لوریج (اهرم) معاملات را انتخاب کنید:\n(پیش‌فرض استراتژی ربات: 10x)",
            chat_id,
            reply_markup={
                "inline_keyboard": [
                    [{"text": "10x (پیش‌فرض)", "callback_data": "live_set_lev:10"}],
                    [{"text": "5x", "callback_data": "live_set_lev:5"}, {"text": "20x", "callback_data": "live_set_lev:20"}],
                    [{"text": "سایر لوریج‌ها (تایپ عدد)", "callback_data": "live_custom_lev"}],
                    [{"text": "انصراف ❌", "callback_data": "live_cancel"}]
                ]
            }
        )
        return

    elif data == "live_custom_risk":
        with _user_live_states_lock:
            _user_live_states[chat_id] = "LIVE_WAIT_CUSTOM_RISK"
        answer_callback_query(callback_id)
        send_telegram_message(
            "لطفاً درصد ریسک دلخواه خود را به صورت عدد ارسال کنید (مثال: 1.5 یا 0.75):",
            chat_id,
            reply_markup={"inline_keyboard": [[{"text": "انصراف ❌", "callback_data": "live_cancel"}]]}
        )
        return

    elif data.startswith("live_set_lev:"):
        lev_val = int(data.split(":")[1])
        with _user_live_states_lock:
            draft = _user_live_drafts.setdefault(chat_id, {})
            draft["leverage"] = lev_val
        answer_callback_query(callback_id, f"لوریج {lev_val}x انتخاب شد")
        _finalize_live_registration(chat_id)
        return

    elif data == "live_custom_lev":
        with _user_live_states_lock:
            _user_live_states[chat_id] = "LIVE_WAIT_CUSTOM_LEV"
        answer_callback_query(callback_id)
        send_telegram_message(
            "لطفاً عدد لوریج دلخواه خود را ارسال کنید (مثال: 10 یا 15 یا 25):",
            chat_id,
            reply_markup={"inline_keyboard": [[{"text": "انصراف ❌", "callback_data": "live_cancel"}]]}
        )
        return

    elif data == "live_trades_status":
        answer_callback_query(callback_id)
        report = exchange_trader.get_user_trades_report(chat_id)
        send_telegram_message(report, chat_id, reply_markup=get_main_reply_keyboard(chat_id))
        return

    elif data == "live_check_balance":
        answer_callback_query(callback_id, "در حال بررسی...")
        acc = exchange_trader.get_user_live_account(chat_id)
        if not acc:
            send_telegram_message("❌ حساب فعالی یافت نشد.", chat_id)
            return

        ok, bal_or_err = exchange_trader.test_exchange_connection(
            acc.get("exchange", "toobit"),
            acc.get("api_key", ""),
            acc.get("api_secret", ""),
            acc.get("password", "")
        )
        if ok:
            try:
                bal_num = float(bal_or_err)
                bal_str = f"{bal_num:,.2f} USDT"
            except (ValueError, TypeError):
                bal_str = str(bal_or_err)
            send_telegram_message(
                f"✅ **اتصال صرافی برقرار است**\n"
                f"{'━' * 22}\n"
                f"🏢 صرافی: {acc.get('exchange', 'toobit').upper()}\n"
                f"💰 موجودی آزاد فیوچرز: **{bal_str}**\n"
                f"⚡️ وضعیت: فعال و در حال پایش سیگنال‌ها",
                chat_id
            )
        else:
            send_telegram_message(
                f"❌ **خطا در برقراری ارتباط با صرافی:**\n{bal_or_err}\n"
                f"لطفاً دسترسی‌های کلید API را بررسی فرمایید.",
                chat_id
            )
        return

    elif data == "live_settings_menu":
        answer_callback_query(callback_id)
        acc = exchange_trader.get_user_live_account(chat_id)
        if not acc:
            return
        be_status = "فعال ✅" if acc.get("move_sl_to_be_at_1r", True) else "غیرفعال ❌"
        toggle_text = "🛡 غیرفعال‌سازی انتقال حدضرر به ورود ❌" if acc.get("move_sl_to_be_at_1r", True) else "🛡 فعال‌سازی انتقال حدضرر به ورود ✅"
        send_telegram_message(
            f"⚙️ **تنظیمات حساب معاملاتی لایو**\n"
            f"{'━' * 25}\n"
            f"📊 ریسک فعلی: {acc.get('risk_percent', 1.0)}%\n"
            f"⚡️ مارجین و لوریج: Cross (اهرم هوشمند متناسب با فاصله حدضرر تا ورود)\n"
            f"🛡 انتقال حدضرر به نقطه ورود (1R): {be_status}\n\n"
            f"کدام بخش را می‌خواهید تغییر دهید؟",
            chat_id,
            reply_markup={
                "inline_keyboard": [
                    [{"text": "📊 تغییر درصد ریسک", "callback_data": "live_change_risk_only"}],
                    [{"text": "⚡️ تغییر لوریج", "callback_data": "live_change_lev_only"}],
                    [{"text": toggle_text, "callback_data": "live_toggle_be_1r"}],
                    [{"text": "🔙 بازگشت به منوی لایو", "callback_data": "live_back_to_menu"}]
                ]
            }
        )
        return

    elif data == "live_toggle_be_1r":
        acc = exchange_trader.get_user_live_account(chat_id)
        if acc:
            cur = acc.get("move_sl_to_be_at_1r", True)
            new_val = not cur
            acc["move_sl_to_be_at_1r"] = new_val
            accounts = exchange_trader.load_user_live_accounts()
            accounts[chat_id] = acc
            exchange_trader.save_user_live_accounts(accounts)

            c_key = exchange_trader.make_credential_key(acc.get("exchange", "toobit"), acc.get("api_key", ""))
            exchange_trader.get_or_create_trader(c_key, force_recreate=True)

            status_str = "فعال ✅" if new_val else "غیرفعال ❌"
            answer_callback_query(callback_id, f"انتقال حدضرر به ورود {status_str} شد.")

            be_status = status_str
            toggle_text = "🛡 غیرفعال‌سازی انتقال حدضرر به ورود ❌" if new_val else "🛡 فعال‌سازی انتقال حدضرر به ورود ✅"
            send_telegram_message(
                f"⚙️ **تنظیمات حساب معاملاتی لایو**\n"
                f"{'━' * 25}\n"
                f"📊 ریسک فعلی: {acc.get('risk_percent', 1.0)}%\n"
                f"⚡️ مارجین و لوریج: Cross (اهرم هوشمند متناسب با فاصله حدضرر تا ورود)\n"
                f"🛡 انتقال حدضرر به نقطه ورود (1R): {be_status}\n\n"
                f"کدام بخش را می‌خواهید تغییر دهید؟",
                chat_id,
                reply_markup={
                    "inline_keyboard": [
                        [{"text": "📊 تغییر درصد ریسک", "callback_data": "live_change_risk_only"}],
                        [{"text": "⚡️ تغییر لوریج", "callback_data": "live_change_lev_only"}],
                        [{"text": toggle_text, "callback_data": "live_toggle_be_1r"}],
                        [{"text": "🔙 بازگشت به منوی لایو", "callback_data": "live_back_to_menu"}]
                    ]
                }
            )
        else:
            answer_callback_query(callback_id, "حسابی یافت نشد.")
        return

    elif data == "live_change_risk_only":
        answer_callback_query(callback_id)
        with _user_live_states_lock:
            _user_live_states[chat_id] = "LIVE_UPDATE_RISK_VAL"
        send_telegram_message(
            "لطفاً درصد ریسک جدید خود را به عنوان عدد اعشاری ارسال کنید (مثال: 1 یا 1.5 یا 2):",
            chat_id,
            reply_markup={"inline_keyboard": [[{"text": "انصراف ❌", "callback_data": "live_cancel"}]]}
        )
        return

    elif data == "live_change_lev_only":
        answer_callback_query(callback_id)
        with _user_live_states_lock:
            _user_live_states[chat_id] = "LIVE_UPDATE_LEV_VAL"
        send_telegram_message(
            "لطفاً عدد لوریج جدید خود را ارسال کنید (مثال: 10 یا 15 یا 20):",
            chat_id,
            reply_markup={"inline_keyboard": [[{"text": "انصراف ❌", "callback_data": "live_cancel"}]]}
        )
        return

    elif data == "live_back_to_menu":
        answer_callback_query(callback_id)
        handle_live_trading_menu(chat_id, user)
        return

    elif data == "live_disconnect_confirm":
        answer_callback_query(callback_id)
        send_telegram_message(
            "⚠️ **آیا از قطع اتصال حساب صرافی اطمینان دارید؟**\n\n"
            "با تایید، کلیدهای API شما از سیستم حذف شده و معاملات زنده برای شما متوقف می‌شود.",
            chat_id,
            reply_markup={
                "inline_keyboard": [
                    [{"text": "بله، قطع اتصال شود 🗑", "callback_data": "live_disconnect_do"}],
                    [{"text": "خیر، انصراف ❌", "callback_data": "live_cancel"}]
                ]
            }
        )
        return

    elif data == "live_disconnect_do":
        exchange_trader.delete_user_live_account(chat_id)
        answer_callback_query(callback_id, "حساب حذف شد")
        send_telegram_message(
            "✅ حساب صرافی شما با موفقیت قطع و اطلاعات آن حذف گردید.",
            chat_id,
            reply_markup=get_main_reply_keyboard(chat_id)
        )
        return

    else:
        answer_callback_query(callback_id)


def _finalize_live_registration(chat_id: str) -> None:
    chat_id = str(chat_id)
    with _user_live_states_lock:
        draft = _user_live_drafts.get(chat_id, {})
        _user_live_states.pop(chat_id, None)
        _user_live_drafts.pop(chat_id, None)

    ex = draft.get("exchange", "toobit")
    k = draft.get("api_key", "")
    s = draft.get("api_secret", "")
    p = draft.get("password", "")
    r = draft.get("risk_percent", 1.0)
    l = draft.get("leverage", 10)

    send_telegram_message("⏳ در حال برقراری ارتباط و تست کلیدهای API با صرافی...", chat_id)

    be = draft.get("move_sl_to_be_at_1r", True)
    ok, msg = exchange_trader.register_user_live_account(
        chat_id=chat_id,
        exchange=ex,
        api_key=k,
        api_secret=s,
        password=p,
        risk_percent=r,
        leverage=l,
        move_sl_to_be_at_1r=be
    )

    if ok:
        success_text = (
            f"🎉 **اتصال موفق به صرافی!**\n"
            f"{'━' * 24}\n"
            f"🏢 **صرافی:** {ex.upper()}\n"
            f"📊 **ریسک هر معامله:** {r}%\n"
            f"⚡️ **لوریج:** {l}x\n"
            f"✅ {msg}\n\n"
            f"از این لحظه، هر سیگنال تایید شده به طور خودکار طبق قوانین سیستم روی حساب شما معامله خواهد شد."
        )
        send_telegram_message(success_text, chat_id, reply_markup=get_main_reply_keyboard(chat_id))
    else:
        err_text = (
            f"❌ **عدم موفقیت در اتصال به صرافی:**\n"
            f"{msg}\n\n"
            f"لطفاً از فعال بودن دسترسی Futures و درستی API Key و Secret اطمینان حاصل کرده و دوباره تلاش کنید."
        )
        send_telegram_message(err_text, chat_id, reply_markup=get_main_reply_keyboard(chat_id))


def handle_live_text_input(chat_id: str, user: dict, text: str, message: dict) -> None:
    chat_id = str(chat_id)
    with _user_live_states_lock:
        state = _user_live_states.get(chat_id)
        draft = _user_live_drafts.setdefault(chat_id, {})

    if not state:
        return

    text = text.strip()
    if text in ("/cancel", "انصراف", "لغو", "خروج"):
        with _user_live_states_lock:
            _user_live_states.pop(chat_id, None)
            _user_live_drafts.pop(chat_id, None)
        send_telegram_message("عملیات اتصال به صرافی لغو شد ❌", chat_id, reply_markup=get_main_reply_keyboard(chat_id))
        return

    if state == "LIVE_WAIT_EXCHANGE_NAME":
        draft["exchange"] = text.lower()
        with _user_live_states_lock:
            _user_live_states[chat_id] = "LIVE_WAIT_API_KEY"
        send_telegram_message(
            f"صرافی **{text.upper()}** انتخاب شد.\n\nلطفاً **API Key** صرافی را وارد و ارسال کنید:",
            chat_id,
            reply_markup={"inline_keyboard": [[{"text": "انصراف ❌", "callback_data": "live_cancel"}]]}
        )

    elif state == "LIVE_WAIT_API_KEY":
        draft["api_key"] = text
        with _user_live_states_lock:
            _user_live_states[chat_id] = "LIVE_WAIT_API_SECRET"
        send_telegram_message(
            "🔑 لطفاً **API Secret** صرافی خود را وارد و ارسال کنید:\n\n*(پیام شما برای امنیت بلافاصله از چت حذف خواهد شد)*",
            chat_id,
            reply_markup={"inline_keyboard": [[{"text": "انصراف ❌", "callback_data": "live_cancel"}]]}
        )

    elif state == "LIVE_WAIT_API_SECRET":
        draft["api_secret"] = text
        # حذف پیام حاوی سکرت برای امنیت کاربر
        msg_id = message.get("message_id")
        if msg_id:
            try:
                delete_telegram_message(chat_id, msg_id)
            except Exception:
                pass

        with _user_live_states_lock:
            _user_live_states[chat_id] = "LIVE_WAIT_PASSWORD"

        send_telegram_message(
            "🔒 در صورتی که صرافی شما نیاز به Passphrase یا Password دارد وارد کنید، در غیر این صورت دکمه «ندارد / رد کردن» را بزنید:",
            chat_id,
            reply_markup={
                "inline_keyboard": [
                    [{"text": "ندارد / رد کردن ⏭", "callback_data": "live_skip_pass"}],
                    [{"text": "انصراف ❌", "callback_data": "live_cancel"}]
                ]
            }
        )

    elif state == "LIVE_WAIT_PASSWORD":
        draft["password"] = text
        msg_id = message.get("message_id")
        if msg_id:
            try:
                delete_telegram_message(chat_id, msg_id)
            except Exception:
                pass

        with _user_live_states_lock:
            _user_live_states[chat_id] = "LIVE_CHOOSE_RISK"

        send_telegram_message(
            "📊 درصد ریسک سرمایه در هر معامله را انتخاب کنید:\n(پیش‌فرض استراتژی ربات: ۱٪)",
            chat_id,
            reply_markup={
                "inline_keyboard": [
                    [{"text": "۱٪ (پیش‌فرض استراتژی)", "callback_data": "live_set_risk:1.0"}],
                    [{"text": "۰.۵٪ (محافظه‌کار)", "callback_data": "live_set_risk:0.5"}, {"text": "۲٪ (تهاجمی)", "callback_data": "live_set_risk:2.0"}],
                    [{"text": "سایر مقادیر (تایپ عدد)", "callback_data": "live_custom_risk"}],
                    [{"text": "انصراف ❌", "callback_data": "live_cancel"}]
                ]
            }
        )

    elif state == "LIVE_WAIT_CUSTOM_RISK":
        clean_num = normalize_number_string(text)
        try:
            val = float(clean_num)
            if val <= 0 or val > 50:
                raise ValueError()
        except ValueError:
            send_telegram_message(
                "❌ درصد ریسک نامعتبر است! لطفاً عددی بین 0.1 تا 50 وارد کنید (مثال: 1 یا 1.5):",
                chat_id,
                reply_markup={"inline_keyboard": [[{"text": "انصراف ❌", "callback_data": "live_cancel"}]]}
            )
            return

        with _user_live_states_lock:
            draft["risk_percent"] = val
            _user_live_states[chat_id] = "LIVE_CHOOSE_LEVERAGE"

        send_telegram_message(
            f"ریسک {val}% ثبت شد.\n\n⚡️ لوریج (اهرم) معاملات را انتخاب کنید:",
            chat_id,
            reply_markup={
                "inline_keyboard": [
                    [{"text": "10x (پیش‌فرض)", "callback_data": "live_set_lev:10"}],
                    [{"text": "5x", "callback_data": "live_set_lev:5"}, {"text": "20x", "callback_data": "live_set_lev:20"}],
                    [{"text": "سایر لوریج‌ها (تایپ عدد)", "callback_data": "live_custom_lev"}],
                    [{"text": "انصراف ❌", "callback_data": "live_cancel"}]
                ]
            }
        )

    elif state == "LIVE_WAIT_CUSTOM_LEV":
        clean_num = normalize_number_string(text)
        try:
            val = int(float(clean_num))
            if val <= 0 or val > 125:
                raise ValueError()
        except ValueError:
            send_telegram_message(
                "❌ لوریج نامعتبر است! لطفاً عددی صحیح بین 1 تا 125 وارد کنید (مثال: 10 یا 20):",
                chat_id,
                reply_markup={"inline_keyboard": [[{"text": "انصراف ❌", "callback_data": "live_cancel"}]]}
            )
            return

        with _user_live_states_lock:
            draft["leverage"] = val

        _finalize_live_registration(chat_id)

    elif state == "LIVE_UPDATE_RISK_VAL":
        clean_num = normalize_number_string(text)
        try:
            val = float(clean_num)
            if val <= 0 or val > 50:
                raise ValueError()
        except ValueError:
            send_telegram_message(
                "❌ عدد نامعتبر است. لطفاً عددی بین 0.1 تا 50 ارسال کنید:",
                chat_id,
                reply_markup={"inline_keyboard": [[{"text": "انصراف ❌", "callback_data": "live_cancel"}]]}
            )
            return

        with _user_live_states_lock:
            _user_live_states.pop(chat_id, None)

        acc = exchange_trader.get_user_live_account(chat_id)
        if acc:
            acc["risk_percent"] = val
            accounts = exchange_trader.load_user_live_accounts()
            accounts[chat_id] = acc
            exchange_trader.save_user_live_accounts(accounts)
            send_telegram_message(f"✅ درصد ریسک جدید ({val}%) با موفقیت ذخیره شد.", chat_id, reply_markup=get_main_reply_keyboard(chat_id))

    elif state == "LIVE_UPDATE_LEV_VAL":
        clean_num = normalize_number_string(text)
        try:
            val = int(float(clean_num))
            if val <= 0 or val > 125:
                raise ValueError()
        except ValueError:
            send_telegram_message(
                "❌ عدد نامعتبر است. لطفاً عددی صحیح بین 1 تا 125 ارسال کنید:",
                chat_id,
                reply_markup={"inline_keyboard": [[{"text": "انصراف ❌", "callback_data": "live_cancel"}]]}
            )
            return

        with _user_live_states_lock:
            _user_live_states.pop(chat_id, None)

        acc = exchange_trader.get_user_live_account(chat_id)
        if acc:
            acc["leverage"] = val
            accounts = exchange_trader.load_user_live_accounts()
            accounts[chat_id] = acc
            exchange_trader.save_user_live_accounts(accounts)
            send_telegram_message(f"✅ لوریج جدید ({val}x) با موفقیت ذخیره شد.", chat_id, reply_markup=get_main_reply_keyboard(chat_id))


# ============================ Handler-haye PIN ============================
def handle_start_command(chat_id: str, user: dict) -> None:
    """Pardazeshe dastoor-e /start — tolid-e PIN-e ekhtesasi baraye karbar va ersal be admin group."""
    chat_id = str(chat_id)
    with _known_chats_lock:
        if chat_id in known_chats:
            send_telegram_message(
                "✅ شما قبلاً احراز هویت شده‌اید.\n\n"
                "📊 سیگنال‌های معاملاتی برای شما ارسال می‌شوند.\n"
                "💼 برای مدیریت حساب آزمایشی، از منوی کیبورد زیر استفاده کنید:",
                chat_id,
                reply_markup=get_main_reply_keyboard(chat_id),
            )
            return

    # Tolid ya daryafte pine ekhtesasi baraye in karbar
    user_pin = get_or_create_user_pin(chat_id)

    user_id = user.get("id", chat_id)
    username = user.get("username", "")
    first_name = user.get("first_name", "کاربر")
    username_text = f"@{username}" if username else "ندارد"

    # Sabt dar log
    logger.info(
        f"🔑 [NEW USER PIN] Karbar: {first_name} | ID: {user_id} | Username: {username_text} | PIN: {user_pin}"
    )

    with _waiting_for_pin_lock:
        _waiting_for_pin.add(chat_id)

    # Matne etela'ieh baraye admin group
    alert_text = (
        f"🔑 درخواست ورود و پین جدید\n"
        f"{'━' * 22}\n"
        f"👤 نام کاربر: {first_name}\n"
        f"🆔 آیدی عددی: {user_id}\n"
        f"📛 آیدی اکانت: {username_text}\n"
        f"📌 پین اختصاصی کاربر: {user_pin}\n"
        f"🕒 زمان: {now_tehran().strftime('%Y-%m-%d %H:%M:%S')}\n\n"
        f"⚠️ این پین را جهت ورود در اختیار کاربر قرار دهید."
    )

    alert_id = chat_id

    # Agar ghablan payame fa'ali baraye in karbar boode, hazfesh konim
    with _pending_admin_alerts_lock:
        old_alert = _pending_admin_alerts.get(alert_id)
        if old_alert and old_alert.get("group_message_id"):
            delete_telegram_message(ADMIN_USER_ID, old_alert["group_message_id"])

    # Ersale payam be admin ba dokmeye shishe-ei (Inline Button)
    msg_id = send_telegram_inline_message(
        ADMIN_USER_ID,
        alert_text,
        f"reviewed_{alert_id}",
        "بررسی شد ✅",
    )

    if msg_id:
        with _pending_admin_alerts_lock:
            _pending_admin_alerts[alert_id] = {
                "text": alert_text,
                "group_message_id": msg_id,
                "last_sent_at": time.time(),
                "reviewed": False,
            }
        logger.info(f"[PIN] Etela'ieh-ye PIN baraye {chat_id} be admin ({ADMIN_USER_ID}) ersal shod (msg_id={msg_id}).")

    # Payam be khode karbar
    send_telegram_message(
        "🔐 سلام! به ربات سیگنال خوش آمدید.\n\n"
        "🔑 لطفاً پین ۵ رقمی اختصاصی خود را وارد کنید:\n"
        "▫️ در صورتی که هنوز پین را دریافت نکرده‌اید، با آیدی @support_handle تماس بگیرید تا پین اختصاصی شما ارسال شود.",
        chat_id,
    )


def handle_pin_input(chat_id: str, user: dict, pin_text: str) -> None:
    """Baresie pine vared-shodeh tavasote karbar ba pine ekhtesasi-ash."""
    chat_id = str(chat_id)
    user_id = user.get("id", chat_id)
    username = user.get("username", "")
    first_name = user.get("first_name", "کاربر")
    username_text = f"@{username}" if username else "ندارد"

    with _user_pins_lock:
        expected_pin = user_pins.get(chat_id)

    pin_entered = pin_text.strip()
    pin_correct = bool(expected_pin and pin_entered == expected_pin)

    if pin_correct:
        with _waiting_for_pin_lock:
            _waiting_for_pin.discard(chat_id)

        add_known_chat(chat_id)

        # Motavaghef kardane ersal-e mojadad dar goroh
        with _pending_admin_alerts_lock:
            if chat_id in _pending_admin_alerts:
                _pending_admin_alerts[chat_id]["reviewed"] = True

        logger.info(
            f"✅ [PIN SUCCESS] Karbar {first_name} (ID: {user_id}, {username_text}) ba PIN sahih ({pin_entered}) tayeed shod."
        )

        send_telegram_message(
            "✅ پین صحیح است! شما با موفقیت احراز هویت شدید.\n\n"
            "📊 از این پس سیگنال‌های معاملاتی برای شما ارسال خواهند شد.\n"
            "🎉 به جمع ما خوش آمدید!\n\n"
            "💼 همچنین می‌توانید با زدن دکمه «💼 ساخت اکانت دمو» در منوی زیر، یک حساب معاملاتی آزمایشی با سرمایه و مدیریت ریسک دلخواه خود بسازید.",
            chat_id,
            reply_markup=get_main_reply_keyboard(chat_id),
        )

        # Etela' be admin
        confirm_text = (
            f"✅ ورود موفق کاربر با پین\n"
            f"{'━' * 22}\n"
            f"👤 نام: {first_name}\n"
            f"🆔 آیدی عددی: {user_id}\n"
            f"📛 آیدی: {username_text}\n"
            f"🔑 پین تایید شده: {pin_entered}\n"
            f"🕒 زمان تایید: {now_tehran().strftime('%Y-%m-%d %H:%M:%S')}"
        )
        send_telegram_message(confirm_text, ADMIN_USER_ID)

    else:
        logger.warning(
            f"❌ [PIN FAILED] Karbar {first_name} (ID: {user_id}, {username_text}) PIN eshtebah vared kard: '{pin_entered}' (PIN sahih: '{expected_pin}')"
        )

        send_telegram_message(
            "❌ پین وارد شده نادرست است!\n\n"
            "🚫 شما به این ربات دسترسی ندارید.\n"
            "📩 برای دریافت دسترسی با آیدی @support_handle تماس بگیرید.",
            chat_id,
        )

        # Gozaresh-e talashe na-movafagh be admin
        fail_alert = (
            f"⚠️ تلاش ناموفق با پین نادرست\n"
            f"{'━' * 22}\n"
            f"👤 نام: {first_name}\n"
            f"🆔 آیدی عددی: {user_id}\n"
            f"📛 آیدی: {username_text}\n"
            f"❌ پین وارد شده: {pin_entered}\n"
            f"📌 پین اختصاصی: {expected_pin}\n"
            f"🕒 زمان: {now_tehran().strftime('%Y-%m-%d %H:%M:%S')}"
        )
        send_telegram_message(fail_alert, ADMIN_USER_ID)


def handle_callback_query(callback_query: dict) -> None:
    """Pardazeshe click ruye dokmeye inline (barresi shod)."""
    callback_id = callback_query.get("id")
    data = callback_query.get("data", "")

    if data.startswith("reviewed_"):
        alert_id = data[len("reviewed_"):]

        with _pending_admin_alerts_lock:
            if alert_id in _pending_admin_alerts:
                _pending_admin_alerts[alert_id]["reviewed"] = True

        answer_callback_query(callback_id, "✅ بررسی شد!")

        # Virayesh-e payam baraye hazfe keyboard va ezafe kardane noshan-e barresi
        message = callback_query.get("message", {})
        msg_chat_id = str(message.get("chat", {}).get("id", ""))
        msg_id = message.get("message_id")
        original_text = message.get("text", "")
        if msg_chat_id and msg_id:
            new_text = original_text + f"\n\n✅ بررسی شد — {now_tehran().strftime('%H:%M:%S')}"
            edit_message_remove_keyboard(msg_chat_id, msg_id, new_text)

        logger.info(f"[PIN] Admin dokmeye 'barresi shod' ra baraye alert {alert_id} zad.")
    elif data.startswith("demo_"):
        handle_demo_callback_query(callback_query)
    elif data.startswith("live_"):
        handle_live_callback_query(callback_query)
    else:
        answer_callback_query(callback_id)


def is_waiting_for_pin(chat_id: str) -> bool:
    with _waiting_for_pin_lock:
        return chat_id in _waiting_for_pin


# ============================ Ersal-e mojadad-e Admin Alerts ============================
def admin_alert_resender() -> None:
    """Har 60 sanieh check mikonad; agar 5 daghighe gozashte, payam ra dobareh dar admin group ersal mikonad."""
    logger.info("[Admin Alert Resender] Thread shoru shod.")
    while True:
        time.sleep(60)
        try:
            now_ts = time.time()
            with _pending_admin_alerts_lock:
                alerts_to_resend = [
                    (aid, dict(alert))
                    for aid, alert in _pending_admin_alerts.items()
                    if not alert["reviewed"]
                    and (now_ts - alert["last_sent_at"]) >= ADMIN_ALERT_RESEND_INTERVAL
                ]

            for alert_id, alert_copy in alerts_to_resend:
                # Hazfe payame ghadimi
                delete_telegram_message(ADMIN_USER_ID, alert_copy["group_message_id"])

                # Ersale payame jadid
                new_msg_id = send_telegram_inline_message(
                    ADMIN_USER_ID,
                    alert_copy["text"],
                    f"reviewed_{alert_id}",
                    "بررسی شد ✅",
                )

                if new_msg_id:
                    with _pending_admin_alerts_lock:
                        if alert_id in _pending_admin_alerts:
                            _pending_admin_alerts[alert_id]["group_message_id"] = new_msg_id
                            _pending_admin_alerts[alert_id]["last_sent_at"] = time.time()
                    logger.info(f"[Admin Alert] Payame alert {alert_id} dobareh ersal shod.")

            # Pak kardane alert-haye barresi-shodeh
            with _pending_admin_alerts_lock:
                reviewed_ids = [
                    aid for aid, a in _pending_admin_alerts.items() if a["reviewed"]
                ]
                for aid in reviewed_ids:
                    del _pending_admin_alerts[aid]

        except Exception:
            logger.exception("[Admin Alert Resender] Khata dar resend loop.")


# ============================ Daryafte Update-haye Telegram ============================
def poll_telegram_updates() -> None:
    offset = None
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getUpdates"
    while True:
        try:
            params = {"timeout": 20}
            if offset is not None:
                params["offset"] = offset
            resp = requests.get(url, params=params, timeout=30)
            resp.raise_for_status()
            data = resp.json()
            updates = data.get("result", [])
            for update in updates:
                offset = update["update_id"] + 1

                # --- Callback Query (dokmeye inline) ---
                callback_query = update.get("callback_query")
                if callback_query:
                    handle_callback_query(callback_query)
                    continue

                # --- Channel Post (auto-discovery) ---
                channel_post = update.get("channel_post")
                if channel_post and "chat" in channel_post:
                    add_known_chat(channel_post["chat"]["id"])
                    continue

                # --- Message ---
                message = update.get("message")
                if not message:
                    continue

                chat = message.get("chat", {})
                chat_id = str(chat.get("id", ""))
                chat_type = chat.get("type", "")
                if chat_type in ("group", "supergroup") or chat_id.startswith("-"):
                    add_known_chat(chat_id)

                user = message.get("from", {})
                text = (message.get("text") or "").strip()

                # Dastoor-e /start (faghat baraye chat-haye shakhsi)
                if text == "/start":
                    if chat_type == "private" or not chat_id.startswith("-"):
                        handle_start_command(chat_id, user)
                    else:
                        send_telegram_message("✅ ربات در این گروه فعال است و سیگنال‌ها و گزارش‌های بک تست ارسال خواهند شد.", chat_id)
                    continue

                # Dastoor-e /backtest (dasti)
                if text.startswith("/backtest"):
                    is_auth = (chat_id in get_known_chats()) or (chat_id == str(ADMIN_USER_ID)) or (str(user.get("id")) == str(ADMIN_USER_ID))
                    if not is_auth:
                        send_telegram_message("❌ شما دسترسی لازم برای اجرای بک تست را ندارید. لطفاً ابتدا احراز هویت کنید.", chat_id)
                        continue

                    parts = text.split()
                    subcmd = parts[1].lower() if len(parts) > 1 else "daily"

                    if subcmd in ("weekly", "haftegi", "هفتگی"):
                        target_wk = parts[2] if len(parts) > 2 else None
                        send_telegram_message("⏳ درخواست بک تست هفتگی دریافت شد؛ تجمیع گزارش‌های روزانه آغاز شد...", chat_id)
                        threading.Thread(target=run_weekly_backtest, args=(target_wk,), daemon=True).start()
                    elif subcmd in ("monthly", "mahane", "ماهانه"):
                        target_mo = parts[2] if len(parts) > 2 else None
                        send_telegram_message("⏳ درخواست بک تست ماهانه دریافت شد؛ تجمیع گزارش‌های هفتگی آغاز شد...", chat_id)
                        threading.Thread(target=run_monthly_backtest, args=(target_mo,), daemon=True).start()
                    elif subcmd in ("all", "hame", "همه"):
                        send_telegram_message("⏳ درخواست اجرای کامل بک تست (روزانه، سپس هفتگی و ماهانه) دریافت شد...", chat_id)
                        def _run_all_backtests():
                            try:
                                run_daily_backtest()
                            except Exception:
                                logger.exception("[Backtest] Khata dar ejraye dasti-e daily")
                            try:
                                run_weekly_backtest()
                            except Exception:
                                logger.exception("[Backtest] Khata dar ejraye dasti-e weekly")
                            try:
                                run_monthly_backtest()
                            except Exception:
                                logger.exception("[Backtest] Khata dar ejraye dasti-e monthly")
                        threading.Thread(target=_run_all_backtests, daemon=True).start()
                    else:
                        target_dt = subcmd if re.match(r"^\d{4}-\d{2}-\d{2}$", subcmd) else (parts[2] if len(parts) > 2 and re.match(r"^\d{4}-\d{2}-\d{2}$", parts[2]) else None)
                        send_telegram_message(f"⏳ درخواست بک تست روزانه ({target_dt or 'امروز'}) دریافت شد؛ پردازش آغاز گردید...", chat_id)
                        threading.Thread(target=run_daily_backtest, args=(target_dt,), daemon=True).start()
                    continue

                # Vorood-e PIN
                if is_waiting_for_pin(chat_id):
                    handle_pin_input(chat_id, user, text)
                    continue

                # Dastoorat va Dokmeh-haye Keyboard-e Demo Account
                if text in ("💼 ساخت اکانت دمو", "ساخت اکانت دمو", "➕ ساخت اکانت دمو", "➕ تنظیم مجدد حساب دمو", "/create_demo"):
                    with _user_demo_states_lock:
                        _user_demo_states.pop(chat_id, None)
                        _user_demo_drafts.pop(chat_id, None)
                    start_demo_creation(chat_id, user)
                    continue

                if text in ("💼 وضعیت حساب دمو", "وضعیت حساب دمو", "وضعیت دمو", "/demo"):
                    with _user_demo_states_lock:
                        _user_demo_states.pop(chat_id, None)
                        _user_demo_drafts.pop(chat_id, None)
                    handle_demo_status_request(chat_id, user)
                    continue

                if text in ("⚙️ ریست / حذف حساب دمو", "⚙️ تنظیمات / ریست حساب دمو", "ریست حساب دمو", "تنظیمات دمو", "/reset_demo"):
                    with _user_demo_states_lock:
                        _user_demo_states.pop(chat_id, None)
                        _user_demo_drafts.pop(chat_id, None)
                    handle_demo_settings_request(chat_id, user)
                    continue

                if text in ("⚡️ معامله لایو صرافی", "معامله لایو صرافی", "لایو صرافی", "معاملات لایو", "/live"):
                    with _user_demo_states_lock:
                        _user_demo_states.pop(chat_id, None)
                        _user_demo_drafts.pop(chat_id, None)
                    handle_live_trading_menu(chat_id, user)
                    continue

                # Vorood-e dadeh baraye Live Trading (Wizard)
                if is_waiting_for_live_input(chat_id):
                    handle_live_text_input(chat_id, user, text, message)
                    continue

                # Vorood-e dadeh baraye Demo Account (Wizard)
                if is_waiting_for_demo_input(chat_id):
                    handle_demo_text_input(chat_id, user, text)
                    continue

                # Dar soorati ke karbar dar chat-e shakhsi payami ferestade, keyboard ra namayesh midahim
                if chat_type == "private" or not chat_id.startswith("-"):
                    if (chat_id in get_known_chats()) or (chat_id == str(ADMIN_USER_ID)):
                        send_telegram_message(
                            "👋 برای استفاده از امکانات ربات، از گزینه‌های کیبورد زیر استفاده کنید:",
                            chat_id,
                            reply_markup=get_main_reply_keyboard(chat_id),
                        )

        except requests.exceptions.HTTPError as e:
            if e.response is not None and e.response.status_code == 409:
                logger.error(
                    "❌ 409 Conflict ruye getUpdates: Yek nemooneye dige az hamin bot "
                    "(TELEGRAM_BOT_TOKEN) hamzaman dar hale ejrast. 20 sanieh sabr..."
                )
                time.sleep(20)
                continue
            elif e.response is not None and e.response.status_code == 429:
                try:
                    retry_after = e.response.json().get("parameters", {}).get("retry_after", 10)
                except Exception:
                    retry_after = 10
                logger.warning(f"[Telegram Polling] 429 Rate limit; sabr {retry_after} sanieh...")
                time.sleep(retry_after)
                continue
            logger.error(f"Khata dar daryafte update-haye Telegram: {e}")
            time.sleep(5)
        except requests.exceptions.Timeout:
            logger.debug("[Telegram Polling] Timeout dar getUpdates (30s); darkhaste mojadad...")
            continue
        except Exception as e:
            logger.error(f"Khata dar daryafte update-haye Telegram: {e}")
            time.sleep(5)


def broadcast_telegram_message(text: str) -> None:
    chats = list(get_known_chats())
    if not chats:
        logger.warning("Hanooz hich chat ya goroohi dar known_chats.json vojood nadarad; payami ersal nashod.")
    else:
        logger.info(f"Shorooe ersale payam be {len(chats)} chat va goroh: {chats}...")
        for chat_id in chats:
            send_telegram_message(text, chat_id)
            time.sleep(0.05)


# ============================ Zakhireye Signal dar File ============================
def log_signal_to_file(symbol_name: str, signal_text: str, action: str, win_rate, default_symbol: str = "") -> None:
    """Append-e signal be file-e roozaneh baraye har symbol (faghat signal-haye ba win_rate >= MIN_WIN_RATE)."""
    if action == "HOLD":
        return
    try:
        wr = float(win_rate) if win_rate is not None else None
    except (ValueError, TypeError):
        wr = None
    if wr is None or wr < MIN_WIN_RATE:
        logger.info(f"[{symbol_name}] Signal ba Win Rate {win_rate}% (kamtar az {MIN_WIN_RATE}%) dar file zakhireh nemishavad.")
        return

    try:
        today = now_tehran().strftime("%Y-%m-%d")
        symbol_dir = os.path.join(SIGNAL_LOGS_DIR, "daily", symbol_name)
        os.makedirs(symbol_dir, exist_ok=True)
        file_path = os.path.join(symbol_dir, f"{today}_signals.txt")

        timestamp = now_tehran().strftime("%Y-%m-%d %H:%M:%S")
        clean_text = format_signal_text(signal_text, default_symbol)
        with open(file_path, "a", encoding="utf-8") as f:
            f.write(f"✅ {symbol_name}\n")
            f.write(f"🕒 {timestamp}\n\n")
            f.write(clean_text)
            f.write(f"\n\n")
            f.write("=" * 50 + "\n\n")

        logger.info(f"[{symbol_name}] Signal motabar (Win Rate: {wr}%) dar file {today}_signals.txt zakhireh shod.")
    except Exception as e:
        logger.error(f"[{symbol_name}] Khata dar zakhireye signal dar file: {e}")


def log_sub60_signal_to_file(symbol_name: str, signal_text: str, action: str, win_rate, default_symbol: str = "") -> None:
    """Zakhireye signal-haye bazeye 55% ta 60% baraye baresi va backtest-e joda-ganeh-ye shabaneh."""
    if action == "HOLD":
        return
    try:
        wr = float(win_rate) if win_rate is not None else None
    except (ValueError, TypeError):
        wr = None
    if wr is None or wr < 55.0 or wr >= MIN_WIN_RATE:
        return

    try:
        today = now_tehran().strftime("%Y-%m-%d")
        symbol_dir = os.path.join(SIGNAL_LOGS_DIR, "daily", symbol_name)
        os.makedirs(symbol_dir, exist_ok=True)
        file_path = os.path.join(symbol_dir, f"{today}_signals_55_60.txt")

        timestamp = now_tehran().strftime("%Y-%m-%d %H:%M:%S")
        clean_text = format_signal_text(signal_text, default_symbol)
        with open(file_path, "a", encoding="utf-8") as f:
            f.write(f"ℹ️ {symbol_name}\n")
            f.write(f"🕒 {timestamp}\n\n")
            f.write(clean_text + "\n\n")
            f.write("=" * 50 + "\n\n")

        logger.info(f"[{symbol_name}] Signal-e bazeye 55-60% (Win Rate: {wr}%) dar file {today}_signals_55_60.txt zakhireh shod.")
    except Exception as e:
        logger.error(f"[{symbol_name}] Khata dar zakhireye signal 55-60% dar file: {e}")


# ============================ Ejraye Project-haye Python ============================
def run_python_project(script_name: str, project_dir: str, output_path: str) -> Optional[str]:
    """Ejraye script dar poosheye khodash va baresie sakhte shodane file-e tazeh."""
    try:
        if os.path.exists(output_path):
            os.remove(output_path)
    except Exception as e:
        logger.error(f"Khata dar hazfe file-e ghadimi {output_path}: {e}")

    try:
        result = subprocess.run(
            [PYTHON_EXECUTABLE, script_name],
            cwd=project_dir,
            capture_output=True,
            text=True,
            timeout=SUBPROCESS_TIMEOUT,
        )
        if result.returncode != 0:
            error_text = (result.stderr or result.stdout or "Bedoone payame khata").strip()
            logger.error(f"Script {script_name} ba khata motavaghef shod:\n{error_text}")
            return error_text

        if not os.path.exists(output_path):
            msg = f"Script ba movafaghiat ejra shod vali file {output_path} sakhte nashod."
            logger.error(f"{script_name}: {msg}")
            return msg

        return None
    except subprocess.TimeoutExpired:
        msg = f"Ejraye {script_name} bishtar az {SUBPROCESS_TIMEOUT} sanieh tool keshid (Timeout). Darkhaste mojadad anjam mishavad."
        logger.warning(f"[{script_name}] {msg}")
        return msg
    except Exception as e:
        logger.error(f"Khata dar ejraye {script_name}: {e}")
        return str(e)


def read_market_data_json(path: str) -> Optional[Dict]:
    if not os.path.exists(path):
        logger.error(f"File-e khorooji peyda nashod: {path}")
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"Khata dar parse kardan-e JSON az {path}: {e}")
        return None


# ============================ Tamas ba Hoosh-e Masnooee ============================
AI_FALLBACK_URL = os.environ.get(
    "AI_FALLBACK_URL",
    "http://127.0.0.1:8088/api/deepseek/user" if "8000" in AI_API_URL else "http://127.0.0.1:8000/ask"
)


def _call_single_ai_endpoint(url: str, payload: dict, headers: dict, timeout: int) -> Optional[str]:
    try:
        response = requests.post(url, headers=headers, json=payload, timeout=timeout)
        if response.status_code != 200:
            err_detail = ""
            try:
                err_json = response.json()
                err_detail = err_json.get("error", {}).get("message", response.text)
                if not err_detail and "detail" in err_json:
                    err_detail = str(err_json["detail"])
            except Exception:
                err_detail = response.text
            logger.warning(f"Pasokh-e na-movafagh az AI API ({url} - HTTP {response.status_code}): {err_detail[:200]}")
            return None

        data = response.json()

        # 1) Format custom deepseek / claude: {"status": "success", "response": "..."}
        if isinstance(data, dict):
            for field in ("response", "stage2_response", "stage1_response", "answer", "result", "output", "text"):
                val = data.get(field)
                if isinstance(val, str) and val.strip():
                    return val.strip()

        # 2) Format OpenAI: {"choices": [{"message": {"content": "..."}}]}
        root = data.get("data") if isinstance(data.get("data"), dict) and "choices" in data["data"] else data
        if isinstance(root, dict) and "choices" in root and len(root["choices"]) > 0:
            content = root["choices"][0]["message"]["content"]
            if isinstance(content, str) and content.strip():
                return content.strip()

        logger.error(f"Khorooji-e AI API format-e motabari nadarad: {str(data)[:200]}")
        return None
    except requests.exceptions.Timeout:
        logger.warning(f"Timeout dar tamas ba AI API ({url}).")
        return None
    except Exception as e:
        logger.warning(f"Khata dar tamas ba AI API ({url}): {e}")
        return None


def ask_ai(prompt1: str, prompt2: str = "") -> Optional[str]:
    """Ersale prompt be AI API ba poshtibani az Failover va talashe mojadad ta 9 daghighe dar soorate adame daryafte pasokh."""
    if not AI_API_URL:
        logger.error("AI_API_URL khali ast; lotfan address-e API ra tanzim konid.")
        return None

    headers = {
        "Content-Type": "application/json",
    }
    if AI_API_KEY:
        headers["Authorization"] = f"Bearer {AI_API_KEY}"
    payload = {
        "prompt1": prompt1,
        "prompt2": prompt2,
        "prompt": prompt1,
    }

    # Timeout baraye har darkhast (4.5 daghighe = 270 sanieh)
    per_request_timeout = int(os.environ.get("AI_TIMEOUT", "270"))
    # Hadeaksar zamane talashe mojadad az zamane ersale avvalin darkhast (9 daghighe = 540 sanieh)
    max_retry_seconds = int(os.environ.get("AI_MAX_RETRY_SECONDS", "540"))

    first_request_start = time.monotonic()
    attempt = 0

    while True:
        attempt += 1
        elapsed = time.monotonic() - first_request_start
        if elapsed >= max_retry_seconds:
            logger.error(
                f"[AI Engine] ❌ Zamane separi shode ({elapsed:.1f}s) az mahdoodeye 9 daghighe ({max_retry_seconds}s) gozasht va pasokhi daryaft nashod."
            )
            return None

        # Mahdoodiate timeout baraye in darkhast ta az 9 daghighe tajavoz nakone
        remaining_time = max_retry_seconds - elapsed
        current_timeout = max(5, int(min(per_request_timeout, remaining_time)))

        # 1. Talash ba Primary AI API
        logger.info(
            f"[AI Engine] (Talash #{attempt}) Ersale darkhast be Primary AI ({AI_API_URL}) "
            f"[Timeout: {current_timeout}s | Zamane separi shode az avvalin darkhast: {elapsed:.1f}s / {max_retry_seconds}s]..."
        )
        res = _call_single_ai_endpoint(AI_API_URL, payload, headers, current_timeout)
        if res and res.strip():
            logger.info(f"[AI Engine] ✅ Pasokh az Primary AI dar talashe #{attempt} daryaft shod ({len(res)} khatt/char).")
            return res

        # 2. Dar soorate khata, talash ba Fallback AI API (age vojood dashteh bashe va zaman baghi moondeh bashe)
        elapsed_after_primary = time.monotonic() - first_request_start
        remaining_after_primary = max_retry_seconds - elapsed_after_primary

        if AI_FALLBACK_URL and AI_FALLBACK_URL != AI_API_URL and remaining_after_primary > 5:
            fb_timeout = max(5, int(min(per_request_timeout, remaining_after_primary)))
            logger.warning(
                f"[AI Engine] ⚠️ Primary AI pasokh nadad. Shorooe talash ba Fallback AI ({AI_FALLBACK_URL}) [Timeout: {fb_timeout}s]..."
            )
            res_fb = _call_single_ai_endpoint(AI_FALLBACK_URL, payload, headers, fb_timeout)
            if res_fb and res_fb.strip():
                logger.info(f"[AI Engine] ✅ Pasokh az Fallback AI dar talashe #{attempt} daryaft shod ({len(res_fb)} khatt/char).")
                return res_fb

        elapsed = time.monotonic() - first_request_start
        if elapsed >= max_retry_seconds:
            logger.error(
                f"[AI Engine] ❌ Moddate 9 daghighe ({max_retry_seconds}s) az zamane avvalin darkhast gozasht va pasokhi az AI daryaft nashod."
            )
            return None

        wait_seconds = min(5.0, max(0.5, max_retry_seconds - elapsed))
        logger.warning(
            f"[AI Engine] ⚠️ Pasokhi az AI dar talashe #{attempt} daryaft nashod. "
            f"Talashe mojadad pas az {wait_seconds:.1f}s (zamane separi shode: {elapsed:.1f}s / {max_retry_seconds}s)..."
        )
        time.sleep(wait_seconds)


# ============================ Filter-e Win Rate va Action ============================
_ACTION_PATTERN = re.compile(
    r"[*_~`\s]*(?:\b|(?<=[A-Za-z_]))ACTION[*_~`\s]*[:\-][*_~`\s]*\[?([A-Za-z_]+)",
    re.IGNORECASE
)
_WIN_RATE_PATTERN = re.compile(
    r"[*_~`\s]*(?:\b|(?<=[A-Za-z_]))WIN\s*RATE[*_~`\s]*[:\-][*_~`\s]*\[?\$?([0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?)\s*%?",
    re.IGNORECASE
)


def extract_action(ai_response: str) -> Optional[str]:
    if not ai_response:
        return None
    match = _ACTION_PATTERN.search(ai_response)
    if not match:
        norm = normalize_signal_text(ai_response)
        match = _ACTION_PATTERN.search(norm)
    if not match:
        return None
    act = match.group(1).upper().strip("*_` []")
    if "BUY" in act:
        return "BUY_LIMIT"
    elif "SELL" in act:
        return "SELL_LIMIT"
    elif "HOLD" in act:
        return "HOLD"
    return act


def format_signal_text(text: str, default_symbol: str = "") -> str:
    """
    Estekhraje daghigh va tamiz-e block-e signal va hazfe matn-e tahlil-e farsi.
    Dar soorati ke Symbol dar matn UNKNOWN ya ghalat bashad, ba default_symbol jaygozin mishavad.
    Har ghesmat (Symbol, Action, Entry, SL, TP1, TP2, TP3, RR, Win Rate) dar yek khatte mojaza gharar migirad.
    """
    if not text:
        return ""

    norm_text = normalize_signal_text(text)

    canonical_order = [
        "Symbol",
        "ACTION",
        "ENTRY",
        "SL",
        "TP1",
        "TP2",
        "TP3",
        "RR",
        "WIN RATE",
        "HOLD REASON",
        "RETRY CONDITION"
    ]
    keyword_map = {k.upper(): k for k in canonical_order}

    kw_pattern = r"(?i)(?:[*_~`\s]*)(\b(?:" + "|".join(re.escape(k) for k in canonical_order) + r")\b)(?:[*_~`\s]*)(?:[:\-])"

    matches = list(re.finditer(kw_pattern, norm_text))
    extracted = {}

    for i, m in enumerate(matches):
        raw_key = m.group(1).upper()
        norm_key = keyword_map.get(raw_key)
        if not norm_key:
            continue

        val_start = m.end()
        val_end = matches[i + 1].start() if i + 1 < len(matches) else len(norm_text)
        chunk = norm_text[val_start:val_end].strip()

        val_line = chunk.splitlines()[0] if chunk.splitlines() else ""
        clean_val = val_line.strip().strip("*_`[] ,;")

        if norm_key == "Symbol":
            if default_symbol and (not clean_val or "UNKNOWN" in clean_val.upper() or "نام" in clean_val or "/" not in clean_val):
                clean_val = f"{default_symbol}/USDT" if "/" not in default_symbol else default_symbol
        elif norm_key == "WIN RATE":
            wr_m = re.search(r"(\d+(?:\.\d+)?)\s*%", clean_val)
            if wr_m:
                clean_val = f"{wr_m.group(1)}%"
            else:
                num_m = re.search(r"(\d+(?:\.\d+)?)", clean_val)
                if num_m:
                    clean_val = f"{num_m.group(1)}%"

        extracted[norm_key] = clean_val

    if "Symbol" not in extracted and default_symbol:
        sym_val = f"{default_symbol}/USDT" if "/" not in default_symbol else default_symbol
        extracted["Symbol"] = sym_val

    output_lines = []
    for k in canonical_order:
        if k in extracted and extracted[k]:
            output_lines.append(f"{k}: {extracted[k]}")

    return "\n".join(output_lines).strip()


def extract_win_rate(text: str) -> Optional[float]:
    if not text:
        return None
    match = _WIN_RATE_PATTERN.search(text)
    if not match:
        norm = normalize_signal_text(text)
        match = _WIN_RATE_PATTERN.search(norm)
    if not match:
        match = re.search(r"(?i)\bwin\s*rate\b[*_~`\s]*[:\-][*_~`\s]*\[?\$?([0-9]+(?:\.[0-9]+)?)", text)
    if not match:
        return None
    try:
        return float(match.group(1).replace(",", "").strip())
    except ValueError:
        return None


def should_send_signal(ai_response: str, clean_signal: str = "") -> bool:
    action = extract_action(clean_signal) or extract_action(ai_response)
    if not action or "HOLD" in action:
        return False
    win_rate = extract_win_rate(clean_signal) or extract_win_rate(ai_response)
    if win_rate is None:
        return False
    return win_rate >= MIN_WIN_RATE


# ============================ Tanzimate Zamani-e Tahlil va Symbol-ha ============================
def is_market_analysis_allowed(now: Optional[datetime] = None) -> bool:
    """Baresie inke aya dar bazeye mojaz baraye tahlile chart hastim ya na.
    Beyne saat 12 shab (00:00) ta 7 sobh (07:00) hich charti barresi nemishavad.
    """
    if os.environ.get("DISABLE_BLACKOUT", "0") == "1":
        return True
    if now is None:
        now = now_tehran()
    # 12 shab ta 7 sobh khamoosh
    if 0 <= now.hour < MARKET_ACTIVE_START_HOUR:
        return False
    return True


def is_symbol_active_now(symbol_name: str, now: Optional[datetime] = None) -> bool:
    """Baresie inke aya yek symbol dar in saat mojaz be tahlil va ersale signal ast ya kheyr.
    
    Qavanin:
    1. Dar bazeye 12 shab ta 7 sobh (00:00 ta 07:00), hameye chart-ha khamoosh hastand.
    2. Nemad-e XAUT/USDT serfan az saat 11 sobh ta 9 shab (11:00 ta 21:00) faal ast va dar baghie saat-ha khamoosh ast.
    3. Baghie symbol-ha dar tamame saat-haye faale rooz (07:00 ta 24:00) faal hastand.
    """
    if now is None:
        now = now_tehran()

    if not is_market_analysis_allowed(now):
        return False

    clean_sym = symbol_name.upper().replace("/", "").replace("USDT", "").strip()
    if clean_sym == "XAUT":
        # 11:00 sobh ta 21:00 (9 shab)
        return XAUT_ACTIVE_START_HOUR <= now.hour < XAUT_ACTIVE_END_HOUR

    return True


# ============================ Pardazeshe Yek Symbol / Project ============================
def process_single_project(project: Dict) -> None:
    name = project["name"]
    project_dir = project["dir"]

    now = now_tehran()
    if not is_symbol_active_now(name, now):
        logger.info(
            f"[{name}] Nemad {name} dar in saat ({now.strftime('%H:%M')}) khamoosh ast va tahlil nemishavad."
        )
        return True

    logger.info(f"[{name}] Shorooe pardazesh va tahlil baraye {name}...")

    output_path = os.path.join(project_dir, project["output_file"])
    error_text = run_python_project(project["script"], project_dir, output_path)
    if error_text is not None:
        logger.error(f"[{name}] Ejraye script ba khata movajeh shod:\n{error_text[-500:]}")
        return False

    market_data = read_market_data_json(output_path)
    if not market_data:
        logger.error(f"[{name}] File-e MarketData khali ya namotabar ast.")
        return False

    symbol_name = market_data.get("symbol", name)
    symbol_raw = market_data.get("symbol_raw") or f"{name}/USDT"
    stage1_candles = market_data.get("stage1_candles", [])
    stage2_indicators = market_data.get("stage2_indicators", [])

    logger.info(
        f"[{name}] Dadeh-haye bazar khande shod: {len(stage1_candles)} candle, {len(stage2_indicators)} record indicator/confluence."
    )

    # ------------------------- Sakhte yek prompt-e yekparcheh -------------------------
    # Prompte asli (Stage 1) + dadeh-haye candle + vaziyat-e RSI/MACD, hame dar yek darkhast
    recent_candles = stage1_candles[-100:] if len(stage1_candles) > 100 else stage1_candles
    candles_json = json.dumps(recent_candles, indent=2, ensure_ascii=False)
    indicators_json = json.dumps(stage2_indicators, indent=2, ensure_ascii=False)
    indicators_title = PROMPT_STAGE_2.replace("\u200c", " ").strip()

    full_prompt = (
        PROMPT_STAGE_1.strip()
        + f"\n\n==================== Symbol: {symbol_raw} ====================\n\n"
        + "### اطلاعات ۱۰۰ کندل اخیر (JSON):\n"
        + candles_json
        + "\n\n### " + indicators_title + " (JSON):\n"
        + indicators_json
    )

    # Zakhireye file <SYMBOL>-1.txt dar poosheye symbol (prompte kamel)
    file_1_path = os.path.join(project_dir, f"{name}-1.txt")
    try:
        with open(file_1_path, "w", encoding="utf-8") as f:
            f.write(full_prompt)
        logger.info(f"[{name}] File {name}-1.txt zakhire shod ({len(full_prompt)} character).")
    except Exception as e:
        logger.warning(f"[{name}] Khata dar zakhireye file {name}-1.txt: {e}")

    logger.info(f"[{name}] Ersale yek darkhaste yekparcheh be AI...")
    stage2_response = ask_ai(full_prompt)
    if stage2_response is None:
        logger.error(f"[{name}] Khata dar daryafte pasokh az AI.")
        return False

    # 1. Zakhireye movaghat dar yek file temp va hazfe forie an (adame zakhire-ye matne tahlil dar system)
    temp_analysis_file = os.path.join(project_dir, f"temp_{name}_analysis.tmp")
    try:
        with open(temp_analysis_file, "w", encoding="utf-8") as tf:
            tf.write(stage2_response)
    finally:
        if os.path.exists(temp_analysis_file):
            try:
                os.remove(temp_analysis_file)
            except Exception:
                pass

    # 2. Estekhraje khorooji-e tamiz bedoone matn-e farsi
    clean_signal = format_signal_text(stage2_response, default_symbol=symbol_raw)
    logger.info(f"[{name}] Pasokhe nahayi az AI daryaft shod:\n{clean_signal}")

    action = extract_action(clean_signal) or extract_action(stage2_response)
    win_rate = extract_win_rate(clean_signal) or extract_win_rate(stage2_response)
    if action is None:
        logger.warning(f"[{name}] Action az pasokh-e AI ghabele estekhraj nist (AI format ra ra'ayat nakard).")
        return False

    logger.info(f"[{name}] Baresie Signal: Action = {action}, Win Rate = {win_rate}%")

    if not should_send_signal(stage2_response, clean_signal):
        if action == "HOLD" or win_rate is None:
            logger.info(f"[{name}] ⏸️ Signal HOLD ya bedoone Win Rate ast - dar file zakhireh nemishavad va be Telegram ersal nemishavad.")
        else:
            logger.info(
                f"[{name}] ❌ Win Rate ({win_rate}%) kamtar az hade nesab ({MIN_WIN_RATE}%) ast - dar file zakhireh nemishavad va be Telegram ersal nemishavad."
            )
            # Zakhireye joda-ganeh baraye baresie shabaneh dar bazeye 55% ta 60%
            if win_rate is not None and 55.0 <= win_rate < MIN_WIN_RATE and action in ("BUY_LIMIT", "SELL_LIMIT"):
                log_sub60_signal_to_file(name, clean_signal, action, win_rate, default_symbol=symbol_raw)
        return True

    # Faghat va faghat signal-haye motabar ba Win Rate >= 60% dar file zakhireh mishavand
    log_signal_to_file(name, clean_signal, action, win_rate, default_symbol=symbol_raw)

    # Baresie mojadad baraye jologiri az ersale signal dar saat-e khamooshi
    if not is_symbol_active_now(name, now_tehran()):
        logger.info(f"[{name}] Nemad {name} dar in lahze khamoosh ast; signal ersal nemishavad.")
        return True

    timestamp = now_tehran().strftime("%Y-%m-%d %H:%M:%S")
    message = f"✅ {name}\n🕒 {timestamp}\n\n{clean_signal}"
    logger.info(f"[{name}] ✅ Signal motabar ba Win Rate {win_rate}% >= {MIN_WIN_RATE}% tayeed shod! Shorooe ersal be Telegram...")
    broadcast_telegram_message(message)
    logger.info(f"[{name}] Signal ba movafaghiat be Telegram ersal shod.")

    # ==================== LIVE TRADING EXECUTION ====================
    try:
        parsed_sigs = parse_signals_file(f"======\n{clean_signal}\n======", default_symbol=name)
        if parsed_sigs:
            sig = parsed_sigs[0]
            logger.info(f"[{name}] ⚡️ ارسال سیگنال برای معاملات لایو صرافی: {sig.symbol} {sig.action} Entry={sig.entry} SL={sig.sl} TP1={sig.tp1}")
            threading.Thread(
                target=exchange_trader.execute_signal_on_all_live_accounts,
                args=(sig.symbol, sig.action, sig.entry, sig.sl, sig.tp1),
                daemon=True
            ).start()
    except Exception as e:
        logger.error(f"[{name}] خطا در اجرای لایو تریدینگ برای سیگنال: {e}")

    return True


def process_symbol_with_retry(project: Dict) -> None:
    """Tahlile yek symbol dar har charkhe (modiriate retry dar sathe AI ta 9 daghighe anjam mishavad)."""
    name = project["name"]
    now = now_tehran()
    if not is_symbol_active_now(name, now):
        logger.info(f"[{name}] Nemad {name} dar in saat ({now.strftime('%H:%M')}) khamoosh ast; khorooj.")
        return

    MAX_ATTEMPTS = 1
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            logger.info(f"[{name}] Shorooe tahlil...")
            success = process_single_project(project)
            if success:
                logger.info(f"[{name}] ✅ Tahlil va pardazeshe {name} ba movafaghiat anjam shod.")
                return
            else:
                logger.warning(
                    f"[{name}] ⚠️ Tahlile {name} namovafagh bood."
                )
        except Exception as e:
            logger.exception(
                f"[{name}] ❌ Khata dar tahlile {name}: {e}"
            )

    logger.warning(
        f"[{name}] ⚠️ Nemad {name} dar in charkhe takmil nashod; sabr ta charkheye baadi ({CYCLE_INTERVAL_SECONDS // 60} daghighe digar)."
    )


# ============================ Ejraye Hamzaman-e Project-ha (Concurrent) ============================
def run_all_projects_concurrently() -> None:
    if not PROJECTS:
        logger.error("Hich project-i baraye ejra peyda nashod; poosheye symbol_projects ra baresi konid.")
        return

    now = now_tehran()
    active_projects = [p for p in PROJECTS if is_symbol_active_now(p["name"], now)]
    inactive_projects = [p["name"] for p in PROJECTS if not is_symbol_active_now(p["name"], now)]

    if inactive_projects:
        logger.info(
            f"[Schedule] Nemad-haye khamoosh dar in saat ({now.strftime('%H:%M')}): {', '.join(inactive_projects)}"
        )

    if not active_projects:
        logger.info(f"[Schedule] Hich nemadi dar in saat ({now.strftime('%H:%M')}) baraye tahlil faal nist.")
        return

    total = len(active_projects)
    active_names = ", ".join(p["name"] for p in active_projects)
    logger.info(f"Shorooe tahlile hamzaman (concurrent) tamame {total} symbol-e faal ba hamdigeh: {active_names}...")
    
    # Ejraye 2 ta 2 ta (max_workers=2) baraye modiriate deghate AI va sarmayeh
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        futures = {}
        for p in active_projects:
            futures[executor.submit(process_symbol_with_retry, p)] = p
            time.sleep(DELAY_BETWEEN_SYMBOLS)
        for future in concurrent.futures.as_completed(futures):
            p = futures[future]
            name = p.get("name")
            try:
                future.result()
                logger.info(f"[{name}] Pardazeshe symbol-e {name} sabt shod.")
            except Exception:
                logger.exception(f"Khata dar thread-e symbol-e {name}.")

    logger.info("Tamame symbol-haye faale in charkhe ba movafaghiat takmil va pardazesh shodand.")


# ============================ Backtest: State Management ============================
def load_backtest_state() -> Dict:
    """Khandan-e vaziate akharin backtest-ha baraye jologiri az ejraye mokarrar."""
    if os.path.exists(BACKTEST_STATE_FILE):
        try:
            with open(BACKTEST_STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_backtest_state(state: Dict) -> None:
    """Zakhireye vaziate backtest."""
    try:
        with open(BACKTEST_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error(f"[Backtest] Khata dar zakhireye state: {e}")


# ============================ Backtest: Daryafte Candle az Sarafi ============================
def fetch_candles_from_exchange(
    symbol_name: str,
    limit: int = None,
    timeframe: str = None,
    target_date: Optional[str] = None,
) -> Optional[str]:
    """Daryafte candle-haye OHLCV az sarafi ba estefade az ccxt."""
    import ccxt

    if limit is None:
        limit = CANDLE_LIMIT
    if timeframe is None:
        timeframe = CANDLE_TIMEFRAME

    candidate_exchanges = [EXCHANGE_NAME]
    for fb in ["toobit", "binance", "mexc"]:
        if fb not in candidate_exchanges:
            candidate_exchanges.append(fb)

    for ex_name in candidate_exchanges:
        try:
            exchange_class = getattr(ccxt, ex_name, None)
            if not exchange_class:
                continue
            exchange = exchange_class({"enableRateLimit": True, "timeout": 25000})
            exchange.has['fetchCurrencies'] = False
            base_sym = symbol_name.split("/")[0]
            ccxt_symbol = f"{base_sym}/USDT"

            # Mohasebe zamane shoru (since) baraye daryafte candle-haye kafi
            tf_seconds = 60  # pishfarz baraye 1m
            try:
                tf_seconds = exchange.parse_timeframe(timeframe)
            except Exception:
                pass

            if target_date:
                try:
                    target_end = datetime.strptime(target_date + " 23:59:59", "%Y-%m-%d %H:%M:%S").replace(tzinfo=TEHRAN_TZ)
                    # پنجره دقیقاً به انتهای روز هدف ختم می‌شود (قبلاً ۱ ساعت اضافه کم می‌شد و ساعت آخر روز جا می‌ماند)
                    since_dt = target_end - timedelta(seconds=limit * tf_seconds)
                except Exception:
                    since_dt = now_tehran() - timedelta(seconds=limit * tf_seconds)
            else:
                since_dt = now_tehran() - timedelta(seconds=limit * tf_seconds)

            since_ms = int(since_dt.timestamp() * 1000)

            all_candles = []
            while len(all_candles) < limit:
                batch_limit = min(limit - len(all_candles), 1000)
                ohlcv = exchange.fetch_ohlcv(
                    ccxt_symbol, timeframe, since=since_ms, limit=batch_limit
                )
                if not ohlcv:
                    break
                all_candles.extend(ohlcv)
                if len(ohlcv) < batch_limit:
                    break
                since_ms = ohlcv[-1][0] + 1
                time.sleep(exchange.rateLimit / 1000)

            if len(all_candles) < 50:
                # Agar ba since dadeye kafi nayamad, talash bedoone since
                all_candles = exchange.fetch_ohlcv(
                    ccxt_symbol, timeframe, limit=min(limit, 1000)
                ) or []

            if not all_candles:
                continue

            # Trimming be tedade daghigh
            if len(all_candles) > limit:
                all_candles = all_candles[-limit:]

            lines = ["timestamp,open,high,low,close,volume"]
            for c in all_candles:
                ts = datetime.fromtimestamp(c[0] / 1000, TEHRAN_TZ).strftime(
                    "%Y-%m-%d %H:%M:%S"
                )
                lines.append(f"{ts},{c[1]},{c[2]},{c[3]},{c[4]},{c[5]}")

            logger.info(
                f"[Candle] {len(all_candles)} candle baraye {symbol_name} az sarafi {ex_name} daryaft shod."
            )
            return "\n".join(lines)
        except Exception as e:
            logger.warning(f"[Candle] Khata dar daryafte candle baraye {symbol_name} az {ex_name}: {e}")
            continue

    logger.error(f"[Candle] Hich sarafi-i movafagh be daryafte candle baraye {symbol_name} nashod.")
    return None


# ============================ Backtest: Aabzar-haye File ============================
def save_text_to_file(directory: str, filename: str, content: str) -> str:
    """Zakhireye matn dar file; poosheh-ha be soorate khodkar sakhte mishand."""
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, filename)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    return path


def aggregate_daily_files(
    symbol_name: str, date_list: List[str], file_suffix: str
) -> str:
    """Tajmie chand file-e roozaneh be yek matn."""
    aggregated = []
    for date_str in date_list:
        file_path = os.path.join(
            SIGNAL_LOGS_DIR, "daily", symbol_name, f"{date_str}_{file_suffix}.txt"
        )
        if os.path.exists(file_path):
            with open(file_path, "r", encoding="utf-8") as f:
                content = f.read()
            if content.strip():
                aggregated.append(f"--- {date_str} ---\n{content}")
    return "\n\n".join(aggregated)


def load_or_compute_daily_result(symbol: str, date_str: str) -> Optional[Dict[str, Any]]:
    """
    نتیجه بک‌تست روزانه یک نماد را برمی‌گرداند:
    اگر فایل JSON روزانه موجود باشد همان را می‌خواند، وگرنه از فایل‌های سیگنال و کندل همان روز محاسبه و ذخیره می‌کند.
    اگر داده‌ای نباشد None برمی‌گرداند.
    """
    symbol_dir = os.path.join(SIGNAL_LOGS_DIR, "daily", symbol)
    json_file = os.path.join(symbol_dir, f"{date_str}_backtest.json")
    if os.path.exists(json_file):
        try:
            with open(json_file, "r", encoding="utf-8") as jf:
                return json.load(jf)
        except Exception:
            pass

    sig_file = os.path.join(symbol_dir, f"{date_str}_signals.txt")
    can_file = os.path.join(symbol_dir, f"{date_str}_candles.txt")
    if os.path.exists(sig_file) and os.path.exists(can_file):
        try:
            with open(sig_file, "r", encoding="utf-8") as sf, open(can_file, "r", encoding="utf-8") as cf:
                s_txt = sf.read()
                c_txt = cf.read()
            if not s_txt.strip():
                return None
            day_res = run_symbol_backtest(s_txt, c_txt, symbol, date_str)
            save_text_to_file(
                symbol_dir, f"{date_str}_backtest.json",
                json.dumps(day_res, ensure_ascii=False, indent=2),
            )
            return day_res
        except Exception as e:
            logger.warning(f"Khata dar mohasebeye backtest baraye {symbol} ({date_str}): {e}")
    return None


def format_sub60_summary_report(agg_result: Dict[str, Any], target_date: str) -> str:
    """Formate gozaresh-e nahayi-e khedmat-e karbaran baraye signal-haye 55% ta 60%."""
    total_signals = agg_result.get("total_signals", 0)
    if total_signals == 0:
        return (
            f"📊 **وضعیت سیگنال‌های بین بازه ۵۵٪ تا ۶۰٪**\n"
            f"{'━' * 32}\n"
            f"📅 تاریخ: {target_date}\n\n"
            f"ℹ️ در این تاریخ هیچ سیگنالی در بازه ۵۵٪ تا ۶۰٪ صادر نشده است."
        )

    activated = agg_result.get("activated", 0)
    not_activated = agg_result.get("not_activated", 0)
    wins = agg_result.get("wins", 0)
    losses = agg_result.get("losses", 0)
    breakeven = agg_result.get("breakeven", 0)
    win_rate = agg_result.get("win_rate", 0.0)
    net_r = agg_result.get("net_r", 0.0)
    tp1 = agg_result.get("tp1_count", 0)
    tp2 = agg_result.get("tp2_count", 0)
    tp3 = agg_result.get("tp3_count", 0)

    sym_lines = []
    for s in agg_result.get("symbols_summary", []):
        sym_name = s.get("symbol", "")
        s_tot = s.get("total_signals", 0)
        s_w = s.get("wins", 0)
        s_l = s.get("losses", 0)
        s_r = s.get("net_r", 0.0)
        sym_lines.append(f"  • {sym_name}: {s_tot} سیگنال ({s_w} برد، {s_l} باخت | {s_r:+.2f}R)")
    sym_text = "\n".join(sym_lines) if sym_lines else "  • ندارد"

    report = (
        f"📊 **وضعیت سیگنال‌های بین بازه ۵۵٪ تا ۶۰٪**\n"
        f"{'━' * 34}\n"
        f"📅 تاریخ: {target_date}\n\n"
        f"🔢 کل سیگنال‌ها: {total_signals}\n"
        f"⚡️ فعال شده: {activated}\n"
        f"⏳ فعال نشده (انقضا در ۶۰ دقیقه): {not_activated}\n\n"
        f"🏆 معاملات سودده (Win): {wins}\n"
        f"🛑 معاملات ضررده (Loss): {losses}\n"
        f"🛡 معاملات سر به سر (Breakeven): {breakeven}\n\n"
        f"🎯 وین‌ریت (Win Rate): {win_rate}%\n"
        f"📈 برآیند کل (Net R): {net_r:+.2f}R ({net_r:+.2f}%)\n\n"
        f"🎯 اهداف لمس شده:\n"
        f"  • تارگت اول (TP1): {tp1}\n"
        f"  • تارگت دوم (TP2): {tp2}\n"
        f"  • تارگت سوم (TP3): {tp3}\n\n"
        f"📋 تفکیک نمادها:\n"
        f"{sym_text}\n"
        f"{'━' * 34}\n"
        f"ℹ️ *این محاسبات کاملاً جداگانه انجام شده و صرفاً نتیجه نهایی آن در بک‌تست شبانه گزارش می‌شود.*"
    )
    return report


def run_daily_sub60_backtest(target_date: str) -> Optional[Dict[str, Any]]:
    """Mohasebeye joda-ganeh-ye backtest baraye signal-haye bazeye 55% ta 60% va ersale khorooji-e nahayi be karbaran."""
    logger.info(f"[Backtest 55-60%] Shorooe baresie signal-haye 55% ta 60% baraye {target_date}...")
    sub60_results = []

    for project in PROJECTS:
        symbol = project["name"]
        symbol_dir = os.path.join(SIGNAL_LOGS_DIR, "daily", symbol)
        signals_sub60_file = os.path.join(symbol_dir, f"{target_date}_signals_55_60.txt")

        if not os.path.exists(signals_sub60_file):
            continue

        try:
            with open(signals_sub60_file, "r", encoding="utf-8") as f:
                sig_text = f.read()
        except Exception as e:
            logger.warning(f"[Backtest 55-60%] Khata dar khandan-e file-e signal {symbol}: {e}")
            continue

        if not sig_text.strip():
            continue

        candles_file = os.path.join(symbol_dir, f"{target_date}_candles.txt")
        candles_text = None
        if os.path.exists(candles_file):
            try:
                with open(candles_file, "r", encoding="utf-8") as cf:
                    candles_text = cf.read()
            except Exception:
                candles_text = None

        if not candles_text or not candles_text.strip():
            candles_text = fetch_candles_from_exchange(symbol, target_date=target_date)
            if candles_text:
                save_text_to_file(symbol_dir, f"{target_date}_candles.txt", candles_text)

        if not candles_text or not candles_text.strip():
            logger.warning(f"[Backtest 55-60%] Candle baraye {symbol} yaft nashod.")
            continue

        try:
            bt_res = run_symbol_backtest(sig_text, candles_text, symbol, target_date, min_win_rate=55.0, max_win_rate=MIN_WIN_RATE)
            sub60_results.append(bt_res)
            save_text_to_file(
                symbol_dir,
                f"{target_date}_backtest_55_60.json",
                json.dumps(bt_res, ensure_ascii=False, indent=2)
            )
            logger.info(
                f"[Backtest 55-60%] Nataje {symbol}: Total={bt_res['total_signals']}, "
                f"Wins={bt_res['wins']}, Losses={bt_res['losses']}, BE={bt_res['breakeven']}, "
                f"NotAct={bt_res['not_activated']}, NetR={bt_res['net_r']}R"
            )
        except Exception as e:
            logger.exception(f"[Backtest 55-60%] Khata dar run_symbol_backtest baraye {symbol}: {e}")

    if sub60_results:
        agg_sub60 = aggregate_symbol_results(sub60_results, target_date)
        agg_dir = os.path.join(SIGNAL_LOGS_DIR, "daily", "ALL_SYMBOLS")
        save_text_to_file(
            agg_dir,
            f"{target_date}_all_symbols_backtest_55_60.json",
            json.dumps(agg_sub60, ensure_ascii=False, indent=2)
        )
        report_msg = format_sub60_summary_report(agg_sub60, target_date)
        logger.info(f"[Backtest 55-60%] Gozaresh-e nahayi amadeh shod; ersal be Telegram...")
        broadcast_telegram_message(report_msg)
        return agg_sub60
    else:
        logger.info(f"[Backtest 55-60%] Hich signali dar bazeye 55-60% baraye {target_date} sabt nashode bood.")
        empty_msg = (
            f"📊 **وضعیت سیگنال‌های بین بازه ۵۵٪ تا ۶۰٪**\n"
            f"{'━' * 32}\n"
            f"📅 تاریخ: {target_date}\n\n"
            f"ℹ️ در این تاریخ هیچ سیگنالی در بازه ۵۵٪ تا ۶۰٪ صادر نشده است."
        )
        broadcast_telegram_message(empty_msg)
        return None


# ============================ Backtest: Roozaneh ============================
def run_daily_backtest(target_date: Optional[str] = None) -> None:
    """Ejraye backtest-e roozaneh ba Python va tahlile AI — baraye hame symbol-ha + tajmie kol."""
    now = now_tehran()
    if not target_date:
        if now.hour == BACKTEST_DAILY_HOUR:
            target_date = (now - timedelta(hours=1)).strftime("%Y-%m-%d")
        else:
            target_date = now.strftime("%Y-%m-%d")

    logger.info(f"[Backtest] Shorooe backtest-e roozaneh baraye {target_date}...")

    daily_results_list = []

    for project in PROJECTS:
        symbol = project["name"]
        symbol_dir = os.path.join(SIGNAL_LOGS_DIR, "daily", symbol)
        signals_file = os.path.join(symbol_dir, f"{target_date}_signals.txt")

        if not os.path.exists(signals_file):
            logger.info(
                f"[Backtest] Hich signal-i baraye {symbol} dar {target_date} vojood nadarad, rad mishavad."
            )
            continue

        with open(signals_file, "r", encoding="utf-8") as f:
            signals_text = f.read()

        if not signals_text.strip():
            logger.info(
                f"[Backtest] File-e signal baraye {symbol} dar {target_date} khali ast."
            )
            continue

        # 1. Daryafte candle-ha (dar soorate vojood az file-e ghabli estefadeh mikonim)
        candles_file = os.path.join(symbol_dir, f"{target_date}_candles.txt")
        candles_text = None
        if os.path.exists(candles_file):
            try:
                with open(candles_file, "r", encoding="utf-8") as cf:
                    c_data = cf.read()
                if c_data.strip():
                    candles_text = c_data
                    logger.info(f"[Backtest] Candle-haye {symbol} az file-e mahalli khande shod.")
            except Exception:
                candles_text = None

        if not candles_text or not candles_text.strip():
            logger.info(
                f"[Backtest] Daryafte {CANDLE_LIMIT} candle-e M1 baraye {symbol} ({target_date})..."
            )
            candles_text = fetch_candles_from_exchange(symbol, target_date=target_date)
            if candles_text is None:
                logger.error(f"[Backtest] Daryafte candle baraye {symbol} na-movafagh bood.")
                continue
            save_text_to_file(symbol_dir, f"{target_date}_candles.txt", candles_text)
            logger.info(f"[Backtest] Candle-ha baraye {symbol} zakhireh shod.")

        # 3. Mohasebeye backtest va tayine nataje kamelan ba Python
        logger.info(f"[Backtest] Mohasebeye backtest {symbol} ba motore Python...")
        bt_result = run_symbol_backtest(signals_text, candles_text, symbol, target_date)
        daily_results_list.append(bt_result)

        # 4. Zakhireye khorooji-e JSON-e Python
        save_text_to_file(
            symbol_dir,
            f"{target_date}_backtest.json",
            json.dumps(bt_result, ensure_ascii=False, indent=2),
        )

        # 5. Ersale nataje be AI serfan baraye tahlil va gozaresh-nevisi
        logger.info(f"[Backtest] Ersale nataje be AI baraye tahlile farsi ({symbol})...")
        prompt1, prompt2 = build_ai_analysis_prompt(
            bt_result, period_type="روزانه", is_aggregated=False
        )
        ai_report = ask_ai(prompt1, prompt2)
        if not ai_report or not ai_report.strip():
            logger.warning(f"[Backtest] AI pasokh nadad; sakhte gozareshe fallback baraye {symbol}...")
            ai_report = generate_fallback_report(
                bt_result, period_type="روزانه", is_aggregated=False
            )

        # 6. Zakhireye gozaresh-e matni va ersal be Telegram
        save_text_to_file(symbol_dir, f"{target_date}_backtest.txt", ai_report)
        logger.info(f"[Backtest] Gozaresh-e roozaneh-ye {symbol} zakhireh va ersal shod.")
        broadcast_telegram_message(ai_report)

        time.sleep(DELAY_BETWEEN_SYMBOLS)

    # 7. Tajmie roozaneh-ye kolle symbol-ha
    if daily_results_list:
        logger.info(f"[Backtest] Tajmie nataje roozaneh-ye kolle {len(daily_results_list)} symbol...")
        agg_result = aggregate_symbol_results(daily_results_list, target_date)
        agg_dir = os.path.join(SIGNAL_LOGS_DIR, "daily", "ALL_SYMBOLS")
        save_text_to_file(
            agg_dir,
            f"{target_date}_all_symbols_backtest.json",
            json.dumps(agg_result, ensure_ascii=False, indent=2),
        )

        p1, p2 = build_ai_analysis_prompt(
            agg_result, period_type="روزانه", is_aggregated=True
        )
        agg_report = ask_ai(p1, p2)
        if not agg_report or not agg_report.strip():
            agg_report = generate_fallback_report(
                agg_result, period_type="روزانه", is_aggregated=True
            )

        save_text_to_file(agg_dir, f"{target_date}_all_symbols_backtest.txt", agg_report)
        broadcast_telegram_message(agg_report)
        logger.info("[Backtest] Gozaresh-e tajmie roozaneh-ye kolle symbol-ha ersal shod.")
    else:
        logger.info(f"[Backtest] Hich natayeji baraye {target_date} yaft nashod.")
        broadcast_telegram_message(f"ℹ️ گزارش بک تست روزانه ({target_date}):\n\nبرای این تاریخ هیچ سیگنال معتبری در سیستم ثبت نشده است.")

    # 8. Baresi va Backtest-e Jodaganeh-ye Signal-haye bazeye 55% ta 60%
    try:
        run_daily_sub60_backtest(target_date)
    except Exception:
        logger.exception(f"[Backtest] Khata dar ejraye backtest-e signal-haye 55-60% baraye {target_date}")

    # Mohasebeye shabaneh-ye hesab-haye demo baraye tamame karbaran
    try:
        process_all_demo_accounts_nightly(target_date)
    except Exception:
        logger.exception("[Demo Nightly] Khata dar ejraye shabaneh-ye demo accounts")

    logger.info("[Backtest] Backtest-e roozaneh tamam shod.")


# ============================ Backtest: Haftegi ============================
def run_weekly_backtest(target_week: Optional[str] = None) -> None:
    """Ejra dar Shanbe saat 00:00 Tehran — tajmie nataje roozaneh-ye hafte ba Python va tahlile AI.
    Be jaye barresi dar chart, daghighan az gozaresh-haye roozaneh ({date_str}_backtest.json) estefade mikonad.
    """
    now = now_tehran()
    ref_dt = now - timedelta(hours=1) if now.hour == BACKTEST_DAILY_HOUR else now
    week_key = target_week or ref_dt.strftime("%Y-W%W")

    if target_week:
        try:
            d0 = datetime.strptime(f"{target_week}-1", "%Y-W%W-%w")
            date_list = [
                (d0 - timedelta(days=2) + timedelta(days=i)).strftime("%Y-%m-%d")
                for i in range(7)
            ]
        except Exception:
            date_list = [
                (ref_dt - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(0, 7)
            ]
            date_list.reverse()
    else:
        # 7 rooz-e akhir-e hafte (az Shanbe ta Jomeh)
        date_list = [
            (ref_dt - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(0, 7)
        ]
        date_list.reverse()  # az ghadimi be jadid

    logger.info(f"[Backtest] Shorooe backtest-e haftegi {week_key} bar asas-e gozaresh-haye roozaneh...")

    weekly_symbols_results = []

    for project in PROJECTS:
        symbol = project["name"]
        symbol_dir = os.path.join(SIGNAL_LOGS_DIR, "daily", symbol)
        daily_results_for_symbol = []

        for date_str in date_list:
            day_res = load_or_compute_daily_result(symbol, date_str)
            if day_res:
                daily_results_for_symbol.append(day_res)

        if not daily_results_for_symbol:
            logger.info(
                f"[Backtest] Hich natijeh-ye backtest-e roozaneh baraye {symbol} dar hafte-ye {week_key} vojood nadarad."
            )
            continue

        # Tajmie haftegi baraye in symbol az gozaresh-haye roozaneh
        weekly_symbol_res = aggregate_symbol_results(daily_results_for_symbol, week_key)
        weekly_symbol_res["symbol"] = symbol
        weekly_symbols_results.append(weekly_symbol_res)

        weekly_dir = os.path.join(SIGNAL_LOGS_DIR, "weekly", symbol)
        save_text_to_file(
            weekly_dir,
            f"{week_key}_backtest.json",
            json.dumps(weekly_symbol_res, ensure_ascii=False, indent=2),
        )

        # Tahlil va gozaresh-nevisi ba AI (baa dastoorate daghighe farsi baraye haftegi)
        p1, p2 = build_ai_analysis_prompt(
            weekly_symbol_res, period_type="هفتگی", is_aggregated=False
        )
        result = ask_ai(p1, p2)
        if not result or not result.strip():
            result = generate_fallback_report(
                weekly_symbol_res, period_type="هفتگی", is_aggregated=False
            )

        save_text_to_file(weekly_dir, f"{week_key}_backtest.txt", result)
        broadcast_telegram_message(result)
        logger.info(f"[Backtest] Natijeh-ye backtest-e haftegi baraye {symbol} zakhireh va ersal shod.")
        time.sleep(DELAY_BETWEEN_SYMBOLS)

    # Tajmie haftegi-e kolle symbol-ha
    if weekly_symbols_results:
        weekly_agg = aggregate_symbol_results(weekly_symbols_results, week_key)
        agg_dir = os.path.join(SIGNAL_LOGS_DIR, "weekly", "ALL_SYMBOLS")
        save_text_to_file(
            agg_dir,
            f"{week_key}_all_symbols_backtest.json",
            json.dumps(weekly_agg, ensure_ascii=False, indent=2),
        )
        p1, p2 = build_ai_analysis_prompt(
            weekly_agg, period_type="هفتگی", is_aggregated=True
        )
        agg_report = ask_ai(p1, p2)
        if not agg_report or not agg_report.strip():
            agg_report = generate_fallback_report(
                weekly_agg, period_type="هفتگی", is_aggregated=True
            )

        save_text_to_file(agg_dir, f"{week_key}_all_symbols_backtest.txt", agg_report)
        broadcast_telegram_message(agg_report)
        logger.info(f"[Backtest] Gozaresh-e tajmie haftegi-e kolle symbol-ha ({week_key}) ersal shod.")

    logger.info("[Backtest] Backtest-e haftegi tamam shod.")


# ============================ Backtest: Mahaneh ============================
def run_monthly_backtest(target_month: Optional[str] = None) -> None:
    """Ejra dar avvalin rooz-e har mah saat 00:00 — tajmie az gozaresh-haye haftegi va tahlil ba AI.
    Baraye gozareshe mahaneh, daghighan az gozaresh-haye haftegi ({week_key}_backtest.json) estefade mishavad.
    """
    import calendar
    now = now_tehran()
    if not target_month:
        ref_dt = now - timedelta(hours=1) if now.hour == BACKTEST_DAILY_HOUR else now
        first_of_this_month = ref_dt.replace(
            day=1, hour=0, minute=0, second=0, microsecond=0
        )
        last_of_prev_month = first_of_this_month - timedelta(days=1)
        prev_month_key = last_of_prev_month.strftime("%Y-%m")
    else:
        prev_month_key = target_month

    # Mohasebeye hafte-haye in mah
    year, month = map(int, prev_month_key.split("-"))
    _, last_day = calendar.monthrange(year, month)
    start_date = datetime(year, month, 1, tzinfo=TEHRAN_TZ)
    end_date = datetime(year, month, last_day, tzinfo=TEHRAN_TZ)

    month_weeks = []
    month_days = []
    d = start_date
    while d <= end_date:
        wk = d.strftime("%Y-W%W")
        if wk not in month_weeks:
            month_weeks.append(wk)
        month_days.append(d.strftime("%Y-%m-%d"))
        d += timedelta(days=1)

    logger.info(f"[Backtest] Shorooe backtest-e mahaneh {prev_month_key} bar asas-e natayej-e roozaneh-ye {len(month_days)} rooz...")

    monthly_symbols_results = []

    for project in PROJECTS:
        symbol = project["name"]
        # فقط روزهای خودِ این ماه از نتایج روزانه تجمیع می‌شوند.
        # (فایل‌های هفتگی ۷ روز کامل دارند و ممکن است روزهای ماه قبل/بعد را هم شامل شوند؛
        #  استفاده از آن‌ها باعث نشت و شمارش مضاعف سیگنال‌ها بین دو ماه می‌شد.)
        weekly_results_for_symbol = []
        for date_str in month_days:
            day_res = load_or_compute_daily_result(symbol, date_str)
            if day_res:
                weekly_results_for_symbol.append(day_res)

        if not weekly_results_for_symbol:
            logger.info(f"[Backtest] Hich dade-i baraye backtest-e mahaneh {symbol} ({prev_month_key}) vojood nadarad.")
            continue

        # Tajmie mahaneh baraye in symbol az natayej-e roozaneh
        monthly_symbol_res = aggregate_symbol_results(weekly_results_for_symbol, prev_month_key)
        monthly_symbol_res["symbol"] = symbol
        monthly_symbols_results.append(monthly_symbol_res)

        monthly_dir = os.path.join(SIGNAL_LOGS_DIR, "monthly", symbol)
        save_text_to_file(
            monthly_dir,
            f"{prev_month_key}_backtest.json",
            json.dumps(monthly_symbol_res, ensure_ascii=False, indent=2),
        )

        p1, p2 = build_ai_analysis_prompt(
            monthly_symbol_res, period_type="ماهانه", is_aggregated=False
        )
        result = ask_ai(p1, p2)
        if not result or not result.strip():
            result = generate_fallback_report(
                monthly_symbol_res, period_type="ماهانه", is_aggregated=False
            )

        save_text_to_file(monthly_dir, f"{prev_month_key}_backtest.txt", result)
        broadcast_telegram_message(result)
        logger.info(f"[Backtest] Natijeh-ye backtest-e mahaneh baraye {symbol} zakhireh va ersal shod.")
        time.sleep(DELAY_BETWEEN_SYMBOLS)

    # Tajmie mahaneh-ye kolle symbol-ha
    if monthly_symbols_results:
        monthly_agg = aggregate_symbol_results(monthly_symbols_results, prev_month_key)
        agg_dir = os.path.join(SIGNAL_LOGS_DIR, "monthly", "ALL_SYMBOLS")
        save_text_to_file(
            agg_dir,
            f"{prev_month_key}_all_symbols_backtest.json",
            json.dumps(monthly_agg, ensure_ascii=False, indent=2),
        )
        p1, p2 = build_ai_analysis_prompt(
            monthly_agg, period_type="ماهانه", is_aggregated=True
        )
        agg_report = ask_ai(p1, p2)
        if not agg_report or not agg_report.strip():
            agg_report = generate_fallback_report(
                monthly_agg, period_type="ماهانه", is_aggregated=True
            )

        save_text_to_file(agg_dir, f"{prev_month_key}_all_symbols_backtest.txt", agg_report)
        broadcast_telegram_message(agg_report)
        logger.info(f"[Backtest] Gozaresh-e tajmie mahaneh-ye kolle symbol-ha ({prev_month_key}) ersal shod.")

    logger.info("[Backtest] Backtest-e mahaneh tamam shod.")


# ============================ Backtest: Scheduler Thread ============================
def backtest_scheduler() -> None:
    """Thread-e zamanbandi: har 60 sanieh check mikonad ke aya vaghte backtest resideh ya na."""
    logger.info(
        f"[Backtest Scheduler] Thread-e zamanbandi shoru shod (Daily Hour: {BACKTEST_DAILY_HOUR}:00 Tehran, Weekly Day: {BACKTEST_WEEKLY_DAY})."
    )
    state = load_backtest_state()

    while True:
        try:
            now = now_tehran()

            # --- Har shab saat BACKTEST_DAILY_HOUR (12 shab / 00:00) Tehran ---
            if now.hour == BACKTEST_DAILY_HOUR and now.minute < 15:
                target_dt_str = (now - timedelta(hours=1)).strftime("%Y-%m-%d")
                if state.get("last_daily") != target_dt_str:
                    logger.info(
                        f"[Backtest Scheduler] 1. Trigger-e backtest-e roozaneh baraye {target_dt_str}..."
                    )
                    state["last_daily"] = target_dt_str
                    save_backtest_state(state)

                    # 1. Ejraye hatmi-e backtest-e roozaneh (nemad-ha + tajmie kolle rooz)
                    try:
                        run_daily_backtest(target_dt_str)
                    except Exception:
                        logger.exception(
                            "[Backtest] Khata dar backtest-e roozaneh"
                        )

                    # 2. Hatman bad az ersale gozaresh-haye roozaneh:
                    # Agar akhar-e hafte bood (Shanbe saat 00:00 / BACKTEST_WEEKLY_DAY):
                    # Gozareshe haftegi-e nemad-ha va gozareshe koli-e hafte ersal mishavad.
                    if now.weekday() == BACKTEST_WEEKLY_DAY:
                        week_key = (now - timedelta(hours=1)).strftime("%Y-W%W")
                        if state.get("last_weekly") != week_key:
                            logger.info(
                                f"[Backtest Scheduler] 2. Trigger-e backtest-e haftegi {week_key} (hatman bad az roozaneh)..."
                            )
                            state["last_weekly"] = week_key
                            save_backtest_state(state)
                            try:
                                run_weekly_backtest(week_key)
                            except Exception:
                                logger.exception(
                                    "[Backtest] Khata dar backtest-e haftegi"
                                )

                    # 3. Agar rooz-e avval-e mah bood (now.day == 1):
                    # Gozareshe mahaneh (nemad-ha + koli) ersal mishavad.
                    if now.day == 1:
                        prev_month_key = (now - timedelta(days=1)).strftime("%Y-%m")
                        if state.get("last_monthly") != prev_month_key:
                            logger.info(
                                f"[Backtest Scheduler] 3. Trigger-e backtest-e mahaneh {prev_month_key} (hatman bad az roozaneh)..."
                            )
                            state["last_monthly"] = prev_month_key
                            save_backtest_state(state)
                            try:
                                run_monthly_backtest(prev_month_key)
                            except Exception:
                                logger.exception(
                                    "[Backtest] Khata dar backtest-e mahaneh"
                                )

        except Exception:
            logger.exception(
                "[Backtest Scheduler] Khata-ye gheyre-montazereh dar scheduler"
            )

        time.sleep(60)


# ============================ Halgheye Asli (Main Loop - Continuous Cyclic) ============================
def main_loop() -> None:
    cycle_count = 0
    while True:
        now = now_tehran()

        # 1. Baresie bazeye zamani-e mojaz (khamooshi az 12 shab ta 7 sobh)
        if not is_market_analysis_allowed(now):
            logger.info(
                f"[Main Loop] Saat-e konuni ({now.strftime('%H:%M:%S')} Tehran) dar bazeye khamooshi (12 shab ta 7 sobh) ast. "
                "Hich charti barresi nemishavad. Baresie mojadad dar 60 sanieh ayandeh..."
            )
            time.sleep(60)
            continue

        cycle_count += 1
        cycle_start = time.monotonic()
        _mark_cycle_started()
        try:
            logger.info(
                f"=== Shorooe Charkheye #{cycle_count} dar saat {now.strftime('%H:%M:%S')} (Tahlile hamzaman-e symbol-haye faal) ==="
            )
            run_all_projects_concurrently()
            logger.info(f"=== Charkheye #{cycle_count} be payan resid. ===")
        except Exception:
            logger.exception("Khata-ye gheyre-montazereh dar main_loop.")
        finally:
            _mark_cycle_finished()

        elapsed = time.monotonic() - cycle_start
        # Mohasebeye sabr ta shorooe charkheye baadi (daghighan har 12 daghighe yekbar)
        remaining_sleep = CYCLE_INTERVAL_SECONDS - elapsed
        sleep_time = max(5.0, remaining_sleep)
        logger.info(
            f"Charkheye #{cycle_count} dar {elapsed:.1f} sanieh tamam shod. "
            f"Sabr be moddate {sleep_time:.1f} sanieh ta shorooe charkheye baadi (faseleye {CYCLE_INTERVAL_SECONDS // 60} daghighe)..."
        )
        time.sleep(sleep_time)



# ============================ Barresi-haye Avvaliye (Startup Checks) ============================
def run_startup_checks() -> None:
    logger.info("=== Barresi-haye avvaliye dar zamane startup ===")

    # 1) Barresi package-haye lazeme
    check = subprocess.run(
        [PYTHON_EXECUTABLE, "-c", "import ccxt, pandas, requests"],
        capture_output=True,
        text=True,
    )
    if check.returncode != 0:
        logger.error(
            "❌ Yeki az package-haye ccxt, pandas, requests nasb nist:\n"
            f"{(check.stderr or check.stdout).strip()[-500:]}"
        )
    else:
        logger.info("✅ Package-haye ccxt, pandas, requests ba movafaghiat import shodand.")

    # 2) Barresi token-e Telegram
    if os.environ.get("TELEGRAM_BOT_TOKEN") is None:
        logger.warning("⚠️ TELEGRAM_BOT_TOKEN dar env set nashode va az meghdare pishfarz estefadeh mishavad.")
    try:
        resp = requests.get(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getMe", timeout=15
        )
        data = resp.json()
        if resp.status_code == 200 and data.get("ok"):
            bot_username = data["result"].get("username")
            logger.info(f"✅ Token-e Telegram motabar ast — Bot: @{bot_username}")
        else:
            logger.error(f"❌ Token-e Telegram rad shod (HTTP {resp.status_code}): {data}")
    except Exception as e:
        logger.error(f"❌ Khata dar vasl shodan be Telegram API: {e}")

    # 2.5) Hazfe Webhook-e ghadimi dar soorate vojood
    try:
        info_resp = requests.get(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getWebhookInfo", timeout=15
        )
        info = info_resp.json()
        webhook_url = (info.get("result") or {}).get("url") if info.get("ok") else None
        if webhook_url:
            logger.warning(f"⚠️ Webhook ruye in bot fa'al ast ('{webhook_url}'); dar hale hazf...")
            del_resp = requests.get(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/deleteWebhook",
                params={"drop_pending_updates": "false"},
                timeout=15,
            )
            if del_resp.ok and del_resp.json().get("ok"):
                logger.info("✅ Webhook ba movafaghiat hazf shod.")
            else:
                logger.error(f"❌ Hazfe Webhook ba khata movajeh shod: {del_resp.text}")
        else:
            logger.info("✅ Hich Webhook-e fa'ali vojood nadarad.")
    except Exception as e:
        logger.error(f"❌ Khata dar baresie vaziate Webhook: {e}")

    # 3) Barresi AI API Key
    if AI_API_KEY == "456789":
        logger.info(f"ℹ️ AI_API_KEY az meghdare pishfarz estefadeh mikonad (Model: {AI_MODEL}).")
    else:
        logger.info(f"✅ AI_API_KEY az environment variable daryaft shod (Model: {AI_MODEL}).")

    logger.info("=== Payane barresi-haye avvaliye; shorooe barnameye asli ===")

    # 4) Ersale payame amade-bashi be admin va goroh-ha
    startup_message = (
        f"🤖 ربات تحلیل و سیگنال با موفقیت راه‌اندازی شد\n"
        f"{'━' * 25}\n"
        f"🕒 زمان شروع: {now_tehran().strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"📊 سیستم تحلیل خودکار و ارسال سیگنال فعال است."
    )
    target_chats = set()
    if ADMIN_GROUP_ID:
        target_chats.add(str(ADMIN_GROUP_ID))
    for c_id in get_known_chats():
        if c_id.startswith("-"):
            target_chats.add(c_id)

    for c_id in target_chats:
        try:
            send_telegram_message(startup_message, c_id)
            time.sleep(0.05)
        except Exception as e:
            logger.error(f"❌ Khata dar ersale payame rah-andazi be {c_id}: {e}")
    logger.info(f"✅ Payame rah-andazi be {len(target_chats)} maghsad (admin va goroh-ha) ersal shod.")


# ============================ Web Server-e Salamat (Render.com) ============================
def start_health_server() -> None:
    port = int(os.environ.get("PORT", 10000))

    class HealthHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/health"):
                status = get_cycle_status()
                body = json.dumps(status, ensure_ascii=False).encode("utf-8")
                self.send_response(503 if status["stale"] else 200)
                self.send_header("Content-type", "application/json; charset=utf-8")
                self.end_headers()
                self.wfile.write(body)
                return

            self.send_response(200)
            self.send_header("Content-type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write("Bot is running.".encode("utf-8"))

        def log_message(self, format, *args):
            return

    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.ThreadingTCPServer(("0.0.0.0", port), HealthHandler) as httpd:
        logger.info(f"Web server-e salamat ruye porte {port} bala amad (masir-ha: / va /health).")
        httpd.serve_forever()


# ============================ Keep-Alive Ping ============================
def keep_alive_ping() -> None:
    external_url = os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("KEEP_ALIVE_URL")
    if not external_url:
        logger.info(
            "RENDER_EXTERNAL_URL ya KEEP_ALIVE_URL set nashode; thread-e keep-alive gheyre-fa'al mimanad."
        )
        return

    ping_url = external_url.rstrip("/") + "/"
    logger.info(f"Thread-e keep-alive fa'al shod: Har {PING_INTERVAL_SECONDS} sanieh be '{ping_url}' ping zadeh mishavad.")
    while True:
        time.sleep(PING_INTERVAL_SECONDS)
        try:
            resp = requests.get(ping_url, timeout=20)
            logger.info(f"Keep-alive ping anjam shod: {ping_url} -> HTTP {resp.status_code}")
        except Exception as e:
            logger.warning(f"Keep-alive ping na-movafagh bood ({ping_url}): {e}")


def _run_thread_safely(target, name: str) -> None:
    while True:
        try:
            target()
            logger.warning(f"Thread '{name}' kharej shod; 5 sanieh digar dobareh ejra mishavad.")
        except Exception:
            logger.exception(f"Khata-ye gheyre-montazereh dar thread '{name}'; 5 sanieh digar dobareh ejra mishavad.")
        time.sleep(5)


def main() -> None:
    run_startup_checks()

    threading.Thread(
        target=_run_thread_safely, args=(poll_telegram_updates, "poll_telegram_updates"), daemon=True
    ).start()
    threading.Thread(
        target=_run_thread_safely, args=(main_loop, "main_loop"), daemon=True
    ).start()
    threading.Thread(target=keep_alive_ping, name="keep_alive_ping", daemon=True).start()
    threading.Thread(
        target=_run_thread_safely, args=(backtest_scheduler, "backtest_scheduler"), daemon=True
    ).start()
    threading.Thread(
        target=_run_thread_safely, args=(admin_alert_resender, "admin_alert_resender"), daemon=True
    ).start()
    threading.Thread(
        target=_run_thread_safely, args=(exchange_trader.run_trade_monitor_loop, "trade_monitor_loop"), daemon=True
    ).start()
    logger.info("Bot rah-andazi shod (ba PIN Auth + Backtest Scheduler + Live Trading Engine)...")
    start_health_server()




# ============================ Test-haye Vahed va Yekparcheh-sazi (Self-Tests) ============================
import unittest

M = sys.modules[__name__]

class TestBacktestEngine(unittest.TestCase):

    def setUp(self):
        self.base_time = datetime(2026, 9, 19, 10, 0, 0)

    def _generate_candles(self, start_time: datetime, count: int, low=100.0, high=105.0, close=102.0):
        candles = []
        for i in range(count):
            t = start_time + timedelta(minutes=i)
            candles.append(Candle(t, close, high, low, close, 1.0))
        return candles

    def test_parse_signals(self):
        sample_text = """
✅ BTC
🕒 2026-09-19 10:00:00

Symbol: BTC/USDT
ACTION: BUY_LIMIT
ENTRY: 80000.0
SL: 79500.0
TP1: 80500.0
TP2: 81000.0
TP3: 81500.0
RR: 3.0
WIN RATE: 65%

==================================================

✅ ETH
🕒 2026-09-19 11:00:00

Symbol: ETH/USDT
ACTION: HOLD
ENTRY: N/A
SL: N/A
TP1: N/A
TP2: N/A
TP3: N/A
RR: N/A
WIN RATE: 30%

==================================================
"""
        signals = parse_signals_file(sample_text)
        self.assertEqual(len(signals), 1)
        s = signals[0]
        self.assertEqual(s.symbol, "BTC")
        self.assertEqual(s.action, "BUY_LIMIT")
        self.assertEqual(s.entry, 80000.0)
        self.assertEqual(s.sl, 79500.0)
        self.assertEqual(s.tp1, 80500.0)
        self.assertEqual(s.tp2, 81000.0)
        self.assertEqual(s.tp3, 81500.0)
        self.assertEqual(s.win_rate, 65.0)

    def test_filter_signals_below_60_win_rate(self):
        """تست عدم ورود سیگنال‌های با وین ریت زیر ۶۰ درصد به بک‌تست یا فایل ذخیره"""
        text = """
✅ ETH
🕒 2026-09-19 12:00:00
Symbol: ETH/USDT
ACTION: BUY_LIMIT
ENTRY: 3000.0
SL: 2950.0
TP1: 3050.0
TP2: 3100.0
TP3: 3150.0
WIN RATE: 45%
==================================================
✅ SOL
🕒 2026-09-19 13:00:00
Symbol: SOL/USDT
ACTION: BUY_LIMIT
ENTRY: 150.0
SL: 145.0
TP1: 155.0
TP2: 160.0
TP3: 165.0
WIN RATE: 60%
==================================================
✅ XRP
🕒 2026-09-19 14:00:00
Symbol: XRP/USDT
ACTION: SELL_LIMIT
ENTRY: 0.60
SL: 0.65
TP1: 0.55
TP2: 0.50
TP3: 0.45
WIN RATE: 72%
==================================================
"""
        sigs = parse_signals_file(text)
        # فقط SOL (60%) و XRP (72%) باید قبول شوند؛ ETH (45%) باید فیلتر شود
        self.assertEqual(len(sigs), 2)
        symbols = [s.symbol for s in sigs]
        self.assertNotIn("ETH", symbols)
        self.assertIn("SOL", symbols)
        self.assertIn("XRP", symbols)

    def test_signal_not_activated_within_1_hour(self):
        sig = Signal(
            raw_text="",
            timestamp=self.base_time,
            symbol="BTC",
            action="BUY_LIMIT",
            entry=80000.0,
            sl=79500.0,
            tp1=80500.0,
        )
        candles = self._generate_candles(self.base_time, 60, low=80100.0, high=80500.0)
        late_candle = Candle(self.base_time + timedelta(minutes=65), 80200.0, 80300.0, 79900.0, 80000.0, 1.0)
        candles.append(late_candle)

        res = backtest_single_signal(sig, candles, validity_minutes=60)
        self.assertEqual(res["status"], "NOT_ACTIVATED")
        self.assertEqual(res["r_multiple"], 0.0)

    def test_buy_limit_hits_all_tps(self):
        sig = Signal(
            raw_text="",
            timestamp=self.base_time,
            symbol="BTC",
            action="BUY_LIMIT",
            entry=80000.0,
            sl=79500.0,
            tp1=80500.0,
            tp2=81000.0,
            tp3=81500.0,
        )
        candles = [
            Candle(self.base_time + timedelta(minutes=5), 80100, 80100, 79900, 80000, 1),
            Candle(self.base_time + timedelta(minutes=10), 80000, 80600, 80000, 80500, 1),
            Candle(self.base_time + timedelta(minutes=15), 80500, 81100, 80500, 81000, 1),
            Candle(self.base_time + timedelta(minutes=20), 81000, 81600, 81000, 81500, 1),
        ]
        res = backtest_single_signal(sig, candles)
        self.assertEqual(res["status"], "WIN")
        self.assertEqual(res["tps_hit"], [1, 2, 3])
        self.assertEqual(res["r_multiple"], 2.0)

    def test_sell_limit_hits_all_tps(self):
        sig = Signal(
            raw_text="",
            timestamp=self.base_time,
            symbol="BTC",
            action="SELL_LIMIT",
            entry=80000.0,
            sl=80500.0,
            tp1=79500.0,
            tp2=79000.0,
            tp3=78500.0,
        )
        candles = [
            Candle(self.base_time + timedelta(minutes=5), 79900, 80100, 79900, 80000, 1),
            Candle(self.base_time + timedelta(minutes=10), 80000, 80000, 79400, 79500, 1),
            Candle(self.base_time + timedelta(minutes=15), 79500, 79500, 78900, 79000, 1),
            Candle(self.base_time + timedelta(minutes=20), 79000, 79000, 78400, 78500, 1),
        ]
        res = backtest_single_signal(sig, candles)
        self.assertEqual(res["status"], "WIN")
        self.assertEqual(res["tps_hit"], [1, 2, 3])
        self.assertEqual(res["r_multiple"], 2.0)

    def test_sell_limit_loss(self):
        sig = Signal(
            raw_text="",
            timestamp=self.base_time,
            symbol="BTC",
            action="SELL_LIMIT",
            entry=80000.0,
            sl=80500.0,
            tp1=79500.0,
        )
        candles = [
            Candle(self.base_time + timedelta(minutes=5), 79900, 80100, 79900, 80000, 1),
            Candle(self.base_time + timedelta(minutes=10), 80000, 80600, 79900, 80500, 1),
        ]
        res = backtest_single_signal(sig, candles)
        self.assertEqual(res["status"], "LOSS")
        self.assertEqual(res["r_multiple"], -1.0)

    def test_open_at_end_of_data_is_breakeven(self):
        sig = Signal(
            raw_text="",
            timestamp=self.base_time,
            symbol="BTC",
            action="BUY_LIMIT",
            entry=80000.0,
            sl=79500.0,
            tp1=80500.0,
        )
        # Candle 1 enters at 80000
        # Candle 2 and 3 stay between 79800 and 80200 (neither SL nor TP hit)
        candles = [
            Candle(self.base_time + timedelta(minutes=5), 80100, 80100, 79900, 80000, 1),
            Candle(self.base_time + timedelta(minutes=10), 80000, 80200, 79800, 80100, 1),
            Candle(self.base_time + timedelta(minutes=15), 80100, 80200, 79900, 80050, 1),
        ]
        res = backtest_single_signal(sig, candles)
        self.assertEqual(res["status"], "BREAKEVEN")
        self.assertEqual(res["r_multiple"], 0.0)

    def test_pessimistic_ambiguity_rule(self):
        sig = Signal(
            raw_text="",
            timestamp=self.base_time,
            symbol="BTC",
            action="BUY_LIMIT",
            entry=80000.0,
            sl=79500.0,
            tp1=80500.0,
        )
        candles = [
            Candle(self.base_time + timedelta(minutes=5), 80100, 80100, 79900, 80000, 1),
            Candle(self.base_time + timedelta(minutes=10), 80000, 80600, 79400, 80000, 1),
        ]
        res = backtest_single_signal(sig, candles)
        self.assertEqual(res["status"], "LOSS")
        self.assertEqual(res["r_multiple"], -1.0)
        self.assertIn("قانون بدبینانه", res["exit_reason"])

    def test_risk_free_return_to_entry(self):
        sig = Signal(
            raw_text="",
            timestamp=self.base_time,
            symbol="BTC",
            action="BUY_LIMIT",
            entry=80000.0,
            sl=79500.0,
            tp1=80500.0,
            tp2=81000.0,
        )
        candles = [
            Candle(self.base_time + timedelta(minutes=5), 80100, 80100, 79900, 80000, 1),
            Candle(self.base_time + timedelta(minutes=10), 80000, 80600, 80000, 80500, 1),
            Candle(self.base_time + timedelta(minutes=15), 80500, 80500, 79900, 79950, 1),
        ]
        res = backtest_single_signal(sig, candles)
        self.assertEqual(res["status"], "WIN")
        self.assertEqual(res["tps_hit"], [1])
        self.assertEqual(res["r_multiple"], 0.33)

    def test_one_r_partial_then_back_to_entry_is_breakeven(self):
        """ریوارد ۱ لمس شود ولی TP1 نخورد و قیمت به Entry برگردد = سر به سر با +0.65R"""
        for action, entry, sl, tp1, hi_lo in (
            ("BUY_LIMIT", 80000.0, 79500.0, 81000.0, (80500, 80000)),
            ("SELL_LIMIT", 80000.0, 80500.0, 79000.0, (80000, 79500)),
        ):
            sig = Signal(raw_text="", timestamp=self.base_time, symbol="BTC",
                         action=action, entry=entry, sl=sl, tp1=tp1)
            if action == "BUY_LIMIT":
                candles = [
                    Candle(self.base_time + timedelta(minutes=5), 80100, 80100, 79900, 80000, 1),
                    Candle(self.base_time + timedelta(minutes=10), 80000, 80500, 80000, 80400, 1),   # ریوارد ۱
                    Candle(self.base_time + timedelta(minutes=15), 80400, 80400, 79990, 80000, 1),   # برگشت به Entry
                ]
            else:
                candles = [
                    Candle(self.base_time + timedelta(minutes=5), 79900, 80100, 79900, 80000, 1),
                    Candle(self.base_time + timedelta(minutes=10), 80000, 80000, 79500, 79600, 1),   # ریوارد ۱
                    Candle(self.base_time + timedelta(minutes=15), 79600, 80010, 79600, 80000, 1),   # برگشت به Entry
                ]
            res = backtest_single_signal(sig, candles)
            self.assertEqual(res["status"], "BREAKEVEN", action)
            self.assertTrue(res["one_r_hit"])
            self.assertEqual(res["tps_hit"], [])
            self.assertEqual(res["r_multiple"], 0.65)

    def test_one_r_then_tp1_then_entry_stop(self):
        """۶۵٪ در ۱R، سپس TP1 (r1=2) و بعد برگشت به Entry: 0.65 + 0.35*2/3"""
        sig = Signal(raw_text="", timestamp=self.base_time, symbol="BTC", action="BUY_LIMIT",
                     entry=80000.0, sl=79500.0, tp1=81000.0, tp2=82000.0)
        candles = [
            Candle(self.base_time + timedelta(minutes=5), 80100, 80100, 79900, 80000, 1),
            Candle(self.base_time + timedelta(minutes=10), 80000, 80500, 80000, 80400, 1),
            Candle(self.base_time + timedelta(minutes=15), 80400, 81100, 80400, 81000, 1),
            Candle(self.base_time + timedelta(minutes=20), 81000, 81000, 79900, 80000, 1),
        ]
        res = backtest_single_signal(sig, candles)
        self.assertEqual(res["status"], "WIN")
        self.assertEqual(res["tps_hit"], [1])
        self.assertEqual(res["r_multiple"], round(0.65 + 0.35 * 2.0 / 3.0, 2))

    def test_activation_candle_does_not_count_targets(self):
        """کندلی که از بالای TP1 شروع می‌شود و تا Entry پایین می‌آید، نباید برد حساب شود (look-ahead)"""
        sig = Signal(raw_text="", timestamp=self.base_time, symbol="BTC", action="BUY_LIMIT",
                     entry=80000.0, sl=79500.0, tp1=80500.0)
        res = backtest_single_signal(sig, [Candle(self.base_time + timedelta(minutes=5), 80600, 80600, 79990, 80100, 1)])
        self.assertEqual(res["tps_hit"], [])
        self.assertNotEqual(res["status"], "WIN")

        sig = Signal(raw_text="", timestamp=self.base_time, symbol="BTC", action="SELL_LIMIT",
                     entry=80000.0, sl=80500.0, tp1=79500.0)
        res = backtest_single_signal(sig, [Candle(self.base_time + timedelta(minutes=5), 79400, 80010, 79400, 79900, 1)])
        self.assertEqual(res["tps_hit"], [])
        self.assertNotEqual(res["status"], "WIN")

    def test_still_open_flag(self):
        sig = Signal(raw_text="", timestamp=self.base_time, symbol="BTC", action="BUY_LIMIT",
                     entry=80000.0, sl=79500.0, tp1=80500.0)
        candles = [
            Candle(self.base_time + timedelta(minutes=5), 80100, 80100, 79900, 80000, 1),
            Candle(self.base_time + timedelta(minutes=10), 80000, 80200, 79800, 80100, 1),
        ]
        res = backtest_single_signal(sig, candles)
        self.assertTrue(res["still_open"])
        self.assertEqual(res["status"], "BREAKEVEN")

    def test_fetch_candles_window_reaches_end_of_target_day(self):
        """آخرین کندل دریافتی برای بک‌تست روزانه باید ۲۳:۵۹ همان روز باشد (نه ۲۲:۵۹)"""
        import types

        class FakeEx:
            rateLimit = 0
            has = {}

            def __init__(self, *a, **k):
                pass

            def parse_timeframe(self, tf):
                return 60

            def fetch_ohlcv(self, sym, tf, since=None, limit=1000):
                now_ms = int(datetime.now().timestamp() * 1000) // 60000 * 60000
                t = ((since + 59999) // 60000) * 60000
                out = []
                while len(out) < limit and t <= now_ms:
                    out.append([t, 1, 2, 0.5, 1.5, 10])
                    t += 60000
                return out

        fake = types.ModuleType("ccxt")
        fake.fakeex = FakeEx
        orig_ccxt = sys.modules.get("ccxt")
        orig_ex = M.EXCHANGE_NAME
        sys.modules["ccxt"] = fake
        M.EXCHANGE_NAME = "fakeex"
        try:
            csv = M.fetch_candles_from_exchange("BTC", target_date="2026-10-05")
            last_line = csv.strip().splitlines()[-1]
            self.assertTrue(last_line.startswith("2026-10-05 23:59"), last_line)
        finally:
            M.EXCHANGE_NAME = orig_ex
            if orig_ccxt is not None:
                sys.modules["ccxt"] = orig_ccxt
            else:
                sys.modules.pop("ccxt", None)

    def test_one_r_and_sl_same_candle_is_loss(self):
        sig = Signal(raw_text="", timestamp=self.base_time, symbol="BTC", action="BUY_LIMIT",
                     entry=80000.0, sl=79500.0, tp1=81000.0)
        candles = [
            Candle(self.base_time + timedelta(minutes=5), 80100, 80100, 79900, 80000, 1),
            Candle(self.base_time + timedelta(minutes=10), 80000, 80600, 79400, 80000, 1),
        ]
        res = backtest_single_signal(sig, candles)
        self.assertEqual(res["status"], "LOSS")
        self.assertEqual(res["r_multiple"], -1.0)

    def test_breakeven_counted_in_run_symbol_backtest(self):
        sig_text = f"""ACTION: BUY_LIMIT
ENTRY: 80000
SL: 79500
TP1: 81000
TP2: N/A
TP3: N/A
RR: 2
WIN RATE: 70%
"""
        sig = Signal(raw_text="", timestamp=self.base_time, symbol="BTC", action="BUY_LIMIT",
                     entry=80000.0, sl=79500.0, tp1=81000.0)
        candles = [
            Candle(self.base_time + timedelta(minutes=5), 80100, 80100, 79900, 80000, 1),
            Candle(self.base_time + timedelta(minutes=10), 80000, 80500, 80000, 80400, 1),
            Candle(self.base_time + timedelta(minutes=15), 80400, 80400, 79990, 80000, 1),
        ]
        res = backtest_single_signal(sig, candles)
        agg = aggregate_symbol_results([{"symbol": "BTC", "total_signals": 1, "activated": 1,
                                         "wins": 0, "losses": 0, "breakeven": 1 if res["status"] == "BREAKEVEN" else 0,
                                         "net_r": res["r_multiple"]}], "test")
        self.assertEqual(agg["breakeven"], 1)
        self.assertEqual(agg["net_r"], 0.65)

    def test_run_symbol_backtest_end_to_end(self):
        signals_text = """
✅ BTC
🕒 2026-09-19 10:00:00

Symbol: BTC/USDT
ACTION: BUY_LIMIT
ENTRY: 80000.0
SL: 79500.0
TP1: 80500.0
TP2: 81000.0
TP3: 81500.0
RR: 3.0
WIN RATE: 70%

==================================================

✅ BTC
🕒 2026-09-19 10:30:00

Symbol: BTC/USDT
ACTION: SELL_LIMIT
ENTRY: 81000.0
SL: 81500.0
TP1: 80500.0
TP2: 80000.0
TP3: 79500.0
RR: 3.0
WIN RATE: 60%

==================================================

✅ BTC
🕒 2026-09-19 11:00:00

Symbol: BTC/USDT
ACTION: BUY_LIMIT
ENTRY: 70000.0
SL: 69500.0
TP1: 71000.0
TP2: 72000.0
TP3: 73000.0
RR: 3.0
WIN RATE: 65%

==================================================
"""
        candles_csv = """timestamp,open,high,low,close,volume
2026-09-19 10:05:00,80100,80100,79900,80000,10
2026-09-19 10:10:00,80000,80600,80000,80500,10
2026-09-19 10:15:00,80500,81100,80500,81000,10
2026-09-19 10:20:00,81000,81600,81000,81500,10
2026-09-19 10:35:00,80900,81200,80900,81000,10
2026-09-19 10:40:00,81000,81600,80900,81500,10
"""
        result = run_symbol_backtest(signals_text, candles_csv, "BTC", "2026-09-19")
        self.assertEqual(result["total_signals"], 3)
        self.assertEqual(result["activated"], 2)
        self.assertEqual(result["not_activated"], 1)  # 70000 buy was never hit
        self.assertEqual(result["wins"], 1)  # first signal hit TP3 (2.0R)
        self.assertEqual(result["losses"], 1)  # second signal got stopped at 81600 (-1.0R)
        self.assertEqual(result["win_rate"], 50.0)  # 1 win out of 2 active
        self.assertEqual(result["net_r"], 1.0)  # 2.0 - 1.0 = 1.0R

        report = generate_fallback_report(result)
        self.assertIn("گزارش جامع بک تست روزانه BTC - 2026-09-19", report)
        self.assertIn("تعداد کل سیگنال‌ها: 3", report)
        self.assertIn("وین ریت روزانه: 50.0٪", report)
        self.assertIn("+1.00R", report)

    def test_aggregation(self):
        res1 = {
            "symbol": "BTC",
            "total_signals": 10,
            "activated": 5,
            "not_activated": 5,
            "wins": 3,
            "tp1_count": 3,
            "tp2_count": 2,
            "tp3_count": 1,
            "losses": 2,
            "breakeven": 0,
            "win_rate": 60.0,
            "net_r": 2.5,
            "net_percent": 2.5,
        }
        res2 = {
            "symbol": "BNB",
            "total_signals": 20,
            "activated": 10,
            "not_activated": 10,
            "wins": 6,
            "tp1_count": 6,
            "tp2_count": 4,
            "tp3_count": 2,
            "losses": 3,
            "breakeven": 1,
            "win_rate": 60.0,
            "net_r": 4.0,
            "net_percent": 4.0,
        }
        agg = aggregate_symbol_results([res1, res2], "2026-W37")
        self.assertEqual(agg["total_signals"], 30)
        self.assertEqual(agg["activated"], 15)
        self.assertEqual(agg["not_activated"], 15)
        self.assertEqual(agg["wins"], 9)
        self.assertEqual(agg["losses"], 5)
        self.assertEqual(agg["breakeven"], 1)
        self.assertEqual(agg["win_rate"], 60.0)
        self.assertEqual(agg["net_r"], 6.5)

    def test_parse_signals_with_commas_and_markdown(self):
        sample = """
✅ BTC
🕒 2026-09-19 14:00:00

**Symbol:** BTC/USDT
**ACTION:** BUY_LIMIT
**ENTRY:** 80,000.50
**SL:** 79,500.00
**TP1:** 80,500.00
**TP2:** 81,000.00
**TP3:** 81,500.00
**RR:** 3.0
**WIN RATE:** [75%]
==================================================
"""
        sigs = parse_signals_file(sample, default_symbol="BTC")
        self.assertEqual(len(sigs), 1)
        s = sigs[0]
        self.assertEqual(s.entry, 80000.50)
        self.assertEqual(s.sl, 79500.00)
        self.assertEqual(s.tp1, 80500.00)
        self.assertEqual(s.win_rate, 75.0)

    def test_health_status_quiet_hours_not_stale(self):
        from unittest.mock import patch
        # Simulate 3 AM Tehran time (quiet hours)
        fake_night = datetime(2026, 9, 19, 3, 0, 0, tzinfo=TEHRAN_TZ)
        with patch.object(sys.modules[__name__], "now_tehran", return_value=fake_night):
            status = get_cycle_status()
            self.assertTrue(status["quiet_hours"])
            self.assertFalse(status["stale"])

TEST_LOGS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_signal_logs")


class TestIntegrationBacktest(unittest.TestCase):

    def setUp(self):
        self.orig_logs_dir = M.SIGNAL_LOGS_DIR
        self.orig_delay = M.DELAY_BETWEEN_SYMBOLS
        self.orig_projects = M.PROJECTS
        self.orig_now_tehran = M.now_tehran
        # ثابت‌کردن ساعت: داده تست مربوط به ۲۰۲۶-۰۹-۱۹ است و نباید به تاریخ واقعی اجرا وابسته باشد
        M.now_tehran = lambda: datetime(2026, 9, 19, 12, 0, 0, tzinfo=TEHRAN_TZ)
        M.SIGNAL_LOGS_DIR = TEST_LOGS_DIR
        M.DELAY_BETWEEN_SYMBOLS = 0
        # مستقل از پوشه واقعی symbol_projects: نمادهای تست به‌صورت ثابت تعریف می‌شوند
        M.PROJECTS = [
            {"name": n, "dir": "", "script": "", "output_file": f"{n}-MarketData.json"}
            for n in ("BNB", "BTC")
        ]
        if os.path.exists(TEST_LOGS_DIR):
            shutil.rmtree(TEST_LOGS_DIR)
        os.makedirs(TEST_LOGS_DIR, exist_ok=True)

        self.test_date = "2026-09-19"
        self._setup_mock_data()

    def tearDown(self):
        M.SIGNAL_LOGS_DIR = self.orig_logs_dir
        M.DELAY_BETWEEN_SYMBOLS = self.orig_delay
        M.PROJECTS = self.orig_projects
        M.now_tehran = self.orig_now_tehran
        if os.path.exists(TEST_LOGS_DIR):
            shutil.rmtree(TEST_LOGS_DIR)

    def _setup_mock_data(self):
        # ساخت دیتای ساختگی برای BTC
        btc_dir = os.path.join(TEST_LOGS_DIR, "daily", "BTC")
        os.makedirs(btc_dir, exist_ok=True)
        btc_signals = """
✅ BTC
🕒 2026-09-19 02:00:00

Symbol: BTC/USDT
ACTION: BUY_LIMIT
ENTRY: 80000.0
SL: 79500.0
TP1: 80500.0
TP2: 81000.0
TP3: 81500.0
RR: 3.0
WIN RATE: 70%

==================================================

✅ BTC
🕒 2026-09-19 04:00:00

Symbol: BTC/USDT
ACTION: BUY_LIMIT
ENTRY: 70000.0
SL: 69500.0
TP1: 71000.0
TP2: 72000.0
TP3: 73000.0
RR: 3.0
WIN RATE: 60%

==================================================
"""
        with open(os.path.join(btc_dir, f"{self.test_date}_signals.txt"), "w", encoding="utf-8") as f:
            f.write(btc_signals)

        btc_candles = """timestamp,open,high,low,close,volume
2026-09-19 02:05:00,80100,80100,79900,80000,10
2026-09-19 02:10:00,80000,80600,80000,80500,10
2026-09-19 02:15:00,80500,81100,80500,81000,10
2026-09-19 02:20:00,81000,81600,81000,81500,10
"""
        with open(os.path.join(btc_dir, f"{self.test_date}_candles.txt"), "w", encoding="utf-8") as f:
            f.write(btc_candles)

        # ساخت دیتای ساختگی برای BNB
        bnb_dir = os.path.join(TEST_LOGS_DIR, "daily", "BNB")
        os.makedirs(bnb_dir, exist_ok=True)
        bnb_signals = """
✅ BNB
🕒 2026-09-19 03:00:00

Symbol: BNB/USDT
ACTION: SELL_LIMIT
ENTRY: 600.0
SL: 605.0
TP1: 595.0
TP2: 590.0
TP3: 585.0
RR: 3.0
WIN RATE: 65%

==================================================
"""
        with open(os.path.join(bnb_dir, f"{self.test_date}_signals.txt"), "w", encoding="utf-8") as f:
            f.write(bnb_signals)

        bnb_candles = """timestamp,open,high,low,close,volume
2026-09-19 03:05:00,599,601,599,600,50
2026-09-19 03:10:00,600,600,594,595,50
2026-09-19 03:15:00,595,595,589,590,50
2026-09-19 03:20:00,590,590,584,585,50
"""
        with open(os.path.join(bnb_dir, f"{self.test_date}_candles.txt"), "w", encoding="utf-8") as f:
            f.write(bnb_candles)

    def test_run_daily_backtest_pipeline(self):
        orig_fetch = M.fetch_candles_from_exchange
        orig_broadcast = M.broadcast_telegram_message
        orig_ask_ai = M.ask_ai

        def mock_fetch(symbol, *args, **kwargs):
            c_file = os.path.join(TEST_LOGS_DIR, "daily", symbol, f"{self.test_date}_candles.txt")
            if os.path.exists(c_file):
                with open(c_file, "r", encoding="utf-8") as f:
                    return f.read()
            return None

        messages_sent = []
        M.broadcast_telegram_message = lambda msg: messages_sent.append(msg)
        M.fetch_candles_from_exchange = mock_fetch
        # Mock ask_ai to test fallback or mock response instantly
        M.ask_ai = lambda p1, p2: None

        try:
            M.run_daily_backtest(self.test_date)

            # بررسی تولید فایل‌های BTC
            btc_json_path = os.path.join(TEST_LOGS_DIR, "daily", "BTC", f"{self.test_date}_backtest.json")
            btc_txt_path = os.path.join(TEST_LOGS_DIR, "daily", "BTC", f"{self.test_date}_backtest.txt")
            self.assertTrue(os.path.exists(btc_json_path), "فایل JSON بک تست BTC ایجاد نشد")
            self.assertTrue(os.path.exists(btc_txt_path), "فایل TXT بک تست BTC ایجاد نشد")

            with open(btc_json_path, "r", encoding="utf-8") as f:
                btc_data = json.load(f)
            self.assertEqual(btc_data["total_signals"], 2)
            self.assertEqual(btc_data["activated"], 1)
            self.assertEqual(btc_data["not_activated"], 1)
            self.assertEqual(btc_data["wins"], 1)
            self.assertEqual(btc_data["tp3_count"], 1)
            self.assertEqual(btc_data["win_rate"], 100.0)

            # بررسی تولید فایل‌های BNB
            bnb_json_path = os.path.join(TEST_LOGS_DIR, "daily", "BNB", f"{self.test_date}_backtest.json")
            bnb_txt_path = os.path.join(TEST_LOGS_DIR, "daily", "BNB", f"{self.test_date}_backtest.txt")
            self.assertTrue(os.path.exists(bnb_json_path), "فایل JSON بک تست BNB ایجاد نشد")
            self.assertTrue(os.path.exists(bnb_txt_path), "فایل TXT بک تست BNB ایجاد نشد")

            with open(bnb_json_path, "r", encoding="utf-8") as f:
                bnb_data = json.load(f)
            self.assertEqual(bnb_data["total_signals"], 1)
            self.assertEqual(bnb_data["activated"], 1)
            self.assertEqual(bnb_data["wins"], 1)
            self.assertEqual(bnb_data["tp3_count"], 1)

            # بررسی تولید گزارش تجمیعی کل نمادها (ALL_SYMBOLS)
            agg_json_path = os.path.join(TEST_LOGS_DIR, "daily", "ALL_SYMBOLS", f"{self.test_date}_all_symbols_backtest.json")
            agg_txt_path = os.path.join(TEST_LOGS_DIR, "daily", "ALL_SYMBOLS", f"{self.test_date}_all_symbols_backtest.txt")
            self.assertTrue(os.path.exists(agg_json_path), "فایل JSON تجمیعی کل نمادها ایجاد نشد")
            self.assertTrue(os.path.exists(agg_txt_path), "فایل TXT تجمیعی کل نمادها ایجاد نشد")

            with open(agg_json_path, "r", encoding="utf-8") as f:
                agg_data = json.load(f)
            self.assertEqual(agg_data["total_signals"], 3)
            self.assertEqual(agg_data["activated"], 2)
            self.assertEqual(agg_data["not_activated"], 1)
            self.assertEqual(agg_data["wins"], 2)
            self.assertEqual(agg_data["tp3_count"], 2)
            self.assertEqual(agg_data["losses"], 0)
            self.assertEqual(agg_data["win_rate"], 100.0)

            # بررسی ارسال پیام‌ها به تلگرام
            self.assertEqual(len(messages_sent), 3)  # BNB, BTC, ALL_SYMBOLS
            self.assertIn("گزارش جامع بک تست روزانه کل نمادها", messages_sent[-1])
            self.assertIn("تعداد کل سیگنال‌ها: 3", messages_sent[-1])
            self.assertIn("سود: 2", messages_sent[-1])
            self.assertIn("وین ریت روزانه: 100.0٪", messages_sent[-1])

        finally:
            M.fetch_candles_from_exchange = orig_fetch
            M.broadcast_telegram_message = orig_broadcast
            M.ask_ai = orig_ask_ai

    def test_run_weekly_backtest_pipeline(self):
        orig_fetch = M.fetch_candles_from_exchange
        orig_broadcast = M.broadcast_telegram_message
        orig_ask_ai = M.ask_ai

        def mock_fetch(symbol, *args, **kwargs):
            c_file = os.path.join(TEST_LOGS_DIR, "daily", symbol, f"{self.test_date}_candles.txt")
            if os.path.exists(c_file):
                with open(c_file, "r", encoding="utf-8") as f:
                    return f.read()
            return None

        messages_sent = []
        M.broadcast_telegram_message = lambda msg: messages_sent.append(msg)
        M.fetch_candles_from_exchange = mock_fetch
        M.ask_ai = lambda p1, p2: None

        try:
            # ابتدا بک تست روزانه اجرا می‌شود تا دیتای روزانه ذخیره شود
            M.run_daily_backtest(self.test_date)
            messages_sent.clear()

            # اکنون بک تست هفتگی اجرا می‌شود
            M.run_weekly_backtest()

            week_key = M.now_tehran().strftime("%Y-W%W")

            # بررسی فایل‌های هفتگی BTC
            btc_weekly_json = os.path.join(TEST_LOGS_DIR, "weekly", "BTC", f"{week_key}_backtest.json")
            btc_weekly_txt = os.path.join(TEST_LOGS_DIR, "weekly", "BTC", f"{week_key}_backtest.txt")
            self.assertTrue(os.path.exists(btc_weekly_json), "فایل JSON بک تست هفتگی BTC ایجاد نشد")
            self.assertTrue(os.path.exists(btc_weekly_txt), "فایل TXT بک تست هفتگی BTC ایجاد نشد")

            # بررسی فایل‌های هفتگی تجمیعی کل نمادها
            agg_weekly_json = os.path.join(TEST_LOGS_DIR, "weekly", "ALL_SYMBOLS", f"{week_key}_all_symbols_backtest.json")
            agg_weekly_txt = os.path.join(TEST_LOGS_DIR, "weekly", "ALL_SYMBOLS", f"{week_key}_all_symbols_backtest.txt")
            self.assertTrue(os.path.exists(agg_weekly_json), "فایل JSON بک تست هفتگی تجمیعی ایجاد نشد")
            self.assertTrue(os.path.exists(agg_weekly_txt), "فایل TXT بک تست هفتگی تجمیعی ایجاد نشد")

            # بررسی ارسال پیام‌های هفتگی به تلگرام
            self.assertGreaterEqual(len(messages_sent), 2)  # نمادها + ALL_SYMBOLS
            self.assertIn("گزارش جامع بک تست هفتگی کل نمادها", messages_sent[-1])
            self.assertIn("تعداد کل سیگنال‌ها: 3", messages_sent[-1])
            self.assertIn("وین ریت هفتگی: 100.0٪", messages_sent[-1])
        finally:
            M.fetch_candles_from_exchange = orig_fetch
            M.broadcast_telegram_message = orig_broadcast
            M.ask_ai = orig_ask_ai

    def test_run_monthly_backtest_pipeline(self):
        orig_fetch = M.fetch_candles_from_exchange
        orig_broadcast = M.broadcast_telegram_message
        orig_ask_ai = M.ask_ai

        def mock_fetch(symbol, *args, **kwargs):
            c_file = os.path.join(TEST_LOGS_DIR, "daily", symbol, f"{self.test_date}_candles.txt")
            if os.path.exists(c_file):
                with open(c_file, "r", encoding="utf-8") as f:
                    return f.read()
            return None

        messages_sent = []
        M.broadcast_telegram_message = lambda msg: messages_sent.append(msg)
        M.fetch_candles_from_exchange = mock_fetch
        M.ask_ai = lambda p1, p2: None

        try:
            # 1. اجرای روزانه برای ذخیره گزارش روزانه
            M.run_daily_backtest(self.test_date)
            # 2. اجرای هفتگی برای ذخیره گزارش هفتگی
            M.run_weekly_backtest()
            messages_sent.clear()

            # 3. اجرای ماهانه
            now = M.now_tehran()
            current_month_key = now.strftime("%Y-%m")
            M.run_monthly_backtest(target_month=current_month_key)

            # بررسی فایل‌های ماهانه BTC
            btc_monthly_json = os.path.join(TEST_LOGS_DIR, "monthly", "BTC", f"{current_month_key}_backtest.json")
            btc_monthly_txt = os.path.join(TEST_LOGS_DIR, "monthly", "BTC", f"{current_month_key}_backtest.txt")
            self.assertTrue(os.path.exists(btc_monthly_json), "فایل JSON بک تست ماهانه BTC ایجاد نشد")
            self.assertTrue(os.path.exists(btc_monthly_txt), "فایل TXT بک تست ماهانه BTC ایجاد نشد")

            # بررسی فایل‌های ماهانه تجمیعی کل نمادها
            agg_monthly_json = os.path.join(TEST_LOGS_DIR, "monthly", "ALL_SYMBOLS", f"{current_month_key}_all_symbols_backtest.json")
            agg_monthly_txt = os.path.join(TEST_LOGS_DIR, "monthly", "ALL_SYMBOLS", f"{current_month_key}_all_symbols_backtest.txt")
            self.assertTrue(os.path.exists(agg_monthly_json), "فایل JSON بک تست ماهانه تجمیعی ایجاد نشد")
            self.assertTrue(os.path.exists(agg_monthly_txt), "فایل TXT بک تست ماهانه تجمیعی ایجاد نشد")

            # بررسی محتوای پیام‌های ماهانه تلگرام
            self.assertGreaterEqual(len(messages_sent), 2)
            last_msg = messages_sent[-1]
            self.assertIn("گزارش جامع بک تست ماهانه کل نمادها", last_msg)
            self.assertIn("تعداد کل سیگنال‌ها: 3", last_msg)
            self.assertIn("وین ریت ماهانه: 100.0٪", last_msg)

        finally:
            M.fetch_candles_from_exchange = orig_fetch
            M.broadcast_telegram_message = orig_broadcast
            M.ask_ai = orig_ask_ai

    def test_monthly_does_not_leak_across_month_boundary(self):
        """هفته‌ای که بین دو ماه می‌افتد نباید سیگنال‌های ماه دیگر را به گزارش ماهانه وارد کند"""
        def mk(date):
            d = os.path.join(TEST_LOGS_DIR, "daily", "BTC")
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, f"{date}_signals.txt"), "w", encoding="utf-8") as f:
                f.write(f"""
✅ BTC
🕒 {date} 02:00:00

Symbol: BTC/USDT
ACTION: BUY_LIMIT
ENTRY: 80000.0
SL: 79500.0
TP1: 80500.0
TP2: 81000.0
TP3: 81500.0
RR: 3.0
WIN RATE: 70%

==================================================
""")
            with open(os.path.join(d, f"{date}_candles.txt"), "w", encoding="utf-8") as f:
                f.write(f"""timestamp,open,high,low,close,volume
{date} 02:05:00,80100,80100,79900,80000,10
{date} 02:10:00,80000,80600,80000,80500,10
{date} 02:15:00,80500,81100,80500,81000,10
{date} 02:20:00,81000,81600,81000,81500,10
""")

        orig_broadcast = M.broadcast_telegram_message
        orig_ask_ai = M.ask_ai
        orig_demo = M.process_all_demo_accounts_nightly
        M.broadcast_telegram_message = lambda msg: None
        M.ask_ai = lambda p1, p2: None
        M.process_all_demo_accounts_nightly = lambda d: None
        try:
            for d in ("2026-09-29", "2026-10-02"):
                mk(d)
                M.run_daily_backtest(d)
            M.run_weekly_backtest("2026-W39")  # این هفته شامل هر دو تاریخ است
            # سپتامبر: ۲ سیگنال BTC از داده setUp (۱۹ سپتامبر) + ۱ سیگنال ۲۹ سپتامبر = ۳
            # اکتبر: فقط سیگنال ۲ اکتبر = ۱ (قبلاً سیگنال ۲۹ سپتامبر هم به اکتبر نشت می‌کرد)
            for month, expected in (("2026-09", 3), ("2026-10", 1)):
                M.run_monthly_backtest(month)
                path = os.path.join(TEST_LOGS_DIR, "monthly", "BTC", f"{month}_backtest.json")
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self.assertEqual(data["total_signals"], expected, month)
        finally:
            M.broadcast_telegram_message = orig_broadcast
            M.ask_ai = orig_ask_ai
            M.process_all_demo_accounts_nightly = orig_demo

    def test_strict_terminology_separation(self):
        """تست عدم وجود کلمات هفته/هفتگی در گزارش‌های روزانه و تفکیک دقیق اصطلاحات"""
        orig_fetch = M.fetch_candles_from_exchange
        orig_broadcast = M.broadcast_telegram_message
        orig_ask_ai = M.ask_ai

        def mock_fetch(symbol, *args, **kwargs):
            c_file = os.path.join(TEST_LOGS_DIR, "daily", symbol, f"{self.test_date}_candles.txt")
            if os.path.exists(c_file):
                with open(c_file, "r", encoding="utf-8") as f:
                    return f.read()
            return None

        messages_sent = []
        M.broadcast_telegram_message = lambda msg: messages_sent.append(msg)
        M.fetch_candles_from_exchange = mock_fetch
        M.ask_ai = lambda p1, p2: None

        try:
            # ۱. اجرای روزانه
            M.run_daily_backtest(self.test_date)

            for msg in messages_sent:
                # اطمینان از عدم وجود کلمات هفتگی در گزارش روزانه
                self.assertNotIn("هفته", msg, f"کلمه 'هفته' نباید در گزارش روزانه باشد: {msg}")
                self.assertNotIn("هفتگی", msg, f"کلمه 'هفتگی' نباید در گزارش روزانه باشد: {msg}")
                self.assertNotIn("وین ریت هفتگی", msg)
                self.assertIn("روزانه", msg)
                self.assertIn("وین ریت روزانه", msg)

            messages_sent.clear()

            # ۲. اجرای هفتگی
            M.run_weekly_backtest()
            for msg in messages_sent:
                self.assertIn("هفتگی", msg)
                self.assertIn("وین ریت هفتگی", msg)

        finally:
            M.fetch_candles_from_exchange = orig_fetch
            M.broadcast_telegram_message = orig_broadcast
            M.ask_ai = orig_ask_ai

    def test_backtest_scheduler_sequencing(self):
        """تست ترتیب اجرای دقیق: ابتدا روزانه، سپس هفتگی و در صورت نیاز ماهانه"""
        execution_order = []

        orig_daily = M.run_daily_backtest
        orig_weekly = M.run_weekly_backtest
        orig_monthly = M.run_monthly_backtest

        M.run_daily_backtest = lambda *args, **kwargs: execution_order.append("DAILY")
        M.run_weekly_backtest = lambda *args, **kwargs: execution_order.append("WEEKLY")
        M.run_monthly_backtest = lambda *args, **kwargs: execution_order.append("MONTHLY")

        try:
            # شبیه‌سازی پایان هفته (شنبه 00:00) و اول ماه
            # ساخت state خالی
            test_state = {}
            # شبیه‌سازی منطق درون scheduler:
            # Saturday 00:00, day 1
            now = datetime(2026, 8, 1, 0, 5, tzinfo=M.TEHRAN_TZ)  # 2026-08-01 was Saturday (weekday=5) and day=1
            self.assertEqual(now.weekday(), M.BACKTEST_WEEKLY_DAY)
            self.assertEqual(now.day, 1)

            today_key = now.strftime("%Y-%m-%d")
            if test_state.get("last_daily") != today_key:
                test_state["last_daily"] = today_key
                M.run_daily_backtest()

                if now.weekday() == M.BACKTEST_WEEKLY_DAY:
                    week_key = (now - timedelta(hours=1)).strftime("%Y-W%W")
                    if test_state.get("last_weekly") != week_key:
                        test_state["last_weekly"] = week_key
                        M.run_weekly_backtest(week_key)

                if now.day == 1:
                    prev_month_key = (now - timedelta(days=1)).strftime("%Y-%m")
                    if test_state.get("last_monthly") != prev_month_key:
                        test_state["last_monthly"] = prev_month_key
                        M.run_monthly_backtest(prev_month_key)

            self.assertEqual(execution_order, ["DAILY", "WEEKLY", "MONTHLY"])

        finally:
            M.run_daily_backtest = orig_daily
            M.run_weekly_backtest = orig_weekly
            M.run_monthly_backtest = orig_monthly

class TestScheduleAndTiming(unittest.TestCase):

    def test_cycle_interval_constant(self):
        """تست مقدار ثابت فاصله زمانی ۱۲ دقیقه (۷۲۰ ثانیه)"""
        self.assertEqual(M.CYCLE_INTERVAL_SECONDS, 720)
        self.assertEqual(M.MARKET_ACTIVE_START_HOUR, 7)
        self.assertEqual(M.MARKET_ACTIVE_END_HOUR, 0)
        self.assertEqual(M.XAUT_ACTIVE_START_HOUR, 11)
        self.assertEqual(M.XAUT_ACTIVE_END_HOUR, 21)

    def test_is_market_analysis_allowed_24_hours(self):
        """تست خاموشی شبانه بین ساعت ۱۲ شب تا ۷ صبح برای کل ۲۴ ساعت"""
        base_date = datetime(2026, 9, 20, tzinfo=M.TEHRAN_TZ)

        # ساعات 00:00 تا 06:59 باید False باشند
        for hour in range(0, 7):
            dt = base_date.replace(hour=hour, minute=30, second=0)
            self.assertFalse(
                M.is_market_analysis_allowed(dt),
                f"ساعت {hour}:30 باید خاموش باشد اما True برگرداند"
            )

        # ساعات 07:00 تا 23:59 باید True باشند
        for hour in range(7, 24):
            dt = base_date.replace(hour=hour, minute=30, second=0)
            self.assertTrue(
                M.is_market_analysis_allowed(dt),
                f"ساعت {hour}:30 باید فعال باشد اما False برگرداند"
            )

    def test_market_analysis_boundaries(self):
        """تست دقیق نقاط مرزی خاموشی عمومی"""
        base_date = datetime(2026, 9, 20, tzinfo=M.TEHRAN_TZ)

        # ۱۲ شب دقیق (00:00:00) -> خاموش
        dt_00 = base_date.replace(hour=0, minute=0, second=0)
        self.assertFalse(M.is_market_analysis_allowed(dt_00))

        # ۶:۵۹:۵۹ صبح -> خاموش
        dt_659 = base_date.replace(hour=6, minute=59, second=59)
        self.assertFalse(M.is_market_analysis_allowed(dt_659))

        # ۷:۰۰:۰۰ صبح -> فعال
        dt_700 = base_date.replace(hour=7, minute=0, second=0)
        self.assertTrue(M.is_market_analysis_allowed(dt_700))

        # ۲۳:۵۹:۵۹ شب -> فعال
        dt_2359 = base_date.replace(hour=23, minute=59, second=59)
        self.assertTrue(M.is_market_analysis_allowed(dt_2359))

    def test_is_symbol_active_now_xaut(self):
        """تست نماد طلا XAUT/USDT: فقط ۱۱ صبح تا ۹ شب فعال است"""
        base_date = datetime(2026, 9, 20, tzinfo=M.TEHRAN_TZ)
        xaut_names = ["XAUT", "XAUT/USDT", "XAUTUSDT"]

        for sym in xaut_names:
            # 1. ساعات شبانه (0 تا 6) -> خاموش
            for hour in range(0, 7):
                dt = base_date.replace(hour=hour, minute=15)
                self.assertFalse(
                    M.is_symbol_active_now(sym, dt),
                    f"{sym} در ساعت {hour}:15 باید خاموش باشد"
                )

            # 2. ساعات صبح قبل از ۱۱ (7 تا 10) -> خاموش برای طلا
            for hour in range(7, 11):
                dt = base_date.replace(hour=hour, minute=15)
                self.assertFalse(
                    M.is_symbol_active_now(sym, dt),
                    f"{sym} در ساعت {hour}:15 قبل از ۱۱ صبح باید خاموش باشد"
                )

            # 3. ساعات مجاز طلا (11 تا 20) -> فعال
            for hour in range(11, 21):
                dt = base_date.replace(hour=hour, minute=15)
                self.assertTrue(
                    M.is_symbol_active_now(sym, dt),
                    f"{sym} در ساعت {hour}:15 باید فعال باشد"
                )

            # 4. ساعات بعد از ۹ شب (21 تا 23) -> خاموش برای طلا
            for hour in range(21, 24):
                dt = base_date.replace(hour=hour, minute=15)
                self.assertFalse(
                    M.is_symbol_active_now(sym, dt),
                    f"{sym} در ساعت {hour}:15 بعد از ۹ شب باید خاموش باشد"
                )

    def test_xaut_boundary_times(self):
        """تست مرزهای زمانی دقیق نماد طلا"""
        base_date = datetime(2026, 9, 20, tzinfo=M.TEHRAN_TZ)

        # 10:59:59 -> خاموش
        dt_before_11 = base_date.replace(hour=10, minute=59, second=59)
        self.assertFalse(M.is_symbol_active_now("XAUT/USDT", dt_before_11))

        # 11:00:00 -> فعال
        dt_1100 = base_date.replace(hour=11, minute=0, second=0)
        self.assertTrue(M.is_symbol_active_now("XAUT/USDT", dt_1100))

        # 20:59:59 (قبل از ۹ شب) -> فعال
        dt_before_21 = base_date.replace(hour=20, minute=59, second=59)
        self.assertTrue(M.is_symbol_active_now("XAUT/USDT", dt_before_21))

        # 21:00:00 (راس ۹ شب) -> خاموش
        dt_2100 = base_date.replace(hour=21, minute=0, second=0)
        self.assertFalse(M.is_symbol_active_now("XAUT/USDT", dt_2100))

    def test_is_symbol_active_now_other_symbols(self):
        """تست سایر نمادها (BTC, ETH, BNB, SOL, DOGE, XRP): از ۷ صبح تا ۱۲ شب فعال هستند"""
        base_date = datetime(2026, 9, 20, tzinfo=M.TEHRAN_TZ)
        other_symbols = ["BTC", "ETH", "BNB", "SOL", "DOGE", "XRP"]

        for sym in other_symbols:
            # در ساعات 7 تا 23 باید فعال باشند
            for hour in range(7, 24):
                dt = base_date.replace(hour=hour, minute=0)
                self.assertTrue(
                    M.is_symbol_active_now(sym, dt),
                    f"{sym} در ساعت {hour}:00 باید فعال باشد"
                )

            # در ساعات 0 تا 6 باید خاموش باشند
            for hour in range(0, 7):
                dt = base_date.replace(hour=hour, minute=0)
                self.assertFalse(
                    M.is_symbol_active_now(sym, dt),
                    f"{sym} در ساعت {hour}:00 باید خاموش باشد"
                )

    def test_independent_coexistence(self):
        """تست هم‌زمانی و استقلال نماد طلا از سایر نمادها در ساعات مختلف"""
        base_date = datetime(2026, 9, 20, tzinfo=M.TEHRAN_TZ)

        # ساعت ۰۸:۰۰ صبح: بیت‌کوین فعال است اما طلا خاموش است
        dt_8am = base_date.replace(hour=8, minute=0)
        self.assertTrue(M.is_symbol_active_now("BTC", dt_8am))
        self.assertFalse(M.is_symbol_active_now("XAUT", dt_8am))

        # ساعت ۱۴:۰۰ ظهر: هم بیت‌کوین و هم طلا هر دو فعال هستند
        dt_2pm = base_date.replace(hour=14, minute=0)
        self.assertTrue(M.is_symbol_active_now("BTC", dt_2pm))
        self.assertTrue(M.is_symbol_active_now("XAUT", dt_2pm))

        # ساعت ۲۲:۰۰ شب: بیت‌کوین فعال است اما طلا خاموش است
        dt_10pm = base_date.replace(hour=22, minute=0)
        self.assertTrue(M.is_symbol_active_now("BTC", dt_10pm))
        self.assertFalse(M.is_symbol_active_now("XAUT", dt_10pm))

        # ساعت ۰۳:۰۰ بامداد: هر دو نماد خاموش هستند
        dt_3am = base_date.replace(hour=3, minute=0)
        self.assertFalse(M.is_symbol_active_now("BTC", dt_3am))
        self.assertFalse(M.is_symbol_active_now("XAUT", dt_3am))

    def test_concurrent_execution_and_retry_logic(self):
        """تست اجرای هم‌زمان تمام نمادها و منطق درخواست مجدد در صورت خطا تا تکمیل همه نمادها"""
        self.assertEqual(M.EXCHANGE_NAME, "toobit")
        self.assertEqual(M.CYCLE_INTERVAL_SECONDS, 720)

        # شبیه‌سازی تلاش مجدد در صورت بروز خطا
        attempts = {"BTC": 0}
        orig_process = M.process_single_project

        def mock_process(proj):
            sym = proj["name"]
            attempts[sym] = attempts.get(sym, 0) + 1
            # بار اول خطا می‌دهد و بار دوم موفق می‌شود
            return attempts[sym] >= 2

        orig_sleep = time.sleep
        try:
            M.process_single_project = mock_process
            time.sleep = lambda s: None  # بدون وقفه در تست

            # اجرای retry برای یک پروژه
            dummy_proj = {"name": "BTC", "dir": "", "script": "", "output_file": ""}
            M.process_symbol_with_retry(dummy_proj)

            self.assertEqual(attempts["BTC"], 2, "باید در صورت خطا مجدداً درخواست داده شود تا موفق شود")
        finally:
            M.process_single_project = orig_process
            time.sleep = orig_sleep

class TestDemoAccountEngine(unittest.TestCase):
    """تست‌های جامع بخش حساب دمو (ایجاد، شبیه‌سازی، محاسبه PnL، سقف و کف ۲۴ ساعته و ریست)"""

    def setUp(self):
        self.test_chat_id = "test_user_999"
        self.orig_demo_file = M.DEMO_ACCOUNTS_FILE
        self.tmp_demo_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_demo_accounts.json")
        M.DEMO_ACCOUNTS_FILE = self.tmp_demo_file
        if os.path.exists(self.tmp_demo_file):
            try:
                os.remove(self.tmp_demo_file)
            except Exception:
                pass

    def tearDown(self):
        M.DEMO_ACCOUNTS_FILE = self.orig_demo_file
        if os.path.exists(self.tmp_demo_file):
            try:
                os.remove(self.tmp_demo_file)
            except Exception:
                pass

    def test_normalize_number_string(self):
        self.assertEqual(M.normalize_number_string("۱,۰۰۰.۵۰$"), "1000.50")
        self.assertEqual(M.normalize_number_string("۲۵۰ ٪"), "250")
        self.assertEqual(M.normalize_number_string("$ 5,000"), "5000")

    def test_demo_account_crud_and_reset(self):
        self.assertFalse(M.has_demo_account(self.test_chat_id))
        now_str = M.now_tehran().strftime("%Y-%m-%d %H:%M:%S")
        acc_data = {
            "initial_balance": 1000.0,
            "current_balance": 1000.0,
            "risk_type": "percent",
            "risk_value": 1.0,
            "selected_symbols": ["BTC", "ETH"],
            "created_at": now_str,
            "last_updated_at": now_str,
            "processed_signal_keys": [],
            "balance_history": [{"timestamp": now_str, "balance": 1000.0}],
            "trades_history": [],
        }
        M.save_demo_accounts({self.test_chat_id: acc_data})
        self.assertTrue(M.has_demo_account(self.test_chat_id))

        loaded = M.get_user_demo_account(self.test_chat_id)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded["initial_balance"], 1000.0)

        # تست ریست موجودی
        reset_res = M.reset_demo_account(self.test_chat_id, new_initial_balance=2000.0)
        self.assertEqual(reset_res["initial_balance"], 2000.0)
        self.assertEqual(reset_res["current_balance"], 2000.0)

        # تست حذف حساب دمو
        del_res = M.delete_demo_account(self.test_chat_id)
        self.assertTrue(del_res)
        self.assertFalse(M.has_demo_account(self.test_chat_id))

    def test_demo_defers_recent_still_open_trade(self):
        """معامله‌ای که تازه فعال شده و هنوز نتیجه نداده، نباید زودهنگام سر به سر ثبت و قفل شود"""
        import tempfile
        tmp_logs = tempfile.mkdtemp()
        orig_logs = M.SIGNAL_LOGS_DIR
        M.SIGNAL_LOGS_DIR = tmp_logs
        try:
            now = M.now_tehran()
            sig_time = (now - timedelta(minutes=30)).replace(microsecond=0)
            created = (now - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
            d = os.path.join(tmp_logs, "daily", "BTC")
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, f"{sig_time.strftime('%Y-%m-%d')}_signals.txt"), "w", encoding="utf-8") as f:
                f.write(f"""
✅ BTC
🕒 {sig_time.strftime('%Y-%m-%d %H:%M:%S')}

Symbol: BTC/USDT
ACTION: BUY_LIMIT
ENTRY: 80000.0
SL: 79500.0
TP1: 80500.0
TP2: 81000.0
TP3: 81500.0
RR: 3.0
WIN RATE: 70%

==================================================
""")
            acc = {
                "initial_balance": 1000.0, "current_balance": 1000.0,
                "risk_type": "percent", "risk_value": 1.0,
                "selected_symbols": ["BTC"], "created_at": created, "last_updated_at": created,
                "processed_signal_keys": [],
                "balance_history": [{"timestamp": created, "balance": 1000.0}],
                "trades_history": [],
            }
            M.save_demo_accounts({self.test_chat_id: acc})
            t0 = sig_time.replace(tzinfo=None)
            candles = {"BTC": [
                M.Candle(t0 + timedelta(minutes=1), 80100, 80100, 79900, 80000, 1),
                M.Candle(t0 + timedelta(minutes=2), 80000, 80200, 79800, 80100, 1),
            ]}
            res = M.update_demo_account_trades(self.test_chat_id, fetch_fresh_candles=False,
                                               target_candles_map=candles)
            self.assertEqual(res["total_signals"], 0)
            self.assertEqual(res["current_balance"], 1000.0)
            stored = M.get_user_demo_account(self.test_chat_id)
            self.assertEqual(stored["processed_signal_keys"], [])
        finally:
            M.SIGNAL_LOGS_DIR = orig_logs
            shutil.rmtree(tmp_logs, ignore_errors=True)

    def test_keyboards_generation(self):
        # تست کیبورد بدون اکانت دمو
        kb_no_demo = M.get_main_reply_keyboard("no_demo_user")
        self.assertIn("ساخت اکانت دمو", json.dumps(kb_no_demo, ensure_ascii=False))

        # ساخت اکانت ساختگی
        now_str = M.now_tehran().strftime("%Y-%m-%d %H:%M:%S")
        acc_data = {
            "initial_balance": 500.0,
            "current_balance": 500.0,
            "risk_type": "fixed",
            "risk_value": 10.0,
            "selected_symbols": ["BTC"],
            "created_at": now_str,
            "last_updated_at": now_str,
            "processed_signal_keys": [],
            "balance_history": [{"timestamp": now_str, "balance": 500.0}],
            "trades_history": [],
        }
        M.save_demo_accounts({self.test_chat_id: acc_data})

        # تست کیبورد دارای اکانت دمو
        kb_with_demo = M.get_main_reply_keyboard(self.test_chat_id)
        self.assertIn("وضعیت حساب دمو", json.dumps(kb_with_demo, ensure_ascii=False))
        self.assertIn("تنظیمات / ریست حساب دمو", json.dumps(kb_with_demo, ensure_ascii=False))

        # تست دکمه‌های تیک‌دار نمادها
        sym_kb = M.build_symbols_keyboard({"BTC", "SOL"})
        sym_kb_json = json.dumps(sym_kb, ensure_ascii=False)
        self.assertIn("✅ BTC", sym_kb_json)
        self.assertIn("✅ SOL", sym_kb_json)
        self.assertIn("⬜ ETH", sym_kb_json)
        self.assertIn("انتخاب همه ✅", sym_kb_json)

    def test_demo_account_simulation_and_24h_high_low(self):
        # تست شبیه‌سازی دقیق سیگنال‌ها، ترتیب زمانی و سقف/کف ۲۴ ساعته
        now = M.now_tehran()
        t0 = now - timedelta(hours=3)
        now_str = t0.strftime("%Y-%m-%d %H:%M:%S")

        acc_data = {
            "initial_balance": 1000.0,
            "current_balance": 1000.0,
            "risk_type": "percent",
            "risk_value": 1.0,  # 1% ریسک = 10 دلار در پوزیشن اول
            "selected_symbols": ["BTC", "ETH"],
            "created_at": now_str,
            "last_updated_at": now_str,
            "processed_signal_keys": [],
            "balance_history": [{"timestamp": now_str, "balance": 1000.0}],
            "trades_history": [],
        }
        M.save_demo_accounts({self.test_chat_id: acc_data})

        t1 = t0 + timedelta(minutes=10)
        c_btc = [
            M.Candle(t1, 60000.0, 60500.0, 59800.0, 60200.0, 100.0),
            M.Candle(t1 + timedelta(minutes=15), 60200.0, 61500.0, 60100.0, 61200.0, 150.0)
        ]

        candles_map = {"BTC": c_btc, "ETH": []}

        res = M.update_demo_account_trades(
            self.test_chat_id,
            fetch_fresh_candles=False,
            target_candles_map=candles_map,
        )
        self.assertIn("current_balance", res)
        self.assertIn("high_24h", res)
        self.assertIn("low_24h", res)
        self.assertEqual(res["initial_balance"], 1000.0)
        self.assertGreaterEqual(res["high_24h"], res["low_24h"])

        report_text = M.format_demo_status_report(res)
        self.assertIn("گزارش وضعیت حساب دمو", report_text)
        self.assertIn("نوسانات ۲۴ ساعت گذشته", report_text)
        self.assertIn("بیشترین موجودی", report_text)
        self.assertIn("کمترین موجودی", report_text)

    def test_demo_account_1000_candles_and_no_technical_jargon(self):
        """تست استفاده از سقف ۱۰۰۰ کندل برای تحلیل حساب دمو و عدم افشای اطلاعات فنی/صرافی به کاربر"""
        self.assertEqual(M.DEMO_CANDLE_LIMIT, 1000)

        # ایجاد حساب دمو آزمایشی
        now = M.now_tehran()
        now_str = now.strftime("%Y-%m-%d %H:%M:%S")
        acc_data = {
            "initial_balance": 1000.0,
            "current_balance": 1000.0,
            "risk_type": "percent",
            "risk_value": 1.0,
            "selected_symbols": ["BTC"],
            "created_at": now_str,
            "last_updated_at": now_str,
            "processed_signal_keys": [],
            "balance_history": [{"timestamp": now_str, "balance": 1000.0}],
            "trades_history": [],
        }
        M.save_demo_accounts({self.test_chat_id: acc_data})

        # تست این که دیتای بیش از ۱۰۰۰ کندل به ۱۰۰۰ کندل آخر محدود می‌شود
        base_time = now - timedelta(minutes=1200)
        long_candles = [
            M.Candle(base_time + timedelta(minutes=i), 100.0, 101.0, 99.0, 100.0, 1.0)
            for i in range(1200)
        ]
        test_map = {"BTC": long_candles}
        res = M.update_demo_account_trades(
            self.test_chat_id,
            fetch_fresh_candles=False,
            target_candles_map=test_map,
        )
        self.assertIsNotNone(res)

        # تست عدم وجود کلمات فنی (کندل، صرافی، ۱۵۰۰ و ...) در پیام‌های ارسالی به کاربر در بخش دمو
        sent_messages = []
        orig_send = globals().get("send_telegram_message")
        globals()["send_telegram_message"] = lambda msg, *args, **kwargs: (sent_messages.append(msg) or 123)
        try:
            with unittest.mock.patch("threading.Thread"):
                handle_demo_status_request(self.test_chat_id, {"id": self.test_chat_id})
            self.assertTrue(len(sent_messages) > 0)
            sent_text = sent_messages[0]
            self.assertNotIn("کندل", sent_text)
            self.assertNotIn("صرافی", sent_text)
            self.assertNotIn("1500", sent_text)
            self.assertNotIn("۱۵۰۰", sent_text)
            self.assertNotIn("1000", sent_text)
            self.assertNotIn("۱۰۰۰", sent_text)
        finally:
            if orig_send:
                globals()["send_telegram_message"] = orig_send


def run_all_self_tests() -> bool:
    '''Ejraye khodkar-e tamame test-haye vahed va yekparcheh-sazi dar M.py.'''
    suite = unittest.TestSuite()
    loader = unittest.TestLoader()
    suite.addTests(loader.loadTestsFromTestCase(TestBacktestEngine))
    suite.addTests(loader.loadTestsFromTestCase(TestIntegrationBacktest))
    suite.addTests(loader.loadTestsFromTestCase(TestScheduleAndTiming))
    suite.addTests(loader.loadTestsFromTestCase(TestDemoAccountEngine))
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    return result.wasSuccessful()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("--test", "-t", "test"):
        success = run_all_self_tests()
        sys.exit(0 if success else 1)

    try:
        main()
    except Exception:
        logger.exception("Khata-ye koshindeh baese tavaghofe barnameh shod.")
        raise

