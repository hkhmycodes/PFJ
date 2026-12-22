#!/usr/bin/env python3

"""Mininet/OVS evaluation of Plane-Aware SPF + Potential Fast Failover (failure-probe diagnostics revision).

Place this file and plane_aware_spf.py beside the existing project files:

  adaptive_mppr.py

  mppr_mininet_experiment_la_spf.py

  potential_ff_mininet.py

The runner preserves the existing PFJ generator, hotspot traffic matrix, and

current algorithm baselines. It adds PA-SPF plus two backup variants:

  * plane_aware_spf          : ingress-assigned all-equal-cost SPF path, no FF;

  * plane_aware_spf_pff_plane: one-transition FF to a strict alternate-plane SPF suffix;

  * plane_aware_spf_pff      : one-transition FF to an SPF suffix in residual G-e.

The failure test uses continuous ICMP only (no concurrent iperf3) to avoid the

iperf3 server-busy/measurement contamination found in the previous PFF run.

"""

from __future__ import annotations

import argparse

import csv

import json

import math

import os

import platform

import random

import re

import signal

import statistics

import subprocess

import sys

import time

from collections import defaultdict

from pathlib import Path

from typing import Dict, List, Mapping, Optional, Sequence, Tuple

import networkx as nx

import plane_aware_spf as pa

DEFAULT_PAIRS = [(9, 11), (15, 0), (27, 12), (8, 16), (10, 2), (18, 13)]

PA_VLAN_BASE = 1000

PA_BACKUP_VLAN_BASE = 2000

PA_GROUP_BASE = 700000

def write_csv(path: Path, rows: Sequence[dict]) -> None:

    if not rows:

        return

    fields = []

    for row in rows:

        for key in row:

            if key not in fields:

                fields.append(key)

    with path.open("w", newline="", encoding="utf-8") as f:

        writer = csv.DictWriter(f, fieldnames=fields)

        writer.writeheader()

        writer.writerows(rows)

def load_pairs(path: Optional[str], n: int) -> List[Tuple[int, int]]:

    if not path:

        pairs = list(DEFAULT_PAIRS)

    else:

        with open(path, newline="", encoding="utf-8") as f:

            pairs = [(int(r["src"]), int(r["dst"])) for r in csv.DictReader(f)]

    used = set()

    for s, t in pairs:

        if s == t or not (0 <= s < n and 0 <= t < n):

            raise ValueError("Invalid traffic pair %s->%s" % (s, t))

        if s in used or t in used:

            raise ValueError("Traffic pairs must be node-disjoint")

        used.update((s, t))

    return pairs

def build_directions(

    graph: nx.Graph, planes: Sequence[nx.Graph], assignments: Sequence[dict]

) -> List[dict]:

    directions = []

    for idx, row in enumerate(assignments):

        fwd = {

            "direction_id": 2 * idx,

            "flow_index": idx,

            "src": int(row["src"]),

            "dst": int(row["dst"]),

            "mode": row["mode"],

            "path": list(row["path"]),

            "hops": int(row["hops"]),

            "stretch": float(row["stretch"]),

        }

        rev = {

            "direction_id": 2 * idx + 1,

            "flow_index": idx,

            "src": int(row["dst"]),

            "dst": int(row["src"]),

            "mode": row["mode"],

            "path": list(reversed(row["path"])),

            "hops": int(row["hops"]),

            "stretch": float(row["stretch"]),

        }

        scope = graph if row["mode"] == "union" else planes[int(row["mode"])]

        for direction in (fwd, rev):

            if not all(scope.has_edge(a, b) for a, b in zip(direction["path"], direction["path"][1:])):

                raise AssertionError("A selected path escaped its SPF scope")

        directions.extend([fwd, rev])

    return directions

def route_backup_plan(

    graph: nx.Graph, planes: Sequence[nx.Graph], owner: Mapping[Tuple[int, int], int],

    direction: Mapping[str, object],

) -> List[dict]:

    """Build one backup state per primary hop and alternate plane."""

    path = list(direction["path"])

    dst = int(direction["dst"])

    rows = []

    for hop_idx, (v, u) in enumerate(zip(path, path[1:])):

        fail_edge = pa.norm_edge(v, u)

        alternatives = pa.backup_options_for_primary_edge(

            planes, owner, v, dst, fail_edge, path[:hop_idx]

        )

        for alt in alternatives:

            backup_path = alt["path"]

            if not backup_path or backup_path[0] != v or backup_path[-1] != dst:

                raise AssertionError("Malformed backup route")

            if any(pa.norm_edge(a, b) == fail_edge for a, b in zip(backup_path, backup_path[1:])):

                raise AssertionError("Backup route traverses the failed link")

            rows.append({

                "direction_id": direction["direction_id"],

                "src": direction["src"],

                "dst": dst,

                "primary_mode": direction["mode"],

                "primary_path": "-".join(map(str, path)),

                "hop_index": hop_idx,

                "failed_at_switch": v,

                "failed_next_hop": u,

                "failed_edge": "%d-%d" % fail_edge,

                "failed_edge_plane": owner[fail_edge],

                "backup_plane": alt["backup_plane"],

                "backup_path": backup_path,

                "backup_hops": alt["hops"],

                "prefix_avoided": alt["prefix_avoided"],

                "complete_walk_hops": hop_idx + alt["hops"],

                "union_shortest_hops": nx.shortest_path_length(

                    graph, int(direction["src"]), dst

                ),

                "complete_walk_stretch": (hop_idx + alt["hops"]) / float(

                    nx.shortest_path_length(graph, int(direction["src"]), dst)

                ),

            })

    return rows

def route_residual_backup_plan(

    graph: nx.Graph, planes: Sequence[nx.Graph], direction: Mapping[str, object]

) -> List[dict]:

    """Build a failure-specific SPF suffix in residual union G-e for every primary hop."""

    path = list(direction["path"])

    dst = int(direction["dst"])

    rows = []

    for hop_idx, (v, u) in enumerate(zip(path, path[1:])):

        failed_edge = pa.norm_edge(v, u)

        backup_path, prefix_avoided = pa.residual_failure_backup_path(

            graph, failed_edge, v, dst, path[:hop_idx]

        )

        rows.append({

            "direction_id": direction["direction_id"],

            "src": direction["src"],

            "dst": dst,

            "primary_mode": direction["mode"],

            "primary_path": "-".join(map(str, path)),

            "hop_index": hop_idx,

            "failed_at_switch": v,

            "failed_next_hop": u,

            "failed_edge": "%d-%d" % failed_edge,

            "failed_edge_plane": pa.edge_plane_map(planes)[failed_edge],

            "backup_scope": "residual_union",

            "backup_plane": "residual_union",

            "backup_path": backup_path,

            "backup_hops": len(backup_path) - 1,

            "prefix_avoided": prefix_avoided,

            "complete_walk_hops": hop_idx + len(backup_path) - 1,

            "union_shortest_hops": nx.shortest_path_length(graph, int(direction["src"]), dst),

            "complete_walk_stretch": (hop_idx + len(backup_path) - 1) / float(

                nx.shortest_path_length(graph, int(direction["src"]), dst)

            ),

        })

    return rows

