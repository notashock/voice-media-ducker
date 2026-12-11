"""Unit tests for capture restart, device hot-swap and backoff."""

from src.capture_supervisor import CaptureSupervisor


class FakeCapture:
    def __init__(self):
        self.running = False
        self.stalled = False
        self.fail_starts = 0
        self.starts = 0
        self.stops = 0

    def start(self):
        if self.fail_starts > 0:
            self.fail_starts -= 1
            raise OSError("device busy")
        self.starts += 1
        self.running = True
        self.stalled = False

    def stop(self):
        self.stops += 1
        self.running = False

    def is_stalled(self, stall_sec):
        return self.stalled


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def make(capture=None):
    clock = Clock()
    cap = capture or FakeCapture()
    sup = CaptureSupervisor(cap, min_backoff_sec=1, max_backoff_sec=8, check_interval_sec=0, clock=clock)
    return sup, cap, clock


def test_start_and_stop():
    sup, cap, _ = make()
    assert sup.request_start() is True
    assert cap.starts == 1
    sup.stop()
    assert sup.tick() is False and cap.running is False
    assert cap.starts == 1  # not restarted while not wanted


def test_failed_start_retries_with_exponential_backoff():
    sup, cap, clock = make()
    cap.fail_starts = 3
    assert sup.request_start() is False       # fail 1 -> wait 1 s
    clock.t += 0.5
    assert sup.tick() is False and cap.fail_starts == 2  # too early, no attempt
    clock.t += 0.6
    assert sup.tick() is False                # fail 2 -> wait 2 s
    clock.t += 2.1
    assert sup.tick() is False                # fail 3 -> wait 4 s
    clock.t += 4.1
    assert sup.tick() is True and cap.starts == 1


def test_backoff_is_capped():
    sup, cap, clock = make()
    cap.fail_starts = 100
    sup.request_start()
    for _ in range(10):
        clock.t += 100
        sup.tick()
    assert sup._backoff == 8


def test_stalled_capture_is_restarted():
    sup, cap, _ = make()
    sup.request_start()
    cap.stalled = True
    assert sup.tick() is True
    assert cap.stops == 1 and cap.starts == 2 and sup.restart_count == 1


def test_default_device_change_restarts_capture():
    sup, cap, _ = make()
    sup.update_devices(("speakers", "mic"))
    sup.request_start()
    sup.update_devices(("speakers", "mic"))
    sup.tick()
    assert cap.starts == 1

    sup.update_devices(("headphones", "mic"))
    sup.tick()
    assert cap.starts == 2
    sup.tick()
    assert cap.starts == 2  # new device recorded as current, no restart loop


def test_unknown_devices_do_not_trigger_restart():
    sup, cap, _ = make()
    sup.update_devices(("speakers", "mic"))
    sup.request_start()
    sup.update_devices((None, None))  # poll failed
    sup.tick()
    assert cap.starts == 1
