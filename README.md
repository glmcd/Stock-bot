# Greg's Stock test bot, version 50

Trades by itself with **fake money only**. It is locked to Alpaca's paper trading server.

## Set up (once)

1. **Open a paper account.** Sign up at https://alpaca.markets with your email. You don't need to add money or link a bank.
2. **Get your paper keys.** In the dashboard, switch to the paper account (upper-left corner), find the API keys section, and generate keys. Copy the secret key right away, because it is only shown once. Never paste either key into a chat.
3. **Install Python** 3.9 or newer from https://www.python.org/downloads/. On Windows, tick "Add Python to PATH" in the installer.
4. **Put `app.py` and `bot.py` in one folder** called `tradingbot` in your home folder.

## Run it

- **Mac:** the first time, open Terminal and run `python3 ~/tradingbot/app.py`. Then click **Make an app icon** in **Settings** (the menu button in the top-right corner) and use that from then on.
- **Windows:** double-click `app.py`

The app opens in its own window if you have Chrome, Edge, or Brave. Otherwise it opens in your browser. In Safari, choose File > Add to Dock to give it its own window. Closing the window doesn't stop your tests; **Quit** does. It is at the bottom of **Settings**, the menu button in the top-right corner.

Name your first test, paste its paper keys, click **Create test**, then **Start bot**.

Turn on **Open when I sign in** in **Settings** (the menu button in the top-right corner) to have the app start by itself. Tests that were running start again. Tests you stopped stay stopped.

While a test runs, the app keeps the computer from sleeping by itself. The screen can turn off and lock. A laptop still sleeps if you close the lid with no monitor connected, choose Sleep, or run out of battery, so keep it plugged in.

## Updating

New versions are on this project's GitHub page. The app checks it when it opens and every hour after that. When there is a newer version, **Update ready** shows at the top, with a note about what changed. Click it, then **Update now**. Nothing is installed until you click, your tests carry on by themselves, and your keys, results, and rules stay where they are. To look right away, click **Update**, then **Check GitHub now**.

You can also save a new version's `app-v` and `bot-v` files into this folder.

An update has to contain matching `app.py` and `bot.py` files that are still locked to Alpaca's fake-money server, or the app won't install it.

## Working on the app together

- Change the number in `VERSION` at the top of **both** `app.py` and `bot.py`, one higher than before. Without that, nobody is offered the update.
- Suggest changes with a pull request. They reach everyone's app once they are merged into `main`.
- Never upload your own folder. Your Alpaca keys are inside `tests`.

## Several tests at once

Every test has its own paper account, rules, holdings, and results, and they all keep trading at the same time.

- **Switch:** click the button at the top of the app and choose a test from the list. The dot shows if it is running.
- **See them together:** choose **All tests** from the same list. It shows each test's value, holdings, and latest trades side by side. It appears once you have two or more. From anywhere else in the app, **Back to all tests** at the top right brings you back to it.
- **Add:** click **New test** and follow the steps. It checks your keys, asks what the test should do, and shows everything for you to review before it creates the test. Each one needs its own Alpaca paper account and keys. In the dashboard, click the account number, then "Open New Paper Account".
- **Compare:** the **Tests** tab lists them all. Compare percent, not dollars, if the starting amounts differ.
- **End:** on the **Tests** tab. It leaves Overview, but the results stay in the list. Click **Run again** there to bring it back. It needs paper keys for the same Alpaca account.

**Stop or pause** affects only one test, and gives you three choices:

- **Pause buying:** the bot still watches what it holds and sells by your rules. It just doesn't buy. You can still buy something yourself.
- **Stop everything:** it keeps what it holds, but nothing is bought, sold, or watched until you start it again. Hard stops already at Alpaca stay in place.
- **Sell all and stop:** coins sell right away, and stocks sell once the market is open, so keep the app running until then. While it waits, **Keep what's left** cancels the rest.

**What it's doing:** the box at the top of Overview says how much the bot has picked, when it looks next, and why it isn't buying if something is holding it back.