def install_plane_aware_policy(

    graph: nx.Graph,

    planes: Sequence[nx.Graph],

    directions: Sequence[dict],

    host_ports: Mapping[int, int],

    link_ports: Mapping[Tuple[int, int], int],

    ovs_ofctl,

    use_ff: bool,

    backup_scope: str = "plane",

) -> Tuple[dict, List[dict]]:

    """Install path-specific primary labels and one-transition FF backup labels.

    With backup_scope='plane', each FF group switches to an alternate PFJ plane.

    With backup_scope='residual_union', it switches to an SPF suffix in G-e.

    Every backup bucket changes the VLAN to a unique terminal backup-state label;

    no backup-state rule invokes another FF group.

    """

    n = graph.number_of_nodes()

    k = len(planes)

    owner = pa.edge_plane_map(planes)

    flow_lines: Dict[int, List[str]] = {sw: ["priority=0,actions=drop"] for sw in graph.nodes()}

    group_lines: Dict[int, List[str]] = {sw: [] for sw in graph.nodes()}

    group_count = bucket_count = 0

    backup_rows = []

    next_backup_vlan = PA_BACKUP_VLAN_BASE

    # Primary VLAN is fixed by directed flow. Backup VLAN is unique for a

    # (directed flow, primary hop, backup plane) state.

    primary_vlan_by_direction = {}

    for direction in directions:

        primary_vlan_by_direction[direction["direction_id"]] = PA_VLAN_BASE + int(direction["direction_id"])

    if max(primary_vlan_by_direction.values(), default=0) >= PA_BACKUP_VLAN_BASE:

        raise ValueError("Too many flow labels; primary and backup VLAN ranges overlap")

    for direction in directions:

        did = int(direction["direction_id"])

        src = int(direction["src"])

        dst = int(direction["dst"])

        path = list(direction["path"])

        primary_vlan = primary_vlan_by_direction[did]

        primary_match = "0x%04x" % (0x1000 | primary_vlan)

        dst_ip = "10.0.0.%d" % (dst + 1)

        # Install the destination termination rule for the primary state.

        flow_lines[dst].append(

            "priority=320,vlan_vid=%s,ip,nw_dst=%s,actions=pop_vlan,output:%d" %

            (primary_match, dst_ip, host_ports[dst])

        )

        for hop_idx, (v, u) in enumerate(zip(path, path[1:])):

            primary_port = link_ports[(v, u)]

            if use_ff:

                gid = PA_GROUP_BASE + did * max(100, n) + int(v)

                failed_plane = owner[pa.norm_edge(v, u)]

                backup_options = []

                if backup_scope == "residual_union":

                    backup_path, prefix_avoided = pa.residual_failure_backup_path(

                        graph, pa.norm_edge(v, u), v, dst, path[:hop_idx]

                    )

                    backup_options.append({

                        "plane": "residual_union",

                        "scope": "residual_union",

                        "path": backup_path,

                        "prefix_avoided": prefix_avoided,

                        "hops": len(backup_path) - 1,

                    })

                elif backup_scope == "plane":

                    for p_idx, plane in enumerate(planes):

                        if p_idx == failed_plane:

                            continue

                        backup_path, prefix_avoided = pa.shortest_backup_path(

                            plane, v, dst, path[:hop_idx]

                        )

                        if not backup_path or backup_path[0] != v or backup_path[-1] != dst:

                            raise AssertionError("Invalid backup SPF path")

                        if any(pa.norm_edge(a, b) == pa.norm_edge(v, u)

                               for a, b in zip(backup_path, backup_path[1:])):

                            raise AssertionError("Backup plane contains failed primary link")

                        backup_options.append({

                            "plane": p_idx,

                            "scope": "alternate_plane",

                            "path": backup_path,

                            "prefix_avoided": prefix_avoided,

                            "hops": len(backup_path) - 1,

                        })

                    backup_options.sort(key=lambda x: (x["hops"], x["plane"]))

                else:

                    raise ValueError("backup_scope must be 'plane' or 'residual_union'")

                if not backup_options:

                    raise AssertionError("No backup route exists")

                buckets = ["bucket=watch_port=%d,actions=output:%d" % (primary_port, primary_port)]

                for alt in backup_options:

                    if next_backup_vlan >= 4094:

                        raise ValueError("Backup VLAN label space exhausted")

                    backup_vlan = next_backup_vlan

                    next_backup_vlan += 1

                    backup_match = "0x%04x" % (0x1000 | backup_vlan)

                    backup_port = link_ports[(v, alt["path"][1])]

                    buckets.append(

                        "bucket=watch_port=%d,actions=set_field:%s->vlan_vid,output:%d" %

                        (backup_port, backup_match, backup_port)

                    )

                    # Static backup path: SPF descent in the selected backup search scope.

                    for a, b in zip(alt["path"], alt["path"][1:]):

                        out_port = link_ports[(a, b)]

                        flow_lines[a].append(

                            "priority=360,vlan_vid=%s,ip,nw_dst=%s,actions=output:%d" %

                            (backup_match, dst_ip, out_port)

                        )

                    flow_lines[dst].append(

                        "priority=360,vlan_vid=%s,ip,nw_dst=%s,actions=pop_vlan,output:%d" %

                        (backup_match, dst_ip, host_ports[dst])

                    )

                    backup_rows.append({

                        "direction_id": did,

                        "group_id": gid,

                        "primary_port": primary_port,

                        "backup_port": backup_port,

                        "backup_vlan": backup_vlan,

                        "src": src,

                        "dst": dst,

                        "primary_mode": direction["mode"],

                        "primary_path": "-".join(map(str, path)),

                        "hop_index": hop_idx,

                        "failed_at_switch": v,

                        "failed_next_hop": u,

                        "failed_edge": "%d-%d" % pa.norm_edge(v, u),

                        "failed_edge_plane": failed_plane,

                        "backup_scope": alt["scope"],

                        "backup_plane": alt["plane"],

                        "backup_path": "-".join(map(str, alt["path"])),

                        "backup_hops": alt["hops"],

                        "prefix_avoided": alt["prefix_avoided"],

                        "complete_walk_hops": hop_idx + alt["hops"],

                        "complete_walk_stretch": (hop_idx + alt["hops"]) / float(

                            nx.shortest_path_length(graph, src, dst)

                        ),

                    })

                group_lines[v].append("group_id=%d,type=ff,%s" % (gid, ",".join(buckets)))

                group_count += 1

                bucket_count += len(buckets)

                action = "group:%d" % gid

            else:

                action = "output:%d" % primary_port

            flow_lines[v].append(

                "priority=320,vlan_vid=%s,ip,nw_dst=%s,actions=%s" %

                (primary_match, dst_ip, action)

            )

        # Host-facing classifier pushes the route label, then invokes the first

        # hop's FF group (or direct output for the no-FF policy).

        if path[0] != src or path[-1] != dst:

            raise AssertionError("Direction endpoints do not match the route")

        first_v, first_u = path[0], path[1]

        if use_ff:

            first_gid = PA_GROUP_BASE + did * max(100, n) + int(first_v)

            first_action = "group:%d" % first_gid

        else:

            first_action = "output:%d" % link_ports[(first_v, first_u)]

        flow_lines[src].append(

            "priority=450,in_port=%d,ip,nw_src=10.0.0.%d,nw_dst=%s,"

            "actions=push_vlan:0x8100,set_field:%s->vlan_vid,%s" %

            (host_ports[src], src + 1, dst_ip, primary_match, first_action)

        )

    for sw in sorted(graph.nodes()):

        switch_name = "s%d" % (sw + 1)

        ovs_ofctl(["del-flows", switch_name])

        ovs_ofctl(["del-groups", switch_name])

        if group_lines[sw]:

            ovs_ofctl(["add-groups", switch_name, "-"], input_text="\n".join(group_lines[sw]) + "\n")

        ovs_ofctl(["add-flows", switch_name, "-"], input_text="\n".join(flow_lines[sw]) + "\n")

    state = {

        "flow_entries": sum(len(x) for x in flow_lines.values()),

        "group_entries": group_count,

        "group_buckets": bucket_count,

        "primary_labels": len(directions),

        "backup_labels": len(backup_rows),

    }

    return state, backup_rows

