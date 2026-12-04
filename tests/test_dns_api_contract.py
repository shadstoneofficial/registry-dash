"""Execute the actual API entry point with isolated auth/provider fixtures.

No real config, credentials, registry or network is loaded. Requires PHP CLI.
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

API = Path(__file__).resolve().parents[1] / 'api.php'
BOOTSTRAP = '''<?php
$throughDashboard = false;
$user = 'synthetic-user';
function userCanAccessZone($zone, $user) { return getenv('ALLOW_ZONE') === '1'; }
function dataForRecord($id) { return ['type' => 'MX']; }
function api($data) {
    file_put_contents('provider-call.json', json_encode($data));
    return json_decode(getenv('PROVIDER_RESPONSE'), true);
}
'''


class DnsApiContract(unittest.TestCase):
    def call(self, payload, provider, allowed=True):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / 'etc').mkdir()
            (root / 'etc/includes.php').write_text(BOOTSTRAP)
            runner = root / 'run.php'
            runner.write_text('<?php $_GET=json_decode($argv[1],true); require $argv[2];')
            env = {**os.environ, 'ALLOW_ZONE': '1' if allowed else '0',
                   'PROVIDER_RESPONSE': json.dumps(provider)}
            result = subprocess.run(['php', '-d', 'display_errors=0', str(runner),
                                     json.dumps(payload), str(API)], cwd=work, env=env,
                                    text=True, capture_output=True, check=True)
            output = json.loads(result.stdout)
            call = root / 'provider-call.json'
            return output, json.loads(call.read_text()) if call.exists() else None

    def test_empty_zone_is_explicit_list(self):
        output, call = self.call({'action': 'getRecords', 'zone': 'synthetic'}, [])
        self.assertEqual(output, {'success': True, 'data': []})
        self.assertEqual(call['action'], 'getRecords')

    def test_mutual_false_is_empty_zone(self):
        # Mutual's sql() returns false when the records query has no rows.
        output, _ = self.call({'action': 'getRecords', 'zone': 'synthetic'}, False)
        self.assertEqual(output, {'success': True, 'data': []})

    def test_records_are_preserved(self):
        records = [{'type': 'MX', 'name': '@', 'content': 'mail.example.invalid', 'prio': 0}]
        output, _ = self.call({'action': 'getRecords', 'zone': 'synthetic'}, records)
        self.assertEqual(output, {'success': True, 'data': records})

    def test_upstream_failures_are_not_empty_success(self):
        for value in (None, 'invalid', 0, True, {'success': False}, {'error': 'failed'}):
            with self.subTest(provider=value):
                output, _ = self.call({'action': 'getRecords', 'zone': 'synthetic'}, value)
                self.assertFalse(output['success'])
                self.assertEqual(output['error'], 'backend_dns_read_failed')
                self.assertNotIn('data', output)

    def test_denied_zone_never_calls_provider(self):
        for action in ('getRecords', 'updateRecord'):
            output, call = self.call({'action': action, 'zone': 'synthetic',
                                      'record': 'mx', 'column': 'prio', 'value': 0}, [], False)
            self.assertFalse(output['success'])
            self.assertIsNone(call)

    def test_zero_priority_reaches_provider(self):
        for value in (0, '0', 10):
            with self.subTest(priority=value):
                output, call = self.call({'action': 'updateRecord', 'zone': 'synthetic',
                                          'record': 'mx', 'column': 'prio', 'value': value},
                                         {'value': value})
                self.assertTrue(output['success'])
                self.assertEqual(call['value'], str(value))

    def test_zero_ttl_is_still_rejected(self):
        for value in (0, "0"):
            with self.subTest(ttl=value):
                output, call = self.call({"action": "updateRecord", "zone": "synthetic",
                                          "record": "mx", "column": "ttl", "value": value},
                                         {"value": value})
                self.assertFalse(output["success"])
                self.assertIsNone(call)

    def test_missing_or_invalid_priority_never_calls_provider(self):
        for value in ('', None, 'not-a-priority'):
            with self.subTest(priority=value):
                output, call = self.call({'action': 'updateRecord', 'zone': 'synthetic',
                                          'record': 'mx', 'column': 'prio', 'value': value},
                                         {'value': value})
                self.assertFalse(output['success'])
                self.assertIsNone(call)


if __name__ == '__main__':
    unittest.main()