**Is it running?** Look at the status at the top. Green means it is running, and it shows the time since the last check. Orange means it can't get through, usually an internet problem. Red means it is stopped or the app is closed. If the computer was asleep, Activity shows a line starting with GAP.

**Is it any good?** Each test shows what the same money would be worth in SPY, a fund that tracks the S&P 500, bought at the first price after the test began. If the test is behind SPY, simply holding the fund did better. "After estimated costs" is a rough guess at real-world costs: 0.25% for each coin trade, plus 0.05% on every trade.

**A SPY test of its own:** in **New test**, choose **Buy and hold SPY** when it asks what the test should do. It puts 99% of the account into SPY once and never sells. It needs its own paper account, ideally with the same balance as your other tests.

**Fair comparisons:** start tests with the same amount and change one rule at a time. **Rules side by side** on the **Tests** tab shows what differs.

**Emails from the bot:** in **Settings**, open **Emails from the bot** to have it email a list of up to 10 people.

1. Make a new Gmail account just for the bot, and turn on 2-Step Verification in it.
2. Create an app password at myaccount.google.com/apppasswords. It is 16 letters and is different from the account's normal password.
3. In Settings, enter the Gmail address and the app password, then add who to send to. Only add people who want the emails.
4. Choose what to send: a summary after the market closes, warnings, or every buy and sell. Then click **Send a test email**.

Everyone gets news from all tests unless you change it. To send someone only certain tests, click **All tests** under their address, tick the ones they should get, and click **Save**. Each person gets their own copy, so they don't see each other's addresses. The app password is saved in `email.json` in this folder, on your computer only. Never share that file or put it on GitHub. To turn emails off, clear the Gmail address and save. The bot can't email while the computer is off or asleep.

**See it on your phone:** in **Settings**, open **See it on your phone**. It uses Tailscale, which is free for personal use.

1. Install Tailscale on the computer from tailscale.com/download, open it, and sign in.
2. Install the Tailscale app on your phone, and sign in with the same account.
3. In the app's Settings, click **Turn on**. The first time, Tailscale may ask you to approve it on its page. Do that, then click **Turn on** again.
4. Open the address it shows on your phone.

The phone can only look. It can't buy, sell, stop a test, or change a rule, and it doesn't show your keys, email list, or alert link. Only your own Tailscale account can open it. The computer has to be on, with the app open. If you lose your phone, remove it on Tailscale's website, or click **Turn off**.

**Alerts:** in **Settings**, open **Alert if the bot stops** to connect Healthchecks.io, a free service that emails you if the app goes quiet for about 15 minutes. Quitting the app on purpose also triggers it.

**Sell something yourself:** click it under **Holding now** on Overview to see its details, then click **Sell**. It sells all of that holding. When the bot picks, it leaves that symbol alone for the number of days in **Days before buying something again** on the **Rules** tab, which starts at 7. Stocks can only be sold while the market is open. The SPY buy-and-hold test has no Sell button.

**What it made each day:** the top of the **Daily** page under **Results** lists every day with what the test made or lost, its value at the end of the day, and its total since the start. With **All tests** open, the tests are side by side. Days run from midnight to midnight, so coins count at night and on weekends. That's why today's number can differ from the one on Overview, which counts from the last market close. If nothing was saved on a day, because the app was closed, the next row covers it and says since when. You can download the list for a spreadsheet.

**Recap:** after the market closes at 3 pm Central, each running test gets a plain-English recap of its day: how it did next to SPY, what it bought and sold and why, what moved it most, and anything that went wrong. Before then, the tab shows the day so far. Pick an earlier day from the list.

**Insights:** this page, under **Results**, shows which holdings move together, so you can see if most of the money is really one bet. It also shows what each thing did for 14 days after it was sold, which helps show whether the bot sells too early.

**Total loss limit:** if a test falls 20% below where it started, the bot sells everything in it and stops. Change or turn off the limit on the **Rules** tab. Stocks can only be sold while the market is open, and a fast drop can go past the limit.

