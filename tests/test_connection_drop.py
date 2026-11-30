"""A dropped iPhone connection (seen over Wi-Fi) becomes a clear message, never "No response returned"."""
import asyncio

import pytest

from phoneharbor import device
from phoneharbor.errors import UserFacingError


def test_spurious_cancel_counts_as_a_dropped_connection():
    async def broken_link():
        raise asyncio.CancelledError()  # what pymobiledevice3's reconnect raised on a dead Wi-Fi link

    async def main():
        with pytest.raises(UserFacingError, match="connection to the iPhone dropped"):
            await device.answer(broken_link(), 5)

    asyncio.run(main())


def test_a_real_stop_is_not_swallowed():
    async def slow():
        await asyncio.sleep(10)

    async def main():
        task = asyncio.create_task(device.answer(slow(), 30))
        await asyncio.sleep(0.05)
        task.cancel()  # PhoneExport itself stops the work: this must stay a cancellation
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(main())


def test_info_reconnects_once_then_explains():
    class Flaky(device.DeviceManager):
        calls = 0

        async def _info(self, udid):
            Flaky.calls += 1
            raise asyncio.CancelledError()

        async def forget(self, udid):
            pass

    with pytest.raises(UserFacingError, match="Plug it in with a cable"):
        asyncio.run(Flaky().info("X"))
    assert Flaky.calls == 2  # one fresh try after the drop
