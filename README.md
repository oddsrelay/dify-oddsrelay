# OddsRelay for Dify

**Author:** oddsrelay
**Version:** 0.1.0
**Type:** tool

Sports betting odds for Dify: UK and Irish bookmakers matched to exchange lay prices, and raw odds in 20 more regions.
The plugin gives a Dify agent, chatflow or workflow three tools that only read the OddsRelay odds API. It is made by the
OddsRelay team, who run that API.

Use it for a chat that answers with football, horse racing, tennis or NBA odds, an odds comparison, an arbitrage finder,
or an oddsmatcher for matched betting.

## Setup

1. Sign up at [app.oddsrelay.io/signup](https://app.oddsrelay.io/signup) and copy your API key from the dashboard.
   Free gives you 50,000 tokens for 14 days from sign-up, with no card, then no tokens until you choose a plan, on the
   same key.
2. In Dify, install the plugin, open **Tools**, choose **OddsRelay** and paste the key. Dify checks it with one call
   that costs no tokens. **Token limit**, under the key, is the most one call may cost.
3. Add one of the tools below to an agent, or as a node in a chatflow or workflow.

Paid plans are for personal use. Any business, even one using the data only in-house, and any product that serves
other people runs on Enterprise; a business can try the data on Free first.

## Tools

| Tool | What it reads | Tokens |
|---|---|---|
| Matched odds | One matched board (standard, 2up, dutching, each-way, extra place or best odds guaranteed) for the sports you name: UK and Irish bookmakers' back prices beside exchange lay prices, except on dutching, which has back prices alone, the exchanges' among them | priced first |
| Raw odds | Each bookmaker's own prices, for the events of a sport or for the events you name by id, in the region you name, in play too when you ask | priced first |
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

For one match, one competition or one day at every bookmaker, ask **Lookup** for the events (`soccer`, with a start and an
end time), then put the ids you want in **Raw odds**, in **Event ids**, with the market `h2h`.

For prices abroad, name a region in both, such as `us` with the sport `basketball_nba`. **Lookup** lists the region codes.
The matched boards and the exchanges are for the UK and Ireland (`uk`) only.

In **Lookup**, a name marked `shared` is used by several competitions: `soccer_premier_league` reads the matches of every
league called Premier League, `soccer_english_premier_league` only England's.

Market names differ too. **Raw odds** takes names such as `h2h`, `handicap`, `over_under` and `btts`, and
`outright_winner` for racing and golf. An exchange's lay prices for `h2h` are under `h2h_lay`; under `outright_winner`
they sit beside its back prices. In **Matched odds** the names change with the sport: over and under is `totals` in
football and `over_under_points` in basketball, and a horse race's winner is `win`. **Lookup** lists them as
`matched_markets` when you name the sport.

In an agent, ask in plain words: "Compare the match prices at Paddy Power and William Hill for tonight's football."

## Tokens

Each odds tool asks the API what a call would cost before making it. Asking is free.

- **Token limit** is the most one call may cost, 500 until you change it. A call priced above it is not made and nothing
  is spent. It is kept beside the API key, not in the tools, so a model cannot change it. It limits each call, not the
  whole run.
- **Price only** stops after asking and returns the price: `{"quote": {"cost": ..., "remaining": ...}}`. **Raw odds** then
  buys a few events at a time and each part is rounded up, so the call can come to a few tokens more, but never above your
  limit. A reply that is full sooner costs less.
- In **Raw odds**, fewer bookmakers or markets lower the price, but one competition, one day or only what is in play costs as
  much as the whole sport. List those events with **Lookup**, which is free and marks the ones that have started, and put
  their ids in **Event ids**: you then pay for those events alone.
- In **Matched odds**, fewer bookmakers or markets can lower the price of the standard and dutching boards. The other boards
  cost the same whatever you name, and the start times and the number of events never change a board's price.

Each reply says what the call cost and what is left.

## Replies

Each tool returns JSON. A reply stops at the number of rows you set, or sooner when it is full: name fewer markets and
bookmakers to see more events at once. When there is more, it carries a `next_cursor`: put it in **Next page** exactly as it
is, with the other fields unchanged.

- **Raw odds**: a next page is priced like any other call, and shows only events you have not seen.
- **Matched odds**: a next page reads the board again, at its full price.
- **Lookup**: the next page of events is free. A list of competitions has no next page: add a word to the search.

Go on without a long pause: a place in a sport's list is kept for five minutes. An event too long for one reply says in
`more` what was left out.

A failed call fails the node, with the API's reason in the message. After an unknown bookmaker, sport or market, the
message lists the ones the API accepts. A `note` in **Raw odds** names the markets that none of the events has, and the ids
that are no longer on the board.

## Connection

The plugin calls one address, `https://api.oddsrelay.io`, over HTTPS. A self-hosted Dify needs to reach it. Your key
travels in the `Authorization` header, never in a URL.

## Privacy

See [PRIVACY.md](PRIVACY.md) and the [OddsRelay privacy policy](https://oddsrelay.io/privacy).

## Source and contact

- Source code: https://github.com/oddsrelay/dify-oddsrelay (MIT licence)
- API documentation: https://oddsrelay.io/docs
- Contact: hello@oddsrelay.io
