# -*- coding: utf-8 -*-
"""Validate the palette dependencies stored in the Harmony scene.

The scene is inspected by ``Palette.getDependencies`` (read-only JavaScript),
which returns palette facts and drawing color issues. Python checks dependency
paths and builds the artist-facing report.
"""

from pathlib import Path
from typing import Union

import pyblish.api

import ayon_harmony.api as harmony
from ayon_core.pipeline import (
    AVALON_CONTAINER_ID,
    AYON_CONTAINER_ID,
    OptionalPyblishPluginMixin,
    PublishXmlValidationError,
)


_REPORT_CATEGORIES = [
    ("PALETTE_LOCATION", "Palette location"),
    ("PALETTE_AVAILABILITY", "Missing or unloaded palettes"),
    ("PALETTE_CONTENTS", "Palette contents"),
    ("DRAWING_COLORS", "Missing or invalid colors"),
    ("PENCIL_TEXTURES", "Pencil textures"),
    ("OVERRIDES", "Colour-Overrides"),
]


def _category(code: str) -> str:
    """Return the report category encoded in the issue code prefix."""
    return code.split(".", 1)[0]


def _display_path(raw: Union[str, Path], project: Path) -> str:
    """Return a project-relative path when possible, absolute otherwise."""
    path = _resolve_path(raw, project)
    try:
        return path.relative_to(project).as_posix()
    except ValueError:
        return path.as_posix()


def _resolve_path(raw: Union[str, Path], project: Path) -> Path:
    """Resolve a palette or texture reference against the scene folder."""
    path = Path(str(raw).replace("\\", "/"))
    if not path.is_absolute():
        path = project / path
    return path.resolve()


def _ayon_palette_paths(scene_data: dict, project: Path) -> set[Path]:
    """Return palette paths managed by AYON containers."""
    paths = set()
    container_ids = {AYON_CONTAINER_ID, AVALON_CONTAINER_ID}
    for key, data in (scene_data or {}).items():
        if not data or data.get("id") not in container_ids:
            continue
        for raw in [key, *(data.get("nodes") or [])]:
            if raw and str(raw).lower().endswith(".plt"):
                paths.add(_resolve_path(raw, project))
    return paths


def _check_path(
    raw: Union[str, Path],
    project: Path,
    ayon_palette_paths: set[Path],
    details: dict,
) -> list[dict]:
    """Return dependency issues for one palette or texture reference."""
    path = _resolve_path(raw, project)
    if path in ayon_palette_paths:
        return []
    if not (path == project or project in path.parents):
        return [
            {
                **details,
                "code": "PALETTE_LOCATION.EXTERNAL",
                "severity": "error",
                "message": "Dependency outside the project.",
                "path": str(path),
            }
        ]
    if (project / "environments") in path.parents:
        return [
            {
                **details,
                "code": "PALETTE_LOCATION.ENVIRONMENTS",
                "severity": "error",
                "message": (
                    "Dependency inside environments: relocate it into the "
                    "project."
                ),
                "path": str(path),
            }
        ]
    return []


def _palette_issues(
    palette: dict,
    project: Path,
    ayon_palette_paths: set[Path],
) -> list[dict]:
    """Return issues for a single compact palette record."""
    path = Path(palette["path"])
    details = {
        "palette": palette["name"],
        "paletteId": palette["id"],
        "storage": palette["storage"],
    }
    issues = _check_path(path, project, ayon_palette_paths, details)
    if not palette["loaded"]:
        issues.append(
            {
                **details,
                "code": "PALETTE_AVAILABILITY.NOT_LOADED",
                "severity": "error",
                "message": (
                    "Palette is not loaded; its colors cannot be checked."
                ),
                "path": str(path),
            }
        )
    if not path.exists():
        issues.append(
            {
                **details,
                "code": "PALETTE_AVAILABILITY.FILE_MISSING",
                "severity": "error",
                "message": "Palette file does not exist.",
                "path": str(path),
            }
        )
    if palette.get("duplicateUids"):
        issues.append(
            {
                **details,
                "code": "PALETTE_CONTENTS.DUPLICATE_UID",
                "severity": "error",
                "message": "Duplicate color UID in palette.",
                "path": str(path),
                "uids": list(palette["duplicateUids"]),
            }
        )
    for texture in palette.get("unreadableTextures", []):
        issues.append(
            {
                **details,
                "code": "PALETTE_CONTENTS.TEXTURE_UNREADABLE",
                "severity": "error",
                "message": "Texture image cannot be read through Harmony.",
                "path": str(path),
                "uid": texture.get("uid", ""),
                "color": texture.get("name", ""),
            }
        )
    return issues


