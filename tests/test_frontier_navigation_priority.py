"""Frontier planning arbitration tests; no ROS installation or motion required."""
import ast
from pathlib import Path
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock

SOURCE = Path(__file__).resolve().parents[1] / "ops/nav2/frontier_detector.py"
# Load the real methods without importing ROS dependencies.
tree = ast.parse(SOURCE.read_text())
node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "FrontierDetector")
methods = {
    "on_navigation_status", "discard_interrupted_preview", "start_planning_preview",
    "plan_next", "on_plan_accepted", "on_plan_result", "finish_batch",
    "start_exploration", "send_navigation",
}
node.bases = []
node.body = [n for n in node.body if isinstance(n, ast.FunctionDef) and n.name in methods]
GoalStatus = SimpleNamespace(STATUS_ACCEPTED=1, STATUS_EXECUTING=2,
                             STATUS_CANCELING=3, STATUS_SUCCEEDED=4,
                             STATUS_CANCELED=5, STATUS_ABORTED=6)
scope = {"time": time, "GoalStatus": GoalStatus}
exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])),
             str(SOURCE), "exec"), scope)
FrontierDetector = scope["FrontierDetector"]


class TestFrontierPriority(unittest.TestCase):
    def setUp(self):
        self.detector = d = FrontierDetector()
        d._nav2_busy = False
        d._preview_interrupted = False
        d._planning = False
        d._navigation_pending = False
        d._navigation_handle = None
        d._active_goal = None
        d._next_batch = 0.0
        d._mode = "idle"
        d._candidates = [object(), object()]
        d._candidate_index = 0
        d._evaluated = []
        d._best = object()
        d._plan_client = Mock()
        d.get_logger = Mock()

    def status(self, *states):
        self.detector.on_navigation_status(SimpleNamespace(
            status_list=[SimpleNamespace(status=s) for s in states]))

    def test_any_nonterminal_goal_blocks_new_preview(self):
        d = self.detector
        for active in (1, 2, 3):
            self.status(4, active, 6)
            self.assertTrue(d._nav2_busy)
            # Would access map and ROS objects if guard were missing.
            d.start_planning_preview(None, None)
        d._plan_client.send_goal_async.assert_not_called()

    def test_terminal_status_restores_eligibility(self):
        self.status(2)
        self.status(4, 5, 6)
        self.assertFalse(self.detector._nav2_busy)
        self.status()
        self.assertFalse(self.detector._nav2_busy)

    def test_inflight_result_is_discarded_even_after_navigation_ends(self):
        d = self.detector
        d._planning = True
        d._active_goal = Mock()
        self.status(2)
        self.assertTrue(d._preview_interrupted)
        self.assertTrue(d._planning)
        self.status(6)
        future = Mock()
        d.on_plan_result(future)
        future.result.assert_not_called()
        self.assertIsNone(d._active_goal)
        self.assertFalse(d._planning)
        self.assertFalse(d._preview_interrupted)
        self.assertIsNone(d._best)
        d._plan_client.send_goal_async.assert_not_called()

    def test_pending_ack_is_drained_without_canceling_shared_planner(self):
        d = self.detector
        d._planning = True
        self.status(1)
        handle = Mock(accepted=True)
        future = Mock()
        future.result.return_value = handle
        d.on_plan_accepted(future)
        handle.cancel_goal_async.assert_not_called()
        handle.get_result_async.assert_called_once()
        self.assertTrue(d._planning)
        d.on_plan_result(Mock())
        self.assertFalse(d._planning)
        d._plan_client.send_goal_async.assert_not_called()

    def test_rejected_ack_stops_interrupted_batch(self):
        d = self.detector
        d._planning = True
        self.status(2)
        future = Mock()
        future.result.return_value = SimpleNamespace(accepted=False)
        d.on_plan_accepted(future)
        self.assertFalse(d._planning)
        self.assertIsNone(d._best)
        d._plan_client.send_goal_async.assert_not_called()

    def test_cannot_start_exploration_while_external_goal_active(self):
        self.status(2)
        response = self.detector.start_exploration(None, SimpleNamespace())
        self.assertFalse(response.success)
        self.assertEqual(self.detector._mode, "idle")

    def test_interrupted_batch_cannot_dispatch_exploration_goal(self):
        d = self.detector
        d._mode = "exploring"
        d._planning = True
        self.status(2)
        d.send_navigation()  # Guard must return before using the stale best.
        self.status(4)
        d.send_navigation = Mock()
        d.finish_batch()
        d.send_navigation.assert_not_called()
        self.assertIsNone(d._best)


if __name__ == "__main__":
    unittest.main()
