#!/usr/bin/env python3
"""
Orchestrator for deep research multi-agent pipeline.
Spawns specialized agents via OpenClaw sessions_spawn (through /tools/invoke) and coordinates via shared state.
"""

import os
import sys
import json
import yaml
import time
import logging
import argparse
import requests
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Any

# Add skill root to path for local imports
SKILL_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(SKILL_ROOT))

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s: %(message)s')
logger = logging.getLogger(__name__)

def load_config():
    config_path = SKILL_ROOT / 'config' / 'default.yaml'
    with open(config_path) as f:
        cfg = yaml.safe_load(f) or {}

    # Ensure required sections with defaults
    cfg.setdefault('models', {})
    cfg.setdefault('gateway', {'url': 'http://127.0.0.1:18789'})
    cfg.setdefault('concurrency', 3)
    cfg.setdefault('max_sources_per_workstream', 15)
    cfg.setdefault('max_retries', 3)
    cfg.setdefault('timeout', 300)  # seconds per agent
    cfg.setdefault('workspace', './workspace')

    # Set default models if not specified
    for role in ['planner', 'researcher', 'analyst', 'writer', 'editor']:
        cfg['models'].setdefault(role, 'openrouter/auto')

    return cfg

def _get_headers():
    token = os.environ.get('OPENCLAW_GATEWAY_TOKEN', '')
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"} if token else {}

def check_gateway():
    """Verify gateway is reachable before proceeding."""
    cfg = load_config()
    gateway_url = cfg['gateway']['url']
    headers = _get_headers()
    try:
        # Try sessions endpoint as a probe
        resp = requests.get(f"{gateway_url}/v1/sessions", headers=headers, timeout=5)
        if resp.status_code in (200, 401, 403):
            logger.info("Gateway reachable")
            return True
    except Exception as e:
        logger.warning(f"Gateway connectivity check failed: {e}")
    logger.warning("Gateway may be unreachable or token invalid. Proceeding anyway; spawn will retry.")
    return True

def ensure_workspace(workspace_path: str) -> Path:
    p = Path(workspace_path)
    p.mkdir(parents=True, exist_ok=True)
    return p

def create_project_state(workspace: Path, topic: str) -> tuple:
    project_id = f"project_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}"
    project_dir = workspace / project_id
    project_dir.mkdir(parents=True, exist_ok=True)
    state = {
        "project_id": project_id,
        "topic": topic,
        "status": "planning",
        "created": datetime.utcnow().isoformat(),
        "outline": None,
        "sources": [],
        "analyst_notes": None,
        "draft": None,
        "final_report": None,
        "logs": [],
        "errors": []
    }
    state_file = project_dir / "state.json"
    with open(state_file, 'w') as f:
        json.dump(state, f, indent=2)
    return project_id, project_dir

def log(project_dir: Path, message: str, level: str = "info"):
    log_file = project_dir / "state.json"
    with open(log_file, 'r') as f:
        state = json.load(f)
    state['logs'].append({
        'timestamp': datetime.utcnow().isoformat(),
        'level': level,
        'message': message
    })
    if level == 'error':
        state['errors'].append(message)
    with open(log_file, 'w') as f:
        json.dump(state, f, indent=2)
    if level == 'error':
        logger.error(message)
    else:
        logger.info(message)

def update_state(project_dir: Path, **updates):
    log_file = project_dir / "state.json"
    with open(log_file, 'r') as f:
        state = json.load(f)
    state.update(updates)
    with open(log_file, 'w') as f:
        json.dump(state, f, indent=2)

def spawn_agent(role: str, instructions: str, model: str = None) -> str:
    """Spawn a sub-agent via /tools/invoke (sessions_spawn). Returns childSessionKey."""
    cfg = load_config()
    gateway_url = cfg['gateway']['url']
    token = os.environ.get('OPENCLAW_GATEWAY_TOKEN', '')
    headers = _get_headers()

    payload = {
        "tool": "sessions_spawn",
        "action": "json",
        "args": {
            "task": instructions,
            "label": f"deep-research-{role}",
            "model": model or cfg['models'].get(role, "openrouter/auto"),
            "runTimeoutSeconds": cfg['timeout']
        }
    }
    for attempt in range(cfg['max_retries']):
        try:
            resp = requests.post(f"{gateway_url}/tools/invoke", json=payload, headers=headers, timeout=30)
            resp.raise_for_status()
            data = resp.json()
            if not data.get('ok'):
                raise Exception(f"Tool invoke failed: {data}")
            result = data.get('result', {})
            child_key = result.get('childSessionKey') or result.get('sessionKey') or result.get('runId')
            if not child_key:
                raise Exception(f"No session key in result: {result}")
            return child_key
        except Exception as e:
            if attempt < cfg['max_retries'] - 1:
                time.sleep(2 ** attempt)
                continue
            raise

