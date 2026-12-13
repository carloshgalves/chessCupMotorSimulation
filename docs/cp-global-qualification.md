# Historical motor qualification v3

Goal: historically representative engines, comparable peak strength, strategic and tactical characteristics and historical opening repertoire, not deterministic imitation.

The ideal global signed CP gap is ±1. FIT tolerance is ±3; TUNE and TEST tolerance are ±5. A signed global descriptive score uses numeric-position weights and is accompanied by the weighted absolute panel gap to expose cancellation. Existing phase balance, severe-error, mate and coverage checks remain in force. A/B/C/D are descriptive categories, not activation decisions. Missing TUNE or TEST is incomplete evidence. TEST never enters candidate selection; previously inspected reserved data is diagnostic, and a fresh independent sample is required for confirmatory claims.

Do not merge a profile merely because an aggregate CP score is in range. Verify identical source, recipe, profile, engine and book hashes; independent evidence, legal UCI, reproducibility, competitive sanity and historical style/repertoire are required. Runtime currently enforces a fixed node cap and reviewed product assets; do not silently substitute a CP candidate.

Existing workflow runs use their original commit and must finish unchanged. Reclassify their artifacts without overwriting them. The new executor is isolated from legacy checkpoint identities; finish or archive old local runs with the old image. No automatic third development pass. New runs should avoid overlapping existing jobs and preserve the five locked active baselines.

## Adaptive search

Use a fixed per-player recipe (personality, depth, node cap); do not introduce position-dependent budgets to imitate human cognition. First pass screens broad depth, profile and node choices, with verified FIT reuse. A second pass is permitted only when the development target is missed and a previous refinement has not consumed the budget. Explore at most twelve additional recipes. Development eligibility and early stopping are separate: FIT ±3 and TUNE ±5 permit TEST, while a weighted signed development gap of ±1 and weighted absolute panel gap ≤3 permit early stopping. TEST never selects recipes. Equivalent development scores prefer complete measured mean-node telemetry, then lower nominal node cap and depth. Missing telemetry cannot imply zero cost. Existing refined FIT counts as a consumed refinement. Legacy checkpoints remain untouched.

## Wave-two follow-up

Wave-two run 46726425752 is frozen by `docs/evidence/cp-wave2-manifest.json`. Archive the full reports and checkpoints off-tree in a draft release; retain the original artifacts. The four explicitly authorized recovery searches use the previous exact selected profile as a new anchor and conservative fixed evaluation perturbations, excluding measured search recipes when identifiable. The new cycle has at most two passes and twelve additional fine recipes. Keres uses the same frozen recipe and a fresh subset of excluded-test trajectories, excluding games and four-field FENs of the original CP panels. Insufficient independent support is reported, never repaired by sampling inspected games. No test feedback enters recipe selection; no automatic activation.

Two explicitly approved product exceptions, Chiburdanidze and Vachier-Lagrave, are frozen by exact profile bytes and book hashes; these are not scientific qualifications, and future runs must not recalibrate them. The ±10 cp phase limit remains mandatory for every new ordinary qualification.

The third wave is Aronian, Gelfand, Grischuk, Ding Liren, Bronstein, Gligoric, Mamedyarov and Mequinho. The follow-up has a global calibration matrix concurrency limit of four; no duplicate push/PR launch of the prior global matrix.

## 24-hour resumable execution

GitHub-hosted jobs are hard-limited to six hours. The remaining-roster workflow uses cooperative slices of up to 315 calibration minutes, retaining a 45-minute runner margin, with a total allocated calibration budget of 1440 minutes (five slices maximum). Interrupted six-hour jobs receive the remaining 1080 minutes. State includes original prior evidence, exact code revision, checkpoint rows and remaining budget. Every resumed stage must pass the original checkpoint binding and replay verification. A completed report is retained, not re-run. No new pass is counted on continuation. The new workflow shares the previous follow-up concurrency group and never cancels it. The matrix covers all non-frozen players except Keres, whose independent corpus is insufficient and needs expansion. Calibration results are not automatically activated.

## Numerical product qualification and deferred confirmation

