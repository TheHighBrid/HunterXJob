"""Pedit Precision PDF Transformation Telemetry Adapter.

Connects Pedit PDF precision modifications to the Autonomous Improvement Kernel.
Evaluates:
- Layout and coordinate bounding-box preservation
- Font embedding, kerning, and baseline alignment
- Table structure & tabular cell flow integrity
- OCR text alignment and PDF/A metadata compliance
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from improvement_kernel.adapters._common import (
    coerce_finite_float,
    coerce_non_negative_int,
    redact_payload,
    redact_text,
    safe_champion_version,
)
from improvement_kernel.runtime.runner import ImprovementRuntime, RunContext

logger = logging.getLogger("improvement_kernel.adapters.pedit")


class PeditAdapter:
    """Connects Pedit precision document transformations to the improvement runtime."""

    def __init__(self, session: Session, project: str = "pedit") -> None:
        self.session = session
        self.project = project
        self.runtime = ImprovementRuntime(session=session, project=project)

    def start_edit_run(
        self,
        doc_id: str,
        operation: str,
        page_count: int,
        input_sha256: str,
        extra_inputs: dict[str, Any] | None = None,
    ):
        """Start a traced PDF precision edit run with active champion version."""
        champion_version = safe_champion_version(self.session, self.project)
        inputs = {
            "doc_id": doc_id,
            "operation": operation,
            "page_count": page_count,
            "input_sha256": input_sha256,
        }
        if extra_inputs:
            inputs.update(extra_inputs)

        return self.runtime.start_run(
            task_type=f"pdf_transform_{operation}",
            agent_version=champion_version,
            inputs=inputs,
        )

    def trace_reembed_font(
        self,
        ctx: RunContext,
        page_num: int,
        requested_font: str,
        resolved_font: str,
        font_match_distance: float,
        embedded_bytes: int = 0,
    ) -> None:
        """Record reembed_font operation span with font matching distance."""
        dist, dist_ok = coerce_finite_float(font_match_distance)
        matched = dist_ok and (0.0 <= dist <= 0.15)
        with ctx.span("reembed_font", f"page_{page_num}_{requested_font}") as span:
            span.set_attributes({
                "page_num": page_num,
                "requested_font": requested_font,
                "resolved_font": resolved_font,
                "font_match_distance": round(dist, 4),
                "font_matched": matched,
                "embedded_bytes": embedded_bytes,
            })
            if not matched:
                span.record_error(
                    "FONT_MISMATCH",
                    f"Font match distance {font_match_distance} violates [0.0, 0.15] invariant for {requested_font}",
                )

    def trace_adjust_layout(
        self,
        ctx: RunContext,
        page_num: int,
        bbox_before: list[float] | tuple[float, ...],
        bbox_after: list[float] | tuple[float, ...],
        bbox_overflow_pts: float,
        baseline_drift_pts: float,
        kerning_delta_pt: float = 0.0,
        tracking_pt: float = 0.0,
        spacing_mode: str = "measured uniform tracking",
        word_wrapped: bool = False,
    ) -> None:
        """Record adjust_layout operation span with bbox coordinates before/after, overflow, baseline drift, and kerning deltas."""
        overflow, overflow_ok = coerce_finite_float(bbox_overflow_pts)
        drift, drift_ok = coerce_finite_float(baseline_drift_pts)
        kerning, _ = coerce_finite_float(kerning_delta_pt)
        tracking, _ = coerce_finite_float(tracking_pt)
        with ctx.span("adjust_layout", f"page_{page_num}") as span:
            span.set_attributes({
                "page_num": page_num,
                "bbox_before": list(bbox_before),
                "bbox_after": list(bbox_after),
                "bbox_overflow_pts": round(overflow, 4),
                "baseline_drift_pts": round(drift, 5),
                "bounding_box_drift_pts": round(max(overflow, drift), 4),
                "kerning_delta_pt": round(kerning, 5),
                "tracking_pt": round(tracking, 5),
                "spacing_mode": spacing_mode,
                "word_wrapped": word_wrapped,
            })
            if not overflow_ok or overflow < 0.0 or overflow > 0.5:
                span.record_error(
                    "BOUNDING_BOX_OVERFLOW",
                    f"Bounding box text overflow {bbox_overflow_pts}pt violates [0.0, 0.5]pt spatial alignment invariant",
                )
            if not drift_ok or abs(drift) > 0.0:
                span.record_error(
                    "LAYOUT_DRIFT",
                    f"Baseline drift {baseline_drift_pts}pt violates zero-drift invariant",
                )

    def trace_replace_text(
        self,
        ctx: RunContext,
        page_num: int,
        old_text: str,
        new_text: str,
        bbox_before: list[float] | tuple[float, ...],
        bbox_after: list[float] | tuple[float, ...],
        bbox_overflow_pts: float = 0.0,
        baseline_drift_pts: float = 0.0,
        font_match_distance: float = 0.0,
        kerning_delta_pt: float = 0.0,
        file_size_delta_bytes: int = 0,
        pdf_syntax_valid: bool = True,
    ) -> None:
        """Record replace_text operation span with full geometric, typographic, and integrity telemetry."""
        overflow, overflow_ok = coerce_finite_float(bbox_overflow_pts)
        drift, _ = coerce_finite_float(baseline_drift_pts)
        font_dist, _ = coerce_finite_float(font_match_distance)
        kerning, _ = coerce_finite_float(kerning_delta_pt)
        with ctx.span("replace_text", f"page_{page_num}") as span:
            span.set_attributes({
                "page_num": page_num,
                "old_text_len": len(old_text),
                "new_text_len": len(new_text),
                "bbox_before": list(bbox_before),
                "bbox_after": list(bbox_after),
                "bbox_overflow_pts": round(overflow, 4),
                "baseline_drift_pts": round(drift, 5),
                "font_match_distance": round(font_dist, 4),
                "kerning_delta_pt": round(kerning, 5),
                "file_size_delta_bytes": int(file_size_delta_bytes),
                "pdf_syntax_valid": bool(pdf_syntax_valid),
            })
            if not pdf_syntax_valid:
                span.record_error("PDF_CORRUPTION", "PDF syntax validation failed after replace_text")
            if not overflow_ok or overflow < 0.0 or overflow > 0.5:
                span.record_error(
                    "BOUNDING_BOX_OVERFLOW",
                    f"replace_text overflow {bbox_overflow_pts}pt violates [0.0, 0.5]pt limit",
                )

    def trace_zero_corruption_check(
        self,
        ctx: RunContext,
        pdf_syntax_valid: bool,
        page_count_identical: bool,
        non_target_artwork_untouched: bool,
        file_size_delta_bytes: int,
    ) -> None:
        """Record Tier 1 zero-corruption invariant check."""
        with ctx.span("zero_corruption_check", "document_integrity") as span:
            span.set_attributes({
                "pdf_syntax_valid": bool(pdf_syntax_valid),
                "page_count_identical": bool(page_count_identical),
                "non_target_artwork_untouched": bool(non_target_artwork_untouched),
                "file_size_delta_bytes": int(file_size_delta_bytes),
            })
            if not (pdf_syntax_valid and page_count_identical and non_target_artwork_untouched):
                span.record_error(
                    "PDF_CORRUPTION",
                    f"Zero-corruption invariant failed (syntax={pdf_syntax_valid}, pages={page_count_identical}, artwork={non_target_artwork_untouched})",
                )

    def trace_visual_rendering_300dpi(
        self,
        ctx: RunContext,
        page_num: int,
        unmasked_pixel_diff_fraction: float,
        dpi: int = 300,
    ) -> None:
        """Record Tier 3 300 DPI visual rendering comparison on non-target zones."""
        diff, diff_ok = coerce_finite_float(unmasked_pixel_diff_fraction)
        intact = diff_ok and diff == 0.0
        with ctx.span("visual_render_diff_300dpi", f"page_{page_num}") as span:
            span.set_attributes({
                "page_num": page_num,
                "dpi": dpi,
                "dpi_300_unmasked_pixel_diff": round(diff, 6),
                "non_target_zones_intact": intact,
            })
            if not intact:
                span.record_error(
                    "VISUAL_RENDER_REGRESSION",
                    f"300 DPI pixel diff on non-target zone = {unmasked_pixel_diff_fraction}",
                )

    def trace_layout_verification(
        self,
        ctx: RunContext,
        page_num: int,
        bounding_box_drift_pts: float,
        font_matched: bool,
        table_grid_intact: bool,
        bbox_overflow_pts: float | None = None,
        baseline_drift_pts: float = 0.0,
        font_match_distance: float = 0.0,
        kerning_delta_pt: float = 0.0,
    ) -> None:
        """Record precision layout check span."""
        raw_overflow = bbox_overflow_pts if bbox_overflow_pts is not None else bounding_box_drift_pts
        overflow, overflow_ok = coerce_finite_float(raw_overflow)
        box_drift, box_drift_ok = coerce_finite_float(bounding_box_drift_pts)
        baseline_drift, baseline_ok = coerce_finite_float(baseline_drift_pts)
        font_dist, _ = coerce_finite_float(font_match_distance)
        kerning, _ = coerce_finite_float(kerning_delta_pt)
        with ctx.span("verify_layout", f"page_{page_num}") as span:
            span.set_attributes({
                "page_num": page_num,
                "bounding_box_drift_pts": box_drift,
                "bbox_overflow_pts": round(overflow, 4),
                "baseline_drift_pts": round(baseline_drift, 5),
                "font_matched": font_matched,
                "font_match_distance": round(font_dist, 4),
                "kerning_delta_pt": round(kerning, 5),
                "table_grid_intact": table_grid_intact,
            })
            if not overflow_ok or not box_drift_ok or overflow < 0.0 or box_drift < 0.0 or overflow > 0.5 or box_drift > 0.5:
                span.record_error("LAYOUT_DRIFT", f"Text bounding box overflow/drift {max(overflow, box_drift):.3f} pts (limit 0.5 pts)")
            if not baseline_ok or abs(baseline_drift) > 0.0:
                span.record_error("LAYOUT_DRIFT", f"Baseline drift {baseline_drift_pts} pts violates 0pt invariant")
            if not table_grid_intact:
                span.record_error("TABLE_CORRUPTION", "Tabular column boundaries corrupted during operation")

    def trace_ocr_alignment(
        self,
        ctx: RunContext,
        page_num: int,
        character_accuracy: float,
        word_error_rate: float,
    ) -> None:
        """Record OCR bounding alignment check span."""
        with ctx.span("ocr_alignment", f"page_{page_num}") as span:
            span.set_attributes({
                "page_num": page_num,
                "character_accuracy": character_accuracy,
                "word_error_rate": word_error_rate,
            })
            if character_accuracy < 0.98:
                span.record_error("OCR_DEVIATION", f"OCR character accuracy {character_accuracy} below 98% invariant")

    def evaluate_pdf_trace(self, trace_payload: dict[str, Any]) -> dict[str, Any]:
        """Evaluate a PDF transformation trace against Tier 1, 2, and 3 invariants."""
        import uuid

        from improvement_kernel.storage.db import record_evaluation, record_run

        if not isinstance(trace_payload, dict):
            raise ValueError("trace_payload must be a dict")

        doc_id = str(trace_payload.get("doc_id") or f"doc_{uuid.uuid4().hex[:8]}")
        operation = str(trace_payload.get("operation") or "replace_text")
        raw_metrics = trace_payload.get("metrics")
        metrics = dict(raw_metrics) if isinstance(raw_metrics, dict) else {}
        champion_version = safe_champion_version(self.session, self.project)

        # Tier 1 Invariant Checks
        pdf_valid = bool(metrics.get("pdf_valid", True))
        page_count_match = bool(metrics.get("page_count_match", True))
        non_target_untouched = bool(metrics.get("non_target_untouched", True))

        t1_checks = {
            "pdf_syntax_valid": {
                "passed": pdf_valid,
                "reason": "PDF syntax is valid" if pdf_valid else "Corrupted PDF header/cross-reference table",
            },
            "page_count_match": {
                "passed": page_count_match,
                "reason": "Page count preserved" if page_count_match else "Page count mutated during edit",
            },
            "non_target_untouched": {
                "passed": non_target_untouched,
                "reason": "Non-target text and graphics untouched" if non_target_untouched else "Collateral corruption in adjacent objects",
            },
        }
        t1_passed = all(c["passed"] for c in t1_checks.values())

        # Tier 2 Metrics (reject NaN/Inf/negative values; clamp component scores to [0.0, 1.0])
        bbox_overflow, overflow_ok = coerce_finite_float(metrics.get("bbox_overflow_pts", 0.0))
        baseline_drift, drift_ok = coerce_finite_float(metrics.get("baseline_drift_pts", 0.0))
        font_distance, font_ok = coerce_finite_float(metrics.get("font_match_distance", 0.05))

        overflow_valid = overflow_ok and (bbox_overflow >= 0.0)
        font_valid = font_ok and (font_distance >= 0.0)

        overflow_score = max(0.0, min(1.0, 1.0 - (bbox_overflow / 0.5))) if (overflow_valid and bbox_overflow <= 0.5) else 0.0
        drift_score = (1.0 if abs(baseline_drift) == 0.0 else max(0.0, min(1.0, 1.0 - abs(baseline_drift)))) if drift_ok else 0.0
        font_score = max(0.0, min(1.0, 1.0 - (font_distance / 0.20))) if font_valid else 0.0

        t2_composite = round(0.40 * overflow_score + 0.35 * drift_score + 0.25 * font_score, 4)
        t2_passed = overflow_valid and drift_ok and font_valid and (t2_composite >= 0.85)

        # Tier 3 Rendering Quality
        raster_diff_ratio, raster_ok = coerce_finite_float(metrics.get("raster_diff_ratio", 0.001))
        raster_valid = raster_ok and (raster_diff_ratio >= 0.0)
        t3_score = max(0.0, min(1.0, round(1.0 - (raster_diff_ratio * 100.0), 4))) if raster_valid else 0.0
        t3_passed = raster_valid and (t3_score >= 0.80)

        overall_passed = t1_passed and t2_passed and t3_passed
        overall_score = 0.0 if not t1_passed else round(0.40 + 0.40 * t2_composite + 0.20 * t3_score, 4)
        eval_run_id = f"eval_pedit_{doc_id[:18]}_{uuid.uuid4().hex[:6]}"
        eval_trace_id = f"trace_pedit_{doc_id[:16]}_{uuid.uuid4().hex[:6]}"
        latency_ms, _ = coerce_non_negative_int(metrics.get("latency_ms", 250), default=250)

        if not t1_passed:
            failure_code = "PDF_CORRUPTION"
            error_msg = "; ".join(c["reason"] for c in t1_checks.values() if not c["passed"])
        elif not t2_passed:
            failure_code = "LAYOUT_OVERFLOW"
            error_msg = f"Spatial/font alignment below threshold ({t2_composite:.2f} < 0.85)"
        elif not t3_passed:
            failure_code = "VISUAL_RENDER_REGRESSION"
            error_msg = f"Visual raster diff score below threshold ({t3_score:.2f} < 0.80)"
        else:
            failure_code = None
            error_msg = None

        record_run(
            session=self.session,
            run_id=eval_run_id,
            trace_id=eval_trace_id,
            project=self.project,
            task_type=f"pdf_transform_{operation}",
            agent_version=champion_version,
            status="succeeded" if overall_passed else "failed",
            input_hash=doc_id,
            output_hash=str(overall_score),
            artifact_uris=[],
            cost_cents=0.0,
            latency_ms=latency_ms,
            failure_code=failure_code,
            error_message=redact_text(error_msg),
            user_feedback=redact_payload(trace_payload),
        )

        record_evaluation(
            session=self.session,
            run_id=eval_run_id,
            evaluator_name="zero_corruption_invariants",
            tier=1,
            passed=t1_passed,
            score=1.0 if t1_passed else 0.0,
            rationale="All Tier 1 invariants passed" if t1_passed else "Tier 1 failure",
            metrics=t1_checks,
        )

        record_evaluation(
            session=self.session,
            run_id=eval_run_id,
            evaluator_name="spatial_alignment_and_font_fidelity",
            tier=2,
            passed=t2_passed,
            score=t2_composite,
            rationale=f"Overflow score {overflow_score:.2f}, baseline {drift_score:.2f}, font {font_score:.2f}",
            metrics={
                "bbox_overflow_pts": bbox_overflow,
                "baseline_drift_pts": baseline_drift,
                "font_match_distance": font_distance,
            },
        )

        record_evaluation(
            session=self.session,
            run_id=eval_run_id,
            evaluator_name="visual_raster_diff",
            tier=3,
            passed=t3_passed,
            score=t3_score,
            rationale=f"Raster diff ratio {raster_diff_ratio:.5f}",
            metrics={"raster_diff_ratio": raster_diff_ratio},
        )

        return {
            "doc_id": doc_id,
            "overall_score": overall_score,
            "tier1_passed": t1_passed,
            "tier2_score": t2_composite,
            "tier3_score": t3_score,
            "status": "succeeded" if overall_passed else "failed",
        }