def parse_ping_output(output: str) -> dict:
    """Parse Ubuntu 20.04 iputils-ping output, including -D epoch timestamps."""
    timestamps = []
    for line in output.splitlines():
        if "bytes from" not in line:
            continue
        match = re.search(r"^\[\s*(\d+(?:\.\d+)?)\s*\]", line)
        if match:
            timestamps.append(float(match.group(1)))

    sent = received = loss = None
    # Ubuntu focal's iputils-ping 20190709 commonly prints:
    #   20 packets transmitted, 18 received, 10% packet loss, time ...
    patterns = (
        r"(\d+)\s+packets transmitted,\s*(\d+)\s+(?:packets\s+)?received,\s*([\d.]+)% packet loss",
    )
    for pattern in patterns:
        match = re.search(pattern, output, flags=re.IGNORECASE)
        if match:
            sent, received, loss = int(match.group(1)), int(match.group(2)), float(match.group(3))
            break
    return {"timestamps": timestamps, "sent": sent, "received": received, "loss_pct": loss}


def build_failure_ping_probe(destination_ip: str, interval: float,
                             warmup_s: float, hold_s: float, post_s: float):
    """Return a locale-stable ping command with an integer deadline.

    Ubuntu 20.04's iputils-ping 20190709 parses -w as an integer; never pass
    a decimal string such as "14.0" to that option.
    """
    deadline_s = int(math.ceil(float(warmup_s) + float(hold_s) + float(post_s) + 5.0))
    command = [
        "ping", "-4", "-n", "-D", "-i", ("%.6g" % float(interval)),
        "-w", str(deadline_s), str(destination_ip),
    ]
    env = os.environ.copy()
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    return command, env, deadline_s


def parse_ovs_group_stats(output: str, group_id: int) -> dict:
    """Extract one OVS group and its per-bucket counters from dump-group-stats."""
    target = None
    for line in output.splitlines():
        if re.search(r"\bgroup_id=%d(?:,|$)" % int(group_id), line):
            target = line
            break
    if target is None:
        return {"found": False, "packet_count": None, "byte_count": None, "buckets": {}}

    def get_counter(pattern: str):
        match = re.search(pattern, target)
        if not match:
            return None
        value = match.group(1)
        return int(value) if value.isdigit() else None

    packet_count = get_counter(r"\bpacket_count=(\d+|n/a)")
    byte_count = get_counter(r"\bbyte_count=(\d+|n/a)")
    buckets = {}
    for match in re.finditer(
        r"bucket(\d+):packet_count=(\d+|n/a),byte_count=(\d+|n/a)", target
    ):
        idx = int(match.group(1))
        packets = int(match.group(2)) if match.group(2).isdigit() else None
        nbytes = int(match.group(3)) if match.group(3).isdigit() else None
        buckets[idx] = {"packet_count": packets, "byte_count": nbytes}
    return {"found": True, "packet_count": packet_count,
            "byte_count": byte_count, "buckets": buckets, "raw": target}


def _counter_delta(after, before):
    if after is None or before is None:
        return None
    return max(0, int(after) - int(before))

def port_link_down_seen(ovs_ofctl, switch_idx: int, port: int) -> bool:

    output = ovs_ofctl(["dump-ports-desc", "s%d" % (switch_idx + 1)])

    lines = output.splitlines()

    found = False

    block = []

    for line in lines:

        m = re.match(r"\s*(?:port\s+)?(\d+)(?:\([^)]*\))?:", line)

        if m:

            if found:

                break

            if int(m.group(1)) == port:

                found = True

                block.append(line)

        elif found:

            block.append(line)

    return "LINK_DOWN" in "\n".join(block)

def extract_spf_path(routes, source: int, dest: int) -> List[int]:

    """Extract the class-0 shortest-path route from the legacy route table."""

    path = [source]

    current = source

    nxt = routes[dest][0]

    seen = {source}

    while current != dest:

        current = nxt[current]

        if current in seen:

            raise AssertionError("Legacy SPF route contains a cycle")

        path.append(current)

        seen.add(current)

        if len(path) > len(nxt) + 1:

            raise AssertionError("Legacy SPF route exceeded simple-path bound")

    return path

def read_switch_port_bytes(ovs_ofctl, switch_name: str, port_num: int) -> Optional[int]:

    out = ovs_ofctl(["dump-ports", switch_name])

    current = None

    for line in out.splitlines():

        hm = re.search(r"(?:^\s*port\s+|^\s*)(\d+)(?:\([^)]*\))?:", line)

        if hm:

            current = int(hm.group(1))

        bm = re.search(r"tx pkts=.*?bytes=(\d+)", line)

        if bm and current == port_num:

            return int(bm.group(1))

    return None

