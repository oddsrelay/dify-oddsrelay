from typing import Any

from dify_plugin import ToolProvider
from dify_plugin.errors.tool import ToolProviderCredentialValidationError
from oddsrelay import OddsRelay

from tools.shared import explain, token_limit


class OddsRelayProvider(ToolProvider):
    def _validate_credentials(self, credentials: dict[str, Any]) -> None:
        try:
            token_limit(credentials)
            OddsRelay(credentials.get("api_key")).usage()  # costs no tokens
        except Exception as err:
            raise ToolProviderCredentialValidationError(explain(err)) from None
