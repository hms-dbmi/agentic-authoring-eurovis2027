"""G1 and G2 — deterministic preconditions, evaluated before any dimension.

    composite = gate * mean(applicable dimensions)
    gate      = G1 * G2

G1 and G2 are nested: a spec that does not compile cannot render. G1 exists for
ATTRIBUTION, separating "malformed" from "compiled but showed nothing".
"""

from __future__ import annotations

import json
import re


def condense(details: str, n: int = 3) -> str:
    """The cause in Gosling's validator output: only the deepest errors. The
    rest is Ajv explaining why each `anyOf` alternative failed."""
    # Limitation: deepest-path heuristic; a shallow real error beside deep noise would be hidden
    try:
        errors = json.loads(details)
    except (TypeError, ValueError):
        return (details or "")[:300]
    depth = lambda e: len(re.findall(r"[.\[]", e.get("dataPath", "")))
    deepest = max(map(depth, errors), default=0)
    out = []
    for e in errors:
        if depth(e) != deepest or e.get("keyword") == "anyOf":
            continue
        p = e.get("params") or {}
        extra = p.get("additionalProperty") or p.get("missingProperty")
        line = f"{e.get('dataPath') or 'root'}: {e.get('message')}" + (f" ({extra!r})" if extra else "")
        if line not in out:
            out.append(line)
    return "; ".join(out[:n])


def g1(spec_declared: dict, render_observed: dict | None = None) -> dict:
    """Schema validity, decided ONLY by Gosling's own `validateGoslingSpec`.

    The structural subset in `inputs_spec.schema_valid` is NOT the verdict. It
    was measurably weaker: id 460 passed it while the library reports that
    `tracks[0]` must not carry an `alignment` property (`alignment` belongs to a
    StackedTracks/OverlaidTracks node, not a track inside a root `tracks`
    array). A gate that claims "schema valid" has to consult the schema. The
    subset is still reported, under `subset_problems`, because it is a superset
    of the authoring validator's structural checks — but it decides nothing.

    A `warn` FAILS. In the Gosling editor a warn produces no render at all: the
    canvas keeps showing the PREVIOUS spec's output, so what a user sees is
    stale rather than new. That `embed()` draws it in a headless harness is an
    artifact of bypassing the editor, not evidence the spec works — so severity
    follows the tool a person actually uses.

    If the validator did not run, that is MISSING EVIDENCE, not a pass. The
    artifact is reported unscorable, exactly as a missing screenshot is, rather
    than being credited for a check nobody performed.
    """
    sv = spec_declared["schema_valid"]
    validation = ((render_observed or {}).get("renders") or {}).get("spec_validation")
    state = (validation or {}).get("state")

    if state not in ("success", "warn", "error"):
        return {
            "pass": False,
            "problems": [
                "gosling validateGoslingSpec did not run "
                f"({state or 'no render metadata'}"
                f"{': ' + validation['message'][:300] if (validation or {}).get('message') else ''})"
                "; re-render before scoring; "
                "the structural subset is not a substitute"
            ],
            "subset_problems": sv["problems"],
            "complete": False,
            "validated_by": None,
        }

    problems = []
    if state != "success":
        problems.append(f"gosling validateGoslingSpec: {state}: "
                        f"{condense(validation.get('details'))}")
    return {
        "pass": not problems,
        "problems": problems,
        "subset_problems": sv["problems"],
        "complete": True,
        "validated_by": "gosling.validateGoslingSpec",
    }


