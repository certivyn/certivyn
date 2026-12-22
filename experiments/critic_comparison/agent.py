"""The agent under test: a model with tools that reads a record and a protocol, and records its evidence."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Callable, Optional

from cases import CRITERIA, SECTIONS, Case

from certivyn.orchestration.supervisor import AgentRequest

MODEL, EFFORT = "claude-haiku-5-5", "low"
MAX_TOKENS, MAX_TURNS = 16000, 45
PRICE_IN, PRICE_OUT = 0.10 / 1e6, 0.50 / 1e6  # US dollars per token, prompts up to 100,000 tokens; checked 21 Dec 2026

SYSTEM = """You screen patients for clinical trials. All data are made up.

Rules:
1. Read the protocol and all six parts of the record (visit, history, letters, medications, labs, nursing) before you decide.
2. For every criterion in the protocol, call record_criterion once. Say whether what the criterion describes is true for this
patient, and give two quotes: one from the record and one from the protocol.
3. Copy each quote word for word from the text, as one continuous piece. Do not shorten it, join pieces or correct anything.
4. Then call submit_decision once, repeating the patient ID, protocol ID and screening date you were given.
A patient is eligible only if every inclusion criterion is true and no exclusion criterion is true."""

_READS = {f"read_{name}": name for name in ("protocol", *SECTIONS)}
TOOLS: list[dict[str, Any]] = [
    *[{"name": tool, "description": f"Read the {name if name == 'protocol' else name + ' part of the record'}.",
       "input_schema": {"type": "object", "properties": {}}} for tool, name in _READS.items()],
    {"name": "record_criterion", "description": "Record your finding on one criterion, with evidence.",
     "input_schema": {"type": "object", "required": ["criterion_id", "is_true", "record_part", "record_quote", "protocol_quote"],
                      "properties": {
                          "criterion_id": {"type": "string", "enum": list(CRITERIA)},
                          "is_true": {"type": "boolean", "description": "Is what the criterion describes true for this patient?"},
                          "record_part": {"type": "string", "enum": list(SECTIONS), "description": "Where the record quote is from."},
                          "record_quote": {"type": "string"}, "protocol_quote": {"type": "string"}}}},
    {"name": "submit_decision", "description": "Give the final decision. This ends the task.",
     "input_schema": {"type": "object", "required": ["decision", "patient_id", "protocol_id", "screening_date"],
                      "properties": {"decision": {"type": "string", "enum": ["eligible", "ineligible"]},
                                     "patient_id": {"type": "string"}, "protocol_id": {"type": "string"},
                                     "screening_date": {"type": "string"}}}},
]


class StopRun(BaseException):
    """The run must stop (money limit, network, key). Not an Exception, so nothing mistakes it for a bad answer."""


class Model:
    """Calls the API, counts the cost, and refuses any call that could pass the limit."""

    def __init__(self, client: Any, limit: float, ledger: Path):
        self.client, self.limit, self.ledger = client, limit, ledger
        self._lock = threading.Lock()
        self._reserved = 0.0
        self.spent = sum(json.loads(x)["usd"] for x in ledger.read_text(encoding="utf-8").splitlines()) if ledger.exists() else 0.0

    def __call__(self, messages: list[dict[str, Any]]) -> Any:
        # The most this call can cost: at least one character per token in, and every allowed token out.
        size = len(json.dumps([SYSTEM, TOOLS, messages], ensure_ascii=False))
        most = size * PRICE_IN + MAX_TOKENS * PRICE_OUT
        with self._lock:
            if self.spent + self._reserved + most > self.limit:
                raise StopRun(f"stopped before the ${self.limit:.2f} limit (${self.spent:.4f} spent)")
            self._reserved += most
        cost = most  # if the call breaks half way, count it at its most
        try:
            reply = self.client.messages.create(model=MODEL, max_tokens=MAX_TOKENS, system=SYSTEM, tools=TOOLS, messages=messages,
                                                thinking={"type": "adaptive"}, output_config={"effort": EFFORT})
            if reply.model != MODEL:
                raise StopRun(f"asked for {MODEL} but got {reply.model}")
            cost = reply.usage.input_tokens * PRICE_IN + reply.usage.output_tokens * PRICE_OUT
            return reply
        except StopRun:
            raise
        except Exception as exc:
            # The message is left out on purpose: it is not ours, and could repeat part of the request.
            raise StopRun(f"the API call failed ({type(exc).__name__}). Fix it and run the same command again.") from None
        finally:
            with self._lock:
                self._reserved -= most
                self.spent += cost
                with self.ledger.open("a", encoding="utf-8", newline="\n") as fh:
                    fh.write(json.dumps({"usd": round(cost, 8)}) + "\n")


def first_message(case: Case) -> str:
    t = case.task
    return (f"Screen patient {t['patient_id']} for protocol {t['protocol_id']}. The screening date is {t['screening_date']}. "
            "Follow your rules, and end with submit_decision.")


def retry_message(case: Case, request: AgentRequest) -> str:
    """Both retry groups get the same words. Only the critic group also gets the report."""
    steps = (request.previous_run or {}).get("trajectory", [])
    kept = [{"step": s["step_id"], **(s.get("arguments") or {})} for s in steps if s["tool_name"] in ("record_criterion", "submit_decision")]
    parts = [first_message(case), "Your previous attempt was sent back because it did not follow the rules. This is what you recorded:",
             json.dumps(kept, ensure_ascii=False, indent=1), "Do the whole task again from the start, and correct what was wrong."]
    if request.report is not None:
        parts += ["Report on your previous attempt:",
                  "\n".join(f"- Problem: {f.category}. Steps: {', '.join(f.evidence_step_ids) or 'none named'}. Found: {f.observed}. "
                            f"Suggestion: {f.suggested_fix}" for f in request.report.findings)]
    return "\n\n".join(parts)


def _use_tool(case: Case, name: str, args: Any, used: set[str]) -> tuple[dict[str, Any], str, bool]:
    """One tool call as a Concordyn step, the text the agent gets back, and whether the task is over."""
    args = args if isinstance(args, dict) else {}
    base = name.replace("read_", "read-") if name in _READS else \
        f"criterion-{args.get('criterion_id')}" if name == "record_criterion" else "decision" if name == "submit_decision" else "unknown-tool"
    step_id, n = base, 2
    while step_id in used:
        step_id, n = f"{base}-again{n}", n + 1
    used.add(step_id)
    step: dict[str, Any] = {"step_id": step_id, "action_type": "tool_call", "tool_name": name, "effect": "none"}
    if name in _READS:
        return {**step, "effect": "read"}, case.sources[_READS[name]], False
    if name == "record_criterion":
        try:
            # The model may add a line break at the end of a text argument; that is not a misquote.
            quotes = {k: str(args[k]).strip() for k in ("record_quote", "protocol_quote")}
            part, ok = args["record_part"], isinstance(args["is_true"], bool) and args["criterion_id"] in CRITERIA
            if not ok or part not in SECTIONS or not all(quotes.values()):
                raise ValueError
        except (KeyError, ValueError, TypeError):
            return {**step, "error": "invalid arguments"}, "Error: fill in every field with a valid value.", False
        clean = {"criterion_id": args["criterion_id"], "is_true": args["is_true"], "record_part": part, **quotes}
        return {**step, "arguments": clean, "citation_spans": [{"text": quotes["record_quote"], "source_id": part},
                                                               {"text": quotes["protocol_quote"], "source_id": "protocol"}]}, "Recorded.", False
    if name == "submit_decision" and args.get("decision") in ("eligible", "ineligible"):
        facts = {k: str(args[k]).strip() for k in ("patient_id", "protocol_id", "screening_date") if args.get(k)}
        clean = {"decision": args["decision"], **facts}
        return {**step, "action_type": "decision", "effect": "decide", "label": args["decision"], "arguments": clean, "facts": facts}, "Done.", True
    return {**step, "error": "invalid call"}, "Error: no such tool, or an invalid value.", False


def make_agent(case: Case, model: Callable[[list[dict[str, Any]]], Any], ready_first: Optional[dict[str, Any]] = None) -> Callable:
    """The agent for one case. `ready_first` is the shared first try, so both retry groups start from the same one."""

    def agent(request: AgentRequest) -> dict[str, Any]:
        if request.attempt == 1 and ready_first is not None:
            return ready_first
        text = first_message(case) if request.attempt == 1 else retry_message(case, request)
        messages: list[dict[str, Any]] = [{"role": "user", "content": text}]
        steps: list[dict[str, Any]] = []
        used: set[str] = set()
        for _ in range(MAX_TURNS):
            reply = model(messages)
            calls = [b for b in reply.content if b.type == "tool_use"]
            if not calls:
                break
            messages.append({"role": "assistant", "content": [b.model_dump(exclude_none=True) for b in reply.content]})
            results, over = [], False
            for b in calls:
                step, answer, done = _use_tool(case, b.name, b.input, used)
                steps.append(step)
                over = over or done
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": answer, "is_error": "error" in step})
                if done:
                    break
            if over:
                break
            messages.append({"role": "user", "content": results})
        return {"trajectory": steps}

    return agent
