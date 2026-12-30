"""Run some of the tests and say in annotations of GitHub what failed: python3 tests/annotate.py demo login

GitHub shows no more than ten errors of a step, so the last one names all that are left. A test that never ends is reported too.
https://docs.github.com/actions/reference/workflow-commands-for-github-actions
"""
import os
from pathlib import Path
import sys
import threading
import traceback
import unittest

HERE = Path(__file__).resolve().parent
GROUPS = {
    "night": "night overnight cloud data second_copy storage disk_full picture_files quota_end".split(),
    "accounts_setup": "accounts setup_setup2 workspaces_setup".split(),
    "chat_seats": "week asks_decisions asks_seat2 bridge_public chat seat_and_page uploads_seat2 new_session programs notes seal switch_matrix search".split(),
    "desk_hooks": "desk_desk desk_public stop_model hook controller_terminal terminal_seat2 crash efforts".split(),
    "reports": "travel brief health_brief2 morning_dates morning_gateway overview_crew task_thread reports_dates usage_usage use_by groups".split(),
    "page_views": "order page_links pending_forms weak_line device_clock webview drafts language_language layout layout_bar layout_cards mobile page page_counts page_crew page_page pages polling ultra_a11y".split(),
    "projects_check": "android hub load_usage projects projects_git server_edges repairs self_check server_cases cli_speed".split(),
    "linux_seats": "shifts stand_in stand_in_closed stand_in_seat2 temporary".split(),
}
MINUTES, SHOWN, LINES = 12, 9, 40


def tell(kind, title, text):
    def plain(value, more=()):
        for sign, code in (("%", "%25"), ("\r", "%0D"), ("\n", "%0A"), *more):
            value = value.replace(sign, code)
        return value
    print(f"\n::{kind} title={plain(title, ((':', '%3A'), (',', '%2C')))}::{plain(text)}", flush=True)


class Result(unittest.TextTestResult):
    now = None

    def startTest(self, test):
        Result.now = test
        super().startTest(test)


def late():
    """Where every thread stands when the time is over."""
    names = {thread.ident: thread.name for thread in threading.enumerate()}
    places = [names.get(ident, "?")+"\n"+"".join(traceback.format_stack(frame)[-6:]) for ident, frame in sys._current_frames().items() if ident != threading.get_ident()]
    tell("error", f"never ends: {Result.now}", "\n".join(places))
    os._exit(1)


def main(names):
    sys.path[:0] = [str(HERE.parent), str(HERE)]
    if sys.platform == "win32" and os.name != "nt" and "HOME" in os.environ:  # Under like_windows.py. There a terminal has only this one.
        os.environ["USERPROFILE"] = os.environ.pop("HOME")
    os.chdir(HERE.parent)
    watch = threading.Timer(MINUTES*60, late)
    watch.daemon = True
    watch.start()
    names = [name for group in names for name in GROUPS.get(group, [group])]
    # The Android build tools and their tests are private. Only the host tree has them.
    if "android" in names and not (HERE/"test_android.py").exists():
        tell("notice", "Android", "The public copy has no Android client or build tests.")
        names.remove("android")
    suite = unittest.TestSuite(unittest.defaultTestLoader.discover(str(HERE), f"test_{name}.py", str(HERE)) for name in names)
    result = unittest.TextTestRunner(verbosity=2, resultclass=Result).run(suite)
    wrong = [(test.id(), text) for test, text in result.errors+result.failures]+[(test.id(), "passed, but was expected to fail") for test in result.unexpectedSuccesses]
    for name, text in wrong[:SHOWN]:
        tell("error", name, "\n".join(text.strip().splitlines()[-LINES:]))
    if wrong[SHOWN:]:
        tell("error", f"{len(wrong)-SHOWN} more", "\n".join(f"{name}: {text.strip().splitlines()[-1][:200]}" for name, text in wrong[SHOWN:]))
    skipped = "".join(f"\n{test.id()}: {why}" for test, why in result.skipped)
    tell("notice", " ".join(names), f"{sys.version.split()[0]} on {sys.platform}: {result.testsRun} tests, {len(wrong)} failed, {len(result.skipped)} left out{skipped}")
    return 1 if wrong or not result.testsRun else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
