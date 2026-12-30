import json
import re
from . import parsed, failure, numeric_usage, classify, reported_model


def session_settings(write=False):
    # Only documented official session settings; no global configuration writes.
    return {'toolPermission':'request-review', 'permissions':{
        'allow':['write_file(*)'] if write else [], 'ask':[],
        'deny':([] if write else ['write_file(*)']) +
               ['command(*)','mcp(*)','execute_url(*)','read_url(*)']}}


def command(model, workspace, write=False, prompt='', timeout=120):
    return [model['executable'], '--model', model['id'], '--mode', 'accept-edits' if write else 'plan', '--sandbox',
            '--settings', json.dumps(session_settings(write),separators=(',',':')),
            '--output-format', 'stream-json', '--print-timeout', f'{timeout}s', '--print', prompt]


def parse(stdout, stderr, exit_code):
    """Parse observed single-turn JSON/NDJSON; never infer success from exit 0."""
    data, events = None, []
    try:
        try:
            data = json.loads(stdout)
        except ValueError:
            events = [json.loads(line) for line in stdout.splitlines() if line.strip()]
        if isinstance(data,dict) and 'event' in data:
            events, data = [data], None
        if events:
            if any(not isinstance(e,dict) or not isinstance(e.get('event'),str) for e in events):
                raise ValueError
            results = [e for e in events if e['event']=='result']
            # Multiple results cannot form a single turn, even if they agree.
            labels = {reported_model(e["result"].get("model")) for e in results
                      if isinstance(e.get("result"), dict)}
            if len(labels - {None}) > 1:
                return failure("", stderr, exit_code) or parsed(status="FAILED", error="MODEL_CONFLICT")
            if len(results)!=1 or events[-1]['event']!='result':
                return failure('',stderr,exit_code) or parsed(status='PARTIAL',error='INCOMPLETE_STREAM')
            data = results[0].get('result')
        if not isinstance(data,dict) or not isinstance(data.get('status'),str):
            raise ValueError
    except (ValueError,TypeError,RecursionError):
        if re.search(r'bwrap:|creating new namespace|setting up uid map',stderr,re.I):
            return parsed(status='BLOCKED',error='SANDBOX_UNAVAILABLE')
        if 'Failed to start:' in stderr or 'listen tcp' in stderr:
            return parsed(status='BLOCKED',error='CLI_STARTUP_BLOCKED')
        return failure('',stderr,exit_code) or parsed(status='FAILED',error='INVALID_JSON')

    # init.model records the selected override, not provider-side execution identity.
    actual = reported_model(data.get('model'))
    response = data.get('response')
    response = response.strip() if isinstance(response,str) else ''
    usage = numeric_usage(data.get('usage'))
    def outcome(status,error):
        return parsed(response,actual,usage,status,error)
    if data.get('finished_reason')=='print_timeout' or 'print timeout' in stderr.lower():
        return outcome('TIMEOUT','CLI_PRINT_TIMEOUT')
    errors = []
    for event in events:
        step = event.get("step_update")
        if not isinstance(step, dict):
            continue
        info = step.get("tool_info")
        error = info.get("error") if isinstance(info, dict) else None
        if step.get("state") == "DENIED":
            return outcome("BLOCKED", "PERMISSION_DENIED")
        if error or step.get("state") in ("FAILED", "ERROR"):
            errors.append(error or "Tool failed")
    diagnostics=stderr+'\n'+json.dumps(errors,ensure_ascii=False)+'\n'+str(data.get('error',''))
    code=classify(diagnostics)
    if not code and re.search(r'soft.denied|requires? (?:approval|permission)|denied by|not allowed by|permission.*deny',diagnostics,re.I):
        code='PERMISSION_DENIED'
    if code:
        return outcome('BLOCKED',code)
    if data.get('permission_denials'):
        return outcome('BLOCKED','PERMISSION_DENIED')
    if errors:
        return outcome('PARTIAL','TOOL_FAILED')
    if data['status'] in ('CANCELED','INTERRUPTED'):
        return outcome('CANCELED','CLI_CANCELED')
    if data['status'] in ('WAITING','RUNNING'):
        return outcome('PARTIAL','INCOMPLETE_RESPONSE')
    if exit_code!=0:
        return outcome('FAILED','CLI_EXIT_NONZERO')
    if data['status']!='SUCCESS' or data.get('error') or data.get('is_error'):
        return outcome('FAILED','CLI_REPORTED_FAILURE')
    if not response:
        return outcome('PARTIAL','INCOMPLETE_RESPONSE')
    return parsed(response,actual,usage)

def parse_quota(stdout, stderr, exit_code):
    """Extract usage buckets without account prose."""
    import math
    import re
    from datetime import datetime
    failed = failure(stdout if exit_code else '', stderr, exit_code)
    if failed:
        return {'status':failed['execution_status'],'error_type':failed['error_type'],'quota_remaining':None}
    try:
        data = json.loads(stdout)
        if data['status'] != 'SUCCESS':
            failed = failure(stdout, '', 0)
            return {'status':'BLOCKED', 'error_type':failed['error_type'] if failed else 'CLI_REPORTED_FAILURE', 'quota_remaining':None}
        groups = data['command']['data']['groups']
        if not isinstance(groups,list):
            raise ValueError
        buckets, hierarchy = [], []
        for index, group in enumerate(groups, 1):
            if not isinstance(group["buckets"], list):
                raise ValueError
            members = []
            hierarchy.append({"group": index, "buckets": members})
            for b in group['buckets']:
                ident, remaining = b['id'], b['remaining_fraction']
                if not isinstance(ident,str) or not re.fullmatch(r'[a-z0-9-]{1,64}',ident):
                    raise ValueError
                if type(remaining) not in (int,float) or not math.isfinite(remaining) or not 0 <= remaining <= 1:
                    raise ValueError
                reset = b.get('reset_time')
                if reset is not None:
                    reset = datetime.fromisoformat(reset.replace('Z','+00:00')).isoformat()
                buckets.append({'id':ident,'remaining_fraction':remaining,'reset_time':reset})
                members.append(buckets[-1])
        if not buckets:
            raise ValueError
        return {'status':'SUCCESS','quota_remaining':buckets,'groups':hierarchy,'cost':None}
    except (ValueError,KeyError,TypeError,AttributeError,OverflowError,RecursionError):
        return {'status':'UNSUPPORTED_SCHEMA','quota_remaining':None,'cost':None}
