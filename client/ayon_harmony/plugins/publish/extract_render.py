import json
import os
import tempfile
import subprocess

import pyblish.api
import clique

from ayon_core.pipeline.publish import PublishError, KnownPublishError


def _render_inline_script(node_path: str, output_path: str) -> str:
    """Build the Harmony pre-render script for one Write node."""
    node_literal = json.dumps(node_path)
    output_literal = json.dumps(output_path)
    return (
        "node.getNodes(['WRITE']).forEach(function(write_node){"
        "node.setEnable(write_node, false);});"
        f"node.setEnable({node_literal}, true);"
        f"node.setTextAttr({node_literal}, 'DRAWING_NAME', 1, "
        f"{output_literal});"
    )


class ExtractRender(pyblish.api.InstancePlugin):
    """Produce a flattened image file from instance.
    This plug-in only takes into account the nodes connected to the composite.
    """

    label = "Extract Render"
    # TODO remove decrement after ayon-core ExtractThumbnailFromSource
    #   is set later
    order = pyblish.api.ExtractorOrder - 0.45
    hosts = ["harmony"]
    families = ["render.local"]

    def process(self, instance):
        # Collect scene data.
        application_path = instance.context.data.get("applicationPath")
        scene_path = instance.context.data.get("scenePath")
        frame_rate = instance.context.data.get("frameRate")
        # real value from timeline
        frame_start = instance.context.data.get("frameStartHandle")
        frame_end = instance.context.data.get("frameEndHandle")
        audio_path = instance.context.data.get("audioPath")

        if audio_path and os.path.exists(audio_path):
            self.log.info(f"Using audio from {audio_path}")
            instance.data["audio"] = [{"filename": audio_path}]

        instance.data["fps"] = frame_rate

        # Set output path to temp folder.
        path = tempfile.mkdtemp()

        node = instance.data["setMembers"][0]
        filename = instance.data["name"]
        # Add underscode if basename ends with digits to make sure frame
        #   number is separated from the name.
        if filename[-1].isdigit():
            filename += "_"
        inline_script = _render_inline_script(node, f"{path}/{filename}")

        # Execute rendering. Ignoring error cause Harmony returns error code
        # always.

        args = [
            application_path, "-batch",
            "-frames", str(frame_start), str(frame_end),
            "-preRenderInlineScript", inline_script,
            scene_path
        ]
        self.log.info(f"running: {' '.join(args)}")
        proc = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.PIPE
        )
        stdout, _stderr = proc.communicate()
        self.log.info("Click on the line below to see more details.")
        self.log.info(stdout.decode("utf-8"))

        # Collect rendered files.
        self.log.debug(f"collecting from: {path}")
        files = os.listdir(path)
        if not files:
            raise PublishError(
                "No rendered files found, render failed."
            )

        self.log.debug(f"files there: {files}")
        collections, remainder = clique.assemble(files, minimum_items=1)
        if remainder:
            member = instance.data["setMembers"][0]
            raise KnownPublishError(
                f"There should not be a remainder for {member}: {remainder}"
            )

        thumbnail_source = os.path.join(path, list(collections[0])[0])
        instance.data["thumbnailSource"] = thumbnail_source

        # Select the main render collection:
        # 1. Iterate collections in reverse order (prioritizes later outputs)
        # 2. Choose first collection with multiple files
        # 3. If none have multiple files, use the last collection
        # This ensures thumbnails/previews don't override main renders
        self.log.debug(f"available collections: {collections}")
        if len(collections) > 1:
            for col in reversed(collections):
                if len(col.indexes) > 1:
                    collection = col
                    break
            else:
                # If no collection has more than 1 file, use the last one
                collection = collections[-1]
        else:
            # If there is only one collection, use it
            collection = collections[0]
        if collection is None:
            raise KnownPublishError(
                "Failed to find a collection with multiple files."
            )

        self.log.debug(
            f"Selected collection: {collection} "
            f"with {len(collection.indexes)} files"
        )

        # Generate representations
        extension = collection.tail[1:]
        files = list(collection)
        representation = {
            "name": extension,
            "ext": extension,
            "files": files if len(files) > 1 else files[0],
            "stagingDir": path,
            "tags": ["review"],
            "fps": frame_rate
        }
        representations = [representation]

        instance.data["representations"] = representations

        if audio_path and os.path.exists(audio_path):
            instance.data["audio"] = [{"filename": audio_path}]

        # Required for extract_review plugin (L222 onwards).
        instance.data["frameStart"] = frame_start
        instance.data["frameEnd"] = frame_end
        instance.data["fps"] = frame_rate

        self.log.info(f"Extracted {instance} to {path}")
