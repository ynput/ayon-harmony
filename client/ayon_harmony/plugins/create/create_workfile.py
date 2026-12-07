# -*- coding: utf-8 -*-
"""Creator plugin for creating workfiles."""
from ayon_core.lib import MaterialSymbolsIcon

from ayon_harmony.api.plugin import HarmonyAutoCreator


class CreateWorkfile(HarmonyAutoCreator):
    """Workfile auto-creator."""
    identifier = "io.ayon.creators.harmony.workfile"
    label = "Workfile"
    product_base_type = "workfile"
    product_type = product_base_type
    icon = MaterialSymbolsIcon("home_repair_service")

    default_variants = ["Main"]
    active_on_create = True

    # Placeholder node name for where we store the workfile data.
    # This does not create an actual Harmony node, but just uses this name
    # as key in the AYON Harmony scene data.
    _node_name = "__workfile__"
