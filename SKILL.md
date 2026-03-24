---
name: deep-research
description: Conduct deep, multi-agent research on a topic and produce a high-quality, sourced report.
triggers:
  - "research"
  - "deep research"
  - "conduct research on"
  - "generate a report on"
requires:
  tools: ["sessions_spawn", "sessions_history"]
---

# Deep Research Skill

## Purpose
This skill orchestrates multiple specialized sub‑agents to perform comprehensive research on a given topic and produce a structured, well‑sourced report with citations.

## Execution Procedure (Agent Instructions)
When you receive a research request, follow these steps in order:

1. **Planner**
   - Read the prompt from `references/prompt_library/planner.txt`.
   - Replace `{{ topic }}` with the user's topic.
   - Spawn a planner sub‑agent with `sessions_spawn` using:
     ```json
     {
       "runtime": "subagent",
       "mode": "run",
       "task": "<your prompt>",
       "label": "deep-research-planner",
       "model": "<from config.models.planner>",
       "runTimeoutSeconds": 60
     }
     ```
   - The planner **must not use any tools**; it should output JSON only.
   - Capture its output. If it fails or times out, retry once with `openrouter/auto`.
   - Store the outline (with `workstreams` array) in your context.

2. **Researchers (parallel)**
   - For each workstream in the outline, build a researcher prompt from `references/prompt_library/researcher.txt`, inserting workstream details and `max_sources_per_workstream`.
   - Spawn researcher sub‑agents (label: `deep-research-researcher-<workstream>`). Limit concurrency to `config.concurrency` (default 3).
   - Each researcher must return a JSON array of source objects. If a researcher times out or returns invalid JSON, treat it as a failed workstream and note the gap.
   - Collect all successful researcher outputs (store as arrays per workstream).

3. **Synthesizer (sub‑agent)**
   - Combine the topic and all successful workstream data into a single JSON payload:
     ```json
     {
       "topic": "<topic>",
       "workstreams": [
         {
           "name": "...",
           "description": "...",
           "sources": [ {title, url, published_date, relevance_score, key_findings, confidence}, ... ]
         },
         ...
       ]
     }
     ```
   - Spawn a synthesizer sub‑agent with:
     - label: `deep-research-synthesizer`
     - model: `config.models.synthesizer` (default: `openrouter/anthropic/claude-3.5-sonnet` or free equivalent)
     - runTimeoutSeconds: 300
     - task: Read the prompt from `references/prompt_library/synthesizer.txt`, then embed this JSON payload in the task (as specified in that prompt).
   - While the synthesizer runs, **you remain responsive**. If the user asks for status, report:
     - "Synthesizer is processing X workstreams with Y total sources."
     - If you can check the sub‑agent's status via `sessions_history`, report approximate completion (e.g., "Synthesizer is still working" or "Synthesizer has completed").
   - Wait for the synthesizer to finish. It will return the full Markdown report. Capture it.

4. **Optional Editor (sub‑agent)**
   - If the user explicitly requests polishing or if the synthesizer output is rough, spawn an editor with:
     - label: `deep-research-editor`
     - model: `config.models.editor`
     - runTimeoutSeconds: 60
     - task: Provide the synthesizer's Markdown and ask to polish prose, ensure formatting, verify citations.
   - If the editor times out or fails, deliver the synthesizer's draft without waiting.

5. **Deliver**
   - Present the final Markdown report to the user.
   - Include: Title, Date, Executive Summary, Introduction, one section per successful workstream, Conclusion, Bibliography (numbered list of all source URLs).

### Fallback Behavior
- If any sub‑agent fails (timeout, error), log it and continue with available data.
- If fewer than 2 workstreams succeeded after researcher phase, inform the user that the research was incomplete and offer to retry.
- If synthesizer fails, you (main agent) may attempt a basic synthesis as last resort, using the collected source arrays.
- Always prefer producing a partial report over failing completely.

## Quick Mode
If the user includes "quick" or "brief" in the request:
- Reduce `max_sources_per_workstream` to 5
- Limit researchers to 2 workstreams (highest priority first)
- Skip the optional Editor phase
- Synthesizer timeout remains 300s but with less data; aim for completion within 5 minutes total.

## Progress Tracking
While the synthesizer is running, you should remain responsive. When asked for status:
- Report the number of workstreams and total sources being synthesized.
- If able to query the synthesizer session status via `sessions_history`, convey whether it's still processing or completed.
- Do not block the main thread; yield control and wait for synthesizer completion event.

## Configuration
Create `config/default.yaml` with:
```yaml
models:
  planner: openrouter/anthropic/claude-3.5-sonnet
  researcher: openrouter/openai/gpt-4o
  synthesizer: openrouter/anthropic/claude-3.5-sonnet
  editor: openrouter/anthropic/claude-3.5-haiku
concurrency: 3
max_sources_per_workstream: 15
workspace: "./workspace"
```
Override via environment variables if needed. Free model alternatives are acceptable; see comments in config.

## Notes
- All sub‑agents are ephemeral (`mode="run"`) and should complete within their timeout.
- Researcher outputs must be JSON arrays; synthesizer outputs Markdown only.
- The main agent does not perform synthesis anymore; it only orchestrates and delivers final output.
- This separation improves responsiveness and allows the synthesizer to focus on large‑context integration.

## Reference Implementation
A reference orchestrator (Python) is provided in `reference_orchestrator.py` for developers. It demonstrates the same pipeline using HTTP calls; adapt it to your environment if needed.
