# acme-cmd-repair-github-issue-workspace

{{#has /schema_version}}
## Schema version

{{ /schema_version }}
{{/has}}

{{#has /status}}
## Status

{{ /status }}
{{/has}}

{{#has /workspace_mode}}
## Workspace mode

{{ /workspace_mode }}
{{/has}}

{{#has /coordinator_root}}
## Coordinator root

{{ /coordinator_root }}
{{/has}}

{{#has /working_directory}}
## Working directory

{{ /working_directory }}
{{/has}}

{{#has /issue}}
## Issue

{{ /issue }}
{{/has}}

{{#has /workflow_attempt}}
## Workflow attempt

{{ /workflow_attempt }}
{{/has}}

{{#has /base_branch}}
## Base branch

{{ /base_branch }}
{{/has}}

{{#has /base_oid}}
## Base oid

{{ /base_oid }}
{{/has}}

{{#has /provision}}
## Provision

{{ /provision }}
{{/has}}

{{#has /repaired_at}}
## Repaired at

{{ /repaired_at }}
{{/has}}

{{#has /repair}}
## Repair

{{ /repair }}
{{/has}}
