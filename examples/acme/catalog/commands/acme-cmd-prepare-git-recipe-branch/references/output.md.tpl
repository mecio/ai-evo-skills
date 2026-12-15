# acme-cmd-prepare-git-recipe-branch

{{#has /status}}
## Status

{{ /status }}
{{/has}}

{{#has /branch}}
## Branch

{{ /branch }}
{{/has}}

{{#has /remote}}
## Remote

{{ /remote }}
{{/has}}

{{#has /upstream}}
## Upstream

{{ /upstream }}
{{/has}}

{{#has /action}}
## Action

{{ /action }}
{{/has}}

{{#has /oid}}
## Oid

{{ /oid }}
{{/has}}

{{#has /rebase_required}}
## Rebase required

{{ /rebase_required }}
{{/has}}

{{#has /trunk}}
## Trunk

{{ /trunk }}
{{/has}}

{{#has /trunk_oid}}
## Trunk oid

{{ /trunk_oid }}
{{/has}}

{{#has /layer_base_oid}}
## Layer base oid

{{ /layer_base_oid }}
{{/has}}
