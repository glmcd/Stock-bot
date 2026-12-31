"""
Greg's Stock test bot: a paper trading bot with a live screen (FAKE MONEY ONLY).

Keep this file in the same folder as bot.py.
Windows: double-click app.py.   Mac: python3 app.py, or the icon the app can make
The app opens in its own window. Closing that window does not stop the bot; Quit does.
"""
import csv
import hashlib
import http.client
import json
import os
import plistlib
import re
import secrets
import shlex
import shutil
import smtplib
import ssl
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
import zipfile
import zlib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import bot

PORT = 8765
PHONE_PORT = 8766                   # a second, look-only door, used only by the phone view
VERSION = "51"
NAME = "Greg's Stock test bot"
UPDATES = "glmcd/Stock-bot"         # the GitHub page this app looks at for newer versions
SHARED_BY = None                    # the owner's name, in a copy made for someone else
TOKEN = secrets.token_urlsafe(24)   # only the page this app serves can control it
TESTS_FOLDER = bot.HERE / "tests"


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def read_trades(path):
    try:
        with path.open(newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))[::-1]
    except OSError:
        return []


def today():
    return f"{datetime.now():%Y-%m-%d}"


def was_changed():
    """In a shared copy, True if the app's own files no longer match what the owner sent."""
    if not SHARED_BY:
        return False
    try:
        expected = json.loads((bot.HERE / "files.json").read_text(encoding="utf-8"))
        return any(hashlib.sha256((bot.HERE / name).read_bytes()).hexdigest() != expected[name]
                   for name in ("app.py", "bot.py"))
    except (OSError, ValueError, KeyError):
        return True


CHANGED_PAGE = """<!DOCTYPE html><html lang="en"><meta charset="utf-8"><title>__NAME__</title>
<body style="font:18px/1.5 system-ui,sans-serif;max-width:560px;margin:60px auto;padding:0 20px">
<h1 style="font-size:24px">This copy has been changed</h1>
<p>The app's files don't match the ones __OWNER__ sent, so nothing is running.</p>
<p>Ask __OWNER__ for a fresh copy, then replace app.py, bot.py, and files.json with the new ones. Your tests and results
are kept in the tests folder, so leave that where it is.</p></body></html>"""


# ---------- updating itself ----------

def newer_version():
    """The newest version saved in this folder, as (number, app file, bot file), or None."""
    if SHARED_BY:
        return newest_package()
    found = {}
    for path in bot.HERE.glob("*-v*.py"):       # app-v31.py, or app-v31 (1).py for a second download
        match = re.fullmatch(r"(app|bot)-v(\d+)(?: ?\(\d+\))?\.py", path.name)
        if match and int(match[2]) > int(VERSION):
            files = found.setdefault(int(match[2]), {})
            if match[1] not in files or path.stat().st_mtime > files[match[1]].stat().st_mtime:
                files[match[1]] = path
    ready = [(n, files["app"], files["bot"]) for n, files in found.items() if len(files) == 2]
    if online["newer"]:
        ready.append(online["newer"])
    return max(ready, key=lambda r: r[0], default=None)


# ----- newer versions on GitHub. It only looks; nothing is installed until someone clicks Update.

LOOK_EVERY = 3600
GITHUB_API, GITHUB_FILES = "https://api.github.com", "https://raw.githubusercontent.com"
online = {"newer": None, "about": "", "commit": None, "checked": None, "error": None, "tried": 0.0}
online_lock = threading.Lock()


def download(url):
    request = urllib.request.Request(url, headers={"User-Agent": "stock-test-bot"})
    with urllib.request.urlopen(request, timeout=20) as response:
        data, size = response.read(5_000_001), response.headers.get("Content-Length")
    if len(data) > 5_000_000:
        raise ValueError("the file is too big")
    if size and len(data) != int(size):
        raise ValueError("the download was cut short")
    return data


def number_in(data):
    match = re.search(rb'^VERSION = "(\d+)"', data, re.M)
    return int(match[1]) if match else 0


def look_online():
    """Ask GitHub for the newest upload, and keep it ready if it is a newer, complete version."""
    with online_lock:
        online["tried"] = time.time()
        try:
            latest = json.loads(download(f"{GITHUB_API}/repos/{UPDATES}/commits/main"))
            if latest["sha"] != online["commit"]:
                if not re.fullmatch(r"[0-9a-f]{40,64}", latest["sha"]):
                    raise ValueError("an unexpected answer")
                # Both files come from the same upload, so they can't be from two different versions.
                app_file, bot_file = (download(f"{GITHUB_FILES}/{UPDATES}/{latest['sha']}/{name}")
                                      for name in ("app.py", "bot.py"))
                number = number_in(app_file)
                online["newer"] = ((number, app_file, bot_file)
                                   if number > int(VERSION) and number == number_in(bot_file) else None)
                online["about"] = " ".join(str(latest["commit"]["message"]).split())[:160]
                online["commit"] = latest["sha"]
            online.update(checked=time.time(), error=None)
        except urllib.error.HTTPError as e:
            online["error"] = ("GitHub doesn't show that page. It may be private." if e.code == 404 else
                               "GitHub is busy right now." if e.code in (403, 429) else f"GitHub answered with error {e.code}.")
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
            online["error"] = "Couldn't reach GitHub."


def keep_looking():
    while True:
        look_online()
        time.sleep(LOOK_EVERY)


def look_now():
    if time.time() - online["tried"] > 20:      # GitHub limits how often anyone can ask
        look_online()


PACKAGE = ("app.py", "bot.py", "files.json", "README.md")
packages = {}           # what was found in each zip or folder, so it is only opened again if it changes


def read_package(path):
    """The files in a copy the owner sent, whether it is still a zip or already unzipped."""
    if path.is_dir():
        return {name: (path / name).read_bytes() for name in PACKAGE if (path / name).is_file()}
    files = {}
    with zipfile.ZipFile(path) as z:
        for item in z.infolist():
            folder, _, name = item.filename.rpartition("/")
            if name in PACKAGE and "/" not in folder and folder != "__MACOSX" and item.file_size < 5_000_000:
                files[name] = z.read(item)
    return files


def newest_package():
    """In a shared copy: the newest zip or folder from the owner in this folder, as (number, path), or None."""
    found = []
    for path in bot.HERE.iterdir():
        try:
            if path.is_dir() and (path / "files.json").is_file():
                seen = [(path / name).stat() for name in PACKAGE if (path / name).is_file()]
            elif path.is_file() and path.suffix.lower() == ".zip":
                seen = [path.stat()]
            else:
                continue
            key = [(s.st_mtime_ns, s.st_size) for s in seen]
            if packages.get(path, (None,))[0] != key:
                files = read_package(path)
                match = re.search(rb'^VERSION = "(\d+)"', files.get("app.py", b""), re.M)
                ours = "bot.py" in files and "files.json" in files \
                    and f'SHARED_BY = "{SHARED_BY}"'.encode() in files.get("app.py", b"")
                packages[path] = (key, int(match[1]) if match and ours else 0)
            found.append((packages[path][1], path))
        except (OSError, ValueError, RuntimeError, NotImplementedError, zipfile.BadZipFile, zlib.error):
            continue                        # still copying, or some other zip
    newest = max(found, key=lambda f: f[0], default=(0, None))
    return newest if newest[0] > int(VERSION) else None


def install_package(number, path):
    """Replace this copy with a newer one, exactly as the owner sent it."""
    broken = f"the version {number} copy is damaged or was changed. Ask {SHARED_BY} to send it again"
    try:
        files = read_package(path)
        expected = json.loads(files["files.json"])
        for name in ("app.py", "bot.py"):
            if hashlib.sha256(files[name]).hexdigest() != expected[name]:
                raise ValueError(broken)
            compile(files[name], name, "exec")
    except (OSError, ValueError, KeyError, TypeError, SyntaxError, zipfile.BadZipFile, zlib.error):
        raise ValueError(broken) from None
    for name, data in files.items():        # as bytes: Windows would change the line endings
        (bot.HERE / f"{name}.new").write_bytes(data)
    for name in files:
        os.replace(bot.HERE / f"{name}.new", bot.HERE / name)


def install(newer):
    """Copy a newer version over app.py and bot.py, after checking that it is complete."""
    if SHARED_BY:
        install_package(*newer)
        return
    number, *found = newer
    app_file, bot_file = (f if isinstance(f, bytes) else f.read_bytes() for f in found)
    files = {"bot.py": bot_file, "app.py": app_file}
    if number_in(app_file) != number:
        raise ValueError(f"the app file isn't really version {number}")
    for name, data in files.items():
        try:
            compile(data, name, "exec")
            whole = b'if __name__ == "__main__":' in data[-600:]    # both files end this way
        except (SyntaxError, ValueError):
            whole = False
        if not whole:
            raise ValueError(f"the version {number} files look incomplete. Download them again")
    if number_in(bot_file) != number:
        raise ValueError(f"the version {number} app and bot files don't go together")
    if b'\nPAPER_URL = "https://paper-api.alpaca.markets"' not in bot_file.replace(b"\r\n", b"\n"):
        raise ValueError(f"version {number} isn't locked to fake money, so it wasn't installed")
    for name, data in files.items():        # as bytes, so they stay exactly as they were made
        (bot.HERE / f"{name}.new").write_bytes(data)
    for name in files:
        os.replace(bot.HERE / f"{name}.new", bot.HERE / name)


def keeps_features(newer):
    """False if a newer version doesn't have risk levels and Buy the dip."""
    try:
        code = read_package(newer[1]).get("bot.py", b"") if SHARED_BY else newer[2]
        code = code if isinstance(code, bytes) else code.read_bytes()
        return b"STRATEGIES" in code
    except (OSError, ValueError, RuntimeError, NotImplementedError, zipfile.BadZipFile, zlib.error):
        return False


def restart(**settings):
    """Run the new files in place of this program."""
    os.environ.update(settings)
    command = [sys.executable, str(Path(__file__).resolve())]
    if sys.platform == "win32":
        sys.exit(subprocess.call(command))
    os.execv(sys.executable, command)


def tidy_name(name):
    return " ".join(str(name or "").split())[:40]


# ---------- tests ----------

class Test:
    """One test: its own paper account, rules, results, and trading loop."""

    def __init__(self, folder):
        self.id = folder.name
        self.files = bot.Files(folder)
        self.files.on_sold_out = lambda why: self.save(on=False, stopped=why)
        self.info = read_json(self.files.info)
        self.lock = threading.RLock()
        self.api = None
        self.connecting = False
        self.thread = None
        self.stop_event = threading.Event()
        self.started = 0.0
        self.equity = self.files.last_check()[1]
        self.equity_at = 0.0

    def save(self, **changes):
        with self.lock:
            self.info.update(changes)
            bot.write_file(self.files.info, json.dumps(self.info, indent=2))

    @property
    def ended(self):
        return bool(self.info.get("ended"))

    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def connect(self, key, secret, save):
        api = bot.Alpaca(key, secret)
        account = api.account()             # raises if the keys are wrong
        number = account.get("id") or account.get("account_number")
        with tests_lock:
            if self.info.get("account") and number != self.info["account"]:
                raise ValueError("these keys are for a different account. Use New test for that one")
            check_not_used(number, self)
            self.save(account=number)
        self.equity, self.equity_at = float(account["equity"]), time.time()
        if save:
            save_keys(self.files, key, secret)
        self.api = api

    def start(self):
        with self.lock:
            if self.ended:
                raise ValueError("this test has ended")
            if self.api is None:
                raise ValueError("enter this test's keys first")
            if not self.running():
                self.files.load_config()    # stop here if the settings have a mistake
                if not self.files.start.exists():
                    record_start(self.files, self.api.account()["equity"])
                self.stop_event = threading.Event()
                self.started = time.time()
                self.thread = threading.Thread(
                    target=bot.run, args=(self.api, self.files, self.stop_event), daemon=True)
                self.thread.start()
            self.save(on=True, stopped=None)

    def stop(self):
        """Stop on the person's request. It then stays off when the app is reopened."""
        if self.selling() == "you":         # so that starting again later doesn't carry on selling
            bot.write_file(self.files.sell_all, "cancel")
        self.stop_event.set()
        self.save(on=False)

    def selling(self):
        """"you" or "loss" while everything is being sold, otherwise None."""
        try:
            asked = self.files.sell_all.read_text(encoding="utf-8").strip()
        except OSError:
            asked = None
        closing = self.files.load_picks()["closing"]
        if asked == "cancel" and closing == "you":
            return None
        return "you" if asked == "sell" or closing == "you" else "loss" if closing else None

    def pause_buying(self, on):
        if on:
            bot.write_file(self.files.no_buying, today())
        else:
            self.files.no_buying.unlink(missing_ok=True)
        self.files.log("You paused buying. The bot still watches and sells." if on else "Buying is on again.")
        self.files.wake.set()

    def sell_everything(self, cancel):
        if cancel:
            if self.selling() == "you":
                bot.write_file(self.files.sell_all, "cancel")
        else:
            bot.write_file(self.files.sell_all, "sell")
            if not self.running():
                self.start()
        self.files.wake.set()

    def wait(self, seconds):
        if self.thread:
            self.thread.join(seconds)       # let a trade in progress finish

    def end(self):
        self.stop()
        self.wait(30)
        if self.running():
            raise ValueError("the bot is still finishing something. Try again in a minute")
        equity = self.equity
        if self.api:
            try:
                equity = float(self.api.account()["equity"])
            except (bot.ApiError, OSError):
                pass                        # keep the last value it saw
        try:
            self.save(spy=compare(self)["percent"] if self.api else None)
        except (bot.ApiError, OSError, KeyError, TypeError):
            pass                            # the comparison is nice to have
        if self.api:
            try:                            # nothing should sell in this account after the test ends
                for order in self.api.all_open():
                    if bot.is_stop(order):
                        self.api.cancel(order["id"])
            except (bot.ApiError, OSError):
                raise ValueError("Alpaca couldn't be reached to remove the hard stops. Try again in a minute") from None
        try:                                # keep the tax records, since the keys are about to go
            if self.api:
                update_fills(self)
        except (bot.ApiError, OSError):
            pass
        self.save(ended=today(), equity=equity)
        self.files.keys.unlink(missing_ok=True)
        self.api = None

    def reopen(self, key, secret, save):
        """Bring an ended test back, with its results and holdings, and start it."""
        if not self.ended:
            raise ValueError("this test is already open")
        self.connect(key, secret, save)     # raises if the keys are wrong or already in use
        if not self.files.config.exists():  # the oldest results didn't keep their rules
            cfg = bot.check_config(dict(bot.DEFAULT_RULES))
            cfg["sell_only"] = sorted({t["symbol"] for t in read_trades(self.files.trades)})
            self.files.save_config(cfg)
        self.save(ended=None)
        self.files.log("Test opened again.")
        self.start()

    def health(self):
        last, _ = self.files.last_check()
        age = None if last is None else max(0, time.time() - last)
        try:
            limit = max(180, 3 * self.files.load_config()["check_every_seconds"])
        except SystemExit:
            limit = 180
        starting = time.time() - self.started < limit
        return {"age": age, "ok": self.running() and (starting or (age is not None and age < limit))}

    def summary(self):
        start, trades, rules = read_json(self.files.start), read_trades(self.files.trades), None
        if not self.ended:
            try:
                rules = self.files.load_config()
            except SystemExit:
                pass                        # the test's own page shows what is wrong
        checked, value = self.files.last_check()
        if self.ended:
            equity = self.info.get("equity")
        else:                               # whichever was seen last: the bot's check or the page's
            equity = value if value is not None and checked > self.equity_at else self.equity
        return {"id": self.id, "name": self.info.get("name") or "Unnamed test",
                "ended": self.info.get("ended"), "from": start.get("date") or self.info.get("created", ""),
                "start": float(start["equity"]) if start.get("equity") else None,
                "end": None if equity is None else float(equity),
                "count": len(trades), "costs": costs(trades),
                "spy": self.info.get("spy") if self.ended else (spy_cache.get(self.id) or {}).get("percent"),
                "rules": rules, "hold": bool(self.info.get("hold")), "stopped": self.info.get("stopped"),
                "no_buying": self.files.no_buying.exists(), "selling": None if self.ended else self.selling(),
                "paused": self.running() and read_json(self.files.picks).get("paused") == today(),
                "connected": self.api is not None, "connecting": self.connecting,
                "running": self.running(), "stopping": self.running() and self.stop_event.is_set(),
                **self.health()}


changed = False                 # set at the start: this shared copy was altered
tests = {}                      # id -> Test, oldest first
tests_lock = threading.RLock()


def active():
    with tests_lock:
        return [t for t in tests.values() if not t.ended]


def find(test_id, ended_ok=False):
    test = tests.get(test_id)
    if test is None or (test.ended and not ended_ok):
        raise ValueError("that test isn't available")
    return test


def check_not_used(number, me=None):
    """Two bots in one account would sell each other's holdings."""
    for other in active():
        if other is not me and number and other.info.get("account") == number:
            raise ValueError(f'"{other.info.get("name")}" already uses this paper account. Make another '
                             "paper account in Alpaca and use its keys")


def save_keys(files, key, secret):
    fd = os.open(files.keys, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"key": key, "secret": secret}, f)


def record_start(files, equity):
    bot.write_file(files.start, json.dumps({"equity": equity, "date": today(), "time": time.time()}))


def create_test(name, key, secret, save, copy_from, setup=None):
    api = bot.Alpaca(key, secret)
    chosen = read_setup(setup, api) if setup else None     # raises if something needs fixing
    account = api.account()                 # raises if the keys are wrong
    number = account.get("id") or account.get("account_number")
    with tests_lock:
        check_not_used(number)
        source = tests.get(copy_from)
        cfg = source.files.load_config() if source else bot.check_config(
            {**bot.DEFAULT_RULES, **read_json(bot.HERE / "config.json")})
        cfg["sell_only"] = []               # those belong to the other account
        if chosen:
            cfg = bot.check_config({**bot.DEFAULT_RULES, **chosen})
        hold = copy_from == "hold-spy"
        if hold:
            cfg = hold_spy_rules(float(account["equity"]))
        folder = TESTS_FOLDER / f"{datetime.now():%Y-%m-%d_%H%M%S}-{secrets_id()}"
        folder.mkdir(parents=True)
        test = Test(folder)
        test.files.save_config(cfg)
        save_original(test, cfg, hold)
        record_start(test.files, account["equity"])
        test.save(name=tidy_name(name) or ("SPY, buy and hold" if hold else "") or f"${float(account['equity']):,.0f} test",
                  created=today(), account=number, on=False, hold=hold)
        if save:
            save_keys(test.files, key, secret)
        test.api, test.equity, test.equity_at = api, float(account["equity"]), time.time()
        tests[test.id] = test
    return test


def read_setup(new, api):
    """The rules chosen step by step in the New test wizard."""
    mode, risk = new.get("mode"), new.get("risk_level")
    if mode not in ("momentum", "dip", "me"):
        raise ValueError("choose what this test should do")
    if risk not in bot.RISK_LEVELS:
        raise ValueError('"Risk level" must be Safe, Moderate, or Aggressive')
    mine = mode == "me"
    also = not mine and new.get("also_mine") is True
    return {**read_rules(new), "auto_pick": not mine, "strategy": "momentum" if mine else mode,
            "risk_level": risk, "symbols": read_symbols(new.get("symbols"), api) if mine or also else [],
            "sell_only": [], "also_mine": also,
            **{key: new.get(key, bot.DEFAULT_RULES[key]) is True for key in SWITCHES}}


def read_symbols(text, api):
    """Symbols typed as a list, such as 'AAPL, SPY, BTC/USD'. Coins are the ones with a slash."""
    typed = re.split(r"[\s,;]+", str(text or "").strip().upper())
    return list(dict.fromkeys(find_symbol(api, "coin" if "/" in s or s.endswith("-USD") else "stock", s)[0]
                              for s in typed if s))


def check_setup(key, secret, symbols):
    """Try the keys, and any symbols, before the test is made. Saves nothing."""
    api = bot.Alpaca(key, secret)
    account = api.account()                 # raises if the keys are wrong
    check_not_used(account.get("id") or account.get("account_number"))
    return {"equity": float(account["equity"]), "symbols": read_symbols(symbols, api)}


def hold_spy_rules(equity):
    """Put nearly everything into SPY once and never sell. A yardstick for the other tests."""
    amount = max(1, min(100000, int(equity * 0.99)))    # leaves a little room for price moves
    return bot.check_config({
        **bot.DEFAULT_RULES, "auto_pick": False, "symbols": ["SPY"], "weekly_buy_dollars": amount,
        "max_dollars_per_symbol": amount, "max_total_dollars": amount,
        "sell_if_up_percent": 1000, "sell_if_down_percent": 100, "total_loss_percent": 0,
        "broker_stops": False})


def make_hold_spy(test):
    """Turn a test that hasn't bought anything yet into the SPY yardstick."""
    if test.api.positions() or read_trades(test.files.trades):
        raise ValueError("this test has already bought something, so it wouldn't be a clean "
                         "comparison. Use a fresh paper account for the SPY test")
    with test.lock:
        test.files.save_config(hold_spy_rules(float(test.api.account()["equity"])))
        test.save(hold=True, name="SPY, buy and hold")
    test.files.log("Changed to buy and hold SPY.")


def secrets_id():
    return secrets.token_hex(2)


def move_old_data():
    """Bring results from version 12 and earlier into the tests folder."""
    old = bot.HERE / "old_tests"
    for folder in sorted(old.iterdir()) if old.exists() else []:
        target = TESTS_FOLDER / folder.name
        start, summary = read_json(folder / "start.json"), read_json(folder / "summary.json")
        if not folder.is_dir() or target.exists() or not (start or (folder / "trades.csv").exists()):
            continue
        TESTS_FOLDER.mkdir(exist_ok=True)
        files = bot.Files(folder)
        if summary.get("rules"):
            files.save_config(summary["rules"])
        bot.write_file(files.info, json.dumps({
            "name": summary.get("name") or "Unnamed test", "created": start.get("date"),
            "ended": summary.get("date") or folder.name[:10], "equity": summary.get("equity")}))
        folder.replace(target)

    names = ("start.json", "trades.csv", "bot.log", "picks.json", "last_check.txt", "paper_keys.json")
    if any((bot.HERE / n).exists() for n in ("start.json", "trades.csv", "paper_keys.json")):
        start = read_json(bot.HERE / "start.json")
        target = TESTS_FOLDER / "from-version-12"       # fixed name, so a crash resumes here
        target.mkdir(parents=True, exist_ok=True)
        if not (target / "test.json").exists():
            if (bot.HERE / "config.json").exists():
                shutil.copy2(bot.HERE / "config.json", target / "config.json")
            name = f"${float(start['equity']):,.0f} test" if start.get("equity") else "First test"
            bot.write_file(target / "test.json", json.dumps({
                "name": name, "created": start.get("date") or today(), "on": True}))
        for n in names:
            if (bot.HERE / n).exists():
                (bot.HERE / n).replace(target / n)


def load_tests():
    move_old_data()
    for folder in sorted(TESTS_FOLDER.iterdir()) if TESTS_FOLDER.exists() else []:
        if (folder / "test.json").exists():
            tests[folder.name] = Test(folder)
    ordered = sorted(tests.values(), key=lambda t: (t.info.get("created") or "", t.id))
    tests.clear()
    tests.update((t.id, t) for t in ordered)


def connect_saved(test, start):
    """Reconnect with saved keys. Keeps trying if the internet isn't up yet."""
    try:
        saved = read_json(test.files.keys)
        while not test.ended and test.api is None:
            try:
                test.connect(saved["key"], saved["secret"], False)
            except bot.ApiError as e:
                if e.status in (401, 403):
                    test.files.log("Alpaca rejected the saved keys.")
                    return
                time.sleep(20)
            except OSError:
                time.sleep(20)
        if start:
            test.start()
    except (Exception, SystemExit) as e:
        test.files.log(f"Could not start: {e}")
    finally:
        test.connecting = False


# ---------- company names ----------

NAMES = bot.HERE / "names.json"     # remembered, so each name is only looked up once
names_lock = threading.Lock()


def short_name(name):
    """'Apple Inc. Common Stock' becomes 'Apple Inc.', 'Bitcoin / US Dollar' becomes 'Bitcoin'."""
    name = name.split(" / ")[0].split("/")[0] if name.upper().endswith(("USD", "US DOLLAR")) else name
    name = re.split(r",?\s+(?:(?:Class|Series) [A-Z]\s+)?(?:Common (?:Stock|Shares?)|Ordinary Shares?|"
                    r"(?:Sponsored )?American Depositary)", name, maxsplit=1)[0]
    return name.strip(" -,") or ""


def names_for(symbols, api):
    """{symbol without slash: name}. A name that can't be found yet is simply left out."""
    wanted = list(dict.fromkeys(symbols))
    with names_lock:
        known = read_json(NAMES)
        missing = [s for s in wanted if bot.plain(s) not in known][:10]   # a few at a time
        if api and missing:
            for symbol in missing:
                try:
                    asset = api.asset(symbol)
                except (bot.ApiError, OSError):
                    break
                known[bot.plain(symbol)] = short_name((asset or {}).get("name") or "")
            bot.write_file(NAMES, json.dumps(known, indent=1))
    return {bot.plain(s): known[bot.plain(s)] for s in wanted if known.get(bot.plain(s))}


# ---------- what to trade ----------

def find_symbol(api, kind, text):
    """The proper symbol and its details, or a plain reason why it can't be bought."""
    symbol = clean(text).upper()
    if not symbol:
        raise ValueError("type a symbol first, such as AAPL or BTC")
    if kind == "coin":
        symbol = symbol.split("/")[0].removesuffix("-USD") + "/USD"
    elif "/" in symbol:
        raise ValueError(f"{symbol} looks like a coin. Choose Coin and try again")
    asset = api.asset(symbol)
    if asset is None or (asset.get("class") == "crypto") != (kind == "coin"):
        raise ValueError(f"Alpaca has no {kind} called {symbol}. Use the short symbol, not the name")
    if not asset.get("tradable", True):
        raise ValueError(f"{symbol} can't be traded on Alpaca right now")
    if kind == "stock" and not asset.get("fractionable", True):
        raise ValueError(f"{symbol} is only sold in whole shares, and this bot buys by dollar amount")
    return symbol, asset


def add_symbol(test, kind, text):
    symbol, asset = find_symbol(test.api, kind, text)
    with test.lock:
        cfg = test.files.load_config()
        if symbol not in cfg["symbols"]:
            cfg["symbols"].append(symbol)
        cfg["sell_only"] = [s for s in cfg["sell_only"] if s != symbol]
        test.files.save_config(cfg)
    test.files.log(f"Added {symbol} ({asset.get('name', '')}).")


def remove_symbol(test, symbol):
    held = bot.plain(symbol) in test.api.positions()
    with test.lock:
        cfg = test.files.load_config()
        if symbol not in cfg["symbols"]:
            return
        cfg["symbols"].remove(symbol)
        if held:
            cfg["sell_only"].append(symbol)
        test.files.save_config(cfg)
    test.files.log(f"Removed {symbol}. " + ("No more buying, but the sell rules still apply to what "
                                            "it holds." if held else "It holds none."))


def place(test, symbol, side, **amount):
    try:
        return test.api.submit(symbol, side, f"bot-hand-{side}-{bot.plain(symbol)}-{int(time.time())}", **amount)
    except bot.ApiError as e:
        if e.status == 401 or e.status >= 500:
            raise
        raise ValueError(f"Alpaca refused the order: {e}") from None


def buy_now(test, symbol, dollars, kind=None):
    """Buy something because the person asked. The test's own limits still apply."""
    symbol, cfg = clean(symbol).upper(), test.files.load_config()
    if kind:
        symbol, _ = find_symbol(test.api, kind, symbol)
    try:
        dollars = round(float(dollars), 2)
    except (TypeError, ValueError):
        raise ValueError("type how many dollars to buy") from None
    if not 1 <= dollars <= 100000:
        raise ValueError("the amount must be from $1 to $100,000")
    if test.info.get("hold"):
        raise ValueError("this test only holds SPY, so other buys would spoil the comparison")
    if test.selling() == "you":
        raise ValueError("this test is selling everything, so it can't buy")
    if test.info.get("stopped") == "loss" or test.files.load_picks()["closing"]:
        raise ValueError("this test hit its total loss limit, so it isn't buying")
    if not bot.is_coin(symbol) and not test.api.clock()["is_open"]:
        raise ValueError("the stock market is closed, so stocks can't be bought right now. Coins can")
    account, positions = test.api.account(), test.api.positions()
    mine = positions.get(bot.plain(symbol))
    held = float(mine["cost_basis"]) if mine else 0.0
    total = sum(float(p["cost_basis"]) for p in positions.values())
    for room, rule in ((cfg["max_dollars_per_symbol"] - held, '"Most in one stock or coin"'),
                       (cfg["max_total_dollars"] - total, '"Most in total"'),
                       (float(account.get("cash", "inf")), "the cash in this account")):
        if dollars > room:
            raise ValueError(f"that is more than {rule} allows. There is room for ${max(0, room):,.2f}")
    if float(account["equity"]) - float(account["last_equity"]) <= -cfg["daily_loss_limit_dollars"]:
        raise ValueError("this test hit its daily loss limit, so it isn't buying until tomorrow")
    if test.api.open_orders(symbol):
        raise ValueError(f"{symbol} already has an order in progress. Try again in a minute")
    if mine and not test.api.clear_stop(symbol):    # the bot sets a new one for the new amount
        raise ValueError(f"{symbol} may have just been sold. Try again in a minute")
    order = place(test, symbol, "buy", notional=f"{dollars:.2f}")
    test.files.note_hand_trade("buy", symbol)       # so the bot's sell rules look after it
    bot.record_result(test.api, test.files, order, "you bought it")


def sell_now(test, symbol):
    """Sell all of one holding because the person asked."""
    symbol = clean(symbol).upper()
    position = test.api.positions().get(bot.plain(symbol))
    if position is None:
        raise ValueError(f"this test no longer holds {symbol}")
    if not bot.is_coin(symbol) and not test.api.clock()["is_open"]:
        raise ValueError("the stock market is closed, so stocks can't be sold right now. Coins can")
    if test.api.open_orders(symbol):
        raise ValueError(f"{symbol} already has an order in progress. Try again in a minute")
    if not test.api.clear_stop(symbol):
        raise ValueError(f"{symbol} may have just been sold by its hard stop. Look again in a minute")
    test.files.note_hand_trade("sell", symbol)      # first, so it can't be bought back
    order = place(test, symbol, "sell", qty=position["qty"])
    gain = float(position["unrealized_plpc"]) * 100
    bot.record_result(test.api, test.files, order, f"you sold it, {gain:+.1f}% overall")


def set_mode(test, auto, mine):
    with test.lock:
        cfg = test.files.load_config()
        cfg["auto_pick"], cfg["also_mine"] = auto, auto and mine
        test.files.save_config(cfg)
    test.files.log("The bot now picks, and also buys from your list." if auto and mine else
                   "The bot now picks what to trade." if auto else "You now pick what to trade.")


RULES = {   # setting: (name on the page, lowest, highest, whole numbers only)
    "weekly_buy_dollars": ("Dollars per buy", 1, 100000, False),
    "dip_percent": ("Buy when down today", 0.5, 50, False),
    "hold_days": ("Trading days before it sells anyway", 1, 40, True),
    "sell_if_up_percent": ("Sell when up", 0.1, 1000, False),
    "sell_if_down_percent": ("Sell when down", 0.1, 100, False),
    "trail_percent": ("Drop from its high that sells", 0, 50, False),
    "auto_max_stocks": ("Most stocks at once", 0, 50, True),
    "auto_max_coins": ("Most coins at once", 0, 50, True),
    "auto_wait_days": ("Days before buying something again", 0, 90, True),
    "max_buys_per_day": ("Most buys in a day", 1, 500, True),
    "max_dollars_per_symbol": ("Most in one stock or coin", 1, 100000, False),
    "max_total_dollars": ("Most in total", 1, 100000, False),
    "daily_loss_limit_dollars": ("Daily loss that stops buying", 1, 100000, False),
    "total_loss_percent": ("Total loss that stops the test", 0, 90, False),
    "auto_group_percent": ("Most in things that move together", 1, 100, False),
    "check_every_seconds": ("Seconds between checks", 15, 3600, True),
}


SWITCHES = {    # setting: (name on the page, what it does)
    "auto_size_by_risk": ("Buy less of things that swing more",
                          "A jumpy stock or coin gets as little as a quarter of your usual amount, so it can't "
                          "matter more than a steady one."),
    "broker_stops": ("Keep hard stops at Alpaca",
                     "Leaves a sell order at your loss level, or higher once a winner is being followed. It works even "
                     "if this computer is off. Stock stops last one day, so the app has to run on each trading day "
                     "to renew them. A fast drop can still sell for less, or skip past a coin's stop."),
    "daily_loss_sells": ("Sell everything after the daily loss limit",
                         "Also pauses the test until the next day. Without this, the limit only stops new buying. It "
                         "can lock in a loss right before prices recover."),
}


def read_rules(new):
    """Check the numbers from a form."""
    values = {}
    for key, (label, low, high, whole) in RULES.items():
        try:
            number = float(new[key])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f'"{label}" needs a number') from None
        if not low <= number <= high:
            raise ValueError(f'"{label}" must be from {low:,} to {high:,}')
        if whole and number != int(number):
            raise ValueError(f'"{label}" must be a whole number')
        values[key] = int(number) if number == int(number) else number
    if values["weekly_buy_dollars"] > values["max_dollars_per_symbol"]:
        raise ValueError('"Dollars per buy" can\'t be more than "Most in one stock or coin"')
    if values["weekly_buy_dollars"] > values["max_total_dollars"]:
        raise ValueError('"Dollars per buy" can\'t be more than "Most in total"')
    if values["trail_percent"] > values["sell_if_up_percent"]:
        raise ValueError('"Drop from its high that sells" can\'t be more than "Sell when up", '
                         "or a winner could turn into a loss")
    return values


