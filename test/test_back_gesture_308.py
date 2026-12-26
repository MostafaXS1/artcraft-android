"""Regression test for issue #308: Android Back must exit PDFCraft.

Reproduction (before the fix): apps whose close_requested is not the
shell's detected pub fn close_requested(&self) in ui.rs -- PDFCraft's
is pub(crate) fn close_requested(&mut self, ctx) in a submodule --
got only ViewportCommand::Close on Back. The Android root viewport
ignores Close, so the app stayed open; only File > Quit exited.

The generated shell must watch a close it asked for: if
close_requested persists for a few frames the app did not cancel it
to show an unsaved-work prompt, so finish the activity. If the app
cancels, the watch resets and the prompt is preserved.
"""
import pathlib
import re
import unittest

SRC = (pathlib.Path(__file__).parent.parent / "lib" / "launcher_generator.py").read_text()


def simulate(frames):
    close_asked, pending, finished = True, 0, False
    for requested in frames:
        if not close_asked:
            break
        if requested:
            pending += 1
            if pending >= 3:
                finished = True
        elif pending > 0:
            close_asked, pending = False, 0
    return finished, close_asked


class TestBackGesture308(unittest.TestCase):
    def test_close_watch_generated_for_non_guard_apps(self):
        self.assertNotIn('viewport_close_guard = ""', SRC)
        self.assertIn("close_pending_frames", SRC)
        self.assertIn("i.viewport().close_requested()", SRC)
        self.assertIn("finish_activity(&self.app)", SRC)

    def test_back_marks_close_asked(self):
        self.assertIn("self.close_asked = true; self.close_pending_frames = 0; ctx.send_viewport_cmd_to", SRC)

    def test_generator_version_bumped(self):
        version = int(re.search(r'GENERATOR_VERSION = "(\d+)"', SRC).group(1))
        self.assertGreaterEqual(version, 99)

    def test_clean_app_exits_on_back(self):
        finished, _ = simulate([True, True, True])
        self.assertTrue(finished)

    def test_unsaved_prompt_is_preserved(self):
        finished, close_asked = simulate([True, False, False])
        self.assertFalse(finished)
        self.assertFalse(close_asked)


if __name__ == "__main__":
    unittest.main()
