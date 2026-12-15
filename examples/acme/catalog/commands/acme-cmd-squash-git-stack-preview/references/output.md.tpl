# acme-cmd-squash-git-stack-preview

{{#has /status}}
## Status

{{ /status }}
{{/has}}

{{#has /preview_branch}}
## Preview branch

{{ /preview_branch }}
{{/has}}

{{#has /commit}}
## Commit

{{ /commit }}
{{/has}}

{{#has /base_branch}}
## Base branch

{{ /base_branch }}
{{/has}}

{{#has /base_oid}}
## Base oid

{{ /base_oid }}
{{/has}}

{{#has /source_branch}}
## Source branch

{{ /source_branch }}
{{/has}}

{{#has /source_oid}}
## Source oid

{{ /source_oid }}
{{/has}}

{{#has /tree_identical}}
## Tree identical

{{ /tree_identical }}
{{/has}}

{{#has /files_changed}}
## Files changed

{{ /files_changed }}
{{/has}}

{{#has /insertions}}
## Insertions

{{ /insertions }}
{{/has}}

{{#has /deletions}}
## Deletions

{{ /deletions }}
{{/has}}

{{#has /review_commands}}
## Review commands

{{ /review_commands }}
{{/has}}

{{#has /cleanup_command}}
## Cleanup command

{{ /cleanup_command }}
{{/has}}
