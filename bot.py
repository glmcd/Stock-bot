"""
The trading part of the paper trading bot (FAKE MONEY ONLY).

Open app.py to use it. Each test has its own folder inside "tests", with its own
keys, rules, and results, and trades in its own Alpaca paper account.
"""
import csv
import json
import os
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

# Locked to Alpaca's fake-money server. This is deliberately not a setting.
PAPER_URL = "https://paper-api.alpaca.markets"
DATA_URL = "https://data.alpaca.markets"   # prices only, nothing can be bought here

VERSION = "49"      # has to match app.py, so the app never updates only one of the two files
HERE = Path(__file__).resolve().parent

DEFAULT_RULES = {
    "auto_pick": True, "auto_max_stocks": 4, "auto_max_coins": 2, "symbols": [], "sell_only": [],
    "weekly_buy_dollars": 50, "sell_if_up_percent": 5, "sell_if_down_percent": 5,
    "trail_percent": 0, "max_dollars_per_symbol": 500, "max_total_dollars": 1000, "daily_loss_limit_dollars": 100,
    "total_loss_percent": 20, "auto_group_percent": 100, "auto_wait_days": 7,
    "max_buys_per_day": 50, "broker_stops": True, "daily_loss_sells": False,
    "auto_size_by_risk": False, "also_mine": False,
    "check_every_seconds": 60, "risk_level": "aggressive",
    "strategy": "momentum", "dip_percent": 3, "hold_days": 10,
}
# The numbers each strategy starts with. They can be changed on the Rules tab.
STRATEGIES = {
    "momentum": {"sell_if_up_percent": 5, "sell_if_down_percent": 5, "trail_percent": 0},
    "dip": {"sell_if_up_percent": 4, "sell_if_down_percent": 6, "trail_percent": 0,
            "dip_percent": 3, "hold_days": 10},
}
RISK_LEVELS = ("safe", "moderate", "aggressive")


WAIT_DAYS = 7           # the usual wait before buying something again


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(f"{status}: {message}")
        self.status = status


def write_file(path, text):
    """Replace a file in one step, so a crash can't leave half of it."""
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(text, encoding="utf-8")
    for attempt in range(20):
        try:
            os.replace(temp, path)
            return
        except PermissionError:         # Windows refuses while the page is reading the file
            if attempt == 19:
                raise
            time.sleep(0.05)


