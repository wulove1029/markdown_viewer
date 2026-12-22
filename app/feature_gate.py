"""Free vs Pro feature manifest and license-aware gate.

``ENFORCE_PRO_GATING`` defaults to ``False`` so every existing feature stays
unlocked until commercialization is explicitly turned on.  Query helpers never
return a raw license key.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from .licensing import LicenseManager, LicenseResult, get_default_license_manager

# Until commercialization gating is explicitly enabled, every feature stays
# unlocked and the existing test suite is unaffected.
ENFORCE_PRO_GATING: bool = False


class FeatureTier(StrEnum):
    FREE = "free"
    PRO = "pro"


class FeatureId(StrEnum):
    """v1.41.2 + Phase 4 feature identifiers used by the Free/Pro manifest."""

    MARKDOWN_READING = "markdown_reading"
    MARKDOWN_EDITING = "markdown_editing"
    PDF_READING = "pdf_reading"
    DOCUMENT_OUTLINE = "document_outline"
    TABBED_WORKSPACE = "tabbed_workspace"
    LIGHT_DARK_THEMES = "light_dark_themes"
    BASIC_EXPORT = "basic_export"
    SMART_JUMP = "smart_jump"
    PORTAL_REFS = "portal_refs"
    WIKI_LINK_HOVER_PREVIEW = "wiki_link_hover_preview"
    UNLINKED_MENTIONS = "unlinked_mentions"
    NOTE_RELATIONSHIP_GRAPH = "note_relationship_graph"
    PDF_ANNOTATION_WRITEBACK = "pdf_annotation_writeback"
    PDF_DUAL_PAGE = "pdf_dual_page"
    PDF_ROTATION = "pdf_rotation"
    PDF_CROP_MARGINS = "pdf_crop_margins"
    PDF_NIGHT_MODE = "pdf_night_mode"
    PDF_READING_RULER = "pdf_reading_ruler"
    PDF_THUMBNAIL_SIDEBAR = "pdf_thumbnail_sidebar"
    TTS_READ_ALOUD = "tts_read_aloud"
    TABLE_TOOLS = "table_tools"
    BIONIC_READING = "bionic_reading"
    MINIMAP = "minimap"
    SECTION_FOLDING = "section_folding"
    EYE_CARE_BACKGROUNDS = "eye_care_backgrounds"
    READING_LIST = "reading_list"
    MERMAID_WORKSPACE = "mermaid_workspace"
    OFFICE_PREVIEW = "office_preview"


@dataclass(frozen=True)
class FeatureSpec:
    feature_id: FeatureId
    tier: FeatureTier
    title: str


# Complete 28-feature manifest: 7 Free + 21 Pro.
FEATURE_MANIFEST: Mapping[FeatureId, FeatureSpec] = {
    FeatureId.MARKDOWN_READING: FeatureSpec(
        FeatureId.MARKDOWN_READING, FeatureTier.FREE, "Basic Markdown reading"
    ),
    FeatureId.MARKDOWN_EDITING: FeatureSpec(
        FeatureId.MARKDOWN_EDITING, FeatureTier.FREE, "Basic Markdown editing"
    ),
    FeatureId.PDF_READING: FeatureSpec(
        FeatureId.PDF_READING, FeatureTier.FREE, "Basic PDF reading"
    ),
    FeatureId.DOCUMENT_OUTLINE: FeatureSpec(
        FeatureId.DOCUMENT_OUTLINE, FeatureTier.FREE, "Document outline / TOC"
    ),
    FeatureId.TABBED_WORKSPACE: FeatureSpec(
        FeatureId.TABBED_WORKSPACE, FeatureTier.FREE, "Tabbed workspace"
    ),
    FeatureId.LIGHT_DARK_THEMES: FeatureSpec(
        FeatureId.LIGHT_DARK_THEMES, FeatureTier.FREE, "Light / dark themes"
    ),
    FeatureId.BASIC_EXPORT: FeatureSpec(
        FeatureId.BASIC_EXPORT, FeatureTier.FREE, "Basic export"
    ),
    FeatureId.SMART_JUMP: FeatureSpec(
        FeatureId.SMART_JUMP, FeatureTier.PRO, "Smart Jump floating preview"
    ),
    FeatureId.PORTAL_REFS: FeatureSpec(
        FeatureId.PORTAL_REFS, FeatureTier.PRO, "Portal automatic reference pane"
    ),
    FeatureId.WIKI_LINK_HOVER_PREVIEW: FeatureSpec(
        FeatureId.WIKI_LINK_HOVER_PREVIEW, FeatureTier.PRO, "Wiki-link hover preview"
    ),
    FeatureId.UNLINKED_MENTIONS: FeatureSpec(
        FeatureId.UNLINKED_MENTIONS, FeatureTier.PRO, "Unlinked mentions"
    ),
    FeatureId.NOTE_RELATIONSHIP_GRAPH: FeatureSpec(
        FeatureId.NOTE_RELATIONSHIP_GRAPH, FeatureTier.PRO, "Note relationship graph"
    ),
    FeatureId.PDF_ANNOTATION_WRITEBACK: FeatureSpec(
        FeatureId.PDF_ANNOTATION_WRITEBACK,
        FeatureTier.PRO,
        "PDF embedded annotation write-back",
    ),
    FeatureId.PDF_DUAL_PAGE: FeatureSpec(
        FeatureId.PDF_DUAL_PAGE, FeatureTier.PRO, "PDF dual-page view"
    ),
    FeatureId.PDF_ROTATION: FeatureSpec(
        FeatureId.PDF_ROTATION, FeatureTier.PRO, "PDF 90° rotation"
    ),
    FeatureId.PDF_CROP_MARGINS: FeatureSpec(
        FeatureId.PDF_CROP_MARGINS, FeatureTier.PRO, "PDF crop white margins"
    ),
    FeatureId.PDF_NIGHT_MODE: FeatureSpec(
        FeatureId.PDF_NIGHT_MODE, FeatureTier.PRO, "PDF night mode"
    ),
    FeatureId.PDF_READING_RULER: FeatureSpec(
        FeatureId.PDF_READING_RULER, FeatureTier.PRO, "PDF reading ruler"
    ),
    FeatureId.PDF_THUMBNAIL_SIDEBAR: FeatureSpec(
        FeatureId.PDF_THUMBNAIL_SIDEBAR, FeatureTier.PRO, "PDF thumbnail sidebar"
    ),
    FeatureId.TTS_READ_ALOUD: FeatureSpec(
        FeatureId.TTS_READ_ALOUD, FeatureTier.PRO, "TTS speech read-aloud"
    ),
    FeatureId.TABLE_TOOLS: FeatureSpec(
        FeatureId.TABLE_TOOLS,
        FeatureTier.PRO,
        "Table sort / filter / freeze / fullscreen",
    ),
    FeatureId.BIONIC_READING: FeatureSpec(
        FeatureId.BIONIC_READING, FeatureTier.PRO, "Bionic reading"
    ),
    FeatureId.MINIMAP: FeatureSpec(FeatureId.MINIMAP, FeatureTier.PRO, "Minimap"),
    FeatureId.SECTION_FOLDING: FeatureSpec(
        FeatureId.SECTION_FOLDING, FeatureTier.PRO, "Section folding"
    ),
    FeatureId.EYE_CARE_BACKGROUNDS: FeatureSpec(
        FeatureId.EYE_CARE_BACKGROUNDS, FeatureTier.PRO, "Eye-care background colors"
    ),
    FeatureId.READING_LIST: FeatureSpec(
        FeatureId.READING_LIST, FeatureTier.PRO, "Reading list"
    ),
    FeatureId.MERMAID_WORKSPACE: FeatureSpec(
        FeatureId.MERMAID_WORKSPACE, FeatureTier.PRO, "Mermaid interactive workspace"
    ),
    FeatureId.OFFICE_PREVIEW: FeatureSpec(
        FeatureId.OFFICE_PREVIEW, FeatureTier.PRO, "Office document preview"
    ),
}


def _coerce_feature_id(feature_id: FeatureId | str) -> FeatureId | None:
    if isinstance(feature_id, FeatureId):
        return feature_id
    try:
        return FeatureId(str(feature_id))
    except ValueError:
        return None


def _resolve_manager(license_manager: LicenseManager | None) -> LicenseManager:
    return license_manager if license_manager is not None else get_default_license_manager()


def gating_enforced(enforce: bool | None = None) -> bool:
    if enforce is None:
        return bool(ENFORCE_PRO_GATING)
    return bool(enforce)


def get_feature_tier(feature_id: FeatureId | str) -> FeatureTier:
    coerced = _coerce_feature_id(feature_id)
    if coerced is None:
        return FeatureTier.PRO
    return FEATURE_MANIFEST[coerced].tier


def list_features(tier: FeatureTier | str | None = None) -> tuple[FeatureId, ...]:
    if tier is None:
        return tuple(FEATURE_MANIFEST)
    wanted = FeatureTier(str(tier))
    return tuple(
        feature_id
        for feature_id, spec in FEATURE_MANIFEST.items()
        if spec.tier is wanted
    )


def list_free_features() -> tuple[FeatureId, ...]:
    return list_features(FeatureTier.FREE)


def list_pro_features() -> tuple[FeatureId, ...]:
    return list_features(FeatureTier.PRO)


def is_feature_unlocked(
    feature_id: FeatureId | str,
    *,
    enforce: bool | None = None,
    license_manager: LicenseManager | None = None,
) -> bool:
    """Return whether *feature_id* may be used.

    When gating is not enforced (the default), every feature is unlocked.
    When gating is enforced, Free features stay unlocked and Pro features
    require a verified local Pro license cache.
    """
    if not gating_enforced(enforce):
        return True
    coerced = _coerce_feature_id(feature_id)
    if coerced is None:
        return False
    if FEATURE_MANIFEST[coerced].tier is FeatureTier.FREE:
        return True
    manager = _resolve_manager(license_manager)
    return manager.has_valid_pro_license()


def get_license_summary(
    license_manager: LicenseManager | None = None,
    *,
    enforce: bool | None = None,
) -> dict[str, Any]:
    """Return a UI-safe license summary.  Never includes the raw license key."""
    manager = _resolve_manager(license_manager)
    snapshot: LicenseResult = manager.load_cached_license()
    licensed = snapshot.ok
    summary = {
        "tier": "pro" if licensed else "free",
        "status": snapshot.status,
        "masked_key": snapshot.masked_key,
        "instance_name": snapshot.instance_name,
        "validated_at": snapshot.validated_at,
        "gating_enforced": gating_enforced(enforce),
        "edition": snapshot.edition,
        "licensed_version": snapshot.licensed_version,
        "instance_id": snapshot.instance_id,
        "product_name": snapshot.product_name,
        "variant_name": snapshot.variant_name,
    }
    _assert_summary_safe(summary)
    return summary


def _assert_summary_safe(summary: Mapping[str, Any]) -> None:
    forbidden = {"license_key", "key", "raw_key", "secret"}
    leaked = forbidden.intersection(summary)
    if leaked:
        raise RuntimeError("License summary must not expose secret fields")
    blob = " ".join(str(value) for value in summary.values() if value is not None)
    if "license_key" in blob:
        raise RuntimeError("License summary must not expose secret fields")


def unlocked_features(
    *,
    enforce: bool | None = None,
    license_manager: LicenseManager | None = None,
) -> tuple[FeatureId, ...]:
    return tuple(
        feature_id
        for feature_id in FEATURE_MANIFEST
        if is_feature_unlocked(
            feature_id, enforce=enforce, license_manager=license_manager
        )
    )


def locked_features(
    *,
    enforce: bool | None = None,
    license_manager: LicenseManager | None = None,
) -> tuple[FeatureId, ...]:
    unlocked = set(unlocked_features(enforce=enforce, license_manager=license_manager))
    return tuple(feature_id for feature_id in FEATURE_MANIFEST if feature_id not in unlocked)


def iter_manifest() -> Iterable[FeatureSpec]:
    return FEATURE_MANIFEST.values()