The maintainer authorized product use of Taimanov, Gligoric, Grischuk, Mamedyarov, Portisch and Ivanchuk from run 47092941519. Their exact profile bytes, recipe, corpus and opening-book hashes and panel summaries are frozen. Scientific gates and original confidence intervals remain recorded; UNCERTAIN_EQUIVALENCE and insufficient statistical support are not automatic vetoes when all product numerical gates pass. Product minimum: 80% numeric coverage, 8 numeric observations per phase, 20 distinct games per panel; FIT/TUNE/TEST ±3/±5/±5 cp, each phase ±10 cp, global ±3 cp and mean absolute panel delta ≤4 cp, severe/mate differences ≤5 percentage points. No missing TEST or missing phase can be treated as a pass. A smaller sample is not proof of equivalence. Confirmation and richer style evidence are deferred to a final review of all frozen engines. Capablanca's existing global +3.8627 cp remains outside the product margin despite the sample waiver.

## Signed development response v1

The delta is human loss minus engine loss: positive means stronger, negative weaker. The next bounded search uses the exact previously selected bytes as anchor and only FIT/TUNE scores for parameter direction. A positive excess prioritizes lower depth and fewer nodes; a negative excess increases them. When FIT and TUNE conflict, sample both directions and prioritize the phase imbalance. Interpolate only between observed same-profile, same-other-coordinate points with opposite errors. Preserve one anchor control; filter known recipe duplicates and retain one reverse-direction check for non-monotonic strength. Static profile variants address phase imbalance without per-phase runtime search budgets. Each cycle has no more than two passes and twelve new refinement recipes. Original independent statistical thresholds remain unchanged; the product assessment is separate, with explicit minimum support and the same numeric margins. A previously inspected TEST is labeled reused diagnostic rather than independent confirmation; it never supplies adjustment direction. Frozen assets are rejected by the new calibration entry point.

## Kamsky product release

Run 47472604485 artifact 15945499982: exact mid-toward-50 recipe, depth 20, 4,250,000 nodes; FIT -1.8944, TUNE -1.6453, TEST +3.0525, global +0.5721 cp, max phase 8.7361 cp. Numeric product eligibility is established; confidence interval is inconclusive and scientific confirmation remains pending. Freeze exact profile and book hashes.

## Fine recovery v2

Use latest report SHA-bound anchors for Capablanca, Leko, Carlsen, Shirov. Prioritize small static opening/middle/endgame perturbations (5% and 10%) when phase balance is near the boundary; expand TUNE shortlist to eight and retain the previous anchor and first-pass winner. Reuse validated engine moves/telemetry only for the exact profile SHA, depth, node limit and historical position; recompute adaptive Stockfish reference and scores for the full new candidate set. The old report only proves the selected profile bytes, so do not reuse other historical recipes by name. No prior TEST rows are reused for tuning. Capablanca and Shirov's repeated reserved panel remains diagnostic, not independent confirmation. Checkpoint identity includes the new strategy, product policy and cache code. Preserve all old run artifacts; no frozen engine is recalibrated.

## Capablanca product release — 2026-12-08

Run 47846132011 artifact 16106329790, exact retry-anchor depth 18 and 1,470,000 nodes. FIT +0.6426156, TUNE +2.2201826, TEST diagnostic +4.6080808, global +2.3440528, max absolute phase 9.3214286 cp. All product numerical requirements pass; TEST has 33 distinct games and 67 numeric positions, including 10 endgames. Scientific gate INSUFFICIENT_RESERVED_EVIDENCE, reused reserved diagnostic, independent confirmation pending. Other latest reports: Leko TUNE middlegame +10.95; Carlsen TUNE endgame -12; Shirov diagnostic TEST opening -14.1734694. No other promotion or recalibration authorized by these results.

## Nine-player V3 recovery

Exact prior report and profile hashes are recorded per player in docs/evidence/cp-directional-recovery.json. Leko, Carlsen, Bronstein, Pillsbury, Mequinho, Kramnik, Gelfand, Shirov and Chigorin only. Static individual evaluation perturbations of 15% complement smaller previous probes; no adaptive runtime strength. Prioritize paired signs in each phase, direction from FIT/TUNE only, and meaningful search-cap changes informed by measured visited nodes. Prefer phase headroom among eligible development candidates. If a reserved panel has been inspected, allow the bounded second development pass even when the first reaches the nominal target; numerical TEST feedback never ranks recipes. Reused TEST remains diagnostic. Reuse verified moves at identical profile bytes, position, depth and cap; recompute reference scores. Two passes, at most twelve new fine probes, 24-hour sliced budget, four parallel players. Frozen inventory remains unchanged.

## Kramnik product release — 2026-12-09

Run 48103699859 artifact 16251359602, exact retry-open-v3-mobility-down, depth 19 and 3,500,000 nodes, period 2000–2007. FIT -2.2263942, TUNE +2.4879630, TEST +2.5066667, global +1.4547056, max phase 6.925 cp. TEST 187 numeric positions in 86 games, coverage 96.89%. UNCERTAIN_EQUIVALENCE, product approved, independent confirmation deferred. All previously frozen profiles remain unchanged.

