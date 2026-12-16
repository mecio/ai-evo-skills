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