def run_failure_ping_trial(
    net, graph, planes, directions, pair, failed_edge, host_ports, link_ports,
    ovs_ofctl, base, sp_routes, args, policy: str, repeat_idx: int,
) -> dict:
    """Run a paired bidirectional single-link failure test.

    Ubuntu 20.04's iputils-ping 20190709 parses ``-w`` as an integer.  Passing
    ``str(15.0)`` terminates ping immediately.  This implementation supplies an
    integer deadline, forces LC_ALL=C for the decimal ``-i`` interval, captures
    the complete ping output, and records OVS FF group/bucket statistics.
    """
    src, dst = pair
    use_pa = policy in ("plane_aware_spf", "plane_aware_spf_pff_plane", "plane_aware_spf_pff")
    use_pff = policy in ("plane_aware_spf_pff_plane", "plane_aware_spf_pff")

    subset, backup_rows = [], []
    if use_pa:
        for direction in directions:
            if (direction["src"], direction["dst"]) in ((src, dst), (dst, src)):
                clone = dict(direction)
                clone["direction_id"] = len(subset)
                subset.append(clone)
        if len(subset) != 2:
            raise RuntimeError("Could not locate forward and reverse PA route states")
        state, backup_rows = install_plane_aware_policy(
            graph, planes, subset, host_ports, link_ports, ovs_ofctl,
            use_ff=use_pff,
            backup_scope=("plane" if policy == "plane_aware_spf_pff_plane" else "residual_union"),
        )
        direction_paths = {
            "forward": next(x for x in subset if x["src"] == src and x["dst"] == dst),
            "reverse": next(x for x in subset if x["src"] == dst and x["dst"] == src),
        }
    else:
        if policy == "spf":
            state = base.install_spf(graph, sp_routes, host_ports, link_ports)
        elif policy == "ovs_select_live":
            state = base.install_select_ecmp(graph, host_ports, link_ports, live_buckets=True)
        elif policy == "ovs_spf_ff":
            state = base.install_spf_ff(graph, sp_routes, host_ports, link_ports)
        else:
            raise ValueError("Unsupported failure policy: %s" % policy)
        direction_paths = {
            "forward": {"direction_id": None, "src": src, "dst": dst,
                         "path": extract_spf_path(sp_routes, src, dst)},
            "reverse": {"direction_id": None, "src": dst, "dst": src,
                         "path": extract_spf_path(sp_routes, dst, src)},
        }

    fail_edge = pa.norm_edge(*failed_edge)
    failure_sites = {}
    for role in ("forward", "reverse"):
        direction = direction_paths[role]
        path = list(direction["path"])
        path_edges = [pa.norm_edge(a, b) for a, b in zip(path, path[1:])]
        if fail_edge not in path_edges:
            raise ValueError("Failure link is not on the %s route for %s" % (role, policy))
        fail_pos = path_edges.index(fail_edge)
        failed_at, failed_next = path[fail_pos], path[fail_pos + 1]
        site = {
            "role": role, "direction_id": direction.get("direction_id"),
            "path": path, "fail_pos": fail_pos,
            "failed_at": failed_at, "failed_next": failed_next,
            "primary_port": link_ports[(failed_at, failed_next)],
            "backup_path": [], "backup_scope": "", "backup_plane": "",
            "backup_stretch": "", "backup_port": None,
            "backup_prefix_avoided": "", "group_id": None, "backup_vlan": None,
        }
        if use_pff:
            matching = [row for row in backup_rows
                        if row["direction_id"] == direction["direction_id"]
                        and row["hop_index"] == fail_pos]
            if not matching:
                raise AssertionError("No %s backup route was installed for the failed hop" % role)
            selected = matching[0]
            backup_path = [int(x) for x in selected["backup_path"].split("-")]
            if len(backup_path) < 2 or backup_path[0] != failed_at or backup_path[-1] != direction["dst"]:
                raise AssertionError("Malformed %s backup path" % role)
            if pa.norm_edge(failed_at, backup_path[1]) == fail_edge:
                raise AssertionError("Backup first hop is the failed primary edge")
            site.update({
                "backup_path": backup_path,
                "backup_scope": selected.get("backup_scope", ""),
                "backup_plane": selected.get("backup_plane", ""),
                "backup_stretch": selected.get("complete_walk_stretch", ""),
                "backup_port": int(selected["backup_port"]),
                "backup_prefix_avoided": selected.get("prefix_avoided", ""),
                "group_id": int(selected["group_id"]),
                "backup_vlan": int(selected["backup_vlan"]),
            })
        failure_sites[role] = site

    # Locate the physical Mininet link before starting the ICMP probe.
    intf_u = intf_v = None
    for link in net.links:
        node1, node2 = link.intf1.node.name, link.intf2.node.name
        if {node1, node2} == {"s%d" % (fail_edge[0] + 1), "s%d" % (fail_edge[1] + 1)}:
            intf_u = link.intf1 if node1 == "s%d" % (fail_edge[0] + 1) else link.intf2
            intf_v = link.intf1 if node2 == "s%d" % (fail_edge[1] + 1) else link.intf2
            break
    if intf_u is None:
        raise RuntimeError("Could not identify Mininet link %s" % (fail_edge,))

    # iputils-ping 20190709 (Ubuntu focal) uses an integer parser for -w.
    # Also force C locale because older builds interpret -i decimals via locale.
    ping_cmd, ping_env, ping_deadline_s = build_failure_ping_probe(
        "10.0.0.%d" % (dst + 1), args.ping_interval,
        args.failure_warmup, args.failure_hold, args.failure_post,
    )
    source_host = net.get("h%d" % (src + 1))
    ping_started = time.monotonic()
    ping_proc = source_host.popen(
        ping_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, env=ping_env,
    )
    time.sleep(0.25)
    if ping_proc.poll() is not None:
        failed_output, _ = ping_proc.communicate(timeout=2)
        raise RuntimeError(
            "ICMP probe exited before failure injection (exit=%s, command=%r): %s"
            % (ping_proc.returncode, ping_cmd, failed_output[-1500:])
        )
    time.sleep(float(args.failure_warmup))

    # Port counters at both directional failure switches.
    ports_by_switch = {}
    for site in failure_sites.values():
        sw = site["failed_at"]
        ports_by_switch.setdefault(sw, set())
        for (a, _b), port in link_ports.items():
            if a == sw:
                ports_by_switch[sw].add(port)

    def snapshot_ports():
        snapshot = {}
        for sw, ports in ports_by_switch.items():
            switch_name = "s%d" % (sw + 1)
            for port in ports:
                snapshot[(sw, port)] = read_switch_port_bytes(ovs_ofctl, switch_name, port)
        return snapshot

    def snapshot_group_diagnostics():
        raw_stats, raw_desc = {}, {}
        for sw in sorted(ports_by_switch):
            switch_name = "s%d" % (sw + 1)
            try:
                raw_stats[sw] = ovs_ofctl(["dump-group-stats", switch_name])
            except Exception as exc:
                raw_stats[sw] = "ERROR: %s" % exc
            try:
                raw_desc[sw] = ovs_ofctl(["dump-groups", switch_name])
            except Exception as exc:
                raw_desc[sw] = "ERROR: %s" % exc
        return raw_stats, raw_desc

    before_ports = snapshot_ports()
    group_stats_before, group_desc_before = snapshot_group_diagnostics()
    link_down_command_epoch = time.time()
    failure_epoch = link_down_command_epoch
    restore_epoch = None
    down_seen_by_role = {"forward": False, "reverse": False}
    during_ports, group_stats_during, group_desc_during = {}, {}, {}
    link_down_detection_delay_s = ""

    # Always restore the link, even if a diagnostic call raises an exception.
    try:
        intf_u.ifconfig("down")
        intf_v.ifconfig("down")
        detection_start = time.monotonic()
        detection_deadline = detection_start + 2.0
        while time.monotonic() < detection_deadline:
            for role, site in failure_sites.items():
                down_seen_by_role[role] = port_link_down_seen(
                    ovs_ofctl, site["failed_at"], site["primary_port"]
                )
            if all(down_seen_by_role.values()):
                break
            time.sleep(0.05)
        link_down_detection_delay_s = time.monotonic() - detection_start
        failure_epoch = time.time()
        time.sleep(float(args.failure_hold))
        during_ports = snapshot_ports()
        group_stats_during, group_desc_during = snapshot_group_diagnostics()
    finally:
        restore_epoch = time.time()
        try:
            intf_u.ifconfig("up")
            intf_v.ifconfig("up")
        finally:
            time.sleep(float(args.failure_post))

    # Wait for the integer ping deadline to expire normally and print summary.
    elapsed_ping = time.monotonic() - ping_started
    wait_for_ping = max(5.0, float(ping_deadline_s) - elapsed_ping + 3.0)
    ping_timed_out = False
    try:
        ping_output, _ = ping_proc.communicate(timeout=wait_for_ping)
    except subprocess.TimeoutExpired:
        ping_timed_out = True
        ping_proc.kill()
        ping_output, _ = ping_proc.communicate()
    ping_exit_code = ping_proc.returncode
    ping = parse_ping_output(ping_output)

    ts = sorted(ping["timestamps"])
    during = [value for value in ts if failure_epoch <= value <= restore_epoch]
    first_after_failure = next((value for value in ts if value >= failure_epoch), None)
    first_after_restore = next((value for value in ts if value >= restore_epoch), None)
    gaps = [b - a for a, b in zip(ts, ts[1:])]
    pre = [value for value in ts if value < failure_epoch]
    post = [value for value in ts if value > restore_epoch]
    event_samples = sorted((pre[-1:] if pre else []) + during + (post[:1] if post else []))
    event_gaps = [b - a for a, b in zip(event_samples, event_samples[1:])]

    def site_counter_metrics(site):
        sw, primary_port = site["failed_at"], site["primary_port"]
        deltas = {}
        for port in ports_by_switch.get(sw, set()):
            before = before_ports.get((sw, port))
            after = during_ports.get((sw, port))
            deltas[port] = max(0, after - before) if after is not None and before is not None else 0
        alternate = sum(value for port, value in deltas.items() if port != primary_port)
        backup_port = site["backup_port"]
        backup_delta = deltas.get(backup_port, "") if backup_port is not None else ""
        return backup_delta, alternate

    def site_group_metrics(role, site):
        gid = site.get("group_id")
        if gid is None:
            return {}
        sw = site["failed_at"]
        before_raw = group_stats_before.get(sw, "")
        during_raw = group_stats_during.get(sw, "")
        before_stats = parse_ovs_group_stats(before_raw, gid)
        during_stats = parse_ovs_group_stats(during_raw, gid)
        before_buckets = before_stats.get("buckets", {})
        during_buckets = during_stats.get("buckets", {})
        primary_before, primary_during = before_buckets.get(0, {}), during_buckets.get(0, {})
        backup_before, backup_during = before_buckets.get(1, {}), during_buckets.get(1, {})
        return {
            role + "_ff_group_id": gid,
            role + "_ff_group_found_before": before_stats.get("found", False),
            role + "_ff_group_found_during": during_stats.get("found", False),
            role + "_ff_group_packet_delta": _counter_delta(
                during_stats.get("packet_count"), before_stats.get("packet_count")
            ),
            role + "_ff_primary_bucket_packet_delta": _counter_delta(
                primary_during.get("packet_count"), primary_before.get("packet_count")
            ),
            role + "_ff_backup_bucket_packet_delta": _counter_delta(
                backup_during.get("packet_count"), backup_before.get("packet_count")
            ),
            role + "_ff_backup_bucket_byte_delta": _counter_delta(
                backup_during.get("byte_count"), backup_before.get("byte_count")
            ),
            role + "_ff_group_stats_before": before_stats.get("raw", ""),
            role + "_ff_group_stats_during": during_stats.get("raw", ""),
            role + "_ff_group_description_during": "\\n".join(
                line for line in group_desc_during.get(sw, "").splitlines()
                if re.search(r"\\bgroup_id=%d(?:,|$)" % gid, line)
            ),
        }

    forward_backup_bytes, forward_alt_bytes = site_counter_metrics(failure_sites["forward"])
    reverse_backup_bytes, reverse_alt_bytes = site_counter_metrics(failure_sites["reverse"])
    reverse_site = failure_sites["reverse"]
    dmap = nx.single_source_shortest_path_length(graph, src)
    reverse_unique_spf_nh = sum(
        1 for nb in graph.neighbors(reverse_site["failed_at"])
        if dmap[nb] == dmap[reverse_site["failed_at"]] - 1
    ) == 1
    forward_site = failure_sites["forward"]

    result = {
        "policy": policy,
        "repeat": repeat_idx,
        "src": src,
        "dst": dst,
        "primary_path": "-".join(map(str, forward_site["path"])),
        "reverse_spf_path": "-".join(map(str, reverse_site["path"])),
        "failed_edge": "%d-%d" % fail_edge,
        "failed_at_switch": forward_site["failed_at"],
        "failed_primary_spf_next_hops": sum(
            1 for nb in graph.neighbors(forward_site["failed_at"])
            if nx.shortest_path_length(graph, nb, dst) ==
               nx.shortest_path_length(graph, forward_site["failed_at"], dst) - 1
        ),
        "reverse_failure_switch": reverse_site["failed_at"],
        "reverse_failed_spf_next_hops": reverse_unique_spf_nh,
        "backup_scope": forward_site["backup_scope"],
        "backup_plane": forward_site["backup_plane"],
        "backup_path": "-".join(map(str, forward_site["backup_path"])) if forward_site["backup_path"] else "",
        "backup_stretch": forward_site["backup_stretch"],
        "backup_prefix_avoided": forward_site["backup_prefix_avoided"],
        "reverse_backup_scope": reverse_site["backup_scope"],
        "reverse_backup_plane": reverse_site["backup_plane"],
        "reverse_backup_path": "-".join(map(str, reverse_site["backup_path"])) if reverse_site["backup_path"] else "",
        "reverse_backup_stretch": reverse_site["backup_stretch"],
        "reverse_backup_prefix_avoided": reverse_site["backup_prefix_avoided"],
        "link_down_seen_by_ovs": down_seen_by_role["forward"],
        "reverse_link_down_seen_by_ovs": down_seen_by_role["reverse"],
        "link_down_detection_delay_s": link_down_detection_delay_s,
        "backup_port_tx_bytes_during_failure": forward_backup_bytes,
        "reverse_backup_port_tx_bytes_during_failure": reverse_backup_bytes,
        "alternate_egress_tx_bytes_during_failure": forward_alt_bytes,
        "reverse_alternate_egress_tx_bytes_during_failure": reverse_alt_bytes,
        "ping_command": " ".join(ping_cmd),
        "ping_exit_code": ping_exit_code,
        "ping_timed_out": ping_timed_out,
        "ping_parse_valid": ping["sent"] is not None,
        "ping_output_tail": ping_output[-2500:],
        "ping_sent": ping["sent"] if ping["sent"] is not None else "",
        "ping_received": ping["received"] if ping["received"] is not None else "",
        "ping_loss_pct": ping["loss_pct"] if ping["loss_pct"] is not None else "",
        "pre_failure_replies": len(pre),
        "replies_during_failure": len(during),
        "post_restore_replies": len(post),
        "first_reply_after_failure_s": (first_after_failure - failure_epoch) if first_after_failure else "",
        "first_reply_after_restore_s": (first_after_restore - restore_epoch) if first_after_restore else "",
        "maximum_inter_reply_gap_s": max(gaps) if gaps else "",
        "maximum_inter_reply_gap_event_s": max(event_gaps) if event_gaps else "",
        "failure_hold_s": args.failure_hold,
        "installed_flow_entries": state.get("flow_entries", ""),
        "installed_group_entries": state.get("group_entries", ""),
        "installed_group_buckets": state.get("group_buckets", ""),
        "failure_measurement_valid": bool(ping["sent"] is not None and len(pre) > 0),
        "pa_pff_forward_backup_port": forward_site.get("backup_port", ""),
        "pa_pff_reverse_backup_port": reverse_site.get("backup_port", ""),
        "forward_group_stats_before": group_stats_before.get(forward_site["failed_at"], ""),
        "forward_group_stats_during": group_stats_during.get(forward_site["failed_at"], ""),
        "reverse_group_stats_before": group_stats_before.get(reverse_site["failed_at"], ""),
        "reverse_group_stats_during": group_stats_during.get(reverse_site["failed_at"], ""),
    }
    result.update(site_group_metrics("forward", forward_site))
    result.update(site_group_metrics("reverse", reverse_site))

    forward_bucket_packets = result.get("forward_ff_backup_bucket_packet_delta")
    reverse_bucket_packets = result.get("reverse_ff_backup_bucket_packet_delta")
    forward_bucket_used = isinstance(forward_bucket_packets, int) and forward_bucket_packets > 0
    reverse_bucket_used = isinstance(reverse_bucket_packets, int) and reverse_bucket_packets > 0
    forward_backup_bytes_ok = isinstance(forward_backup_bytes, int) and forward_backup_bytes > 0
    reverse_backup_bytes_ok = isinstance(reverse_backup_bytes, int) and reverse_backup_bytes > 0
    result["forward_ff_backup_bucket_used"] = forward_bucket_used
    result["reverse_ff_backup_bucket_used"] = reverse_bucket_used
    result["forward_backup_port_used"] = forward_backup_bytes_ok
    result["reverse_backup_port_used"] = reverse_backup_bytes_ok
    result["pa_pff_bidirectional_backup_confirmed"] = bool(
        use_pff and forward_bucket_used and reverse_bucket_used
        and forward_backup_bytes_ok and reverse_backup_bytes_ok
    )
    result["pa_pff_bidirectional_delivery_confirmed"] = bool(
        use_pff and ping["sent"] is not None and len(during) > 0
    )
    result["pa_pff_failure_test_passed"] = bool(
        use_pff and down_seen_by_role["forward"] and down_seen_by_role["reverse"]
        and result["pa_pff_bidirectional_backup_confirmed"]
        and result["pa_pff_bidirectional_delivery_confirmed"]
    )
    return result

