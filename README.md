# Deep Research Skill

Multi‑agent research system that produces high‑quality, sourced reports.

## How to Use

Simply say something like:
- "Research the impact of remote work on productivity"
- "Conduct deep research on quantum computing in cryptography"
- "Generate a report on AI ethics frameworks"

The agent will automatically follow the pipeline described in SKILL.md.

## Architecture (Optimized)

The main agent orchestrates the workflow:

1. **Planner** – creates a structured outline with 3–5 workstreams and specific search queries.
2. **Researchers** (parallel) – each workstream gets a sub‑agent that uses `web_search`, `web_fetch`, and `browser` to collect up to 15 sources. Returns JSON arrays only.
3. **Main Agent Synthesis & Writing** – instead of spawning separate Analyst/Writer sub‑agents (prone to timeouts), the main agent consolidates all researcher outputs, cross‑validates facts, and drafts the full report.
4. **Optional Editor** – a short‑timeout sub‑agent may polish the draft; if it fails, the main agent's draft is delivered.

All intermediate prompts are in `references/prompt_library/`.

## Configuration

`config/default.yaml` sets:
- Models for planner and researchers
- `concurrency` (default 3)
- `max_sources_per_workstream` (default 15)
- `workspace` path for any local state (optional)

## Design Rationale

- **Reliability**: By keeping synthesis/writing in the main agent, we avoid cascading sub‑agent failures.
- **Speed**: Fewer sub‑agent spawns reduces latency.
- **Quality**: The main agent has full context and can handle missing workstreams gracefully.

## Development

- **SKILL.md** – core instructions for the agent (triggers, workflow).
- `reference_orchestrator.py` – reference implementation (for learning only; not used at runtime).
- `templates/report.md.jinja` – future enhancement for templating.

## Testing

To test manually, you can still invoke sub‑agents via:
```
/sessions_spawn runtime=subagent mode=run task="<prompt>" label="test" model="openrouter/auto"
```

But the skill itself manages the pipeline automatically when triggered by natural language.

## Notes

- Uses free models by default (`openrouter/auto`). You can override in config.
- If a sub‑agent times out or returns invalid JSON, the pipeline continues with available data and notes the gap.
- Final report includes Executive Summary, Introduction, Section(s), Conclusion, Bibliography.