def set_rules(test, new):
    values = read_rules(new)
    switches = {key: new.get(key) is True for key in SWITCHES}
    risk = new.get("risk_level")
    if risk is not None and risk not in bot.RISK_LEVELS:
        raise ValueError('"Risk level" must be Safe, Moderate, or Aggressive')
    strategy = new.get("strategy")
    if strategy is not None and strategy not in bot.STRATEGIES:
        raise ValueError('"Strategy" must be Momentum or Buy the dip')
    with test.lock:
        cfg = test.files.load_config()
        changed = [f"{RULES[k][0]}: {cfg[k]:g} to {v:g}" for k, v in values.items() if cfg[k] != v]
        changed += [f'"{SWITCHES[k][0]}" turned {"on" if v else "off"}' for k, v in switches.items() if cfg[k] != v]
        if strategy and strategy != cfg["strategy"]:
            changed.append(f"Strategy: {STRATEGY_NAMES[cfg['strategy']]} to {STRATEGY_NAMES[strategy]}")
            cfg["strategy"] = strategy
        if risk and risk != cfg["risk_level"]:
            changed.append(f"Risk level: {cfg['risk_level'].title()} to {risk.title()}")
            cfg["risk_level"] = risk
        cfg.update(values)
        cfg.update(switches)
        test.files.save_config(bot.check_config(cfg))
    if changed:
        test.files.log("Rules changed. " + "; ".join(changed) + ".")


STRATEGY_NAMES = {"momentum": "Momentum", "dip": "Buy the dip"}
SHOWN_FOR = {"dip_percent": " data-auto data-dip", "hold_days": " data-auto data-dip",
             "auto_max_stocks": " data-auto", "auto_max_coins": " data-auto data-mom",
             "auto_wait_days": " data-auto", "auto_group_percent": " data-auto"}


# ---------- sharing settings as a file ----------

FILE_KIND, FILE_FORMAT, FILE_LIMIT = "paper-trading-bot-settings", 1, 20000
ADDED_LATER = ("auto_wait_days", "max_buys_per_day", "total_loss_percent", "auto_group_percent")   # not in older files
SYMBOL = re.compile(r"[A-Z0-9.]{1,12}(/USD)?")


def export_settings(test):
    """Only the settings listed here go in the file. Never keys, accounts, holdings, or trades."""
    cfg = test.files.load_config()
    mode = "hold" if test.info.get("hold") else cfg["strategy"] if cfg["auto_pick"] else "me"
    settings = {"mode": mode}
    if mode != "hold":                  # its amounts come from the new account's balance
        settings.update({"risk_level": cfg["risk_level"], "symbols": cfg["symbols"] if mode == "me" or cfg["also_mine"] else []})
        settings.update({key: cfg[key] for key in (*RULES, *SWITCHES, "also_mine")})
    return {"kind": FILE_KIND, "format": FILE_FORMAT,
            "note": "Settings only. No keys, account details, holdings, or trades.", "settings": settings}


def import_settings(text):
    """Check a file from someone else. Keeps only known settings with sensible values."""
    if not isinstance(text, str) or len(text) > FILE_LIMIT:
        raise ValueError("that file is too big to be a settings file")
    try:
        data = json.loads(text.lstrip("\ufeff"))
    except (ValueError, RecursionError):
        raise ValueError("that isn't a settings file from this app") from None
    if not isinstance(data, dict) or data.get("kind") != FILE_KIND or not isinstance(data.get("settings"), dict):
        raise ValueError("that isn't a settings file from this app")
    if data.get("format") != FILE_FORMAT or isinstance(data["format"], bool):
        raise ValueError("that file was made by a different version of the app")
    given = data["settings"]
    mode = given.get("mode")
    if mode == "hold":
        return {"mode": "hold"}
    if mode not in ("momentum", "dip", "me"):
        raise ValueError("that file has a strategy this app doesn't know")
    if given.get("risk_level") not in bot.RISK_LEVELS:
        raise ValueError("that file has a risk level this app doesn't know")
    given = {**{key: bot.DEFAULT_RULES[key] for key in (*ADDED_LATER, *SWITCHES, "also_mine")}, **given}
    switches = {key: given[key] for key in (*SWITCHES, "also_mine")}
    if not all(isinstance(value, bool) for value in switches.values()):
        raise ValueError("that file has an on or off setting that doesn't look right")
    switches["also_mine"] = switches["also_mine"] and mode != "me"
    for key, (label, *_) in RULES.items():
        if isinstance(given.get(key), bool) or not isinstance(given.get(key), (int, float)):
            raise ValueError(f'that file is missing a number for "{label}"')
    try:
        numbers = read_rules(given)
    except OverflowError:
        raise ValueError("that file has a number that is far too big") from None
    symbols = given.get("symbols", []) if mode == "me" or switches["also_mine"] else []
    if (not isinstance(symbols, list) or len(symbols) > 50
            or not all(isinstance(s, str) and SYMBOL.fullmatch(s) for s in symbols)):
        raise ValueError("that file has a stock or coin symbol that doesn't look right")
    return {"mode": mode, "risk_level": given["risk_level"], "symbols": list(dict.fromkeys(symbols)), **numbers, **switches}


def save_original(test, cfg, hold):
    """Keep the settings a test was created with, so they can be brought back."""
    bot.write_file(test.files.folder / "original.json", json.dumps({"rules": cfg, "hold": hold}, indent=2) + "\n")


def read_original(test):
    """(settings, hold), or (None, False) if they weren't kept."""
    saved = read_json(test.files.folder / "original.json")
    try:
        return bot.check_config(dict(saved["rules"])), bool(saved.get("hold"))
    except (KeyError, TypeError, ValueError, SystemExit):
        return None, False


def differences(old, new):
    """What would change, in words."""
    found = []
    for key, label, show in (
            ("auto_pick", "Who picks", lambda v: "the bot" if v else "you"),
            ("strategy", "Strategy", STRATEGY_NAMES.get),
            ("risk_level", "Risk level", str.title),
            ("symbols", "Your stocks and coins", lambda v: ", ".join(v) or "none")):
        if old[key] != new[key]:
            found.append(f"{label}: {show(old[key])} to {show(new[key])}")
    found += [f"{RULES[k][0]}: {old[k]:g} to {new[k]:g}" for k in RULES if old[k] != new[k]]
    names = {"also_mine": "Also buy from your list", **{k: v[0] for k, v in SWITCHES.items()}}
    return found + [f"{name}: {'on' if old[k] else 'off'} to {'on' if new[k] else 'off'}"
                    for k, name in names.items() if old[k] != new[k]]


def to_original(test, cfg):
    """What Revert would change. None if the original settings weren't kept."""
    original, _ = read_original(test)
    return None if original is None else differences(cfg, original)


def revert(test):
    original, hold = read_original(test)
    if original is None:
        raise ValueError("this test's original settings weren't kept")
    held = test.api.positions()
    with test.lock:
        cfg = test.files.load_config()
        changed = differences(cfg, original)
        # Anything still held that leaves the list keeps its sell rules, as with Remove.
        original["sell_only"] = [s for s in dict.fromkeys(cfg["symbols"] + cfg["sell_only"])
                                 if s not in original["symbols"] and bot.plain(s) in held]
        test.files.save_config(original)
        test.save(hold=hold)
    test.files.log("Settings put back to the originals. " + ("; ".join(changed) + "." if changed else ""))


GROUPS = (("Buying", ("weekly_buy_dollars", "dip_percent", "auto_max_stocks", "auto_max_coins", "auto_wait_days",
                      "auto_size_by_risk")),
          ("Selling", ("sell_if_up_percent", "trail_percent", "sell_if_down_percent", "hold_days", "broker_stops")),
          ("Limits", ("max_dollars_per_symbol", "max_total_dollars", "auto_group_percent", "daily_loss_limit_dollars",
                      "total_loss_percent", "max_buys_per_day", "check_every_seconds",
                      "daily_loss_sells")))


SIMPLE = ("max_total_dollars", "total_loss_percent")     # what the short version of the Rules tab shows


def rule_boxes():
    html = ""
    for title, keys in GROUPS:
        adv = " data-adv" if title == "Selling" else ""
        html += f'<fieldset{adv}><legend>{title}</legend><div class="grid">'
        if title == "Buying":
            html += ('<label data-auto>Strategy<select name="strategy">'
                     + "".join(f'<option value="{k}">{v}</option>' for k, v in STRATEGY_NAMES.items())
                     + "</select></label>")
            html += ('<label data-auto>Risk level<select name="risk_level">'
                     + "".join(f'<option value="{r}">{r.title()}</option>' for r in bot.RISK_LEVELS)
                     + "</select></label>")
        for key in (k for k in keys if k in RULES):
            label, low, high, whole = RULES[key]
            unit = " (%)" if "percent" in key else " ($)" if "dollars" in key else ""
            html += (f'<label{SHOWN_FOR.get(key, "")}{"" if key in SIMPLE else " data-adv"}>{label}{unit}'
                     f'<input type="number" name="{key}" min="{low}" max="{high}" '
                     f'step="{1 if whole else "any"}" required></label>')
        html += "</div>"
        if title == "Buying":
            html += ('<div class="soft" data-auto data-mom style="margin-top:10px">Momentum: buys what rose most over '
                     'the last 20 days, and sells when that trend turns down. This is the original strategy.</div>'
                     '<div class="soft" data-auto data-dip style="margin-top:10px">Buy the dip: buys stocks that '
                     'are down at least this much today but still above their 50-day average, biggest drop first. '
                     'It looks every 15 minutes while the market is open, and it doesn\'t buy coins or check the '
                     'news.</div><div class="soft" data-auto style="margin-top:10px">Changing the strategy also '
                     'changes the selling rules, for what this test already holds too.</div>')
            html += ('<div class="soft" data-auto style="margin-top:10px">Risk is how much a price jumps from day '
                     'to day. Safe: the calmest third of the stocks it scans, plus large funds like SPY, and no '
                     'coins. Moderate: the middle third, and at most one coin. Aggressive: all of them. It applies '
                     'only to new buys, from the next scan. Safe still means the price can fall.</div>')
        if title == "Selling":
            html += ('<div class="soft" style="margin-top:10px">To let winners run, set a drop, such as 3. Once '
                     'something is up enough, the bot keeps it while it climbs and sells when it falls that far '
                     'from its highest price. Set it to 0 to sell right away.</div>')
        if title == "Limits":
            html += ('<div class="soft" style="margin-top:10px">If a test falls this far below where it started, the '
                     'bot sells everything in it and stops. Set it to 0 to turn that off. Stocks can only be sold '
                     'while the market is open, and a fast drop can go past the limit.<span data-auto data-adv> Set the '
                     'amount in things that move together to 100 for no limit.</span></div>')
        for key in (k for k in keys if k in SWITCHES):
            label, about = SWITCHES[key]
            html += (f'<label class="tick sw" data-adv{" data-auto" if key.startswith("auto_") else ""}>'
                     f'<input type="checkbox" name="{key}"><span>{label}<span class="soft">{about}</span></span></label>')
        html += "</fieldset>"
    return html


WIZARD = (      # step: ((setting, shown for, help), ...)
    ("weekly_buy_dollars", 2, "momentum dip me", "How much it spends on each buy. If you pick, this is once a week for "
                                                 "each stock or coin."),
    ("dip_percent", 2, "dip", "The stock must also still be above its 50-day average."),
    ("auto_max_stocks", 2, "momentum dip", "It stops buying new stocks once it holds this many."),
    ("auto_max_coins", 2, "momentum", "Set to 0 for no coins. Safe allows none, and Moderate at most one."),
    ("auto_wait_days", 2, "momentum dip", "After selling something, it leaves it alone this long. 0 means it can buy it "
                                          "back at the next scan."),
    ("sell_if_up_percent", 3, "momentum dip me", "Takes the profit once a holding has gained this much."),
    ("trail_percent", 3, "momentum dip me", "0 sells right away. To let winners run, set a drop, such as 3. The bot "
                                            "then keeps a winner while it climbs and sells after it falls that far."),
    ("sell_if_down_percent", 3, "momentum dip me", "Sells to limit the loss once a holding is down this much."),
    ("hold_days", 3, "dip", "Sells anything that hasn't gone up or down enough by then."),
    ("max_dollars_per_symbol", 4, "momentum dip me", "Stops buying a stock or coin at this total."),
    ("max_total_dollars", 4, "momentum dip me", "The most it can have invested at once."),
    ("auto_group_percent", 4, "momentum dip", "100 is no limit. A lower number keeps one bad day from hitting most of "
                                              "the money at once."),
    ("daily_loss_limit_dollars", 4, "momentum dip me", "If the account falls this much in a day, it stops buying until "
                                                       "tomorrow. It can still sell."),
    ("total_loss_percent", 4, "momentum dip me", "If the test falls this far below where it started, it sells everything "
                                                 "and stops. 0 turns this off."),
    ("max_buys_per_day", 4, "momentum dip me", "A safety limit in case something goes wrong. Sales are never held back."),
    ("check_every_seconds", 4, "momentum dip me", "How often it looks at what it holds. 60 is fine for most tests."),
)


WIZARD_SWITCHES = {"auto_size_by_risk": (2, "momentum dip"), "broker_stops": (3, "momentum dip me"),
                   "daily_loss_sells": (4, "momentum dip me")}


def wizard_boxes(step):
    html = ""
    for key, at, shown, about in WIZARD:
        if at == step:
            label, low, high, whole = RULES[key]
            unit = " (%)" if "percent" in key else " ($)" if "dollars" in key else ""
            html += (f'<label data-w="{shown}">{label}{unit}<input type="number" name="{key}" min="{low}" '
                     f'max="{high}" step="{1 if whole else "any"}" required><span class="sub">{about}</span></label>')
    for key, (at, shown) in WIZARD_SWITCHES.items():
        if at == step:
            html += (f'<label class="tick" data-w="{shown}"><input type="checkbox" name="{key}"><span>{SWITCHES[key][0]}'
                     f'<span class="sub">{SWITCHES[key][1]}</span></span></label>')
    return html


# ---------- its own window, and an icon ----------

def app_browser():
    """A browser that can show a page as a plain window, with no tabs or address bar."""
    if sys.platform == "darwin":
        for folder in (Path("/Applications"), Path.home() / "Applications"):
            for name in ("Google Chrome", "Microsoft Edge", "Brave Browser"):
                if (folder / f"{name}.app").exists():
                    return folder / f"{name}.app"
    elif sys.platform == "win32":
        for variable in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
            for name in (r"Google\Chrome\Application\chrome.exe",
                         r"Microsoft\Edge\Application\msedge.exe"):
                path = Path(os.environ.get(variable, "")) / name
                if os.environ.get(variable) and path.exists():
                    return path
    return None


def open_window(url):
    browser = app_browser()
    options = [f"--app={url}", "--window-size=880,1000"]
    try:
        if browser and sys.platform == "darwin":
            subprocess.run(["open", "-na", str(browser), "--args", *options], check=True)
            return
        if browser:
            subprocess.Popen([str(browser), *options])
            return
    except (OSError, subprocess.CalledProcessError):
        pass
    webbrowser.open(url)


def icon_path():
    return Path.home() / "Applications" / f"{NAME}.app"


def make_icon():
    if sys.platform != "darwin":
        raise ValueError("the icon is for Macs only. On Windows, double-click app.py")
    program = icon_path() / "Contents" / "MacOS" / "start"
    program.parent.mkdir(parents=True, exist_ok=True)
    command = f"{shlex.quote(sys.executable)} {shlex.quote(str(Path(__file__).resolve()))}"
    program.write_text(f"#!/bin/sh\nnohup {command} >/dev/null 2>&1 &\n", encoding="utf-8")
    program.chmod(0o755)
    (icon_path() / "Contents" / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundleName": NAME, "CFBundleIdentifier": "com.papertradingbot.icon",
        "CFBundleExecutable": "start", "CFBundlePackageType": "APPL", "CFBundleVersion": "1",
        "LSUIElement": True}))
    subprocess.run(["open", "-R", str(icon_path())], check=False)   # show it in Finder


update_after = None             # set when the person clicks Update


def start_update(server):
    global update_after
    newer = newer_version()
    if newer is None:
        raise ValueError("no newer version was found in this folder")
    install(newer)                  # raises if the files aren't right, before anything stops
    update_after = newer[0]
    threading.Thread(target=quit_app, args=(server,), daemon=True).start()


def quit_app(server):
    for test in active():
        test.stop_event.set()       # not test.stop(), so it resumes next time
    for test in active():
        test.wait(30)
    server.shutdown()


# ---------- automatic start ----------

def launcher_file():
    """The one small file that makes this computer open the app at sign-in."""
    if sys.platform == "win32":
        return (Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup"
                / "PaperTradingBot.bat")
    if sys.platform == "darwin":
        return Path.home() / "Library/LaunchAgents/com.papertradingbot.app.plist"
    return None


def auto_on():
    path = launcher_file()
    return path is not None and path.exists()


def set_auto(on):
    path = launcher_file()
    if path is None:
        raise ValueError("automatic start works on Windows and Mac only")
    if not on:
        path.unlink(missing_ok=True)
        return
    if not any(t.files.keys.exists() for t in active()):
        raise ValueError("no keys are saved yet. Start a test with 'Remember on this computer' "
                         "ticked first")
    script = Path(__file__).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        python = sys.executable.replace("pythonw.exe", "python.exe").replace("%", "%%")
        target = str(script).replace("%", "%%")
        path.write_bytes(("@echo off\r\nchcp 65001 >nul\r\n"
                          f'start "Paper trading bot" /min "{python}" "{target}"\r\n'
                          ).encode("utf-8"))
    else:
        for name in ("Desktop", "Documents", "Downloads"):
            if (Path.home() / name) in script.parents:
                raise ValueError(f"Macs block automatic start from {name}. Move the bot's folder "
                                 "into your home folder, open app.py from there, and try again")
        path.write_bytes(plistlib.dumps({
            "Label": "com.papertradingbot.app",
            "ProgramArguments": [sys.executable, str(script)],
            "RunAtLoad": True}))


# ---------- how a test is doing ----------

COIN_FEE = 0.0025       # Alpaca's highest coin fee, each time you buy or sell
SLIPPAGE = 0.0005       # a guess at paying slightly more, or getting slightly less, than the price
spy_cache = {}          # test id -> the last comparison with SPY


def costs(trades):
    """A rough guess at what these trades would have cost with real money."""
    total = 0.0
    for t in trades:
        if t["status"] == "filled" and t["price"]:
            total += float(t["shares"]) * float(t["price"]) * (
                SLIPPAGE + (COIN_FEE if bot.is_coin(t["symbol"]) else 0))
    return round(total, 2)


def started_at(test):
    """When a test began, in seconds. Older tests only kept the day, so check their log."""
    start = read_json(test.files.start)
    if start.get("time"):
        return start["time"]
    try:
        with test.files.activity.open(encoding="utf-8") as f:
            return datetime.strptime(f.readline()[:19], "%Y-%m-%d %H:%M:%S").timestamp()
    except (OSError, ValueError):
        return datetime.strptime(start["date"], "%Y-%m-%d").timestamp()


def compare(test):
    """What the same money would be worth in SPY, bought at the first price after the start."""
    known = spy_cache.get(test.id)
    if known and time.time() - known["at"] < 300:
        return known
    begun = datetime.fromtimestamp(started_at(test), timezone.utc)
    bars = test.api.prices("SPY", "15Min", begun.strftime("%Y-%m-%dT%H:%M:%SZ"))
    money = float(read_json(test.files.start)["equity"])
    points = [[t, money * price / bars[0][1]] for t, price in bars]
    known = {"at": time.time(), "points": points,
             "percent": (bars[-1][1] / bars[0][1] - 1) * 100 if bars else None}
    spy_cache[test.id] = known
    return known