def run_pa_throughput_trial(

    net, graph, planes, directions, pairs, host_ports, link_ports, ovs_ofctl,

    args, use_ff: bool, repeat_idx: int, backup_scope: str = "plane",

    policy_name: Optional[str] = None,

) -> Tuple[dict, List[dict]]:

    state, backup_rows = install_plane_aware_policy(

        graph, planes, directions, host_ports, link_ports, ovs_ofctl, use_ff, backup_scope

    )

    if policy_name is None:

        policy_name = ("plane_aware_spf_pff_plane" if use_ff and backup_scope == "plane"

                       else "plane_aware_spf_pff" if use_ff

                       else "plane_aware_spf")

    time.sleep(0.5)

    before = {}

    for sw in graph.nodes():

        out = ovs_ofctl(["dump-ports", "s%d" % (sw + 1)])

        current = None

        for line in out.splitlines():

            hm = re.search(r"(?:^\s*port\s+|^\s*)(\d+)(?:\([^)]*\))?:", line)

            if hm:

                current = int(hm.group(1))

            bm = re.search(r"tx pkts=.*?bytes=(\d+)", line)

            if bm and current is not None:

                before[(sw, current)] = int(bm.group(1))

    start = time.monotonic()

    processes = []

    for idx, (src, dst) in enumerate(pairs):

        host = net.get("h%d" % (src + 1))

        proc = host.popen(

            ["iperf3", "-c", "10.0.0.%d" % (dst + 1), "-p", str(args.iperf_port),

             "-t", str(args.duration), "-J"],

            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,

        )

        processes.append((idx, src, dst, proc))

    flow_rows = []

    for idx, src, dst, proc in processes:

        try:

            output, _ = proc.communicate(timeout=args.duration + 35)

        except subprocess.TimeoutExpired:

            proc.kill()

            output, _ = proc.communicate()

            raise RuntimeError("iperf3 timeout for %d->%d: %s" % (src, dst, output[-800:]))

        if proc.returncode != 0:

            raise RuntimeError("iperf3 failed for %d->%d: %s" % (src, dst, output[-1000:]))

        bps, received_bytes, retrans = parse_iperf_details(output)

        direction = next(x for x in directions if x["src"] == src and x["dst"] == dst)

        flow_rows.append({

            "policy": policy_name,

            "repeat": repeat_idx,

            "flow": idx,

            "src": src,

            "dst": dst,

            "primary_mode": direction["mode"],

            "primary_path": "-".join(map(str, direction["path"])),

            "primary_hops": direction["hops"],

            "primary_stretch": direction["stretch"],

            "receiver_goodput_mbps": bps / 1e6,

            "receiver_bytes": received_bytes,

            "sender_retransmits": retrans,

        })

    elapsed = time.monotonic() - start

    after = {}

    for sw in graph.nodes():

        out = ovs_ofctl(["dump-ports", "s%d" % (sw + 1)])

        current = None

        for line in out.splitlines():

            hm = re.search(r"(?:^\s*port\s+|^\s*)(\d+)(?:\([^)]*\))?:", line)

            if hm:

                current = int(hm.group(1))

            bm = re.search(r"tx pkts=.*?bytes=(\d+)", line)

            if bm and current is not None:

                after[(sw, current)] = int(bm.group(1))

    # Derive active switch-port directions from actual counters.

    util_values = []

    for edge in graph.edges():

        for a, b in (edge, (edge[1], edge[0])):

            port = link_ports[(a, b)]

            delta = max(0, after.get((a, port), 0) - before.get((a, port), 0))

            util_values.append(delta * 8.0 / (args.bw * 1e6 * max(elapsed, 1e-9)) * 100.0)

    active = [x for x in util_values if x > 0.01]

    goodputs = [x["receiver_goodput_mbps"] for x in flow_rows]

    summary = {

        "policy": policy_name,

        "repeat": repeat_idx,

        "flows": len(pairs),

        "aggregate_receiver_goodput_mbps": sum(goodputs),

        "mean_flow_goodput_mbps": statistics.mean(goodputs) if goodputs else 0.0,

        "max_directional_link_util_pct": max(util_values, default=0.0),

        "mean_active_directional_link_util_pct": statistics.mean(active) if active else 0.0,

        "active_link_directions": len(active),

        "wall_seconds": elapsed,

        "flow_entries_installed": state["flow_entries"],

        "group_entries_installed": state["group_entries"],

        "group_buckets_installed": state["group_buckets"],

        "primary_labels": state["primary_labels"],

        "backup_labels": state["backup_labels"],

    }

    return summary, flow_rows

