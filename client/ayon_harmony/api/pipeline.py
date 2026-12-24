import os
from pathlib import Path
import logging
import json
from qtpy import QtWidgets

from ayon_core import style
from ayon_core.tools.utils.host_tools import (
    show_scene_inventory,
    show_workfiles,
)
import pyblish.api

from ayon_core.lib import is_headless_mode_enabled, register_event_callback
from ayon_core.host import (
    HostBase,
    IWorkfileHost,
    ILoadHost,
    IPublishHost,
)
from ayon_core.pipeline import (
    register_loader_plugin_path,
    register_creator_plugin_path,
    register_workfile_build_plugin_path,
    deregister_loader_plugin_path,
    deregister_creator_plugin_path,
    deregister_workfile_build_plugin_path,
    AVALON_CONTAINER_ID,
    AYON_CONTAINER_ID,
)
from ayon_core.pipeline.load import get_outdated_containers
from ayon_core.pipeline.context_tools import (
    get_current_folder_entity,
    get_current_task_entity,
)

from ayon_harmony import HARMONY_ADDON_ROOT
import ayon_harmony.api as harmony

from .lib import (
    ProcessContext,
    get_expected_settings,
    get_invalid_scene_settings,
    get_scene_data,
    is_temp_workfile,
    open_empty_workfile,
    set_scene_data,
)
from .workio import (
    open_file,
    save_file,
    current_file,
    has_unsaved_changes,
    file_extensions,
)

log = logging.getLogger("ayon_harmony")


PLUGINS_DIR = os.path.join(HARMONY_ADDON_ROOT, "plugins")
PUBLISH_PATH = os.path.join(PLUGINS_DIR, "publish")
LOAD_PATH = os.path.join(PLUGINS_DIR, "load")
CREATE_PATH = os.path.join(PLUGINS_DIR, "create")
INVENTORY_PATH = os.path.join(PLUGINS_DIR, "inventory")
WORKFILE_BUILD_PATH = os.path.join(PLUGINS_DIR, "workfile_build")


class HarmonyHost(HostBase, IWorkfileHost, ILoadHost, IPublishHost):
    name = "harmony"
    supports_new_workfile = True

    _context_key = "AYON_context"

    def install(self):
        """Install Pype as host config."""
        print("Installing AYON Harmony Host ...")

        pyblish.api.register_host("harmony")
        pyblish.api.register_plugin_path(PUBLISH_PATH)
        register_loader_plugin_path(LOAD_PATH)
        register_creator_plugin_path(CREATE_PATH)
        register_workfile_build_plugin_path(WORKFILE_BUILD_PATH)

        register_event_callback("application.launched", application_launch)

    def uninstall(self):
        pyblish.api.deregister_plugin_path(PUBLISH_PATH)
        deregister_loader_plugin_path(LOAD_PATH)
        deregister_creator_plugin_path(CREATE_PATH)
        deregister_workfile_build_plugin_path(WORKFILE_BUILD_PATH)

    def open_workfile(self, filepath):
        return open_file(filepath)

    def save_workfile(self, filepath=None):
        return save_file(filepath)

    def create_new_workfile(self, new_workfile_context):
        open_empty_workfile()

    def get_current_workfile(self):
        return current_file()

    def workfile_has_unsaved_changes(self):
        return has_unsaved_changes()

    def get_workfile_extensions(self):
        return file_extensions()

    def get_containers(self):
        return ls()

    def get_context_data(self):
        return get_scene_data().get(self._context_key, {})

    def update_context_data(self, data, changes):
        scene_data = get_scene_data()
        context_data = scene_data.setdefault(self._context_key, {})
        context_data.update(data)
        set_scene_data(scene_data)


def set_scene_settings(settings):
    """Set correct scene settings in Harmony.

    Args:
        settings (dict): Scene settings.

    """
    harmony.send(
        {"function": "AyonHarmony.setSceneSettings", "args": settings})


def get_current_context_settings():
    """Get settings on current task from server.

    Returns:
        dict[str, Any]: Scene data.

    """
    task_attributes = get_current_task_entity()["attrib"]
    return {
        "fps": task_attributes.get("fps"),
        "frameStart": task_attributes.get("frameStart"),
        "frameEnd": task_attributes.get("frameEnd"),
        "handleStart": task_attributes.get("handleStart"),
        "handleEnd": task_attributes.get("handleEnd"),
        "resolutionWidth": task_attributes.get("resolutionWidth"),
        "resolutionHeight": task_attributes.get("resolutionHeight"),
    }


