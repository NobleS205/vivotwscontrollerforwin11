"""
Stage 2 regression: DriverBridge end-to-end against a real upstream driver
(FbDriverHuaweiGenericFixture) with a stateful fake peer.

Proves (without a real Bluetooth device):
  * generic 属性遮蔽修复（openfreebuds.driver.generic.spp 可导入）
  * bridge connect → state poll → set_property(上游 handler 写 ACK) → stop
  * 上游 handler 的写-ACK 语义（send_package 等待应答）被正确满足

Run: python tests/bridge_integration.py
"""

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "huawei", "vendor"))

from openfreebuds.driver.huawei.driver.debug import FbDriverHuaweiGenericFixture  # noqa: E402
from openfreebuds.driver.huawei.handler import (  # noqa: E402
    OfbHuaweiBatteryHandler,
    OfbHuaweiLowLatencyPreferenceHandler,
)
from openfreebuds.driver.huawei.package import HuaweiSppPackage  # noqa: E402
from openfreebuds.driver.huawei.constants import CMD_LOW_LATENCY  # noqa: E402
from openfreebuds.driver.constants import DEVICE_TO_DRIVER_MAP  # noqa: E402

GET_BATTERY_RQ = bytes.fromhex("5a0009000108010002000300fbb9")
GET_BATTERY_RESP = bytes.fromhex("5a0014000108010140020310203003030001000402140a1461")
LL_READ_RQ = HuaweiSppPackage.read_rq(CMD_LOW_LATENCY, [2]).to_bytes()


class MappedFixture(FbDriverHuaweiGenericFixture):
    """Stateful fake peer: tracks low_latency writes and ACKs them."""

    def __init__(self, address):
        self.ll_value = 1
        model = {GET_BATTERY_RQ: [GET_BATTERY_RESP], LL_READ_RQ: []}
        super().__init__(
            handlers=[OfbHuaweiBatteryHandler(), OfbHuaweiLowLatencyPreferenceHandler()],
            package_response_model=model,
        )

    async def _send_nowait(self, pkg):
        rx = pkg.to_bytes()
        self.package_log.append(("send", rx))
        if pkg.command_id == CMD_LOW_LATENCY and 1 in pkg.parameters:
            self.ll_value = 1 if pkg.parameters[1] == b"\x01" else 0
            ack = HuaweiSppPackage(CMD_LOW_LATENCY, [(1, pkg.parameters[1])]).to_bytes()
            await self._handle_raw_pkg(ack)
            return
        if rx == LL_READ_RQ:
            resp = HuaweiSppPackage(
                CMD_LOW_LATENCY,
                [(2, b"\x01" if self.ll_value else b"\x00")],
            ).to_bytes()
            await self._handle_raw_pkg(resp)
        elif rx in self.package_response_model:
            for tx in self.package_response_model[rx]:
                await self._handle_raw_pkg(tx)


def main():
    DEVICE_TO_DRIVER_MAP["Fixture Earbuds"] = MappedFixture
    import huawei.bridge as bridge_mod

    events = []
    bridge = bridge_mod.DriverBridge(
        "Fixture Earbuds", "AA:BB:CC:DD:EE:FF",
        on_event=lambda k, v: events.append((k, v)),
        poll_interval=0.3,
    )
    bridge.start()
    time.sleep(1.5)

    conn = [e for e in events if e[0] == "connected"]
    state = [e for e in events if e[0] == "state"]
    assert conn and conn[0][1] is True, "bridge should connect"
    assert state, "bridge should emit state"
    assert state[-1][1]["battery"]["left"] == 16, "battery should parse"
    assert state[-1][1]["low_latency"] == "true", "initial low_latency on"

    done = []
    bridge.set_property("config", "low_latency", "false",
                        done=lambda exc: done.append(exc))
    time.sleep(2.5)  # handler sleeps 1s then re-reads
    assert done == [None], f"set_property should succeed, got {done}"
    state2 = [e for e in events if e[0] == "state"]
    assert state2[-1][1]["low_latency"] == "false", "low_latency should flip"

    bridge.stop()
    time.sleep(0.5)
    conn2 = [e for e in events if e[0] == "connected"]
    assert conn2[-1][1] is False, "bridge should disconnect on stop"

    print("BRIDGE INTEGRATION OK (connect + poll + set_property + stop)")


if __name__ == "__main__":
    main()
