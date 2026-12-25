from collections.abc import Generator
from typing import Any

from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage

from tools.shared import NOTHING, need, rows_wanted, spend, split, trim


class MatchedOddsTool(Tool):
    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage]:
        p = tool_parameters
        yield self.create_json_message(
            spend(
                self,
                p,
                lambda client, **price: client.odds(
                    need(p, "board", "standard")[0],
                    region="uk",  # the only region with matched boards; named, since an account may start in another
                    sports=need(p, "sports", "soccer"),
                    bookmakers=split(p.get("bookmakers")),
                    exchanges=split(p.get("exchanges")),
                    markets=split(p.get("markets")),
                    commence_time_from=p.get("commence_from") or None,
                    commence_time_to=p.get("commence_to") or None,
                    **price,
                ),
                lambda body: {
                    "processed_at": body["meta"].get("processed_at"),
                    **trim(body["data"], rows_wanted(p, 10), "events"),
                    **({} if body["data"] else {"note": NOTHING}),
                },
                "On the standard and dutching boards, naming fewer bookmakers, exchanges or markets can lower the "
                "price. The other boards cost the same whatever the filters, and the start times and limit never "
                "change a price.",
            )
        )
