# OddsRelay for Dify

**Author:** oddsrelay
**Version:** 0.1.0
**Type:** tool

UK and Irish bookmaker odds matched to exchange lay prices, and raw odds in 20 more regions. The plugin gives a Dify
agent, chatflow or workflow four tools that only read. It is made by the OddsRelay team, who run the API it reads.

## Setup

1. Sign up at [app.oddsrelay.io/signup](https://app.oddsrelay.io/signup) and copy your API key from the dashboard.
   Free gives you 50,000 tokens for 14 days from sign-up, with no card, then no tokens until you choose a plan, on the
   same key.
2. In Dify, install the plugin, open **Tools**, choose **OddsRelay** and paste the key. Dify checks it with one call
   that costs no tokens.
3. Add one of the tools below to an agent, or as a node in a chatflow or workflow.

Paid plans are for personal use. Any business, even one using the data only in-house, and any product that serves
other people runs on Enterprise; a business can try the data on Free first.

## Tools

| Tool | What it reads | Tokens |
|---|---|---|
| Matched odds | One matched board (standard, 2up, dutching, each-way, extra place or best odds guaranteed) for the sports you name: UK and Irish bookmakers' back prices beside exchange lay prices, except on dutching, which has bookmakers alone | priced first |
| Raw odds | Each bookmaker's own prices for the events of a sport, in the region you name, in play too when you ask | priced first |
| One event | One event's prices in the markets you name, by its id | priced first |
| Lookup | The sports and their competitions, the events of one sport with their ids, and the bookmaker, exchange and region keys | none |

## Usage

Start with **Lookup**, which costs nothing: it lists the sports, and with a few words in **Sport**, such as
`soccer england`, their competitions. Then, in **Matched odds**:

| Field | Value |
|---|---|
| Board | Standard |
| Sports | `soccer` (football) |
| Bookmakers | `paddy_power,william_hill` |
| Markets | `h2h` (the match result) |

For prices abroad, use **Raw odds** with a region, such as `us` with the sport `basketball_nba` and the market `h2h`.
**Lookup** lists the region codes. The matched boards and the exchanges are for the UK and Ireland (`uk`) only.

In **Lookup**, a name marked `shared` is used by several competitions: `soccer_premier_league` reads the matches of every
league called Premier League, `soccer_english_premier_league` only England's.

Market names differ too. **Raw odds** and **One event** take names such as `h2h`, `handicap`, `over_under` and `btts`, and
`outright_winner` for racing and golf. An exchange's lay prices for `h2h` are under `h2h_lay`; under `outright_winner`
they sit beside its back prices. In **Matched odds** the names change with the sport: over and under is `totals` in
football and `over_under_points` in basketball, and a horse race's winner is `win`. **Lookup** lists them as
`matched_markets` when you name the sport.

In an agent, ask in plain words: "Compare the match prices at Paddy Power and William Hill for tonight's football."

## Tokens

Each odds tool asks the API what a call would cost before making it. Asking is free.

- **Price only** stops there and returns the price: `{"quote": {"cost": ..., "remaining": ...}}`.
- **Token limit** is the most one call may cost, 500 until you change it. A call priced above it is not made and
  nothing is spent. It is a setting of the tool, so the model cannot raise it. It limits each call, not the whole run.
- Naming fewer bookmakers or markets usually lowers the price of raw odds and of the standard and dutching boards. One
  event is priced whole, whatever you name.

Each reply says what the call cost and what is left.

## Replies

Each tool returns JSON. A list stops at the number you set, or sooner to keep the reply short: name fewer markets and
bookmakers to see more events at once.

- **Raw odds** and the events in **Lookup** return `next_cursor` when there is more: put it in **Next page** with the
  other fields unchanged, and go on without a long pause, as the place in the list is kept for five minutes. A page of raw
  odds is priced like any other call. When a reply was cut short, the next ones buy only events you have not seen.
- The other lists say in `more` how many rows were left out. An event too long for one reply says there how many of its
  bookmakers were.

A failed call fails the node, with the API's reason in the message. After an unknown bookmaker, sport or market, the
message lists the ones the API accepts. When the events lack a market you named, a `note` in **Raw odds** and **One
event** says so, and **One event** names the bookmakers that do not price it.

## Connection

The plugin calls one address, `https://api.oddsrelay.io`, over HTTPS. A self-hosted Dify needs to reach it. Your key
travels in the `Authorization` header, never in a URL.

## Privacy

See [PRIVACY.md](PRIVACY.md) and the [OddsRelay privacy policy](https://oddsrelay.io/privacy).

## Source and contact

- Source code: https://github.com/oddsrelay/dify-oddsrelay (MIT licence)
- API documentation: https://oddsrelay.io/docs
- Contact: hello@oddsrelay.io
