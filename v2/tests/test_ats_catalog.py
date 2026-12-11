"""Unit tests for capability-specific ATS registry and manifest."""
from __future__ import annotations

from app.ats_catalog import (
    CapabilityStatus,
    DifficultyTier,
    get_full_ats_manifest,
    get_platform_capabilities,
)


def test_capability_specific_certification_separation():
    # 1. Ashby is live certified
    ashby = get_platform_capabilities("ashby")
    assert ashby is not None
    assert ashby.is_live_certified is True
    assert ashby.capabilities.live_submission is CapabilityStatus.LIVE_SUBMIT_CERTIFIED
    assert ashby.difficulty_tier is DifficultyTier.LOW

    # 2. SmartRecruiters is dry-run certified, NOT live certified
    sr = get_platform_capabilities("smartrecruiters")
    assert sr is not None
    assert sr.is_live_certified is False
    assert sr.is_dry_run_certified is True
    assert sr.capabilities.live_submission is CapabilityStatus.IMPLEMENTED
    assert "DataDome" in sr.known_limitations[0]

    # 3. Workday is dry-run certified, NOT live certified
    workday = get_platform_capabilities("workday")
    assert workday is not None
    assert workday.is_live_certified is False
    assert workday.is_dry_run_certified is True
    assert workday.capabilities.live_submission is CapabilityStatus.IMPLEMENTED
    assert workday.difficulty_tier is DifficultyTier.HIGH

    # 4. Unknown platform returns None
    assert get_platform_capabilities("non_existent_ats") is None


def test_get_full_ats_manifest_structure():
    manifest = get_full_ats_manifest()
    assert manifest["framework_version"] == "hunterx-ats-catalog-v2"
    assert "head_commit" in manifest
    assert "ashby" in manifest["live_certified_platforms"]
    assert "smartrecruiters" not in manifest["live_certified_platforms"]
    assert "workday" not in manifest["live_certified_platforms"]
    assert "ashby" in manifest["dry_run_certified_platforms"]
    assert "greenhouse" in manifest["dry_run_certified_platforms"]
    assert "lever" in manifest["dry_run_certified_platforms"]


def test_ats_catalog_lookup_normalization_and_full_certification_check():
    from app.ats_catalog import ATSCapabilities, ATSPlatformEntry

    assert get_platform_capabilities("  ASHBY ") is get_platform_capabilities("ashby")
    assert get_platform_capabilities("") is None

    partial = ATSPlatformEntry(
        platform_id="partial",
        display_name="Partial",
        difficulty_tier=DifficultyTier.LOW,
        capabilities=ATSCapabilities(
            discovery=CapabilityStatus.DRY_RUN_CERTIFIED,
            form_parsing=CapabilityStatus.DRY_RUN_CERTIFIED,
            in_page_filling=CapabilityStatus.DRY_RUN_CERTIFIED,
            file_upload=CapabilityStatus.DRY_RUN_CERTIFIED,
            dry_run_verification=CapabilityStatus.DRY_RUN_CERTIFIED,
            live_submission=CapabilityStatus.LIVE_SUBMIT_CERTIFIED,
        ),
        supported_field_types=("text",),
        dynamic_field_handling="",
        captcha_boundary="",
        auth_requirement="",
        known_limitations=(),
        test_references=(),
        last_verified_commit="abc",
        last_verified_date="2026-10-28",
    )
    assert partial.is_live_certified is False
