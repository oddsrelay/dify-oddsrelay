# Changelog

## 0.1.0 (unreleased)

The first version, built on the `oddsrelay` Python client and the OddsRelay API's OpenAPI document `2026-07-08`.

- Three tools that only read: Matched odds, Raw odds and Lookup.
- The odds tools price each call first. "Price only" stops there; the token limit, kept beside the API key where a model
  cannot change it, refuses a call priced above it.
- Raw odds reads a sport, or the events named by id. It buys a few events at a time and stops when the reply is full.
- Lookup finds a competition by a few words of its name, and lists its events with their ids. It costs no tokens.
- The key and the token limit are checked when they are saved, with a call that costs no tokens.
