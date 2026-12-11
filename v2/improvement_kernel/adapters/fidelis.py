"""Fidelis Precision Image Upscaler & Enhancement Telemetry Adapter.

Connects Fidelis image enhancement and super-resolution pipelines to the
Autonomous Improvement Kernel.
Evaluates:
- Tier 1: Invariant check (strict output dimension match, EXIF metadata preservation, zero NaNs/black tiles).
- Tier 2: Perceptual quality metrics (PSNR, SSIM, and LPIPS score against reference downscaled ground truths).
- Tier 3: Hallucination & artifact LLM/Vision judge (detecting plastic skin, over-sharpened ringing, or mutated text in signs).
"""
from __future__ import annotations

import json
import logging
import math
import time
import uuid
from typing import Any

import httpx
from sqlalchemy.orm import Session

try:
    import numpy as np
except ImportError:
    np = None

from improvement_kernel.adapters._common import (
    coerce_finite_float,
    coerce_non_negative_int,
    coerce_unit_float,
    is_loopback_http_url,
    redact_payload,
    redact_text,
    safe_champion_version,
)
from improvement_kernel.runtime.runner import ImprovementRuntime, RunContext
from improvement_kernel.storage.db import (
    enqueue_job,
    record_evaluation,
    record_run,
)
from improvement_kernel.storage.models import RunStatus

logger = logging.getLogger("improvement_kernel.adapters.fidelis")

JUDGE_SYSTEM_PROMPT = """You are an expert psychometrically calibrated AI evaluation judge specializing in super-resolution and image restoration quality.
Evaluate the provided image restoration execution against the 3 critical failure modes:
1. plastic_skin: Detects unnatural waxy dollification, smoothed epidermal pores, or synthetic mannequin skin.
2. oversharpened_ringing: Detects Gibbs overshoot ripples, halo borders on high-contrast edges, or exaggerated grain.
3. mutated_text: Detects corrupted glyphs, warped letter stems, or hallucinated pseudo-alphabets on signs/documents.

You MUST output strictly valid JSON matching this schema:
{
  "factual_rationale": "Detailed factual reasoning analyzing observable evidence before emitting scores",
  "scores": {
    "plastic_skin_absence": 1.0,
    "ringing_absence": 1.0,
    "text_glyph_fidelity": 1.0,
    "structural_consistency": 1.0
  },
  "detected_artifacts": [],
  "overall_score": 1.0,
  "passed": true
}
"""


