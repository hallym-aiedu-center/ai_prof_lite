"""Existing provider definitions shared by account settings and credential writes."""

from core.config import openai_key_mode


PROVIDERS = {
    "openai": {
        "title": "OpenAI",
        "description": "Responses, Realtime, Image, Audio API",
        "credential_type": "api_key",
        "secret_label": "API Key",
        "secret_placeholder": "sk-...",
    },
    "moodle": {
        "title": "Moodle",
        "description": "LMS REST Web Service",
        "credential_type": "webservice_token",
        "secret_label": "Web Service Token",
        "secret_placeholder": "Moodle token",
    },
}


def visible_providers() -> dict:
    if openai_key_mode() == "server":
        return {key: value for key, value in PROVIDERS.items() if key != "openai"}
    return PROVIDERS