## V4 behavioral sensitivity recovery

Eight players only; Kramnik frozen. SHA-bound original V3 reports and nested previous reports are retained. Mequinho uses the verified first-pass retry-anchor depth 15 / 3.5M recipe, with profile bytes from its original prior report; both originals retained and derived anchor identified. Gelfand and Chigorin use prior anchors. Deterministically sample 10 FIT positions per phase (30 total) before expensive full FIT, keep control and distinct move fingerprints, retain a challenger even when fingerprints match. Do not infer full equivalence from screening. Reuse moves only for verified profile hashes, exact positions/depth/nodes and matching engine/corpus; recompute reference scores. New combined static perturbations and meaningful cap changes based on observed nodes. Selection jointly penalizes panel and phase excess; supplementary 30 development positions drawn exclusively from unused FIT/TUNE games for Shirov/Gelfand/Chigorin when support permits. No TEST feedback for ranking. Previously inspected TEST is diagnostic. Keep original gates, two passes, twelve new probes per refinement, four parallel players, 24-hour sliced budget. No auto-promotion.

## Carlsen product release — 2026-12-11

V4 run 48322995182, artifact 16354172942; exact v4a-open-mobility-up depth 17 / 1,870,000 nodes. FIT -2.9658730, TUNE +1.9903153, reserved TEST -0.0862504, global -0.1091896, max phase 8.025 cp. TEST 276 numeric positions, 170 distinct games, 92% coverage, CI95 [-4.3630054, 4.1826450], EXCELLENT. Category A, numeric product approved. Independent historical/style confirmation remains separate. Freeze exact profile, book and report SHA; all earlier frozen assets unchanged. No new calibrations triggered by this release.

## V5 four-player fine recovery

Only Mequinho, Leko, Bronstein, Pillsbury. V4 final report, parent, V3 and older hashes bound by manifest. Mequinho combined static mid-down/end-up 4/7/10% then 2.5/5.5/8.5/12.5%; Leko mid-down 3/6/9% then 2/4.5/7.5/12% with endgame-preserving alternatives. Bronstein/Pillsbury effective cap scaled to measured visited nodes (55/72/88% then 43/63/80/95%, with combined mid changes and directional alternatives). These are hypotheses, not monotonic promises. Pure planner never mutates measured set; separate screened identity ledger and full FIT/TUNE ledger; only emitted candidates consume the screening budget. At least two fresh candidates retained where available in sensitivity and full development shortlist, selected anchor retained; if exhausted report explicitly, do not run identical pass. Persist per-stage probe profile hashes and measurement status; reuse verified final V4 profile inventories for exact position moves, recompute reference scores. Preflight tests all four original anchors and distinct hypothetical second-pass plans before launching jobs. 24h, two passes, twelve new recipes per pass, four parallel; unchanged product criteria and frozen 32. No automatic promotion.


## Korchnoi product release — 2026-12-13

The maintainer authorized Korchnoi product homologation from roster run 48904429562, artifact 16616311046, report `korchnoi/report.json`. Exact selected recipe `v5p2-10`, personality `v5-profile-17f36c89aa7752128723`, depth 24 and 5,000,000 nodes, period 1974–1981. Profile SHA-256 `17f36c89aa7752128723ab61081be2c467f9726e9666cb73d360107e15e3463a` and report SHA-256 `f5b7f988c7be14a07ed89dbc0c756f09b77eaa3fccaf46e6ffdc50c2f3a4601f` bind the release.

FIT −2.2111111, TUNE +4.8549550, reserved diagnostic TEST −0.2561418, global +0.9733268 cp and weighted absolute panel gap 2.2178514 cp. The largest absolute phase gap is 7.05 cp. TEST has 157 numeric positions across 69 games, 98.125% coverage, and CI95 [−3.1078466, +2.5597430]. The diagnostic gate is EXCELLENT, numeric category A. Four completed 10+2 games against Simple at depths 10 and 16 produced four wins with reversed colors and no time forfeits.

Freeze the exact profile bytes, corpus and repertoire. Independent historical and style confirmation remains pending. The qualified registry now contains 33 motors. The active roster manifest excludes Korchnoi and retains Caruana as a one-player runner group. Original reports and checkpoints remain unchanged. The [individual eligibility audit](ELIGIBILITY_AUDIT_2026-12-13.md) explains the remaining failures and recovery strategy.
