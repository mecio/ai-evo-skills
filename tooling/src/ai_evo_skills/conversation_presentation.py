"""Core presentation metadata stays outside catalog inputs unless explicitly declared."""
from .input_contract import normalize_inputs


def attach_presentation(plan, language=None, adapter=None):
    metadata = {k: v for k, v in (("response_language", language), ("output_adapter", adapter)) if v is not None}
    if language is not None and language not in ("en", "it"):
        raise ValueError("unsupported conversation language")
    if adapter is not None and adapter not in ("cli", "discord"):
        raise ValueError("unsupported conversation output adapter")
    application = plan["application"]
    contract = application.get("input_contract")
    inputs = dict(plan["with"])
    if contract is not None:
        properties = contract["input_schema"].get("properties", {})
        inputs.update({key: value for key, value in metadata.items() if key in properties})
        normalize_inputs(contract, inputs)
    plan["with"] = inputs
    application["conversation_presentation"] = metadata
