"""Use mini's native action parser with a single pre-authorized text-only transport."""

import litellm
from b_budget import MODEL, LimitReached, PaidClient, ProviderError

from minisweagent.exceptions import LimitsExceeded
from minisweagent.models.litellm_model import LitellmModel
from minisweagent.models.utils.actions_toolcall import BASH_TOOL


class MeteredMini(LitellmModel):
    abort_exceptions = [*LitellmModel.abort_exceptions, ProviderError, LimitsExceeded]

    def __init__(self, client: PaidClient, config: dict):
        super().__init__(
            model_name="openai/" + MODEL,
            observation_template=config["observation_template"],
            format_error_template=config["format_error_template"],
        )
        self.client = client

    def _query(self, messages, **kwargs):
        try:
            result = self.client.complete(messages, [BASH_TOOL])
        except LimitReached as exc:
            raise LimitsExceeded(
                {
                    "role": "exit",
                    "content": str(exc),
                    "extra": {"exit_status": "CostReservationLimit", "submission": ""},
                }
            ) from None
        return litellm.ModelResponse(**result)

    def _calculate_cost(self, response):
        return {"cost": self.client.last_cost}
