"""A short task, such as the evaluator's 600 s smoke test, still gets a turn."""
import unittest

import flow


class _Session:
  def __init__(self, left):
    self.left = left

  def time_left(self):
    return self.left


class ShareTest(unittest.TestCase):
  def share(self, left, part):
    f = flow.Flow.__new__(flow.Flow)
    f.session = _Session(left)
    return f.share(part)

  def test_smoke_length_task_can_start(self):
    # serve.py does not start a turn with under 60 s of budget
    for part in (0.1, 0.5, 0.7, 0.9):
      self.assertGreaterEqual(self.share(599, part), 90)
    self.assertGreater(self.share(599, 0.7), 300)

  def test_long_task_keeps_the_reserve(self):
    left = 6 * 3600
    self.assertLessEqual(self.share(left, 1.0), left - flow.RESERVE_SEC / 3)
    self.assertEqual(self.share(left, 0.5), left * 0.5)

  def test_no_deadline(self):
    self.assertIsNone(self.share(None, 0.5))


if __name__ == "__main__":
  unittest.main()
