# Stokvel Buddy Conversational Agent Architecture Upgrade

Implement a substantial but incremental architecture upgrade in this repository.

The goal is a natural conversational AI agent that understands context,
answers general questions related to the application, can access authorized
application resources using tools, and can safely modify stokvel drafts.

Do not rewrite the project from scratch.

## Existing architecture

Inspect and understand these components before changing anything:

- agent/agent_loop.py
- agent/converse.py
- agent/toolkit.py
- agent/tools.py
- agent/loop.py
- agent/session.py
- agent/store.py
- agent/intent.py
- agent/intent_classifier.py
- agent/llm.py
- agent/app_guide.py
- web/app.js
- web/avatar.js
- tests/

Determine how these components interact and document the architecture
internally before making major changes.

## Target architecture

Refactor toward the following responsibilities:

1. Input and frontend layer:
   Receives text and voice input and renders responses, tool activity,
   application updates and audio.

2. Conversational orchestrator:
   Understands conversation history, current state and the user's intent.
   Decides whether to answer, use tools, ask clarification or modify
   configuration.

3. Context/state provider:
   Retrieves authoritative session state, draft configuration,
   workflow status and relevant application settings.

4. Tool registry:
   Provides validated tools with explicit schemas, permissions,
   execution limits and error handling.

5. Application/resource layer:
   Provides permitted access to application documentation,
   configuration, session data and approved integrations.

6. Response layer:
   Produces natural language, frontend actions and voice output.

The orchestrator should be the central decision-making layer.
Do not unnecessarily duplicate orchestration logic across converse.py,
agent_loop.py and loop.py.

Keep deterministic application logic separate from LLM reasoning.

## Natural conversation

The assistant must:

- Respond naturally to greetings, small talk and general questions.
- Understand follow-up messages and references to earlier messages.
- Understand corrections and changes to existing configuration.
- Understand "let's revise", "change that", "start over",
  "summarize everything", "what is my group called?",
  "what can you do?" and similar natural variations.
- Answer questions about the application, its features,
  workflow, group configuration, SOL, devnet and relevant stokvel concepts.
- Use conversation history appropriately.
- Avoid rigid form-driven fallback responses.
- Ask clarification only when it is genuinely necessary.
- Avoid inventing capabilities or application state.
- Never force unrelated conversation into a configuration field.
- Handle speech-recognition mistakes intelligently.
- Keep spoken replies concise, natural and non-repetitive.

## State awareness

Use authoritative application state when answering questions about:

- Group name.
- Member count.
- Contribution amount.
- Currency/unit.
- Draft completeness.
- Approval status.
- Test status.
- Deployment status.
- Current application settings.

The assistant must be able to summarize the actual draft.

Do not rely on the model's conversational memory to establish
whether approval, tests or deployment have occurred.

## Tool architecture

Expand the existing tools and orchestration loop.

Support appropriate validated tools for:

- Reading the current application state.
- Summarizing a group draft.
- Updating group configuration.
- Starting a new draft.
- Changing themes and custom colors.
- Toggling voice and hands-free settings.
- Showing and hiding the avatar.
- Reading application help and documentation.
- Accessing explicitly authorized application resources.
- Performing permitted checks.
- Accessing approved external integrations when available.

Tools must have schemas, validation, controlled execution,
clear error handling and reasonable limits on repeated calls.

The model should be able to receive tool results and continue
reasoning before producing its final response.

Do not invent tools for resources or integrations that do not exist.

## Resource access and security

The agent should act like a capable application worker with
access to explicitly authorized resources.

Do not give the model unrestricted shell, filesystem or database access.

Any shell functionality must be restricted, allowlisted,
validated, timeout-controlled and scoped to an appropriate directory.

Never expose secrets, environment variables, API keys,
credentials or sensitive user information.

Destructive actions must not be performed without explicit
confirmation and appropriate backend authorization.

## Configuration editing

Support natural-language changes to group name, member count
and contribution values.

Examples:

- "Call the group Money."
- "Make it 10 members."
- "Everyone must contribute 0.5 SOL."
- "Change that to 1 SOL."
- "Let's revise the configuration."
- "Start a new group."

Preserve unrelated fields when editing a specific field.

Validate values deterministically.

Handle speech variations such as SOL being recognized as
"soul", "sole" or "s o l" when the context supports that meaning.

Do not blindly interpret every similar word as currency.

## Approval, testing and deployment

Preserve and strengthen the existing safety gates.

Deployment must require:

1. A valid configuration.
2. Explicit user approval.
3. Successful safety tests.
4. Backend enforcement of deployment requirements.

The assistant must understand conversational approval and
rejection, but the LLM must never independently authorize
or bypass deterministic backend gates.

Never weaken the existing approval, safety-testing or deployment logic.

## Voice synchronization

Investigate web/app.js, web/avatar.js and the backend TTS implementation.

Improve synchronization between avatar mouth movement and
actual audio playback.

Requirements:

- Mouth movement should begin close to actual audio playback.
- Do not start mouth animation merely because an API request
  has started.
- Synchronize with playback events or audio analysis.
- Stop mouth animation when audio stops, finishes, is cancelled
  or fails.
- Allow interruptions.
- Prevent overlapping audio.
- Handle TTS errors.
- Preserve voice-reply and hands-free settings.
- Preserve an appropriate speech fallback.
- Do not introduce unnecessary playback delay.

Implement the most reliable synchronization supported
by the current audio architecture.

## Frontend

Make the application feel conversational rather than like
a rigid voice form.

Support:

- Natural conversation.
- Updated group summaries.
- Tool activity feedback.
- Speech interruption.
- Existing voice controls.
- Existing themes.
- Appropriate error handling.
- Responsive UI behaviour.

Preserve existing functionality.

## Tests

Add tests for:

- Greetings.
- General application questions.
- Contextual follow-ups.
- Conversation history.
- Draft summaries.
- Draft editing.
- Editing multiple fields.
- Correcting previously supplied values.
- New group creation.
- Tool schemas and validation.
- Tool execution.
- Unknown tools.
- Tool failures.
- Tool iteration limits.
- Theme changes.
- Voice settings.
- Approval and rejection.
- Safety gates.
- Deployment restrictions.
- Speech recognition variations.
- Voice interruption.
- Avatar playback synchronization logic.

Run the existing and new tests.

Do not silently remove failing tests or weaken their assertions.

## Implementation process

1. Inspect the current architecture.
2. Identify existing functionality and safety constraints.
3. Propose a short implementation plan.
4. Implement the architecture changes.
5. Add tests.
6. Run tests and relevant checks.
7. Fix regressions caused by your changes.
8. Inspect the final Git diff.

Do not deploy, commit, push, publish or modify production
resources during this task.

Do not perform destructive changes outside the repository.

Do not replace the project with a new implementation.

## Final report

Report:

- Architecture changes.
- Files changed.
- Tools added or changed.
- How conversation context is handled.
- How resource access is controlled.
- How approval and deployment remain protected.
- Voice synchronization changes.
- Tests executed and results.
- Known limitations.

Implement the changes, not merely a plan.
