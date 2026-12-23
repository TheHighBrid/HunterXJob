# JT5 coordination blueprint

**Current revision:** 2026-10-16. **Owner:** Don TheHighBrid. **Integration lead:** Underboss Sol 5.6.

This replaces the stale October 13 phase queue and Grok-primary assignment. [The earlier text](../archive/JT5_COORDINATION_BEFORE_2026-10-16.md) is retained as history only. [AGENTS.md](../../AGENTS.md), explicit owner direction and current task claims determine authority. Grok remains inactive.

## North Star

Deliver autonomous job hunting with truthful materials, real employer submission, evidence-backed confirmation, duplicate prevention and recoverable failures. Supervision is a rollout stage. JT5 simplifies owner Apply to reservation plus dispatch while preserving authentication, ownership, atomic duplicate prevention and honest uncertainty. Target integrity and operational release controls remain required.

## Current baseline

- Main: `0c169a673ca0feb8cbbb806dcd6b5d532fb71c06`, including \#704, \#706 and \#675.  
- Running API/worker: `28b70d530055d3c37e0c57364f1428900bee48ac`, image `jobtomatik:28b70d5`.  
- \#711 candidate: `4c9914a21aafb46efca051236ec7a403762f5733`; concurrent PostgreSQL and image proof pass, full CI pending.  
- Build/test/deployment identity and employer confirmation remain separate claims.  
- \#681 and the \#697-\#703 chain are integrated through \#704; do not restart their old merge queue.  
- \#706 is merged and deployed; its quality findings are closed.  
- OVH administration is online; services, source image, release flags and hardware were freshly inspected.

See [status](../PROJECT_STATUS.md) and [evidence](../EVIDENCE.md) for exact claims and confidence boundaries.

## Execution sequence

| Order | Bounded lane | Closure |
| :---- | :---- | :---- |
| 1 | Late-result repair \#711 | Final-head checks and independent integration, then guarded promotion with retained outcome/flag invariants |
| 2 | Outcome reconciliation / classification | Same-attempt evidence reconciliation, no replay; known pre-browser failures classified accurately |
| 3 | Remaining branch and tracker deltas | Review \#674 and diagnostics; \#675 is merged against current main; close only verified superseded scope |
| 4 | Host and release acceptance | Current host attestation, restore/recovery evidence, resource/cost record and exact Android artifact provenance |
| 5 | Supported-platform certification | Representative live evidence within exact authorization, truthful outcomes and incident controls |
| 6 | Bounded unattended operation | Approved policies, certified adapters, caps, monitoring and tested rollback |

[The roadmap](../ROADMAP.md) defines milestone dependencies and planning estimates. Use independent checks while long CI runs; host administration is currently available.

## Participant model

| Alias | Responsibility |
| :---- | :---- |
| Don TheHighBrid | Product, governance and final release / real-world decisions |
| Underboss Sol 5.6 | Standing integration sequencing and independent verification |
| Caporegime Sol 6.1 | Assigned critical-path implementation/review |
| Consigliere | Advisory role when explicitly appointed; no permanent holder assumed |
| Assigned Caporegime / Soldatos | Bounded implementation, release, adapter or operations lanes |
| Associates | CI, dependency proposals and review findings |

The [full Famiglia roster](../GOVERNANCE.md) preserves actual identities, inactive participants and existing authority. Model names do not grant GitHub permissions.

## Coordination rules

1. Claim task, branch, base SHA, files and acceptance tests on issue \#252 before editing.  
2. Use one writer per branch. Inspect current claims before overlapping shared files.  
3. Do not revive obsolete branch chains or delete legacy paths without a current caller inventory.  
4. Keep exact-head code checks separate from host verification and employer receipts.  
5. Do not treat four core protections as permission to bypass `ALLOW_REAL_APPLICATION_SUBMIT`, privacy, target integrity or a global stop control.  
6. Keep release flags and real-world actions within the owner's actual authorization.  
7. Preserve canonical historical evidence; append new receipts rather than rewriting provenance.  
8. Passing focused tests does not authorize self-merging a contributor lane.  
9. Replan from stronger evidence; do not make the owner repeatedly diagnose ordinary defects.

## Handoff receipt

```
Task / alias:
PR / branch:
Base SHA / head SHA / tree:
Files:
Verified commands and results:
Artifacts and runtime:
Deployed or source-only:
Unresolved findings:
Preserved invariants:
Next exact step:
```

## Documentation precedence

Explicit owner direction and current verified evidence take precedence over planning predictions. Use the current status, product and roadmap documents for current claims. The historical 42-day plan and archived blueprints preserve context but do not create current assignments, receipt quotas or release certification.