def _override_issues(
    override: dict,
    project: Path,
    ayon_palette_paths: set[Path],
) -> list[dict]:
    """Return issues for the palette and texture paths of one override."""
    node = override["node"]
    issues = []
    for raw in override["palettePaths"]:
        issues.extend(
            _check_path(
                raw,
                project,
                ayon_palette_paths,
                {"node": node, "reference": "palette"},
            )
        )
        path = _resolve_path(raw, project)
        palette_path = (
            path if path.suffix.lower() == ".plt" else Path(f"{path}.plt")
        )
        if not palette_path.exists():
            issues.append(
                {
                    "code": "OVERRIDES.PALETTE_MISSING",
                    "severity": "error",
                    "message": "Color-Override palette file is missing.",
                    "node": node,
                    "path": str(palette_path),
                }
            )
    for raw in override["texturePaths"]:
        issues.extend(
            _check_path(
                raw,
                project,
                ayon_palette_paths,
                {"node": node, "reference": "texture"},
            )
        )
        path = _resolve_path(raw, project)
        if not path.exists():
            issues.append(
                {
                    "code": "OVERRIDES.TEXTURE_MISSING",
                    "severity": "error",
                    "message": "Color-Override texture file is missing.",
                    "node": node,
                    "path": str(path),
                }
            )
    return issues


