# acme-cmd-prepare-github-issue-stack

{{#has /schema_version}}
## Schema version

{{ /schema_version }}
{{/has}}

{{#has /status}}
## Status

{{ /status }}
{{/has}}

{{#has /issue_number}}
## Issue number

{{ /issue_number }}
{{/has}}

{{#has /base_branch}}
## Base branch

{{ /base_branch }}
{{/has}}

{{#has /work_items}}
## Work items

{{ /work_items }}
{{/has}}
