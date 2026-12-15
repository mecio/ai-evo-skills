# acme-cmd-report-github-issue-workflow

{{#has /schema_version}}
## Schema version

{{ /schema_version }}
{{/has}}

{{#has /status}}
## Status

{{ /status }}
{{/has}}

{{#has /issue}}
## Issue

{{ /issue }}
{{/has}}

{{#has /current_session}}
## Current session

{{ /current_session }}
{{/has}}

{{#has /recommended_recipe}}
## Recommended recipe

{{ /recommended_recipe }}
{{/has}}

{{#has /worklog_session_name}}
## Worklog session name

{{ /worklog_session_name }}
{{/has}}

{{#has /resolved_inputs}}
## Resolved inputs

{{ /resolved_inputs }}
{{/has}}

{{#has /missing_inputs}}
## Missing inputs

{{ /missing_inputs }}
{{/has}}

{{#has /suggested_invocation}}
## Suggested invocation

{{ /suggested_invocation }}
{{/has}}

{{#has /reason}}
## Reason

{{ /reason }}
{{/has}}

{{#has /warnings}}
## Warnings

{{ /warnings }}
{{/has}}
