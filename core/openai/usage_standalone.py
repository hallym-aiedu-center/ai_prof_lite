"""Provider calls for standalone textbooks using separately supplied credentials.

These calls deliberately have no web account ledger. Web generation must use
TextbookUsage instead. Keep this module free of SDK and database imports so CLI
dry runs and mock clients remain usable without API dependencies.
"""


def generate_standalone_response(client, **kwargs):
    return client.responses.create(**kwargs)


def generate_standalone_image(client, **kwargs):
    return client.images.generate(**kwargs)