**Buy something back:** click **Buy again** under **Sold recently** on Overview, or in **After the bot sold** on Insights. You choose the amount. The test's limits still apply, and the bot looks after it with the usual sell rules.

**Hard stops:** for each holding, the bot leaves a sell order at Alpaca at your loss level. It can sell even if this computer is off. Limits: stock stops last one trading day, so the app has to run each trading day to renew them. Stocks can open below the stop and sell for less. A coin's price can fall straight past its stop without selling, and then the bot sells it at its next check, if it is running. Stopping the bot leaves the stops in place. Ending a test removes them.

**Safety checks:** the bot needs two bad readings in a row before a loss limit sells everything, skips anything whose price changed more than 25% since the day before, limits how many buys it makes in a day, and does nothing if Alpaca's account details look wrong.

**Optional, on the Rules tab:** "Sell everything after the daily loss limit" also pauses the test until the next day. "Buy less of things that swing more" cuts the buy size for jumpy stocks and coins to as little as a quarter.

**Buy your own choices:** click **Buy a stock or coin** on Overview to buy something once. The bot watches it for your up, down, and loss rules.

**Is the market open?** The top of every page says whether the stock market is open or closed, and when that changes next, in your own time. It knows about holidays and days that close early. Coins trade all day, every day. The label goes away if the app can't reach Alpaca.

**Market:** this tab shows live prices that update every 5 seconds. Search any US stock or fund Alpaca trades, or look at the busiest, the biggest gainers and losers, coins, or all stocks page by page. Click the star to build a watchlist, a symbol for its graph, or **Buy** to buy it in one of your tests. Free Alpaca accounts get live stock trades from one exchange (IEX), so prices for small stocks can be out of date.

**Graphs:** click any stock or coin symbol to see its price for the day, week, month, or year. If the bot holds it, the graph also shows what it paid and where it sells. Triangles mark buys and sells.

**Who picks:** choose **The bot picks**, **Both**, or **I pick** on the **Rules** tab. With Both, the bot picks and also buys your list once a week. For your list, add or remove stocks and coins by symbol, such as AAPL or BTC. If you remove one the bot still holds, it stops buying it, but the sell rules still apply.

**Share a test's settings:** on the **Rules** tab, **Export settings** saves the rules as a file. Someone with this version can load it in **New test** with **Import a settings file**. The file never includes keys, account details, holdings, or trades.

**Revert to original settings:** on the **Rules** tab, puts a test back to the rules it was created with. It works for tests created in version 36 or later. The original selling rules also apply to what the test holds, so it may sell some of it.

**Worth checking:** the app warns you when rules don't add up, such as a limit that can't be reached. These are only warnings.

**Light or dark:** choose under **Appearance** in **Settings**.

## How the bot picks

There are two strategies. Choose one for each test in **New test** or on the **Rules** tab. Changing it also changes the selling rules for what the test already holds.

### Momentum

Once an hour it looks at the 100 busiest US stocks (while the market is open) and Alpaca's coins, and ranks them by how much they rose over the last 20 daily prices. It buys the top ones it doesn't already hold, up to the limits below. It skips stocks under $5, leveraged and inverse funds, coins pegged to the dollar, and anything already up more than 60%.

It sells when the up or down percent below is reached, or when the 20-day trend turns negative. Then it leaves that symbol alone for a while, 7 days unless you change it on the **Rules** tab.

### Buy the dip

Every 15 minutes while the market is open, it looks at the same 100 stocks and buys ones that are down 3% or more today but still above their 50-day average, biggest drop first. It sells at 4% up, 6% down, or after 10 trading days. You can change all of these numbers. It doesn't buy coins, and it doesn't check the news, so it can buy something that fell for a good reason.

### Risk level

Risk here means how much a price jumps from day to day. It affects only new buys.

- **Safe:** the calmest third of the stocks, plus SPY, VTI, and DIA. No coins.
- **Moderate:** the middle third, and at most one coin.
- **Aggressive:** all of them. This is how every test worked before risk levels were added.