def _issue_report(
    issues: list[dict],
    project: Path,
    drawings_checked: int,
) -> dict[str, str]:
    """Return the summary and markdown report as help formatting data."""
    by_category: dict[str, list[dict]] = {}
    for issue in issues:
        by_category.setdefault(_category(issue["code"]), []).append(issue)

    sections = []
    affected = 0
    for category_id, title in _REPORT_CATEGORIES:
        category_issues = by_category.get(category_id)
        if not category_issues:
            continue

        lines = []

        if category_id == "PALETTE_LOCATION":
            grouped = {}
            for issue in category_issues:
                key = (issue.get("paletteId"), issue.get("path"))
                entry = grouped.setdefault(
                    key, {"issue": issue, "reasons": []}
                )
                storage = issue.get("storage", "")
                if issue["code"] == "PALETTE_LOCATION.EXTERNAL":
                    reason = "outside the project"
                    if storage in ("environment", "job", "external"):
                        reason += f" ({storage} palette)"
                else:
                    reason = "inside the environments folder"
                entry["reasons"].append(reason)
            count = len(grouped)
            sentence = (
                f"**{count} affected** — relocate to the scene palette "
                "library."
            )
            for entry in grouped.values():
                issue = entry["issue"]
                reasons = "; ".join(dict.fromkeys(entry["reasons"]))
                path = _display_path(issue.get("path", ""), project)
                lines.append(
                    f"- `{issue.get('palette', '?')}` — {reasons} (`{path}`)"
                )

        elif category_id == "PALETTE_AVAILABILITY":
            grouped = {}
            for issue in category_issues:
                key = (issue.get("paletteId"), issue.get("path"))
                entry = grouped.setdefault(
                    key, {"issue": issue, "reasons": []}
                )
                if issue["code"] == "PALETTE_AVAILABILITY.NOT_LOADED":
                    entry["reasons"].append("not loaded")
                else:
                    path = _display_path(issue.get("path", ""), project)
                    entry["reasons"].append(f"file missing (`{path}`)")
            count = len(grouped)
            sentence = (
                f"**{count} affected** — relink or restore the palette files."
            )
            for entry in grouped.values():
                issue = entry["issue"]
                reasons = "; ".join(dict.fromkeys(entry["reasons"]))
                lines.append(f"- `{issue.get('palette', '?')}` — {reasons}")

        elif category_id == "PALETTE_CONTENTS":
            grouped = {}
            for issue in category_issues:
                key = (issue.get("paletteId"), issue.get("path"))
                entry = grouped.setdefault(
                    key, {"issue": issue, "reasons": []}
                )
                if issue["code"] == "PALETTE_CONTENTS.DUPLICATE_UID":
                    uids = ", ".join(
                        f"`{uid}`" for uid in issue.get("uids", [])
                    )
                    entry["reasons"].append(f"duplicate color ID {uids}")
                else:
                    color = issue.get("color", "?")
                    entry["reasons"].append(
                        f"color `{color}` has an unreadable texture"
                    )
            count = len(grouped)
            sentence = f"**{count} affected** — fix the palette contents."
            for entry in grouped.values():
                issue = entry["issue"]
                reasons = "; ".join(dict.fromkeys(entry["reasons"]))
                lines.append(f"- `{issue.get('palette', '?')}` — {reasons}")

        elif category_id == "DRAWING_COLORS":
            grouped = {}
            for issue in category_issues:
                key = (
                    issue.get("readNode"),
                    issue.get("drawing"),
                    issue.get("layer"),
                )
                entry = grouped.setdefault(
                    key, {"missing": [], "invalid": False}
                )
                if issue["code"] == "DRAWING_COLORS.MISSING":
                    uid = issue.get("uid", "")
                    name = issue.get("color")
                    label = f"`{uid}`"
                    if name:
                        label += f" ({name})"
                    entry["missing"].append(label)
                else:
                    entry["invalid"] = True
            count = len(grouped)
            sentence = (
                f"**{count} affected** — reassign the colors or add them to a "
                "palette."
            )
            for key, entry in grouped.items():
                read_node, drawing, layer = key
                location = f"`{read_node}` · drawing `{drawing}`"
                if layer:
                    location += f" · layer `{layer}`"
                reasons = []
                if entry["missing"]:
                    shown = entry["missing"][:10]
                    text = ", ".join(shown)
                    if len(entry["missing"]) > 10:
                        text += f", +{len(entry['missing']) - 10} more"
                    reasons.append(f"missing {text}")
                if entry["invalid"]:
                    reasons.append("invalid color ID")
                lines.append(f"- {location} — {'; '.join(reasons)}")

        elif category_id == "PENCIL_TEXTURES":
            grouped = {}
            for issue in category_issues:
                key = (
                    issue.get("readNode"),
                    issue.get("drawing"),
                    issue.get("layer"),
                )
                entry = grouped.setdefault(
                    key, {"missing": [], "unreadable": []}
                )
                if issue["code"] == "PENCIL_TEXTURES.MISSING":
                    uid = issue.get("uid", "")
                    name = issue.get("color")
                    label = f"`{uid}`"
                    if name:
                        label += f" ({name})"
                    entry["missing"].append(label)
                else:
                    entry["unreadable"].append(
                        issue.get("color") or issue.get("uid") or "?"
                    )
            count = len(grouped)
            sentence = (
                f"**{count} affected** — fix or replace the pencil texture "
                "images."
            )
            for key, entry in grouped.items():
                read_node, drawing, layer = key
                location = f"`{read_node}` · drawing `{drawing}`"
                if layer:
                    location += f" · layer `{layer}`"
                reasons = []
                if entry["missing"]:
                    text = ", ".join(entry["missing"][:10])
                    if len(entry["missing"]) > 10:
                        text += f", +{len(entry['missing']) - 10} more"
                    reasons.append(f"no texture for {text}")
                for color in entry["unreadable"][:10]:
                    reasons.append(
                        f"color `{color}` has an unreadable texture"
                    )
                if len(entry["unreadable"]) > 10:
                    reasons.append(
                        f"+{len(entry['unreadable']) - 10} more unreadable"
                    )
                lines.append(f"- {location} — {'; '.join(reasons)}")

        elif category_id == "OVERRIDES":
            grouped = {}
            for issue in category_issues:
                node = issue.get("node", "?")
                entry = grouped.setdefault(node, [])
                path = _display_path(issue.get("path", ""), project)
                if issue["code"] == "OVERRIDES.PALETTE_MISSING":
                    entry.append(f"missing palette (`{path}`)")
                else:
                    entry.append(f"missing texture (`{path}`)")
            count = len(grouped)
            sentence = (
                f"**{count} affected** — fix the Colour-Override palette or "
                "texture paths."
            )
            for node, reasons in grouped.items():
                lines.append(
                    f"- `{node}` — {'; '.join(dict.fromkeys(reasons))}"
                )

        if len(lines) > 30:
            hidden = len(lines) - 30
            lines = lines[:30]
            lines.append(f"- ... and {hidden} more.")
        sections.append(f"### {title}\n\n{sentence}\n\n" + "\n".join(lines))
        affected += count

    return {
        "summary": (
            f"**Affected: {affected} · Drawings checked: {drawings_checked}**"
        ),
        "report": "\n\n".join(sections),
    }


