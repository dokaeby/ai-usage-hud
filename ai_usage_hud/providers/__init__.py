"""Provider data sources — Python port of Phosphor's Sources/Phosphor providers.

Each module exposes source classes whose ``fetch()`` returns a
``model.ProviderSnapshot`` (``custom.CustomSource`` and the demo source return
lists). All network access goes through ``http_util``; all subprocess access
through ``shell``. No Qt imports here.
"""
