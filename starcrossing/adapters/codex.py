import json
import re
from . import parsed, failure, numeric_usage, reported_model


def command(model, workspace, write=False):
    return [model['executable'], '--no-daemon', '-a', 'never', 'exec',
            '--profile', model['profile'], '--model', model['id'],
            '-c', 'approval_policy="never"',
            '--sandbox', 'workspace-write' if write else 'read-only',
            '--ephemeral', '--json', '--cd', str(workspace), '-']


def _diagnostics(events):
    """Only protocol error fields carry failure evidence on stdout."""
    for event in events:
        if event["type"] in ("error", "turn.failed", "item.failed"):
            for name in ("message", "code"):
                if isinstance(event.get(name), str):
                    yield event[name]
        for source in (event, event.get("item")):
            if not isinstance(source, dict):
                continue
            error = source.get("error")
            if isinstance(error, str):
                yield error
            elif isinstance(error, dict):
                for name in ("message", "code"):
                    if isinstance(error.get(name), str):
                        yield error[name]


def parse(stdout, stderr, exit_code):
    if re.search(r'bwrap:|creating new namespace|setting up uid map', stderr, re.I):
        return parsed(status='BLOCKED', error='SANDBOX_UNAVAILABLE')
    failed = failure("", stderr, 0)
    if failed:
        return failed
    try:
        events = [json.loads(line) for line in stdout.splitlines() if line.strip()]
        if not events or any(not isinstance(e, dict) or not isinstance(e.get('type'), str) for e in events):
            raise ValueError
    except (ValueError, TypeError, RecursionError):
        return failure("", "", exit_code) or parsed(status="FAILED", error="INVALID_JSON")
    # Never search commands, tool output, replies or unparsed stdout for error words.
    for text in _diagnostics(events):
        failed = failure(text, "", 0)
        if failed:
            return failed
    if exit_code:
        return parsed(status="FAILED", error="CLI_EXIT_NONZERO")
    return _single_turn(events)


def _single_turn(events):
    """Accept one turn, including older streams without an explicit start."""
    phase = "initial"
    messages = []
    usage = actual = None
    pending = {}
    completed = set()
    for event in events:
        kind = event["type"]
        item = event.get("item")
        if not isinstance(item, dict):
            item = {}

        # An explicit failure is still significant after the completion marker.
        if (event.get("permission_denials") or kind in ("item.denied", "turn.denied")
                or event.get("status") == "denied" or item.get("status") == "denied"):
            return parsed(status="BLOCKED", error="PERMISSION_DENIED")
        if (kind in ("error", "turn.failed", "turn.canceled", "item.failed")
                or event.get("error") or event.get("status") in ("failed", "canceled")):
            return parsed(status="FAILED", error="CLI_REPORTED_FAILURE")
        if (item.get("status") in ("failed", "canceled") or item.get("error")
                or (item.get("type") == "command_execution" and item.get("exit_code") not in (None, 0))):
            return parsed(status="PARTIAL", error="TOOL_FAILED")

        # Only the existing label-only metadata envelope may follow completion.
        label_only = kind == "metadata" and set(event) == {"type", "model"} and (
            event["model"] is None or isinstance(event["model"], str))
        if phase == "complete" and not label_only:
            return parsed(status="PARTIAL", error="TRAILING_EVENT")

        agent_message = kind == "item.completed" and item.get("type") == "agent_message"
        if agent_message or kind == "turn.completed" or (label_only and phase == "complete"):
            label = reported_model(event.get("model"))
            if label is not None:
                if actual is not None and label != actual:
                    return parsed(status="FAILED", error="MODEL_CONFLICT")
                actual = label

        if kind == "turn.started":
            if phase != "initial":
                return parsed(status="PARTIAL", error="UNEXPECTED_TURN_START")
            phase = "active"
        elif kind == "turn.completed":
            if pending or not messages:
                return parsed(status="PARTIAL", error="INCOMPLETE_RESPONSE")
            phase = "complete"
            usage = numeric_usage(event.get("usage"))
        elif kind in ("item.started", "item.updated", "item.completed"):
            phase = "active"
            item_id = item.get("id")
            item_type = item.get("type")
            if not isinstance(item_type, str) or not item_type.strip():
                return parsed(status="PARTIAL", error="MISSING_ITEM_TYPE")
            if item_id is not None:
                if not isinstance(item_id, str) or not item_id.strip():
                    return parsed(status="PARTIAL", error="INVALID_ITEM_ID")
                if item_id in completed:
                    return parsed(status="PARTIAL", error="ITEM_ALREADY_COMPLETED")
                if item_id in pending and pending[item_id] != item_type:
                    return parsed(status="PARTIAL", error="ITEM_TYPE_CONFLICT")
            if kind != "item.completed":
                if item_id is None:
                    return parsed(status="PARTIAL", error="MISSING_ITEM_ID")
                if kind == "item.started" and item_id in pending:
                    return parsed(status="PARTIAL", error="DUPLICATE_ITEM_START")
                pending[item_id] = item_type
            else:
                if (item.get("status") in ("in_progress", "pending", "running", "queued")
                        or event.get("status") in ("in_progress", "pending", "running", "queued")):
                    return parsed(status="PARTIAL", error="NONTERMINAL_ITEM")
                if item_id is not None:
                    pending.pop(item_id, None)
                    completed.add(item_id)
                if agent_message:
                    if not isinstance(item.get("text"), str):
                        return parsed(status="PARTIAL", error="INVALID_MESSAGE")
                    messages.append(item["text"])
        elif kind == "thread.started" and phase != "initial":
            return parsed(status="PARTIAL", error="UNEXPECTED_THREAD_START")

    response = "\n".join(messages)
    if phase != "complete" or not response.strip():
        return parsed(response, actual, usage, "PARTIAL", "INCOMPLETE_RESPONSE")
    return parsed(response, actual, usage)