def parse_iperf_details(output: str) -> Tuple[float, int, int]:

    start = output.find("{")

    end = output.rfind("}")

    if start < 0 or end < start:

        raise RuntimeError("No iperf3 JSON found")

    doc = json.loads(output[start:end + 1])

    end_doc = doc.get("end", {})

    receiver = end_doc.get("sum_received") or end_doc.get("sum") or {}

    if not receiver and end_doc.get("streams"):

        receiver = end_doc["streams"][0].get("receiver", {})

    sender = end_doc.get("sum_sent", {})

    bps = float(receiver.get("bits_per_second", 0.0))

    received = int(receiver.get("bytes", 0))

    retrans = int(sender.get("retransmits", 0) or 0)

    if bps <= 0 or received <= 0:

        raise RuntimeError("iperf3 returned zero receiver goodput/bytes")

    return bps, received, retrans


def start_iperf_servers(net, nodes, port: int, startup_timeout: float = 12.0):
    """Start persistent iperf3 servers in the Mininet host network namespaces.

    Mininet's Host.popen() process handling can cause foreground daemons to
    receive a signal when the namespace helper exits.  Instead, start each
    server as a nohup'ed background process from the host shell, with unique
    PID/log files per host (the /tmp filesystem is shared between hosts).
    Verify both process liveness and the TCP listening socket before traffic.
    """
    servers = []
    try:
        for node in sorted(nodes):
            host_name = "h%d" % (int(node) + 1)
            host = net.get(host_name)
            host_no = int(node) + 1
            pidfile = "/tmp/pa_iperf3_s%d_%d.pid" % (host_no, int(port))
            logfile = "/tmp/pa_iperf3_s%d_%d.log" % (host_no, int(port))

            # Clean only this host's stale PID/log files.  Do not use killall:
            # Mininet hosts share the PID namespace, so killall could terminate
            # servers belonging to every host at once.
            old_pid_text = host.cmd("cat %s 2>/dev/null || true" % pidfile).strip()
            if old_pid_text.isdigit():
                old_pid = int(old_pid_text)
                # Kill only if the stale PID still names an iperf3 server for
                # this port; this avoids signalling an unrelated reused PID.
                host.cmd(
                    "if [ -r /proc/%d/cmdline ]; then "
                    "cmdline=$(tr '\\000' ' ' </proc/%d/cmdline 2>/dev/null); "
                    "case \"$cmdline\" in *iperf3*\\-s*\\-p*%d*) kill -INT %d 2>/dev/null || true;; esac; "
                    "fi" % (old_pid, old_pid, int(port), old_pid)
                )
            host.cmd("rm -f %s %s" % (pidfile, logfile))

            launch = (
                "nohup iperf3 -s -p %d </dev/null >%s 2>&1 & "
                "server_pid=$!; echo $server_pid >%s; echo $server_pid"
                % (int(port), logfile, pidfile)
            )
            launch_output = host.cmd(launch).strip()
            pid_candidates = [line.strip() for line in launch_output.splitlines() if line.strip().isdigit()]
            if not pid_candidates:
                log_text = host.cmd("cat %s 2>/dev/null || true" % logfile).strip()
                raise RuntimeError(
                    "Could not obtain iperf3 server PID for %s; launch output=%r log=%r"
                    % (host_name, launch_output[-300:], log_text[-500:])
                )
            pid = int(pid_candidates[-1])
            servers.append((host_name, host, pid, pidfile, logfile))

        deadline = time.monotonic() + float(startup_timeout)
        pending = {record[0] for record in servers}
        last_status = {}

        while pending and time.monotonic() < deadline:
            for host_name, host, pid, _pidfile, logfile in servers:
                if host_name not in pending:
                    continue

                alive = host.cmd(
                    "kill -0 %d 2>/dev/null && echo RUNNING || echo EXITED" % pid
                ).strip().splitlines()
                is_alive = bool(alive and alive[-1].strip() == "RUNNING")
                listening = host.cmd(
                    "ss -ltn 2>/dev/null | grep -E ':%d([[:space:]]|$)' || true"
                    % int(port)
                ).strip()

                if is_alive and listening:
                    pending.remove(host_name)
                elif not is_alive:
                    log_text = host.cmd("cat %s 2>/dev/null || true" % logfile).strip()
                    last_status[host_name] = (
                        "server process %d exited; log=%r" % (pid, log_text[-500:])
                    )
                else:
                    last_status[host_name] = "process %d is alive but TCP port %d is not listening" % (pid, int(port))

            if pending:
                time.sleep(0.2)

        if pending:
            details = []
            for host_name in sorted(pending):
                details.append("%s: %s" % (host_name, last_status.get(host_name, "not ready")))
            raise RuntimeError(
                "iperf3 server startup failed before traffic generation: " + "; ".join(details)
            )

        print("[Mininet] iperf3 servers ready on %d hosts, TCP port %d." % (len(servers), int(port)))
        return servers

    except Exception:
        stop_iperf_servers(servers)
        raise


