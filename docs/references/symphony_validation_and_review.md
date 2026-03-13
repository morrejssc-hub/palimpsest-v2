# Symphony Validation and Review Reference

This file is a compact English reference for the validation and review ideas in OpenAI's Symphony.

It is intentionally not translated and intentionally not adapted into Palimpsest-specific design yet.

It is not a source-of-truth spec for this repository. It is a reference baseline for future embedding.

## Official Sources

- Repository: https://github.com/openai/symphony
- README: https://github.com/openai/symphony/blob/main/README.md
- Service spec: https://github.com/openai/symphony/blob/main/SPEC.md
- Elixir reference workflow: https://github.com/openai/symphony/blob/main/elixir/WORKFLOW.md

## Core Framing

Symphony is framed as a service that turns project work into isolated, autonomous implementation runs.

The service-level contract is split across:

- `SPEC.md`
  - scheduler/orchestrator behavior
  - workspace isolation
  - retries, reconciliation, and observability
  - workflow loading and typed config validation
- `WORKFLOW.md`
  - repo-owned execution policy
  - ticket handling rules
  - validation expectations
  - handoff and review gates

This split matters: validation and review are not only runtime checks. They are also workflow policy.

## Validation Layers

### 1. Orchestrator Preflight Validation

Before startup and before dispatch, the implementation validates whether the service is in a safe and runnable state.

Representative checks described by the spec:

- `WORKFLOW.md` can be loaded and parsed
- tracker config is valid
- required environment-backed secrets exist
- runtime command configuration is present
- typed config getters succeed

If startup preflight fails, the service should fail loudly.
If a later dispatch-time validation fails, the poll tick should skip dispatch and continue reconciliation.

## 2. Workflow / Template Validation

Symphony treats `WORKFLOW.md` as an executable contract.

Important consequences from the spec:

- front matter must parse correctly
- the prompt body is rendered through a strict template system
- unknown variables or unknown filters are errors
- configuration is typed, normalized, and validated before use

This makes workflow quality part of system correctness, not just prompt quality.

## 3. Runtime Eligibility and Reconciliation Validation

A run is continuously re-validated while the orchestrator is alive.

Representative ideas from the spec:

- only active-state issues remain eligible for execution
- terminal-state issues should stop workers and release or clean workspaces
- retries should be bounded and back off
- stalled sessions should be detected and terminated
- orchestrator state should be recoverable after restart without requiring a database

This is operational validation: the system keeps checking whether the run should still exist.

## 4. Task-Level Validation

The reference workflow raises the bar from "code was changed" to "evidence exists that the task is complete".

Recurring ideas in the workflow:

- reproduce first before changing code
- design validation before implementation
- record a concrete reproduction signal in the workpad
- run required validation before every push
- treat ticket-authored `Validation`, `Test Plan`, and `Testing` sections as mandatory acceptance input
- use targeted proof that directly demonstrates the changed behavior
- document temporary proof steps and revert temporary proof edits before commit/push

This is not a single test command. It is an evidence discipline.

## 5. Proof of Work

The README describes proof of work as the artifacts produced by an autonomous run.

Examples explicitly mentioned there:

- CI status
- PR review feedback
- complexity analysis
- walkthrough videos

The important idea is that the run should leave reviewer-facing proof, not only a final summary message.

## Review Model

## 1. Single Persistent Workpad

The reference workflow treats one persistent workpad comment as the source of truth for execution.

That workpad carries:

- hierarchical plan
- acceptance criteria
- validation checklist
- notes
- confusions

The workpad is expected to be updated in place throughout the run rather than replaced by many status comments.

## 2. Plan Review Before Implementation

The workflow explicitly requires a principal-style self-review of the plan before implementation.

The sequence is:

- reconcile the existing workpad
- expand or fix the plan
- ensure acceptance criteria and validation are current
- run a self-review on the plan
- capture reproduction evidence
- sync with latest mainline state
- only then proceed to implementation

The design implication is that review starts before code changes.

## 3. PR Feedback Sweep Protocol

Symphony's reference workflow treats review feedback as a required, repeatable protocol.

The protocol includes:

- gather top-level PR comments
- gather inline review comments
- gather review summaries and states
- treat every actionable comment as blocking until addressed or explicitly pushed back on
- reflect each item and its resolution in the workpad
- re-run validation after feedback-driven changes
- repeat until no actionable comments remain

This is stronger than "respond to review eventually".

## 4. Human Review as a Gate, Not a Default End State

`Human Review` is a workflow-defined state with an explicit quality bar.

The reference workflow requires the following before entering it:

- plan and checklist accurately reflect completed work
- acceptance criteria are complete
- required validation items are complete
- tests/checks are green
- PR feedback sweep is complete
- branch is pushed and PR is linked
- required metadata is present

The run is not complete simply because code exists or a PR exists.

## 5. Rework as a Full Reset

One of the most distinctive review ideas in the reference workflow is the handling of `Rework`.

`Rework` is not described as a small patch loop.
It is treated as a full approach reset:

- re-read the issue and comments
- identify what will be done differently
- close the existing PR
- remove the old workpad
- create a fresh branch from main
- restart the execution flow

This makes review failure a first-class workflow outcome.

## Embedded Quality Bar

The reference workflow effectively embeds review into every stage:

- before implementation: plan review, reproduction signal, validation design
- during implementation: keep the workpad synchronized with reality
- before push: run scope-appropriate validation
- before handoff: sweep PR feedback and green checks
- after review feedback: revalidate and iterate until clear

Review is therefore not a terminal ceremony. It is a staged gate system.

## Why This Matters

The most transferable Symphony idea is not "multi-agent orchestration".

It is the combination of:

- strict runnable workflow contracts
- evidence-oriented validation
- a persistent workpad as execution memory
- explicit feedback sweeps
- hard gates before human handoff

That combination turns autonomous coding from "generate and hope" into "execute, verify, surface proof, and only then advance workflow state".
