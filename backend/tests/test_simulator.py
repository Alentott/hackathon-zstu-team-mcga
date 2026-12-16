import unittest

from app.services.simulator import simulate


class SimulatorTests(unittest.TestCase):
    def test_structured_simulator(self):
        for kind, put, read, remove, first in (
            ("stack", "push", "peek", "pop", 7),
            ("queue", "enqueue", "front", "dequeue", 4),
        ):
            result = simulate(kind, [{"op": put, "value": i} for i in (4, 7)]
                              + [{"op": read}, {"op": read}, {"op": remove}])
            self.assertEqual([step["returned"] for step in result], [None, None, first, first, first])
            self.assertEqual(result[-1]["before"], [4, 7])
            self.assertEqual(result[-1]["after"], [11 - first])
            self.assertEqual(result[0]["before"], [])

    def test_invalid_sequences(self):
        for ops in ([], [{"op": "pop"}], [{"op": "peek"}], [{"op": "enqueue", "value": 1}],
                    [{"op": "push", "value": True}], [{"op": "push", "value": "2"}],
                    [{"op": "push", "value": 1}] * 31, [{"op": "push", "extra": 1, "value": 5}]):
            with self.assertRaises(ValueError):
                simulate("stack", ops)
        with self.assertRaises(ValueError):
            simulate("unknown", [{"op": "push", "value": 1}])
