"""Offline checks only. No Azure writes or network calls."""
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
        self.smoke.side_effect = lambda name: events.append(('probe', name))
        self.split.side_effect = lambda weights: events.append(('route', weights))
        r.main('canary')
        self.assertEqual(events, [
            ('route', {stable:100}), ('probe', candidate),
            ('route', {stable:90,candidate:10}), ('probe', candidate)])
        self.assertEqual([call.args[0] for call in self.split.call_args_list],
                         [{stable:100},{stable:90,candidate:10}])
        self.sample.assert_called_once_with(candidate)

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


class MetricsTests(unittest.TestCase):
    def metrics(self, category, total):
        return {'value':[{'timeseries':[{'metadatavalues':[{'name':{'value':'statusCodeCategory'},'value':category}], 'data':[{'total': total}]}]}]}

    @patch('rollout.time.sleep')
    @patch('rollout.app', return_value={'id':'fake'})
    @patch('rollout.az')
    def test_metrics_gate(self, az, app, sleep):
        az.return_value = self.metrics('5xx',1)
        with self.assertRaisesRegex(RuntimeError,'5xx'):
            r.sample(candidate)
        az.return_value = {'value':[{'timeseries':[]}]}
        with self.assertRaisesRegex(RuntimeError,'Insufficient'):
            r.sample(candidate)
        az.return_value = self.metrics('2xx',3)
        r.sample(candidate)


if __name__ == '__main__':
    unittest.main()
