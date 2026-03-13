import os
import sys
import time
from supervisor.executor import SubprocessExecutor, JobStatus

def test_subprocess_executor_lifecycle():
    # Use standard python as the generic "agent command" to run a simple script
    python_cmd = sys.executable
    cmd = f"{python_cmd} -c 'import sys; sys.exit(0)'"
    
    executor = SubprocessExecutor(agent_command=cmd)
    
    job_id = executor.launch(
        agent_id="test-agent",
        generation=0,
        trigger_event_id="test-trigger",
        env={"TEST_ENV": "1"}
    )
    
    assert job_id.startswith("job-test-agent-")
    assert job_id in executor._jobs
    
    # Wait for the short python script to exit
    time.sleep(0.5)
    
    status = executor.status(job_id)
    assert status == JobStatus.SUCCEEDED
    
    # Cleanup
    executor.cleanup(job_id)
    assert job_id not in executor._jobs

def test_subprocess_executor_failure():
    python_cmd = sys.executable
    cmd = f"{python_cmd} -c 'import sys; sys.exit(1)'"
    executor = SubprocessExecutor(agent_command=cmd)
    
    job_id = executor.launch(
        agent_id="test-agent",
        generation=0,
        trigger_event_id="test-trigger",
        env={}
    )
    
    time.sleep(0.5)
    
    status = executor.status(job_id)
    assert status == JobStatus.FAILED
