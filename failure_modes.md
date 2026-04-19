# Failure Modes

This document describes key failure scenarios in the ShopWave Autonomous Support Resolution Agent and how the system responds safely.

## 1. Missing or invalid order ID

**Scenario:**  
The customer asks for a refund, return, cancellation, or tracking update, but the order ID is missing or cannot be matched reliably.

**Risk:**  
The agent could act on the wrong order or make a decision with incomplete information.

**System handling:**  
- The agent first tries safe lookup steps using available customer details.
- If no valid order is found, it does not perform irreversible actions.
- It asks the customer for more information or escalates if needed.
- The decision and reason are written to the audit log.

## 2. Tool failure, timeout, or malformed output

**Scenario:**  
A tool call fails, times out, or returns incomplete/malformed data.

**Risk:**  
The agent may crash or continue with invalid state.

**System handling:**  
- Tool responses are checked before use.
- If a required tool fails, the agent avoids unsafe actions.
- It falls back to a safe reply or escalation path.
- The failure is logged for traceability and review.

## 3. Unsafe refund attempt

**Scenario:**  
A refund request is received, but refund eligibility has not yet been confirmed.

**Risk:**  
The system could issue an invalid refund and violate policy.

**System handling:**  
- The agent checks refund eligibility before issuing any refund.
- If eligibility is not confirmed, the refund is blocked.
- The case is either replied to safely or escalated for human review.
- This prevents irreversible mistakes.

## 4. Low-confidence decision

**Scenario:**  
The model or classifier is uncertain about the ticket category or next action.

**Risk:**  
The wrong workflow may be selected.

**System handling:**  
- The agent uses a conservative fallback path for uncertain cases.
- Low-confidence cases are not forced into risky automation.
- The system asks for more information or escalates.
- Confidence and final decision are stored in the audit log.

## 5. Policy-restricted request

**Scenario:**  
The customer asks for an action that is outside policy, such as a late return or a replacement requiring manual fulfillment.

**Risk:**  
The agent may promise an action it should not complete automatically.

**System handling:**  
- The policy layer validates whether the request is safe to automate.
- Out-of-policy requests are declined safely or escalated.
- The customer receives a clear response, and the escalation summary is recorded.