# ADR-0003: Structured JSON decisions instead of native tool calling for the agent loop
Date: 2026-12-14 · Status: accepted

**Context.** Free-tier models vary widely. Some lack tool calling. Groq and Cerebras cannot combine tools with `response_format`. Ollama has no `tool_choice`. Tool-call argument quality also varies.

**Decision.** The action planner returns a `NextAction` JSON object: a decision, tool, args and a rationale. It is validated by Pydantic, and the router can emulate structured output with JSON mode or prompting plus one repair attempt. The executor validates `args` against the selected tool's input schema. `generate_with_tools` stays available in the provider interface for future use.

**Consequences.** It works on every chat-capable model, and there is a single validation path. There is one decision per step, with no parallel tool calls. That trade fits observe-act-verify, where each action's result should inform the next.
