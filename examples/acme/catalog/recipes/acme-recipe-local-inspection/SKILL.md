---
name: acme-recipe-local-inspection
description: Demonstrate direct script execution, a host checkpoint and readable output with no AI or network.
metadata:
  ai-evo-kind: recipe
  ai-evo-version: "1.0"
---

# Local inspection workflow

## Purpose

Exercise deterministic local inspection and byte-preserving recording.

## Interface

See `recipe.yaml` and its external input schema.

## Procedure

Plan with `runtime recipe plan acme-recipe-local-inspection --adapter <current-adapter>`.
Advance and execute the resolved steps, preserving the original output and digest.
A completed result includes validated JSON and Markdown/Discord presentations.

## Expected output

Compiled local Git report and readable Markdown/Discord presentations.

## Constraints

No network, models or Git mutation.

## Success criteria

The checkpoint preserves the inspected output and digest.

## Examples

`$acme-recipe-local-inspection`
