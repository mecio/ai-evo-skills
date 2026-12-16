# Issue #13016: remote approval forced a different adapter

The publication helper correctly stopped before PATCH, but only conversation CLI
and Discord could approve the gate. Native WIP/catalog questions did not bridge
remote effects. Keep human consent inside the active adapter: the native tool
reads an existing request and accepts only a matching client elicitation answer.
No free-chat inference, model-supplied consent, direct publication or synthetic
successful checkpoint. Preserve catalog schemas and resume through recipe runtime.

Regressions: `tests/test_native_remote_confirmation.py`, existing native WIP tests,
and catalog `tests/test_native_remote_publication.py`. The catalog integration
uses the actual publisher and core CLI gate, mocking only GitHub and native UI.
It is not a full recipe 03/live-client UI test.

The first native form used an opaque effect identifier and a generic boolean.
Catalog-owned deterministic templates now explain the operation and its scope,
with explicit action/refusal labels. The core freezes wording with the request,
appends mandatory gate coordinates and renders it in the active adapter.
`CatalogRemotePresentationTest` covers refusal defaults, immutable wording,
malformed placeholders and changed request presentation while awaiting an answer.
Discord gateway tests cover scoped approve/revoke actions; the offline catalog
scenario asserts the actual plan-publication wording before the single PATCH.
