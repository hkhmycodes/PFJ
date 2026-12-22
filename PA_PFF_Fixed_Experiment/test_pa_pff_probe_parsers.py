#!/usr/bin/env python3
"""Small offline tests for the fixed ping command and OVS group-stat parsers."""
import importlib.util
import sys
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNNER = HERE / "plane_aware_spf_pff_mininet.py"

# The project-specific plane_aware_spf.py is intentionally not needed by these
# two parser/helper tests, so provide a stub only for importing the runner.
sys.modules.setdefault("plane_aware_spf", types.ModuleType("plane_aware_spf"))
spec = importlib.util.spec_from_file_location("pa_runner", str(RUNNER))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_integer_ping_deadline_and_c_locale():
    command, env, deadline = module.build_failure_ping_probe(
        "10.0.0.14", 0.05, 2.0, 5.0, 2.0
    )
    w_index = command.index("-w")
    assert command[w_index + 1] == str(deadline)
    assert command[w_index + 1].isdigit()
    assert env["LC_ALL"] == "C"
    assert env["LANG"] == "C"
    assert deadline == 14


def test_ping_summary_and_epoch_timestamps():
    sample = """PING 10.0.0.14 (10.0.0.14) 56(84) bytes of data.
[1766384000.100000] 64 bytes from 10.0.0.14: icmp_seq=1 ttl=64 time=0.050 ms
[1766384000.150000] 64 bytes from 10.0.0.14: icmp_seq=2 ttl=64 time=0.040 ms
--- 10.0.0.14 ping statistics ---
20 packets transmitted, 18 received, 10% packet loss, time 1000ms
"""
    result = module.parse_ping_output(sample)
    assert result["sent"] == 20
    assert result["received"] == 18
    assert result["loss_pct"] == 10.0
    assert len(result["timestamps"]) == 2


def test_group_bucket_stats():
    sample = """OFPST_GROUP reply (OF1.3):
 group_id=700018,duration=1.234s,ref_count=1,packet_count=42,byte_count=3528,bucket0:packet_count=10,byte_count=840,bucket1:packet_count=32,byte_count=2688
"""
    result = module.parse_ovs_group_stats(sample, 700018)
    assert result["found"] is True
    assert result["packet_count"] == 42
    assert result["buckets"][0]["packet_count"] == 10
    assert result["buckets"][1]["packet_count"] == 32


if __name__ == "__main__":
    test_integer_ping_deadline_and_c_locale()
    test_ping_summary_and_epoch_timestamps()
    test_group_bucket_stats()
    print("PA-PFF probe/parser tests passed.")