def ensure_scene_settings():
    """Apply current task settings to the current Harmony scene."""
    settings = get_current_context_settings()
    missing = [key for key, value in settings.items() if value is None]
    if missing:
        harmony.send({
            "function": "AyonHarmony.message",
            "args": "Missing attributes:\n" + "\n".join(missing),
        })
        return

    set_scene_settings(get_expected_settings(settings))


def _prompt_simple_choice(
    title, text, accept_label, reject_label, informative_text=None
):
    """Show a modal warning dialog with two choices.

    Returns:
        bool: True if the accept button was clicked, False otherwise
            (including when skipped in headless mode).
    """
    if is_headless_mode_enabled():
        return False

    msg_box = QtWidgets.QMessageBox()
    msg_box.setStyleSheet(style.load_stylesheet())
    msg_box.setIcon(QtWidgets.QMessageBox.Warning)
    msg_box.setWindowTitle(title)
    msg_box.setText(text)
    if informative_text:
        msg_box.setInformativeText(informative_text)

    accept_button = msg_box.addButton(
        accept_label, QtWidgets.QMessageBox.AcceptRole
    )
    msg_box.addButton(reject_label, QtWidgets.QMessageBox.RejectRole)
    msg_box.setDefaultButton(accept_button)
    msg_box.setModal(True)
    msg_box.exec_()

    return msg_box.clickedButton() == accept_button


def prompt_outdated_containers():
    """Show outdated containers warning with option to open Scene Inventory."""
    if _prompt_simple_choice(
        title="Outdated Containers",
        text="There are outdated containers in the scene.",
        accept_label="Manage",
        reject_label="Dismiss",
    ):
        show_scene_inventory()


def prompt_new_workfile():
    """Prompt user that they are working on the temporary workfile."""
    if _prompt_simple_choice(
        title="New Workfile",
        text="You are working on a new, unsaved workfile.",
        accept_label="Open Workfiles Window",
        reject_label="Ignore",
        informative_text=(
            "Open the Workfiles window to save it, or continue working "
            "on the temporary scene."
        ),
    ):
        show_workfiles(save=True)


def prompt_scene_settings(invalid_settings: dict) -> None:
    """Ask whether to apply task scene settings to the scene.

    Args:
        invalid_settings (dict): Setting name mapped to (expected, found).

    """
    details = "\n".join(
        f"{key} expected: {expected}  found: {found}"
        for key, (expected, found) in invalid_settings.items()
    )
    if _prompt_simple_choice(
        title="Scene Settings",
        text="Scene settings differ from the task settings.",
        accept_label="Apply Task Settings",
        reject_label="Keep Current",
        informative_text=details,
    ):
        ensure_scene_settings()


def ensure_scene_settings_on_open() -> None:
    """Apply or confirm scene settings when a scene is opened.

    New scenes get the task settings applied automatically. Existing
    workfiles show a dialog when their settings differ from the task.
    """
    invalid_settings = get_invalid_scene_settings(
        get_current_context_settings(),
        get_current_task_entity()["name"],
        get_current_folder_entity()["path"],
    )
    if not invalid_settings:
        return

    if is_headless_mode_enabled():
        details = "\n".join(
            f"{key} expected: {expected}  found: {found}"
            for key, (expected, found) in invalid_settings.items()
        )
        log.warning("Scene settings differ from task settings:\n%s", details)
        return

    if not current_file():
        ensure_scene_settings()
        return

    ProcessContext.execute_in_main_thread(
        lambda: prompt_scene_settings(invalid_settings)
    )


def check_inventory():
    """Check is scene contains outdated containers.

    If it does it will colorize outdated nodes and optionally display a
    warning dialog.
    """

    outdated_containers = get_outdated_containers()
    if not outdated_containers:
        return

    # Colour nodes.
    outdated_nodes = []
    for container in outdated_containers:
        if container["loader"] == "ImageSequenceLoader":
            outdated_nodes.append(
                harmony.find_node_by_name(container["name"], "READ")
            )
    harmony.send({"function": "AyonHarmony.setColor", "args": outdated_nodes})

    ProcessContext.execute_in_main_thread(prompt_outdated_containers)


