# Changelog

## 0.1.0 (unreleased)

The first version, built on the `oddsrelay` Python client and the OddsRelay API's OpenAPI document `2026-07-08`.

- Four tools that only read: Matched odds, Raw odds, One event and Lookup.
- The three odds tools price each call first. "Price only" stops there; "Token limit" refuses a call priced above it.
- Long lists are cut to keep a reply short. Raw odds then goes on with the events not yet shown, and pays for those
  alone.
- Lookup finds a competition by a few words of its name.
- The key is checked when it is saved, with a call that costs no tokens.
