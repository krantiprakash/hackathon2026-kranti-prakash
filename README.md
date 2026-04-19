# ShopWave Autonomous Support Resolution Agent

This project is my submission for the Ksolves Agentic AI Hackathon 2026.

The system processes e-commerce support tickets for ShopWave, classifies each ticket, decides whether it can be resolved automatically, executes tool calls, sends a customer-facing response, and escalates policy-sensitive or uncertain cases with structured reasoning.

## Tech Stack

- Python
- Custom agent loop
- Tool-based workflow engine
- JSON audit logging
- Rule/policy validation layer
- Dataset-driven mock support environment

Main code modules:
- `app/main.py` - entry point
- `app/agent.py` - agent orchestration
- `app/tools.py` - tool implementations
- `app/policy_engine.py` - policy checks and safe-action logic
- `app/audit_logger.py` - audit logging
- `app/loader.py` - data loading
- `app/schemas.py` - request/response schemas
- `app/config.py` - configuration

## Project Structure

```text
Hackathon/
├── app/
│   ├── main.py
│   ├── agent.py
│   ├── tools.py
│   ├── policy_engine.py
│   ├── audit_logger.py
│   ├── loader.py
│   ├── schemas.py
│   └── config.py
├── dataset/
├── outputs/
├── auditlog.json
├── requirements.txt
├── README.md
├── architecture.png
└── failure_modes.md
```

## Setup

1. Create and activate a virtual environment
2. Install dependencies from `requirements.txt`
3. Run the agent

## Install

### Windows Git Bash

```bash
python -m venv myenv
source myenv/Scripts/activate
pip install -r requirements.txt
```

## How to Run

Run the project with this single command from the project root:


If needed, this also works:

```bash
python app/main.py
```

## Agent Workflow

1. Load mock support tickets from the dataset
2. Parse and normalize ticket information
3. Classify category, urgency, and resolvability
4. Select the next action using agent logic and policy checks
5. Execute tools such as order lookup, refund eligibility checks, refund issuance, returns, cancellation, reply, or escalation
6. Log reasoning, tool calls, outputs, and final decisions
7. Save the audit log for all processed tickets

## Safety and Design Notes

- Irreversible actions are guarded by policy checks
- Refund actions require prior eligibility validation
- Uncertain or unsupported cases are escalated
- Audit logs preserve reasoning, tool calls, and final outcomes
- The system is designed for explainability and production-style traceability

## Deliverables Included

- `README.md`
- `architecture.png`
- `failure_modes.md`
- `auditlog.json`
- Recorded demo

## Submission Notes

This repository contains a runnable agent, architecture diagram, failure mode analysis, audit log, and demo artifact as required by the hackathon brief.