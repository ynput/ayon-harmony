from __future__ import annotations

import json
import os
import tempfile
import time
import subprocess
from itertools import groupby
from pathlib import Path

import pyblish.api
import clique

from ayon_core.pipeline.publish import (
    AYONPyblishPluginMixin,
    KnownPublishError,
    PublishError,
    apply_plugin_settings_automatically,
    get_plugin_settings,
)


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


class ExtractRender(pyblish.api.InstancePlugin, AYONPyblishPluginMixin):
    """Produce a flattened image file from instance.
    This plug-in only takes into account the nodes connected to the composite.
    """

    label = "Extract Render"
    # TODO remove decrement after ayon-core ExtractThumbnailFromSource
    #   is set later
    order = pyblish.api.ExtractorOrder - 0.45
    hosts = ["harmony"]
    families = ["render.local"]
    settings_category = "harmony"

    render_chunk_size = 0
    render_retry_count = 1
    render_retry_budget = 1800

    @classmethod
    def apply_settings(cls, project_settings: dict) -> None:
        plugin_settings = get_plugin_settings(
            cls, project_settings, cls.log, "harmony"
        )
        apply_plugin_settings_automatically(cls, plugin_settings, cls.log)

    def process(self, instance: pyblish.api.Instance) -> None:
        # Collect scene data.
        application_path = instance.context.data.get("applicationPath")
        scene_path = instance.context.data.get("scenePath")
        frame_rate = instance.context.data.get("frameRate")
        # real value from timeline
        frame_start = int(instance.context.data["frameStartHandle"])
        frame_end = int(instance.context.data["frameEndHandle"])
        expected_frames = set(range(frame_start, frame_end + 1))
        audio_path = instance.context.data.get("audioPath")

        if audio_path and os.path.exists(audio_path):
            self.log.info(f"Using audio from {audio_path}")
            instance.data["audio"] = [{"filename": audio_path}]

        instance.data["fps"] = frame_rate

        # Set output path to temp folder.
        path = tempfile.mkdtemp()
        metadata_dir = Path(path) / "render_metadata"
        metadata_dir.mkdir()

        node = instance.data["setMembers"][0]
        filename = instance.data["name"]
        # Add underscode if basename ends with digits to make sure frame
        #   number is separated from the name.
        if filename[-1].isdigit():
            filename += "_"
        inline_script = _render_inline_script(node, f"{path}/{filename}")

        chunk_size = self.render_chunk_size
        chunks = (
            [
                (start, min(start + chunk_size - 1, frame_end))
                for start in range(frame_start, frame_end + 1, chunk_size)
            ]
            if chunk_size > 0
            else [(frame_start, frame_end)]
        )
        for chunk_index, (chunk_start, chunk_end) in enumerate(chunks):
            chunk_expected_frames = set(range(chunk_start, chunk_end + 1))
            pending_ranges = [(chunk_start, chunk_end)]
            retry_deadline = (
                time.monotonic() + self.render_retry_budget
                if self.render_retry_budget > 0
                else None
            )
            chunk_missing_frames = set()
            chunk_zero_byte_frames = set()
            collection = None

            for attempt in range(self.render_retry_count + 1):
                self.log.info(
                    f"Rendering chunk {chunk_start}-{chunk_end} "
                    f"(attempt {attempt + 1}/{self.render_retry_count + 1})"
                )
                for range_index, (retry_start, retry_end) in enumerate(
                    pending_ranges
                ):
                    render_output = self._render(
                        application_path,
                        scene_path,
                        retry_start,
                        retry_end,
                        inline_script,
                    )
                    chunk_log = metadata_dir / (
                        f"render_chunk_{chunk_index:03d}"
                        f"_attempt_{attempt:02d}_{range_index:02d}.log"
                    )
                    chunk_log.write_text(render_output, encoding="utf-8")

                try:
                    (
                        collection,
                        chunk_missing_frames,
                        chunk_zero_byte_frames,
                    ) = self._collect_render(
                        Path(path),
                        [file.name for file in Path(path).iterdir()],
                        chunk_expected_frames,
                        filename,
                    )
                except PublishError as exc:
                    if attempt == self.render_retry_count:
                        raise KnownPublishError(
                            f"{filename}: chunk {chunk_start}-{chunk_end} "
                            "produced no files."
                        ) from exc
                    self.log.warning(
                        f"{exc} Retrying chunk {chunk_start}-{chunk_end}."
                    )
                    pending_ranges = [(chunk_start, chunk_end)]
                    continue

                if not chunk_missing_frames and not chunk_zero_byte_frames:
                    break

                if attempt == self.render_retry_count or (
                    retry_deadline is not None
                    and time.monotonic() > retry_deadline
                ):
                    chunk_missing = ", ".join(
                        str(first) if first == last else f"{first}-{last}"
                        for first, last in self._frame_ranges(
                            chunk_missing_frames
                        )
                    ) or "none"
                    chunk_zero_byte = ", ".join(
                        str(first) if first == last else f"{first}-{last}"
                        for first, last in self._frame_ranges(
                            chunk_zero_byte_frames
                        )
                    ) or "none"
                    raise KnownPublishError(
                        f"{filename}: chunk {chunk_start}-{chunk_end} missing "
                        f"frames {chunk_missing}; zero-byte frames "
                        f"{chunk_zero_byte}."
                    )

                for index in chunk_zero_byte_frames:
                    frame_path = (
                        Path(path)
                        / f"{collection.head}{index:0{collection.padding}d}"
                        f"{collection.tail}"
                    )
                    frame_path.unlink()
                pending_ranges = self._frame_ranges(
                    chunk_missing_frames | chunk_zero_byte_frames
                )
                chunk_missing = ", ".join(
                    str(first) if first == last else f"{first}-{last}"
                    for first, last in self._frame_ranges(
                        chunk_missing_frames
                    )
                ) or "none"
                chunk_zero_byte = ", ".join(
                    str(first) if first == last else f"{first}-{last}"
                    for first, last in self._frame_ranges(
                        chunk_zero_byte_frames
                    )
                ) or "none"
                self.log.warning(
                    f"{filename}: chunk {chunk_start}-{chunk_end} missing "
                    f"frames {chunk_missing}; zero-byte frames "
                    f"{chunk_zero_byte}. Retrying."
                )

        collection, missing_frames, zero_byte_frames = self._collect_render(
            Path(path),
            [file.name for file in Path(path).iterdir()],
            expected_frames,
            filename,
        )
        if missing_frames or zero_byte_frames:
            missing = ", ".join(
                str(first) if first == last else f"{first}-{last}"
                for first, last in self._frame_ranges(missing_frames)
            ) or "none"
            zero_byte = ", ".join(
                str(first) if first == last else f"{first}-{last}"
                for first, last in self._frame_ranges(zero_byte_frames)
            ) or "none"
            raise KnownPublishError(
                f"{filename}: missing frames {missing}; "
                f"zero-byte frames {zero_byte}."
            )

        thumbnail_source = next(
            str(Path(path) / collection_filename)
            for collection_filename in collection
            if (Path(path) / collection_filename).stat().st_size > 0
        )
        instance.data["thumbnailSource"] = thumbnail_source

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

    def _render(
        self,
        application_path: str,
        scene_path: str,
        first: int,
        last: int,
        inline_script: str,
    ) -> str:
        """Run Harmony batch for one range and return its output."""
        args = [
            application_path,
            "-batch",
            "-frames",
            str(first),
            str(last),
            "-preRenderInlineScript",
            inline_script,
            scene_path,
        ]
        self.log.info(f"running: {' '.join(args)}")
        with subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        ) as proc:
            output = []
            for line in proc.stdout:
                text = line.decode("utf-8", errors="replace").rstrip()
                output.append(text)
                self.log.info(text)
        return "\n".join(output)

    def _collect_render(
        self,
        path: Path,
        files: list[str],
        expected_frames: set[int],
        prefix: str,
    ) -> tuple[clique.Collection, set[int], set[int]]:
        """Collect the render sequence and compare it to expected frames."""
        files = [
            file
            for file in files
            if (path / file).is_file() and file.startswith(prefix)
        ]
        if not files:
            raise PublishError(f"No rendered files found for {prefix}.")
        collections, remainder = clique.assemble(files, minimum_items=1)
        if remainder:
            raise KnownPublishError(
                f"There should not be a remainder for {path}: {remainder}"
            )

        collection = max(
            collections,
            key=lambda col: len(set(col.indexes) & expected_frames),
        )
        rendered_frames = set(collection.indexes)
        missing_frames = expected_frames - rendered_frames
        zero_byte_frames = set()
        for index in rendered_frames & expected_frames:
            frame_path = (
                path
                / f"{collection.head}{index:0{collection.padding}d}"
                f"{collection.tail}"
            )
            if frame_path.stat().st_size == 0:
                zero_byte_frames.add(index)
        return collection, missing_frames, zero_byte_frames

    @staticmethod
    def _frame_ranges(frames: set[int]) -> list[tuple[int, int]]:
        """Group frame indexes into contiguous ranges."""
        ranges = []
        for _, group in groupby(
            enumerate(sorted(frames)),
            key=lambda item: item[1] - item[0],
        ):
            indexes = [frame for _, frame in group]
            ranges.append((indexes[0], indexes[-1]))
        return ranges