class ValidatePaletteLocation(
    pyblish.api.ContextPlugin,
    OptionalPyblishPluginMixin,
):
    """Validate the palette dependencies stored in the Harmony scene."""

    order = pyblish.api.ValidatorOrder
    label = "Validate Palette Location"
    hosts = ["harmony"]
    settings_category = "harmony"

    optional = True
    active = True

    @classmethod
    def apply_settings(cls, settings):
        """Apply the plugin settings from the project settings."""
        plugin_settings = (
            settings.get("harmony", {})
            .get("publish", {})
            .get("ValidatePaletteLocation", {})
        )
        for attr_name in ("enabled", "optional", "active"):
            if attr_name in plugin_settings:
                setattr(cls, attr_name, plugin_settings[attr_name])

    def process(self, context):
        """Check the scene palette dependencies and report the problems."""
        if not self.is_active(context.data):
            return

        reply = harmony.send(
            {
                "function": "Palette.getDependencies",
                "args": [],
            }
        )
        reports = reply.get("result") if isinstance(reply, dict) else None
        if not isinstance(reports, dict):
            error_text = str(reports)
            if "Error:\n" in error_text:
                error_text = error_text.rsplit("Error:\n", 1)[-1]
            error_lines = error_text.strip().splitlines()
            error_text = error_lines[-1] if error_lines else "Unknown error"
            raise PublishXmlValidationError(
                self,
                f"Palette dependency scan failed: {error_text}",
                key="scan_failed",
                formatting_data={"error": error_text},
            )

        project = Path(reports["project"]).resolve()
        ayon_palette_paths = _ayon_palette_paths(
            harmony.get_scene_data() or {}, project
        )
        palettes = reports.get("palettes", [])
        drawing_records = reports.get("drawingIssues", [])
        overrides = reports.get("overrides", [])
        facts_stats = reports.get("stats", {})

        issues = []
        for palette in palettes:
            issues.extend(
                _palette_issues(palette, project, ayon_palette_paths)
            )

        for record in drawing_records:
            code = record["code"]
            issue = {
                "code": code,
                "severity": "error",
                "message": record.get("message", code),
                "elementId": record.get("elementId"),
                "readNode": record.get("readNode"),
                "drawing": record.get("drawing"),
                "layer": record.get("layer"),
                "uid": record.get("uid", ""),
                "source": record.get("source", ""),
            }
            if color := record.get("color"):
                issue["color"] = color
            if palette_path := record.get("path"):
                issue["path"] = palette_path
            issues.append(issue)

        for override in overrides:
            issues.extend(
                _override_issues(override, project, ayon_palette_paths)
            )

        stats = {
            "elements": facts_stats.get("elements", 0),
            "palettes": len(palettes),
            "drawings": reports.get("drawingChecks", 0),
            "elementDrawings": facts_stats.get("drawings", 0),
            "colorUsages": facts_stats.get("colorUsages", 0),
            "drawingChecks": reports.get("drawingChecks", 0),
            "overrides": len(overrides),
            "errors": sum(
                1 for issue in issues if issue["severity"] == "error"
            ),
            "warnings": sum(
                1 for issue in issues if issue["severity"] == "warning"
            ),
        }
        valid = stats["errors"] == 0

        report = {
            "valid": valid,
            "project": str(project),
            "issues": issues,
            "stats": stats,
        }
        context.data["paletteValidationReport"] = report

        self.log.info(
            f"Palette dependencies: {stats['errors']} error(s), "
            f"{stats['warnings']} warning(s), {stats['drawings']} drawings."
        )
        for issue in issues:
            self.log.debug(
                f"[{issue['code']}] {issue['message']} {issue.get('path', '')}"
            )

        if valid:
            return

        formatting_data = _issue_report(issues, project, stats["drawings"])
        raise PublishXmlValidationError(
            self,
            "Palette validation failed.",
            formatting_data=formatting_data,
        )