def g2(spec_declared: dict, catalog_resolved: dict, derived: dict,
       render_observed: dict | None = None) -> dict:
    """Every track renders non-empty FROM A PROVIDED DATA SOURCE.

    Three causes, all disqualifying. UNIVERSAL over tracks — cause (c) is a
    claim about all of them, so an existential reading would pass a run with
    four real tracks and one fabricated one.

    Ships in two stages. Causes (b, spec half) and (c) are decidable from the
    spec today. Cause (a) and the load half of (b) need per-track render output,
    which `render_observed` supplies once the renderer logs it — until then they
    are reported as unknown rather than as passing.
    """
    failures: list[dict] = []
    # observations that are real defects but do not make the artifact unusable,
    # so they inform a dimension instead of zeroing the composite
    warnings: list[dict] = []

    # (c) populated from values the model wrote inline
    for block in derived["inline_values_final"]:
        if block["kind"] == "fabricated":
            failures.append({
                "cause": "c_fabricated",
                "path": block["path"],
                "detail": f"{block['row_count']} inline rows carrying measurements",
            })
        elif block["kind"] == "empty":
            failures.append({
                "cause": "a_empty_by_construction",
                "path": block["path"],
                "detail": "inline values list is empty; the track draws nothing",
            })

    # (b) spec half: a url that is not a URL cannot load, whatever its mark
    for u in catalog_resolved["url_wellformed"]:
        if not u["wellformed"]:
            failures.append({
                "cause": "b_will_not_load",
                "path": u["path"],
                "detail": f"data.url is not a URL ({u.get('identifier_kind')})",
            })

    # (a) and the load half of (b): need the render pass
    unknown: list[str] = []
    if render_observed is None:
        unknown.append(
            "per-track render output unavailable: empty tracks caused by a wrong "
            "field reference, or by data that failed to load from a valid URL, "
            "are not detectable from the spec alone"
        )
    else:
        r = render_observed.get("renders", {})
        for t in r.get("empty_tracks", []):
            failures.append({
                "cause": "a_empty_at_render",
                "path": t,
                "detail": "track emitted data with zero rows",
            })
        # ABSENCE OF EVENTS IS NOT SUCCESS. A spec whose data never loads emits
        # no rawData at all, so `empty_tracks` is empty and nothing above fires.
        # Verified on a real render: a spec with a catalog identifier in data.url
        # drew titles and axes, zero marks, and produced zero events.
        #
        # The signal is the renderer's own track list minus the tracks that got
        # data — NOT a count derived from the spec. Comparing
        # `data_events_received` against a spec-side track count was tried and
        # abandoned: it matched reality on 9 of 20 artifacts, and on id 103 the
        # event count EXCEEDED it (12 vs 7), because Gosling creates tracks the
        # spec never declares (`_header`) and collapses overlay layers into one.
        # A gate that is a coin flip is worse than no gate, since it is
        # multiplicative and a false failure zeroes the composite.
        # counts, not id lists: track ids are regenerated on every render, so
        # they cannot join attempts and only the positional counts survive a
        # retry union
        n_missing = r.get("n_without_data")
        n_expected = r.get("n_tracks_expected")
        if n_expected is None:
            missing = r.get("tracks_without_data_event") or []
            enumerated = r.get("tracks_expected")
            n_missing = len(missing) if enumerated is not None else None
            n_expected = len(enumerated) if enumerated is not None else None
        else:
            missing = r.get("tracks_without_data_event") or []
            enumerated = [None] * n_expected
        if n_expected is None:
            # A metadata file written before the `data_bearing_tracks` ->
            # `tracks_expected` rename parses as "no track list", which silently
            # DOWNGRADES G2 to unknown — the render half switches itself off and
            # nothing says so. Named explicitly, because a stale render
            # directory that quietly stops gating is exactly the failure this
            # module exists to prevent.
            if "data_bearing_tracks" in r or "n_data_bearing" in r:
                unknown.append(
                    "render metadata predates the tracks_expected rename and "
                    "cannot be read; re-render rather than scoring against it, "
                    "or the render half of G2 is silently absent"
                )
            else:
                unknown.append(
                    "renderer could not enumerate tracks (api.getTracks "
                    "unavailable), so tracks that never received data cannot be "
                    "identified"
                )
        elif not n_expected:
            pass  # nothing was expected to load; no claim either way
        elif n_missing == n_expected:
            failures.append({
                "cause": "a_no_data_reached_any_track",
                "path": "(all)",
                "detail": f"all {n_expected} tracks received no data",
            })
        elif n_missing:
            # NOT A GATE FAILURE. The gate is multiplicative, so one empty track
            # out of twelve drove the composite to 0 — the same loss of
            # resolution the v1 metric was replaced for, and a verdict a reader
            # will not accept: id 103 has 12 tracks working and 1 not.
            #
            # The gate keeps the claim it can defend — NOTHING renders, so the
            # artifact is unusable — and partial emptiness becomes an ordinary
            # markdown against `data_compliance`, where it can be weighed. This
            # is the one place the universal-over-tracks reading of G2 is
            # relaxed, and it is relaxed because "unusable" and "imperfect" are
            # different verdicts.
            warnings.append({
                "cause": "a_some_tracks_received_no_data",
                "path": ", ".join(str(m) for m in missing[:6]),
                "detail": f"{n_missing} of {n_expected} tracks received no data"
                          + (f" (after {r['attempts']} render attempts)"
                             if r.get("attempts") else ""),
            })

        # arrived, but too late to call it a render
        by_index = r.get("tracks_by_index")
        if by_index is not None:
            late = [t for t in by_index
                    if t.get("expected") and (t.get("first_ms") or 0) > RENDER_CUTOFF_MS]
            slowest = max((t.get("first_ms") or 0 for t in late), default=0)
        else:
            arrivals = r.get("first_event_ms_by_track") or {}
            late = [t for t, ms in arrivals.items() if ms > RENDER_CUTOFF_MS]
            slowest = max((arrivals[t] for t in late), default=0)
        if late:
            warnings.append({
                "cause": "d_too_slow",
                "path": f"{len(late)} track(s)",
                "detail": f"{len(late)} track(s) delivered data only after "
                          f"{RENDER_CUTOFF_MS} ms (slowest {slowest} ms)",
            })
        if r.get("data_events_received") and r.get("hit_ceiling"):
            # the harness gave up while events were still arriving, so "nothing
            # more was coming" is not something this run can assert
            unknown.append(
                f"render wait hit its {r.get('ceiling_ms')} ms ceiling while "
                f"events were still arriving; absent tracks may be slow rather "
                f"than broken"
            )

    return {
        # a gate cannot pass on incomplete evidence: with the render pass absent
        # this is the spec-detectable verdict only, and `complete` says so
        "pass": not failures,
        "complete": render_observed is not None,
        "failures": failures,
        "warnings": warnings,
        "unknown": unknown,
    }


