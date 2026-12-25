"""D03: Shared human attestation / rejection resolution across delivery status, worklist, and followup.

All three views MUST use the exact same rule, scoped by ``(project_id, requirement_id)``
and matched by the **current latest artifact's ``content_hash``**:

1. All historical attestations are preserved append-only (never deleted or mutated).
2. For the current artifact's ``content_hash``, find attestations targeting any artifact of this
   requirement with that same ``content_hash`` (newest ``attestation.id`` first).
3. If the latest attestation matching the current ``content_hash`` has conclusion ``rejected``:
   the current version is ``human_rejected`` (even if an older artifact with a different hash
   receives a later backfill attestation, or if the same content is re-exported under a new
   layout, or if content changes A -> B -> A back to rejected content A).
4. If a subsequent valid ``confirmed`` attestation is recorded for the current ``content_hash``,
   the rejection on that content is resolved (both historical rows remain intact).
5. If no attestation exists for the current ``content_hash`` (content genuinely changed after a
   previous rejection), ``human_rejected`` is False and the requirement awaits fresh review, while
   the historical rejection is still surfaced in followup as ``reexported_changed``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


@dataclass(frozen=True)
class RequirementAttestationResolution:
    latest_artifact: Any | None
    latest_attestation: Any | None
    effective_current_attestation: Any | None
    human_rejected: bool
    active_rejection: Any | None
    active_rejection_artifact: Any | None
    historical_rejection: Any | None
    historical_rejection_artifact: Any | None
    current_confirmed_after_rejection: bool

    @property
    def display_rejection(self) -> Any | None:
        """Rejection to surface in delivery status / followup (active takes priority)."""
        if self.active_rejection is not None:
            return self.active_rejection
        if self.current_confirmed_after_rejection:
            return None
        return self.historical_rejection

    @property
    def display_rejection_artifact(self) -> Any | None:
        if self.active_rejection is not None:
            return self.active_rejection_artifact
        if self.current_confirmed_after_rejection:
            return None
        return self.historical_rejection_artifact


def resolve_requirement_attestation_state(
    *,
    project_id: int,
    requirement_id: int,
    artifacts: list[Any],
    attestations: list[Any],
) -> RequirementAttestationResolution:
    scoped_artifacts = sorted(
        (
            row
            for row in artifacts
            if int(row.project_id) == int(project_id)
            and int(row.requirement_id) == int(requirement_id)
        ),
        key=lambda row: int(row.id),
        reverse=True,
    )
    scoped_attestations = sorted(
        (
            row
            for row in attestations
            if int(row.project_id) == int(project_id)
            and int(row.requirement_id) == int(requirement_id)
        ),
        key=lambda row: int(row.id),
        reverse=True,
    )

    latest_artifact = scoped_artifacts[0] if scoped_artifacts else None
    latest_attestation = scoped_attestations[0] if scoped_attestations else None
    artifacts_by_id = {int(entry.id): entry for entry in scoped_artifacts}

    latest_hash = _text(getattr(latest_artifact, "content_hash", None)) if latest_artifact is not None else ""
    current_content_attestations: list[tuple[Any, Any]] = []
    if latest_hash:
        for att in scoped_attestations:
            art = artifacts_by_id.get(int(att.artifact_id))
            if art is not None and _text(art.content_hash) == latest_hash:
                current_content_attestations.append((att, art))

    effective_current_attestation = (
        current_content_attestations[0][0] if current_content_attestations else None
    )
    effective_current_artifact = (
        current_content_attestations[0][1] if current_content_attestations else None
    )

    human_rejected = bool(
        effective_current_attestation is not None
        and _text(effective_current_attestation.conclusion) == "rejected"
    )
    current_confirmed_after_rejection = bool(
        effective_current_attestation is not None
        and _text(effective_current_attestation.conclusion) == "confirmed"
    )

    active_rejection = effective_current_attestation if human_rejected else None
    active_rejection_artifact = effective_current_artifact if human_rejected else None

    # For historical rejection (when content changed to a new hash with no attestation yet),
    # prefer the rejection attached to the newest rejected artifact (tie-break by attestation id).
    historical_candidates: list[tuple[int, int, Any, Any]] = []
    for att in scoped_attestations:
        if _text(att.conclusion) != "rejected":
            continue
        art = artifacts_by_id.get(int(att.artifact_id))
        if art is None:
            continue
        historical_candidates.append((int(art.id), int(att.id), att, art))
    historical_candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    historical_rejection = historical_candidates[0][2] if historical_candidates else None
    historical_rejection_artifact = historical_candidates[0][3] if historical_candidates else None

    return RequirementAttestationResolution(
        latest_artifact=latest_artifact,
        latest_attestation=latest_attestation,
        effective_current_attestation=effective_current_attestation,
        human_rejected=human_rejected,
        active_rejection=active_rejection,
        active_rejection_artifact=active_rejection_artifact,
        historical_rejection=historical_rejection,
        historical_rejection_artifact=historical_rejection_artifact,
        current_confirmed_after_rejection=current_confirmed_after_rejection,
    )