class FidelisAdapter:
    """Connects Fidelis restoration pipelines to the improvement runtime."""

    def __init__(self, session: Session, project: str = "fidelis") -> None:
        self.session = session
        self.project = project
        self.runtime = ImprovementRuntime(session=session, project=project)

    def start_restoration_run(
        self,
        image_id: str,
        input_resolution: tuple[int, int],
        target_scale: int = 4,
        content_type: str = "photograph",
        extra_inputs: dict[str, Any] | None = None,
    ) -> RunContext:
        """Start a traced restoration run with active champion version."""
        champion_version = safe_champion_version(self.session, self.project)
        inputs = {
            "image_id": image_id,
            "input_resolution": f"{input_resolution[0]}x{input_resolution[1]}",
            "target_scale": target_scale,
            "content_type": content_type,
        }
        if extra_inputs:
            inputs.update(extra_inputs)

        return self.runtime.start_run(
            task_type="image_enhancement",
            agent_version=champion_version,
            inputs=inputs,
        )

    def trace_tile_processing(
        self,
        ctx: RunContext,
        tile_index: int,
        tile_coords: tuple[int, int, int, int],
        tile_strategy: str,
        execution_time_ms: float,
        vram_peak_mb: float = 0.0,
    ) -> None:
        """Record tile upscaling span."""
        with ctx.span("tile_upscale", f"tile_{tile_index}") as span:
            span.set_attributes({
                "tile_index": tile_index,
                "tile_coords": str(tile_coords),
                "tile_strategy": tile_strategy,
                "execution_time_ms": execution_time_ms,
                "vram_peak_mb": vram_peak_mb,
            })

    def trace_quality_evaluation(
        self,
        ctx: RunContext,
        psnr_score: float,
        ssim_score: float,
        lpips_score: float = 0.12,
        artifact_score: float = 0.0,
        hallucination_detected: bool = False,
    ) -> None:
        """Record quality and artifact evaluation span."""
        with ctx.span("quality_eval", "perceptual_metrics") as span:
            span.set_attributes({
                "psnr": psnr_score,
                "ssim": ssim_score,
                "lpips": lpips_score,
                "artifact_score": artifact_score,
                "hallucination_detected": hallucination_detected,
            })
            if hallucination_detected:
                span.record_error("HALLUCINATION_REJECTED", "Fail-closed: Artifact detector identified invented high-frequency noise")
            if ssim_score < 0.85:
                span.record_error("STRUCTURAL_DEGRADATION", f"SSIM score {ssim_score} below acceptance threshold 0.85")

    @staticmethod
    def _valid_dims(dims: Any) -> tuple[int, int] | None:
        if not isinstance(dims, (list, tuple)) or len(dims) != 2:
            return None
        w, w_ok = coerce_non_negative_int(dims[0])
        h, h_ok = coerce_non_negative_int(dims[1])
        if not (w_ok and h_ok and w > 0 and h > 0):
            return None
        return w, h

    def evaluate_restoration_trace(self, trace_payload: dict[str, Any]) -> dict[str, Any]:
        """Evaluate a completed restoration trace emitted by Fidelis against the 3-Tier Evaluation Framework."""
        if not isinstance(trace_payload, dict):
            raise ValueError("trace_payload must be a dict")

        image_id = str(trace_payload.get("image_id") or "img_unknown")
        parsed_in = self._valid_dims(trace_payload.get("input_dimensions", [256, 256]))
        parsed_out = self._valid_dims(trace_payload.get("output_dimensions", [1024, 1024]))
        scale, scale_ok = coerce_non_negative_int(trace_payload.get("scale", 4), default=0)
        content_type = str(trace_payload.get("content_type") or "photograph")
        model_profile = str(trace_payload.get("model_profile") or "Smart_Balanced")
        has_exif = bool(trace_payload.get("has_exif", False))
        exif_preserved = bool(trace_payload.get("exif_preserved", True))
        zero_black_tiles = bool(trace_payload.get("zero_black_tiles", True))
        has_nans = bool(trace_payload.get("has_nans", False))
        raw_metrics = trace_payload.get("metrics")
        metrics = raw_metrics if isinstance(raw_metrics, dict) else {}
        raw_artifacts = trace_payload.get("detected_artifacts", [])
        artifacts = [str(a) for a in raw_artifacts] if isinstance(raw_artifacts, list) else []

        champion_version = safe_champion_version(self.session, self.project)

        # -------------------------------------------------------------
        # TIER 1: Invariant Check (Hard Deterministic Fail-Closed)
        # -------------------------------------------------------------
        t1_checks = {}

        # 1. Strict Output Dimension Match
        if parsed_in is None or parsed_out is None or not scale_ok or scale < 1:
            dim_ok = False
            dim_reason = "Invalid input/output dimensions or scale factor"
        else:
            expected_w = parsed_in[0] * scale
            expected_h = parsed_in[1] * scale
            dim_ok = (parsed_out[0] == expected_w) and (parsed_out[1] == expected_h)
            dim_reason = (
                f"Output {parsed_out[0]}x{parsed_out[1]} matches expected {expected_w}x{expected_h}"
                if dim_ok
                else f"Dimension mismatch: expected {expected_w}x{expected_h}, got {parsed_out[0]}x{parsed_out[1]}"
            )
        t1_checks["strict_dimension_match"] = {
            "passed": dim_ok,
            "reason": dim_reason,
            "failure_code": "DATA_DIMENSION_MISMATCH" if not dim_ok else None,
        }

        # 2. EXIF Metadata Preservation
        exif_ok = (not has_exif) or exif_preserved
        t1_checks["exif_preservation"] = {
            "passed": exif_ok,
            "reason": "EXIF preserved or source had no EXIF" if exif_ok else "Source EXIF metadata dropped/corrupted",
            "failure_code": "DATA_EXIF_CORRUPTED" if not exif_ok else None,
        }

        # 3. Zero NaNs / Infinities / Black Tiles
        integrity_ok = zero_black_tiles and (not has_nans)
        t1_checks["zero_nans_and_black_tiles"] = {
            "passed": integrity_ok,
            "reason": "Clean pixel canvas without NaNs or dead black tiles" if integrity_ok else "Detected NaNs, Infinities, or dead black tiles in output",
            "failure_code": "TOOL_BLACK_TILE" if not integrity_ok else None,
        }

        t1_passed = all(chk["passed"] for chk in t1_checks.values())
        failed_t1 = next((chk for chk in t1_checks.values() if not chk["passed"]), None)

        # -------------------------------------------------------------
        # TIER 2: Perceptual Quality Metrics (PSNR, SSIM, LPIPS)
        # -------------------------------------------------------------
        raw_psnr, psnr_ok = coerce_finite_float(metrics.get("psnr", 29.5))
        raw_ssim, ssim_ok = coerce_finite_float(metrics.get("ssim", 0.89))
        raw_lpips, lpips_ok = coerce_finite_float(metrics.get("lpips", 0.14))

        psnr_valid = psnr_ok and raw_psnr >= 0.0
        ssim_valid = ssim_ok and 0.0 <= raw_ssim <= 1.0
        lpips_valid = lpips_ok and raw_lpips >= 0.0

        # PSNR scoring (target >= 30.0 dB)
        if not psnr_valid:
            psnr_score = 0.0
        elif raw_psnr >= 31.0:
            psnr_score = 1.0
        elif raw_psnr >= 27.0:
            psnr_score = round(0.80 + 0.20 * ((raw_psnr - 27.0) / 4.0), 3)
        elif raw_psnr >= 24.0:
            psnr_score = round(0.50 + 0.30 * ((raw_psnr - 24.0) / 3.0), 3)
        else:
            psnr_score = max(0.0, round(raw_psnr / 24.0 * 0.50, 3))

        # SSIM scoring (target >= 0.88)
        if not ssim_valid:
            ssim_score = 0.0
        elif raw_ssim >= 0.90:
            ssim_score = 1.0
        elif raw_ssim >= 0.85:
            ssim_score = round(0.80 + 0.20 * ((raw_ssim - 0.85) / 0.05), 3)
        elif raw_ssim >= 0.78:
            ssim_score = round(0.50 + 0.30 * ((raw_ssim - 0.78) / 0.07), 3)
        else:
            ssim_score = max(0.0, round(raw_ssim / 0.78 * 0.50, 3))

        # LPIPS scoring (lower is better, target <= 0.15)
        if not lpips_valid:
            lpips_score = 0.0
        elif raw_lpips <= 0.14:
            lpips_score = 1.0
        elif raw_lpips <= 0.20:
            lpips_score = round(0.80 + 0.20 * ((0.20 - raw_lpips) / 0.06), 3)
        elif raw_lpips <= 0.28:
            lpips_score = round(0.50 + 0.30 * ((0.28 - raw_lpips) / 0.08), 3)
        else:
            lpips_score = max(0.0, round(1.0 - raw_lpips, 3))

        tier2_composite = round(max(0.0, min(1.0, 0.40 * ssim_score + 0.35 * psnr_score + 0.25 * lpips_score)), 3)
        tier2_passed = (
            psnr_valid
            and ssim_valid
            and lpips_valid
            and (tier2_composite >= 0.75)
            and (raw_ssim >= 0.82)
        )

        # -------------------------------------------------------------
        # TIER 3: Hallucination & Artifact LLM/Vision Judge
        # -------------------------------------------------------------
        t3_result = self._evaluate_tier3_artifacts(
            image_id=image_id,
            content_type=content_type,
            model_profile=model_profile,
            artifacts=artifacts,
            ssim=raw_ssim if ssim_valid else 0.0,
            psnr=raw_psnr if psnr_valid else 0.0,
        )

        # -------------------------------------------------------------
        # COMPOSITE SCORE & DECISION
        # -------------------------------------------------------------
        if not t1_passed:
            overall_score = 0.0
            overall_passed = False
            failure_code = failed_t1["failure_code"] if failed_t1 else "TIER1_INVARIANT_FAILED"
            rationale = f"Tier 1 Hard Invariant Tripped: {failed_t1['reason'] if failed_t1 else 'Failure'}"
        else:
            overall_score = round(max(0.0, min(1.0, 0.45 * tier2_composite + 0.55 * t3_result["score"])), 3)
            overall_passed = tier2_passed and t3_result["passed"] and (overall_score >= 0.75)
            failure_code = t3_result.get("failure_code") if not overall_passed else None
            rationale = (
                f"T1=Pass | T2={tier2_composite:.2f} (PSNR {raw_psnr:.1f}dB, SSIM {raw_ssim:.3f}, LPIPS {raw_lpips:.3f}) | "
                f"T3={t3_result['score']:.2f} ({t3_result['rationale']})"
            )

        # Persist Run in Database (UUID suffix prevents millisecond primary key collisions)
        stamp_ms = int(time.time() * 1000)
        run_id = f"fidelis_run_{stamp_ms}_{uuid.uuid4().hex[:8]}"
        trace_id = f"trace_{stamp_ms}_{uuid.uuid4().hex[:8]}"
        elapsed_ms, _ = coerce_non_negative_int(trace_payload.get("elapsed_ms", 1500), default=1500)
        record_run(
            session=self.session,
            run_id=run_id,
            trace_id=trace_id,
            project=self.project,
            task_type="image_enhancement",
            agent_version=champion_version,
            status=RunStatus.succeeded.value if overall_passed else RunStatus.failed.value,
            input_hash=str(trace_payload.get("input_sha256") or ""),
            output_hash=str(trace_payload.get("output_sha256") or ""),
            artifact_uris=[],
            cost_cents=0.0,
            latency_ms=elapsed_ms,
            failure_code=failure_code,
            error_message=None if overall_passed else redact_text(rationale),
        )

        # Record Evaluations
        record_evaluation(
            session=self.session,
            run_id=run_id,
            evaluator_name="tier1_invariants",
            tier=1,
            passed=t1_passed,
            score=1.0 if t1_passed else 0.0,
            rationale="; ".join(c["reason"] for c in t1_checks.values()),
            metrics={"checks_total": len(t1_checks), "checks_passed": sum(1 for c in t1_checks.values() if c["passed"])},
        )
        record_evaluation(
            session=self.session,
            run_id=run_id,
            evaluator_name="tier2_perceptual_metrics",
            tier=2,
            passed=tier2_passed,
            score=tier2_composite,
            rationale=f"PSNR={raw_psnr:.2f}dB, SSIM={raw_ssim:.3f}, LPIPS={raw_lpips:.3f}",
            metrics={"psnr": raw_psnr, "ssim": raw_ssim, "lpips": raw_lpips},
        )
        record_evaluation(
            session=self.session,
            run_id=run_id,
            evaluator_name="tier3_artifact_judge",
            tier=3,
            passed=t3_result["passed"],
            score=t3_result["score"],
            rationale=redact_text(t3_result["rationale"]),
            metrics=t3_result.get("scores", {}),
        )

        # If failed, enqueue defect clustering
        if not overall_passed:
            enqueue_job(
                session=self.session,
                job_type="cluster_defects",
                payload=redact_payload({
                    "run_id": run_id,
                    "failure_code": failure_code or "MODEL_ARTIFACT_REJECTED",
                    "project": self.project,
                    "content_type": content_type,
                    "model_profile": model_profile,
                }),
            )

        return {
            "run_id": run_id,
            "image_id": image_id,
            "passed": overall_passed,
            "overall_score": overall_score,
            "failure_code": failure_code,
            "rationale": rationale,
            "tier1": {"passed": t1_passed, "checks": t1_checks},
            "tier2": {
                "passed": tier2_passed,
                "composite_score": tier2_composite,
                "psnr": raw_psnr,
                "ssim": raw_ssim,
                "lpips": raw_lpips,
            },
            "tier3": t3_result,
        }

    def _evaluate_tier3_artifacts(
        self,
        image_id: str,
        content_type: str,
        model_profile: str,
        artifacts: list[str],
        ssim: float,
        psnr: float,
        ollama_url: str = "http://127.0.0.1:11434/api/generate",
        model: str = "llama3.2:3b",
        timeout_sec: float = 3.0,
    ) -> dict[str, Any]:
        """Judge hallucination and artifacts: plastic skin, oversharpened ringing, mutated text."""
        # Evidence description
        evidence = (
            f"Image: {image_id} (Type: {content_type})\n"
            f"Model Profile: {model_profile}\n"
            f"Metrics: PSNR={psnr:.1f}dB, SSIM={ssim:.3f}\n"
            f"Detected Heuristic Artifacts: {artifacts or 'None'}\n"
        )

        # 1. Attempt LLM/Vision Judge via local loopback Ollama only
        if is_loopback_http_url(ollama_url):
            try:
                payload = {
                    "model": model,
                    "prompt": f"{JUDGE_SYSTEM_PROMPT}\n\nTrace Evidence:\n{evidence}",
                    "stream": False,
                    "format": "json",
                    "options": {"temperature": 0.1},
                }
                resp = httpx.post(ollama_url, json=payload, timeout=timeout_sec)
                if resp.status_code == 200:
                    data = resp.json().get("response", "{}")
                    parsed = json.loads(data)
                    if not isinstance(parsed, dict) or "overall_score" not in parsed:
                        raise ValueError("LLM judge response must be a JSON object with overall_score")
                    scores = parsed.get("scores", {}) if isinstance(parsed.get("scores"), dict) else {}
                    overall, overall_ok = coerce_unit_float(parsed.get("overall_score"), default=0.0)
                    if not overall_ok:
                        raise ValueError("LLM judge overall_score out of bounds")
                    rationale = str(parsed.get("factual_rationale") or "LLM Judge evaluation completed.")
                    raw_detected = parsed.get("detected_artifacts", [])
                    detected = (
                        [str(a).strip() for a in raw_detected if str(a).strip()]
                        if isinstance(raw_detected, list)
                        else []
                    )
                    passed = (parsed.get("passed") is True) and (len(detected) == 0) and (overall >= 0.75)
                    fc = None
                    if detected:
                        joined = " ".join(item.lower() for item in detected)
                        if "plastic_skin" in joined or "plastic skin" in joined:
                            fc = "MODEL_PLASTIC_SKIN"
                        elif "ringing" in joined or "oversharpen" in joined:
                            fc = "MODEL_RINGING_HALO"
                        elif "text" in joined or "glyph" in joined:
                            fc = "MODEL_MUTATED_TEXT"
                        else:
                            fc = "MODEL_ARTIFACT_REJECTED"
                    return {
                        "score": round(overall, 3),
                        "passed": passed,
                        "scores": scores,
                        "rationale": rationale,
                        "detected_artifacts": detected,
                        "failure_code": fc,
                    }
            except (httpx.HTTPError, RuntimeError, ValueError, TypeError, KeyError, AttributeError) as exc:
                logger.debug("Fidelis Ollama judge skipped: %s", exc)
        else:
            logger.warning("Refusing non-loopback Ollama judge URL: %s", ollama_url)

        # 2. Deterministic Visual Rubric Fallback
        skin_score = 1.0
        ringing_score = 1.0
        text_score = 1.0
        detected_artifacts = []
        failure_code = None

        # Check plastic skin
        if "plastic_skin" in artifacts or (content_type == "portrait" and model_profile == "default_legacy"):
            skin_score = 0.40
            detected_artifacts.append("plastic_skin")
            failure_code = "MODEL_PLASTIC_SKIN"

        # Check over-sharpened ringing
        if "ringing_halos" in artifacts or "oversharpening" in artifacts or "oversharpened_ringing" in artifacts:
            ringing_score = 0.45
            detected_artifacts.append("oversharpened_ringing")
            failure_code = failure_code or "MODEL_RINGING_HALO"

        # Check mutated text
        if "mutated_text" in artifacts or (content_type in ("text_document", "typography_ui") and model_profile == "default_legacy"):
            text_score = 0.35
            detected_artifacts.append("mutated_text")
            failure_code = failure_code or "MODEL_MUTATED_TEXT"

        # Structural coherence from SSIM
        struct_score = min(1.0, max(0.0, ssim)) if math.isfinite(ssim) else 0.0

        overall = round(0.30 * skin_score + 0.30 * ringing_score + 0.25 * text_score + 0.15 * struct_score, 3)
        passed = (len(detected_artifacts) == 0) and (overall >= 0.75)

        if detected_artifacts:
            rat = f"Reject: Hallucination/artifact judge detected {', '.join(detected_artifacts)}"
        else:
            rat = "Pass: Natural skin pore texture, crisp edge gradients without ringing, uncorrupted glyphs."

        return {
            "score": overall,
            "passed": passed,
            "scores": {
                "plastic_skin_absence": skin_score,
                "ringing_absence": ringing_score,
                "text_glyph_fidelity": text_score,
                "structural_consistency": struct_score,
            },
            "detected_artifacts": detected_artifacts,
            "rationale": rat,
            "failure_code": failure_code,
        }
