# Generic outcome codes do not identify a cause

The first typed outcome inventory assigned codes such as `cmd_*_blocked` to a
whole stop status. Treating those as fully mapped would reject a later proposal
for a specific cause and make the resolution cache unusable. A generic rule now
sets `fallback: true`; the resolver returns `mapping: fallback`. A reviewed
specific rule placed before it returns `mapping: mapped` for its exact typed
conditions. Neither state gives a candidate authority to execute an action.

Focused regression: `tests/test_outcome_resolution_cache.py` verifies that a
fallback result accepts a proposal, a specific mapped result rejects one, and
the candidate remains inactive until a copied policy receives the reviewed rule.
The catalog's `tests/test_outcome_resolution_contracts.py` verifies fallback
labels and precedence on recovery 04.

An ordinary successful command can also be `unmapped` because no stop rule
matches it. The Discord investigation source selector must require a `fallback`
or an explicitly declared stop status/paused diagnostic before asking AI for a
resolution. `test_latest_source_requires_replayable_artifact` covers a newer
successful result that must be ignored.
