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
    os.chdir(HERE.parent)
    watch = threading.Timer(MINUTES*60, late)
    watch.daemon = True
    watch.start()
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
