"""Shared event type constants for Palimpsest."""

GENESIS = "genesis"
JOB_FAILURE = "job_failure"

SUPERVISOR_STARTED = "supervisor_started"
SUPERVISOR_STATE_REBUILT = "supervisor_state_rebuilt"
SUPERVISOR_RECOVERY_FAILED = "supervisor_recovery_failed"
SUPERVISOR_CHECKPOINT = "supervisor_checkpoint"
SUPERVISOR_PAUSED = "supervisor_paused"
TURN_DISPATCHED = "turn_dispatched"
JOB_STARTED = "job_started"
JOB_SUCCEEDED = "job_succeeded"
JOB_FAILED = "job_failed"
JOB_OBSERVED_SUCCEEDED = "job_observed_succeeded"
JOB_OBSERVED_FAILED = "job_observed_failed"
WORKDIR_INITIALIZED = "workdir_initialized"
WORKDIR_FINALIZED = "workdir_finalized"
GIT_WORKSPACE_READY = "git_workspace_ready"
GIT_CHECKPOINT = "git_checkpoint"
BRANCH_MERGED = "branch_merged"
BRANCH_ABANDONED = "branch_abandoned"

AGENT_START = "agent_start"
AGENT_END = "agent_end"
TURN_START = "turn_start"
TURN_END = "turn_end"
MAX_TURNS_REACHED = "max_turns_reached"

LLM_REQUEST = "llm_request"
LLM_RESPONSE = "llm_response"
TOOL_EXEC = "tool_exec"
TOOL_RESULT = "tool_result"
TOOL_EXEC_START = "tool_exec_start"
TOOL_EXEC_END = "tool_exec_end"
WORKSPACE_SNAPSHOT_SAVED = "workspace_snapshot_saved"

COMMIT_CI_RESULT = "commit_ci_result"
CI_RESULT = "ci_result"
TAG_CI_RESULT = "tag_ci_result"
EVALUATION_STARTED = "evaluation_started"
EVALUATION_END = "evaluation_end"
GENERATION_EVALUATION = "generation_evaluation"
GENERATION_HANDOFF = "generation_handoff"
GENERATION_HANDOFF_OBSERVED = "generation_handoff_observed"
GENERATION_REJECTED = "generation_rejected"

EXTERNAL_STIMULUS = "external_stimulus"
OPERATOR_INTERVENTION = "operator_intervention"
OPERATOR_INTERVENTION_STARTED = "operator_intervention_started"
OPERATOR_INTERVENTION_ENDED = "operator_intervention_ended"

PLAN_CREATED = "plan_created"
PLAN_COMPLETED = "plan_completed"
PLAN_FAILED = "plan_failed"
PLAN_ABANDONED = "plan_abandoned"
TASK_CREATED = "task_created"
TASK_COMPLETED = "task_completed"
TASK_FAILED = "task_failed"
TASK_ABANDONED = "task_abandoned"
TASK_PROPOSAL = "task_proposal"
PR_CREATED = "pr_created"
PR_MERGED = "pr_merged"
PR_CLOSED = "pr_closed"

AGENT_INTERNAL_EVENTS: frozenset[str] = frozenset({
    SUPERVISOR_STARTED,
    SUPERVISOR_STATE_REBUILT,
    SUPERVISOR_RECOVERY_FAILED,
    SUPERVISOR_CHECKPOINT,
    SUPERVISOR_PAUSED,
    TURN_DISPATCHED,
    JOB_STARTED,
    JOB_SUCCEEDED,
    JOB_FAILED,
    JOB_OBSERVED_SUCCEEDED,
    JOB_OBSERVED_FAILED,
    WORKDIR_INITIALIZED,
    WORKDIR_FINALIZED,
    GIT_WORKSPACE_READY,
    GIT_CHECKPOINT,
    BRANCH_MERGED,
    BRANCH_ABANDONED,
    TURN_START,
    TURN_END,
    MAX_TURNS_REACHED,
    LLM_REQUEST,
    LLM_RESPONSE,
    TOOL_EXEC,
    TOOL_RESULT,
    TOOL_EXEC_START,
    TOOL_EXEC_END,
    EVALUATION_END,
    EVALUATION_STARTED,
    GENERATION_EVALUATION,
    GENERATION_REJECTED,
    OPERATOR_INTERVENTION_STARTED,
    OPERATOR_INTERVENTION_ENDED,
})

JOB_TERMINAL_EVENTS: frozenset[str] = frozenset({
    JOB_SUCCEEDED,
    JOB_FAILED,
    JOB_OBSERVED_SUCCEEDED,
    JOB_OBSERVED_FAILED,
})
