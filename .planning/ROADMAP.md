# Roadmap: Claude Code Telegram Bot — Feature Parity

## Overview

Close the gap between Claude CLI terminal experience and Telegram Bot SDK experience. Ship authentication flow and hook system first (biggest functional gaps), then custom tools and plan mode UX, then agentic mode expansion with real-time streaming UX. Each phase is independently shippable — the bot gets measurably better after every phase.

## Phases

- [ ] **Phase 1: Auth & Hooks** — Authentication flow + PreToolUse/PostToolUse hook system
- [ ] **Phase 2: Custom Tools & Plan Mode** — Custom tool registration + plan/act mode UX separation
- [ ] **Phase 3: Agentic Parity & Streaming UX** — Agentic mode expansion + interactive streaming with thinking blocks

## Phase Details

### Phase 1: Auth & Hooks
**Goal:** Users can authenticate without manual server-side key setup, and the bot intercepts/logs tool usage in real time
**Depends on**: Nothing (first phase)
**Requirements**: R1, R4
**Success Criteria** (what must be TRUE):
  1. User can authenticate via browser OAuth flow initiated from Telegram (no manual ANTHROPIC_API_KEY entry on server)
  2. User sees a guided setup flow when no API key is detected (step-by-step instructions via Telegram)
  3. PreToolUse hook fires before any tool execution and can approve/deny the call
  4. PostToolUse hook fires after tool execution and logs usage details
  5. User receives Telegram notification when a tool is used (name, status, result summary)
**Plans**: TBD

Plans:
- [ ] 01-01: Authentication flow — browser OAuth via `claude login` equivalent + API key detection/guidance
- [ ] 01-02: PreToolUse hook registration — intercept tool calls, log before execution, support approve/deny
- [ ] 01-03: PostToolUse hook registration — log after execution, send Telegram notification to user

### Phase 2: Custom Tools & Plan Mode
**Goal:** Users can use Telegram-specific tools within Claude sessions, and clearly see/switch between plan and act modes
**Depends on**: Phase 1 (hooks must exist before custom tools can hook into them)
**Requirements**: R2, R3
**Success Criteria** (what must be TRUE):
  1. Custom Telegram tools (e.g., send_poll, pin_message) are registered and callable by Claude Agent
  2. New tools appear in Claude's available tools list and execute correctly when invoked
  3. Bot displays clear visual indicator when in plan mode vs act mode (message formatting, inline buttons, or status text)
  4. User can enter plan mode via `/plan` command or EnterPlanMode tool, and exit via `/act` or ExitPlanMode
  5. Plan mode produces structured plan output without executing tools; act mode executes normally
**Plans**: TBD

Plans:
- [ ] 02-01: Custom tools registration system — register Telegram-specific tools with Claude Agent SDK
- [ ] 02-02: Plan mode UI — separate display, mode indicator, EnterPlanMode/ExitPlanMode support
- [ ] 02-03: Hook integration — connect custom tools to existing PreToolUse/PostToolUse hooks from Phase 1

### Phase 3: Agentic Parity & Streaming UX
**Goal:** Agentic mode matches classic mode capabilities, and users see real-time thinking/streaming with mid-stream interrupt
**Depends on**: Phase 2 (plan mode infrastructure feeds into agentic mode expansion)
**Requirements**: R5, R6
**Success Criteria** (what must be TRUE):
  1. Agentic mode supports all commands/tools available in classic mode (full parity)
  2. Claude's thinking blocks are visible to user in real-time during generation (not just final output)
  3. Draft/streaming messages update in Telegram as Claude generates them (not sent only on completion)
  4. User can interrupt mid-stream via Telegram command/button and Claude stops generation gracefully
  5. Streaming interrupt does not corrupt session state or lose context
**Plans**: TBD

Plans:
- [ ] 03-01: Agentic mode command expansion — audit and fill gaps vs classic mode
- [ ] 03-02: Real-time streaming UX — draft message updates, thinking block display
- [ ] 03-03: Mid-stream interrupt — user-triggered stop with clean session preservation

## Progress

**Execution Order:**
Phases execute in numeric order: 1 → 2 → 3

| Phase | Plans Complete | Status | Completed |
|-------|----------------|--------|-----------|
| 1. Auth & Hooks | 0/3 | Not started | - |
| 2. Custom Tools & Plan Mode | 0/3 | Not started | - |
| 3. Agentic Parity & Streaming UX | 0/3 | Not started | - |

## Coverage Validation

| Requirement | Phase | Status |
|-------------|-------|--------|
| R1: Hook system | Phase 1 | Pending |
| R2: Custom tools registration | Phase 2 | Pending |
| R3: Plan mode UX | Phase 2 | Pending |
| R4: Authentication flow | Phase 1 | Pending |
| R5: Agentic mode parity | Phase 3 | Pending |
| R6: Interactive streaming UX | Phase 3 | Pending |

**Mapped: 6/6 ✓** — All Active requirements assigned, no orphans.