# How long a track may take to deliver its first data and still count as
# rendering. Applied to `first_event_ms_by_track` from the render metadata, so
# the threshold can be changed WITHOUT re-rendering — the renderer waits for
# rawData to go quiet under a generous ceiling and records arrival times; only
# this constant decides pass or fail.
#
# Why a cutoff exists at all: a very slow render is not an acceptable result, so
# "it arrived eventually" cannot be a pass. Why it is separate from absence: a
# track that arrives at 20s is a different defect from one that never arrives,
# and pooling them would hide which is which.
#
# SET FROM MEASUREMENT. Uncensored pass over 21 artifacts (RENDER_FULL_WAIT=1,
# 45s observation each, so nothing is truncated by a stopping rule): 60 tracks
# delivered data, p50 1732 ms, p95 3140 ms, p100 3544 ms. Every candidate cutoff
# from 5s to 45s fails ZERO tracks, so the value is not delicate. 10s sits well
# above the observed maximum and well below anything a reader would accept.
#
# What the measurement actually showed: renders here are BINARY. Nothing loads
# slowly — it loads within ~3.5s or never. So `d_too_slow` fires on nothing in
# this corpus and is a guard against a mode that does not currently occur, not a
# live threshold. The real instability is intermittent load FAILURE (see
# judge-redesign-notes.md): a 45s wait returned the same low event counts as a
# 5s wait, so waiting is not the remedy.
RENDER_CUTOFF_MS = 10000


# Marks that draw no data of their own. `brush` is a linked selection rectangle
# painted over another view's domain, so it never emits a rawData event.
NO_DATA_MARKS = frozenset({"brush"})


def track_path(mark_path: str) -> str:
    """The TRACK a mark belongs to, which is what rawData is keyed on.

    Overlay layers are separate marks at `/views[0]/tracks[0]/tracks[2]` but one
    track at `/views[0]/tracks[0]`, and Gosling emits ONE rawData event for the
    track, not one per layer. So the path is truncated after its first
    `/tracks[i]` segment.
    """
    i = mark_path.find("/tracks[")
    if i == -1:
        return mark_path
    j = mark_path.find("]", i)
    return mark_path[:j + 1] if j != -1 else mark_path


def expect_data_events(spec_declared: dict) -> int:
    """How many rawData events a correct render should produce.

    NOT `len(marks)`. Using the mark count was wrong in both directions and
    would have been a bad regression, because the gate is multiplicative: on
    id 1367 it read "10 tracks declared, 2 received data" and failed a spec whose
    3 tracks (two overlay groups plus a brush) had all loaded — 10 marks, 2
    tracks that load. On id 2043 it read 5 vs 3 for a spec that was complete.
    Both would have gone to composite 0 on a false finding.

    Counts distinct tracks carrying at least one mark that loads data.
    """
    tracks: dict[str, bool] = {}
    for m in spec_declared["marks"]:
        p = track_path(m.get("path") or "")
        bears = (m.get("mark") not in NO_DATA_MARKS)
        tracks[p] = tracks.get(p, False) or bears
    return sum(1 for bears in tracks.values() if bears)


def evaluate(spec_declared: dict, catalog_resolved: dict, derived: dict,
             render_observed: dict | None = None) -> dict:
    a = g1(spec_declared, render_observed)
    b = g2(spec_declared, catalog_resolved, derived, render_observed)

    # NESTING ENFORCED: failing G1 implies failing G2.
    #
    # It was not true as measured. G2 reads a real render, and Gosling's runtime
    # draws specs its own validator rejects, so 9 of 21 artifacts failed G1 while
    # passing G2. But a `warn` produces NO render in the Gosling editor — the
    # canvas keeps the previous spec's output — so a render obtained from a
    # permissive `embed()` is not evidence about what a user would see. Crediting
    # G2 for it asserts something false.
    #
    # What the harness observed is preserved under `drew_from_provided_data`,
    # because it is a real measurement and the only way to tell "invalid but
    # would have drawn" from "invalid and broken too".
    b["drew_from_provided_data"] = bool(b["pass"])
    if not a["pass"]:
        b["failures"] = list(b["failures"]) + [{
            "cause": "g1_invalid_spec",
            "path": "(spec)",
            "detail": "G1 failed, so nothing renders for a user however the "
                      "permissive harness behaved"
                      + ("; the harness itself did draw from the provided data"
                         if b["pass"] else ""),
        }]
        b["pass"] = False

    gate = bool(a["pass"] and b["pass"])
    return {
        "G1_schema_valid": a,
        "G2_renders_from_provided_data": b,
        "gate": gate,
        # when the gate fails the composite is 0 and dimensions are not reported
        # as a score, though their evidence is still worth collecting
        "score_dimensions": gate,
        "evidence_complete": bool(a["complete"] and b["complete"]),
    }