class Files:
    """Everything one test keeps on disk."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.info = self.folder / "test.json"
        self.config = self.folder / "config.json"
        self.keys = self.folder / "paper_keys.json"
        self.start = self.folder / "start.json"
        self.trades = self.folder / "trades.csv"
        self.activity = self.folder / "bot.log"
        self.picks = self.folder / "picks.json"
        self.last = self.folder / "last_check.txt"
        self.recaps = self.folder / "recaps.json"          # one snapshot per trading day
        self.by_hand = self.folder / "sold_by_hand.json"    # trades the bot hasn't noted yet
        self.late = self.folder / "late_orders.json"        # orders that hadn't finished when last seen
        self.fills = self.folder / "fills.json"             # Alpaca's own record of trades, for taxes
        self.hand_lock = threading.Lock()
        self.on_sold_out = None                             # called when the test sold everything and stopped
        self.no_buying = self.folder / "buying_paused.txt"  # there while the person has paused buying
        self.sell_all = self.folder / "sell_everything.txt" # a request from the page: "sell" or "cancel"
        self.wake = threading.Event()                       # set to make the bot look right away
        self.scan_at = None                                 # when the next scan is due, for the page
        self.history = self.folder / "history.csv"      # account value over time

    def log(self, message):
        line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {message}"
        with self.activity.open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    def load_config(self):
        try:
            cfg = json.loads(self.config.read_text(encoding="utf-8"))
        except FileNotFoundError:
            cfg = dict(DEFAULT_RULES)
        except json.JSONDecodeError as e:
            sys.exit(f"config.json has a typo near line {e.lineno}: {e.msg}")
        return check_config(cfg)

    def save_config(self, cfg):
        write_file(self.config, json.dumps(cfg, indent=2) + "\n")

    def load_picks(self):
        """What the bot is keeping track of, with a default for anything an older version didn't save."""
        try:
            saved = json.loads(self.picks.read_text(encoding="utf-8"))
        except FileNotFoundError:
            saved = {}
        return {"picks": {}, "mine": {}, "wait": {}, "highs": {}, "stops": {}, "closing": False,
                "paused": "", "buys": ["", 0], **saved}

    def note_hand_trade(self, side, symbol):
        """Saved on disk, so the bot knows about it even if the app closes first."""
        with self.hand_lock:
            write_file(self.by_hand, json.dumps(self.hand_trades() + [[side, symbol]]))

    def hand_trades(self):
        try:
            saved = json.loads(self.by_hand.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [["sell", t] if isinstance(t, str) else t for t in saved]    # older files list sales only

    def load_recaps(self):
        try:
            return json.loads(self.recaps.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def record_value(self, equity):
        """Remember the account value every 10 minutes, for the graph."""
        try:
            recent = time.time() - self.history.stat().st_mtime < 600
        except FileNotFoundError:
            recent = False
        if not recent:
            with self.history.open("a", encoding="utf-8") as f:
                f.write(f"{int(time.time())},{equity}\n")

    def last_check(self):
        """(time, account value) of the last check that worked."""
        try:
            saved = json.loads(self.last.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None, None
        return (saved["time"], saved["equity"]) if isinstance(saved, dict) else (float(saved), None)


def check_config(cfg):
    cfg.setdefault("sell_only", [])
    cfg.setdefault("max_total_dollars", 2000)
    cfg.setdefault("auto_pick", True)
    if cfg.setdefault("risk_level", "aggressive") not in RISK_LEVELS:
        sys.exit('config.json: "risk_level" must be "safe", "moderate", or "aggressive"')
    if cfg.setdefault("strategy", "momentum") not in STRATEGIES:
        sys.exit('config.json: "strategy" must be "momentum" or "dip"')
    dip, days = cfg.setdefault("dip_percent", 3), cfg.setdefault("hold_days", 10)
    if isinstance(dip, bool) or not isinstance(dip, (int, float)) or not 0 < dip <= 50:
        sys.exit('config.json: "dip_percent" must be above 0 and at most 50')
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 40:
        sys.exit('config.json: "hold_days" must be a whole number from 1 to 40')
    trail = cfg.setdefault("trail_percent", 0)      # 0 means sell as soon as it is up enough
    if isinstance(trail, bool) or not isinstance(trail, (int, float)) or not 0 <= trail <= 50:
        sys.exit('config.json: "trail_percent" must be from 0 to 50')
    forever = (cfg.get("sell_if_down_percent") or 0) >= 100     # buy and hold: never sells
    for name, default, low, high in (("total_loss_percent", 0 if forever else 20, 0, 90),
                                     ("auto_group_percent", 100, 1, 100)):
        value = cfg.setdefault(name, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            sys.exit(f'config.json: "{name}" must be from {low} to {high}')
    for name, default in (("broker_stops", not forever), ("daily_loss_sells", False),
                          ("auto_size_by_risk", False), ("also_mine", False)):
        if not isinstance(cfg.setdefault(name, default), bool):
            sys.exit(f'config.json: "{name}" must be true or false')
    if cfg.setdefault("max_buys_per_day", 50) is True or not isinstance(cfg["max_buys_per_day"], int) \
            or cfg["max_buys_per_day"] < 1:
        sys.exit('config.json: "max_buys_per_day" must be a whole number, 1 or more')
    for name, default in (("auto_max_stocks", 4), ("auto_max_coins", 2), ("auto_wait_days", WAIT_DAYS)):
        value = cfg.setdefault(name, default)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            sys.exit(f'config.json: "{name}" must be a whole number, 0 or more')
    for name in ("symbols", "sell_only"):
        value = cfg.get(name)
        if (not isinstance(value, list)
                or not all(isinstance(s, str) and s.strip() for s in value)):
            sys.exit(f'config.json: "{name}" must be a list such as ["SPY", "BTC/USD"]')
        cfg[name] = list(dict.fromkeys(s.strip().upper() for s in value))

    for name in ("weekly_buy_dollars", "sell_if_up_percent", "sell_if_down_percent",
                 "max_dollars_per_symbol", "max_total_dollars", "daily_loss_limit_dollars", "check_every_seconds"):
        value = cfg.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not value > 0:
            sys.exit(f'config.json: "{name}" must be a number above 0')
    if cfg["weekly_buy_dollars"] > cfg["max_dollars_per_symbol"]:
        sys.exit("config.json: weekly_buy_dollars is larger than max_dollars_per_symbol")
    cfg["check_every_seconds"] = max(15, cfg["check_every_seconds"])
    return cfg


def is_coin(symbol):
    return "/" in symbol            # coins are written BTC/USD, stocks SPY


def plain(symbol):
    return symbol.replace("/", "")  # Alpaca lists a BTC/USD holding as BTCUSD


# ---------- Alpaca connection ----------

STOP_ID = "bot-stop-"
FINISHED = ("filled", "canceled", "expired", "rejected", "replaced", "done_for_day")


def is_stop(order):
    return str(order.get("client_order_id") or "").startswith(STOP_ID)


def in_steps(price, step):
    """Round down to a price the exchange accepts."""
    if not step or float(step) <= 0:
        return f"{Decimal(f'{price:.6g}'):f}"
    step = Decimal(str(step))
    return f"{(Decimal(str(price)) / step).to_integral_value(ROUND_DOWN) * step:f}"


class Alpaca:
    def __init__(self, key, secret):
        self.headers = {
            "APCA-API-KEY-ID": key,
            "APCA-API-SECRET-KEY": secret,
            "Content-Type": "application/json",
        }

    def call(self, method, path, query=None, body=None, base=None):
        url = (base or PAPER_URL) + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(url, data=data, headers=self.headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.loads(response.read() or b"null")
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")
            try:
                text = json.loads(text).get("message", text)
            except (ValueError, AttributeError):
                pass
            raise ApiError(e.code, text[:300]) from None

    def account(self):
        return self.call("GET", "/v2/account")

    def clock(self):
        return self.call("GET", "/v2/clock")

    def positions(self):
        return {plain(p["symbol"]): p for p in self.call("GET", "/v2/positions")}

    def all_open(self):
        return self.call("GET", "/v2/orders", {"status": "open", "limit": 500})

    def open_orders(self, symbol):
        """Orders still in progress, not counting hard stops that are just waiting."""
        return [o for o in self.all_open() if plain(o["symbol"]) == plain(symbol) and not is_stop(o)]

    def cancel(self, order_id):
        try:
            self.call("DELETE", f"/v2/orders/{order_id}")
        except ApiError as e:
            if e.status not in (404, 422):      # already finished
                raise

    def clear_stop(self, symbol):
        """Take away the hard stop, which holds the shares. False if it sold, or isn't gone yet."""
        for order in self.all_open():
            if is_stop(order) and plain(order["symbol"]) == plain(symbol):
                self.cancel(order["id"])
                for _ in range(10):
                    order = self.order(order["id"])
                    if order["status"] in FINISHED:
                        break
                    time.sleep(0.5)
                if order["status"] not in FINISHED or float(order.get("filled_qty") or 0) > 0:
                    return False
        return True

    def submit_stop(self, symbol, qty, level):
        """Leave a sell order at the broker, so it works even while this computer is off."""
        client_id = f"{STOP_ID}{plain(symbol)}-{int(time.time())}"
        if is_coin(symbol):     # coins only have stop-limit orders, so allow a little room below
            step = (self.asset(symbol) or {}).get("price_increment")
            return self.submit(symbol, "sell", client_id, type="stop_limit", qty=qty,
                               stop_price=in_steps(level, step), limit_price=in_steps(level * 0.98, step))
        return self.submit(symbol, "sell", client_id, type="stop", qty=qty,
                           stop_price=f"{level:.2f}" if level >= 1 else f"{level:.4f}")

    def asset(self, symbol):
        """Details of a stock or coin, or None if Alpaca doesn't have it."""
        try:
            return self.call("GET", "/v2/assets/" + urllib.parse.quote(symbol, safe=""))
        except ApiError as e:
            if e.status in (404, 422):
                return None
            raise

    def assets(self, kind):
        return self.call("GET", "/v2/assets", {"status": "active", "asset_class": kind})

    def snapshots(self, symbols, coins):
        """The latest trade and today's prices: {symbol: details}"""
        found = {}
        for i in range(0, len(symbols), 100):
            query = {"symbols": ",".join(symbols[i:i + 100])}
            if not coins:
                query["feed"] = "iex"
            page = self.call("GET", "/v1beta3/crypto/us/snapshots" if coins else "/v2/stocks/snapshots",
                             query, base=DATA_URL) or {}
            found.update(page.get("snapshots") or {} if coins else page)
        return found

    def movers(self):
        return self.call("GET", "/v1beta1/screener/stocks/movers", {"top": 50}, base=DATA_URL)

    def busiest_stocks(self):
        found = self.call("GET", "/v1beta1/screener/stocks/most-actives",
                          {"by": "trades", "top": 100}, base=DATA_URL)
        return [row["symbol"] for row in found.get("most_actives") or []]

    def daily_prices(self, symbols, coins, since):
        """Closing prices for each symbol, oldest first: {symbol: [(date, price), ...]}"""
        path = "/v1beta3/crypto/us/bars" if coins else "/v2/stocks/bars"
        prices = {}
        for i in range(0, len(symbols), 50):
            query = {"symbols": ",".join(symbols[i:i + 50]), "timeframe": "1Day",
                     "start": since, "limit": 10000}
            if not coins:
                query.update(feed="iex", adjustment="all")
            while True:
                page = self.call("GET", path, query, base=DATA_URL)
                for symbol, bars in (page.get("bars") or {}).items():
                    prices.setdefault(symbol, []).extend((b["t"][:10], float(b["c"])) for b in bars)
                if not page.get("next_page_token"):
                    break
                query["page_token"] = page["next_page_token"]
        return prices

    def prices(self, symbol, step, since):
        """Prices for a graph, oldest first: [[time, price], ...]"""
        coin = is_coin(symbol)
        query = {"symbols": symbol, "timeframe": step, "start": since, "limit": 10000}
        if not coin:
            query.update(feed="iex", adjustment="all")
        page = self.call("GET", "/v1beta3/crypto/us/bars" if coin else "/v2/stocks/bars",
                         query, base=DATA_URL)
        return [[b["t"], float(b["c"])] for b in (page.get("bars") or {}).get(symbol) or []]

    def fills(self, after=None):
        """Every trade Alpaca made in this account, oldest first, from just after the one given."""
        found = []
        while True:
            query = {"direction": "asc", "page_size": 100}
            if after:
                query["page_token"] = after
            page = self.call("GET", "/v2/account/activities/FILL", query) or []
            found += page
            if len(page) < 100 or page[-1]["id"] == after:
                return found
            after = page[-1]["id"]

    def order(self, order_id):
        return self.call("GET", f"/v2/orders/{order_id}")

    def order_by_client_id(self, client_id):
        try:
            return self.call("GET", "/v2/orders:by_client_order_id",
                             {"client_order_id": client_id})
        except ApiError as e:
            if e.status == 404:
                return None
            raise

    def submit(self, symbol, side, client_id, **amount):
        return self.call("POST", "/v2/orders", body={
            "symbol": symbol, "side": side, "type": "market",
            "time_in_force": "gtc" if is_coin(symbol) else "day", "client_order_id": client_id, **amount})


# ---------- trading ----------

def record_result(api, files, order, reason):
    """Wait briefly for the order to finish, then write it to trades.csv."""
    done = ("filled", "canceled", "expired", "rejected")
    for _ in range(10):
        if order["status"] in done:
            break
        time.sleep(2)
        order = api.order(order["id"])
    if order["status"] in done:
        write_trade(files, order, reason, datetime.now())
    else:                                   # still waiting, so note it once it finishes
        with files.hand_lock:
            write_file(files.late, json.dumps(late_orders(files) + [[order["id"], reason]]))
        files.log(f"{order['side'].upper()} {order['symbol']}: waiting to fill ({reason})")
    return order


def late_orders(files):
    try:
        return json.loads(files.late.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def note_late_orders(api, files):
    """Write down orders that were still waiting last time and have finished since."""
    for order_id, reason in late_orders(files):
        try:
            order = api.order(order_id)
        except ApiError as e:
            if e.status != 404:
                raise
            order = None
        if order and order["status"] not in FINISHED:
            continue
        if order:
            write_trade(files, order, reason, datetime.now())
        with files.hand_lock:
            write_file(files.late, json.dumps([x for x in late_orders(files) if x[0] != order_id]))


def write_trade(files, order, reason, when):
    price, qty = order.get("filled_avg_price") or "", order.get("filled_qty") or "0"
    is_new = not files.trades.exists()
    with files.trades.open("a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if is_new:
            writer.writerow(["time", "symbol", "side", "shares", "price", "status", "reason"])
        writer.writerow([f"{when:%Y-%m-%d %H:%M:%S}", order["symbol"],
                         order["side"], qty, price, order["status"], reason])
    files.log(f"{order['side'].upper()} {order['symbol']}: {order['status']}, "
        f"{qty} shares at ${price or '?'} ({reason})")


# ---------- choosing what to buy ----------
#
# The bot likes things that have been rising steadily: it ranks by the gain over
# the last 20 daily prices. This is a simple, common test rule, not a prediction.

LOOKBACK = 20          # daily prices to look back over
MIN_PRICE = 5          # skip very cheap stocks, which jump around the most
MAX_RISE = 60          # skip anything that already shot up more than this percent
# After selling something, the bot leaves it alone for auto_wait_days.
MAX_DAY_JUMP = 25      # skip something whose price changed more than this percent since the day before
STEADY = 0.025         # sizing: things that swing more than 2.5% on a usual day get smaller buys
SCAN_EVERY = 3600      # seconds between scans
DIP_SCAN_EVERY = 900   # Buy the dip looks more often, because dips come and go within a day
DIP_AVERAGE = 50       # a dip must still be above its average over this many daily prices
SKIP_WORDS = ("2X", "3X", "1.5X", "ULTRA", "LEVERAGED", "INVERSE", "BULL", "BEAR", "SHORT")
DOLLAR_COINS = {"USDT", "USDC", "USDG", "DAI", "PYUSD", "USD1"}
SAFE_FUNDS = ("SPY", "VTI", "DIA")              # broad funds the safe level always considers
COIN_CAPS = {"safe": 0, "moderate": 1}          # most coins by risk level; aggressive has no extra cap


def score(prices, today):
    """Percent gain over the lookback, or None if it can't be judged fairly."""
    if len(prices) <= LOOKBACK:
        return None
    if datetime.strptime(prices[-1][0], "%Y-%m-%d") < today - timedelta(days=5):
        return None                     # no recent price
    closes = [price for _, price in prices[-LOOKBACK - 1:]]
    return (closes[-1] / closes[0] - 1) * 100


TOGETHER = 0.6         # how closely two things must move, from 0 (unrelated) to 1 (in step)


def moves(prices):
    """Day-to-day changes: {date: change}"""
    return {day: price / before - 1 for (_, before), (day, price) in zip(prices, prices[1:]) if before}


def closeness(a, b):
    """How much two things have moved in step lately, or None without enough shared days."""
    days = a.keys() & b.keys()
    if len(days) < 15:
        return None
    x, y = [a[d] for d in days], [b[d] for d in days]
    mx, my = sum(x) / len(x), sum(y) / len(y)
    sx, sy = sum((v - mx) ** 2 for v in x) ** 0.5, sum((v - my) ** 2 for v in y) ** 0.5
    if not sx or not sy:
        return None
    return sum((p - mx) * (q - my) for p, q in zip(x, y)) / (sx * sy)


def group_together(changes):
    """Split symbols into groups that move in step. changes: {symbol: moves(...)}"""
    groups = [[s] for s in changes]
    near = {(a, b): closeness(changes[a], changes[b]) or 0 for a in changes for b in changes if a != b}
    while len(groups) > 1:
        def average(pair):
            one, two = groups[pair[0]], groups[pair[1]]
            return sum(near[a, b] for a in one for b in two) / (len(one) * len(two))
        best = max(((i, j) for i in range(len(groups)) for j in range(i + 1, len(groups))), key=average)
        if average(best) < TOGETHER:
            break
        groups[best[0]] += groups.pop(best[1])
    return groups


def swing(prices):
    """How much the price jumps from day to day over the lookback. Higher is riskier."""
    closes = [price for _, price in prices[-LOOKBACK - 1:]]
    return statistics.pstdev(b / a - 1 for a, b in zip(closes, closes[1:]))


def dip(prices, today):
    """Percent change today, or None if it isn't above its 50-day average or can't be judged."""
    if len(prices) < DIP_AVERAGE or prices[-1][0] != f"{today:%Y-%m-%d}":
        return None
    closes = [price for _, price in prices[-DIP_AVERAGE:]]
    if closes[-1] <= sum(closes) / len(closes):
        return None
    return (closes[-1] / closes[-2] - 1) * 100


def days_held(prices, bought):
    """Trading days since the day it was bought."""
    return sum(d > bought and datetime.strptime(d, "%Y-%m-%d").weekday() < 5 for d, _ in prices)


def risk_pool(level, found, prices, scores):
    """The stocks this risk level may buy. Affects new buys only, never sales."""
    if level == "aggressive":
        return found
    judged = [s for s in found if scores.get(s) is not None and prices[s][-1][1] >= MIN_PRICE]
    calm = sorted((s for s in judged if s not in SAFE_FUNDS), key=lambda s: swing(prices[s]))
    first, second = len(calm) // 3, 2 * len(calm) // 3
    if level == "moderate":
        return calm[first:second]
    return calm[:first] + [s for s in judged if s in SAFE_FUNDS]


def fit_text(level, pool):
    return "" if level == "aggressive" else f"{len(pool)} fit the {level} level, "


class Bot:
    def __init__(self, api, cfg, files):
        self.api, self.cfg, self.files = api, cfg, files
        self.equity = None
        self.state = files.load_picks()  # what the bot chose, and what it just sold
        self.next_scan = 0.0
        self.finished = False      # True once the total loss limit has sold everything
        self.last_open = None
        self.last_strategy = cfg["strategy"]
        self.costs = {}            # what was paid for each thing held
        self.bad = {}              # how many readings in a row looked bad
        self.no_stop = set()       # hard stops the broker refused, so they aren't retried every minute
        self.traded = False
        self.sold_on = {}          # symbol -> day; no re-buying on the day of a sale
        self.invested = 0.0        # total put into everything held
        self.cash = 0.0            # never spend more than this, so the bot never borrows
        self.paused = files.no_buying.exists()
        self.loss_day = None       # day the daily loss limit was hit
        self.notes = set()         # so the same message isn't logged every minute

    def note(self, day, message):
        if (day, message) not in self.notes:
            self.notes.add((day, message))
            self.files.log(message)

    def step(self, now, market_open=True):
        note_late_orders(self.api, self.files)
        day = now.date().isoformat()
        year, week, _ = now.isocalendar()
        positions = self.api.positions()
        account = self.api.account()
        self.costs = {s: float(p["cost_basis"]) for s, p in positions.items()}
        self.invested = sum(self.costs.values())

        self.equity = float(account["equity"])
        self.cash = float(account.get("cash", "inf"))
        if self.equity <= 0 or account.get("trading_blocked") or account.get("account_blocked"):
            self.note(day, "Alpaca's account details look wrong or trading is blocked. Doing nothing until that clears.")
            return
        self.traded = False
        self.read_request()
        if self.state["stops"]:
            self.check_stops(day)
        if self.state["closing"] or self.past_loss_limit():
            asked = self.state["closing"] == "you"
            if self.close_everything(positions, day, market_open, "you sold everything" if asked else "total loss limit"):
                self.state["closing"] = False
                self.save_picks()
                self.finished = "sold" if asked else "loss"
            return

        change = float(account["equity"]) - float(account["last_equity"])
        if change <= -self.cfg["daily_loss_limit_dollars"]:
            self.loss_day = day
        if self.loss_day == day:
            self.note(day, "Daily loss limit reached. No more buying today.")
        if (self.cfg["daily_loss_sells"] and self.state["paused"] != day
                and self.twice("day", change <= -self.cfg["daily_loss_limit_dollars"])):
            self.state["paused"] = day
            self.save_picks()
            self.files.log(f"DAILY LOSS LIMIT: down ${-change:,.2f} today. Selling everything and pausing until tomorrow.")
        if self.state["paused"] == day:
            self.loss_day = day
            self.close_everything(positions, day, market_open, "daily loss limit")
            return

        was, self.paused = self.paused, self.files.no_buying.exists()
        if was and not self.paused:
            self.next_scan = 0.0        # buying was just resumed, so look right away
        with self.files.hand_lock:
            for side, symbol in self.files.hand_trades():
                if side == "sell":          # leave it alone for a while, like the bot's own sales
                    self.sold_on[symbol] = day
                    self.hold_off(symbol, day)
                else:                       # look after it, like the bot's own picks
                    self.sold_on.pop(symbol, None)
                    self.state["wait"].pop(symbol, None)
                    self.state["mine"][symbol] = day
                    self.save_picks()
            self.files.by_hand.unlink(missing_ok=True)
        self.tidy_picks(positions, day)
        for symbol in self.watched():
            if not market_open and not is_coin(symbol):
                continue
            try:
                self.handle(symbol, positions.get(plain(symbol)), day, f"{year}w{week:02d}")
            except ApiError as e:
                if e.status == 401:
                    raise
                self.note(day, f"{symbol}: Alpaca refused a request ({e})")

        if market_open != self.last_open:
            self.last_open = market_open
            self.next_scan = 0.0        # look again as soon as the market opens
        if self.cfg["strategy"] != self.last_strategy:
            self.last_strategy = self.cfg["strategy"]
            self.next_scan = 0.0
        if not self.cfg["auto_pick"]:
            self.next_scan = 0.0
        elif time.monotonic() >= self.next_scan:
            self.next_scan = time.monotonic() + (
                DIP_SCAN_EVERY if self.cfg["strategy"] == "dip" else SCAN_EVERY)
            for coins in (False, True):     # separate, so one failing doesn't block the other
                try:
                    self.scan(coins, now, positions, day, market_open)
                except (ApiError, OSError, KeyError) as e:
                    if getattr(e, "status", None) == 401:
                        raise
                    self.next_scan = time.monotonic() + 600
                    self.files.log(f"Could not finish the {'coin' if coins else 'stock'} scan, "
                        f"trying again in 10 minutes: {e}")
        self.files.scan_at = time.time() + self.next_scan - time.monotonic() if self.next_scan else None
        if self.cfg["broker_stops"] or self.state["stops"]:
            self.place_stops(self.api.positions() if self.traded else positions, day, market_open)

    def read_request(self):
        """The person asked on the page to sell everything, or changed their mind."""
        try:
            asked = self.files.sell_all.read_text(encoding="utf-8").strip()
        except OSError:
            return
        if asked == "sell" and not self.state["closing"]:
            self.state["closing"] = "you"   # remembered, so it carries on when the market opens
            self.files.log("You chose to sell everything and stop.")
        elif asked == "cancel" and self.state["closing"] == "you":
            self.state["closing"] = False
            self.files.log("Selling everything was cancelled. It keeps what is left.")
        self.save_picks()
        self.files.sell_all.unlink(missing_ok=True)

    def may_buy(self, day):
        return self.loss_day != day and not self.paused

    def watched(self):
        """Everything this test looks after: the person's list and the bot's picks."""
        return list(dict.fromkeys(self.cfg["symbols"] + self.cfg["sell_only"] + list(self.state["picks"])
                                  + list(self.state["mine"])))

    def twice(self, name, bad):
        """True only after two bad readings in a row, so one wrong number can't sell everything."""
        self.bad[name] = self.bad.get(name, 0) + 1 if bad else 0
        return self.bad[name] >= 2

    # ----- hard stops kept at the broker

    def stop_level(self, symbol, position):
        level = float(position["avg_entry_price"]) * (1 - self.cfg["sell_if_down_percent"] / 100)
        high = self.state["highs"].get(symbol)
        return max(level, high * (1 - self.cfg["trail_percent"] / 100)) if high else level

    def check_stops(self, day):
        """Record any hard stop that sold, even if it happened while the app was closed."""
        waiting = {o["id"] for o in self.api.all_open()}
        for symbol, stop in list(self.state["stops"].items()):
            if stop["id"] in waiting:
                continue
            order = self.api.order(stop["id"])
            if float(order.get("filled_qty") or 0) > 0:
                when = datetime.now()
                if order.get("filled_at"):
                    when = datetime.strptime(order["filled_at"][:19], "%Y-%m-%dT%H:%M:%S").replace(
                        tzinfo=timezone.utc).astimezone()
                write_trade(self.files, order, f"hard stop at ${stop['price']:g}", when)
                self.sold_on[symbol] = day
                self.hold_off(symbol, day)
                self.traded = True
            elif order["status"] not in FINISHED:
                continue
            del self.state["stops"][symbol]
            self.save_picks()

    def place_stops(self, positions, day, market_open):
        """Keep one hard stop at the broker for each holding, at the current sell level."""
        wanted = self.cfg["broker_stops"] and self.cfg["sell_if_down_percent"] < 100
        orders, watched, placed = self.api.all_open(), self.watched(), 0
        have = {plain(o["symbol"]): o for o in orders if is_stop(o)}
        busy = {plain(o["symbol"]) for o in orders if not is_stop(o)}
        for name, order in have.items():
            if not wanted or name not in positions or name not in {plain(s) for s in watched}:
                self.api.cancel(order["id"])
        if not wanted:
            return
        for symbol in watched:
            position, old = positions.get(plain(symbol)), have.get(plain(symbol))
            if (not position or float(position["qty"]) <= 0 or plain(symbol) in busy
                    or (symbol, day, market_open) in self.no_stop):
                continue
            level, price = self.stop_level(symbol, position), float(position.get("current_price") or 0)
            if level >= price * 0.999:
                continue            # already at the level, so the next check sells it directly
            if (old and float(old["qty"]) == float(position["qty"])
                    and abs(float(old["stop_price"]) / level - 1) < 0.004):
                if self.state["stops"].get(symbol, {}).get("id") != old["id"]:     # lost track, so pick it up again
                    self.state["stops"][symbol] = {"id": old["id"], "price": float(old["stop_price"])}
                    self.save_picks()
                continue
            if old and not self.api.clear_stop(symbol):
                continue
            try:
                order = self.api.submit_stop(symbol, position["qty"], level)
            except ApiError as e:
                if e.status == 401 or e.status >= 500:
                    raise
                self.no_stop.add((symbol, day, market_open))
                self.note(day, f"{symbol}: Alpaca refused a hard stop ({e}). The bot still watches it while it runs.")
                continue
            self.state["stops"][symbol] = {"id": order["id"], "price": float(order.get("stop_price") or level)}
            self.save_picks()
            placed += 1
        if placed:
            self.files.log(f"Set {placed} hard stop{'' if placed == 1 else 's'} at Alpaca.")

    def past_loss_limit(self):
        limit = self.cfg["total_loss_percent"]
        try:
            start = float(json.loads(self.files.start.read_text(encoding="utf-8"))["equity"])
        except (OSError, ValueError, KeyError):
            return False
        if not limit or not self.twice("total", self.equity <= start * (1 - limit / 100)):
            return False
        self.state["closing"] = True        # remembered, so a restart or a bounce doesn't undo it
        self.save_picks()
        self.files.log(f"TOTAL LOSS LIMIT: down {(1 - self.equity / start) * 100:.1f}% since the start. "
                       "Selling everything and stopping this test.")
        return True

    def close_everything(self, positions, day, market_open, reason):
        """Sell all of it. True once nothing is left."""
        for held, position in positions.items():
            coin = position.get("asset_class") == "crypto"
            symbol = held[:-3] + "/USD" if coin and held.endswith("USD") else held
            if not coin and not market_open:
                self.note(day, f"{symbol} will be sold when the stock market opens.")
                continue
            try:
                if not self.api.open_orders(symbol):
                    self.sell(symbol, position, day, reason)
            except ApiError as e:
                if e.status == 401:
                    raise
                self.note(day, f"{symbol}: Alpaca refused a request ({e})")
        return not positions

    def save_picks(self):
        write_file(self.files.picks, json.dumps(self.state, indent=2))

    def tidy_picks(self, positions, day):
        """Forget picks that are no longer held, and waits that are over."""
        picks, mine = ({s: d for s, d in self.state[kind].items()
                        if plain(s) in positions or (d == day and self.sold_on.get(s) != day)}
                       for kind in ("picks", "mine"))
        wait = {s: d for s, d in self.state["wait"].items() if d > day}
        highs = {s: p for s, p in self.state["highs"].items()
                 if plain(s) in positions and self.cfg["trail_percent"]}
        state = {**self.state, "picks": picks, "mine": mine, "wait": wait, "highs": highs}
        if state != self.state:
            self.state = state
            self.save_picks()

    def candidates(self, coins):
        assets = {a["symbol"]: a for a in self.api.assets("crypto" if coins else "us_equity")
                  if a.get("tradable")}
        if coins:
            return [s for s in assets if s.endswith("/USD") and s[:-4] not in DOLLAR_COINS]
        extra = SAFE_FUNDS if self.cfg["risk_level"] == "safe" else ()
        return [s for s in dict.fromkeys([*self.api.busiest_stocks(), *extra])
                if s in assets and assets[s].get("fractionable")
                and not any(w in assets[s].get("name", "").upper() for w in SKIP_WORDS)]

    def scan(self, coins, now, positions, day, market_open):
        dips = self.cfg["strategy"] == "dip"
        since = (now - timedelta(days=100 if dips else 50)).strftime("%Y-%m-%d")
        limit, level = self.cfg["auto_max_coins" if coins else "auto_max_stocks"], self.cfg["risk_level"]
        if coins:
            limit = 0 if dips else min(limit, COIN_CAPS.get(level, limit))
        mine = [s for s in self.state["picks"] if is_coin(s) == coins]
        if (not coins and not market_open) or (limit == 0 and not mine):
            return
        found = self.candidates(coins) if limit else []
        prices = self.api.daily_prices(list(dict.fromkeys(found + mine)), coins, since)
        scores = {s: score(p, now) for s, p in prices.items()}

        for symbol in mine:
            position, gain = positions.get(plain(symbol)), scores.get(symbol)
            if dips:                    # no trend rule here, only a time limit
                held = days_held(prices.get(symbol, []), self.state["picks"].get(symbol, day))
                if (position and held >= self.cfg["hold_days"]
                        and self.sold_on.get(symbol) != day and not self.api.open_orders(symbol)):
                    self.sell(symbol, position, day, f"held {held} trading days without reaching the target")
                continue
            if (position and gain is not None and gain < 0
                    and self.sold_on.get(symbol) != day and not self.api.open_orders(symbol)):
                self.sell(symbol, position, day, f"20-day trend turned down, {gain:.1f}%")

        pool = found if coins else risk_pool(level, found, prices, scores)
        if dips:
            if not coins:
                self.buy_dips(pool, found, fit_text(level, pool), prices, limit - len(mine), positions, now, day)
            return
        ranked = sorted((s for s in pool
                         if scores.get(s) is not None and 0 < scores[s] <= MAX_RISE
                         and (coins or prices[s][-1][1] >= MIN_PRICE)
                         and not self.jumped(s, prices[s], day)),
                        key=lambda s: scores[s], reverse=True)
        kind = "coins" if coins else "stocks"
        fit = "" if coins else fit_text(level, pool)
        self.files.log(f"Scanned {len(found)} {kind}, {fit}{len(ranked)} are rising. Top: "
            + (", ".join(f"{s} {scores[s]:+.0f}%" for s in ranked[:3]) or "none"))
        free = limit - len(mine)
        for symbol in ranked:
            if free <= 0 or not self.may_buy(day):
                break
            if (symbol in self.state["wait"] or plain(symbol) in positions
                    or symbol in self.state["picks"]):
                continue
            if self.too_much_alike(symbol, prices, day):
                continue
            if not self.buy_pick(symbol, day, f"bot's pick, up {scores[symbol]:.1f}% in 20 days", prices[symbol]):
                continue
            free -= 1

    def buy_dips(self, pool, found, fit, prices, free, positions, now, day):
        """Buy stocks that fell today but are still above their 50-day average, biggest drop first."""
        drops = {s: dip(prices[s], now) for s in pool if s in prices and prices[s][-1][1] >= MIN_PRICE}
        ranked = sorted((s for s, drop in drops.items() if drop is not None and drop <= -self.cfg["dip_percent"]
                         and not self.jumped(s, prices[s], day)),
                        key=lambda s: drops[s])
        self.files.log(f"Scanned {len(found)} stocks, {fit}{len(ranked)} are dips. Top: "
            + (", ".join(f"{s} {drops[s]:+.1f}%" for s in ranked[:3]) or "none"))
        for symbol in ranked:
            if free <= 0 or not self.may_buy(day):
                break
            if (symbol in self.state["wait"] or plain(symbol) in positions
                    or symbol in self.state["picks"] or self.too_much_alike(symbol, prices, day)):
                continue
            if self.buy_pick(symbol, day, f"dip, down {-drops[symbol]:.1f}% today", prices[symbol]):
                free -= 1

    def too_much_alike(self, symbol, prices, day):
        """True if buying this would put too much into things that move together."""
        percent = self.cfg["auto_group_percent"]
        if percent >= 100:
            return False
        mine, alike = moves(prices[symbol]), 0.0
        for other in self.state["picks"]:
            if other in prices and other != symbol:
                near = closeness(mine, moves(prices[other]))
                if near is not None and near >= TOGETHER:
                    alike += self.costs.get(plain(other), 0)
        if not alike or alike + self.cfg["weekly_buy_dollars"] <= self.cfg["max_total_dollars"] * percent / 100:
            return False
        self.note(day, f"Skipped {symbol}: it moves with things the bot already holds.")
        return True

    def jumped(self, symbol, prices, day):
        change = (prices[-1][1] / prices[-2][1] - 1) * 100
        if abs(change) <= MAX_DAY_JUMP:
            return False
        self.note(day, f"Skipped {symbol}: its price changed {change:+.0f}% in a day, which looks wrong or too risky.")
        return True

    def size(self, prices):
        """Dollars to buy. With sizing on, things that swing more get as little as a quarter."""
        amount, changes = self.cfg["weekly_buy_dollars"], list(moves(prices).values())[-LOOKBACK:]
        if not self.cfg["auto_size_by_risk"] or len(changes) < 2:
            return amount
        middle = sum(changes) / len(changes)
        swing = (sum((c - middle) ** 2 for c in changes) / (len(changes) - 1)) ** 0.5
        return round(amount * max(0.25, min(1, STEADY / swing if swing else 1)), 2)

    def room_today(self, day):
        """Counts buys, so a mistake can't place order after order. Sales are never held back."""
        if self.state["buys"][0] != day:
            self.state["buys"] = [day, 0]
        if self.state["buys"][1] >= self.cfg["max_buys_per_day"]:
            self.note(day, "Reached the most buys allowed in a day.")
            return False
        return True

    def buy_pick(self, symbol, day, reason, prices):
        amount = self.size(prices)
        if not self.room_today(day):
            return False
        if self.invested + amount > self.cfg["max_total_dollars"]:
            self.note(day, "At the total spending cap, not buying new picks.")
            return False
        if amount > self.cash:
            self.note(day, "Not enough cash to buy new picks.")
            return False
        client_id = f"bot-pick-{plain(symbol)}-{day}"
        if self.api.order_by_client_id(client_id):
            return False
        self.state["buys"][1] += 1
        self.state["picks"][symbol] = day   # remember it first, so it is never left unwatched
        self.save_picks()
        try:
            order = self.api.submit(symbol, "buy", client_id, notional=f"{amount:.2f}")
        except ApiError as e:
            if e.status == 401 or e.status >= 500:
                raise
            self.files.log(f"{symbol}: Alpaca refused the buy ({e})")
            del self.state["picks"][symbol]
            self.hold_off(symbol, day, WAIT_DAYS)
            return False
        self.invested += amount
        self.costs[plain(symbol)] = self.costs.get(plain(symbol), 0) + amount
        self.cash -= amount
        self.traded = True
        done = record_result(self.api, self.files, order, reason)
        paid, seen = float(done.get("filled_avg_price") or 0), prices[-1][1]
        if paid and abs(paid / seen - 1) > 0.05:
            self.files.log(f"CHECK: {symbol} was bought at ${paid:g}, {(paid / seen - 1) * 100:+.1f}% from the last price seen.")
        return True

    def hold_off(self, symbol, day, wait=None):
        wait = self.cfg["auto_wait_days"] if wait is None else wait
        until = datetime.strptime(day, "%Y-%m-%d") + timedelta(days=wait)
        self.state["wait"][symbol] = f"{until:%Y-%m-%d}"
        self.save_picks()

    def sell(self, symbol, position, day, reason):
        if float(position["qty"]) <= 0:
            self.note(day, f"{symbol}: the amount held looks wrong, so it wasn't sold.")
            return
        if (self.cfg["broker_stops"] or symbol in self.state["stops"]) and not self.api.clear_stop(symbol):
            return                              # the hard stop just sold it, or is still being removed
        self.traded = True
        order = self.api.submit(symbol, "sell", f"bot-sell-{plain(symbol)}-{int(time.time())}",
                                qty=position["qty"])
        self.sold_on[symbol] = day
        self.hold_off(symbol, day)
        record_result(self.api, self.files, order, reason)

    def follow(self, symbol, position, gain):
        """Let a winner run: once it is up enough, sell only when it drops from its high."""
        price, highs, trail = float(position["current_price"]), self.state["highs"], self.cfg["trail_percent"]
        if symbol not in highs:
            if gain < self.cfg["sell_if_up_percent"]:
                return None
            self.files.log(f"{symbol} is up {gain:.1f}%. Keeping it, and selling if it drops "
                           f"{trail:g}% from its high.")
        if price > highs.get(symbol, 0):
            highs[symbol] = price
            self.save_picks()               # remembered, so a restart doesn't lose the high
        if price > highs[symbol] * (1 - trail / 100):
            return None
        return f"dropped {trail:g}% from its high of ${highs[symbol]:g}, {gain:+.1f}% overall"

    def handle(self, symbol, position, day, week):
        if self.api.open_orders(symbol):
            return  # let the last order finish first

        if position:
            gain = float(position["unrealized_plpc"]) * 100
            reason = None
            if gain <= -self.cfg["sell_if_down_percent"]:
                reason = f"down {abs(gain):.1f}%"
            elif self.cfg["trail_percent"]:
                reason = self.follow(symbol, position, gain)
            elif gain >= self.cfg["sell_if_up_percent"]:
                reason = f"up {gain:.1f}%"
            if reason:
                self.sell(symbol, position, day, reason)
                return

        if (self.cfg["auto_pick"] and not self.cfg["also_mine"]) or symbol not in self.cfg["symbols"]:
            return  # sell rules still apply, but no weekly buys
        if not self.may_buy(day) or self.sold_on.get(symbol) == day:
            return

        # The order ID contains the week, so a restart can't buy twice in one week.
        client_id = f"bot-buy-{plain(symbol)}-{week}"
        if self.api.order_by_client_id(client_id):
            return
        amount = self.cfg["weekly_buy_dollars"]
        held = float(position["cost_basis"]) if position else 0.0
        if held + amount > self.cfg["max_dollars_per_symbol"]:
            self.note(day, f"{symbol}: at the spending cap, skipping the weekly buy.")
            return
        if self.invested + amount > self.cfg["max_total_dollars"]:
            self.note(day, f"{symbol}: at the total spending cap, skipping the weekly buy.")
            return
        if amount > self.cash:
            self.note(day, f"{symbol}: not enough cash for the weekly buy.")
            return
        if not self.room_today(day):
            return
        if position and self.cfg["broker_stops"] and not self.api.clear_stop(symbol):
            return
        self.state["buys"][1] += 1
        self.save_picks()
        self.traded = True
        self.invested += amount
        self.cash -= amount
        order = self.api.submit(symbol, "buy", client_id, notional=f"{amount:.2f}")
        record_result(self.api, self.files, order, "weekly buy")


def snapshot(api, clock):
    """Where a test stands right now, for its daily recap."""
    account = api.account()
    since = (datetime.now() - timedelta(days=10)).strftime("%Y-%m-%d")
    spy = [price for _, price in api.prices("SPY", "1Day", since)]
    return {
        "time": time.time(), "equity": float(account["equity"]), "last_equity": float(account["last_equity"]),
        "spy": spy[-1] if spy else None, "spy_before": spy[-2] if len(spy) > 1 else None,
        "next_open": clock["next_open"],
        "positions": [{
            "symbol": s[:-3] + "/USD" if p.get("asset_class") == "crypto" and s.endswith("USD") else s,
            "value": float(p["market_value"]), "today": float(p.get("unrealized_intraday_pl") or 0),
            "percent": float(p["unrealized_plpc"]) * 100} for s, p in api.positions().items()]}


def save_recap(api, files, clock):
    """Keep one snapshot per weekday, at the first check after 4 pm Eastern."""
    day, hour = clock["timestamp"][:10], int(clock["timestamp"][11:13])
    if clock["is_open"] or hour < 16 or datetime.strptime(day, "%Y-%m-%d").weekday() > 4:
        return
    recaps = files.load_recaps()
    if day not in recaps:
        recaps[day] = snapshot(api, clock)
        write_file(files.recaps, json.dumps(recaps))
        files.log("Daily recap is ready.")


def clock_text(seconds):
    return f"{datetime.fromtimestamp(seconds):%b %d %H:%M}"


CAFFEINATE = "/usr/bin/caffeinate"   # built into every Mac
awake = None                         # the running helper, while any test runs
awake_count = 0
awake_lock = threading.Lock()


def stay_awake():
    """Keep the computer from sleeping by itself. The screen can still turn off and lock."""
    global awake, awake_count
    with awake_lock:
        awake_count += 1
        try:
            if sys.platform == "darwin" and awake_count == 1:
                # -w makes the helper quit by itself if this program ever closes
                awake = subprocess.Popen([CAFFEINATE, "-i", "-s", "-w", str(os.getpid())])
            elif sys.platform == "win32":       # Windows counts this per thread
                import ctypes
                awake = ctypes.windll.kernel32.SetThreadExecutionState(0x80000001) or None
        except OSError:
            awake = None


def allow_sleep():
    global awake, awake_count
    with awake_lock:
        awake_count -= 1
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        elif awake_count == 0 and awake:
            awake.terminate()
            awake.wait()
        if awake_count == 0:
            awake = None


def is_awake_helper_on():
    return bool(awake) and (sys.platform != "darwin" or awake.poll() is None)


def run(api, files, stop_event):
    """Trade one test until stopped."""
    stay_awake()
    try:
        trade_until_stopped(api, files, stop_event)
    except SystemExit as e:
        files.log(f"Bot stopped: {e}")
    finally:
        allow_sleep()


def trade_until_stopped(api, files, stop_event):
    """Trade until stopped. Settings are re-read each time, so changes apply within a minute."""
    cfg = files.load_config()
    bot = Bot(api, cfg, files)
    files.log("Bot started with FAKE money. " + ("It picks what to trade" + (", using Buy the dip." if cfg["strategy"] == "dip" else ".")
        if cfg["auto_pick"] else
        f"Watching {', '.join(cfg['symbols']) or 'nothing yet'}."))
    before, _ = files.last_check()
    if before:
        files.log(f"The last check before this start was {clock_text(before)}.")
    was_open = None
    last_loop = time.time()
    while not stop_event.is_set():
        if time.time() - last_loop > bot.cfg["check_every_seconds"] + 300:
            files.log(f"GAP: nothing ran from {clock_text(last_loop)} to {clock_text(time.time())}. "
                "The computer was probably asleep.")
        last_loop = time.time()
        files.wake.clear()
        try:
            bot.cfg = files.load_config()
            clock = api.clock()
            if clock["is_open"] != was_open:
                was_open = clock["is_open"]
                files.log("Stock market is open." if was_open
                    else "Stock market is closed. Coins still trade.")
            bot.step(datetime.strptime(clock["timestamp"][:10], "%Y-%m-%d"), was_open)
            write_file(files.last, json.dumps({"time": time.time(), "equity": bot.equity}))
            files.record_value(bot.equity)
            save_recap(api, files, clock)
            if bot.finished:
                files.log("Everything is sold, and this test has stopped." if bot.finished == "sold" else
                          "Everything is sold. This test has stopped. To run it again, raise the total loss "
                          "limit in Rules first.")
                if files.on_sold_out:
                    files.on_sold_out(bot.finished)
                return
        except SystemExit as e:
            bot.note(f"{datetime.now():%Y-%m-%d}", f"Paused until this is fixed: {e}")
        except ApiError as e:
            if e.status == 401:
                files.log("Alpaca rejected the keys. Bot stopped.")
                return
            files.log(f"Alpaca error, will retry: {e}")
        except OSError as e:
            files.log(f"Connection problem, will retry: {e}")
        except Exception as e:
            files.log(f"Unexpected problem, bot stopped: {e!r}")
            return
        until = time.monotonic() + bot.cfg["check_every_seconds"]
        while time.monotonic() < until and not files.wake.is_set() and not stop_event.wait(0.5):
            pass
    files.log("Bot stopped. It still holds what it bought.")


if __name__ == "__main__":
    print("Open app.py instead. It runs the bot.")
