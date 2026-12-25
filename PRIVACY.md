# Privacy

The OddsRelay plugin for Dify is made by OddsRelay, who also run the API it reads.

## What the plugin sends

Each tool sends its requests to `https://api.oddsrelay.io`: for an odds call the first asks the price, and one is sent
again when the API says to slow down. A request carries your OddsRelay API key and the filters you or your model filled
in: board, sport, region, bookmakers, exchanges, markets, times, event ids and page. It carries nothing else from Dify:
no prompt, no conversation, no file and no user name. The plugin contacts no other service.

Do not type personal data into the filters. None of them needs any.

## What the plugin keeps

Nothing. It writes no file, and holds a reply only while it hands it to Dify. Your Dify server stores the API key and the
token limit among its tool credentials. It may keep each run in its own logs, and the message of a failed call, which can
repeat a filter you typed. The key is never in a message.

## What OddsRelay keeps

The API keeps a record of each call: an identifier of the key, the IP address the call came from, the browser or
program name, the product and region asked for, the filters, the time, the status, the reply's size and the tokens
used. It uses them to run and protect the service, count tokens and show your team its usage. The odds themselves hold
nothing about you or your users.

How long records are kept, who processes them and how to have yours removed: https://oddsrelay.io/privacy

## Contact

hello@oddsrelay.io
