from support import sample
import email.message
import io
import json
import unittest
import urllib.error
from unittest.mock import patch

from starcrossing import dispatch as d


class _FakeResponse:
    def __init__(self, body):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, size=-1):
        return self._body


class BalanceTests(unittest.TestCase):
    def setUp(self):
        self.config = sample()

    def test_deepseek_balance_parses_official_schema_without_leaking_key(self):
        payload = json.dumps({
            'is_available': True,
            'balance_infos': [{
                'currency': 'CNY',
                'total_balance': '110.00',
                'granted_balance': '10.00',
                'topped_up_balance': '100.00',
            }],
        }).encode()
        response = _FakeResponse(payload)
        with patch('starcrossing.dispatch._balance_open', return_value=response) as balance_open:
            result = d.deepseek_balance('synthetic-key')
        self.assertEqual(balance_open.call_count, 1)
        request = balance_open.call_args[0][0]
        self.assertEqual(request.full_url, 'https://api.deepseek.com/user/balance')
        self.assertIn('synthetic-key', request.get_header('Authorization'))
        self.assertEqual(result['status'], 'SUCCESS')
        self.assertTrue(result['is_available'])
        self.assertEqual(result['balance'], {
            'currency': 'CNY', 'total_balance': 110.0,
            'granted_balance': 10.0, 'topped_up_balance': 100.0})
        self.assertNotIn('synthetic-key', json.dumps(result))

    def test_deepseek_balance_unknown_on_network_or_schema_failure(self):
        with patch('starcrossing.dispatch._balance_open',
                   side_effect=urllib.error.URLError('network down')):
            result = d.deepseek_balance('synthetic-key')
        self.assertEqual((result['status'], result['error_type']), ('UNKNOWN', 'BALANCE_QUERY_FAILED'))
        self.assertIsNone(result['balance'])

        with patch('starcrossing.dispatch._balance_open', return_value=_FakeResponse(b'{"is_available": 1}')):
            result = d.deepseek_balance('synthetic-key')
        self.assertEqual((result['status'], result['error_type']), ('UNKNOWN', 'UNKNOWN_SCHEMA'))
        self.assertIsNone(result['balance'])

    def test_deepseek_balance_blocks_redirects(self):
        self.assertIsNone(d._NoRedirectHandler().redirect_request(
            None, None, 302, 'Found', None, 'https://other.example/redirect'))
        err = urllib.error.HTTPError(
            'https://api.deepseek.com/user/balance', 302, 'Found',
            email.message.Message(), io.BytesIO())
        with patch('starcrossing.dispatch._balance_open', side_effect=err):
            result = d.deepseek_balance('synthetic-key')
        self.assertEqual((result['status'], result['error_type']), ('UNKNOWN', 'REDIRECT_BLOCKED'))
        self.assertIsNone(result['balance'])

    def test_deepseek_balance_rejects_non_finite_and_negative_amounts(self):
        for bad in ['NaN', 'Infinity', '-1.00']:
            payload = json.dumps({
                'is_available': True,
                'balance_infos': [{'currency': 'CNY', 'total_balance': bad,
                                   'granted_balance': '0', 'topped_up_balance': '0'}],
            }).encode()
            with patch('starcrossing.dispatch._balance_open', return_value=_FakeResponse(payload)):
                result = d.deepseek_balance('synthetic-key')
            self.assertEqual((result['status'], result['error_type']), ('UNKNOWN', 'UNKNOWN_SCHEMA'), bad)

        # Numeric non-finite/negative values are also rejected defensively.
        # json.loads accepts the NaN/Infinity constants, exercising the math.isfinite guard.
        for bad in ['NaN', 'Infinity', '-Infinity', '-1.0']:
            payload = ('{"is_available": true, "balance_infos": [{"currency": "CNY", '
                       '"total_balance": %s, "granted_balance": 0, "topped_up_balance": 0}]}' % bad).encode()
            with patch('starcrossing.dispatch._balance_open', return_value=_FakeResponse(payload)):
                result = d.deepseek_balance('synthetic-key')
            self.assertEqual((result['status'], result['error_type']), ('UNKNOWN', 'UNKNOWN_SCHEMA'), bad)

    def test_deepseek_balance_usd_currency_not_compared_to_cny_reserve(self):
        payload = json.dumps({
            'is_available': True,
            'balance_infos': [{'currency': 'USD', 'total_balance': '50.00',
                               'granted_balance': '0', 'topped_up_balance': '50.00'}],
        }).encode()
        with patch('starcrossing.dispatch._balance_open', return_value=_FakeResponse(payload)):
            result = d.deepseek_balance('synthetic-key')
        self.assertEqual(result['status'], 'SUCCESS')
        self.assertEqual(result['balance']['currency'], 'USD')
        advisory = d.deepseek_balance_advisory(self.config, result['balance'])
        self.assertEqual(advisory['available_balance'], 50.0)
        self.assertIsNone(advisory['below_min_reserve'])
