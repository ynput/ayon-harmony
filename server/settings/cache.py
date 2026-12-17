from ayon_server.settings import BaseSettingsModel, SettingsField


def conflict_source_enum():
    return [
        {"value": "local", "label": "Use Local"},
        {"value": "server", "label": "From Server"},
    ]


class HarmonyCacheCleanupSettings(BaseSettingsModel):
    """Removal of local caches that are no longer used."""

    enabled: bool = SettingsField(
        default=True,
        title="Cleanup on launch",
        description=(
            "Remove locally cached scenes under `~/.ayon/harmony` that have "
            "not been modified for longer than the cleanup delay."
        )
    )

    delay_days: int = SettingsField(
        default=30,
        ge=1,
        title="Cleanup delay (days)",
        description=(
            "Number of days a local cache must stay untouched before it is "
            "removed on launch."
        )
    )


class HarmonyCacheSettings(BaseSettingsModel):
    """Local cache of opened scenes."""

    force_default: bool = SettingsField(
        default=False,
        title="Force conflict source",
        description=(
            "When a newer local version is detected, "
            "instead of prompting a dialog, always use "
            "local or pull from server"
        )
    )

    cache_default_source: str = SettingsField(
        "server",
        enum_resolver=conflict_source_enum,
        title="Conflict source",
        description=(
            "Use Local will always pull from locally cached file "
            "if it's newer. From server will attempt to get a known version "
            "from server."
        )
    )

    cleanup: HarmonyCacheCleanupSettings = SettingsField(
        default_factory=HarmonyCacheCleanupSettings,
        title="Cleanup of unused caches",
    )