def thin(points, most=400):
    step = max(1, len(points) // most)
    return points[::step] + ([points[-1]] if points and (len(points) - 1) % step else [])


def value_graph(test):
    """Account value over time, next to the same money in SPY."""
    start = read_json(test.files.start)
    if not start:
        return {"value": [], "spy": []}
    value = [[started_at(test) * 1000, float(start["equity"])]]
    try:
        for line in test.files.history.read_text(encoding="utf-8").splitlines():
            when, equity = line.split(",")
            value.append([int(when) * 1000, float(equity)])
    except (OSError, ValueError):
        pass
    if test.equity is not None and test.equity_at:
        value.append([test.equity_at * 1000, test.equity])
    spy = []
    if test.api:
        spy = [[datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp() * 1000, v]
               for t, v in compare(test)["points"]]
    return {"value": thin(value), "spy": thin(spy)}


def day_by_day(test):
    """What a test made on each day, midnight to midnight, from the values saved while it ran."""
    start = read_json(test.files.start)
    if not start:
        return {"days": []}
    begun, first, last = started_at(test), float(start["equity"]), {}
    readings = []
    try:
        for line in test.files.history.read_text(encoding="utf-8").splitlines():
            try:
                when, equity = line.split(",")
                readings.append((int(when), float(equity)))
            except ValueError:              # a line cut short by a crash
                continue
    except OSError:
        pass
    seen, value = test.files.last_check()
    if value is not None:
        readings.append((seen, float(value)))
    if test.equity is not None and test.equity_at:
        readings.append((test.equity_at, float(test.equity)))
    for when, equity in sorted(readings):
        if when >= begun - 60 and equity > 0:
            last[datetime.fromtimestamp(when).date()] = equity
    days, before, since = [], first, datetime.fromtimestamp(begun).date()
    for day, equity in sorted(last.items()):
        # Nothing was saved on some days, such as when the app was closed. This row then covers them too.
        gap = (day - since).days > (1 if days else 0)
        days.append({"day": day.isoformat(), "end": equity, "made": equity - before,
                     "percent": (equity / before - 1) * 100, "total": equity - first,
                     "since": since.isoformat() if gap else None})
        before, since = equity, day
    return {"days": days[::-1], "today": today()}


# ---------- live market ----------

WATCHLIST = bot.HERE / "watchlist.json"
PER_PAGE = 50
market_cache = {}
market_lock = threading.Lock()


def remembered(key, seconds, fetch):
    """Keep slow-changing lists for a while, so live prices stay well inside Alpaca's free limit."""
    with market_lock:
        kept = market_cache.get(key)
        if not kept or time.time() - kept[0] > seconds:
            kept = market_cache[key] = (time.time(), fetch())
        return kept[1]


def every_stock(api):
    return {a["symbol"]: {"name": short_name(a.get("name") or ""), "buyable": bool(a.get("fractionable"))}
            for a in api.assets("us_equity") if a.get("tradable")}


def every_coin(api):
    return {a["symbol"]: {"name": short_name(a.get("name") or ""), "buyable": True}
            for a in api.assets("crypto") if a.get("tradable") and a["symbol"].endswith("/USD")}


def watchlist():
    try:
        saved = json.loads(WATCHLIST.read_text(encoding="utf-8"))
        return [s for s in saved if isinstance(s, str)]
    except (OSError, ValueError):
        return []


def set_watched(symbol, on):
    symbol = clean(symbol).upper()
    with market_lock:
        kept = [s for s in watchlist() if s != symbol]
        if on and len(kept) >= 200:
            raise ValueError("your watchlist is full. Remove something first")
        bot.write_file(WATCHLIST, json.dumps(kept + [symbol] if on else kept))


def live_price(snap, today_there):
    """Price now, and the change since the last close."""
    trade, day, before = (snap.get(k) or {} for k in ("latestTrade", "dailyBar", "prevDailyBar"))
    price = trade.get("p") or day.get("c")
    if not price:
        return {}
    # Before the open, the newest full day is yesterday, so compare an early trade with that.
    early = day.get("t", "")[:10] < today_there <= trade.get("t", "")[:10]
    base = day.get("c") if early else before.get("c")
    when = trade.get("t")
    return {"price": price, "change": price - base if base else None,
            "percent": (price / base - 1) * 100 if base else None, "low": day.get("l"), "high": day.get("h"),
            "time": when and datetime.strptime(when[:19], "%Y-%m-%dT%H:%M:%S").replace(
                tzinfo=timezone.utc).timestamp() * 1000}


def market(view, search, page):
    """One page of live prices."""
    api = next((t.api for t in active() if t.api), None)
    if api is None:
        raise ValueError("connect a test first. Live prices use its Alpaca keys")
    stocks = remembered("stocks", 12 * 3600, lambda: every_stock(api))
    coins = remembered("coins", 12 * 3600, lambda: every_coin(api))
    clock = remembered("clock", 60, api.clock)
    everything, words, total = {**stocks, **coins}, " ".join(str(search or "").upper().split()), 0
    if words:
        def rank(symbol):
            short, name = symbol.split("/")[0], everything[symbol]["name"].upper()
            return (short != words, not short.startswith(words), not name.startswith(words), len(short), symbol)
        found = [s for s, a in everything.items() if words in s or words in a["name"].upper()]
        symbols, total = sorted(found, key=rank)[:PER_PAGE], len(found)
    elif view == "coins":
        symbols = sorted(coins)
    elif view == "mine":
        symbols = [s for s in watchlist() if s in everything]
    elif view == "all":
        symbols, total = sorted(stocks), len(stocks)
        page = max(0, min(page, (total - 1) // PER_PAGE))
        symbols = symbols[page * PER_PAGE:(page + 1) * PER_PAGE]
    elif view in ("gainers", "losers"):
        moved = remembered("movers", 60, api.movers)
        symbols = [m["symbol"] for m in moved.get(view) or [] if stocks.get(m["symbol"], {}).get("buyable")]
    else:
        symbols = [s for s in remembered("busiest", 60, api.busiest_stocks) if s in stocks]
    snaps = {}
    for kind in (False, True):
        wanted = [s for s in symbols if bot.is_coin(s) == kind]
        if wanted:
            snaps.update(api.snapshots(wanted, kind))
    kept, today_there = set(watchlist()), clock["timestamp"][:10]
    rows = [{"symbol": s, "coin": bot.is_coin(s), **everything[s], "watched": s in kept,
             **live_price(snaps.get(s) or {}, today_there)} for s in symbols]
    if view == "coins" and not words:
        rows.sort(key=lambda r: -(r.get("percent") if r.get("percent") is not None else -999))
    return {"rows": rows, "total": total, "page": page, "pages": -(-total // PER_PAGE) if view == "all" else 1,
            "market_open": clock["is_open"], "next_open": clock["next_open"]}


# ---------- insights ----------

FOLLOW_DAYS = 14        # how long to keep watching something after it is sold
insight_cache = {}


def insights(test):
    """What the holdings have in common, and what happened after each sale."""
    if test.api is None:
        raise ValueError("enter this test's keys first")
    positions = test.api.positions()
    sales = [t for t in read_trades(test.files.trades)
             if t["side"] == "sell" and t["status"] == "filled" and t["price"]][:100]
    key, known = (sorted(positions), len(sales)), insight_cache.get(test.id)
    if not known or known["key"] != key or time.time() - known["at"] > 600:
        held = {}
        for s, p in positions.items():
            coin = p.get("asset_class") == "crypto" and s.endswith("USD")
            held[s[:-3] + "/USD" if coin else s] = float(p["market_value"])
        now = datetime.now()
        since = (now - timedelta(days=50)).strftime("%Y-%m-%d")
        first = min([since] + [t["time"][:10] for t in sales])
        prices = {}
        for coins in (False, True):
            wanted = [s for s in dict.fromkeys(list(held) + [t["symbol"] for t in sales])
                      if bot.is_coin(s) == coins]
            if wanted:
                prices.update(test.api.daily_prices(wanted, coins, first))
        recent = {s: bot.moves([p for p in prices.get(s, []) if p[0] >= since]) for s in held}
        total = sum(held.values()) or 1
        groups = [{"symbols": sorted(g, key=lambda s: -held[s]), "value": sum(held[s] for s in g),
                   "percent": sum(held[s] for s in g) / total * 100} for g in bot.group_together(recent)]
        after = []
        for t in sales:
            sold, last = datetime.strptime(t["time"][:10], "%Y-%m-%d"), None
            for day, price in prices.get(t["symbol"], []):
                if 0 <= (datetime.strptime(day, "%Y-%m-%d") - sold).days <= FOLLOW_DAYS:
                    last = price
            price = float(t["price"])
            after.append({"symbol": t["symbol"], "time": t["time"], "reason": t["reason"], "price": price,
                          "later": last, "percent": last and (last / price - 1) * 100,
                          "dollars": last and (last - price) * float(t["shares"]),
                          "done": (now - sold).days > FOLLOW_DAYS})
        known = {"key": key, "at": time.time(), "after": after,
                 "groups": sorted(groups, key=lambda g: -g["value"])}
        insight_cache[test.id] = known
    symbols = [s for g in known["groups"] for s in g["symbols"]] + [a["symbol"] for a in known["after"]]
    return {"groups": known["groups"], "after": known["after"], "names": names_for(symbols, test.api)}


# ---------- daily recap ----------

def worth_knowing(lines):
    """Turn a stretch of the activity log into a few plain sentences."""
    notes, changes, dropped, starts, alike = [], [], 0, 0, set()

    def add(note, where=notes):
        if note not in where:
            where.append(note)
    for line in lines:
        text = line[19:].strip()
        if text.startswith("GAP: nothing ran "):
            add("The computer was probably asleep " + text[len("GAP: nothing ran "):].split(". ")[0]
                + ". Nothing could be bought or sold then.")
        elif text.startswith("TOTAL LOSS LIMIT"):
            add("It hit its total loss limit, so it sold everything and stopped.")
        elif text.startswith("DAILY LOSS LIMIT"):
            add("It hit its daily loss limit, so it sold everything and paused until the next day.")
        elif text.startswith("Daily loss limit"):
            add("It hit its daily loss limit, so it stopped buying for the day.")
        elif text.startswith("At the total spending cap"):
            add('It reached "Most in total", so it stopped buying.')
        elif text.startswith("Not enough cash") or "not enough cash" in text:
            add("It ran out of cash for new buys.")
        elif "moves with things the bot already holds" in text:
            alike.add(text.split()[1].rstrip(":"))
        elif text.startswith("Rules changed. "):
            add("Rules changed: " + text[len("Rules changed. "):], changes)
        elif text.startswith(("You now pick", "The bot now picks", "Settings put back")):
            add(text, changes)
        elif "Keeping it, and selling if it drops" in text:
            add(text)
        elif text.startswith(("Connection problem", "Alpaca error")):
            dropped += 1
        elif text.startswith("Bot started"):
            starts += 1
        elif "changed" in text and text.startswith("Skipped ") or text.startswith(("CHECK: ", "Reached the most buys")):
            add(text.removeprefix("CHECK: "))
        elif "refused" in text or text.startswith(("Could not", "Unexpected problem", "Paused until", "Alpaca rejected")):
            add(text)
    if alike:
        add(f"It skipped {', '.join(sorted(alike))} to avoid too much of the same thing.")
    if dropped >= 3:
        add(f"The connection dropped {dropped} times. The bot kept trying and carried on.")
    if starts >= 3:
        add(f"The app or bot was restarted {starts} times. Nothing sells while it is off.")
    return notes[:8] + changes[-4:]             # problems first, then the latest changes


def recap(test, day):
    """One day in plain words. Uses the snapshot saved at the close, or today so far."""
    saved, now = test.files.load_recaps(), None
    if test.api and not test.ended:
        clock = test.api.clock()
        now = clock["timestamp"][:10]
        if now not in saved:
            saved[now] = {**bot.snapshot(test.api, clock), "so_far": True}
    days = sorted(saved)
    if not days:
        return {"days": [], "day": None}
    day = day if day in saved else days[-1]
    snap, earlier = saved[day], [d for d in days if d < day]
    start = read_json(test.files.start)
    midnight = datetime.strptime(day, "%Y-%m-%d").timestamp()
    if earlier:                             # cover everything since the last recap, weekends included
        before = saved[earlier[-1]]
        since, was, spy_was = before["time"], before["equity"], before.get("spy")
    elif start and started_at(test) >= midnight:
        since, was, spy_was = started_at(test) - 1, float(start["equity"]), snap.get("spy_before")
    else:
        since, was, spy_was = midnight, snap["last_equity"], snap.get("spy_before")

    def inside(stamp):
        try:
            return since < datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").timestamp() <= snap["time"]
        except ValueError:
            return False
    trades = [t for t in read_trades(test.files.trades)[::-1] if inside(t["time"])]
    filled = [t for t in trades if t["status"] == "filled" and t["price"]]
    lines = tail(test.files.activity, 5000)
    movers = sorted((p for p in snap["positions"] if abs(p["today"]) >= 0.01), key=lambda p: p["today"])
    symbols = [t["symbol"] for t in filled] + [p["symbol"] for p in snap["positions"]]
    return {
        "days": days[::-1], "day": day, "so_far": bool(snap.get("so_far")), "since_last": bool(earlier),
        "equity": snap["equity"], "change": snap["equity"] - was, "percent": (snap["equity"] / was - 1) * 100,
        "spy": (snap["spy"] / spy_was - 1) * 100 if snap.get("spy") and spy_was else None,
        "hold": bool(test.info.get("hold")), "holding": len(snap["positions"]),
        "bought": [{"symbol": t["symbol"], "dollars": float(t["shares"]) * float(t["price"]),
                    "reason": t["reason"]} for t in filled if t["side"] == "buy"],
        "sold": [{"symbol": t["symbol"], "dollars": float(t["shares"]) * float(t["price"]),
                  "reason": t["reason"]} for t in filled if t["side"] == "sell"],
        "best": movers[-1] if movers and movers[-1]["today"] > 0 else None,
        "worst": movers[0] if movers and movers[0]["today"] < 0 else None,
        "notes": worth_knowing([x for x in lines if inside(x[:19])]),
        "next_open": snap["next_open"],
        "names": names_for(symbols, test.api)}


# ---------- taxes ----------
#
# What the same trades could mean for US federal tax if the money were real. Oldest shares are
# sold first. Selling a stock at a loss and buying it within 30 days before or after (a "wash
# sale") moves that loss into the cost of the new shares. That rule doesn't cover coins today.

TAX_RATES = bot.HERE / "tax_rates.json"
BRACKETS, LONG_RATES = (10, 12, 22, 24, 32, 35, 37), (0, 15, 20)
WASH_DAYS = 30
DUST = 0.005            # ignore differences smaller than this share of a sale: rounding and coin fees


def tax_rates():
    saved = read_json(TAX_RATES)
    return {"short": saved.get("short", 22), "long": saved.get("long", 15),
            "state": saved.get("state", 0), "yours": bool(saved)}


def set_tax_rates(d):
    try:
        short, long, state = int(d["short"]), int(d["long"]), float(d["state"] or 0)
    except (KeyError, TypeError, ValueError):
        raise ValueError("state tax has to be a number") from None
    if short not in BRACKETS or long not in LONG_RATES:
        raise ValueError("choose your rates from the lists")
    if not 0 <= state <= 15:
        raise ValueError("state tax has to be from 0 to 15 percent")
    bot.write_file(TAX_RATES, json.dumps({"short": short, "long": long, "state": state}))


def with_slash(symbol):
    """Alpaca sometimes writes coins without the slash. No US stock symbol is this long."""
    return symbol[:-3] + "/USD" if "/" not in symbol and len(symbol) > 5 and symbol.endswith("USD") else symbol


def saved_fills(test):
    saved = read_json(test.files.fills)
    return saved if isinstance(saved, list) else []


def update_fills(test):
    """Add Alpaca's newest trades to the copy kept with the test."""
    with test.lock:
        known = saved_fills(test)
        seen = {f["id"] for f in known}
        new = [{k: f.get(k) for k in ("id", "transaction_time", "symbol", "side", "qty", "price", "order_id")}
               for f in test.api.fills(known[-1]["id"] if known else None) if f["id"] not in seen]
        if new:
            known += new
            bot.write_file(test.files.fills, json.dumps(known))
        return known


def orders_from_fills(fills):
    """One entry per order, since an order can fill in several pieces."""
    orders = {}
    for f in fills:
        when = datetime.fromisoformat(f["transaction_time"][:19] + "+00:00").astimezone().replace(tzinfo=None)
        qty, price = float(f["qty"]), float(f["price"])
        o = orders.setdefault(f.get("order_id") or f["id"], {
            "symbol": with_slash(f["symbol"]), "side": "buy" if f["side"] == "buy" else "sell",
            "qty": 0.0, "money": 0.0, "when": when})
        o["qty"], o["money"], o["when"] = o["qty"] + qty, o["money"] + qty * price, when
    return sorted(orders.values(), key=lambda o: o["when"])


def orders_from_log(trades):
    """The app's own list, for older tests that Alpaca can't be asked about any more."""
    return [{"symbol": t["symbol"], "side": t["side"], "qty": float(t["shares"]),
             "money": float(t["shares"]) * float(t["price"]),
             "when": datetime.strptime(t["time"], "%Y-%m-%d %H:%M:%S")}
            for t in trades[::-1] if t["price"] and float(t["shares"] or 0) > 0]


def over_a_year(bought, sold):
    try:
        anniversary = bought.replace(year=bought.year + 1)
    except ValueError:                      # bought on February 29
        anniversary = bought.replace(year=bought.year + 1, month=3, day=1)
    return sold > anniversary


def tax_sales(orders):
    """Match every sale with what was bought, oldest first. One entry per piece sold."""
    lots, waiting, sales = {}, {}, []       # waiting: losses that a purchase soon after would postpone

    def postpone(loss, shares, cost, bought):
        """Move a loss into newly bought shares, and count the time the old ones were held."""
        loss["sale"]["postponed"] += shares * loss["each"]
        return {"qty": shares, "cost": cost + shares * loss["each"], "paid": cost, "bought": bought,
                "held_from": bought - loss["held"], "used": True}

    for number, o in enumerate(orders):
        symbol, day, coin = o["symbol"], o["when"].date(), bot.is_coin(o["symbol"])
        mine = lots.setdefault(symbol, [])
        if o["side"] == "buy":
            qty = o["qty"] * (1 - COIN_FEE) if coin else o["qty"]     # coin fees come out of the coins
            each, left = o["money"] / qty, qty
            for loss in waiting.get(symbol, []):
                shares = min(left, loss["qty"])
                if shares > 1e-9 and (day - loss["day"]).days <= WASH_DAYS:
                    mine.append({**postpone(loss, shares, shares * each, day), "buy": number})
                    loss["qty"] -= shares
                    left -= shares
            if left > 1e-9:
                mine.append({"qty": left, "cost": left * each, "paid": left * each, "bought": day,
                             "held_from": day, "used": False, "buy": number})
            continue

        each, left = o["money"] * (1 - COIN_FEE if coin else 1) / o["qty"], o["qty"]
        pieces, touched = [], set()
        while mine and left > o["qty"] * 1e-9:
            lot = mine[0]
            shares = min(left, lot["qty"])
            part = shares / lot["qty"]
            sale = {"symbol": symbol, "order": number, "when": o["when"], "qty": shares,
                    "bought": lot["bought"], "sold": day, "proceeds": shares * each,
                    "cost": lot["cost"] * part, "paid": lot["paid"] * part, "postponed": 0.0,
                    "long": over_a_year(lot["held_from"], day)}
            pieces.append((sale, day - lot["held_from"]))
            touched.add(lot["buy"])
            lot.update(qty=lot["qty"] - shares, cost=lot["cost"] - sale["cost"], paid=lot["paid"] - sale["paid"])
            left -= shares
            if lot["qty"] <= shares * DUST and lot["qty"] * each < 0.05:
                sale["cost"] += lot["cost"]
                sale["paid"] += lot["paid"]
                mine.pop(0)
            elif lot["qty"] <= 1e-9:
                mine.pop(0)
        if left > o["qty"] * DUST:          # sold more than was ever seen being bought
            sales.append({"symbol": symbol, "order": number, "when": o["when"], "qty": left, "bought": None,
                          "sold": day, "proceeds": left * each, "cost": None, "paid": None,
                          "postponed": 0.0, "long": False})
        elif pieces:
            pieces[-1][0]["proceeds"] += left * each
        for sale, held in pieces:
            sales.append(sale)
            if coin or sale["cost"] - sale["proceeds"] < 0.005:
                continue
            loss = {"sale": sale, "qty": sale["qty"], "held": held, "day": day,
                    "each": (sale["cost"] - sale["proceeds"]) / sale["qty"]}
            for lot in list(mine):          # other shares bought shortly before
                shares = min(loss["qty"], lot["qty"])
                if lot["used"] or lot["buy"] in touched or shares <= 1e-9 \
                        or (day - lot["bought"]).days > WASH_DAYS:
                    continue
                part = shares / lot["qty"]
                new = {**postpone(loss, shares, lot["cost"] * part, lot["bought"]), "buy": lot["buy"]}
                mine.insert(mine.index(lot), new)
                lot.update(qty=lot["qty"] - shares, cost=lot["cost"] * (1 - part), paid=lot["paid"] * (1 - part))
                if lot["qty"] <= 1e-9:
                    mine.remove(lot)
                loss["qty"] -= shares
            waiting.setdefault(symbol, []).append(loss)
    return sales


def tax_estimate(short, long, rates):
    """Net short-term against long-term first, the way the tax form does."""
    if short < 0 < long:
        short, long = min(0, short + long), max(0, short + long)
    elif long < 0 < short:
        short, long = max(0, short + long), min(0, short + long)
    state = rates["state"]
    return (max(0, short) * (rates["short"] + state) + max(0, long) * (rates["long"] + state)) / 100


def taxes(test, year):
    fills, note = saved_fills(test), None
    if test.api and not test.ended:
        try:
            fills = update_fills(test)
        except (bot.ApiError, OSError):
            note = "Alpaca couldn't be reached, so the newest trades may be missing."
    orders = orders_from_fills(fills) if fills else orders_from_log(read_trades(test.files.trades))
    begun = datetime.fromtimestamp(started_at(test) - 60) if read_json(test.files.start) else datetime.min
    sales = [s for s in tax_sales(orders) if s["when"] >= begun]
    years = sorted({s["sold"].year for s in sales} | {datetime.now().year}, reverse=True)
    year = int(year) if year and str(year).isdigit() else years[0]
    sales = [s for s in sales if s["sold"].year == year]
    known = [s for s in sales if s["cost"] is not None]
    gain = {kind: sum(s["proceeds"] - s["cost"] + s["postponed"] for s in known if s["long"] == kind)
            for kind in (False, True)}
    rates = tax_rates()
    holding = None
    if test.api and not test.ended and year == datetime.now().year:
        try:
            holding = sum(float(p["unrealized_pl"]) for p in test.api.positions().values())
        except (bot.ApiError, OSError):
            pass
    symbols = sorted({s["symbol"] for s in sales})
    return {"years": years, "year": year, "note": note, "rates": rates,
            "short": gain[False], "long": gain[True], "postponed": sum(s["postponed"] for s in known),
            "profit": sum(s["proceeds"] - s["paid"] for s in known), "holding": holding,
            "tax": tax_estimate(gain[False], gain[True], rates), "unknown": len(sales) - len(known),
            "coins": any(bot.is_coin(s) for s in symbols),
            "sales": [{"symbol": s["symbol"], "order": s["order"], "qty": s["qty"],
                       "bought": s["bought"] and s["bought"].isoformat(), "sold": s["sold"].isoformat(),
                       "proceeds": s["proceeds"], "cost": s["cost"], "postponed": s["postponed"],
                       "gain": None if s["cost"] is None else s["proceeds"] - s["cost"] + s["postponed"],
                       "long": s["long"]} for s in sales[::-1]],
            "names": names_for(symbols, test.api)}


# ---------- alert when the app goes quiet ----------

SETTINGS = bot.HERE / "settings.json"
settings_lock = threading.Lock()
PING_EVERY = 300
last_ping = {"at": None, "error": None}


def set_alert(link):
    link = str(link).strip()
    if link and not re.fullmatch(r"https://hc-ping\.com/[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)?", link):
        raise ValueError("that isn't a Healthchecks.io ping link. It looks like "
                         "https://hc-ping.com/ followed by letters and numbers")
    if link:
        try:
            send_ping(link)
        except OSError as e:
            raise ValueError(f"Healthchecks.io didn't accept that link ({e})") from None
    save_setting("alert", link)


def save_setting(key, value):
    with settings_lock:
        bot.write_file(SETTINGS, json.dumps({**read_json(SETTINGS), key: value}))
        try:
            SETTINGS.chmod(0o600)
        except OSError:
            pass


LOOKS = ("light", "dark", "device")     # device follows the computer's own setting


def look():
    saved = read_json(SETTINGS).get("look")
    return saved if saved in LOOKS else "device"


def set_look(choice):
    if choice not in LOOKS:
        raise ValueError("choose Light, Dark, or Device")
    save_setting("look", choice)


def send_ping(link):
    """Tell the service the app is alive. Sends no account details."""
    with urllib.request.urlopen(link, timeout=15) as response:
        response.read(100)
    last_ping.update(at=time.time(), error=None)


def all_well():
    """True if every test that should be running is getting through."""
    return all(t.running() and t.health()["ok"] for t in active() if t.info.get("on")) and not any(
        t.info.get("stopped") == "loss" for t in active())


def keep_pinging():
    while True:
        link = read_json(SETTINGS).get("alert")
        if link:
            try:
                send_ping(link if all_well() else link + "/fail")
            except (OSError, ValueError) as e:
                last_ping["error"] = str(e)
        time.sleep(PING_EVERY)


# ---------- emails from the bot ----------
#
# Sent through the person's own Gmail account, with an app password kept only on this computer.
# The password is never shown on the page again, logged, or put in an email.

MAIL = bot.HERE / "email.json"
MAIL_PROGRESS = bot.HERE / "email_progress.json"     # what has been sent, so nothing is sent twice
MAIL_KINDS = ("daily", "warnings", "trades")
MOST_PEOPLE, TRADES_EVERY = 10, 900
ADDRESS = re.compile(r"[A-Za-z0-9._%+'-]{1,64}@[A-Za-z0-9-]{1,63}(\.[A-Za-z0-9-]{1,63})+")
WARNINGS = ("TOTAL LOSS LIMIT", "DAILY LOSS LIMIT", "Daily loss limit reached", "Everything is sold",
            "Alpaca rejected the keys", "Unexpected problem", "Paused until this is fixed")
mail_lock = threading.RLock()
mail_state = {"sent": None, "error": None, "blocked": False, "retry": 0.0, "trades": 0.0, "seen": {}}


def mail_settings():
    saved = read_json(MAIL)
    # "tests" is None for every test, now and later, or a list of the chosen ones. Older files list addresses only.
    people = [p if isinstance(p, dict) else {"email": p, "tests": None} for p in saved.get("to", [])]
    return {"from": saved.get("from", ""), "password": saved.get("password", ""), "to": people,
            **{kind: saved.get(kind, kind != "trades") for kind in MAIL_KINDS}}


def mail_ready(s):
    return bool(s["from"] and s["password"] and s["to"])


def mail_shown():
    """What the page may see. Never the password."""
    s = mail_settings()
    return {**{k: v for k, v in s.items() if k != "password"}, "has_password": bool(s["password"]),
            "ready": mail_ready(s), "sent": mail_state["sent"], "error": mail_state["error"]}


def set_mail(d):
    old = mail_settings()
    sender = str(d.get("from") or "").strip()
    password = re.sub(r"\s", "", str(d.get("password") or ""))
    known, people = {t.id for t in active()}, []
    for person in d.get("to") or []:
        email, chosen = str(person["email"]).strip(), person.get("tests")
        if chosen is not None:
            chosen = [t for t in chosen if t in known]
        if email and email.lower() not in {p["email"].lower() for p in people}:
            people.append({"email": email, "tests": chosen})
    if not sender:
        password = ""                       # clearing the address turns emails off
    elif not ADDRESS.fullmatch(sender):
        raise ValueError(f"{sender[:60]} doesn't look like an email address")
    elif password and not re.fullmatch(r"[A-Za-z0-9]{16}", password):
        raise ValueError("that isn't an app password. Google's app passwords have 16 letters. "
                         "Don't use your normal Gmail password")
    elif not password:
        if sender != old["from"] or not old["password"]:
            raise ValueError("enter the app password for that Gmail address")
        password = old["password"]
    for person in people:
        if not ADDRESS.fullmatch(person["email"]):
            raise ValueError(f"{person['email'][:60]} doesn't look like an email address")
        if person["tests"] == []:
            raise ValueError(f"choose at least one test for {person['email']}, or remove them")
    if len(people) > MOST_PEOPLE:
        raise ValueError(f"the list can have up to {MOST_PEOPLE} people")
    new = {"from": sender, "password": password, "to": people, **{k: d.get(k) is True for k in MAIL_KINDS}}
    with mail_lock:
        if not mail_ready(old):
            MAIL_PROGRESS.unlink(missing_ok=True)       # start from now, not with old news
        temp = MAIL.with_name(MAIL.name + ".tmp")
        with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(new, f)
        os.replace(temp, MAIL)
        mail_state.update(error=None, blocked=False, retry=0.0)
        if mail_ready(new):
            mail_news(new)                              # remember where each test is now


def wants(person, test_id):
    return person["tests"] is None or test_id in person["tests"]


def send_mail(s, letters):
    """letters: [(address, subject, lines)]. One separate email each, so nobody sees the other addresses."""
    if not letters:
        return
    refused = []
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30, local_hostname="localhost",
                              context=ssl.create_default_context()) as server:
            server.login(s["from"], s["password"])
            for address, subject, lines in letters:
                message = EmailMessage()
                message["Subject"], message["To"] = subject, address
                message["From"] = formataddr((NAME, s["from"]))
                message["Date"], message["Message-ID"] = formatdate(localtime=True), make_msgid(domain="gmail.com")
                message.set_content("\n".join(lines) + f"\n\n--\n{NAME}. This is paper trading, so all of the "
                                    "money is fake.\nTo stop these emails, ask the person who runs the app to take "
                                    "you off the list.\n")
                try:
                    server.send_message(message)
                except (smtplib.SMTPRecipientsRefused, smtplib.SMTPDataError):
                    refused.append(address)
    except smtplib.SMTPAuthenticationError:
        mail_state.update(blocked=True, error="Google didn't accept that Gmail address and app password. "
                                              "Make a new app password and save it here.")
        raise ValueError(mail_state["error"].rstrip(".")) from None
    except (OSError, smtplib.SMTPException):
        mail_state.update(retry=time.time() + 300, error="Couldn't reach Gmail. It will try again.")
        raise ValueError("couldn't reach Gmail. Check the internet connection and try again") from None
    mail_state.update(sent=time.time(), retry=0.0,
                      error=f"Gmail couldn't send to {', '.join(refused)}." if refused else None)
    if len(refused) == len(letters):
        raise ValueError(mail_state["error"].rstrip("."))


def letters_for(s, subject, news, most=60, end=()):
    """Give each person only the news from their own tests. news: {test id: lines}"""
    letters = []
    for person in s["to"]:
        lines = [x for test_id, found in news.items() if wants(person, test_id) for x in found]
        if lines:
            more = [f"and {len(lines) - most} more"] if len(lines) > most else []
            letters.append((person["email"], subject(len(lines)), [*lines[:most], *more, *end]))
    return letters


def send_test_mail():
    s = mail_settings()
    if not mail_ready(s):
        raise ValueError("save a Gmail address, its app password, and at least one person first")
    kinds = ", ".join(name for kind, name in (("daily", "a summary after the market closes"), ("warnings", "warnings"),
                                              ("trades", "every buy and sell")) if s[kind]) or "nothing yet"
    letters = []
    for person in s["to"]:
        chosen = [t.info.get("name") or "Unnamed test" for t in active() if wants(person, t.id)]
        about = "all tests" if person["tests"] is None else ", ".join(chosen) or "no tests"
        letters.append((person["email"], f"Test email from {NAME}",
                        ["Emails from the bot are working.", "", f"You will get: {kinds}.", f"For: {about}."]))
    with mail_lock:
        send_mail(s, letters)


def cash_change(amount):
    return f"{'-' if amount < 0 else '+'}${abs(amount):,.2f}"


def daily_mail(day):
    """The day's recap for each test, as plain text: {test id: lines}"""
    news = {}
    for test in active():
        if day not in test.files.load_recaps():
            continue
        d = recap(test, day)
        name = {k: f"{k} ({v})" for k, v in d["names"].items()}
        lines = [test.info.get("name") or "Unnamed test",
                  f"  {cash_change(d['change'])} ({d['percent']:+.1f}%), now at ${d['equity']:,.2f}"]
        if d["spy"] is not None and not d["hold"]:
            lines.append(f"  SPY: {d['spy']:+.1f}%")
        for word, trades in (("Bought", d["bought"]), ("Sold", d["sold"])):
            lines += [f"  {word} {name.get(bot.plain(t['symbol']), t['symbol'])}, ${t['dollars']:,.2f}: {t['reason']}"
                      for t in trades]
        if not d["bought"] and not d["sold"]:
            lines.append("  No buys or sells.")
        news[test.id] = lines + [f"  Note: {note}" for note in d["notes"]] + [""]
    return news


def mail_news(s):
    """Collect what is new since the last email. Things that are turned off count as seen."""
    progress = read_json(MAIL_PROGRESS)
    first, seen = "tests" not in progress, progress.get("tests", {})
    warnings, trades, newest, waiting = {}, {}, "", False
    for test in active():
        lines, rows = tail(test.files.activity, 10 ** 9), read_trades(test.files.trades)[::-1]
        name = test.info.get("name") or "Unnamed test"
        at = seen.get(test.id) or {"log": len(lines), "trades": len(rows)}
        fresh = {"warnings": [x for x in lines[at["log"]:] if x[19:].strip().startswith(WARNINGS)],
                 "trades": [t for t in rows[at["trades"]:] if t["status"] == "filled" and t["price"]]}
        warnings[test.id] = [f"{name}, {x[:16]}: {x[19:].strip()}" for x in fresh["warnings"]]
        trades[test.id] = [f"{name}, {t['time'][:16]}: {'Bought' if t['side'] == 'buy' else 'Sold'} "
                   f"${float(t['shares']) * float(t['price']):,.2f} of {t['symbol']} at ${float(t['price']):,.6g} "
                   f"({t['reason']})" for t in fresh["trades"]]
        # Nothing new, or not wanted, so move along. Otherwise wait until the email has gone out.
        seen[test.id] = {"log": at["log"] if s["warnings"] and fresh["warnings"] else len(lines),
                         "trades": at["trades"] if s["trades"] and fresh["trades"] else len(rows)}
        test.mail_marks = (len(lines), len(rows))
        newest = max([newest, *test.files.load_recaps()])
    for test in active():                   # give the other tests a little time to finish their recaps
        waiting = waiting or (test.running() and newest not in test.files.load_recaps())
    progress["tests"] = {t.id: seen[t.id] for t in active()}
    if first or not s["daily"]:
        progress["daily"] = newest
    day = newest if newest > progress.get("daily", "") else None
    if day and waiting and time.time() - mail_state["seen"].setdefault(day, time.time()) < 1200:
        day = None
    bot.write_file(MAIL_PROGRESS, json.dumps(progress))
    return (any(warnings.values()) and s["warnings"] and warnings, any(trades.values()) and s["trades"] and trades, day)


def mail_sent(kind, value=None):
    progress = read_json(MAIL_PROGRESS)
    if kind == "daily":
        progress["daily"] = value
    else:
        for test in active():
            if test.id in progress["tests"] and hasattr(test, "mail_marks"):
                progress["tests"][test.id]["log" if kind == "warnings" else "trades"] = test.mail_marks[kind == "trades"]
    bot.write_file(MAIL_PROGRESS, json.dumps(progress))


def mail_round():
    """Send whatever is due. Called every minute."""
    with mail_lock:
        s = mail_settings()
        if not mail_ready(s) or mail_state["blocked"] or time.time() < mail_state["retry"]:
            return
        warnings, trades, day = mail_news(s)
        if warnings:
            send_mail(s, letters_for(s, lambda n: "Warning from the bot", warnings, 40,
                                     ("", "Open the app to see more.")))
            mail_sent("warnings")
        if trades and time.time() - mail_state["trades"] >= TRADES_EVERY:
            letters = letters_for(s, lambda n: f"The bot made {n} trade{'' if n == 1 else 's'}", trades)
            send_mail(s, letters)
            mail_state["trades"] = time.time() if letters else 0.0
            mail_sent("trades")
        if day:
            title = f"Daily summary for {datetime.strptime(day, '%Y-%m-%d'):%A, %B %d}"
            send_mail(s, letters_for(s, lambda n: title, daily_mail(day), 1000))
            mail_sent("daily", day)


def keep_mailing():
    while True:
        try:
            mail_round()
        except ValueError:
            pass                            # the reason is on the page
        except Exception as e:              # a problem here must never stop later emails
            mail_state.update(retry=time.time() + 300, error=f"Couldn't make an email ({type(e).__name__}). It will try again.")
        time.sleep(60)


# ---------- seeing it on a phone ----------
#
# Tailscale makes a private, encrypted connection between the person's own devices. It passes
# requests from their phone to PHONE_PORT, which can only look: PhoneHandler refuses every change,
# and only answers the Tailscale account that turned this on. Nothing is opened to the internet.

PHONE_TOKEN = secrets.token_urlsafe(24)
phone_server = None
phone_lock = threading.Lock()


def tailscale_program():
    places = [shutil.which("tailscale")]
    if sys.platform == "darwin":
        places = ["/Applications/Tailscale.app/Contents/MacOS/Tailscale", *places,
                  "/usr/local/bin/tailscale", "/opt/homebrew/bin/tailscale"]
    elif sys.platform == "win32":
        places.append(str(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe"))
    return next((p for p in places if p and Path(p).exists()), None)


def tailscale(*args, seconds=20):
    """Run one Tailscale command. Returns (worked, what it printed)."""
    program = tailscale_program()
    if program is None:
        raise ValueError("Tailscale isn't on this computer yet. Do step 1 first")
    try:
        done = subprocess.run([program, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=seconds, env={**os.environ, "TAILSCALE_BE_CLI": "1"})
        return done.returncode == 0, done.stdout.decode(errors="replace")
    except subprocess.TimeoutExpired as e:      # it waits when it wants something approved on a web page
        return False, (e.stdout or b"").decode(errors="replace")
    except OSError:
        raise ValueError("Tailscale couldn't be started. Open it on this computer and try again") from None


def tailscale_json(*args):
    _, text = tailscale(*args)
    try:
        return json.loads(text[text.index("{"):text.rindex("}") + 1])
    except ValueError:
        return {}


def phone_settings():
    saved = read_json(SETTINGS).get("phone")
    return saved if isinstance(saved, dict) and saved.get("host") and saved.get("login") else None


def start_phone_server():
    global phone_server
    with phone_lock:
        if phone_server is None:
            phone_server = Server(("127.0.0.1", PHONE_PORT), PhoneHandler)
            threading.Thread(target=phone_server.serve_forever, daemon=True).start()


def stop_phone_server():
    global phone_server
    with phone_lock:
        if phone_server:
            phone_server.shutdown()
            phone_server.server_close()
            phone_server = None


def shared_now(host):
    """What Tailscale passes along at this address, or None."""
    site = (tailscale_json("serve", "status", "--json").get("Web") or {}).get(f"{host}:443") or {}
    return [h.get("Proxy") for h in (site.get("Handlers") or {}).values()] or None


def set_phone(on):
    ours = f"http://127.0.0.1:{PHONE_PORT}"
    if not on:
        saved = phone_settings()
        save_setting("phone", None)
        stop_phone_server()
        try:
            if saved and shared_now(saved["host"]) == [ours]:
                tailscale("serve", "--https=443", "off")
        except ValueError:
            pass                            # Tailscale is gone or closed. The door itself is already shut
        return {"ok": True}
    status = tailscale_json("status", "--json")
    me = status.get("Self") or {}
    host = str(me.get("DNSName") or "").rstrip(".").lower()
    login = ((status.get("User") or {}).get(str(me.get("UserID"))) or {}).get("LoginName")
    if status.get("BackendState") != "Running" or not login:
        raise ValueError("Tailscale is on this computer, but it isn't connected. Open it, sign in, and try again")
    if not host.endswith(".ts.net"):
        raise ValueError("Tailscale hasn't given this computer a name. Turn on MagicDNS in Tailscale's DNS settings")
    now = shared_now(host)
    if now not in (None, [ours]):
        raise ValueError("Tailscale is already sharing something else from this computer, so this was left alone")
    try:
        start_phone_server()
    except OSError:
        raise ValueError(f"another program is using port {PHONE_PORT}") from None
    _, text = tailscale("serve", "--bg", "--yes", "--https=443", ours, seconds=25)
    if shared_now(host) != [ours]:
        stop_phone_server()
        link = re.search(r"https://login\.tailscale\.com/[A-Za-z0-9/?=&._%-]+", text)
        if link:                            # the first time, Tailscale asks for a yes on its own page
            return {"approve": link[0]}
        raise ValueError("Tailscale didn't accept it. Make sure it is up to date and connected, then try again")
    save_setting("phone", {"host": host, "login": login})
    return {"ok": True}


def phone_shown():
    saved = phone_settings()
    return {"address": f"https://{saved['host']}" if saved else None, "working": phone_server is not None,
            "installed": tailscale_program() is not None}


def phone_icon():
    """A small picture for the phone's home screen: three rising bars."""
    size, blue, white = 180, b"\x2b\x4a\xcb", b"\xff\xff\xff"
    rows = b"".join(b"\0" + b"".join(white if any(x <= col < x + 26 and top <= row < 140 for x, top in (
        (39, 100), (77, 72), (115, 42))) else blue for col in range(size)) for row in range(size))

    def part(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + part(b"IDAT", zlib.compress(rows, 9)) + part(b"IEND", b""))


# ---------- what the page shows ----------

def tail(path, count):
    if not path.exists():
        return []
    return path.read_text(encoding="utf-8").splitlines()[-count:]


hours = {"clock": None, "at": 0.0, "tried": 0.0}
hours_lock = threading.Lock()


def moment_of(stamp):
    """Alpaca's time as seconds, or None if it didn't send one."""
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp() if stamp else None


def look_at_hours(api):
    try:
        clock = api.clock()
        found = {"open": bool(clock["is_open"]), "opens": moment_of(clock.get("next_open")),
                 "closes": moment_of(clock.get("next_close"))}
        with hours_lock:
            hours.update(clock=found, at=time.time())
    except Exception:
        pass    # without internet the label goes away until the next try


def market_hours():
    """Whether the stock market is open, for the top of the page. Asks Alpaca in the background, so it never waits."""
    api, now = next((t.api for t in active() if t.api), None), time.time()
    with hours_lock:
        known, at = hours["clock"], hours["at"]
        turn = known and known["closes" if known["open"] else "opens"]
        over = bool(turn and at < turn <= now)      # it opened or closed since the last look
        if api and (over or now - at > 60) and now - hours["tried"] > 10:
            hours["tried"] = now
            threading.Thread(target=look_at_hours, args=(api,), daemon=True).start()
    if not api or not known or now - at > 300 or (over and now - turn > 60):
        return None
    if over:
        return {"open": not known["open"], "next": None}
    return {"open": known["open"], "next": turn and clock_time(datetime.fromtimestamp(turn))}


def overview():
    """Every test at a glance. Reads files only, so it works without the internet."""
    with tests_lock:
        found = list(tests.values())
    newer = newer_version()
    return {"tests": [t.summary() for t in found], "awake": bot.is_awake_helper_on(),
            "auto": auto_on(), "mac": sys.platform == "darwin", "newer": (newer or [None])[0],
            "online": None if SHARED_BY else {
                "checked": online["checked"], "error": online["error"],
                "about": online["about"] if newer and newer is online["newer"] else ""},
            "loses": bool(newer) and not keeps_features(newer), "market": market_hours(),
            "mail": mail_shown(), "phone": phone_shown(),
            "alert": {"link": read_json(SETTINGS).get("alert") or "", **last_ping}}


def details(test):
    """Trades and rules of a test, for comparing."""
    trades = read_trades(test.files.trades)[:200]
    api = next((t.api for t in active() if t.api), None)
    return {"trades": trades, "names": names_for([t["symbol"] for t in trades], api),
            "rules": test.files.load_config() if test.files.config.exists() else None}


RANGES = {"day": ("5Min", 5), "week": ("1Hour", 7), "month": ("1Day", 31), "year": ("1Day", 366)}


def chart(test, symbol, span):
    """Prices for a graph, and what the bot did with this symbol."""
    if test.api is None:
        raise ValueError("enter this test's keys first")
    step, days = RANGES[span]
    coin = bot.is_coin(symbol)
    if span == "day" and coin:
        days = 1
    since = datetime.now(timezone.utc) - timedelta(days=days)
    points = test.api.prices(symbol, step, since.strftime("%Y-%m-%dT%H:%M:%SZ"))
    if span == "day" and not coin and points:
        last_day = points[-1][0][:10]       # the latest trading day, also on weekends
        points = [p for p in points if p[0][:10] == last_day]
    position = test.api.positions().get(bot.plain(symbol))
    cfg = test.files.load_config()
    bought = float(position["avg_entry_price"]) if position else None
    trades = [{"side": t["side"], "price": float(t["price"]),
               "time": datetime.strptime(t["time"], "%Y-%m-%d %H:%M:%S").timestamp() * 1000}
              for t in read_trades(test.files.trades)
              if t["symbol"] == symbol and t["status"] == "filled" and t["price"]]
    never = cfg["sell_if_down_percent"] >= 100 and cfg["sell_if_up_percent"] >= 1000
    sells = bought if not never else None
    top = read_json(test.files.picks).get("highs", {}).get(symbol) if cfg["trail_percent"] and position else None
    floor = top and max(top * (1 - cfg["trail_percent"] / 100), bought * (1 - cfg["sell_if_down_percent"] / 100))
    return {"points": points, "daily": step == "1Day", "trades": trades, "bought": bought,
            "low": floor or (sells and sells * (1 - cfg["sell_if_down_percent"] / 100)),
            "high_label": "Starts following" if cfg["trail_percent"] else "Sells at",
            "high": None if floor else sells and sells * (1 + cfg["sell_if_up_percent"] / 100),
            "names": names_for([symbol], test.api)}


def clock_time(moment):
    """3:15 PM, with the day if it isn't today."""
    text = moment.strftime("%I:%M %p").lstrip("0")
    return text if moment.date() == datetime.now().date() else f"{moment:%A} at {text}"


def how_many(number, most, thing):
    return f"{number} of up to {most} {thing}{'' if most == 1 else 's'}"


def doing(test, cfg, clock, account, positions, trades):
    """What the bot is up to, in a few plain sentences."""
    opens = clock_time(datetime.fromisoformat(clock["next_open"].replace("Z", "+00:00")).astimezone().replace(tzinfo=None))
    is_open, picks = clock["is_open"], test.files.load_picks()
    if not test.running():
        if not positions:
            return ["Stopped. It holds nothing."]
        return ["Stopped. Nobody is watching what it holds" + (
            ", except the hard stops already set at Alpaca." if picks["stops"] else ".")]
    selling = test.selling()
    if selling:
        stocks = any(p.get("asset_class") != "crypto" for p in positions.values())
        return ["Selling everything" + (" because it hit its total loss limit." if selling == "loss" else ".")
                + (f" Stocks will be sold when the market opens, {opens}." if stocks and not is_open else "")
                + " Then it stops."]
    if test.info.get("hold"):
        return ["Holding SPY for good, so there is nothing to do." if positions else
                "Buying SPY now." if is_open else f"It will buy SPY when the market opens, {opens}."]
    found, dip, mine = [], cfg["strategy"] == "dip", list(cfg["symbols"])
    invested, buy = sum(float(p["cost_basis"]) for p in positions.values()), cfg["weekly_buy_dollars"]
    full = False
    if cfg["auto_pick"]:
        coins = 0 if dip else min(cfg["auto_max_coins"], bot.COIN_CAPS.get(cfg["risk_level"], cfg["auto_max_coins"]))
        held = {kind: sum(bot.is_coin(s) == kind for s in picks["picks"]) for kind in (False, True)}
        slots = [how_many(held[False], cfg["auto_max_stocks"], "stock")] if cfg["auto_max_stocks"] else []
        slots += [how_many(held[True], coins, "coin")] if coins else []
        found.append("The bot has picked " + (" and ".join(slots) or "nothing, because its limits are set to 0") + ".")
        full = held[False] >= cfg["auto_max_stocks"] and held[True] >= coins
        due = test.files.scan_at
        scan = f"Next scan at {clock_time(datetime.fromtimestamp(due))}." if due and due > time.time() else "Scanning now."
        found.append(scan if is_open else f"The stock market opens {opens}." + (f" Until then it only looks at coins. {scan}"
                                                                              if coins else ""))
    blocked = None
    if test.files.no_buying.exists():
        blocked = "you paused buying. It still watches and sells"
    elif picks["paused"] == today():
        return ["It hit its daily loss limit, sold everything, and is waiting until tomorrow."]
    elif float(account["equity"]) - float(account["last_equity"]) <= -cfg["daily_loss_limit_dollars"]:
        blocked = "it hit its daily loss limit. It can buy again tomorrow"
    elif picks["buys"] == [today(), cfg["max_buys_per_day"]]:
        blocked = "it made the most buys allowed in a day"
    elif invested + buy > cfg["max_total_dollars"]:
        blocked = (f"${invested:,.0f} is invested, and another ${buy:,.0f} would go over your "
                   f"${cfg['max_total_dollars']:,.0f} limit")
    elif buy > float(account.get("cash", "inf")):
        blocked = "there isn't enough cash left"
    elif full and not cfg["also_mine"]:
        blocked = "it already holds as many as you allow"
    if (mine and (not cfg["auto_pick"] or cfg["also_mine"])) and not blocked:
        monday = datetime.now().date() - timedelta(days=datetime.now().weekday())
        done = {t["symbol"] for t in trades if t["reason"] == "weekly buy" and t["time"][:10] >= monday.isoformat()}
        left = [s for s in mine if s not in done and float((positions.get(bot.plain(s)) or {}).get("cost_basis") or 0)
                + buy <= cfg["max_dollars_per_symbol"]]
        found.append("Your list is bought for this week. The next round starts Monday." if not left else
                     f"Still to buy from your list this week: {', '.join(left[:6])}" + (" and more." if len(left) > 6 else "."))
    elif not cfg["auto_pick"] and not mine:
        found.append("Your list is empty, so there is nothing to buy.")
    if blocked:
        found.append(f"Not buying now, because {blocked}.")
    return found


def status(test):
    if test.api is None:
        return {"connected": False, "connecting": test.connecting}
    account, clock, positions = test.api.account(), test.api.clock(), test.api.positions()
    equity = float(account["equity"])
    test.equity, test.equity_at = equity, time.time()
    trades, cfg = read_trades(test.files.trades)[:50], test.files.load_config()
    start = read_json(test.files.start)
    kept = read_json(test.files.picks)
    highs = {bot.plain(s): v for s, v in kept.get("highs", {}).items()}
    picks = {bot.plain(s) for s in kept.get("picks", {})}
    stops = {bot.plain(s): v["price"] for s, v in kept.get("stops", {}).items()}
    try:
        spy = compare(test)["percent"] if start else None
    except (bot.ApiError, OSError, KeyError):
        spy = None                          # never let this hide the account itself
    try:
        groups = insights(test)["groups"]
        together = groups[0] if len(positions) > 2 and len(groups[0]["symbols"]) > 1 else None
    except (bot.ApiError, OSError, KeyError, ValueError, IndexError):
        together = None
    return {
        "connected": True,
        "together": together, "holding": len(positions),
        "spy": spy,
        "names": names_for([p["symbol"] for p in positions.values()] + cfg["symbols"]
                           + [t["symbol"] for t in trades], test.api),
        "market_open": clock["is_open"],
        "next_open": clock["next_open"],
        "equity": equity,
        "today": equity - float(account["last_equity"]),
        "since": start and {"date": start["date"], "start": float(start["equity"]),
                            "change": equity - float(start["equity"])},
        "positions": [{
            "pick": bot.plain(p["symbol"]) in picks,
            "symbol": p["symbol"], "coin": p.get("asset_class") == "crypto",
            "qty": float(p["qty"]),
            "bought": float(p["avg_entry_price"]), "now": float(p.get("current_price") or 0),
            "value": float(p["market_value"]), "gain": float(p["unrealized_pl"]),
            "percent": float(p["unrealized_plpc"]) * 100,
            "high": highs.get(bot.plain(p["symbol"])) if cfg["trail_percent"] else None,
            "stop": stops.get(bot.plain(p["symbol"])),
        } for p in positions.values()],
        "trades": trades,
        "doing": doing(test, cfg, clock, account, positions, read_trades(test.files.trades)),
        "log": tail(test.files.activity, 12)[::-1],
        "revert": to_original(test, cfg),
        "rules": cfg,
    }


PAGE = r"""<!DOCTYPE html>
<html lang="en" data-look="__LOOK__"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">__HEAD__
<title>__NAME__</title>
<style>
:root{color-scheme:light dark;--bg:#eef0f3;--wash:#e0e4ea;--ink:#29344a;--soft:#525e74;--line:#cdd3dc;--edge:#768399;--act:#3049b5;--on:#f7f8fa;--up:#0b6847;--down:#a12c1d;--warn:#7d4b04}
@media(prefers-color-scheme:dark){:root[data-look=device]{--bg:#141c2c;--wash:#1f2a3f;--ink:#edf1f8;--soft:#a5b1c6;--line:#303d55;--edge:#7484a0;--act:#9db2ff;--on:#141c2c;--up:#5fd0a0;--down:#ff9585;--warn:#f0b45c}}
:root[data-look=dark]{color-scheme:dark;--bg:#141c2c;--wash:#1f2a3f;--ink:#edf1f8;--soft:#a5b1c6;--line:#303d55;--edge:#7484a0;--act:#9db2ff;--on:#141c2c;--up:#5fd0a0;--down:#ff9585;--warn:#f0b45c}:root[data-look=light]{color-scheme:light}
*{box-sizing:border-box}[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 "Avenir Next","Segoe UI",system-ui,sans-serif;font-variant-numeric:tabular-nums}
html{scrollbar-gutter:stable}.wrap{max-width:1100px;margin:auto;padding:0 20px}
.top{background:var(--wash)}
header{position:relative;display:flex;align-items:center;gap:8px 22px;flex-wrap:wrap;padding:14px 0 6px}
h1{font-size:16px;font-weight:600;line-height:1.25;margin:0;flex:none}h1 span{display:block;font-size:13px;font-weight:400;color:var(--soft);margin-top:1px}.tr{display:flex;align-items:center;gap:14px;margin-left:auto;flex:none}.strow{display:flex;align-items:center;gap:16px;width:100%;min-height:42px}
h2{font-size:18px;font-weight:600;margin:0 0 4px}h3{font-size:16px;font-weight:600;margin:0 0 8px}
#light{display:flex;flex-wrap:wrap;align-items:baseline;gap:0 12px;flex:1 1 auto;min-width:0}#toggle{margin-left:auto}#toggle.gone{visibility:hidden}#lt{font-weight:600;display:flex;align-items:center;gap:8px}
#mo{display:flex;align-items:center;gap:0 8px;flex:none;font-size:14px}#mo[hidden]{display:none}#mo b{white-space:nowrap;font-weight:600;border:1px solid currentColor;border-radius:99px;padding:2px 10px;color:var(--soft)}#mo.open b{color:var(--up)}@media(max-width:760px){.strow{flex-wrap:wrap}#mo{order:3;flex:1 0 100%;flex-wrap:wrap;row-gap:4px}}
#lt::before{content:"";width:9px;height:9px;border-radius:50%;background:currentColor;flex:none}
#light.on #lt{color:var(--up)}#light.warn #lt{color:var(--warn)}#light.off #lt{color:var(--down)}
.soft{color:var(--soft);font-size:14px}.up{color:var(--up)}.down{color:var(--down)}
nav{display:flex;gap:24px;overflow-x:auto}
nav button{background:none;border:0;border-bottom:3px solid transparent;border-radius:0;color:var(--soft);padding:8px 0;font-weight:500;white-space:nowrap}
nav button[aria-current]{color:var(--ink);border-color:var(--act)}
main.wrap{padding-top:28px;padding-bottom:56px}
.block{margin-bottom:36px}
button{font:inherit;font-weight:600;padding:9px 18px;border-radius:6px;border:1px solid var(--act);background:var(--act);color:var(--on);cursor:pointer}
button.quiet{background:transparent;color:var(--act)}button.stop{background:transparent;color:var(--down);border-color:var(--down)}
button.small{padding:4px 12px;font-size:14px;white-space:nowrap}button.link{background:none;border:0;padding:8px 0;color:var(--act)}button:disabled{opacity:.5;cursor:default}
:focus-visible{outline:3px solid var(--act);outline-offset:2px}nav :focus-visible{outline-offset:-3px}
label{display:block}label.tick{display:flex;gap:10px;align-items:baseline;margin:6px 0}
input:not([type=checkbox]):not([type=radio]),select{display:block;width:100%;height:44px;margin-top:4px;font:inherit;padding:0 12px;border:1px solid var(--edge);border-radius:6px;background:var(--bg);color:var(--ink)}
input[type=checkbox],input[type=radio]{accent-color:var(--act)}
form.narrow{max-width:440px;display:grid;gap:14px;margin-top:14px}form.narrow button{justify-self:start}
.value{font-size:52px;font-weight:600;line-height:1.1;letter-spacing:-.02em}
.hold{border-top:1px solid var(--line)}.hold summary{display:flex;justify-content:space-between;align-items:center;gap:16px;padding:11px 0;font-size:16px;font-weight:400;list-style:none}.hold summary::-webkit-details-marker{display:none}.hold .end{text-align:right;margin-left:auto}.hold summary::after{content:"";flex:none;width:7px;height:7px;border:solid var(--soft);border-width:0 2px 2px 0;transform:translateY(-2px) rotate(45deg);margin:0 3px}.hold[open] summary::after{transform:translateY(2px) rotate(225deg)}.hold .mid{padding:0 0 16px}.hold .mid .track{margin-top:10px}
.more{display:flex;align-items:center;gap:10px;width:100%;border-top:1px solid var(--line)!important;padding:11px 0!important;border-radius:0}.more::after{content:"";width:7px;height:7px;border:solid;border-width:0 2px 2px 0;transform:translateY(-2px) rotate(45deg)}.more.up2::after{transform:translateY(2px) rotate(225deg)}
.extra summary{font-size:15px;font-weight:500}.extra{margin-top:16px}#vx{margin-top:2px}.now{margin:12px 0 0;font-size:14px}button.calm{border-color:var(--line);color:var(--ink)}.gh{margin:18px 0 6px;font-size:14px;font-weight:600;color:var(--soft)}
.track{position:relative;height:6px;border-radius:3px;background:linear-gradient(90deg,var(--down),var(--line) var(--zero),var(--up));margin:5px 0 7px}
.track.follow{background:linear-gradient(90deg,var(--line),var(--up))}.track i{position:absolute;top:-5px;width:4px;height:16px;margin-left:-2px;border-radius:2px;background:var(--ink);box-shadow:0 0 0 2px var(--bg)}
.ends{display:flex;justify-content:space-between;gap:10px;font-size:13px;color:var(--soft)}
.scroll{overflow-x:auto}table{width:100%;border-collapse:collapse}
th,td{text-align:left;vertical-align:top;padding:10px 16px 10px 0;border-top:1px solid var(--line)}th{color:var(--soft);font-size:14px;font-weight:500;border:0;padding-bottom:6px;white-space:nowrap}
td:last-child,th:last-child{padding-right:0}td.n{white-space:nowrap}
.row2{display:grid;grid-template-columns:1fr 1fr;gap:12px}label.sw{margin-top:14px}label.sw .soft{display:block;max-width:760px}label.sw input{flex:none}.rh{display:flex;justify-content:space-between;align-items:end;gap:16px;flex-wrap:wrap;margin-bottom:8px}.rh label{font-size:14px;color:var(--soft)}.rh select{width:auto;min-width:210px}
.rp{padding:20px 0 24px;border-top:1px solid var(--line);max-width:760px}.rp h3{font-size:18px;margin:0 0 4px}.rp h4{font-size:15px;font-weight:600;margin:16px 0 2px}.rp p{margin:0 0 4px}.rp ul{margin:0;padding-left:20px}.rp li{margin:3px 0}
.rp .warn{color:var(--warn)}.xf{display:grid;grid-template-columns:repeat(3,minmax(0,210px)) auto;gap:12px 16px;align-items:end;justify-content:start;margin:16px 0 8px}.xf button{height:44px}.xl{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:0;max-width:560px;margin:10px 0}.xl>span{padding:7px 0;border-top:1px solid var(--line)}.xl>span:nth-child(even){text-align:right}.xl .tot{font-weight:600}.rp.wide{max-width:none}.rp.wide>p{max-width:760px}#xb{margin-top:22px}#xn{margin-top:20px;max-width:760px}#xn p{margin:0 0 8px}
@media(max-width:640px){.xf{grid-template-columns:1fr 1fr}}
.mtop{display:grid;gap:14px;margin-bottom:10px}.ms{max-width:440px}#mv{display:flex;flex-wrap:wrap;gap:6px}#mv button{background:transparent;color:var(--soft);border-color:transparent;padding:6px 14px;font-weight:500}#mv button[aria-pressed=true]{background:var(--wash);color:var(--ink)}
#mt td{vertical-align:middle}#mt td.num,#mt th.num{text-align:right}#mt .star{background:none;border:0;padding:4px 6px;font-size:20px;line-height:1;color:var(--edge)}#mt .star[aria-pressed=true]{color:var(--act)}#mt td.old{color:var(--soft)}#mt .nmw{max-width:260px;white-space:normal}
@media(prefers-reduced-motion:no-preference){#mt .pop{animation:pop .9s ease-out}@keyframes pop{from{background:var(--wash)}}}
.tog{margin:4px 0 12px;font-size:14px}.tog button{padding:0}.gr{padding:12px 0;border-top:1px solid var(--line)}.gr .hd{display:flex;justify-content:space-between;gap:12px}.gr .bar{height:8px;border-radius:4px;background:var(--wash);margin:6px 0;overflow:hidden}.gr .bar i{display:block;height:100%;background:var(--act)}.gr .sy{display:flex;flex-wrap:wrap;gap:2px 16px;font-size:14px}
.vs{display:grid;grid-template-columns:auto auto;justify-content:start;gap:2px 18px;margin-top:10px;font-size:14px}.vs span:nth-child(odd){color:var(--soft)}
.vg{position:relative;margin-top:14px}.vg svg{display:block;width:100%;height:auto}.vg text{font-size:12px;fill:var(--soft)}.vg .tip{position:absolute;pointer-events:none;background:var(--ink);color:var(--bg);border-radius:6px;padding:5px 10px;font-size:13px;white-space:pre}
.key{display:flex;gap:18px;font-size:13px;margin-top:4px}.key span::before{content:"";display:inline-block;width:18px;border-top:2px solid var(--act);vertical-align:middle;margin-right:6px}.key .k2::before{border-top:2px dashed var(--soft)}
td.diff{font-weight:600;color:var(--act)}
.sellrow{margin-top:6px}.grp+.grp{margin-top:22px}.rv .gh{display:flex;justify-content:space-between;align-items:baseline;gap:12px;margin:0;color:inherit}.rv .gh h4{margin:0;font-size:15px;font-weight:600}
.amt{font-size:14px;font-weight:500}.sub{font-size:13px;color:var(--soft);line-height:1.35}.vh{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
summary{cursor:pointer;font-size:18px;font-weight:600}#log{margin-top:8px}#log div{display:grid;grid-template-columns:118px minmax(0,1fr);gap:12px;font-size:14px;padding:6px 0;border-top:1px solid var(--line);overflow-wrap:anywhere}#log span{color:var(--soft)}
.grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px 18px;align-items:end}fieldset{border:0;padding:0;margin:0 0 26px;min-width:0}legend{padding:0;font-size:16px;font-weight:600;margin-bottom:8px}
.row{display:grid;grid-template-columns:1fr 1fr auto;gap:12px;align-items:end;margin-top:14px}.row button{height:44px}
.item{display:flex;justify-content:space-between;align-items:center;gap:12px;border-top:1px solid var(--line);padding:8px 0}
#bar{position:relative;display:flex;gap:14px;align-items:center;flex:1 1 0;min-width:0}@media(max-width:760px){header h1{flex:1 1 auto}#bar{order:3;flex:1 0 100%}.strow{order:4}}
#sw{display:flex;align-items:center;gap:10px;min-width:0;max-width:300px;background:var(--bg);color:var(--ink);border-color:var(--edge);padding:7px 14px}#sw .nm{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#sw::after{content:"";width:8px;height:8px;border:solid var(--soft);border-width:0 2px 2px 0;transform:translateY(-2px) rotate(45deg);flex:none;margin-left:4px}#sw[aria-expanded=true]::after{transform:translateY(2px) rotate(225deg)}
#add-test,#back,#toggle{white-space:nowrap}#toggle{padding:7px 16px;font-size:15px}.first{display:flex;justify-content:flex-end;align-items:flex-start;gap:20px;margin-bottom:24px}.first .do{flex:1 1 auto;margin:0 auto 0 0}#back{flex:none}@media(max-width:640px){.first{flex-direction:column-reverse;align-items:flex-end;gap:12px}.first .do{width:100%;max-width:none}}#back::before{content:"";display:inline-block;width:7px;height:7px;border:solid;border-width:0 0 2px 2px;transform:translateY(-1px) rotate(45deg);margin-right:8px}
#pills{position:absolute;z-index:5;top:100%;left:0;width:min(380px,calc(100vw - 40px));margin-top:6px;max-height:min(60vh,460px);overflow-y:auto;background:var(--bg);border:1px solid var(--line);border-radius:10px;box-shadow:0 10px 30px rgba(12,20,38,.22);padding:6px}
#pills button{display:grid;grid-template-columns:10px minmax(0,1fr) auto;align-items:center;gap:12px;width:100%;padding:9px 12px;border:0;background:none;color:var(--ink);font-weight:500;text-align:left}#pills button:hover{background:var(--wash)}#pills .nm{overflow-wrap:anywhere}
#pills button[aria-current]{background:var(--wash);font-weight:600}#pills #all-tests{border-bottom:1px solid var(--line);border-radius:6px 6px 0 0;margin-bottom:4px}
.dt{width:9px;height:9px;border-radius:50%;border:2px solid var(--soft);flex:none}.dt.on{background:var(--up);border-color:var(--up)}.dt.warn{background:var(--warn);border-color:var(--warn)}
#cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,340px),1fr));gap:32px 0}
.tc{padding:0 24px;border-left:1px solid var(--line);min-width:0}.tc .head{display:flex;justify-content:space-between;gap:10px;align-items:start}.tc .head .sym{font-size:18px;overflow-wrap:anywhere}
.tc .st{display:flex;align-items:center;gap:7px;font-size:14px}.tc .st::before{content:"";width:9px;height:9px;border-radius:50%;background:currentColor;flex:none}.tc .st.off{color:var(--down)}.tc .st.on{color:var(--up)}.tc .st.warn{color:var(--warn)}
.tc .big{font-size:34px;font-weight:600;letter-spacing:-.02em;line-height:1.2;margin-top:12px}.tc h3{margin:22px 0 6px}
.line{display:flex;justify-content:space-between;gap:12px;padding:7px 0;border-top:1px solid var(--line);font-size:14px}
.btns{display:flex;gap:10px;flex-wrap:wrap;align-items:center}button.sym{background:none;border:0;padding:0;color:var(--act);font-weight:600;text-align:left}button.sym:hover{text-decoration:underline}
dialog{width:min(780px,calc(100vw - 24px));border:1px solid var(--line);border-radius:12px;background:var(--bg);color:var(--ink);padding:22px}dialog::backdrop{background:rgba(12,20,38,.5)}
.dtop{display:flex;justify-content:space-between;gap:12px;align-items:start}#gr{display:flex;gap:6px;margin:14px 0 6px}#gr button{padding:5px 14px;font-size:14px;background:transparent;color:var(--soft);border-color:transparent}#gr button[aria-pressed=true]{background:var(--wash);color:var(--ink)}
#gc{position:relative;min-height:300px}#gc svg{display:block;width:100%;height:auto;touch-action:pan-y}#gc text{font-size:12px;fill:var(--soft)}#gc text.ink{fill:var(--ink);paint-order:stroke;stroke:var(--bg);stroke-width:4px}
#tip{position:absolute;pointer-events:none;background:var(--ink);color:var(--bg);border-radius:6px;padding:5px 10px;font-size:13px;white-space:nowrap}
#uw{position:relative}#ub::after{content:"";display:inline-block;width:6px;height:6px;border:solid;border-width:0 2px 2px 0;transform:translateY(-3px) rotate(45deg);margin-left:9px}#ub[aria-expanded=true]::after{transform:rotate(225deg)}#ub.new{background:var(--act);color:var(--on)}
#nv{position:absolute;z-index:6;top:calc(100% + 8px);right:0;width:min(330px,calc(100vw - 94px));background:var(--bg);border:1px solid var(--line);border-radius:10px;box-shadow:0 10px 30px rgba(12,20,38,.22);padding:16px;font-weight:400;font-size:16px}#nv p{margin:10px 0 0;font-size:14px}#nv .btns{margin-top:12px}#nw div+div{margin-top:6px}#nt{font-weight:600}

#msg{background:var(--wash);border-left:4px solid var(--down);padding:10px 14px;margin:0 0 24px}
#wp{height:4px;border-radius:2px;background:var(--line);margin:10px 0 0;max-width:440px}#wp i{display:block;height:100%;border-radius:2px;background:var(--act)}
.chk{background:var(--wash);border-left:4px solid var(--warn);padding:12px 16px;margin:0 0 18px;font-size:14px}.chk h4{margin:0 0 4px;font-size:15px;font-weight:600}.chk ul{margin:0;padding-left:18px}.chk li{margin:4px 0}#wr .chk{margin:0}
#hm{width:40px;height:40px;padding:0;flex:none;border-color:transparent;color:var(--ink);display:grid;place-items:center}#hm:hover{background:var(--bg)}
#hm i,#hm i::before,#hm i::after{display:block;width:20px;height:2px;border-radius:1px;background:currentColor}#hm i{position:relative}#hm i::before,#hm i::after{content:"";position:absolute;left:0;top:-6px}#hm i::after{top:6px}
#hm[aria-expanded=true] i{background:transparent}#hm[aria-expanded=true] i::before{top:0;transform:rotate(45deg)}#hm[aria-expanded=true] i::after{top:0;transform:rotate(-45deg)}
.sv{margin:0 0 22px}.seg{display:inline-flex;border:1px solid var(--edge);border-radius:6px;overflow:hidden}.seg button{border:0;border-radius:0;background:transparent;color:var(--soft);padding:6px 16px;font-size:14px}.seg button[aria-pressed=true]{background:var(--wash);color:var(--ink)}#sx{margin-top:8px;max-width:760px}#rf.simple [data-adv]{display:none!important}
.do{background:var(--wash);border-radius:8px;padding:14px 18px;margin-bottom:28px;max-width:760px}.do h2{font-size:15px;margin:0 0 2px}.do p{margin:2px 0}.do .btns{margin-top:10px}.do .btns:empty{display:none}.tc .do{padding:10px 14px;margin:14px 0 0;font-size:14px}
#st button.ch{display:block;width:100%;text-align:left;background:transparent;color:var(--ink);border-color:var(--line);padding:12px 16px;margin-top:10px}#st button.ch:hover{background:var(--wash)}#st .ch span{display:block;font-weight:400;font-size:14px;color:var(--soft)}#st .ch.stop b{color:var(--down)}#st .btns{margin-top:14px}#st{width:min(520px,calc(100vw - 24px))}
#sp{position:absolute;z-index:7;right:0;width:min(400px,100%);max-height:calc(100vh - 90px);overflow-y:auto;background:var(--bg);border:1px solid var(--line);border-radius:12px;box-shadow:0 14px 40px rgba(12,20,38,.24);padding:18px 20px 14px;font-size:15px;line-height:1.4}
#sp h2{font-size:18px;margin:0 0 6px}#sp #se{margin:0 0 8px;font-size:14px}.sr{display:flex;justify-content:space-between;align-items:center;gap:16px;min-height:60px;padding:11px 0;border-top:1px solid var(--line);font-weight:500}.sr .sub{display:block;font-weight:400;margin-top:1px}label.sr{cursor:pointer}#sp h2+p+.sr{border-top:0}
#sp input.switch{appearance:none;flex:none;position:relative;width:42px;height:24px;margin:0;border-radius:12px;background:var(--edge);cursor:pointer;transition:background .15s}#sp input.switch::after{content:"";position:absolute;top:3px;left:3px;width:18px;height:18px;border-radius:50%;background:var(--bg);transition:transform .15s}#sp input.switch:checked{background:var(--act)}#sp input.switch:checked::after{transform:translateX(18px)}
.pick{display:flex;flex:none;background:var(--wash);border-radius:8px;padding:3px}.pick label{position:relative}.pick input{position:absolute;inset:0;width:100%;height:100%;margin:0;opacity:0;cursor:pointer}.pick button{background:none;border:0;padding:5px 14px;border-radius:6px;font-size:14px;font-weight:500;color:var(--soft)}.pick button[aria-current]{background:var(--bg);color:var(--ink);box-shadow:0 1px 3px rgba(12,20,38,.2)}#sub{margin-right:auto;align-self:flex-start}.pick span{display:block;padding:5px 13px;border-radius:6px;font-size:14px;color:var(--soft)}.pick input:checked+span{background:var(--bg);color:var(--ink);box-shadow:0 1px 3px rgba(12,20,38,.2)}.pick input:focus-visible+span{outline:3px solid var(--act)}
#sp summary{font-size:15px;list-style:none}#sp summary::-webkit-details-marker{display:none}.on-off{display:flex;align-items:center;gap:10px;flex:none;color:var(--soft);font-size:14px;font-weight:400}.on-off.yes{color:var(--up);font-weight:500}.on-off.bad{color:var(--down);font-weight:500}.on-off::after{content:"";width:7px;height:7px;border:solid var(--soft);border-width:0 2px 2px 0;transform:translateY(-2px) rotate(45deg);margin-right:3px}details[open]>summary .on-off::after{transform:translateY(2px) rotate(225deg)}
#sp .in{padding:2px 0 20px;font-size:14px}#sp .in p{margin:0 0 8px}#sp .in ol{margin:0 0 16px;padding-left:20px;color:var(--soft)}#sp .in li{margin:4px 0}#sp .in a{color:var(--act)}#vf,#hf{display:grid;gap:16px}#sp form label:not(.sr){font-weight:500}#sp form label .sub{font-weight:400}#sp form label:not(.sr) .sub{display:block;margin-top:4px}#vm,#hs2{min-height:18px}#hs2{margin-top:10px}#vf .btns+#vm{margin-top:-8px}
#sp #vl{list-style:none;margin:4px 0 0;padding:0}#sp #vl li{margin:0 0 6px;padding:6px 6px 8px 12px;background:var(--wash);border-radius:6px;overflow-wrap:anywhere}.who{display:flex;justify-content:space-between;align-items:center;gap:10px;font-weight:500}#sp #vl summary{display:inline-flex;align-items:center;gap:8px;font-size:13px;font-weight:400;color:var(--act)}#sp #vl summary.down{color:var(--down)}#vl summary::after{content:"";width:6px;height:6px;border:solid;border-width:0 2px 2px 0;transform:translateY(-2px) rotate(45deg)}#vl details[open] summary::after{transform:translateY(1px) rotate(225deg)}#sp #vl .tick{margin:6px 0 0;font-weight:400}#vl button{flex:none;background:none;border:0;padding:3px 8px;font-size:13px;color:var(--down)}.add{display:flex;gap:8px;margin-bottom:4px}.add input{margin:0!important;min-width:0}.opts{border-bottom:1px solid var(--line)}.opts .sr{min-height:54px;padding:9px 0}.foot{border-top:1px solid var(--line);padding-top:12px;font-size:13px;color:var(--soft)}
@media(prefers-reduced-motion:reduce){#sp input.switch,#sp input.switch::after{transition:none}}
#nf section{display:grid;gap:16px}#nf h3{margin:0;outline:0}#nf .tick b{font-weight:600}#nf .tick .sub{display:block}#we{color:var(--down);margin:0}
.rv{border-top:1px solid var(--line);padding-top:10px}.rv .gh{padding:0 0 4px}.rv dl{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:4px 16px;margin:0;font-size:14px}.rv dt{color:var(--soft)}.rv dd{margin:0;text-align:right;overflow-wrap:anywhere}
#td{background:var(--wash);border-radius:8px;padding:18px;margin-top:14px}
@media(max-width:640px){.value{font-size:42px}.grid{grid-template-columns:1fr 1fr}.row{grid-template-columns:1fr 1fr}#log div{grid-template-columns:1fr;gap:0}}
.addr{display:flex;align-items:center;justify-content:space-between;gap:10px;background:var(--wash);border-radius:6px;padding:8px 8px 8px 12px;margin:0 0 10px;overflow-wrap:anywhere;font-weight:500}
.view .tr,.view #add-test,.view #toggle,.view #new,.view #login,.view #bn,.view #sb,.view .sellrow,.view #db,.view .calm,.view #xf,.view #mine,.view #it button.quiet,.view #tt [aria-label^="Run "],.view #cards .extra+button,.view #mt td:last-child,.view #mt th:last-child,.view #mt td:first-child,.view #mt th:first-child,.view [data-panel=rules]>:not(.told){display:none!important}
@media(max-width:640px){#mt td:nth-child(5),#mt th:nth-child(5){display:none}.tc{padding:0;border:0}#cards{gap:28px 0}.tc+.tc{border-top:1px solid var(--line);padding-top:24px}}.view .told{margin-top:0!important}.view nav{gap:20px}
</style></head><body__BODY__>
<div class="top"><div class="wrap"><header><h1>__NAME__<span>Version __VERSION__, __MONEY__</span></h1>
<div id="bar" hidden><button id="sw" aria-expanded="false" aria-controls="pills"></button><button id="add-test" class="link">New test</button><div id="pills" role="group" aria-label="Your tests" hidden></div></div>
<div class="tr"><div id="uw"><button id="ub" class="quiet small" aria-expanded="false" aria-controls="nv">Update</button><div id="nv" hidden><div id="nt"></div><div id="nw" class="soft"></div><p id="ne" class="down" role="alert" hidden></p><div class="btns"><button id="nb" class="small" hidden>Update now</button><button id="nu" class="quiet small">Check GitHub now</button></div></div></div><button id="hm" class="quiet" aria-expanded="false" aria-controls="sp" aria-haspopup="dialog" aria-label="Settings" title="Settings"><i></i></button></div>
<div class="strow"><div id="light" class="off"><div id="lt">Checking</div><div id="ls" class="soft"></div></div><div id="mo" title="Coins trade all day, every day" hidden><b></b><span class="soft"></span></div><button id="toggle" hidden></button></div>
<div id="sp" role="dialog" aria-labelledby="s0" hidden><h2 id="s0">Settings</h2><p id="se" class="down" role="alert" hidden></p>
<div class="sr"><div id="ah">Appearance</div><div id="lk" class="pick" role="radiogroup" aria-labelledby="ah"><label><input type="radio" name="look" value="light"><span>Light</span></label><label><input type="radio" name="look" value="dark"><span>Dark</span></label><label title="Follows this computer's own setting"><input type="radio" name="look" value="device"><span>Auto</span></label></div></div>
<label class="sr"><span>Open when I sign in<span class="sub">Tests that were running start again by themselves.</span></span><input id="auto" class="switch" type="checkbox"></label>
<details id="vd" name="settings"><summary class="sr"><span>Emails from the bot<span class="sub">Summaries and warnings, sent to people you list</span></span><span id="vb" class="on-off"></span></summary><div class="in">
<div id="vh"><p>Use a new Gmail account made just for this, not your main one.</p><ol><li>In that account, turn on 2-Step Verification.</li><li>Open <a href="https://myaccount.google.com/apppasswords" target="_blank" rel="noopener noreferrer">Google's app passwords page</a>, type a name, and create one.</li><li>Copy the 16 letters and paste them below.</li></ol></div>
<form id="vf" autocomplete="off"><label>Send from<input id="v1" type="email" autocomplete="off" spellcheck="false" placeholder="mybot@gmail.com"></label><label>App password<input id="v2" type="password" autocomplete="new-password"><span class="sub">Saved only on this computer, and never shown again.</span></label>
<div><label for="va">Send to</label><ul id="vl"></ul><div class="add"><input id="va" type="email" autocomplete="off" spellcheck="false" placeholder="name@example.com" aria-describedby="vn"><button type="button" id="vp" class="quiet">Add</button></div><div id="vn" class="sub">Up to 10 people. Click a person's tests to choose which ones they get.</div></div>
<div class="opts"><label class="sr"><span>Daily summary<span class="sub">After the market closes</span></span><input id="v3" class="switch" type="checkbox"></label><label class="sr"><span>Warnings<span class="sub">Loss limits, and tests that stop with a problem</span></span><input id="v4" class="switch" type="checkbox"></label><label class="sr"><span>Every buy and sell<span class="sub">At most one email every 15 minutes</span></span><input id="v5" class="switch" type="checkbox"></label></div>
<p id="ve" class="down" role="alert" hidden></p>
<div class="btns"><button>Save</button><button type="button" id="vt" class="quiet">Send a test email</button></div><div id="vm" class="sub" role="status"></div></form></div></details>
<details id="hd" name="settings"><summary class="sr"><span>Alert if the bot stops<span class="sub">Works even when this computer is off</span></span><span id="hb" class="on-off"></span></summary><div class="in">
<p>A free outside service, Healthchecks.io, waits for a signal from this app every 5 minutes. If the signals stop, because the computer slept, lost internet, or the app closed, it emails you. The signal holds no account details.</p>
<ol><li>Sign up at <a href="https://healthchecks.io" target="_blank" rel="noopener noreferrer">healthchecks.io</a> and create a check.</li><li>Set its Period to 5 minutes and its Grace Time to 10 minutes.</li><li>Copy its ping link and paste it here.</li></ol>
<form id="hf"><label>Ping link<input id="hl" placeholder="https://hc-ping.com/" autocomplete="off" spellcheck="false"></label><div class="btns"><button>Save</button></div></form><div id="hs2" class="sub" role="status"></div></div></details>
<details id="fd" name="settings"><summary class="sr"><span>See it on your phone<span class="sub">From anywhere. It can look, but not change anything</span></span><span id="fb" class="on-off"></span></summary><div class="in">
<div id="fs"><p>This uses Tailscale, a private connection between your own devices. Nobody else can open it.</p><ol><li><a href="https://tailscale.com/download" target="_blank" rel="noopener noreferrer">Get Tailscale</a> on this computer, open it, and sign in.</li><li>Get the Tailscale app on your phone, and sign in with the <b>same account</b>.</li><li>Click Turn on.</li></ol></div>
<div id="fa" hidden><div class="addr"><span id="ff"></span><button type="button" id="fc" class="quiet small">Copy</button></div><p>Open this address on your phone, with Tailscale turned on there. To keep it as an icon, use Share, then Add to Home Screen.</p><p class="soft" style="font-size:14px">This computer has to be on, with this app open.</p></div>
<p id="fk" hidden>Tailscale needs your OK the first time. <a id="fl" target="_blank" rel="noopener noreferrer">Approve it on Tailscale's page</a>, then click Turn on again.</p><p id="fe" class="down" role="alert" hidden></p>
<button type="button" id="ft">Turn on</button></div></details>
<div id="iconbox" class="sr"><div>App icon<div id="im" class="sub" role="status">Opens the app from your Dock</div></div><button id="icon" class="quiet small">Make icon</button></div>
<div class="sr"><div>Quit the app<span class="sub">Tests stop until you open it again</span></div><button id="quit" class="stop small">Quit</button></div>
<div class="foot">Version __VERSION____SHARED__</div></div></header>
<nav id="tabs" aria-label="Sections" hidden><button data-tab="overview">Overview</button><button data-tab="market">Market</button><button data-tab="rules">Rules</button><button id="res">Results</button><button data-tab="tests">Tests</button></nav></div></div>
<main class="wrap"><p id="msg" role="alert" hidden></p>
<div id="top" class="first" hidden><div id="sub" class="pick" role="group" aria-label="Results" hidden><button data-tab="recap">Daily</button><button data-tab="insights">Insights</button><button data-tab="taxes">Taxes</button></div><div id="do" class="do" hidden><h2>What it's doing</h2><div id="dt"></div><div class="btns" id="db"></div></div><button id="back" class="quiet small" hidden>Back to all tests</button></div>
<section id="new" class="block" hidden><h2 id="nh">New test</h2><div id="nr" class="soft">Use paper keys for the same Alpaca account this test used before. If you no longer have them, select that account in the Alpaca dashboard and generate new ones. The test keeps its results, rules, and holdings, and starts right away.</div><div id="ni" class="soft">Each test needs its own Alpaca paper account. In the Alpaca dashboard, click the account number, choose "Open New Paper Account", then generate keys for it.</div>
<div id="wn" class="soft" style="margin-top:12px"></div><div id="wp" aria-hidden="true"><i></i></div>
<form id="nf" class="narrow" novalidate>
<section data-step="0"><h3 id="w0" tabindex="-1">Name and paper account</h3><div id="ib"><button type="button" id="im1" class="quiet small">Import a settings file</button><input type="file" id="if" accept=".json,application/json" hidden aria-label="Settings file"><div id="ims" class="sub" role="status" style="margin-top:6px"></div></div><label id="nl">Name<input id="nn" maxlength="40" placeholder="$1,000 slow and steady"><span class="sub">Optional. You can change it later.</span></label>
<label>Paper API key<input id="nk" autocomplete="off" spellcheck="false" required></label><label>Paper secret key<input id="ns" type="password" autocomplete="off" required></label>
<label class="tick"><input id="nsave" type="checkbox" checked><span>Remember on this computer<span class="sub">Saves the keys in this test's folder, so the app can reconnect by itself.</span></span></label></section>
<section data-step="1" hidden><h3 tabindex="-1">What should this test do?</h3>
<label class="tick"><input type="radio" name="mode" value="momentum" checked><span><b>Momentum</b><span class="sub">The bot buys what rose most over the last 20 days, and sells when that trend turns down.</span></span></label>
<label class="tick"><input type="radio" name="mode" value="dip"><span><b>Buy the dip</b><span class="sub">The bot buys stocks that are down today but still above their 50-day average. It doesn't check the news.</span></span></label>
<label class="tick"><input type="radio" name="mode" value="me"><span><b>I pick</b><span class="sub">You list the stocks and coins, and the bot buys some of each once a week.</span></span></label>
<label class="tick"><input type="radio" name="mode" value="hold"><span><b>Buy and hold SPY</b><span class="sub">Puts nearly all of the account into SPY once and never sells. A yardstick for your other tests.</span></span></label>
<label id="cpbox" data-w="momentum dip me">Start with the numbers from<select id="cp"></select><span class="sub">You can change them in the next steps.</span></label></section>
<section data-step="2" hidden><h3 tabindex="-1">What to buy</h3>
<label data-w="momentum dip">Risk level<select name="risk_level"><option value="safe">Safe</option><option value="moderate">Moderate</option><option value="aggressive">Aggressive</option></select><span class="sub">Risk is how much a price jumps from day to day. Safe: the calmest third of the stocks, plus large funds like SPY. Moderate: the middle third. Aggressive: all of them. Safe can still lose money.</span></label>
<label class="tick" data-w="momentum dip"><input type="checkbox" name="also_mine"><span>Also buy from my own list<span class="sub">The bot picks, and also buys some of each thing on your list once a week.</span></span></label>
<label id="wsl" data-w="me">Stocks and coins<input name="symbols" placeholder="AAPL, SPY, BTC/USD" autocomplete="off" spellcheck="false"><span class="sub">Separate them with commas, and write coins with /USD. You can add more later on the Rules tab.</span></label>
__W2__</section>
<section data-step="3" hidden><h3 tabindex="-1">When to sell</h3>__W3__</section>
<section data-step="4" hidden><h3 tabindex="-1">Spending limits</h3>__W4__</section>
<section data-step="5" hidden><h3 tabindex="-1">Check it over</h3><div id="wr" style="display:grid;gap:16px"></div><div class="soft">Creating the test doesn't buy anything. It starts trading when you click Start bot.</div></section>
<p id="we" role="alert" hidden></p>
<div class="btns"><button id="ngo">Next</button><button type="button" id="wb" class="quiet">Back</button><button type="button" id="nc" class="link">Cancel</button></div></form></section>
<section id="login" class="block" hidden><h2 id="lh">Enter this test's keys again</h2><div class="soft">Use the paper keys for the same account. They stay on this computer.</div>
<form id="f" class="narrow"><label>Paper API key<input id="k" autocomplete="off" spellcheck="false" required></label>
<label>Paper secret key<input id="s" type="password" autocomplete="off" required></label>
<label class="tick"><input id="save" type="checkbox" checked> Remember on this computer</label><button>Connect</button></form></section>
<p id="wait" class="soft" hidden>Connecting to Alpaca.</p>

<div id="all" hidden><div id="cards"></div></div>
<div data-panel="overview" hidden>
<section class="block"><div class="value" id="eq"></div><div><span id="today"></span><span id="since"></span></div><div id="vx"></div><div id="vg" class="vg"></div><div id="vk" class="key" hidden><span>This test</span><span class="k2">Same money in SPY</span></div><details id="mn1" class="extra"><summary>More numbers</summary><div id="vs" class="vs"></div><div class="soft" id="tg" style="margin-top:10px"></div><div class="soft" id="state" style="margin-top:6px"></div></details></section>
<section class="block"><div class="rh"><h2>Holding now</h2><button id="bn" class="quiet small">Buy a stock or coin</button></div><div id="hs" class="soft"></div><div id="pos"></div></section>
<details class="block" id="sb" hidden><summary>Sold recently</summary><div class="soft" style="margin-bottom:6px">Changed your mind? You can buy these again.</div><div id="sl"></div></details>
<section class="block"><h2>Trades</h2><div class="scroll" id="tr"></div><button id="more" class="link" hidden></button></section>
<details class="block" id="act"><summary>Activity</summary><div id="log"></div></details></div>

<section id="pick" class="block" hidden><h2>Which test?</h2><p class="soft">Each test has its own rules and insights. Choose one to see it.</p><div id="pl" class="btns"></div></section>
<section id="mk" class="block" hidden><div class="mtop"><label class="ms">Find any stock or coin<input id="mq" type="search" placeholder="Apple, NVDA, BTC" autocomplete="off" spellcheck="false"></label>
<div id="mv" role="group" aria-label="Which prices to show"><button data-v="busiest">Busiest</button><button data-v="gainers">Gainers</button><button data-v="losers">Losers</button><button data-v="coins">Coins</button><button data-v="mine">Watchlist</button><button data-v="all">All stocks</button></div></div>
<div id="mi" class="soft" role="status"></div><div id="mt" class="scroll"></div><div id="mp" class="btns" hidden><button id="mb" class="quiet small">Back</button><span id="mn" class="soft"></span><button id="mf" class="quiet small">Next</button></div>
<p class="soft">Stock prices are live trades from one exchange (IEX), which is what the free Alpaca plan includes. Big stocks trade there constantly. Small ones may not have traded there for a while, so check the "Last trade" time.</p></section>
<section id="rc" class="block" hidden><div id="dy"><h2>What it made each day</h2><div id="ds" class="soft"></div><div id="dl" class="scroll" style="margin-top:10px"></div><div id="dz" class="btns" style="margin:10px 0 36px"></div></div><div class="rh"><h2 id="rt">Daily recap</h2><label id="rl">Day<select id="rd"></select></label></div><div id="rb"></div></section>
<section id="tax" class="block" hidden><div class="rh"><h2>Taxes</h2><label>Year<select id="xy"></select></label></div>
<p class="soft" style="margin-top:0;max-width:760px">This is fake money, so you owe nothing. This page estimates what the same trades could cost in US income tax if the money were real.</p>
<form id="xf" class="xf"><label>Federal tax bracket<select id="x1"><option value="10">10%</option><option value="12">12%</option><option value="22">22%</option><option value="24">24%</option><option value="32">32%</option><option value="35">35%</option><option value="37">37%</option></select></label><label>Rate after holding a year<select id="x2"><option value="0">0%</option><option value="15">15%</option><option value="20">20%</option></select></label><label>State tax, %<input id="x3" type="number" min="0" max="15" step="any"></label><button class="quiet">Save rates</button></form><div id="xm" class="soft" role="status"></div>
<div id="xb"></div><div id="xn" class="soft"></div></section>
<div data-panel="insights" hidden>
<section class="block"><h2>What moves together</h2><p class="soft" style="margin-top:0">Holdings that have risen and fallen on the same days over about the last 50 days. If most of your money is in one group, one bad day can hit all of it at once.</p><div id="ig"></div></section>
<section class="block"><h2>After the bot sold</h2><p class="soft" style="margin-top:0">What the price did next, for up to 14 days. This helps show whether it sells too early. A few sales can't tell you much, so give it time.</p><div id="is"></div><div class="scroll" id="it" style="margin-top:10px"></div></section></div>

<div data-panel="rules" hidden>
<section class="block" id="hbox" hidden><h3>Use this as your SPY test?</h3><p class="soft" style="margin-top:0">Puts nearly all of this account into SPY once and never sells, so you can compare your other tests with it. This replaces the rules below.</p><button id="hbtn" class="quiet">Buy and hold SPY</button></section>
<fieldset><legend>Who picks what to trade?</legend><label class="tick"><input type="radio" name="mode" id="mbot"> The bot picks</label><label class="tick"><input type="radio" name="mode" id="mboth"> Both: the bot picks, and also buys from my list every week</label><label class="tick"><input type="radio" name="mode" id="mme"> I pick</label></fieldset>
<section class="block" id="list"><h3>Your stocks and coins</h3><div class="soft" style="margin-bottom:6px">The bot buys each one once a week, using "Dollars per buy". To buy something once, use "Buy a stock or coin" on Overview.</div><div id="syms"></div>
<form id="add" class="row"><label>Type<select id="kind"><option value="stock">Stock or fund</option><option value="coin">Coin</option></select></label><label>Symbol<input id="sym" placeholder="AAPL" autocomplete="off" spellcheck="false" required></label><button class="quiet">Add</button></form></section>
<div id="sv" class="sv"><div class="seg" role="group" aria-label="How many settings to show"><button type="button" data-s="1">Simple</button><button type="button" data-s="">All settings</button></div><div class="soft" id="sx"></div></div>
<form id="rf">__RULES__<div id="ra" role="status"></div><button id="rs" disabled>Save rules</button> <button type="button" id="ru" class="quiet" hidden>Undo changes</button> <span id="rm" class="soft" role="status"></span></form>
<section class="block" id="ob" style="margin-top:32px"><h3>Original settings</h3><p id="ot" class="soft" style="margin-top:0"></p><button id="og" class="quiet">Revert to original settings</button></section>
<section class="block" style="margin-top:32px"><h3>Share these settings</h3><p class="soft" style="margin-top:0">Saves this test's settings as a file. Anyone with this version of the app can load it when they create a new test, using their own keys. The file never includes your keys, account details, holdings, or trades.</p><button id="ex" class="quiet">Export settings</button> <span id="em" class="soft" role="status"></span></section>
<section class="block told" style="margin-top:32px"><h3>What the bot does with these rules</h3><div id="rules"></div></section></div>

<div data-panel="tests" hidden><section class="block"><h2>Your tests</h2><div class="scroll" id="tt"></div>
<div id="td" hidden><h3 id="tn"></h3><p id="tr2" class="soft"></p><div class="scroll" id="tx"></div></div></section>
<section class="block" id="cmp" hidden><h2>Rules side by side</h2><div id="cn"></div><div class="scroll" id="ct" style="margin-top:8px"></div></section>
<section class="block" id="mine"><h2 id="mh"></h2><form id="nameform" class="row" style="grid-template-columns:minmax(0,340px) auto;justify-content:start"><label>Name<input id="rn" maxlength="40" required></label><button class="quiet">Rename</button></form>
<h3 style="margin-top:26px">End this test</h3><p class="soft">Stops it, removes its keys from this computer, and takes it off Overview. The results stay in the list, nothing is sold, and you can run it again later with its keys.</p><button id="end" class="stop">End test</button></section></div>

</main>
<dialog id="st" aria-labelledby="sh"><h2 id="sh"></h2><div id="sc"></div><p id="sr" class="down" role="alert" hidden></p><div class="btns"><button id="sq" class="quiet">Cancel</button></div></dialog>
<dialog id="bd" aria-labelledby="bt"><h2 id="bt"></h2><p id="bi" class="soft"></p><form id="bf" class="narrow"><label id="bw">For which test?<select id="bx"></select></label><div id="bk" class="row2"><label>Type<select id="by"><option value="stock">Stock or fund</option><option value="coin">Coin</option></select></label><label>Symbol<input id="bs" placeholder="AAPL" autocomplete="off" spellcheck="false"></label></div><label>Dollars to buy<input id="ba" type="number" min="1" max="100000" step="any" required></label><p id="be" role="alert" class="down" style="margin:0" hidden></p><div class="btns"><button id="bg">Buy</button><button type="button" id="bc" class="quiet">Cancel</button></div></form></dialog>
<dialog id="gd" aria-labelledby="gt"><div class="dtop"><div><h2 id="gt"></h2><div id="gn" class="soft"></div></div><button id="gx" class="quiet small">Close</button></div>
<div id="gr" role="group" aria-label="Time range"><button data-r="day">Day</button><button data-r="week">Week</button><button data-r="month">Month</button><button data-r="year">Year</button></div>
<div id="gsum"></div><div id="gc"></div><div id="gk" class="soft"></div></dialog>
<script>
const VIEW=__VIEW__,T="__TOKEN__",$=i=>document.getElementById(i),el=(t,x,c)=>{const e=document.createElement(t);if(x!=null)e.textContent=x;if(c)e.className=c;return e};
let running=false,dirty=false,rules={},connected=null,connecting=false,tab="overview",allTrades=false,trades=[],beat=null,tests=null,picked=null,detail=null,sel=null,creating=false,all=false,gid=null,again=null;
const live=()=>(tests||[]).filter(t=>!t.ended),mine=()=>(tests||[]).find(t=>t.id==sel);
const memo=v=>{try{if(v===undefined)return localStorage.getItem("test");localStorage.setItem("test",v)}catch(e){return null}};
const names={};
const usd=n=>n.toLocaleString("en-US",{style:"currency",currency:"USD"});
const price=n=>n.toLocaleString("en-US",{style:"currency",currency:"USD",maximumFractionDigits:n<1?8:2});
const flat=n=>Math.abs(n)<.005,chg=n=>(flat(n)?"":n>0?"+":"-")+usd(Math.abs(n)),pct=n=>(Math.abs(n)<.05?"":n>0?"+":"-")+Math.abs(n).toFixed(1)+"%",tone=n=>flat(n)?"":n>0?"up":"down";
const day=s=>s?new Date(s+"T12:00").toLocaleDateString([],{month:"short",day:"numeric",year:"numeric"}):"";
const when=s=>{const d=new Date(s.replace(" ","T"));return isNaN(d)?s:d.toLocaleString([],{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"})};
async function call(path,body,id=sel){if(VIEW&&body)throw Error("The phone view can only look.");const r=await fetch(path+(path.includes("?")?"&":"?")+"t="+encodeURIComponent(id||""),{method:body?"POST":"GET",headers:{"X-Token":T,"Content-Type":"application/json"},body:body?JSON.stringify(body):undefined});
 const d=await r.json().catch(()=>{throw new TypeError("no answer")});if(!r.ok)throw Error(d.error);return d}
function say(t){const o=!$("sp").hidden,m=$(o?"se":"msg");if(!o||!t)$("se").hidden=$("msg").hidden=true;m.textContent=t||"";m.hidden=!t}
const RESULTS=["recap","insights","taxes"];let lastResult="recap";
function show(){if(!tests)return;const any=live().length,make=creating||!any,own=tab!="tests"&&tab!="recap"&&tab!="market"&&tab!="taxes";$("tax").hidden=make||tab!="taxes";$("mk").hidden=make||tab!="market";$("rc").hidden=make||tab!="recap";const grid=all&&!make&&tab=="overview";
 $("all").hidden=!grid;$("pick").hidden=!(all&&!make&&(tab=="rules"||tab=="insights"));if(!$("pick").hidden)$("pl").replaceChildren(...live().map(t=>{const b=el("button",t.name,"quiet");b.onclick=()=>choose(t.id);return b}));
 if(make&&($("new").hidden||wfor!==again))wizOpen();$("new").hidden=!make;if(make)wizPaint();$("nc").hidden=!any&&!again;$("tabs").hidden=!any;$("toggle").hidden=!any;$("toggle").classList.toggle("gone",make||all||!connected);$("mine").hidden=!sel||all;
 $("login").hidden=make||all||!own||connected!==false||connecting;$("wait").hidden=make||all||!own||!(connecting&&connected===false);
 document.querySelectorAll("[data-panel]").forEach(p=>{const n=p.dataset.panel;p.hidden=make?!(n=="tests"&&!any&&tests.length):n!=tab||(own&&(all||!connected))});
 $("do").hidden=document.querySelector("[data-panel=overview]").hidden;$("back").hidden=any<2||grid;$("sub").hidden=make||!RESULTS.includes(tab);$("top").hidden=$("do").hidden&&$("back").hidden&&$("sub").hidden;$("res").toggleAttribute("aria-current",!make&&RESULTS.includes(tab));if(RESULTS.includes(tab))lastResult=tab;
 document.querySelectorAll("[data-tab]").forEach(b=>b.dataset.tab==tab&&!make?b.setAttribute("aria-current","page"):b.removeAttribute("aria-current"))}
// ---- do the rules add up? These only warn. Nothing is blocked.
let board=null,warned="";
const cash=n=>usd(n).replace(".00",""),count=(n,w)=>n+" "+w+(n==1?"":"s"),list=a=>a.length<2?a.join(""):a.slice(0,-1).join(", ")+" and "+a.at(-1);
function checks(m,E,x){const v={},o=[],P=x.positions||[];if(m=="hold")return o;for(const k of WNUM){if(E[k].value===""||!isFinite(+E[k].value))return o;v[k]=+E[k].value}
 const buy=v.weekly_buy_dollars,most=v.max_total_dollars,up=v.sell_if_up_percent,down=v.sell_if_down_percent,trail=v.trail_percent,risk=E.risk_level.value,bot=m!="me",S=x.symbols||[],cap=m=="dip"||risk=="safe"?0:risk=="moderate"?1:99;
 const coins=bot?Math.min(v.auto_max_coins,cap):S.filter(s=>s.includes("/")).length,stocks=bot?v.auto_max_stocks:S.length-coins,slots=stocks+coins+(bot&&x.also?S.length:0),inv=P.reduce((a,p)=>a+p.qty*p.bought,0),room=Math.max(0,Math.floor((most-inv)/buy+1e-9));
 if(!slots)o.push(bot?"It can't buy anything, because it isn't allowed to hold any stocks or coins.":"Your list is empty, so it won't buy anything.");
 else if(slots*buy>most)o.push((bot?"Holding "+slots+" at "+cash(buy)+" each":"One round of weekly buys, "+slots+" at "+cash(buy)+" each,")+(bot&&E.auto_size_by_risk.checked?" takes up to ":" takes ")+cash(slots*buy)+", but Most in total is "+cash(most)+". "+(P.length?"About "+cash(inv)+" is already invested, so it can make "+(room?"only "+count(room,"more buy"):"no more buys")+" for now.":"It will stop after "+count(Math.floor(most/buy+1e-9),"buy")+"."));
 else if(P.length&&!room)o.push("About "+cash(inv)+" is already invested and Most in total is "+cash(most)+", so it can't buy anything more for now.");
 if(x.equity!=null){if(buy>x.equity)o.push("Each buy is "+cash(buy)+", but the account only has "+cash(x.equity)+".");else if(most>x.equity)o.push("Most in total is "+cash(most)+", but the account only has "+cash(x.equity)+". It will run out of cash first.")}
 if(!bot&&v.max_dollars_per_symbol>most)o.push("Most in one stock or coin is higher than Most in total, so the total limit applies first.");
 if(bot){const D=STRATS[m],n=stratName({strategy:m}),d=[];if(up!=D.sell_if_up_percent)d.push(up+"% up instead of "+D.sell_if_up_percent+"%");if(down!=D.sell_if_down_percent)d.push(down+"% down instead of "+D.sell_if_down_percent+"%");if(m=="dip"&&v.hold_days!=D.hold_days)d.push("after "+count(v.hold_days,"trading day")+" instead of "+D.hold_days);
  if(d.length)o.push("This isn't "+n+"'s usual selling point. It sells at "+list(d)+".");if(m=="dip"&&v.dip_percent!=D.dip_percent)o.push("It buys stocks down "+v.dip_percent+"% today. Buy the dip usually waits for "+D.dip_percent+"%.")}
 if(m=="momentum"&&v.auto_max_coins>cap)o.push(cap?"Moderate holds at most one coin, so the other coin slots won't be used.":"Safe never buys coins, so Most coins at once won't be used.");
 if(down>=100)o.push("It will never sell at a loss, however far something falls.");else if(down>2*up)o.push("Each loss can be more than twice the size of each win: "+down+"% down against "+up+"% up.");
 if(coins&&up<1)o.push("Selling at "+up+"% up leaves little or nothing after coin fees, which are about 0.5% to buy and sell.");
 if(v.daily_loss_limit_dollars>=most)o.push("The daily loss limit can't be reached, because at most "+cash(most)+" is invested.");
 if(v.total_loss_percent&&x.equity!=null&&most<=x.equity*v.total_loss_percent/100)o.push("The total loss limit can't be reached, because at most "+cash(most)+" of about "+cash(x.equity)+" is invested.");
 if(bot&&v.auto_group_percent<100&&2*buy>most*v.auto_group_percent/100)o.push("The limit on things that move together is "+cash(most*v.auto_group_percent/100)+", and each buy is "+cash(buy)+", so it won't hold two things that move together.");
 if(v.check_every_seconds>600)o.push("It only checks every "+Math.round(v.check_every_seconds/60)+" minutes, so prices can move well past your selling points in between.");
 if(P.length&&x.saved){const s=x.saved,keys=["sell_if_up_percent","sell_if_down_percent","trail_percent"],nowDip=s.auto_pick&&s.strategy=="dip",moved=bot&&s.auto_pick&&m!=s.strategy;if(m=="dip"&&nowDip)keys.push("hold_days");
  if(moved||keys.some(k=>v[k]!=s[k])){o.push((moved?"Changing the strategy":"Changing the selling rules")+" also applies to the "+count(P.length,"holding")+" this test already has.");
   const hit=p=>p.percent<=-down||(!trail&&p.percent>=up),was=p=>p.percent<=-s.sell_if_down_percent||(!s.trail_percent&&p.percent>=s.sell_if_up_percent),go=P.filter(p=>hit(p)&&!was(p)).map(p=>full(p)+" ("+pct(p.percent)+")");if(go.length)o.push("It would sell "+list(go)+" at its next check, or when the market next opens for stocks.")}
  const Q=P.filter(p=>p.pick),ns=Q.filter(p=>!p.coin).length,nc=Q.length-ns;if(bot&&(ns>stocks||nc>coins))o.push("It already holds "+list([ns>stocks?count(ns,"stock")+" (limit "+stocks+")":"",nc>coins?count(nc,"coin")+" (limit "+coins+")":""].filter(Boolean))+". It won't sell the extras because of that, but it won't buy more of that kind until it's under the limit.")}
 return o}
function checkBox(L){const b=el("div",null,"chk"),u=el("ul");L.forEach(t=>u.append(el("li",t)));b.append(el("h4","Worth checking"),u);return b}
function warn(){if(!board||!board.rules)return;const L=checks(rules.auto_pick?stratSel.value:"me",$("rf").elements,{positions:board.positions,equity:board.equity,saved:rules,symbols:rules.symbols,also:rules.also_mine}),k=JSON.stringify(mine()?.hold?[]:L);if(k==warned)return;warned=k;$("ra").replaceChildren(...(k=="[]"?[]:[checkBox(L)]))}
function orig(){const c=board.revert;$("ob").hidden=!c;if(!c)return;$("og").disabled=!c.length;$("ot").textContent=c.length?"These have changed since the test was created: "+c.map(t=>t.split(":")[0].toLowerCase()).join(", ")+".":"This test has the settings it was created with."}
$("og").onclick=async()=>{const c=board.revert,n=board.positions.length;if(!c?.length||!confirm("Put this test back to the settings it was created with?\n\n"+c.join("\n")+(dirty?"\n\nYour unsaved changes will be lost.":"")+(n?"\n\nThe original selling rules will apply to the "+count(n,"holding")+" it has now, so it may sell some of them at its next check.":"")))return;edited(false);await act("/api/revert",{})};
// ---- New test, one step at a time
const DEFAULTS=__DEFAULTS__,WF=$("nf").elements,WNUM=[...$("nf").querySelectorAll("input[type=number]")].map(i=>i.name),WSW=[...$("nf").querySelectorAll("input[type=checkbox][name]")].map(i=>i.name);
const IHELP="Optional. Loads the settings someone exported from a test. You still use your own keys.";let imported=null,ws=0,wfor=null,wbase=DEFAULTS,wbal=null,wbusy=false;
const wmode=()=>WF.mode.value,wsteps=()=>again?[0]:wmode()=="hold"?[0,1,5]:[0,1,2,3,4,5],wsec=n=>$("nf").querySelector(`[data-step="${n}"]`);
function wizErr(t){$("we").textContent=t||"";$("we").hidden=!t}
function wizNums(n){for(const k of WNUM)if(n[k]!=null)WF[k].value=n[k];for(const k of WSW)if(n[k]!=null)WF[k].checked=n[k]}
const wizList=()=>wmode()=="me"||(wmode()!="hold"&&WF.also_mine.checked);
function wizOpen(){wfor=again;ws=0;wbase=DEFAULTS;wbal=null;imported=null;$("ims").textContent=IHELP;$("nf").reset();const O=(v,t)=>{const o=el("option",t);o.value=v;return o};$("cp").replaceChildren(O("","Standard rules"),...[...tests].reverse().filter(t=>!t.hold).map(t=>O(t.id,t.name)));wizNums(DEFAULTS);WF.risk_level.value=DEFAULTS.risk_level;wizErr();wizPaint()}
function wizPaint(){const t=again&&tests.find(x=>x.id==again),S=wsteps(),i=S.indexOf(ws),m=wmode();$("nh").textContent=t?"Run "+t.name+" again":"New test";$("nr").hidden=!t;$("nl").hidden=$("ib").hidden=!!t;$("ni").hidden=!!t||ws!=0;
 $("wn").hidden=$("wp").hidden=!!t;$("wn").textContent="Step "+(i+1)+" of "+S.length;$("wp").firstChild.style.width=(i+1)/S.length*100+"%";
 $("nf").querySelectorAll("[data-step]").forEach(x=>x.hidden=x.dataset.step!=ws);$("nf").querySelectorAll("[data-w]").forEach(x=>x.hidden=!x.dataset.w.split(" ").includes(m));$("wsl").hidden=!wizList();
 $("wb").hidden=i==0;$("wb").disabled=$("ngo").disabled=wbusy;$("ngo").textContent=t?"Run again":wbusy?"Checking":ws==5?"Create test":"Next"}
function wizGo(n){ws=n;wizErr();if(n==5)wizReview();wizPaint();scrollTo(0,0);wsec(n).querySelector("h3").focus({preventScroll:true})}
function wizMode(){const m=wmode(),b=wbase.auto_pick?wbase.strategy:"me";if(m!="hold")wizNums(m==b?wbase:STRATS[m=="dip"?"dip":"momentum"]);wizPaint()}
WF.mode.forEach(x=>x.onchange=wizMode);WF.also_mine.onchange=wizPaint;
function wizUse(m,r){wbase=r;WF.mode.value=m;wizNums(r);WF.risk_level.value=r.risk_level;WF.symbols.value=r.symbols.join(", ");wizPaint()}
$("im1").onclick=()=>$("if").click();
$("if").onchange=async()=>{const f=$("if").files[0];if(!f)return;wbusy=true;wizErr();wizPaint();try{if(f.size>20000)throw Error("That file is too big to be a settings file.");
  const d=await call("/api/import",{text:await f.text()}),m=d.mode;imported={mode:m,rules:m=="hold"?DEFAULTS:{...DEFAULTS,...d,auto_pick:m!="me",strategy:m=="dip"?"dip":"momentum"}};
  let o=[...$("cp").options].find(x=>x.value=="*file");if(!o){o=el("option");o.value="*file";$("cp").append(o)}o.textContent="Imported file";$("cp").value="*file";wbusy=false;wizUse(m,imported.rules);
  $("ims").textContent="Loaded "+f.name+": "+{momentum:"Momentum",dip:"Buy the dip",me:"I pick",hold:"Buy and hold SPY"}[m]+". You can check and change everything in the next steps."}
 catch(e){$("ims").textContent=imported?"Still using the file you loaded before.":IHELP;wizErr(e instanceof TypeError?"Couldn't read that file.":e.message)}$("if").value="";wbusy=false;wizPaint()};
$("ex").onclick=async()=>{try{const t=mine(),d=await call("/api/export"),u=URL.createObjectURL(new Blob([JSON.stringify(d,null,2)+"\n"],{type:"application/json"})),a=el("a");a.href=u;a.download=(t.name.replace(/[^\p{L}\p{N} _-]+/gu,"").trim()||"Test")+" settings.json";document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(u),10000);$("em").textContent="Saved to your downloads as "+a.download+"."+(dirty?" Your unsaved changes aren't in it.":"")}catch(e){$("em").textContent=e.message}};
$("cp").onchange=async()=>{const id=$("cp").value;if(id=="*file")return wizUse(imported.mode,imported.rules);wbusy=true;wizErr();wizPaint();try{const r=id?(await call("/api/details",null,id)).rules:DEFAULTS;if(!r)throw Error("That test's rules weren't recorded. Choose another.");wbase=r}catch(e){wbase=DEFAULTS;$("cp").value="";wizErr(e.message)}
 WF.mode.value=wbase.auto_pick?wbase.strategy:"me";wizNums(wbase);WF.risk_level.value=wbase.risk_level;WF.symbols.value=wbase.symbols.join(", ");wbusy=false;wizPaint()};
function wizReview(){const m=wmode(),box=(title,n,rows)=>{const b=el("div",null,"rv"),h=el("div",null,"gh"),c=el("button","Change","quiet small"),d=el("dl");c.type="button";c.setAttribute("aria-label","Change "+title);c.onclick=()=>wizGo(n);h.append(el("h4",title),c);rows.forEach(([a,x])=>d.append(el("dt",a),el("dd",x)));b.append(h,d);return b};
 const rows=n=>[...wsec(n).querySelectorAll("label[data-w]")].filter(x=>!x.hidden).map(x=>{const f=x.querySelector("input,select");if(f.type=="checkbox")return[x.querySelector("span").firstChild.textContent,f.checked?"On":"Off"];return[x.firstChild.textContent,f.name=="symbols"?f.value||"None yet":f.tagName=="SELECT"?f.selectedOptions[0].text:(+f.value).toLocaleString("en-US")]});
 const out=[box("Account",0,[["Name",$("nn").value.trim()||"Chosen for you"],["Paper account",usd(wbal)],["Keys",$("nsave").checked?"Accepted, remembered here":"Accepted, not remembered"]]),box("Plan",1,[["Strategy",{momentum:"Momentum",dip:"Buy the dip",me:"I pick",hold:"Buy and hold SPY"}[m]]])];
 if(m!="hold")out.push(box("What to buy",2,rows(2)),box("When to sell",3,rows(3)),box("Spending limits",4,rows(4)));{const L=checks(m,WF,{equity:wbal,symbols:wizList()?WF.symbols.value.split(/[\s,;]+/).filter(Boolean):[],also:WF.also_mine.checked});if(L.length)out.unshift(checkBox(L))}$("wr").replaceChildren(...out)}
$("wb").onclick=()=>{const S=wsteps();wizGo(S[S.indexOf(ws)-1])};
$("nf").onsubmit=async e=>{e.preventDefault();if(wbusy)return;for(const i of wsec(ws).querySelectorAll("input,select"))if(i.offsetParent&&!i.checkValidity()){i.reportValidity();return}
 const v=k=>+WF[k].value,m=wmode(),keys={key:$("nk").value,secret:$("ns").value};
 if(ws==3&&v("trail_percent")>v("sell_if_up_percent"))return wizErr("The drop from its high can't be more than Sell when up, or a winner could turn into a loss.");
 if(ws==4&&v("weekly_buy_dollars")>Math.min(v("max_dollars_per_symbol"),v("max_total_dollars")))return wizErr("Each buy is "+usd(v("weekly_buy_dollars"))+", so both spending limits must be at least that.");
 wbusy=true;wizErr();wizPaint();try{
  if(again){const id=again;await call("/api/reopen",{...keys,save:$("nsave").checked},id);$("nf").reset();again=null;creating=false;picked=null;tab="overview";sel=sel||id;await pulse();if(live().length>1)chooseAll();else choose(id)}
  else if(ws==5){const setup=m=="hold"?null:{mode:m,risk_level:WF.risk_level.value,symbols:wizList()?WF.symbols.value:"",...Object.fromEntries(WNUM.map(k=>[k,WF[k].value])),...Object.fromEntries(WSW.map(k=>[k,WF[k].checked]))};
   const d=await call("/api/create",{name:$("nn").value,...keys,save:$("nsave").checked,copy:m=="hold"?"hold-spy":"",setup});$("nf").reset();tab="overview";await pulse();choose(d.id)}
  else{if(ws==0)wbal=(await call("/api/check",keys)).equity;if(ws==2&&wizList())WF.symbols.value=(await call("/api/check",{...keys,symbols:WF.symbols.value})).symbols.join(", ");
   wbusy=false;const S=wsteps();wizGo(S[S.indexOf(ws)+1])}
 }catch(x){wizErr(x.message)}wbusy=false;if(!$("new").hidden)wizPaint()};
function openSettings(x,focus){$("sp").hidden=!x;$("se").hidden=true;$("hm").setAttribute("aria-expanded",x);$("hm").title=x?"Close settings":"Settings";$("hm").setAttribute("aria-label",$("hm").title);if(x)$("sp").style.top=$("hm").getBoundingClientRect().bottom-$("sp").parentNode.getBoundingClientRect().top+8+"px";else if(focus)$("hm").focus()}
$("hm").onclick=()=>{openMenu(false);openUpdate(false);openSettings($("sp").hidden)};
document.addEventListener("pointerdown",e=>{if(!$("sp").hidden&&!$("sp").contains(e.target)&&!$("hm").contains(e.target))openSettings(false)});
document.addEventListener("keydown",e=>{if(e.key=="Escape"&&!$("sp").hidden&&($("sp").contains(document.activeElement)||document.activeElement==$("hm")||document.activeElement==document.body)){e.preventDefault();openSettings(false,true)}});
document.addEventListener("focusin",e=>{if(!$("sp").hidden&&e.target!=document.body&&!$("sp").contains(e.target)&&e.target!=$("hm"))openSettings(false)});
function keepEdits(){return dirty&&!confirm("You have rule changes that aren't saved. Leave without saving them?")}
let mview="busiest",mpage=0,mat=0,mseq=0,mkey="",mrows=new Map();
const buyers=()=>live().filter(t=>t.connected&&!t.hold);
function mrow(r){const w=document.createElement("tr"),td=c=>{const e=el("td",null,c);w.append(e);return e},st=el("button","","star"),o={};st.onclick=async()=>{const on=st.getAttribute("aria-pressed")!="true";star(st,r.symbol,on);try{await call("/api/watch",{symbol:r.symbol,on});if(mview=="mine"&&!$("mq").value.trim())loadMarket()}catch(e){star(st,r.symbol,!on);say(e.message)}};
 td().append(st);const n=td("nmw");n.append(symbol(r.symbol,(mine()?.connected?mine():live().find(t=>t.connected))?.id));if(r.name)n.append(el("div",r.name,"sub"));o.price=td("num n");o.change=td("num n");o.range=td("num n soft");o.time=td("num n soft");
 const b=el("button","Buy","quiet small");b.setAttribute("aria-label","Buy "+r.symbol);b.disabled=!r.buyable||!buyers().length;b.title=!r.buyable?"Sold in whole shares only, so the bot can't buy it by dollar amount":"";b.onclick=()=>openBuy(r.symbol,r.coin?"coin":"stock");td("num").append(b);o.w=w;o.st=st;return o}
function star(b,s,on){b.textContent=on?"\u2605":"\u2606";b.setAttribute("aria-pressed",on);b.setAttribute("aria-label",(on?"Remove "+s+" from":"Add "+s+" to")+" your watchlist")}
function mfill(o,r){const p=r.price==null?"No trades yet":price(r.price);if(o.price.textContent&&o.price.textContent!=p){o.price.classList.remove("pop");void o.price.offsetWidth;o.price.classList.add("pop")}o.price.textContent=p;
 o.change.textContent=r.percent==null?"":(r.change>0?"+":r.change<0?"-":"")+price(Math.abs(r.change))+" ("+pct(r.percent)+")";o.change.className="num n "+(r.percent>.005?"up":r.percent<-.005?"down":"");o.range.textContent=r.low==null?"":price(r.low)+" to "+price(r.high);
 const a=r.time?(Date.now()-r.time)/1000:null;o.time.textContent=a==null?"":a<90?"Just now":a<3600?Math.round(a/60)+" min ago":new Date(r.time).toLocaleString([],a<72000?{hour:"numeric",minute:"2-digit"}:{month:"short",day:"numeric"});star(o.st,r.symbol,r.watched)}
async function loadMarket(){const q=++mseq,s=$("mq").value.trim();mat=Date.now();document.querySelectorAll("#mv button").forEach(b=>b.setAttribute("aria-pressed",!s&&b.dataset.v==mview));if(!mkey)$("mi").textContent="Loading. The first time takes a few seconds.";
 try{const d=await call("/api/market?view="+mview+"&page="+mpage+"&q="+encodeURIComponent(s));if(q!=mseq)return;mpage=d.page;const k=d.rows.map(r=>r.symbol+r.buyable).join()+"|"+buyers().length;
  if(k!=mkey||!d.rows.length){mkey=k;mrows=new Map();if(!d.rows.length){$("mt").replaceChildren(el("p",s?"Nothing matches that. Try the short symbol or part of the company name.":mview=="mine"?"Nothing here yet. Click the star next to any stock or coin to add it.":"Nothing to show right now.","soft"))}
   else{const t=el("table"),h=t.insertRow();[["",""],["Name",""],["Price","num"],["Today","num"],["Day's range","num"],["Last trade","num"],["",""]].forEach(([x,c])=>h.append(el("th",x,c)));d.rows.forEach(r=>{names[r.symbol.replace("/","")]=r.name;const o=mrow(r);mrows.set(r.symbol,o);t.tBodies[0].append(o.w)});$("mt").replaceChildren(t)}}
  d.rows.forEach(r=>mfill(mrows.get(r.symbol),r));
  $("mi").textContent=(s?d.total.toLocaleString()+(d.total==1?" match. ":" matches. ")+(d.total>d.rows.length?"Showing the closest "+d.rows.length+". ":""):mview=="gainers"||mview=="losers"?"Biggest moves today, among stocks the bot can buy. Big jumps often reverse. ":"")+(mview=="coins"&&!s?"Coins trade day and night. ":d.market_open?"The stock market is open. ":"The stock market is closed, so stock prices are from the last trades. ")+"Updated "+new Date().toLocaleTimeString()+".";
  $("mp").hidden=!!s||mview!="all";$("mn").textContent="Page "+(d.page+1)+" of "+d.pages+", "+d.total.toLocaleString()+" stocks";$("mb").disabled=d.page<1;$("mf").disabled=d.page+1>=d.pages}
 catch(e){if(q==mseq){mat=Date.now()+15000;$("mi").textContent=e instanceof TypeError?"The app isn't running.":e.message}}}
document.querySelectorAll("#mv button").forEach(b=>b.onclick=()=>{mview=b.dataset.v;mpage=0;$("mq").value="";loadMarket()});
let mwait;$("mq").oninput=()=>{clearTimeout(mwait);mwait=setTimeout(loadMarket,300)};$("mb").onclick=()=>{mpage--;loadMarket();scrollTo(0,0)};$("mf").onclick=()=>{mpage++;loadMarket();scrollTo(0,0)};
setInterval(()=>{if(tab=="market"&&!creating&&!document.hidden&&beat&&Date.now()-mat>5000)loadMarket()},1000);
let rday="",rat=0,rseq=0;
function recapCard(t,d){const c=el("div",null,"rp"),p=(...x)=>{const e=el("p");e.append(...x);return e};c.append(el("h3",t.name));if(!d||d.error||!d.day){c.append(el("p",d&&d.error?d.error:"Nothing to recap yet.","soft"));return c}
 if(rday&&d.day!=rday){c.append(el("p","No recap was saved for this day. The test has to be running after the market closes.","soft"));return c}
 const w=d.since_last?"since the last recap":d.so_far?"so far today":"for the day",f=flat(d.change),h=p(f?"About level ":(d.change>0?"Up ":"Down "));if(!f)h.append(el("b",usd(Math.abs(d.change))+" ("+pct(d.percent)+")",tone(d.change))," ");h.append(w+", at "+usd(d.equity)+".");c.append(h);
 if(d.spy!=null&&!d.hold){const g=d.percent-d.spy,s=Math.abs(d.spy)<.05?"SPY was about level":"SPY was "+(d.spy>0?"up ":"down ")+Math.abs(d.spy).toFixed(1)+"%";c.append(p(s+", so this test did "+(Math.abs(g)<.05?"about the same.":Math.abs(g).toFixed(1)+" points "+(g>0?"better.":"worse."))))}
 const L=(title,a,verb)=>{if(!a.length)return;c.append(el("h4",title));const u=el("ul");a.forEach(x=>{const i=el("li"),n=names[x.symbol.replace("/","")];i.append(symbol(x.symbol,t.id),(n?" ("+n+")":"")+", "+usd(x.dollars)+": "+x.reason+".");u.append(i)});c.append(u)};
 if(!d.bought.length&&!d.sold.length)c.append(p(d.holding?"It didn't buy or sell anything. It holds "+d.holding+(d.holding==1?" thing.":" things."):"It didn't buy or sell anything, and holds nothing."));
 L("Bought",d.bought);L("Sold",d.sold);
 if(d.best||d.worst){c.append(el("h4","What moved it today"));const u=el("ul");for(const [x,a] of [[d.best,"helped most"],[d.worst,"hurt most"]])if(x){const i=el("li");i.append(symbol(x.symbol,t.id)," "+a+", ",el("span",chg(x.today),tone(x.today)),". It's "+(Math.abs(x.percent)<.05?"level":(x.percent>0?"up ":"down ")+Math.abs(x.percent).toFixed(1)+"%")+" since the bot bought it.");u.append(i)}c.append(u)}
 if(d.notes.length){c.append(el("h4","Worth knowing"));const u=el("ul");u.append(...d.notes.map(x=>el("li",x)));c.append(u)}
 if(d.day==d.days[0]&&!d.so_far)c.append(el("p","Stocks open again "+new Date(d.next_open).toLocaleString([],{weekday:"long",hour:"numeric",minute:"2-digit"})+"."+(d.hold?"":" Coins keep trading until then."),"soft"));return c}
let dopen=false,dseq=0;
async function loadDaily(){const q=++dseq,L=all?live():tests.filter(t=>t.id==sel),R=await Promise.all(L.map(async t=>{try{return await call("/api/daily",null,t.id)}catch(e){return{days:[]}}}));if(q!=dseq)return;
 const D=[...new Set(R.flatMap(d=>d.days.map(x=>x.day)))].sort().reverse(),now=R.find(d=>d.today)?.today,label=x=>new Date(x+"T12:00").toLocaleDateString([],{weekday:"short",month:"short",day:"numeric",year:"numeric"}),made=x=>({t:chg(x.made)+(all?"":" ("+pct(x.percent)+")"),c:tone(x.made),...(x.since?{note:"Since "+new Date(x.since+"T12:00").toLocaleDateString([],{month:"short",day:"numeric"})}:{})}),cut=dopen?D:D.slice(0,7);$("dy").firstChild.textContent=all?"What they made each day":"What it made each day";
 const bots=L.map((t,i)=>i).filter(i=>!L[i].hold),at=(i,d)=>R[i].days.find(x=>x.day==d),first=d=>({t:label(d),...(d==now?{note:"So far"}:{})});
 if(all){const sum=d=>bots.reduce((a,i)=>a+(at(i,d)?.made||0),0),few=bots.length>1;table($("dl"),["Day",...L.map(t=>t.name),...(few?["Bots together"]:[])],cut.map(d=>[first(d),...L.map((t,i)=>{const x=at(i,d);return x?made(x):""}),...(few?[{t:chg(sum(d)),c:tone(sum(d))}]:[])]),"Nothing saved yet. Start a test to begin.");
  $("ds").textContent=D.length?"Each day runs from midnight to midnight, so coins count at night and on weekends."+(few&&L.some(t=>t.hold)?" Bots together leaves out buy and hold SPY, since that's only for comparing.":""):""}
 else{const d=R[0]?.days||[];table($("dl"),["Day","Made","Ended at","Since the start"],cut.map(k=>{const x=at(0,k);return[first(k),made(x),usd(x.end),{t:chg(x.total),c:tone(x.total)}]}),"Nothing saved yet. Start the bot to begin.");
  const F=d.filter(x=>x.day!=now),up=F.filter(x=>x.made>=.005).length,dn=F.filter(x=>x.made<=-.005).length,best=F.reduce((a,x)=>!a||x.made>a.made?x:a,null),worst=F.reduce((a,x)=>!a||x.made<a.made?x:a,null);
  $("ds").textContent=!d.length?"":(F.length>1?"Up "+count(up,"day")+", down "+count(dn,"day")+". Best: "+chg(best.made)+" on "+day(best.day)+". Worst: "+chg(worst.made)+" on "+day(worst.day)+". ":"")+"Each day runs from midnight to midnight, so coins count at night and on weekends."}
 const B=[];if(D.length>7){const m=el("button",dopen?"Show fewer":"Show all "+D.length+" days","link");m.onclick=()=>{dopen=!dopen;loadDaily()};B.push(m)}if(D.length){const k=el("button","Download for a spreadsheet","quiet small");k.onclick=()=>dailyFile(L,R);B.push(k)}$("dz").replaceChildren(...B)}
function dailyFile(L,R){const q=x=>'"'+String(x??"").replace(/"/g,'""').replace(/^([=+@-])(?![\d.])/,"'$1")+'"',rows=[["PRACTICE ONLY: fake money"],["Test","Day","Made","Percent","Ended at","Since the start","Covers since"],...L.flatMap((t,i)=>[...R[i].days].reverse().map(x=>[t.name,x.day,x.made.toFixed(2),x.percent.toFixed(2),x.end.toFixed(2),x.total.toFixed(2),x.since||""]))],a=el("a");
 a.href=URL.createObjectURL(new Blob(["\ufeff"+rows.map(r=>r.map(q).join(",")).join("\r\n")],{type:"text/csv"}));a.download="practice-daily-results.csv";a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000)}
async function loadRecap(){loadDaily();const q=++rseq;rat=Date.now();const L=all?live():tests.filter(t=>t.id==sel);if(!$("rb").childNodes.length)$("rb").append(el("p","Loading.","soft"));
 const R=await Promise.all(L.map(async t=>{try{const d=await call("/api/recap"+(rday?"?day="+rday:""),null,t.id);Object.assign(names,d.names||{});return d}catch(e){return{error:e.message,days:[]}}}));if(q!=rseq)return;
 const D=[...new Set(R.flatMap(d=>d.days))].sort().reverse(),live0=R.find(d=>d.so_far)?.day;$("rl").hidden=!D.length;$("rd").replaceChildren(...D.map((x,i)=>{const o=el("option",new Date(x+"T12:00").toLocaleDateString([],{weekday:"long",month:"short",day:"numeric"})+(x==live0?" (so far)":""));o.value=x;return o}));$("rd").value=rday||D[0]||"";
 $("rb").replaceChildren(...L.map((t,i)=>recapCard(t,R[i])))}
$("rd").onchange=()=>{rday=$("rd").selectedIndex==0?"":$("rd").value;loadRecap()};
setInterval(()=>{if(tab=="recap"&&!creating&&beat&&Date.now()-rat>60000)loadRecap()},5000);
let xyear="",xat=0,xseq=0,xopen=new Set();
function taxCard(t,d){const c=el("div",null,"rp wide"),p=(x,k)=>c.append(el("p",x,k));c.append(el("h3",t.name+(t.ended?" (ended)":"")));if(d.error){p(d.error,"soft");return c}
 if(d.note)p(d.note,"warn");const hold=d.holding==null||flat(d.holding)?"":"What it still holds is "+(d.holding>0?"up ":"down ")+usd(Math.abs(d.holding))+". That isn't taxed until it's sold.";
 if(!d.sales.length){p("Nothing sold in "+d.year+", so there would be no tax on sales.");if(hold)p(hold,"soft");return c}
 const net=d.short+d.long,g=el("div",null,"xl"),row=(a,b,k,z)=>g.append(el("span",a,z),el("span",b,[k,z].filter(Boolean).join(" ")));
 row("Profit from what it sold",chg(d.profit),tone(d.profit));if(!flat(d.postponed))row("Losses that don't count yet (30-day rule)",usd(d.postponed));
 row("Taxable, held a year or less",chg(d.short),tone(d.short));if(!flat(d.long))row("Taxable, held over a year",chg(d.long),tone(d.long));
 row("Estimated tax",usd(d.tax),"","tot");row("Profit left after tax",chg(d.profit-d.tax),tone(d.profit-d.tax),"tot");c.append(g);
 if(net<-.005)p("No tax, because its taxable result is a loss. With real money, up to $3,000 of a loss can lower your other income each year, and the rest carries forward.");
 if(!flat(d.postponed))p("It sold a stock at a loss and bought the same one within 30 days. That loss moves into the cost of the new shares, so it counts when those are sold.","soft");
 if(d.unknown)p(d.unknown+(d.unknown==1?" sale is":" sales are")+" left out, because there's no record of what was paid.","warn");if(hold)p(hold,"soft");
 const G=[];d.sales.forEach(s=>{const o=G.find(x=>x.order==s.order&&x.long==s.long&&(x.cost==null)==(s.cost==null));if(!o)G.push({...s});else{for(const k of ["qty","proceeds","cost","gain","postponed"])o[k]+=s[k];if(o.bought!=s.bought)o.bought="many"}});
 const box=el("div",null,"scroll"),more=xopen.has(t.id);table(box,["Sold","What","Bought","Sold for","Cost","Taxable"],(more?G:G.slice(0,6)).map(s=>{const w=el("div"),n=names[s.symbol.replace("/","")];w.append(symbol(s.symbol,t.id));if(n)w.append(el("div",n,"sub"));
  const x=el("div");x.append(el("span",s.gain==null?"Not known":chg(s.gain),s.gain==null?"soft":tone(s.gain)));if(!flat(s.postponed))x.append(el("div",usd(s.postponed)+" postponed","sub"));return[day(s.sold),w,s.bought=="many"?"Several days":s.bought?day(s.bought):"Not known",usd(s.proceeds),s.cost==null?"Not known":usd(s.cost),x]}),"");c.append(box);
 const B=el("div",null,"btns");B.style.marginTop="10px";if(G.length>6){const m=el("button",more?"Show fewer":"Show all "+G.length+" sales","link");m.onclick=()=>{more?xopen.delete(t.id):xopen.add(t.id);loadTaxes()};B.append(m)}
 const k=el("button","Download for a spreadsheet","quiet small");k.onclick=()=>taxFile(t,d);B.append(k);c.append(B);return c}
function taxFile(t,d){const q=x=>'"'+String(x??"").replace(/"/g,'""').replace(/^([=+@-])(?![\d.])/,"'$1")+'"',m=x=>x==null?"":x.toFixed(2),R=[["PRACTICE ONLY: fake money, not a tax record"],["Test",t.name,"Year",d.year],[],["What","Amount","Bought","Sold","Sold for","Cost","Code","Loss postponed","Taxable gain or loss","Held"],...d.sales.map(s=>[s.symbol,+s.qty.toFixed(9),s.bought||"Not known",s.sold,m(s.proceeds),m(s.cost),flat(s.postponed)?"":"W",m(s.postponed),m(s.gain),s.long?"Over a year":"A year or less"])];
 const a=el("a");a.href=URL.createObjectURL(new Blob(["\ufeff"+R.map(r=>r.map(q).join(",")).join("\r\n")],{type:"text/csv"}));a.download="practice-taxes-"+d.year+"-"+(t.name.replace(/[^\w]+/g,"-").replace(/^-+|-+$/g,"")||"test")+".csv";a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000)}
async function loadTaxes(){const q=++xseq;xat=Date.now();const L=all?tests.filter(t=>!t.ended||t.count):tests.filter(t=>t.id==sel);if(!$("xb").childNodes.length)$("xb").append(el("p","Loading.","soft"));
 const R=await Promise.all(L.map(async t=>{try{const d=await call("/api/taxes"+(xyear?"?year="+xyear:""),null,t.id);Object.assign(names,d.names||{});return d}catch(e){return{error:e.message}}}));if(q!=xseq)return;
 const Y=[...new Set(R.flatMap(d=>d.years||[]))].sort((a,b)=>b-a),r=R.find(d=>d.rates)?.rates;$("xy").replaceChildren(...Y.map(y=>{const o=el("option",y);o.value=y;return o}));$("xy").value=xyear||Y[0]||"";
 if(r){if(!$("xf").contains(document.activeElement)&&!$("xf").dataset.edit){$("x1").value=r.short;$("x2").value=r.long;$("x3").value=r.state}if(!$("xm").dataset.ok)$("xm").textContent=r.yours?"":"These rates are only an example until you save your own. Your bracket depends on your total income."}
 $("xb").replaceChildren(...L.flatMap((t,i)=>t.ended&&!(R[i].sales||[]).length?[]:[taxCard(t,R[i])]));
 $("xn").replaceChildren(el("p","Each test is worked out on its own, as if it were your only account. The oldest shares count as sold first. Selling something held a year or less is taxed at your normal bracket."),...(R.some(d=>d.coins)?[el("p","The 30-day rule doesn't cover coins as of December 2026. Congress is considering a change that could reach back to sales after September 14, 2026.")]:[]),el("p","This leaves out dividends, which paper trading doesn't pay, and extra taxes on high incomes. With real money, use your broker's tax forms and check with a tax professional."))}
$("xy").onchange=()=>{xyear=$("xy").selectedIndex==0?"":$("xy").value;loadTaxes()};$("xf").oninput=()=>{$("xf").dataset.edit=1;$("xm").textContent="";$("xm").dataset.ok=1};
$("xf").onsubmit=async e=>{e.preventDefault();try{await call("/api/taxrates",{short:$("x1").value,long:$("x2").value,state:$("x3").value});delete $("xf").dataset.edit;$("xm").dataset.ok=1;$("xm").textContent="Saved.";loadTaxes()}catch(x){$("xm").dataset.ok=1;$("xm").textContent=x.message}};
setInterval(()=>{if(tab=="taxes"&&!creating&&beat&&Date.now()-xat>60000)loadTaxes()},5000);
function taxReset(){xyear="";$("xb").replaceChildren();if(tab=="taxes")loadTaxes()}
function recapReset(){taxReset();rday="";$("rb").replaceChildren();$("dl").replaceChildren();$("dz").replaceChildren();$("ds").textContent="";dopen=false;if(tab=="recap")loadRecap()}
$("back").onclick=()=>{if(keepEdits())return;edited(false);openMenu(false);tab="overview";chooseAll();scrollTo(0,0);$("sw").focus({preventScroll:true})};
function chooseAll(){if(keepEdits())return;edited(false);all=true;creating=false;again=null;say();pills();show();shine();load();recapReset()}
function choose(id){if(id==sel&&!creating&&!all)return;if(id!=sel&&keepEdits())return;creating=all=false;again=null;if(id!=sel){sel=id;memo(id);connected=null;connecting=false;allTrades=false;edited(false);$("rm").textContent=$("em").textContent="";iat=0;for(const i of ["ig","is","it"])$(i).replaceChildren();
 document.querySelectorAll("[data-panel=overview],[data-panel=rules],[data-panel=insights]").forEach(p=>p.hidden=true)}say();buttons();pills();own();show();shine();load();recapReset()}
function runAgain(id){if(keepEdits())return;edited(false);again=id;creating=true;say();pills();show();scrollTo(0,0);$("nk").focus()}
function own(){const t=mine();if(t){$("hbox").hidden=t.hold||t.count>0;$("mh").textContent=t.name;if(document.activeElement!=$("rn"))$("rn").value=t.name}}
let menu=false;
function openMenu(x,focus){menu=x;$("pills").hidden=!x;$("sw").setAttribute("aria-expanded",x);if(x)($("pills").querySelector("[aria-current]")||$("pills").firstChild)?.focus();else if(focus)$("sw").focus()}
function gain(t){if(t.start==null||t.end==null)return null;const x=t.end-t.start;return el("span",pct(x/t.start*100),tone(x)||"soft")}
function dotOf(t){return el("span",null,"dt"+(t.running?(t.ok?" on":" warn"):""))}
function pills(){const L=live();$("bar").hidden=!L.length;if(!L.length)return;const had=menu?document.activeElement?.dataset?.id:null,word=t=>t.running?(t.ok?"Running":"Not getting through"):"Stopped";
 const t=mine(),label=creating?"Choose a test":all?"All tests":t?t.name:"Choose a test",g=!creating&&!all&&t?gain(t):null;$("sw").replaceChildren(...(!creating&&!all&&t?[dotOf(t)]:[]),el("span",label,"nm"),...(g?[g]:[]));$("sw").setAttribute("aria-label","Switch test. Showing "+label);
 const items=L.map(t=>{const b=el("button"),n=el("span",null,"nm");n.append(el("span",t.name),el("div",word(t),"sub"));b.dataset.id=t.id;b.append(dotOf(t),n,gain(t)||el("span"));if(t.id==sel&&!creating&&!all)b.setAttribute("aria-current","true");b.onclick=()=>{openMenu(false,true);choose(t.id)};return b});
 if(L.length>1){const a=el("button"),n=el("span",null,"nm"),on=L.filter(t=>t.running).length;n.append(el("span","All tests"),el("div",on+" of "+L.length+" running","sub"));a.id="all-tests";a.dataset.id="*";a.append(el("span"),n,el("span"));if(all&&!creating)a.setAttribute("aria-current","true");a.onclick=()=>{openMenu(false,true);chooseAll()};items.unshift(a)}
 const top=$("pills").scrollTop;$("pills").replaceChildren(...items);$("pills").scrollTop=top;if(had)items.find(b=>b.dataset.id==had)?.focus({preventScroll:true})}
$("sw").onclick=()=>openMenu(!menu);document.addEventListener("pointerdown",e=>{if(menu&&!$("bar").contains(e.target))openMenu(false)});
$("bar").onkeydown=e=>{if(!menu)return;const B=[...$("pills").children],i=B.indexOf(document.activeElement),m={ArrowDown:i+1,ArrowUp:i-1,Home:0,End:B.length-1}[e.key];if(e.key=="Escape"){e.preventDefault();openMenu(false,true)}else if(e.key=="Tab")openMenu(false);else if(m!=null){e.preventDefault();B[Math.max(0,Math.min(B.length-1,m))].focus()}};
$("add-test").onclick=()=>{openMenu(false);if(keepEdits())return;edited(false);creating=true;again=null;if(!$("new").hidden)wizOpen();say();pills();show();$("nn").focus()};
$("res").onclick=()=>document.querySelector("[data-tab="+lastResult+"]").click();
document.querySelectorAll("[data-tab]").forEach(b=>b.onclick=()=>{tab=b.dataset.tab;if(creating){creating=false;again=null;pills()}say();show();scrollTo(0,0);if(tab=="overview"&&!all)load();if(tab=="insights"&&!all)loadInsights();if(tab=="recap")loadRecap();if(tab=="market")loadMarket();if(tab=="taxes")loadTaxes()});
function table(box,heads,rows,empty){box.replaceChildren();if(!rows.length){box.append(el("p",empty,"soft"));return}
 const t=el("table"),h=t.insertRow();heads.forEach(x=>h.append(el("th",x)));
 rows.forEach(r=>{const w=t.insertRow();r.forEach(x=>{const c=w.insertCell();if(x instanceof Node){c.append(x);return}if(x.graph)c.append(x.t.slice(0,-x.graph.length),symbol(x.graph));else c.textContent=x.t??x;if(x.note)c.append(el("div",x.note,"sub"));c.className=(x.c||"")+(x.wrap||x.note?"":" n")})});box.append(t)}
const symbol=(s,id)=>{const b=el("button",s,"sym");b.title="Show graph";b.onclick=()=>graph(s,id||sel);return b};
function tradeTable(box,list,empty,plain){table(box,["When","Trade","Price","Amount","Why"],list.map(t=>[when(t.time),
 {t:(t.side=="buy"?"Bought ":"Sold ")+t.symbol,note:names[t.symbol.replace("/","")],graph:plain?"":t.symbol},t.price?price(+t.price):"",+(+t.shares).toFixed(6),
 {t:(t.status=="filled"?"":"Order "+t.status+". ")+t.reason[0].toUpperCase()+t.reason.slice(1),wrap:1}]),empty)}
function paintHeld(d,r,id){const f=document.activeElement?.dataset?.k;$("pos").replaceChildren(...(d.positions.length?split(d.positions,p=>holding(p,r),id,()=>paintHeld(d,r,id)):[el("p","Nothing yet. The bot's buys will show up here.","soft")]));if(f)[...$("pos").querySelectorAll("button,summary")].find(b=>b.dataset.k==f)?.focus({preventScroll:true})}
function paintTrades(){tradeTable($("tr"),allTrades?trades:trades.slice(0,FIRST),running?"No trades yet.":"No trades yet. Start the bot to begin.");
 $("more").hidden=trades.length<=FIRST;$("more").textContent=allTrades?"Show fewer":"Show "+(trades.length-FIRST)+" more trade"+(trades.length-FIRST==1?"":"s");$("more").className="link more"+(allTrades?" up2":"");$("more").setAttribute("aria-expanded",allTrades)}
$("more").onclick=()=>{allTrades=!allTrades;paintTrades()};
const never=r=>r.sell_if_down_percent>=100&&r.sell_if_up_percent>=1000;
const full=p=>p.coin&&p.symbol.endsWith("USD")&&!p.symbol.includes("/")?p.symbol.slice(0,-3)+"/USD":p.symbol;
const total=P=>{const c=P.filter(p=>p.coin).length,s=P.length-c,w=(n,x)=>n+" "+x+(n==1?"":"s");return[s&&w(s,"stock"),c&&w(c,"coin")].filter(Boolean).join(" and ")+", worth "+usd(P.reduce((a,p)=>a+p.value,0))};
const FIRST=5,longer=new Set();
function moreButton(text,open,f){const b=el("button",open?"Show fewer":text,"link more"+(open?" up2":""));b.setAttribute("aria-expanded",open);b.onclick=f;return b}
function split(P,row,key,again){const G=[["Stocks",P.filter(p=>!p.coin)],["Coins",P.filter(p=>p.coin)]].filter(([,g])=>g.length);return G.map(([n,g])=>{const b=el("div",null,"grp");if(G.length>1)b.append(el("h4",n,"gh"));const k=key+n,open=longer.has(k);b.append(...(open?g:g.slice(0,FIRST)).map(row));if(g.length>FIRST){const m=moreButton("Show "+(g.length-FIRST)+" more "+n.toLowerCase().slice(0,g.length-FIRST==1?-1:undefined),open,()=>{open?longer.delete(k):longer.add(k);again()});m.dataset.k="m"+k;b.append(m)}return b})}
let buying=null;const heldNow=new Set();
function againButton(s){const b=el("button","Buy again","quiet small");b.setAttribute("aria-label","Buy "+s+" again");b.onclick=()=>openBuy(s);return b}
function openBuy(s,kind){buying={s,id:sel,kind};const T=buyers();$("bw").hidden=!kind;$("bx").replaceChildren(...T.map(t=>{const o=el("option",t.name);o.value=t.id;o.selected=t.id==sel;return o}));const amt=()=>{const t=T.find(t=>t.id==(kind?$("bx").value:sel));if(t?.rules)$("ba").value=t.rules.weekly_buy_dollars};$("bx").onchange=amt;$("bt").textContent=kind?"Buy "+s:s?"Buy "+s+" again":"Buy a stock or coin";$("bk").hidden=!!s;$("bs").required=!s;$("bs").value="";$("bi").textContent="Buys once, at the current price. The bot then watches it for your up, down, and total loss rules. It won't sell it just because its trend turns down.";amt();$("be").hidden=true;$("bg").disabled=false;$("bg").textContent="Buy";$("bd").showModal();if(s)$("ba").select();else $("bs").focus()}
$("bn").onclick=()=>openBuy("");$("by").onchange=()=>{$("bs").placeholder=$("by").value=="coin"?"BTC":"AAPL"};
$("bc").onclick=()=>$("bd").close();
$("bf").onsubmit=async e=>{e.preventDefault();const b=buying;$("bg").disabled=true;$("bg").textContent="Buying";$("be").hidden=true;try{await call("/api/buy",b.s?{symbol:b.s,kind:b.kind,dollars:$("ba").value}:{symbol:$("bs").value,kind:$("by").value,dollars:$("ba").value},b.kind?$("bx").value:b.id);$("bd").close();if(b.kind)$("mi").textContent="Bought "+b.s+". It shows on Overview.";iat=0;await load();if(tab=="insights")loadInsights()}catch(x){$("be").textContent=x.message;$("be").hidden=false}$("bg").disabled=false;$("bg").textContent="Buy"};
function soldList(d){heldNow.clear();d.positions.forEach(p=>heldNow.add(full(p)));const seen=new Set(),L=[];if(!never(d.rules))for(const t of d.trades)if(t.side=="sell"&&t.status=="filled"&&!seen.has(t.symbol)){seen.add(t.symbol);if(!heldNow.has(t.symbol))L.push(t)}
 $("sb").hidden=!L.length;$("sl").replaceChildren(...L.slice(0,FIRST).map(t=>{const e=el("div",null,"item"),l=el("div"),n=names[t.symbol.replace("/","")];l.append(symbol(t.symbol));if(n)l.append(el("div",n,"sub"));l.append(el("div","Sold at "+price(+t.price)+", "+when(t.time),"sub"));e.append(l,againButton(t.symbol));return e}))}
const togetherText=d=>{const g=d.together;return g&&g.percent>=50?g.symbols.length+" of "+d.holding+" holdings move together: "+Math.round(g.percent)+"% of what you hold.":""};
let iat=0;
async function loadInsights(){const id=sel;if(!id||all)return;iat=Date.now();try{const d=await call("/api/insights",null,id);if(id!=sel)return;Object.assign(names,d.names);
  $("ig").replaceChildren(...(d.groups.length?d.groups.filter(g=>g.symbols.length>1||d.groups.length==1).map(g=>{const b=el("div",null,"gr"),h=el("div",null,"hd"),k=el("div",null,"bar"),i=el("i"),y=el("div",null,"sy");h.append(el("b",g.symbols.length==1?"One holding":g.symbols.length+" that move together"),el("span",usd(g.value)+", "+Math.round(g.percent)+"%"));i.style.width=g.percent+"%";k.append(i);
   y.append(...g.symbols.map(s=>{const w=el("span"),n=names[s.replace("/","")];w.append(symbol(s));if(n)w.append(" "+n);return w}));b.append(h,k,y);return b}):[el("p","Nothing held yet.","soft")]));
  const one=d.groups.filter(g=>g.symbols.length==1);if(one.length&&d.groups.length>1){const b=el("div",null,"gr"),h=el("div",null,"hd"),y=el("div",null,"sy");h.append(el("b",one.length+" on "+(one.length==1?"its":"their")+" own"),el("span",usd(one.reduce((a,g)=>a+g.value,0))+", "+Math.round(one.reduce((a,g)=>a+g.percent,0))+"%"));y.append(...one.map(g=>symbol(g.symbols[0])));b.append(h,y);$("ig").append(b)}
  const A=d.after.filter(a=>a.later!=null),W=A.filter(a=>/^up |dropped /.test(a.reason)),up=W.filter(a=>a.percent>0).length,m=W.reduce((a,x)=>a+x.dollars,0);
  $("is").textContent=!d.after.length?"Nothing sold yet.":!W.length?"No sales at a gain yet.":up+" of "+W.length+(W.length==1?" winner":" winners")+" it sold kept climbing. The average change afterward was "+pct(W.reduce((a,x)=>a+x.percent,0)/W.length)+". Holding on would have "+(flat(m)?"made about the same":m>0?"made about "+usd(m)+" more":"made about "+usd(-m)+" less")+".";
  table($("it"),["Sold","When","Sold at","Price since","Change","Why",""],d.after.map((a,i)=>[{t:a.symbol,note:names[a.symbol.replace("/","")],graph:a.symbol},when(a.time),price(a.price),a.later==null?"Not known yet":{t:price(a.later),note:a.done?"14 days later":"Latest"},a.later==null?"":{t:pct(a.percent),c:a.percent>.05?"up":a.percent<-.05?"down":""},{t:a.reason[0].toUpperCase()+a.reason.slice(1),wrap:1},heldNow.has(a.symbol)||never(rules)||d.after.findIndex(x=>x.symbol==a.symbol)<i?"":againButton(a.symbol)]),"")
 }catch(e){iat=0;$("ig").replaceChildren(el("p",e.message,"soft"))}}
const waitText=r=>r.auto_wait_days?"The bot will leave it alone for "+r.auto_wait_days+(r.auto_wait_days==1?" day.":" days."):"The bot may buy it again at its next scan.";
const selling=new Set();
function sellButton(p,r,id){const s=full(p),k=id+s,b=el("button",selling.has(k)?"Selling":"Sell","stop small");b.disabled=selling.has(k);b.dataset.k="x"+k;b.setAttribute("aria-label","Sell all "+s);
 b.onclick=async()=>{const t=tests.find(x=>x.id==id);if(!confirm("Sell all your "+s+" in "+(t?t.name:"this test")+"?\n\n"+held(p)+", worth about "+usd(p.value)+" ("+chg(p.gain)+").\n\n"+(r.auto_pick?waitText(r):"The bot may buy it again next week if it's still on your list.")))return;
  selling.add(k);b.disabled=true;b.textContent="Selling";await act("/api/sell",{symbol:s},id);selling.delete(k);if(all)cards();else load()};return b}
const held=p=>{const n=p.qty.toLocaleString("en-US",{maximumFractionDigits:p.qty<1?8:4});return n+" "+(p.coin?full(p).split("/")[0]:p.qty==1?"share":"shares")};
const floorOf=(p,r)=>p.high?Math.max(p.high*(1-r.trail_percent/100),p.bought*(1-r.sell_if_down_percent/100)):null;
function track(p,r){if(p.high){const f=floorOf(p,r),h=Math.max(p.high,p.now),k=el("div",null,"track follow"),i=el("i");i.style.left=Math.min(100,Math.max(0,(p.now-f)/(h-f)*100))+"%";k.append(i);k.title="Following it up. High "+price(h)+". Sells at "+price(f);return k}
 const dn=r.sell_if_down_percent,up=r.sell_if_up_percent,k=el("div",null,"track"),i=el("i");k.style.setProperty("--zero",dn/(dn+up)*100+"%");i.style.left=Math.min(100,Math.max(0,(p.percent+dn)/(dn+up)*100))+"%";k.append(i);
 k.title="Bought at "+price(p.bought)+", now "+price(p.now)+". Sells at "+price(p.bought*(1-dn/100))+" or "+price(p.bought*(1+up/100));return k}
function versus(v,start,spy,cost,lim){const o=[],row=(a,b,c)=>{o.push(el("span",a),el("span",b,c||""))};if(v==null||start==null)return o;const mine=(v-start)/start*100;
 if(spy==null)row("Same money in SPY","Starts when the market opens");else{row("Same money in SPY",usd(start*(1+spy/100))+" ("+pct(spy)+")");const g=mine-spy;row("Compared with SPY",Math.abs(g)<.05?"About even":Math.abs(g).toFixed(1)+" points "+(g>0?"ahead":"behind"),Math.abs(g)<.05?"":g>0?"up":"down")}
 if(cost>=.01)row("After estimated costs",usd(v-cost)+" (about "+usd(cost)+" in costs)");if(lim)row("Total loss limit","Stops at "+usd(start*(1-lim/100)));return o}
function spyLine(v,start,spy){if(v==null||start==null||spy==null||mine()?.hold)return[];const g=(v-start)/start*100-spy;return[el("span",Math.abs(g)<.05?"About even with SPY":Math.abs(g).toFixed(1)+" points "+(g>0?"ahead of":"behind")+" SPY","soft")]}
const openRows=new Set(),keepOpen=(d,k)=>{d.open=openRows.has(k);d.ontoggle=()=>{if(d.isConnected)d.open?openRows.add(k):openRows.delete(k)};d.firstChild.dataset.k="o"+k;return d};
const boards={};
async function loadAll(){const L=live();await Promise.all(L.map(async t=>{try{boards[t.id]=await call("/api/status",null,t.id);boards[t.id].error=null;Object.assign(names,boards[t.id].names)}catch(e){boards[t.id]={...boards[t.id],error:e.message}}}));cards()}
function cards(){if(!all)return;const f=document.activeElement,key=f&&$("cards").contains(f)?f.dataset.k:null;$("cards").replaceChildren(...live().map(t=>{
 const d=boards[t.id],c=el("section",null,"tc"),h=el("div",null,"head"),l=el("div"),nm=el("button",t.name,"sym"),b=el("button",t.stopping?"Stopping":t.running?"Stop":"Start","quiet small calm");
 nm.title="Open this test";nm.dataset.k="n"+t.id;nm.onclick=()=>{choose(t.id);scrollTo(0,0)};l.append(nm,el("div",t.running?(!t.ok?"Not getting through":t.selling?"Selling everything":t.paused?"Paused until tomorrow":t.no_buying?"Running, buying paused":"Running"):t.connecting?"Connecting":t.stopped=="loss"?"Stopped by the total loss limit":t.stopped=="sold"?"Sold everything and stopped":"Stopped","st "+(t.running?(t.ok?"on":"warn"):"off")));
 b.disabled=t.stopping||!t.connected;b.dataset.k="b"+t.id;b.setAttribute("aria-label",b.textContent+" "+t.name);b.onclick=()=>{if(t.running)return stopChoices(tests.find(x=>x.id==t.id));b.disabled=true;act("/api/start",{},t.id).then(ok=>{if(!ok)b.disabled=false})};h.append(l,b);c.append(h);
 const v=d?.equity??t.end;c.append(el("div",v==null?"":usd(v),"big"));
 if(v!=null&&t.start!=null){const x=v-t.start;c.append(el("div",flat(x)?"Level since "+day(t.from):chg(x)+" ("+pct(x/t.start*100)+") since "+day(t.from),tone(x)))}
 if(!t.hold)c.append(...spyLine(v,t.start,d?.spy??t.spy));
 if(d?.error)c.append(el("p",d.error,"soft"));
 if(!d||(!d.connected&&!d.error)){if(d&&!t.connecting){const k=el("button","Enter keys","quiet small");k.style.marginTop="12px";k.onclick=()=>choose(t.id);c.append(k)}return c}
 if(!d.connected)return c;
 if(d.doing?.length)c.append(el("p",d.doing.at(-1),"now"));
 const x=el("details",null,"extra");x.append(el("summary",d.positions.length?total(d.positions):"Holding nothing yet"),...split(d.positions,p=>holding(p,d.rules,t.id),t.id,cards));
 if(d.trades.length)x.append(el("h4","Latest trades","gh"));
 d.trades.slice(0,3).forEach(x2=>{const m=el("div",null,"line");m.append(el("span",(x2.side=="buy"?"Bought ":"Sold ")+x2.symbol+(x2.price?" at "+price(+x2.price):"")),el("span",when(x2.time),"soft"));x.append(m)});c.append(keepOpen(x,"card"+t.id));
 return c}));if(key)[...$("cards").querySelectorAll("button,summary")].find(b=>b.dataset.k==key)?.focus()}
function holding(p,r,id=sel){const box=el("details",null,"hold"),s=full(p),dn=r.sell_if_down_percent,up=r.sell_if_up_percent,top=el("summary"),a=el("div"),z=el("div",null,"end"),m=el("div",null,"mid"),e=el("div",null,"ends"),sy=symbol(s,id);sy.dataset.k="s"+id+p.symbol;
 a.append(sy,el("div",names[p.symbol.replace("/","")]||"","sub"));z.append(el("div",usd(p.value)),el("div",pct(p.percent),"amt "+tone(p.gain)));top.append(a,z);
 m.append(el("div",held(p)+". Bought at "+price(p.bought)+(p.now?", now "+price(p.now):"")+". "+(flat(p.gain)?"Level.":(p.gain>0?"Up ":"Down ")+usd(Math.abs(p.gain))+"."),"sub"));
 if(never(r))m.append(el("div","Held for good. The bot won't sell it.","sub"));else{
  if(p.high)e.append(el("span","Following. Sells at "+price(floorOf(p,r))),el("span","High "+price(Math.max(p.high,p.now))));else e.append(el("span","Sells at "+price(p.bought*(1-dn/100))),el("span",(r.trail_percent?"Starts following at ":"Sells at ")+price(p.bought*(1+up/100))));
  m.append(track(p,r),e);if(p.stop)m.append(el("div","Hard stop set at Alpaca: "+price(p.stop),"sub"));const w=el("div",null,"sellrow");w.append(sellButton(p,r,id));m.append(w)}
 box.append(top,m);return keepOpen(box,id+p.symbol)}
async function act(path,body,id=sel){try{await call(path,body,id);say();await pulse();await load();return true}catch(x){failed=false;say(x.message)}}
let failed=false;
async function load(){if(all)return loadAll();try{const id=sel;if(!id)return;const d=await call("/api/status",null,id);if(id!=sel||all)return;connected=d.connected;connecting=!!d.connecting;if(!connected){show();return}
 Object.assign(names,d.names);const r=rules=d.rules;board=d;if(failed){failed=false;say()}
 $("eq").textContent=usd(d.equity);$("today").textContent=flat(d.today)?"No change today":chg(d.today)+" today";$("today").className=tone(d.today);
 $("since").textContent=d.since?(flat(d.since.change)?", level":", "+chg(d.since.change)+" ("+pct(d.since.change/d.since.start*100)+")")+" since "+day(d.since.date):"";$("since").className=d.since?tone(d.since.change):"";
 doingBox(d,mine());$("vx").replaceChildren(...(d.since?spyLine(d.equity,d.since.start,d.spy):[]));$("vs").replaceChildren(...(d.since?versus(d.equity,d.since.start,d.spy,mine()?.costs,r.total_loss_percent):[]));valueGraph(id);
 $("state").textContent=d.market_open?"The stock market is open.":"The stock market is closed until "+new Date(d.next_open).toLocaleString([],{weekday:"long",month:"short",day:"numeric",hour:"numeric",minute:"2-digit"})+". Coins trade any time.";
 $("hs").textContent=d.positions.length?total(d.positions):"";{const t=togetherText(d);$("tg").replaceChildren();if(t){const b=el("button","See which","link");b.onclick=()=>document.querySelector("[data-tab=insights]").click();$("tg").append(t+" ",b)}}if(tab=="insights"&&Date.now()-iat>60000)loadInsights();paintHeld(d,r,id);
 $("bn").hidden=never(r);trades=d.trades;paintTrades();soldList(d);
 $("log").replaceChildren(...d.log.map(x=>{const e=el("div");e.append(el("span",when(x.slice(0,19))),el("div",x.slice(19).trim()));e.lastChild.style.cssText="display:block;padding:0;border:0";return e}));
 $("mbot").checked=r.auto_pick&&!r.also_mine;$("mboth").checked=r.auto_pick&&r.also_mine;$("mme").checked=!r.auto_pick;$("list").hidden=r.auto_pick&&!r.also_mine;
 if(!dirty)fill();vis();orig();warn();
 $("syms").replaceChildren(...r.symbols.map(x=>{const e=el("div",null,"item"),l=el("div"),n=names[x.replace("/","")],k=el("button","Remove","quiet small");l.append(symbol(x));if(n)l.append(el("div",n,"sub"));k.setAttribute("aria-label","Remove "+x);k.onclick=()=>act("/api/remove",{symbol:x});e.append(l,k);return e}));
 if(!r.symbols.length)$("syms").append(el("p","Nothing yet. Add a stock or coin below.","soft"));
 $("rules").textContent=never(r)&&!r.auto_pick?"It buys "+usd(r.weekly_buy_dollars)+" of "+r.symbols.join(", ")+" once and holds it. It never sells.":(r.auto_pick&&r.strategy=="dip"?`Every 15 minutes while the market is open, it scans the 100 busiest US stocks. It buys ${usd(r.weekly_buy_dollars)} of the ones that are down ${r.dip_percent}% or more today but still above their 50-day average, biggest drop first.${riskText(r)} It sells anything it has held for ${r.hold_days} trading days. ${r.auto_wait_days?"After selling something, it leaves it alone for "+r.auto_wait_days+(r.auto_wait_days==1?" day.":" days."):"After selling something, it can buy it again at the next scan."}${r.also_mine&&r.symbols.length?" It also buys "+usd(r.weekly_buy_dollars)+" of each thing on your list once a week: "+r.symbols.join(", ")+".":""}`:r.auto_pick?`Every hour it scans the 100 busiest US stocks (while the market is open) and Alpaca's coins. It buys ${usd(r.weekly_buy_dollars)} of the ones that rose most over the last 20 days, and sells when that trend turns down.${riskText(r)} After selling something, ${r.auto_wait_days?"it leaves it alone for "+r.auto_wait_days+(r.auto_wait_days==1?" day":" days"):"it can buy it again at the next scan"}.${r.also_mine&&r.symbols.length?" It also buys "+usd(r.weekly_buy_dollars)+" of each thing on your list once a week: "+r.symbols.join(", ")+".":""}`:`It buys ${usd(r.weekly_buy_dollars)} of each stock or coin on your list once a week.`)+(r.trail_percent?` It sells anything that is down ${r.sell_if_down_percent}%. Once something is up ${r.sell_if_up_percent}%, it keeps it while it climbs and sells when it drops ${r.trail_percent}% from its high.`:` It also sells anything that is up ${r.sell_if_up_percent}% or down ${r.sell_if_down_percent}%.`);
 show()}catch(e){failed=true;say(e instanceof TypeError?VIEW?"Can't reach your computer.":"The app isn't running. Open it again.":e.message)}}
const stratName=r=>r.strategy=="dip"?"Buy the dip":"Momentum",isDip=r=>r.auto_pick&&r.strategy=="dip";const riskName=r=>r.risk_level[0].toUpperCase()+r.risk_level.slice(1),riskText=r=>({safe:" At the Safe level it buys only the calmest third of those stocks and large funds like SPY, and no coins.",moderate:" At the Moderate level it buys only the middle third of those stocks by risk"+(r.strategy=="dip"?".":", and at most one coin.")}[r.risk_level]||"");
function fill(){for(const i of $("rf").querySelectorAll("input,select"))if(i.type=="checkbox")i.checked=!!rules[i.name];else i.value=rules[i.name];vis();edited(false)}
const STRATS=__STRATS__,stratSel=document.querySelector("#rf [name=strategy]");
function vis(){const a=rules.auto_pick,d=stratSel.value=="dip";document.querySelectorAll("[data-auto]").forEach(x=>x.hidden=!a||("dip" in x.dataset&&!d)||("mom" in x.dataset&&d))}
stratSel.onchange=()=>{const s=stratSel.value,n=s==rules.strategy?rules:STRATS[s];for(const k in STRATS[s])$("rf").elements[k].value=n[k];vis();warn()};
function edited(x){dirty=x;$("rs").disabled=!x;$("ru").hidden=!x;document.querySelector("[data-tab=rules]").textContent=x?"Rules (not saved)":"Rules"}
$("f").onsubmit=async e=>{e.preventDefault();if(await act("/api/connect",{key:$("k").value,secret:$("s").value,save:$("save").checked}))$("f").reset()};
$("nc").onclick=()=>{creating=false;again=null;$("nf").reset();say();pills();show()};
$("toggle").onclick=async()=>{openMenu(false);if(mine()?.running)return stopChoices(mine());$("toggle").disabled=true;await act("/api/start",{});buttons()};
// ---- stopping, in three strengths
function stopChoices(t){const d=boards[t.id]||(t.id==sel?board:null),n=d?.positions?.length,go=(path,body)=>async()=>{$("sc").querySelectorAll("button").forEach(b=>b.disabled=true);$("sr").hidden=true;try{await call(path,body,t.id);$("st").close();await pulse();await load()}catch(x){$("sr").textContent=x.message;$("sr").hidden=false;$("sc").querySelectorAll("button").forEach(b=>b.disabled=false)}};
 const ch=(name,about,f,c)=>{const b=el("button",null,"ch"+(c||""));b.append(el("b",name),el("span",about));b.onclick=f;return b},L=[];$("sr").hidden=true;$("sh").textContent=t.name;
 if(t.selling=="you")L.push(ch("Keep what's left","Stops selling. Goes back to its usual rules.",go("/api/sellall",{cancel:true})));
 else if(!t.selling&&!t.hold)L.push(t.no_buying?ch("Resume buying","It can buy again at its next scan.",go("/api/buying",{on:true})):ch("Pause buying","It still watches what it holds and sells by your rules. It just won't buy.",go("/api/buying",{on:false})));
 L.push(ch("Stop everything","Keeps what it holds, but nothing is bought, sold, or watched until you start it again."+(t.rules?.broker_stops?" Hard stops already at Alpaca stay in place.":""),go("/api/stop",{})));
 if(!t.selling)L.push(ch("Sell all and stop",(n==null?"Sells everything it holds":n?(n==1?"Sells its one holding":"Sells all "+n+" holdings"):"It holds nothing now, so it just stops")+(n===0?"":". Coins sell right away. Stocks sell when the market is open, so keep the app running until then")+".",()=>{if(confirm("Sell everything in "+t.name+" and stop it?\n\nSales can't be undone."))go("/api/sellall",{})()}," stop"));
 $("sc").replaceChildren(...L);if(!$("st").open)$("st").showModal()}
$("sq").onclick=()=>$("st").close();$("st").onclick=e=>{if(e.target==$("st"))$("st").close()};
function doingBox(d,t){$("dt").replaceChildren(el("p",d.doing.join(" ")));$("db").replaceChildren();const add=(x,path,body)=>{const b=el("button",x,"quiet small");b.onclick=async()=>{b.disabled=true;await act(path,body)};$("db").append(b)};if(t?.running&&t.selling=="you")add("Keep what's left","/api/sellall",{cancel:true});else if(t?.no_buying)add("Resume buying","/api/buying",{on:true})}
// ---- the short and long versions of the Rules tab
const keepView=v=>{try{if(v===undefined)return localStorage.getItem("allrules")=="1";localStorage.setItem("allrules",v?"1":"")}catch(e){return false}};
function rulesView(full){$("rf").classList.toggle("simple",!full);document.querySelectorAll("#sv button").forEach(b=>b.setAttribute("aria-pressed",!b.dataset.s==full));$("sx").textContent=full?"":"The main choices. Everything else keeps the numbers it has now."}
document.querySelectorAll("#sv button").forEach(b=>b.onclick=()=>{keepView(!b.dataset.s);rulesView(!b.dataset.s)});rulesView(keepView()===true);
$("nameform").onsubmit=async e=>{e.preventDefault();$("rn").blur();await act("/api/rename",{name:$("rn").value})};
$("end").onclick=async()=>{const t=mine();if(t&&confirm('End "'+t.name+'"? It leaves Overview, but you can run it again later with its keys.')&&!keepEdits()){edited(false);await act("/api/end",{})}};
$("icon").onclick=async()=>{if(await act("/api/icon",{}))$("im").textContent="Done. Drag it from Finder to your Dock."};
let updating=false;function openUpdate(x){$("nv").hidden=!x;$("ub").setAttribute("aria-expanded",x)}
$("ub").onclick=()=>{$("ne").hidden=true;openUpdate($("nv").hidden)};document.addEventListener("pointerdown",e=>{if(!$("uw").contains(e.target))openUpdate(false)});$("uw").onkeydown=e=>{if(e.key=="Escape"){openUpdate(false);$("ub").focus()}};
$("nu").onclick=async()=>{$("nu").disabled=true;$("nu").textContent="Checking";try{await call("/api/look-online",{});await pulse()}catch(x){$("ne").textContent=x.message;$("ne").hidden=false}$("nu").disabled=false;$("nu").textContent="Check GitHub now"};
$("nb").onclick=async()=>{if(keepEdits())return;updating=true;$("ne").hidden=true;$("nb").disabled=true;$("nb").textContent="Updating";try{await call("/api/update",{});light("warn","Updating","This page will refresh by itself.")}catch(x){updating=false;$("nb").disabled=false;$("nb").textContent="Update now";$("ne").textContent=x.message;$("ne").hidden=false}};
$("quit").onclick=async()=>{if(confirm("Stop all tests and quit?\n\nThey keep what they bought, but the bot can't buy or sell until you open the app again. Hard stops already set at Alpaca stay in place. To leave them running, just close the window instead.")&&await act("/api/quit",{})){$("quit").disabled=true;$("quit").textContent="Quitting"}};
$("rf").oninput=()=>{edited(true);$("rm").textContent="";warn()};$("ru").onclick=()=>{fill();warn()};
$("rf").onsubmit=async e=>{e.preventDefault();const b=Object.fromEntries(new FormData($("rf")));for(const i of $("rf").querySelectorAll("input[type=checkbox]"))b[i.name]=i.checked;
 try{await call("/api/rules",b);dirty=false;await load();$("rm").textContent=running?"Saved. The bot will use these at its next check.":"Saved."}catch(x){$("rm").textContent=x.message;if(/"(Dollars per buy|Most in one)/.test(x.message)&&$("rf").classList.contains("simple"))rulesView(true)}};
function phoneBox(p){badge($("fb"),!p.address?"Off":p.working?"On":"Problem",!p.address?"":p.working?"yes":"bad");$("fs").hidden=!!p.address;$("fa").hidden=!p.address;$("ff").textContent=p.address||"";if(!$("ft").disabled){$("ft").textContent=p.address?"Turn off":"Turn on";$("ft").className=p.address?"quiet":""}$("ft").dataset.on=p.address?"1":""}
$("ft").onclick=async()=>{const on=!$("ft").dataset.on;$("ft").disabled=true;$("ft").textContent=on?"Turning on":"Turning off";$("fe").hidden=$("fk").hidden=true;try{const d=await call("/api/phone",{on});if(d.approve){$("fl").href=d.approve;$("fk").hidden=false}}catch(x){$("fe").textContent=x.message;$("fe").hidden=false}$("ft").disabled=false;await pulse()};
$("fc").onclick=async()=>{try{await navigator.clipboard.writeText($("ff").textContent);$("fc").textContent="Copied";setTimeout(()=>$("fc").textContent="Copy",2000)}catch(e){getSelection().selectAllChildren($("ff"))}};
let vdirty=false,vhold=0,vto=[];$("vf").oninput=e=>{if(e.target!=$("va"))vdirty=true};
function badge(e,text,kind){e.textContent=text;e.className="on-off"+(kind?" "+kind:"")}
const vopen=new Set();let vkey="";
function people(){const L=live();$("vl").replaceChildren(...vto.map(p=>{const l=el("li"),top=el("div",null,"who"),b=el("button","Remove"),d=el("details"),q=el("summary"),n=p.tests&&L.filter(t=>p.tests.includes(t.id)),name=()=>q.textContent=!p.tests?"All tests":!n.length?"Choose their tests":n.length==1?n[0].name:n.length+" of "+L.length+" tests";
 b.type="button";b.setAttribute("aria-label","Remove "+p.email);b.onclick=()=>{vto=vto.filter(x=>x!=p);vdirty=true;people();$("va").focus()};top.append(el("span",p.email),b);name();q.setAttribute("aria-label","Tests for "+p.email+": "+q.textContent);if(p.tests&&!n.length)q.className="down";
 const tick=(text,on,f)=>{const w=el("label",null,"tick"),i=el("input");i.type="checkbox";i.checked=on;i.onchange=()=>{f(i.checked);vdirty=true;const at=[...d.querySelectorAll("input")].indexOf(i);people();$("vl").children[vto.indexOf(p)].querySelectorAll("input")[at]?.focus()};w.append(i,el("span",text));return w};
 d.append(q,tick("All tests, and any new ones",!p.tests,on=>{p.tests=on?null:L.map(t=>t.id)}),...L.map(t=>tick(t.name,!p.tests||p.tests.includes(t.id),on=>{const now=p.tests||L.map(x=>x.id);p.tests=on?[...now,t.id]:now.filter(x=>x!=t.id)})));
 d.open=vopen.has(p.email);d.ontoggle=()=>{if(d.isConnected)d.open?vopen.add(p.email):vopen.delete(p.email)};l.append(top,d);return l}))}
function mailError(t){$("ve").textContent=t||"";$("ve").hidden=!t}
function addPeople(){mailError();for(const p of $("va").value.split(/[\s,;]+/).filter(Boolean)){if(!/^[^@]+@[^@]+\.[^@.]+$/.test(p)){mailError(p+" doesn't look like an email address.");return false}if(vto.some(x=>x.email.toLowerCase()==p.toLowerCase()))continue;if(vto.length>=10){mailError("The list can have up to 10 people.");return false}vto.push({email:p,tests:null});vdirty=true}$("va").value="";people();return true}
$("vp").onclick=()=>{addPeople();$("va").focus()};$("va").onkeydown=e=>{if(e.key=="Enter"){e.preventDefault();addPeople()}};
function mailBox(m){if(!vdirty&&!$("va").value&&!$("vf").contains(document.activeElement)){$("v1").value=m.from;$("v2").value="";const k=JSON.stringify([m.to,live().map(t=>[t.id,t.name])]);if(k!=vkey||vto.length!=m.to.length){vkey=k;vto=m.to.map(p=>({...p}));people()}$("v3").checked=m.daily;$("v4").checked=m.warnings;$("v5").checked=m.trades}$("v2").placeholder=m.has_password?"Saved. Leave empty to keep it":"16 letters";$("vh").hidden=m.has_password;
 const on=m.ready&&(m.daily||m.warnings||m.trades),n=m.to.length;badge($("vb"),m.error?"Problem":on?"On":"Off",m.error?"bad":on?"yes":"");
 if($("vf").dataset.busy||Date.now()<vhold)return;$("vm").textContent=m.error?m.error:!m.ready?"":!on?"Nothing is turned on, so it won't send anything.":"Sending to "+n+(n==1?" person.":" people.")+(m.sent?" Last email sent "+ago(Date.now()/1000-m.sent)+".":"")}
async function saveMail(test){if($("vf").dataset.busy||!addPeople())return;$("vf").dataset.busy=1;$("vm").textContent=test?"Sending":"Saving";$("vf").querySelectorAll("button").forEach(b=>b.disabled=true);$("ve").hidden=true;let done="";
 try{if(!test||vdirty)await call("/api/mail",{from:$("v1").value,password:$("v2").value,to:vto,daily:$("v3").checked,warnings:$("v4").checked,trades:$("v5").checked});vdirty=false;vkey="";$("v2").value="";if(test){await call("/api/mail-test",{});done="Test email sent. If it isn't there in a minute, check the spam folder."}else done=$("v1").value.trim()?"Saved. Send a test email to check it.":"Saved. Emails are off."}catch(x){$("ve").textContent=x.message;$("ve").hidden=false}
 delete $("vf").dataset.busy;$("vf").querySelectorAll("button").forEach(b=>b.disabled=false);await pulse();if(done){$("vm").textContent=done;vhold=Date.now()+4000}}
$("vf").onsubmit=e=>{e.preventDefault();document.activeElement.blur();saveMail(false)};$("vt").onclick=()=>saveMail(true);
let hdirty=false;$("hl").oninput=()=>hdirty=true;
$("hf").onsubmit=async e=>{e.preventDefault();$("hl").blur();if(await act("/api/alert",{link:$("hl").value})){hdirty=false;pulse()}};
$("hbtn").onclick=async()=>{if(confirm("Replace this test's rules with buy and hold SPY?")){edited(false);await act("/api/hold",{})}};
$("mbot").onchange=()=>act("/api/mode",{auto:true});$("mboth").onchange=()=>act("/api/mode",{auto:true,mine:true});$("mme").onchange=()=>act("/api/mode",{auto:false});
$("kind").onchange=()=>{$("sym").placeholder=$("kind").value=="coin"?"BTC":"AAPL"};
$("add").onsubmit=async e=>{e.preventDefault();if(await act("/api/add",{kind:$("kind").value,symbol:$("sym").value}))$("sym").value=""};
const LK=[...document.querySelectorAll("[name=look]")],paint=v=>{document.documentElement.dataset.look=v;LK.forEach(r=>r.checked=r.value==v)};let savedLook=document.documentElement.dataset.look;paint(savedLook);
LK.forEach(r=>r.onchange=async()=>{const v=r.value;paint(v);try{await call("/api/look",{look:v});savedLook=v}catch(x){paint(savedLook);say(x.message)}});
$("auto").onchange=async()=>{const on=$("auto").checked;try{await call("/api/auto",{on});await pulse()}catch(x){$("auto").checked=!on;say(x.message)}};
async function openDetail(id){picked=picked==id?null:id;detail=null;showTests();if(picked){try{const d=await call("/api/details",null,id);if(picked==id){detail=d;Object.assign(names,d.names);showTests()}}catch(e){say(e.message)}}}
function result(a,b){if(a==null||b==null)return "Not known";const c=b-a;return{t:chg(c)+" ("+pct(c/a*100)+")",c:tone(c)}}
function ruleText(r){return r?(r.auto_pick?"The bot picked with "+stratName(r)+", up to "+r.auto_max_stocks+" stocks and "+r.auto_max_coins+" coins, at the "+riskName(r)+" risk level. ":"You picked: "+r.symbols.join(", ")+". ")+usd(r.weekly_buy_dollars)+" per buy. Sell if up "+r.sell_if_up_percent+"%"+(r.trail_percent?", after a "+r.trail_percent+"% drop from its high,":"")+" or down "+r.sell_if_down_percent+"%. At most "+usd(r.max_total_dollars)+" in total. These are the rules at the end of the test.":"Rules were not recorded for this test."}
const RULES=[["Who picks",r=>r.auto_pick?"The bot"+(r.also_mine?", plus "+(r.symbols.join(", ")||"your list"):""):"You: "+(r.symbols.join(", ")||"nothing yet")],["Strategy",r=>r.auto_pick?stratName(r):"Not used"],["Buy when down today",r=>isDip(r)?r.dip_percent+"%":"Not used"],["Trading days before it sells anyway",r=>isDip(r)?r.hold_days:"Not used"],["Risk level",r=>r.auto_pick?riskName(r):"Not used"],["Dollars per buy",r=>usd(r.weekly_buy_dollars)],["Most stocks at once",r=>r.auto_pick?r.auto_max_stocks:"Not used"],["Most coins at once",r=>r.auto_pick&&!isDip(r)?r.auto_max_coins:"Not used"],["Days before buying something again",r=>r.auto_pick?r.auto_wait_days:"Not used"],["Sell when up",r=>r.sell_if_up_percent+"%"],["Drop from its high that sells",r=>r.trail_percent?r.trail_percent+"%":"0, sells right away"],["Sell when down",r=>r.sell_if_down_percent+"%"],["Most in one stock or coin",r=>usd(r.max_dollars_per_symbol)],["Most in total",r=>usd(r.max_total_dollars)],["Daily loss that stops buying",r=>usd(r.daily_loss_limit_dollars)],["Hard stops at Alpaca",r=>r.broker_stops?"On":"Off"],["Smaller buys for bigger swings",r=>!r.auto_pick?"Not used":r.auto_size_by_risk?"On":"Off"],["Sell all after daily loss",r=>r.daily_loss_sells?"On":"Off"],["Most buys in a day",r=>r.max_buys_per_day],["Total loss that stops the test",r=>r.total_loss_percent?r.total_loss_percent+"%":"Off"],["Most in things that move together",r=>!r.auto_pick?"Not used":r.auto_group_percent>=100?"No limit":r.auto_group_percent+"%"]];
let side="";
function sideBySide(){const L=live().filter(t=>t.rules&&!t.hold),k=JSON.stringify(L.map(t=>[t.name,t.start,t.rules]));if(k==side)return;side=k;$("cmp").hidden=L.length<2;if(L.length<2)return;
 const same=a=>a.every(x=>x===a[0]);let n=0;const rows=[["Started with",t=>t.start==null?"Not known":usd(t.start)],...RULES.map(([a,f])=>[a,t=>String(f(t.rules))])].map(([a,f],i)=>{const v=L.map(f),s=same(v);if(!s&&i&&!v.includes("Not used"))n++;return[a,...v.map(x=>s?x:{t:x,c:"diff"})]});
 table($("ct"),["",...L.map(t=>t.name)],rows,"");const lines=[n==0?"These tests have the same rules, so any difference in results is mostly chance.":n==1?"These tests differ by one rule, which makes them easy to compare.":"These tests differ by "+n+" rules, so you won't know which one made the difference."];
 if(!same(L.map(t=>t.start)))lines.push("They started with different amounts. Compare them with care.");
 L.forEach(t=>{const u=t.rules.max_total_dollars/t.start*100;if(t.start&&u<50)lines.push(t.name+" can use at most "+(u<1?u.toFixed(1):Math.round(u))+"% of its money, so its percent will barely move.")});
 $("cn").replaceChildren(...lines.map(x=>el("div",x)))}
let drawn="";
function showTests(){sideBySide();const key=JSON.stringify([tests.map(t=>[t.id,t.name,t.end,t.spy,t.count,t.running,t.ended]),picked,!!detail,sel]);if(key==drawn)return;drawn=key;
 const rows=[...tests].reverse().sort((a,b)=>!!a.ended-!!b.ended).map(t=>{const b=el("button",t.ended?(picked==t.id?"Hide":"Details"):"Open","quiet small");if(t.ended){b.setAttribute("aria-expanded",picked==t.id);b.onclick=()=>openDetail(t.id)}else b.onclick=()=>{tab="overview";choose(t.id);show();scrollTo(0,0)};
  const act2=el("div",null,"btns");act2.style.flexWrap="nowrap";if(t.ended){const g=el("button","Run again","quiet small");g.setAttribute("aria-label","Run "+t.name+" again");g.onclick=()=>runAgain(t.id);act2.append(g)}act2.append(b);
  return[{t:t.name,note:t.ended?(t.from==t.ended?day(t.ended):day(t.from)+" to "+day(t.ended)):"Since "+day(t.from)},t.ended?"Ended":t.running?"Running":"Stopped",{t:t.end==null?"Not known":usd(t.end),note:t.start==null?"":"From "+usd(t.start)},result(t.start,t.end),t.spy==null?"":{t:pct(t.spy)},t.count,act2]});
 table($("tt"),["Test","Status","Value","Result","SPY","Trades",""],rows,"No tests yet.");
 const t=tests.find(x=>x.id==picked);$("td").hidden=!t;if(t){$("tn").textContent=t.name;$("tr2").textContent=detail?ruleText(detail.rules):"Loading.";$("tx").replaceChildren();if(detail)tradeTable($("tx"),detail.trades,"No trades in this test.",true)}}
function buttons(){const b=$("toggle"),t=mine();running=!!t?.running;const stopping=!!t?.stopping;b.textContent=stopping?"Stopping":running?"Stop or pause":"Start bot";b.className=(running?"stop":"")+(b.classList.contains("gone")?" gone":"");b.disabled=stopping}
function light(c,t,s){if(c=="warn"&&$("light").className!="warn")$("act").open=true;$("light").className=c;$("lt").textContent=t;$("ls").textContent=s;document.title=t+" - __NAME__"}
function ago(s){s=Math.round(s);return s<5?"just now":s<60?s+" seconds ago":s<3600?Math.floor(s/60)+" min ago":s<172800?Math.floor(s/3600)+" hr "+Math.floor(s%3600/60)+" min ago":Math.floor(s/86400)+" days ago"}
function shine(){if(!beat||!tests||updating)return;if(all){const L=live(),n=L.filter(t=>t.running).length,w=L.filter(t=>t.running&&!t.ok).length;
  light(w?"warn":n?"on":"off",n==L.length?"All "+n+" running":n?n+" of "+L.length+" running":"All stopped",w?w+(w==1?" test isn't":" tests aren't")+" getting through. Open it to see why.":beat.awake?"Keeping this computer awake.":"");return}const t=mine();if(!t){light("off","No test running","Create a test to start.");return}
 const age=t.age==null?null:t.age+(Date.now()-beat.at)/1000,l=age==null?"No checks yet.":"Last check "+ago(age)+".";
 if(!t.running)light("off","Stopped",t.connecting?"Connecting to Alpaca.":t.stopped=="loss"?"It reached its total loss limit, so it sold everything.":t.stopped=="sold"?"You sold everything in this test.":l);
 else if(t.ok&&t.selling)light("warn","Selling everything","Then it stops. "+l);
 else if(t.ok&&t.paused)light("warn","Paused until tomorrow","It hit its daily loss limit, so it sold everything.");else if(t.ok)light("on",t.no_buying?"Running, buying paused":"Running",l+(beat.awake?" Keeping this computer awake.":""));else light("warn","Not getting through",l+" See Activity on the Overview tab for the reason.")}
function marketLabel(m){const e=$("mo");e.hidden=!m;if(!m)return;const t=m.open?"Stock market open":"Stock market closed",n=m.next?(m.open?"Closes ":"Opens ")+m.next:"";e.className=m.open?"open":"";if(e.firstChild.textContent!=t)e.firstChild.textContent=t;if(e.lastChild.textContent!=n)e.lastChild.textContent=n}
async function pulse(){if(VIEW&&document.hidden)return;try{const d=await call("/api/overview");beat={awake:d.awake,at:Date.now()};marketLabel(d.market);const fresh=!tests;tests=d.tests;if(!updating){$("ub").classList.toggle("new",!!d.newer);$("ub").textContent=d.newer?"Update ready":"Update";$("nb").hidden=!d.newer;$("nt").textContent=d.newer?"Version "+d.newer+" is ready":"You have version __VERSION__";$("nw").textContent=d.loses?"Careful: this version doesn't have risk levels or Buy the dip. Updating would switch Buy the dip tests to Momentum.":d.newer?"It takes a few seconds, and your tests carry on by themselves.":d.online?"":"No newer version was found. __GET_NEW__";const o=d.online;$("nu").hidden=!o||!!d.newer;if(o){if(d.newer&&o.about)$("nw").prepend(el("div","What changed: "+o.about));if(!d.newer)$("nw").textContent=o.error?o.error+" It tries again every hour.":o.checked?"This is the newest version. Last checked GitHub "+ago(Date.now()/1000-o.checked)+".":"Checking GitHub."}}if(fresh&&live().length>1)all=true;else if(all&&live().length<2){all=false;connected=null;load()}if(!VIEW){$("auto").checked=d.auto;if(document.activeElement!=$("hl")&&!hdirty)$("hl").value=d.alert.link;badge($("hb"),!d.alert.link?"Off":d.alert.error?"Problem":"On",!d.alert.link?"":d.alert.error?"bad":"yes");$("hs2").textContent=!d.alert.link?"":d.alert.error?"Couldn't send the last signal: "+d.alert.error:d.alert.at?"On. Last signal sent "+ago((Date.now()/1000-d.alert.at))+".":"On.";$("iconbox").hidden=!d.mac;mailBox(d.mail);phoneBox(d.phone)}
 if(!mine()||mine().ended){const L=live(),m=L.find(t=>t.id==memo())||L[0];const was=sel;sel=m?m.id:null;connected=null;if(sel&&was!==sel)load()}
 buttons();pills();own();showTests();show();shine();cards();if(fresh&&all)load()}catch(e){if(e instanceof TypeError&&updating&&Date.now()-(updating===true?updating=Date.now():updating)<60000){light("warn","Updating","This page will refresh by itself.")}else if(e instanceof TypeError){beat=null;light("off",VIEW?"Can't reach your computer":"App is closed",VIEW?"It may be asleep, or the app is closed. Check that Tailscale is on.":"Your tests are not running. Open it again.")}else if(/out of date/.test(e.message))location.reload();else say(e.message)}}
// ---- value over time
let vat=0,vid=null;
async function valueGraph(id){if($("vg").parentNode.offsetParent===null)return;if(vid==id&&Date.now()-vat<60000)return;if(vid!=id){$("vg").replaceChildren();$("vk").hidden=true}vid=id;vat=Date.now();try{const d=await call("/api/value",null,id);if(id==sel&&!all){if($("vg").clientWidth)drawValue(d);else vat=0}}catch(e){vat=0}}
function drawValue(d){const A=d.value,S=d.spy,box=$("vg");box.replaceChildren();$("vk").hidden=true;if(A.length<2||A.at(-1)[0]-A[0][0]<6e5){box.append(el("div","A graph of this test's value will build up here as it runs.","soft"));return}
 const W=Math.max(320,box.clientWidth),H=210,L=4,R=76,Tp=10,B=24,ns="http://www.w3.org/2000/svg",mk=(t,a,x)=>{const e=document.createElementNS(ns,t);for(const k in a)e.setAttribute(k,a[k]);if(x!=null)e.textContent=x;return e};
 const t0=A[0][0],t1=A.at(-1)[0],V=[...A,...S].map(p=>p[1]);let lo=Math.min(...V),hi=Math.max(...V);const pad=Math.max((hi-lo)*.08,hi*.0005);lo-=pad;hi+=pad;
 const X=t=>L+Math.min(1,Math.max(0,(t-t0)/(t1-t0)))*(W-L-R),Y=v=>Tp+(hi-v)/(hi-lo)*(H-Tp-B),g=mk("svg",{viewBox:`0 0 ${W} ${H}`,role:"img",tabindex:0,"aria-label":"Value of this test over time, from "+usd(A[0][1])+" to "+usd(A.at(-1)[1])});
 const rough=(hi-lo)/3,m=10**Math.floor(Math.log10(rough)),step=[1,2,5,10].map(x=>x*m).find(x=>x>=rough),dec=step<1?2:0;
 for(let v=Math.ceil(lo/step)*step;v<hi;v+=step)g.append(mk("line",{x1:L,x2:W-R,y1:Y(v),y2:Y(v),stroke:"var(--line)"}),mk("text",{x:W-R+8,y:Y(v)+4},v.toLocaleString("en-US",{style:"currency",currency:"USD",minimumFractionDigits:dec,maximumFractionDigits:dec})));
 const short=t1-t0<1728e5,f=t=>new Date(t).toLocaleString([],short?{weekday:"short",hour:"numeric",minute:"2-digit"}:{month:"short",day:"numeric"});g.append(mk("text",{x:L,y:H-5},f(t0)),mk("text",{x:W-R,y:H-5,"text-anchor":"end"},f(t1)));
 const path=(P,a)=>mk("path",{d:P.map((p,i)=>(i?"L":"M")+X(p[0]).toFixed(1)+" "+Y(p[1]).toFixed(1)).join(""),fill:"none","stroke-width":2,"stroke-linejoin":"round",...a});
 if(S.length>1)g.append(path(S,{stroke:"var(--soft)","stroke-dasharray":"5 4"}));g.append(path(A,{stroke:"var(--act)"}));$("vk").hidden=S.length<2;
 const cr=mk("line",{y1:Tp,y2:H-B,stroke:"var(--soft)",visibility:"hidden"}),tip=el("div",null,"tip");tip.hidden=true;g.append(cr);const at=(P,t)=>{let b=null;for(const p of P)if(p[0]<=t)b=p;return b};let h=A.length-1;
 const on=t=>{const a=at(A,t)||A[0],z=at(S,t),x=X(t);cr.setAttribute("x1",x);cr.setAttribute("x2",x);cr.setAttribute("visibility","visible");tip.hidden=false;tip.textContent=new Date(t).toLocaleString([],{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"})+"\nThis test "+usd(a[1])+(z?"\nIn SPY "+usd(z[1]):"");const k=box.clientWidth/W;tip.style.top="4px";tip.style.left=(x*k+tip.offsetWidth+14>box.clientWidth?x*k-tip.offsetWidth-10:x*k+10)+"px"},off=()=>{tip.hidden=true;cr.setAttribute("visibility","hidden")};
 g.onpointermove=g.onpointerdown=e=>{const b=g.getBoundingClientRect(),q=((e.clientX-b.left)*W/b.width-L)/(W-L-R);on(t0+Math.min(1,Math.max(0,q))*(t1-t0))};g.onpointerleave=g.onblur=off;g.onkeydown=e=>{const k={ArrowLeft:-1,ArrowRight:1}[e.key];if(k){e.preventDefault();h=Math.max(0,Math.min(A.length-1,h+k));on(A[h][0])}};box.append(g,tip)}
// ---- graph
let gs=null,gr="month",gd=null;
function graph(s,id){gs=s;gid=id;$("gt").textContent=s;$("gn").textContent=names[s.replace("/","")]||"";if(!$("gd").open)$("gd").showModal();loadGraph()}
async function loadGraph(){const s=gs,q=gr;document.querySelectorAll("#gr button").forEach(b=>b.setAttribute("aria-pressed",b.dataset.r==q));$("gk").textContent="";$("gsum").textContent="Loading.";$("gsum").className="soft";$("gc").replaceChildren();
 try{const d=await call("/api/chart?symbol="+encodeURIComponent(s)+"&range="+q,null,gid);if(s!=gs||q!=gr)return;Object.assign(names,d.names);$("gn").textContent=names[s.replace("/","")]||"";gd=d;draw()}catch(e){if(s==gs){$("gsum").textContent=e.message}}}
document.querySelectorAll("#gr button").forEach(b=>b.onclick=()=>{gr=b.dataset.r;loadGraph()});$("gx").onclick=()=>$("gd").close();$("gd").onclick=e=>{if(e.target==$("gd"))$("gd").close()};
function draw(){const d=gd,P=d.points.map(([t,v])=>[d.daily?+new Date(t.slice(0,10)+"T12:00"):+new Date(t),v]);
 if(P.length<2){$("gsum").textContent="No prices for this range. Try a longer one.";return}
 const first=P[0][1],last=P.at(-1)[1],c=last-first,span={day:gs.includes("/")?"in the last 24 hours":"on "+new Date(P.at(-1)[0]).toLocaleDateString([],{month:"short",day:"numeric"}),week:"over the week",month:"over the month",year:"over the year"}[gr];
 $("gsum").className="";$("gsum").replaceChildren(el("b",price(last)+" "),el("span",(c>=0?"+":"-")+price(Math.abs(c))+" ("+pct(c/first*100)+") "+span,c>0?"up":c<0?"down":""));
 const W=Math.max(320,$("gc").clientWidth),H=W<500?280:320,L=8,R=78,Tp=14,B=28,ns="http://www.w3.org/2000/svg",mk=(t,a,x)=>{const e=document.createElementNS(ns,t);for(const k in a)e.setAttribute(k,a[k]);if(x!=null)e.textContent=x;return e};
 const lines=(d.bought?[[d.high_label,d.high,"var(--up)"],["Bought",d.bought,"var(--soft)"],["Sells at",d.low,"var(--down)"]]:[]).filter(l=>l[1]),vals=P.map(p=>p[1]).concat(lines.map(l=>l[1]));let lo=Math.min(...vals),hi=Math.max(...vals);const pad=(hi-lo||hi*.01)*.07;lo-=pad;hi+=pad;
 const n=P.length,X=i=>L+i/(n-1)*(W-L-R),Y=v=>Tp+(hi-v)/(hi-lo)*(H-Tp-B),g=mk("svg",{viewBox:`0 0 ${W} ${H}`,role:"img","aria-label":gs+" price "+span+": from "+price(first)+" to "+price(last)});
 const rough=(hi-lo)/4,mag=10**Math.floor(Math.log10(rough)),step=[1,2,2.5,5,10].map(x=>x*mag).find(x=>x>=rough),dec=Math.min(8,Math.max(0,-Math.floor(Math.log10(step)+1e-9)+(step/mag==2.5?1:0)));
 for(let v=Math.ceil(lo/step)*step;v<hi;v+=step){g.append(mk("line",{x1:L,x2:W-R,y1:Y(v),y2:Y(v),stroke:"var(--line)"}));if(!lines.some(l=>Math.abs(Y(l[1])-Y(v))<15))g.append(mk("text",{x:W-R+8,y:Y(v)+4},"$"+v.toLocaleString("en-US",{minimumFractionDigits:dec,maximumFractionDigits:dec})))}
 const fmt=t=>new Date(t).toLocaleString([],gr=="day"?{hour:"numeric",minute:"2-digit"}:gr=="year"?{month:"short",year:"2-digit"}:{month:"short",day:"numeric"});let seen="";const k=W<500?3:5;
 for(let q=0;q<k;q++){const i=Math.round(q*(n-1)/(k-1)),t=fmt(P[i][0]);if(t!=seen)g.append(mk("text",{x:X(i),y:H-6,"text-anchor":q==0?"start":q==k-1?"end":"middle"},t));seen=t}
 let used=[];lines.forEach(([t,v,col])=>{g.append(mk("line",{x1:L,x2:W-R,y1:Y(v),y2:Y(v),stroke:col,"stroke-width":1.5,"stroke-dasharray":"5 4"}));
  let y=Y(v)+4;while(used.some(u=>Math.abs(u-y)<14))y+=14;used.push(y);g.append(mk("text",{class:"ink",x:W-R+8,y},price(v)));g.append(mk("text",{class:"ink",x:L+4,y:Y(v)-5},t))});
 g.append(mk("path",{d:P.map((p,i)=>(i?"L":"M")+X(i).toFixed(1)+" "+Y(p[1]).toFixed(1)).join(""),fill:"none",stroke:"var(--act)","stroke-width":2,"stroke-linejoin":"round"}));
 const at=d.trades.filter(t=>t.time>=P[0][0]-(d.daily?432e5:0)).map(t=>{let i=0;P.forEach((p,j)=>{if(Math.abs(p[0]-t.time)<Math.abs(P[i][0]-t.time))i=j});return{...t,i}});
 at.forEach(t=>{const y=Math.min(H-B,Math.max(Tp,Y(t.price)));g.append(mk("path",{d:t.side=="buy"?`M${X(t.i)} ${y-7}l7 12h-14z`:`M${X(t.i)} ${y+7}l7 -12h-14z`,fill:t.side=="buy"?"var(--up)":"var(--down)",stroke:"var(--bg)","stroke-width":2}))});
 const cross=mk("line",{y1:Tp,y2:H-B,stroke:"var(--soft)",visibility:"hidden"}),dot=mk("circle",{r:5,fill:"var(--act)",stroke:"var(--bg)","stroke-width":2,visibility:"hidden"}),tip=el("div");tip.id="tip";tip.hidden=true;g.append(cross,dot);
 let hover=n-1;const point=i=>{hover=Math.max(0,Math.min(n-1,i));const x=X(hover),y=Y(P[hover][1]);cross.setAttribute("x1",x);cross.setAttribute("x2",x);dot.setAttribute("cx",x);dot.setAttribute("cy",y);cross.setAttribute("visibility","visible");dot.setAttribute("visibility","visible");tip.hidden=false;
  const tr=at.filter(t=>t.i==hover).map(t=>(t.side=="buy"?"Bought":"Sold")+" at "+price(t.price));tip.textContent=[price(P[hover][1])+", "+new Date(P[hover][0]).toLocaleString([],d.daily?{month:"short",day:"numeric",year:"numeric"}:{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"}),...tr].join(". ");
  const f=$("gc").clientWidth/W;tip.style.left=Math.max(0,Math.min($("gc").clientWidth-tip.offsetWidth,x*f-tip.offsetWidth/2))+"px";tip.style.top=Math.max(0,y*f-44)+"px"},off=()=>{tip.hidden=true;cross.setAttribute("visibility","hidden");dot.setAttribute("visibility","hidden")};
 g.setAttribute("tabindex","0");g.onpointermove=g.onpointerdown=e=>{const b=g.getBoundingClientRect();point(Math.round(((e.clientX-b.left)*W/b.width-L)/(W-L-R)*(n-1)))};g.onpointerleave=g.onblur=off;g.onkeydown=e=>{const m={ArrowLeft:-1,ArrowRight:1}[e.key];if(m){e.preventDefault();point(hover+m)}};
 $("gc").replaceChildren(g,tip);const b=at.some(t=>t.side=="buy"),z=at.some(t=>t.side=="sell");
 $("gk").textContent=(b||z?(b?"Up triangle: the bot bought. ":"")+(z?"Down triangle: the bot sold. ":""):"")+(gs.includes("/")?"":"Stock prices come from one exchange (IEX), so they can differ slightly from other sites.")}
let rz;addEventListener("resize",()=>{clearTimeout(rz);rz=setTimeout(()=>{if($("gd").open&&gd)draw();if(sel&&!all){vat=0;valueGraph(sel)}},150)});
if(VIEW)document.addEventListener("visibilitychange",()=>{if(!document.hidden){pulse();load()}});
pulse();setInterval(pulse,5000);setInterval(shine,1000);setInterval(()=>{if(connected!==null||failed||sel)load()},10000);
</script></body></html>"""


def clean(text):
    return "".join(c for c in str(text) if "!" <= c <= "~")


def page(token, colors, view=False):
    return (PAGE.replace("__TOKEN__", token).replace("__LOOK__", colors)
            .replace("__RULES__", rule_boxes())
            .replace("__STRATS__", json.dumps(bot.STRATEGIES))
            .replace("__DEFAULTS__", json.dumps(bot.DEFAULT_RULES))
            .replace("__W2__", wizard_boxes(2)).replace("__W3__", wizard_boxes(3))
            .replace("__W4__", wizard_boxes(4))
            .replace("__VERSION__", VERSION)
            .replace("__NAME__", NAME)
            .replace("__GET_NEW__", f"When {SHARED_BY} sends you one, put the zip in the folder "
                     "this app is in, and it will show up here." if SHARED_BY else "")
            .replace("__SHARED__", f". Made by {SHARED_BY}. If you want something in the app "
                     f"changed, ask {SHARED_BY}." if SHARED_BY else "")
            .replace("__HEAD__", '<meta name="apple-mobile-web-app-capable" content="yes"><meta name="mobile-web-app-'
                     'capable" content="yes"><meta name="apple-mobile-web-app-title" content="Stock bot">'
                     '<link rel="apple-touch-icon" href="/icon.png"><link rel="icon" href="/icon.png">' if view else "")
            .replace("__VIEW__", "true" if view else "false").replace("__BODY__", ' class="view"' if view else "")
            .replace("__MONEY__", "look only, fake money" if view else "fake money"))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, body, kind="application/json"):
        data = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body)).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind if isinstance(body, bytes) else kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(data)

    def allowed(self, need_token=True):
        port = self.server.server_port
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            self.reply(403, {"error": "Not allowed"})
            return False
        if need_token and self.headers.get("X-Token") != TOKEN:
            self.reply(403, {"error": "This page is out of date. Refresh it."})
            return False
        return True

    def handle_api(self, work):
        try:
            self.reply(200, work())
        except bot.ApiError as e:
            self.reply(502, {"error": "Alpaca rejected the keys. Check that they are the paper keys."
                             if e.status in (401, 403) else f"Alpaca error: {e}"})
        except OSError as e:
            self.reply(502, {"error": f"Could not reach Alpaca: {e}"})
        except SystemExit as e:         # config.json mistakes
            self.reply(400, {"error": str(e)})
        except Exception as e:
            self.reply(500, {"error": str(e)[:1].upper() + str(e)[1:] + "."})

    def split(self):
        parts = urlsplit(self.path)
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        return parts.path, query.get("t", ""), query

    def do_GET(self):
        path, test_id, query = self.split()
        if path == "/":
            if changed and self.allowed(need_token=False):
                self.reply(200, CHANGED_PAGE.replace("__NAME__", NAME).replace("__OWNER__", SHARED_BY),
                           "text/html")
            elif not changed and self.allowed(need_token=False):
                self.reply(200, page(TOKEN, look()), "text/html")
            return
        work = {"/api/overview": overview,
                "/api/status": lambda: status(find(test_id)),
                "/api/export": lambda: export_settings(find(test_id)),
                "/api/chart": lambda: chart(find(test_id), query["symbol"], query["range"]),
                "/api/value": lambda: value_graph(find(test_id, ended_ok=True)),
                "/api/daily": lambda: day_by_day(find(test_id, ended_ok=True)),
                "/api/recap": lambda: recap(find(test_id, ended_ok=True), query.get("day")),
                "/api/taxes": lambda: taxes(find(test_id, ended_ok=True), query.get("year")),
                "/api/market": lambda: market(query.get("view"), query.get("q"), int(query.get("page") or 0)),
                "/api/insights": lambda: insights(find(test_id)),
                "/api/details": lambda: details(find(test_id, ended_ok=True))}.get(path)
        if work is None:
            self.reply(404, {"error": "Not found"})
        elif self.allowed():
            self.handle_api(work)

    def do_POST(self):
        if not self.allowed():
            return
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        path, test_id, query = self.split()

        def work():
            d = json.loads(body)
            if path == "/api/create":
                return {"id": create_test(d.get("name"), clean(d["key"]), clean(d["secret"]),
                                          bool(d.get("save")), d.get("copy"), d.get("setup")).id}
            if path == "/api/import":
                return import_settings(d.get("text"))
            if path == "/api/check":
                return check_setup(clean(d["key"]), clean(d["secret"]), d.get("symbols"))
            if path == "/api/phone":
                return set_phone(d["on"] is True)
            if path == "/api/watch":
                set_watched(d["symbol"], d["on"] is True)
            elif path == "/api/taxrates":
                set_tax_rates(d)
            elif path == "/api/icon":
                make_icon()
            elif path == "/api/look-online":
                look_now()
            elif path == "/api/update":
                start_update(self.server)
            elif path == "/api/quit":
                threading.Thread(target=quit_app, args=(self.server,), daemon=True).start()
            elif path == "/api/mail":
                set_mail(d)
            elif path == "/api/mail-test":
                send_test_mail()
            elif path == "/api/alert":
                set_alert(d["link"])
            elif path == "/api/look":
                set_look(d["look"])
            elif path == "/api/auto":
                set_auto(d["on"] is True)
            elif path == "/api/reopen":
                find(test_id, ended_ok=True).reopen(clean(d["key"]), clean(d["secret"]), bool(d.get("save")))
            elif path == "/api/rename":
                find(test_id, ended_ok=True).save(name=tidy_name(d["name"]) or "Unnamed test")
            else:
                test = find(test_id)
                if path == "/api/connect":
                    test.connect(clean(d["key"]), clean(d["secret"]), bool(d.get("save")))
                elif path == "/api/start":
                    test.start()
                elif path == "/api/stop":
                    test.stop()
                elif path == "/api/end":
                    test.end()
                elif path == "/api/rules":
                    set_rules(test, d)
                elif path == "/api/mode":
                    set_mode(test, d["auto"] is True, d.get("mine") is True)
                elif test.api is None:
                    raise ValueError("enter this test's keys first")
                elif path == "/api/revert":
                    revert(test)
                elif path == "/api/buying":
                    test.pause_buying(d["on"] is not True)
                elif path == "/api/sellall":
                    test.sell_everything(d.get("cancel") is True)
                elif path == "/api/hold":
                    make_hold_spy(test)
                elif path == "/api/buy":
                    buy_now(test, d["symbol"], d["dollars"], d.get("kind"))
                elif path == "/api/sell":
                    sell_now(test, d["symbol"])
                elif path == "/api/add":
                    add_symbol(test, "coin" if d["kind"] == "coin" else "stock", d["symbol"])
                elif path == "/api/remove":
                    remove_symbol(test, str(d["symbol"]))
                else:
                    raise ValueError("unknown request")
            return {"ok": True}
        self.handle_api(work)


class PhoneHandler(Handler):
    """What a phone may see. It can look, but every request to change something is refused."""

    LOOK = ("/api/overview", "/api/status", "/api/chart", "/api/value", "/api/daily", "/api/recap", "/api/taxes",
            "/api/market", "/api/insights", "/api/details")

    def allowed(self, need_token=True):
        saved = phone_settings()
        host, who = self.headers.get("Host", "").lower(), self.headers.get("Tailscale-User-Login", "")
        # Tailscale adds who is asking, and removes that header if anyone tries to send their own.
        if not saved or host.removesuffix(":443") != saved["host"] or who.lower() != saved["login"].lower():
            self.reply(403, {"error": "Not allowed"})
            return False
        if need_token and self.headers.get("X-Token") != PHONE_TOKEN:
            self.reply(403, {"error": "This page is out of date. Refresh it."})
            return False
        return True

    def do_GET(self):
        path, _, _ = self.split()
        if path == "/":
            if self.allowed(need_token=False):
                self.reply(200, page(PHONE_TOKEN, "device", view=True), "text/html")
        elif path == "/icon.png":
            if self.allowed(need_token=False):
                self.reply(200, phone_icon(), "image/png")
        elif path == "/api/overview":
            if self.allowed():
                self.handle_api(lambda: {**overview(), "mail": None, "alert": None, "phone": None, "newer": None})
        elif path in self.LOOK:
            super().do_GET()
        else:
            self.reply(404, {"error": "Not found"})

    def do_POST(self):
        self.close_connection = True
        self.reply(403, {"error": "The phone view can only look"})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows, address reuse would let two copies share the port.
    allow_reuse_address = os.name != "nt"


def main():
    url = f"http://127.0.0.1:{PORT}/"
    try:
        server = Server(("127.0.0.1", PORT), Handler)
    except OSError:
        print("The app looks like it's already open. Showing it now.")
        open_window(url)
        return
    global changed
    changed = was_changed()
    if changed:
        print(f"This copy has been changed. Ask {SHARED_BY} for a fresh one.")
        open_window(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        return
    newer = newer_version()
    if newer and keeps_features(newer):     # otherwise the page asks first
        try:
            install(newer)
            print(f"Updating to version {newer[0]}.")
            server.server_close()
            restart()
        except (OSError, ValueError) as e:
            print(f"Could not update: {e}")
    resume = os.environ.pop("BOT_RESUME", None)     # just updated: carry on where it left off
    load_tests()                    # only after the port is ours, so an older copy isn't running
    if auto_on():
        try:
            set_auto(True)          # refresh the location in case the folder moved
        except (OSError, ValueError) as e:
            print(f"Automatic start needs attention: {e}")
    for test in active():
        if test.files.keys.exists():
            test.connecting = True
            threading.Thread(target=connect_saved, daemon=True,
                             args=(test, bool(resume or auto_on()) and bool(test.info.get("on")))).start()
    threading.Thread(target=keep_pinging, daemon=True).start()
    threading.Thread(target=keep_mailing, daemon=True).start()
    if phone_settings():
        try:
            start_phone_server()
        except OSError:
            print(f"The phone view is off, because another program is using port {PHONE_PORT}.")
    if not SHARED_BY:
        threading.Thread(target=keep_looking, daemon=True).start()
    print(f"App is open at {url}\nIf you started it from this window, keep this window open while the bot runs.")
    if not resume:                  # after an update, the window that is already open refreshes itself
        open_window(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nApp closed.")
    stop_phone_server()
    if update_after:
        server.server_close()
        restart(BOT_RESUME="1")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"Problem: {e!r}")
        input("Press Enter to close.")
        sys.exit(1)