def stop_iperf_servers(servers) -> None:
    """Stop only the iperf3 server PIDs started by this runner."""
    # First request graceful shutdown for all servers.
    for _host_name, host, pid, _pidfile, _logfile in servers:
        try:
            host.cmd("kill -INT %d 2>/dev/null || true" % int(pid))
        except Exception:
            pass

    # Wait briefly, then force-stop only the recorded PIDs if necessary.
    for _host_name, host, pid, pidfile, logfile in servers:
        try:
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                alive = host.cmd(
                    "kill -0 %d 2>/dev/null && echo RUNNING || echo EXITED" % int(pid)
                ).strip().splitlines()
                if not alive or alive[-1].strip() != "RUNNING":
                    break
                time.sleep(0.05)
            else:
                host.cmd("kill -TERM %d 2>/dev/null || true" % int(pid))
        except Exception:
            try:
                host.cmd("kill -KILL %d 2>/dev/null || true" % int(pid))
            except Exception:
                pass
        finally:
            try:
                host.cmd("rm -f %s %s" % (pidfile, logfile))
            except Exception:
                pass


def main() -> None:

    ap = argparse.ArgumentParser(description=__doc__)

    ap.add_argument("--switches", type=int, default=30)

    ap.add_argument("--planes", type=int, default=2)

    ap.add_argument("--degree-per-plane", type=int, default=3)

    ap.add_argument("--classes", type=int, default=4)

    ap.add_argument("--trees-per-plane", type=int, default=8)

    ap.add_argument("--seed", type=int, default=20261219)

    ap.add_argument("--topology-json", default=None,

                    help="Optional frozen PFJ topology.json; avoids generator-version drift.")

    ap.add_argument("--pairs-file", default=None)

    ap.add_argument("--bw", type=float, default=100.0)

    ap.add_argument("--delay", default="1ms")

    ap.add_argument("--max-queue-size", type=int, default=100)

    ap.add_argument("--duration", type=int, default=10)

    ap.add_argument("--repeats", type=int, default=5)

    ap.add_argument("--flow-demand-mbps", type=float, default=90.0)

    ap.add_argument("--stretch-cap", type=float, default=1.25)

    ap.add_argument("--max-paths-per-scope", type=int, default=64)

    ap.add_argument("--iperf-port", type=int, default=5201)

    ap.add_argument("--failure-test", action="store_true")

    ap.add_argument("--failure-pair-src", type=int, default=18)

    ap.add_argument("--failure-pair-dst", type=int, default=13)

    ap.add_argument("--failure-edge-index", type=int, default=0)

    ap.add_argument("--failure-repeats", type=int, default=3)

    ap.add_argument("--failure-warmup", type=float, default=2.0)

    ap.add_argument("--failure-hold", type=float, default=3.0)

    ap.add_argument("--failure-post", type=float, default=2.0)

    ap.add_argument("--ping-interval", type=float, default=0.05)

    ap.add_argument("--screen-trials", type=int, default=500)

    ap.add_argument("--screen-only", action="store_true")

    ap.add_argument("--out", default="plane_aware_spf_pff_results")

    args = ap.parse_args()

    out_dir = Path(args.out).resolve()

    out_dir.mkdir(parents=True, exist_ok=True)

    if args.topology_json:

        graph, planes = pa.load_topology_json(Path(args.topology_json))

        factor_attempts = []

        if graph.number_of_nodes() != args.switches or len(planes) != args.planes:

            raise ValueError("Frozen topology dimensions do not match --switches/--planes")

    else:

        graph, planes, factor_attempts = pa.generate_factorized_graph(

            args.switches, args.degree_per_plane, args.planes, args.seed

        )

    topology_summary = pa.validate_factorization(graph, planes)

    pairs = load_pairs(args.pairs_file, args.switches)

    assignments, pa_summary = pa.greedy_assign_paths(

        graph, planes, pairs, args.flow_demand_mbps, args.bw,

        args.stretch_cap, args.max_paths_per_scope

    )

    directions = build_directions(graph, planes, assignments)

    owner = pa.edge_plane_map(planes)

    backup_diag = []

    residual_backup_diag = []

    for d in directions:

        for b in route_backup_plan(graph, planes, owner, d):

            backup_diag.append(b)

        for b in route_residual_backup_plan(graph, planes, d):

            residual_backup_diag.append(b)

    # Reproduce the existing fixed-topology, fixed-seed 500-matrix screen.

    screen_runs, screen_summary = pa.run_traffic_screen(

        graph, planes, args.screen_trials, 6, args.flow_demand_mbps, args.bw,

        args.stretch_cap, 920261220, args.max_paths_per_scope

    )

    write_csv(out_dir / "graph_screen_runs.csv", screen_runs)

    write_csv(out_dir / "graph_screen_summary.csv", screen_summary)

    write_csv(out_dir / "plane_assignments.csv", assignments)

    write_csv(out_dir / "plane_backup_diagnostics.csv", backup_diag)

    write_csv(out_dir / "residual_union_backup_diagnostics.csv", residual_backup_diag)

    write_csv(out_dir / "directional_routes.csv", [

        {**d, "path": "-".join(map(str, d["path"]))} for d in directions

    ])

    manifest = {

        "algorithm": "Plane-Aware SPF with one-transition Potential Fast Failover; residual-union is the main PA-PFF policy and alternate-plane is a structural comparison",

        "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),

        "python": sys.version,

        "networkx": nx.__version__,

        "parameters": vars(args),

        "topology": topology_summary,

        "factor_rejection_attempts": factor_attempts,

        "topology_source": args.topology_json or "generated by PA-SPF PFJ generator with configured seed",

        "hotspot_assignments": assignments,

        "hotspot_assignment_summary": pa_summary,

        "design_notes": {

            "normal_paths": "All equal-cost shortest paths in each plane are candidates when within stretch_cap; union-graph shortest paths are always retained as a stretch-1 fallback.",

            "ingress_selection": "Greedy flow assignment minimizes projected maximum directed-link utilization, then sum of squared utilizations, then stretch/hops; it uses the same traffic-demand/capacity model as the existing LA-SPF screen.",

            "failover": "Two PA-PFF variants are compared. The alternate-plane variant sends the backup suffix over a plane other than the failed edge's plane. The residual-union variant sends it over an SPF path in G-e (the union with the failed edge removed), using a per-failure potential.",

            "loop_freedom": "Primary paths are shortest paths in either the union or one plane. Backup labels are terminal states and use static SPF forwarding in either an alternate plane or the residual union G-e; the corresponding distance potential strictly decreases at every hop. There is one primary-to-backup state transition and no transition back.",

            "failure_scope": "Guarantee applies to one directly detected primary-path link failure, assuming every plane remains connected. It does not cover multiple simultaneous failures or silent failures without a liveness detector.",

            "state_scope": "Route-specific labels are installed for the active measured flows. State counts must be compared with awareness that the current LA-SPF baseline preinstalls all destination/class routes.",

            "mininet": "Central/offline route computation with static OpenFlow 1.3 rules and local FF groups; this is not distributed Link-State and does not measure controller convergence.",

        },

    }

    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")

    print("Topology:", topology_summary)

    print("PA-SPF assignment summary:", pa_summary)

    print("PA-SPF %d-matrix screen:" % args.screen_trials, screen_summary[0])

    for a in assignments:

        print("  %d->%d mode=%s path=%s stretch=%.3f" %

              (a["src"], a["dst"], a["mode"], a["path"], a["stretch"]))

    if args.screen_only:

        print("Screen-only run complete:", out_dir)

        return

    if os.geteuid() != 0:

        raise RuntimeError("Run Mininet with sudo/root privileges")

    # Imports are delayed so screen-only validation does not require project

    # modules or Mininet.

    import adaptive_mppr

    import potential_ff_mininet as base

    # Verify that this runner's generator remains identical to the current

    # project generator for the selected parameters and seed.

    if not args.topology_json:

        base_graph, base_planes, base_attempts = base.generate_factorized_graph(

            args.switches, args.degree_per_plane, args.planes, args.seed

        )

        union_matches = ({pa.norm_edge(u, v) for u, v in graph.edges()} ==

                         {pa.norm_edge(u, v) for u, v in base_graph.edges()})

        plane_matches = (len(planes) == len(base_planes) and all(

            {pa.norm_edge(u, v) for u, v in planes[i].edges()} ==

            {pa.norm_edge(u, v) for u, v in base_planes[i].edges()}

            for i in range(len(planes))

        ))

        if not union_matches or not plane_matches:

            raise RuntimeError(

                "Generated PFJ union/factors differ from the current project generator"

            )

    sp_routes = base.build_shortest_path_routes(graph, 1, args.seed + 11)

    mppr_routes = base.build_mppr_routes(

        graph, planes, args.classes, args.trees_per_plane, args.seed + 37

    )

    la_routes = adaptive_mppr.build_la_spf_mppr_routes(

        graph, planes, args.classes, 1.5, args.seed + 11

    )

    potentials = base.build_potential_successors(

        graph, planes, la_routes, args.classes, 1.5, args.seed + 11

    )

    la_classes, la_trace = adaptive_mppr.select_flow_classes_greedy(

        graph, la_routes, pairs, [args.flow_demand_mbps] * len(pairs),

        args.bw, args.stretch_cap

    )

    mppr_classes = [i % args.classes for i in range(len(pairs))]

    for binary in ("ovs-ofctl", "iperf3", "ping"):

        base.require_binary(binary)

    net = None

    summary_rows = []

    flow_rows = []

    order_rows = []

    failure_rows = []

    iperf_servers = []

    try:

        net = base.build_mininet(graph, args)

        host_ports, link_ports = base.get_port_maps(net, args.switches)

        iperf_servers = start_iperf_servers(net, graph.nodes(), args.iperf_port)

        policies = ["spf", "ovs_select", "ovs_select_live", "ovs_spf_ff", "mppr4",

                    "la_spf_mppr", "la_spf_potential_ff", "plane_aware_spf",

                    "plane_aware_spf_pff_plane", "plane_aware_spf_pff"]

        print("Running paired packet-level policies:", policies)

        for rep in range(args.repeats):

            order = list(policies)

            random.Random(args.seed + 7919 * (rep + 1)).shuffle(order)

            for order_idx, policy in enumerate(order):

                order_rows.append({

                    "repeat": rep, "execution_order": order_idx,

                    "policy": policy,

                    "pairs": ";".join("%d-%d" % x for x in pairs),

                })

                print("repeat %d/%d: %s" % (rep + 1, args.repeats, policy))

                if policy in ("plane_aware_spf", "plane_aware_spf_pff_plane", "plane_aware_spf_pff"):

                    pff = policy in ("plane_aware_spf_pff_plane", "plane_aware_spf_pff")

                    scope = "plane" if policy == "plane_aware_spf_pff_plane" else "residual_union"

                    summary, flows_out = run_pa_throughput_trial(

                        net, graph, planes, directions, pairs, host_ports, link_ports,

                        base.ovs_ofctl, args, pff, rep, scope

                    )

                else:

                    policy_routes = {"spf": sp_routes, "mppr4": mppr_routes, "la_spf": la_routes}

                    summary, flows_out = base.run_throughput_trial(

                        net, graph, policy, policy_routes, potentials, pairs, la_classes,

                        mppr_classes, host_ports, link_ports, args

                    )

                summary_rows.append(summary)

                flow_rows.extend(flows_out)

                print("  goodput %.2f Mbps, groups=%s, buckets=%s" % (

                    summary.get("aggregate_receiver_goodput_mbps", 0.0),

                    summary.get("group_entries_installed", 0),

                    summary.get("group_buckets_installed", 0),

                ))

        if args.failure_test:

            target_pair = (args.failure_pair_src, args.failure_pair_dst)

            target = next((x for x in assignments if (x["src"], x["dst"]) == target_pair), None)

            if target is None:

                raise ValueError("Failure pair %s is not in the configured workload" % (target_pair,))

            failure_path = list(target["path"])

            eidx = args.failure_edge_index

            if not (0 <= eidx < len(failure_path) - 1):

                raise ValueError("failure-edge-index is outside the selected path")

            failure_edge = pa.norm_edge(failure_path[eidx], failure_path[eidx + 1])

            sp_failure_path = extract_spf_path(sp_routes, target_pair[0], target_pair[1])

            if sp_failure_path != failure_path:

                raise RuntimeError(

                    "For a fair same-route failure comparison, the selected PA-SPF route "

                    "must match legacy SPF. Current PA route=%s, SPF route=%s. "

                    "Choose another failure pair or seed." % (failure_path, sp_failure_path)

                )

            fail_v = failure_path[eidx]

            dst_dist = nx.single_source_shortest_path_length(graph, target_pair[1])

            equal_spf_choices = [u for u in graph.neighbors(fail_v)

                                 if dst_dist[u] == dst_dist[fail_v] - 1]

            print("Testing same-route single-link failure on %s->%s, path=%s, failed=%s, "

                  "equal-cost SPF next-hops at failure switch=%d" %

                  (target_pair[0], target_pair[1], failure_path, failure_edge, len(equal_spf_choices)))

            if len(equal_spf_choices) != 1:

                raise RuntimeError(

                    "The chosen failure switch has %d equal-cost SPF next-hops; "

                    "this case does not isolate the advantage over SPF-FF/SELECT." %

                    len(equal_spf_choices)

                )

            failure_policies = ["spf", "ovs_select_live", "ovs_spf_ff",

                                "plane_aware_spf", "plane_aware_spf_pff_plane",

                                "plane_aware_spf_pff"]

            for r in range(args.failure_repeats):

                policy_order = list(failure_policies)

                random.Random(args.seed + 104729 * (r + 1)).shuffle(policy_order)

                for policy in policy_order:

                    row = run_failure_ping_trial(

                        net, graph, planes, directions, target_pair, failure_edge,

                        host_ports, link_ports, base.ovs_ofctl, base, sp_routes,

                        args, policy, r

                    )

                    failure_rows.append(row)

                    # Persist each completed policy immediately so a later
                    # failure cannot discard already collected measurements.
                    write_csv(out_dir / "failure_results.csv", failure_rows)

                    print("  %s repeat %d: ping_valid=%s loss=%s%% replies_during=%s "
                          "backup_bytes=%s backup_bucket_packets=%s" % (
                        policy, r + 1, row.get("ping_parse_valid"),
                        row.get("ping_loss_pct", ""), row.get("replies_during_failure", ""),
                        row.get("backup_port_tx_bytes_during_failure", ""),
                        row.get("forward_ff_backup_bucket_packet_delta", ""),
                    ))

        write_csv(out_dir / "throughput_summary.csv", summary_rows)

        write_csv(out_dir / "throughput_flows.csv", flow_rows)

        write_csv(out_dir / "policy_execution_order.csv", order_rows)

        write_csv(out_dir / "failure_results.csv", failure_rows)

        print("Results written to", out_dir)

    finally:

        if iperf_servers:

            stop_iperf_servers(iperf_servers)

        if net is not None:

            net.stop()

if __name__ == "__main__":

    main()
