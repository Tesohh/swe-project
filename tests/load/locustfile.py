"""Load test of the full stack, through the caddy gateway. See README.md.

Env LOAD_SHAPE=spike replaces the web UI user count with a sudden ramp, as at the start of an event.
"""

import os

from locust import LoadTestShape, events

from lib import config, pool
from users import AuthBurst, GuestVoter, Host, Player, ScreenViewer  # noqa: F401

config.guard()


@events.test_start.add_listener
def create_pool(environment, **_kwargs) -> None:
    pool.setup()


@events.test_stop.add_listener
def remove_pool(environment, **_kwargs) -> None:
    pool.teardown()


if os.environ.get("LOAD_SHAPE") == "spike":
    BASE_USERS = int(os.environ.get("SPIKE_BASE_USERS", "10"))
    PEAK_USERS = int(os.environ.get("SPIKE_PEAK_USERS", "200"))
    BASE_SECONDS = int(os.environ.get("SPIKE_BASE_SECONDS", "30"))
    PEAK_SECONDS = int(os.environ.get("SPIKE_PEAK_SECONDS", "60"))
    RECOVER_SECONDS = int(os.environ.get("SPIKE_RECOVER_SECONDS", "60"))

    class Spike(LoadTestShape):
        """Calm start, a sudden jump to PEAK_USERS, then back to BASE_USERS to see the recovery."""

        def tick(self):
            run_time = self.get_run_time()
            if run_time < BASE_SECONDS:
                return BASE_USERS, BASE_USERS
            if run_time < BASE_SECONDS + PEAK_SECONDS:
                return PEAK_USERS, PEAK_USERS
            if run_time < BASE_SECONDS + PEAK_SECONDS + RECOVER_SECONDS:
                return BASE_USERS, PEAK_USERS
            return None