def application_launch(event):
    """Event that is executed after Harmony is launched."""
    # fills AYON_HARMONY_JS
    ayon_harmony_path = Path(__file__).parent.parent / "js" / "AyonHarmony.js"
    ayon_harmony_js = ayon_harmony_path.read_text()

    # go through js/creators, loaders and publish folders and load all scripts
    script = ""
    for item in ["creators", "loaders", "publish"]:
        dir_to_scan = Path(__file__).parent.parent / "js" / item
        for child in dir_to_scan.iterdir():
            script += child.read_text()

    # send scripts to Harmony
    harmony.send({"script": ayon_harmony_js})
    harmony.send({"script": script})
    inject_ayon_js()

    ensure_scene_settings_on_open()
    check_inventory()

    if is_temp_workfile(ProcessContext.workfile_path):
        ProcessContext.execute_in_main_thread(prompt_new_workfile())


def export_backdrop_as_template(backdrop, filepath):
    """Export Backdrop as Template (.tpl) file.

    Args:
        backdrop (list): Backdrop to export.
        filepath (str): Path where to save Template.
    """
    harmony.send({
        "function": "AyonHarmony.exportBackdropAsTemplate",
        "args": [
            backdrop,
            os.path.basename(filepath),
            os.path.dirname(filepath)
        ]
    })


def inject_ayon_js():
    """Inject AyonHarmonyAPI.js into Harmony."""
    ayon_harmony_js = Path(__file__).parent.joinpath("js/AyonHarmonyAPI.js")
    script = ayon_harmony_js.read_text()
    # send AyonHarmonyAPI.js to Harmony
    harmony.send({"script": script})


def is_container_data(data: dict) -> bool:
    """Return whether data is container data."""
    return data and data.get("id") in {AYON_CONTAINER_ID, AVALON_CONTAINER_ID}


def ls():
    """Yields containers from Harmony scene.

    Clean up scene data from orphaned containers.
    Look for backdrop metadata and add them to scene data if not registered.

    Yields:
        dict: container
    """
    resolve_duplicate_backdrops()

    scene_data = harmony.get_scene_data() or dict()

    containers_names = (
        harmony.get_all_top_names() | harmony.get_palettes_paths()
    )

    updated_scene_data = False
    for entity_name, entity_data in scene_data.copy().items():
        if not is_container_data(entity_data):
            continue

        # Filter orphaned containers
        if entity_name not in containers_names:
            del scene_data[entity_name]
            updated_scene_data = True

    for entity_name, entity_data in scene_data.items():
        if is_container_data(entity_data):
            clean_data = {k: v for k, v in entity_data.items()}
            ensure_metadata_in_backdrop(entity_name, {entity_name: clean_data})

    backdrop_metadata = read_metadata_from_backdrops()

    for entity_name, entity_data in backdrop_metadata.items():
        if entity_name not in scene_data:
            updated_scene_data = True
            scene_data[entity_name] = entity_data

        # Single yield point
    yielded_count = 0
    for entity_name, entity_data in scene_data.items():
        if not is_container_data(entity_data):
            continue

        if entity_name not in containers_names:
            continue
        if not entity_data.get("objectName"):
            entity_data["objectName"] = entity_data["name"]
        yielded_count += 1
        yield entity_data

    # Update scene data if cleaned
    if updated_scene_data:
        harmony.set_scene_data(scene_data)


def read_metadata_from_backdrops() -> dict:
    """Read metadata of templates from backdrop text fields.

    Looks for backdrops containing the AYON metadata marker in their
    description text, and parses the JSON metadata that follows it.

    Returns:
        dict: Dictionary with metadata.
    """

    func = """function readBackdropMetadata() {
        var backdrops = Backdrop.backdrops("Top");
        var results = [];
        for (var i = 0; i < backdrops.length; i++) {
            var desc = backdrops[i].description.text || "";
            var marker = "<AYON_METADATA/>";
            var markerIndex = desc.indexOf(marker);
            if (markerIndex !== -1) {
                var jsonStr = desc.substring(
                    markerIndex + marker.length
                ).trim();
                results.push(jsonStr);
            }
        }
        return results;
    }
    readBackdropMetadata"""

    response = harmony.send({"function": func})

    metadata_list = response["result"]

    metadata_dict = {}
    for i, entry in enumerate(metadata_list):
        parsed = json.loads(entry)
        metadata_dict |= parsed

    return metadata_dict


