# Submission readiness audit — 22 December 2026

## Verdict

The hardened FY2024 prototype is technically ready for the supplied bundle,
subject to confirming the latest live Groq run locally and completing the
submission administration. It is **not** a fully closed, production-ready
consolidation, and there is no claim that all possible future inputs are covered.

The audited upload (Git HEAD e7dc427) passed 134 existing tests. Thirty
additional boundary and accounting tests were run against the uploaded source:
28 failed and 2 passed. The same tests, with all existing cases preserved,
now pass after fixes.

## Verified results

| Check | Final result |
|---|---|
| Full pytest suite | 190 passed (164 previous + 26 follow-up) |
| Independent source-data financial checks | 53 passed |
| Phase 1 / Phase 2 / Phase 3 CLI | Exit 0 |
| Phase 3 runtime validation | 40 passed; 7 non-blocking findings; 0 blocking |
| Earlier mutation harnesses | 19 + 15 changed-input scenarios rerun, plus baseline and fresh-output reruns |
| Seven original financial outputs | Exact match after normalizing Windows/Linux line endings |
| Original 15 source files | Byte-identical to both submitted archives |
| Live Groq | Uploaded historical transcript: both requests ok; mapping abstained, 9 exception suggestions |
| AI isolation | Existing mocked failure, invalid response, injected source text and wrong-but-valid response tests passed |
| Git history | Existing history retained; final audit updates are uncommitted |
| Secret scan | No matching common Groq/OpenAI/GitHub token or private-key patterns in tracked files/reachable historical blobs; not a proof of zero secrets |

## Defects corrected

1. Missing/changed accounting policies could be ignored. Restrict this
   deterministic prototype to the supplied policy version; ignore whitespace only.
2. Extra/missing CSV fields and physical row numbers were not robust; malformed
   journal types and duplicate JSON keys could be accepted. Validate structure.
3. India TB period, entity year end/parent ownership and FX quote direction
   could conflict with the modeled scope. Validate these explicitly.
4. Acquisition note numbers could be partially parsed or duplicate facts
   accepted. Require whole unique fields and known book-value assumptions.
5. Parent investment reconciliation/elimination could use the first ledger row
   instead of the adjusted total. Use aggregate adjusted carrying amount and
   trace the related journals; require necessary source accounts and reject
   unsupported bargain purchase treatment.
6. Offsetting changes to India share capital and reserves could pass aggregate
   net-assets reconciliation. Reconcile the two equity components individually.
7. Chart roles and unsupported intercompany/revenue activity could be
   misclassified. Validate reserved roles and block unsupported active accounts.
8. CSV tie rounding could differ from JSON, large amounts could lose cents,
   and direct FX source lineage could be incomplete. Fix final rounding,
   reject precision loss and record the actual selected rate source.
9. Reports could be directed into data, and a blocked issue file could follow a
   hard link into source evidence. Guard the output path and replace atomically.

A subsequent five-case review adds supported dynamic external revenue, zero-amount validation, redundant FX consistency, stricter fair-value evidence parsing, and direct regression coverage of all four missing acquisition accounts. It passes 26 additional tests; see FIVE_CASE_AUDIT.md.

None of these changes edits original data, changes the Groq adapter, or alters
any supported original-bundle amounts or journal dispositions. Input validation
is intentionally conservative: alternative policy versions, acquisition
structures, revenue classifications or intercompany directions require explicit
implementation and evidence. A blocked run is not an AI decision.

## Independent original-bundle findings (GBP)

- External group revenue: 28,301,607.81.
- India acquisition goodwill at closing: 1,375,815.07.
- NCI profit: 60,858.06; closing NCI: 1,325,107.53.
- Journals: 14 posted, 2 rejected, 4 held.
- Intercompany original difference: 20,066.42; supported remeasurement:
  11,957.88; unresolved balance difference: 8,108.54.
- Missing SGD closing rate, missing UK acquisition/historical elimination,
  held journals and unresolved intercompany cutoff remain. Group profit,
  owners' profit, complete group CTA, total assets, total equity and translated
  SGD bank are null for documented reasons. The signed unclosed consolidated TB
  difference is 1,107,945.62. It is not silently balanced.

## Final actions

1. Apply the changed files to the user's current project (not the original data
   or current Git history). Keep a backup. Run `python -m pytest` and the
   independent verification command as documented in README. The restored
   repository's included output corresponds to the earlier successful user
   live run, not a new provider request from the audit environment.
2. With the user's own Groq key, run live and offline to separate output
   directories, check both statuses, and compare all seven official files.
3. Confirm all contributing ChatGPT/Copilot transcripts are complete, unedited
   except secret redaction, and accessible to reviewers; add the full
   conversation for this final audit.
4. Commit and push the final code and evidence without squashing existing
   history. Verify a fresh clone from the submitted GitHub URL and reviewer
   access. Send the requested submission email with bundle ID NWG-D0BC.

The remote repository, reviewer permissions, live API availability after these
fixes, and evaluator's judgment were not independently verified from this
environment. No grade or hiring outcome is guaranteed.
