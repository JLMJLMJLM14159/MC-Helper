import unittest

from helpers import relay  # noqa: F401
import tasks


class TaskTests(unittest.TestCase):
    def test_lifecycle(self):
        self.assertTrue(tasks.start("Installing Sodium…", 1))
        self.assertFalse(tasks.start("Other", 1), "only one content task at a time")
        tasks.step("Installing Fabric API…", 2, 3)
        self.assertEqual({k: tasks.TASK[k] for k in ("active", "label", "done", "total")},
                         {"active": True, "label": "Installing Fabric API…", "done": 2, "total": 3})
        tasks.finish("boom")
        self.assertEqual((tasks.TASK["active"], tasks.TASK["error"]), (False, "boom"))
        self.assertTrue(tasks.start("again", 1))
        self.assertIsNone(tasks.TASK["error"])
        tasks.finish()


if __name__ == "__main__":
    unittest.main()