Safe can still lose money.

Both strategies are simple test rules, not predictions. Things that have been rising can fall quickly, and things that have fallen can keep falling.

## Taxes

Paper trading is fake money, so you owe nothing. The **Taxes** page under **Results** estimates what the same trades could cost in US income tax if the money were real, for one test or all of them, by year.

- Save your own federal bracket, long-term rate, and state rate. Until then it uses example rates.
- It uses Alpaca's own record of each trade, and counts the oldest shares as sold first.
- Things held a year or less are taxed at your normal bracket. Things held over a year usually get a lower rate.
- **The 30-day rule:** if a stock is sold at a loss and the same one is bought within 30 days before or after, the loss doesn't count yet. It moves into the cost of the new shares. As of December 2026 this doesn't cover coins, but Congress is considering a change.
- **Download for a spreadsheet** saves the list of sales. It is practice only, not a tax record.
- It leaves out dividends and extra taxes on high incomes. It is an estimate, not tax advice.

## Rules

These are placeholders, not recommendations. Change them on the **Rules** tab and click **Save rules**. **Simple** shows the main choices, and **All settings** shows everything. They apply only to the test you are looking at. The bot uses them at its next check. Each test keeps them in its own `config.json`, inside the `tests` folder:

| Setting | Meaning |
|---|---|
| `symbols` | What to trade when you pick, such as `["SPY", "BTC/USD"]`. Easier to change in the app |
| `auto_pick` | `true` if the bot picks, `false` if you do |
| `auto_max_stocks`, `auto_max_coins` | The most stocks and coins the bot holds at once |
| `weekly_buy_dollars` | Dollars per buy: each bot pick, or each of your symbols once a week |
| `sell_if_up_percent` | Sells everything it holds in a symbol after this gain |
| `trail_percent` | Lets winners run. Once something is up enough, the bot keeps it and sells when it drops this much from its highest price. 0 sells right away |
| `sell_if_down_percent` | Sells everything it holds in a symbol after this loss |
| `max_dollars_per_symbol` | Stops buying a symbol at this total |
| `max_total_dollars` | Stops all buying at this total across everything. The bot also never spends more than the account's cash |
| `daily_loss_limit_dollars` | Stops buying for the day if the account falls this much |
| `total_loss_percent` | Sells everything and stops the test after this total loss. 0 turns it off |
| `auto_group_percent` | When the bot picks: the most, as a percent of `max_total_dollars`, in things that move together. 100 is no limit |
| `auto_wait_days` | Days the bot waits before buying back something it sold. 0 means it can buy it at the next scan |
| `max_buys_per_day` | The most buys the bot makes in a day |
| `broker_stops` | Keeps hard stops at Alpaca |
| `daily_loss_sells` | Sells everything and pauses for the day after the daily loss limit |
| `auto_size_by_risk` | Smaller buys for things that swing more |
| `also_mine` | With `auto_pick`, also buys your list once a week |
| `strategy` | `momentum` or `dip` |
| `risk_level` | `safe`, `moderate`, or `aggressive` |
| `dip_percent` | Buy the dip: how far a stock must be down today |
| `hold_days` | Buy the dip: trading days before it sells anyway |
| `check_every_seconds` | How often it checks |

Use each paper account only for its own test. It treats any shares of its symbols in the account as its own.

## Reading the results

- Real results would differ. Paper trading leaves out dividends, fees, and some price slippage.
- A month is enough to see whether the bot works, not whether the rules make money.
- The daily loss limit only stops new buying unless you turn on "Sell everything after the daily loss limit".
- The bot can only sell while it is running and, for stocks, while the market is open. Hard stops at Alpaca are the exception.

## Troubleshooting

- **"python is not recognized":** try `py app.py`, or reinstall Python with "Add Python to PATH" ticked.
- **Certificate error on a Mac:** open Applications, then the Python folder, and double-click "Install Certificates.command".
- **"Alpaca rejected the keys":** make sure they came from the paper account. A new test needs the keys of an account no other test is using.
