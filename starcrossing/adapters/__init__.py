"""Strict, conservative parsers for the locally observed CLI protocols."""
import re


class DispatchError(Exception):
    def __init__(self, code, status='BLOCKED'):
        self.code, self.status = code, status
        super().__init__(code)


def classify(text):
    text = text.lower()
    patterns = [
        ('QUOTA_EXCEEDED', r'quota.{0,40}(exceed|exhaust|limit)|resource_exhausted|usage limit|insufficient.{0,20}(credits|balance)'),
        ('ELIGIBILITY_FAILED', r'eligibility.{0,80}(fail|denied|not)|not.{0,30}eligible'),
        ('AUTH_FAILED', r'unauthenticated|authentication.{0,30}(fail|required)|not logged in|invalid.{0,10}(api.key|token)|unauthorized'),
        ('PERMISSION_DENIED', r'permission.{0,30}(denied|reject)|denied.{0,30}(tool|permission)|read-only file system|operation not permitted|approval.{0,30}(required|denied)|sandbox.{0,30}(denied|violation)'),
    ]
    for code, pattern in patterns:
        if re.search(pattern, text, re.S):
            return code
    return None


def numeric_usage(value):
    if not isinstance(value, dict):
        return None
    keys = {'input_tokens', 'output_tokens', 'cached_input_tokens', 'total_tokens',
            'cache_read_input_tokens', 'cache_creation_input_tokens', 'thinking_tokens',
            'cache_read_tokens', 'reasoning_output_tokens', 'cache_write_input_tokens'}
    result = {k: v for k, v in value.items() if k in keys and type(v) is int and v >= 0}
    return result or None


def reported_model(value):
    """Never synthesize an identity from an alias, request or empty report."""
    return value if isinstance(value, str) and value.strip() else None


def parsed(response='', actual_model=None, usage=None, status='SUCCESS', error=None):
    return dict(response=response, actual_model=reported_model(actual_model), usage=usage,
                execution_status=status, error_type=error)


def failure(stdout, stderr, exit_code):
    code = classify(stdout + '\n' + stderr)
    if code:
        return parsed(status='BLOCKED', error=code)
    if exit_code != 0:
        return parsed(status='FAILED', error='CLI_EXIT_NONZERO')
    return None