def ensure_metadata_in_backdrop(backdrop_name: str, metadata: dict):
    """Ensure AYON metadata is stored in a backdrop's text field.

    Looks for a backdrop matching the given name and checks if the
    marker is already present in its description. If not, appends the
    marker and the serialized metadata as JSON, separated by lines to
    keep it hidden from animators.

    Args:
        backdrop_name (str): Name of backdrop to write metadata into.
        metadata (dict): Metadata to store in the backdrop.
    """

    metadata_json = json.dumps(metadata).replace('"', '\\"')
    separator = "\\n" * 100

    harmony.send({"script": f"""
    var backdrops = Backdrop.backdrops("Top");
    for (var i = 0; i < backdrops.length; i++) {{
        if (backdrops[i].title.text === "{backdrop_name}") {{
            var currentText = backdrops[i].description.text || "";
            var marker = "<AYON_METADATA/>";
            var markerIndex = currentText.indexOf(marker);
            if (markerIndex === -1) {{
                backdrops[i].description.text = currentText +
                    "{separator}" + marker + "\\n" + "{metadata_json}";
                Backdrop.setBackdrops("Top", backdrops);
                MessageLog.trace(
                    "Metadata ensured in backdrop: " +
                    backdrops[i].title.text
                );
            }}
        }}
    }}
    """})


def resolve_duplicate_backdrops() -> list:
    """Rename backdrops sharing an identical exact name.

    Returns:
        list: List of [old_name, new_name] pairs, one per backdrop
            that was renamed. Empty list if no duplicates were found.
    """
    function_name = (
        "AyonHarmony.Loaders.TemplateLoader."
        "resolveDuplicateBackdropTitles"
    )
    response = harmony.send(
        {
            "function": function_name,
            "args": [],
        }
    )
    renames = response["result"]

    for old_name, new_name in renames:
        _move_metadata_key(old_name, new_name)

    return renames


def _move_metadata_key(old_name: str, new_name: str):
    """Move a backdrop's metadata entry from old_name to new_name key,
    and update the "name"/"objectName" fields inside that entry to
    match the new key.

    Args:
        old_name (str): Old name of backdrop.
        new_name (str): New name after resolving duplicates.
    """

    harmony.send({"script": f"""
    var backdrops = Backdrop.backdrops("Top");
    for (var i = 0; i < backdrops.length; i++) {{
        if (backdrops[i].title.text === "{new_name}") {{
            var desc = backdrops[i].description.text || "";
            var marker = "<AYON_METADATA/>";
            var idx = desc.indexOf(marker);
            if (idx !== -1) {{
                var prefix = desc.substring(0, idx + marker.length);
                try {{
                    var metadata = JSON.parse(
                        desc.substring(idx + marker.length).trim()
                    );
                    if (metadata["{old_name}"]) {{
                        metadata["{new_name}"] = metadata["{old_name}"];
                        delete metadata["{old_name}"];

                        // Keep "name"/"objectName" in sync with the new
                        // key, so they stop pointing at a stale/shared
                        // value once this entry has been renamed.
                        metadata["{new_name}"]["name"] = "{new_name}";
                        if (metadata["{new_name}"]["objectName"]) {{
                            metadata["{new_name}"]["objectName"] =
                                "{new_name}";
                        }}

                        backdrops[i].description.text =
                            prefix + "\\n" + JSON.stringify(metadata);
                        Backdrop.setBackdrops("Top", backdrops);
                    }}
                }} catch (e) {{}}
            }}
        }}
    }}
    """})


def containerise(name,
                 namespace,
                 node,
                 context,
                 loader=None,
                 suffix=None,
                 nodes=None):
    """Imprint node with metadata.

    Containerisation enables a tracking of version, author and origin
    for loaded product representations.

    Arguments:
        name (str): Name of resulting assembly.
        namespace (str): Namespace under which to host container.
        node (str): Node to containerise.
        context (dict): Loaded representation full context information.
        loader (str, optional): Name of loader used to produce this container.
        suffix (str, optional): Suffix of container, defaults to `_CON`.

    Returns:
        container (str): Path of container assembly.
    """
    if not nodes:
        nodes = []

    data = {
        "schema": "openpype:container-2.0",
        "id": AYON_CONTAINER_ID,
        "name": name,
        "namespace": namespace,
        "loader": str(loader),
        "representation": context["representation"]["id"],
        "nodes": nodes,
        "project_name": context["project"]["name"],
    }

    harmony.imprint(node, data)

    return node
