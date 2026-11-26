"""研究度量的最小自检；不验证真实针织或恒强兼容性。"""
import tempfile
import unittest
from pathlib import Path

import numpy as np
import run as spike


class SpikeTests(unittest.TestCase):
    def test_known_grid_recovers_clean_labels(self):
        truth = spike.pattern()
        samples = spike.cells(spike.render(truth))
        np.testing.assert_array_equal(spike.nearest(samples, spike.PALETTE), truth)
        np.testing.assert_array_equal(spike.quantize(samples), truth)

    def test_metrics_detect_a_missing_rare_detail(self):
        truth = np.array([[0, 0], [1, 2]])
        predicted = np.array([[0, 0], [1, 0]])
        score = spike.scores(truth, predicted)
        self.assertEqual(score['wrong_cells'], 1)
        self.assertEqual(score['cell_accuracy'], 0.75)
        self.assertEqual(score['detail_recall'], 0)
        self.assertAlmostEqual(score['macro_iou'], (2/3+1+0)/3)

    def test_palette_round_trip_preserves_visuals_not_ids(self):
        with tempfile.TemporaryDirectory() as folder:
            result = spike.save_index_demo(Path(folder), spike.pattern())
        self.assertTrue(result['same_rgb'])
        self.assertFalse(result['same_indices'])
        self.assertFalse(result['hengqiang_verified'])

    def test_seed_reproducibility_and_no_input_mutation(self):
        source = spike.render(spike.pattern())
        before = source.copy()
        a = spike.perturb(source, 'isolated_cell_noise', np.random.default_rng(7))
        b = spike.perturb(source, 'isolated_cell_noise', np.random.default_rng(7))
        np.testing.assert_array_equal(a, b)
        np.testing.assert_array_equal(source, before)
        with self.assertRaises(ValueError):
            spike.cells(source[:20])


if __name__ == '__main__':
    unittest.main()