def get_session_history(session_key: str, limit: int = 100) -> dict:
    """Fetch session history via /tools/invoke (sessions_history)."""
    cfg = load_config()
    gateway_url = cfg['gateway']['url']
    token = os.environ.get('OPENCLAW_GATEWAY_TOKEN', '')
    headers = _get_headers()
    payload = {
        "tool": "sessions_history",
        "action": "json",
        "args": {"sessionKey": session_key, "limit": limit}
    }
    resp = requests.post(f"{gateway_url}/tools/invoke", json=payload, headers=headers, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    if not data.get('ok'):
        raise Exception(f"sessions_history failed: {data}")
    return data.get('result', {})

def wait_for_agent(session_key: str, poll_interval: int = 5) -> str:
    """Poll history until a final assistant message appears, then return its content."""
    cfg = load_config()
    start = time.time()
    last_msg_count = 0
    quiet_seconds = 5
    last_msg_time = time.time()
    while time.time() - start < cfg['timeout']:
        try:
            history = get_session_history(session_key)
            messages = history.get('messages', [])
            if len(messages) == last_msg_count:
                if time.time() - last_msg_time > quiet_seconds and last_msg_count > 0:
                    # No change for a while; assume done
                    for msg in reversed(messages):
                        if msg.get('role') == 'assistant' and msg.get('content'):
                            content = msg['content']
                            if isinstance(content, list):
                                content = ' '.join(c.get('text', '') for c in content if c.get('type') == 'text')
                            return content.strip()
                    return ""
            else:
                last_msg_count = len(messages)
                last_msg_time = time.time()
        except Exception as e:
            logger.warning(f"Error fetching history: {e}")
        time.sleep(poll_interval)
    raise TimeoutError(f"Agent {session_key} did not finish within {cfg['timeout']}s")

def run_planner(project_dir: Path, topic: str) -> Dict[str, Any]:
    log(project_dir, "Starting Planner phase")
    prompt = (SKILL_ROOT / 'references' / 'prompt_library' / 'planner.txt').read_text()
    instructions = prompt.replace("{{ topic }}", topic)
    session_key = spawn_agent("planner", instructions, model=load_config()['models']['planner'])
    log(project_dir, f"Planner spawned: {session_key}")
    output = wait_for_agent(session_key)
    try:
        outline = json.loads(output)
        update_state(project_dir, outline=outline, status="planning_done")
        log(project_dir, "Planner produced outline")
        return outline
    except json.JSONDecodeError as e:
        log(project_dir, f"Planner output invalid JSON: {e}\nOutput: {output[:500]}", level="error")
        raise

def run_researchers(project_dir: Path, outline: Dict[str, Any]) -> List[Dict[str, Any]]:
    log(project_dir, "Starting Researchers phase")
    prompt_template = (SKILL_ROOT / 'references' / 'prompt_library' / 'researcher.txt').read_text()
    workstreams = outline.get('workstreams', [])
    max_sources = load_config()['max_sources_per_workstream']
    tasks = []
    for ws in workstreams:
        instructions = (
            f"Workstream: {ws['name']}\nDescription: {ws['description']}\n"
            f"Queries: {', '.join(ws['queries'])}\n\n"
            f"{prompt_template.replace('{{ max_sources }}', str(max_sources))}"
        )
        tasks.append((ws['name'], instructions))

    concurrency = load_config()['concurrency']
    results = []
    for i in range(0, len(tasks), concurrency):
        batch = tasks[i:i+concurrency]
        session_keys = []
        for name, instructions in batch:
            sk = spawn_agent("researcher", instructions, model=load_config()['models']['researcher'])
            session_keys.append((name, sk))
            log(project_dir, f"Researcher for '{name}' spawned: {sk}")
        # Wait for batch
        for name, sk in session_keys:
            try:
                output = wait_for_agent(sk)
                result = json.loads(output) if output.strip().startswith('{') else {"raw": output}
                results.append({"workstream": name, "data": result})
                log(project_dir, f"Researcher '{name}' completed")
            except Exception as e:
                log(project_dir, f"Researcher '{name}' failed: {e}", level="error")
                results.append({"workstream": name, "data": None, "error": str(e)})

    update_state(project_dir, sources=results, status="research_done")
    log(project_dir, f"All researchers finished; collected {len(results)} results")
    return results

def run_analyst(project_dir: Path, researcher_results: List[Dict[str, Any]]) -> Dict[str, Any]:
    log(project_dir, "Starting Analyst phase")
    prompt_template = (SKILL_ROOT / 'references' / 'prompt_library' / 'analyst.txt').read_text()
    context = json.dumps(researcher_results, indent=2)
    instructions = f"Researcher results:\n{context}\n\n{prompt_template}"
    session_key = spawn_agent("analyst", instructions, model=load_config()['models']['analyst'])
    log(project_dir, f"Analyst spawned: {session_key}")
    output = wait_for_agent(session_key)
    try:
        analysis = json.loads(output)
        update_state(project_dir, analyst_notes=analysis, status="analysis_done")
        log(project_dir, "Analyst completed synthesis")
        return analysis
    except json.JSONDecodeError as e:
        log(project_dir, f"Analyst output invalid JSON: {e}\nOutput: {output[:500]}", level="error")
        raise

def run_writer(project_dir: Path, outline: Dict[str, Any], analysis: Dict[str, Any]) -> str:
    log(project_dir, "Starting Writer phase")
    prompt_template = (SKILL_ROOT / 'references' / 'prompt_library' / 'writer.txt').read_text()
    context = (
        f"Topic: {outline.get('topic', '')}\n"
        f"Outline: {json.dumps(outline, indent=2)}\n"
        f"Analysis: {json.dumps(analysis, indent=2)}\n\n"
        f"{prompt_template}"
    )
    session_key = spawn_agent("writer", context, model=load_config()['models']['writer'])
    log(project_dir, f"Writer spawned: {session_key}")
    output = wait_for_agent(session_key)
    try:
        draft = json.loads(output)
        update_state(project_dir, draft=draft, status="writing_done")
        log(project_dir, "Writer completed draft")
        return draft
    except json.JSONDecodeError as e:
        log(project_dir, f"Writer output invalid JSON: {e}\nOutput: {output[:500]}", level="error")
        raise

def run_editor(project_dir: Path, draft: Dict[str, Any]) -> str:
    log(project_dir, "Starting Editor phase")
    prompt_template = (SKILL_ROOT / 'references' / 'prompt_library' / 'editor.txt').read_text()
    context = f"Draft JSON:\n{json.dumps(draft, indent=2)}\n\n{prompt_template}"
    session_key = spawn_agent("editor", context, model=load_config()['models']['editor'])
    log(project_dir, f"Editor spawned: {session_key}")
    output = wait_for_agent(session_key)
    try:
        result = json.loads(output)
        final_md = result.get('final_report', '')
        update_state(project_dir, final_report=final_md, status="done")
        log(project_dir, "Editor completed final report")
        return final_md
    except json.JSONDecodeError as e:
        log(project_dir, f"Editor output invalid JSON: {e}\nOutput: {output[:500]}", level="error")
        raise

def main():
    parser = argparse.ArgumentParser(description="Deep research orchestrator")
    parser.add_argument('topic', nargs='+', help='Research topic')
    parser.add_argument('--dry-run', action='store_true', help='Simulate without spawning agents')
    parser.add_argument('--planner-only', action='store_true', help='Run only the planner phase')
    args = parser.parse_args()

    topic = " ".join(args.topic)
    cfg = load_config()
    workspace = ensure_workspace(cfg['workspace'])
    project_id, project_dir = create_project_state(workspace, topic)
    log(project_dir, f"Project created: {topic}")

    logger.info(f"[{project_id}] Starting deep research on: {topic}")

    if args.dry_run:
        logger.info("DRY RUN - would spawn agents and produce report")
        return

    if not check_gateway():
        logger.error("Cannot proceed without gateway")
        sys.exit(1)

    try:
        outline = run_planner(project_dir, topic)

        if args.planner_only:
            logger.info("Planner-only mode; stopping here")
            print(json.dumps(outline, indent=2))
            return

        researcher_results = run_researchers(project_dir, outline)

        successful = [r for r in researcher_results if r.get('data')]
        if not successful:
            raise RuntimeError("All researchers failed; aborting")
        analysis = run_analyst(project_dir, successful)

        draft = run_writer(project_dir, outline, analysis)

        final_report = run_editor(project_dir, draft)

        report_path = project_dir / f"report_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.md"
        report_path.write_text(final_report)
        update_state(project_dir, final_report_path=str(report_path))
        logger.info(f"Report saved to {report_path}")
        print(f"\n=== Research Complete ===\nProject: {project_id}\nReport: {report_path}")

    except Exception as e:
        log(project_dir, f"Fatal error: {e}", level="error")
        logger.exception("Orchestration failed")
        print(f"Research failed: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()
