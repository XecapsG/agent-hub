"""The time of the story. The server and the page both take it from here."""
import time

real = time.time
offset, still = 0.0, None


def now():
    return still if still is not None else real()+offset


def install(at=None, freeze=False):
    """Start the clock at this moment. From here on `time.time()` is the time of the story everywhere in this process.
    Waiting (time.monotonic, time.sleep) is not touched, so the story goes on also while the clock stands still."""
    global offset, still
    start = real() if at is None else at
    offset, still = start-real(), start if freeze else None
    time.time = now


def morning():
    """The last Tuesday at 10:24, today included. The chats and the pictures of the story name weekdays."""
    today = time.localtime(real())
    return time.mktime((today[0], today[1], today[2]-(today[6]-1) % 7, 10, 24, 0, 0, 0, -1))
