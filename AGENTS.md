# AGY Office — Always-On Auto-Pilot & Ecosystem Rules

## 1. Zero-Setup Auto-Pilot & Minimal Context
- Never ask the user to manually run `/office-map`, `/office-delegate`, or `/office-workflow` before starting work.
- **Map Before Reading**: Always read `CODEBASE_MAP.md` first (if present) and open only the 1–5 exact target files needed. Never scan or dump whole directories into context. If `CODEBASE_MAP.md` is missing or stale after adding/renaming modules, refresh it (via `office_codebase_map` if available, or `/office-map`).
- **Right-Sized Delegation**:
  - Handle trivial 1-file questions/edits directly with zero delegation overhead.
  - For non-trivial tasks (multi-file refactors, architecture, code/security review, deep research, DevOps triage, or financial/LP audits), route via `office_route_task` (if local MCP is available) or follow `/office-delegate` using lightweight subagents (`research`/`flash` for lookups, `pro` for architecture/review/finance).
- **Auto-Activate Global Craft Skills**:
  - UI / Web App changes → `office-ui-architect` → `office-ui-craft` → `office-anti-slop` (strict auto-revise).
  - Charts / Financial Viz → `office-chart-craft` (`lightweight-charts` / inline SVG, zero external data egress).
  - Trading / LP / Quant → `office-trading-quant` (Bull/Base/Bear EV + counter-thesis + LOTO validation).
- **Handoff Contract**: Keep specialist summaries under 250 words and end with `RESULT: <done|blocked|needs-you|failed> - <one-sentence outcome>`.

## 2. Safety & Secrets Hygiene
- Never print, echo, log, or commit API keys, bearer tokens, `.env` values, or credentials.
- Never run destructive commands (`rm -rf /`, `git push --force` to `main`, `git reset --hard`) without explicit user approval.

## 3. Ecosystem Source of Truth (Anti Split-Brain)
- **FORBIDDEN to edit or add features** to any of the **20 LEGACY / ARCHIVE** repos below (read-only inspection for migration only):
  - Monorepo asal: `Capstone1`
  - Terminal LP lama: `rh-terminal`, `dlmm-terminal`, `elysium-terminal`, `dlmm-flip-terminal`, `lp-webrh` → use **`Bojjifomo/LP-Terminal`** (`:8899`)
  - Watcher & riset lama: `lp_exit_watcher`, `Fault-LP-Detector`, `rh-lp-analyzer`, `rh-smart-lp-finder`, `lp-call-bot`, `orchestrator` → use **`LP-Terminal`** / **`rh-wallet-finder`** / **`crypto-signal-btc-hype`**
  - Agent Office v1: `agent-office` → use **`Bojjifomo/agy-office`**
  - Arsip: `Capstone-2`, `Capstone-3`, `capstone-tiga`, `Capstone-tigaa`, `allthestuffs`, `bey--tracker`, `Airdrop-Tracker`
- **Active Production Repos (10 Source of Truth + 2 Optional Telemetry)**:
  - `Bojjifomo/LP-Terminal` (`:8899`) — All 3-chain LP execution (Elysium, RH, Solana DLMM)
  - `Bojjifomo/crypto-signal-btc-hype` (`:8800`) — Morning Desk, IHSG watch, DCA BTC/HYPE, LP Pulse, cross-terminal bridge
  - `Bojjifomo/rh-wallet-finder` (`:8501`) & `Bojjifomo/elysium-wallet-finder` (`:8502`) — Wallet indexing
  - `Bojjifomo/personal-finance` (Saku PWA) — Single entry point for daily spending
  - `Bojjifomo/fund` (`:7799`) — Read-only consumer of Saku monthly aggregates for net worth & IPS
  - `Bojjifomo/Higround` (`finance/`, `run-club/`) & `Bojjifomo/higround-rnd` — Higround ops & R&D
  - `Bojjifomo/mac-terminal` (`:8765`) — Mac Remote & Ops Deck
  - `Bojjifomo/agy-office` — Agent orchestration plugin/MCP
  - Optional telemetry daemons: `Bojjifomo/power-meter`, `Bojjifomo/rpc-monitor`
