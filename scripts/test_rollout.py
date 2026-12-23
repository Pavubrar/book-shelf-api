"""Offline checks only. No Azure writes or network calls."""
import json
from datetime import datetime, timezone
import os
import unittest
from unittest.mock import patch
import rollout as r

stable = 'api-migration--baseline'
candidate = 'api-migration--b501'
image = r.REPO + 'sha256:' + 'a' * 64


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.dict(os.environ, BUILD_BUILDID='501', IMAGE=image, STABLE=stable)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ('az', 'app', 'revision', 'weights', 'split', 'smoke', 'sample'):
            p = patch.object(r, name)
            setattr(self, name, p.start())
            self.addCleanup(p.stop)
        self.az.return_value = r.SUB
        self.app.return_value = {'properties': {'configuration': {'ingress': {'traffic': [{'revisionName':stable, 'weight':100}]}}}}
        self.revision.return_value = {'active': True, 'template': {'containers': [{'image': image}]}}
        self.weights.return_value = {stable:100}

    def test_candidate_is_checked_before_ten_percent(self):
        events = []
        self.smoke.side_effect = lambda name, **kw: events.append(('probe', name))
        self.split.side_effect = lambda weights: events.append(('route', weights))
        r.main('canary')
        self.assertEqual(events, [
            ('route', {stable:100}), ('probe', candidate),
            ('route', {stable:90,candidate:10}), ('probe', candidate)])
        self.assertEqual([call.args[0] for call in self.split.call_args_list],
                         [{stable:100},{stable:90,candidate:10}])
        self.sample.assert_called_once()
        self.smoke.assert_called_with(candidate, synthetic=True)

    def test_failed_smoke_leaves_stable_pinned(self):
        self.smoke.side_effect = RuntimeError('503')
        with self.assertRaises(RuntimeError):
            r.main('canary')
        self.split.assert_called_once_with({stable:100})

    def test_promotion_needs_expected_weights(self):
        with self.assertRaises(RuntimeError):
            r.main('promote')
        self.split.assert_not_called()

    def test_promote_then_verify(self):
        self.weights.return_value = {stable:90,candidate:10}
        r.main('promote')
        self.split.assert_called_once_with({candidate:100})
        self.assertEqual(self.smoke.call_count,2)

    def test_restore_after_failed_promotion(self):
        self.weights.return_value = {candidate:100}
        r.main('rollback')
        self.split.assert_called_once_with({stable:100})
        self.smoke.assert_called_with(stable)

    def test_foreign_release_blocks_rollback(self):
        self.weights.return_value = {'api-migration--another':100}
        with self.assertRaises(RuntimeError):
            r.main('rollback')
        self.split.assert_not_called()


    def test_insufficient_evidence_never_promotes(self):
        self.weights.return_value = {stable:90, candidate:10}
        self.sample.side_effect = RuntimeError('Insufficient')
        with self.assertRaisesRegex(RuntimeError, 'Insufficient'):
            r.main('promote')
        self.smoke.assert_called_once_with(candidate, synthetic=True)
        self.split.assert_not_called()

    def test_routing_change_during_wait_blocks_write(self):
        self.weights.side_effect = [{stable:90, candidate:10}, {stable:100}]
        with self.assertRaisesRegex(RuntimeError, 'Traffic changed'):
            r.main('promote')
        self.split.assert_not_called()


class MetricsTests(unittest.TestCase):
    since = datetime(2026, 12, 22, 3, 34, tzinfo=timezone.utc)

    def metrics(self, category, total):
        return {'value':[{'timeseries':[{'metadatavalues':[{'name':{'value':'statusCodeCategory'},'value':category}], 'data':[{'total': total, 'timeStamp': self.since.isoformat()}]}]}]}

    @patch('rollout.time.sleep')
    @patch('rollout.app', return_value={'id':'fake'})
    @patch('rollout.az')
    def test_metrics_gate(self, az, app, sleep):
        az.return_value = self.metrics('5xx',1)
        with self.assertRaisesRegex(RuntimeError,'5xx'):
            r.sample(candidate, self.since)
        az.return_value = {'value':[{'timeseries':[]}]}
        with self.assertRaisesRegex(RuntimeError,'Insufficient'):
            r.sample(candidate, self.since)
        az.return_value = self.metrics('2xx',3)
        r.sample(candidate, self.since)


    @patch('rollout.time.sleep')
    @patch('rollout.app', return_value={'id':'fake'})
    @patch('rollout.az')
    def test_delayed_metrics_recover(self, az, app, sleep):
        az.side_effect = [{'value':[{'timeseries':[]}]}, self.metrics('2xx',0),
                          self.metrics('2xx',2), self.metrics('2xx',3)]
        r.sample(candidate, self.since)
        self.assertEqual(az.call_count, 4)

    @patch('rollout.time.sleep')
    @patch('rollout.app', return_value={'id':'fake'})
    @patch('rollout.az')
    def test_two_repeated_successes_and_old_bucket_are_insufficient(self, az, app, sleep):
        az.return_value = self.metrics('2xx',2)
        az.return_value['value'][0]['timeseries'][0]['data'].append(
            {'total': 10, 'timeStamp': '2026-12-22T03:30:00Z'})
        with self.assertRaisesRegex(RuntimeError, 'Insufficient'):
            r.sample(candidate, self.since)
        self.assertEqual(az.call_count, 8)

    @patch('rollout.time.sleep')
    @patch('rollout.revision', return_value={'fqdn': candidate+'.internal.example.azurecontainerapps.io'})
    @patch('rollout.az')
    def test_private_synthetic_request_shape(self, az, revision, sleep):
        container = dict(name='check', command=['curl'], resources={}, image='curl')
        az.side_effect = [{'id':'job', 'properties':{'template':{'containers':[container]}}},
                          {'name':'probe'}, {'properties':{'status':'Succeeded'}}]
        r.smoke(candidate, synthetic=True)
        request = az.call_args_list[1].args
        args = json.loads(request[request.index('--body')+1])['containers'][0]['args']
        self.assertTrue(args[-1].startswith('https://'+revision.return_value['fqdn']+'/health?synthetic=[01-10]&probe='))
        self.assertIn('--fail-early', args)
        self.assertIn('2/s', args)
        self.assertIn('--fail', args[args.index('--next')+1:])


class ColdStartTests(unittest.TestCase):
    def setUp(self):
        self.info = dict(fqdn=candidate+'.internal.example.azurecontainerapps.io', runningState='ScaledToZero', replicas=0)
        self.job = {'properties':{'template':{'containers':[dict(name='check',command=['curl'])]}}}

    @patch('rollout.run_probe')
    def test_startup_has_own_job_then_full_checks(self, probe):
        with patch('rollout.revision', return_value=self.info), patch('rollout.az', return_value=self.job):
            r.smoke(candidate, synthetic=True)
        self.assertEqual(probe.call_count, 2)
        first, second = (c.args[-1] for c in probe.call_args_list)
        self.assertIn('/live?probe=', first[-1])
        self.assertEqual(sum(a.startswith('https://') for a in first), 1)
        self.assertIn('/health/db?probe=', ' '.join(second))
        self.assertIn('synthetic=[01-10]', second[-1])

    @patch('rollout.run_probe', side_effect=RuntimeError('cold failure'))
    def test_startup_failure_stops_verification(self, probe):
        with patch('rollout.revision', return_value=self.info), patch('rollout.az', return_value=self.job):
            with self.assertRaisesRegex(RuntimeError, 'cold failure'):
                r.smoke(candidate)
        probe.assert_called_once()


if __name__ == '__main__':
    unittest.main()
