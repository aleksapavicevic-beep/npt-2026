#!/usr/bin/env python3

"""Tests for EvaluationExecutor scheduling configuration."""

import unittest
from unittest.mock import patch

from cms import config
from cms.service.EvaluationService import EvaluationExecutor


class TestEvaluationExecutorBatchSize(unittest.TestCase):

    def setUp(self):
        self.executor = object.__new__(EvaluationExecutor)

    def test_default_is_worker_per_test(self):
        self.assertEqual(config.worker.max_operations_per_batch, 1)
        self.assertEqual(self.executor.max_operations_per_batch(), 1)

    def test_configurable_batch_size(self):
        with patch.object(config.worker, "max_operations_per_batch", 5):
            self.assertEqual(self.executor.max_operations_per_batch(), 5)

    def test_batch_size_is_clamped_to_valid_range(self):
        with patch.object(config.worker, "max_operations_per_batch", 0):
            self.assertEqual(self.executor.max_operations_per_batch(), 1)

        cap = EvaluationExecutor.MAX_OPERATIONS_PER_BATCH
        with patch.object(config.worker, "max_operations_per_batch", cap + 1):
            self.assertEqual(self.executor.max_operations_per_batch(), cap)


if __name__ == "__main__":
    unittest.main()
