#!/usr/bin/env python3
"""Potential-guided fast-failover experiment for the existing PFJ/LA-SPF-MPPR work.

This is an additive experiment runner. It reuses the current PFJ generator,
LA-SPF-MPPR route generator, and greedy ingress class selector. It does NOT
replace the current centralized/offline control architecture with Per-Plane
Link-State or DSN.

Policies:
  * spf                 : one deterministic shortest-path next hop.
  * ovs_select          : native OVS SELECT over all equal-cost SPF next hops.
  * ovs_select_live     : OVS SELECT with per-bucket watch_port liveness.
  * ovs_spf_ff          : native OpenFlow FF over equal-cost SPF next hops.
  * mppr4               : original MPPR-4, cyclic class assignment.
  * la_spf_mppr         : current LA-SPF-MPPR, one fixed next hop per class.
  * la_spf_potential_ff : same LA-SPF class assignment, but each switch uses an
                          OpenFlow FF group over all tight (potential-preserving)
                          next hops for that destination/class.

The failure experiment compares current LA-SPF-MPPR and Potential-FF on the
same selected flow, class, topology, and failed physical link. It also tests
OVS SELECT with live-port buckets when the failed hop belongs to its SPF DAG.

Run as root on the project's Mininet VM. This script imports the existing
adaptive_mppr.py and mppr_mininet_experiment_la_spf.py from the same directory.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import platform
import random
import re
import statistics
import subprocess
import signal
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Sequence, Tuple, Optional

import networkx as nx

from adaptive_mppr import (
    build_la_spf_mppr_routes,
    select_flow_classes_greedy,
    extract_path as extract_adaptive_path,
    path_stretch as adaptive_path_stretch,
)
from mppr_mininet_experiment_la_spf import (
    generate_factorized_graph,
    build_shortest_path_routes,
    build_mppr_routes,
    build_mininet,
    get_port_maps,
    ovs_ofctl,
    capture_port_counters,
    directional_link_utilization,
    parse_iperf3_details,
    choose_disjoint_pairs,
    norm_edge,
    stable_int,
    require_binary,
)

Node = int
Edge = Tuple[int, int]
RouteTable = Dict[int, List[Dict[int, int]]]

# Group IDs are local to each switch. Keep distinct ranges for group types.
SELECT_GROUP_BASE = 100_000
SELECT_LIVE_GROUP_BASE = 200_000
SPF_FF_GROUP_BASE = 300_000
POTENTIAL_FF_GROUP_BASE = 400_000

# Existing six-flow hotspot workload used in the current PFJ/LA-SPF study.
DEFAULT_HOTSPOT_PAIRS = [(9, 11), (15, 0), (27, 12), (8, 16), (10, 2), (18, 13)]


def write_csv(path: Path, rows: Sequence[dict]) -> None:
    if not rows:
        return
    fields: List[str] = []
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
        pairs = list(DEFAULT_HOTSPOT_PAIRS)
    else:
        pairs = []
        with open(path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                pairs.append((int(row["src"]), int(row["dst"])))
    if not pairs:
        raise ValueError("No traffic pairs were supplied")
    used = set()
    for s, t in pairs:
        if s == t or not (0 <= s < n and 0 <= t < n):
            raise ValueError(f"Invalid source/destination pair {(s, t)} for N={n}")
        if s in used or t in used:
            raise ValueError("The experiment expects node-disjoint source-destination pairs")
        used.update((s, t))
    return pairs


def _edge_plane_map(planes: Sequence[nx.Graph]) -> Dict[Edge, int]:
    result: Dict[Edge, int] = {}
    for p, plane in enumerate(planes):
        for u, v in plane.edges():
            e = norm_edge(u, v)
            if e in result:
                raise ValueError(f"PFJ planes overlap on physical edge {e}")
            result[e] = p
    return result


def build_potential_successors(
    graph: nx.Graph,
    planes: Sequence[nx.Graph],
    routes: RouteTable,
    classes: int,
    epsilon: float,
    seed: int,
) -> Dict[int, List[dict]]:
    """Build the complete tight-successor sets for the existing LA-SPF weights.

    For each destination, this reproduces the weights used by
    adaptive_mppr.build_la_spf_mppr_routes:
      class 0: all edges have weight 1;
      class c>0: weight 1+epsilon if an edge was used by an earlier class or
                is outside preferred plane c mod K; otherwise weight 1.

    B[t,c][v] contains every neighbour u satisfying
        H[t,c](v) = w_c(v,u) + H[t,c](u).
    The existing deterministic parent is kept first in the bucket order.
    """
    if epsilon <= 0:
        raise ValueError("epsilon must be positive")
    plane_of = _edge_plane_map(planes)
    graph_edges = {norm_edge(u, v) for u, v in graph.edges()}
    if set(plane_of) != graph_edges:
        raise ValueError("The supplied planes do not exactly factor the PFJ union graph")

    output: Dict[int, List[dict]] = {}
    nodes = sorted(graph.nodes())
    for dest in nodes:
        used: Counter[Edge] = Counter()
        per_class: List[dict] = []
        for cls in range(classes):
            weighted = nx.Graph()
            weighted.add_nodes_from(nodes)
            if cls == 0:
                for u, v in graph.edges():
                    weighted.add_edge(u, v, weight=1.0)
                distances = dict(nx.single_source_dijkstra_path_length(weighted, dest, weight="weight"))
                parents: Dict[int, int] = {}
                for v in nodes:
                    if v == dest:
                        continue
                    candidates = [u for u in graph.neighbors(v)
                                  if math.isclose(distances[v], 1.0 + distances[u], rel_tol=0.0, abs_tol=1e-9)]
                    candidates.sort(key=lambda u: stable_int(seed, "sp", dest, 0, v, u))
                    if not candidates:
                        raise AssertionError(f"No shortest successor for {v}->{dest}")
                    parents[v] = candidates[0]
            else:
                preferred_plane = cls % len(planes)
                for u, v in graph.edges():
                    e = norm_edge(u, v)
                    penalized = used[e] > 0 or plane_of[e] != preferred_plane
                    weight = 1.0 + epsilon if penalized else 1.0
                    weighted.add_edge(u, v, weight=weight)
                distances, paths = nx.single_source_dijkstra(weighted, dest, weight="weight")
                parents = {v: paths[v][-2] for v in nodes if v != dest}

            all_b: Dict[int, List[int]] = {}
            for v in nodes:
                if v == dest:
                    continue
                tight = [u for u in graph.neighbors(v)
                         if math.isclose(
                             distances[v],
                             float(weighted[v][u]["weight"]) + distances[u],
                             rel_tol=0.0,
                             abs_tol=1e-9,
                         )]
                primary = parents[v]
                if primary not in tight:
                    raise AssertionError(
                        f"Existing LA-SPF parent {v}->{primary} is not tight for destination {dest}, class {cls}"
                    )
                tight.sort(key=lambda u: (u != primary, stable_int(seed, "potential", dest, cls, v, u)))
                all_b[v] = tight

            # The current LA-SPF implementation updates edge reuse using one
            # parent per node/class. Preserve that exact sequence for weights.
            for v, u in parents.items():
                used[norm_edge(v, u)] += 1

            # Strict potential descent verifies loop freedom for every bucket.
            for v, candidates in all_b.items():
                for u in candidates:
                    w = float(weighted[v][u]["weight"])
                    if not distances[u] < distances[v] or not math.isclose(
                        distances[v], w + distances[u], rel_tol=0.0, abs_tol=1e-9
                    ):
                        raise AssertionError("Potential successor does not strictly decrease H")
                if routes[dest][cls][v] != parents[v]:
                    raise AssertionError(
                        f"Potential parent mismatch at dest={dest}, class={cls}, node={v}: "
                        f"route={routes[dest][cls][v]}, reconstructed={parents[v]}"
                    )

            per_class.append({"distance": distances, "parent": parents, "next_hops": all_b})
        output[dest] = per_class
    return output


def follow_potential_path(
    potentials: Dict[int, List[dict]], source: int, dest: int, cls: int,
    failed_edges: Iterable[Edge] = (),
) -> Optional[List[int]]:
    failed = {norm_edge(u, v) for u, v in failed_edges}
    hops = potentials[dest][cls]["next_hops"]
    path = [source]
    seen = {source}
    cur = source
    while cur != dest:
        choices = [u for u in hops[cur] if norm_edge(cur, u) not in failed]
        if not choices:
            return None
        nxt = choices[0]
        if nxt in seen:
            raise AssertionError("A potential-guided path formed a loop")
        path.append(nxt)
        seen.add(nxt)
        cur = nxt
        if len(path) > len(hops) + 1:
            raise AssertionError("Potential-guided path exceeded simple-path bound")
    return path


def potential_diagnostics(
    graph: nx.Graph,
    routes: RouteTable,
    potentials: Dict[int, List[dict]],
    epsilon: float,
) -> Tuple[List[dict], List[dict]]:
    rows: List[dict] = []
    all_rows: List[dict] = []
    n = graph.number_of_nodes()
    classes = len(routes[0])
    for cls in range(classes):
        state_count = multi_count = bucket_count = 0
        route_edge_count = protected_route_edges = 0
        max_bucket = 0
        backup_stretches: List[float] = []
        for dest in sorted(graph.nodes()):
            data = potentials[dest][cls]
            for v, next_hops in data["next_hops"].items():
                state_count += 1
                bucket_count += len(next_hops)
                max_bucket = max(max_bucket, len(next_hops))
                multi_count += len(next_hops) > 1
            for source in sorted(graph.nodes()):
                if source == dest:
                    continue
                path = extract_adaptive_path(routes, source, dest, cls)
                shortest = nx.shortest_path_length(graph, source, dest)
                for v, u in zip(path, path[1:]):
                    route_edge_count += 1
                    if len(data["next_hops"][v]) > 1:
                        protected_route_edges += 1
                        alt = follow_potential_path(potentials, source, dest, cls, [norm_edge(v, u)])
                        if alt is None:
                            raise AssertionError(
                                f"A tight alternative did not provide a route after failing {v}-{u}"
                            )
                        alt_stretch = (len(alt) - 1) / shortest
                        if len(alt) - 1 > (1.0 + epsilon) * shortest + 1e-9:
                            raise AssertionError(
                                f"Backup route violates the weighted stretch bound: {alt}"
                            )
                        backup_stretches.append(alt_stretch)
                # Ensure the all-primary potential path equals current LA-SPF.
                pff_path = follow_potential_path(potentials, source, dest, cls)
                if pff_path != path:
                    raise AssertionError(f"Potential primary path mismatch: {pff_path} != {path}")
        rows.append({
            "class": cls,
            "forwarding_states": state_count,
            "groups_with_multiple_buckets": multi_count,
            "fraction_groups_with_backup": multi_count / max(1, state_count),
            "total_buckets": bucket_count,
            "mean_buckets_per_group": bucket_count / max(1, state_count),
            "max_buckets_in_group": max_bucket,
            "route_edges_over_all_ordered_pairs": route_edge_count,
            "route_edges_with_local_potential_backup": protected_route_edges,
            "single_link_local_backup_coverage": protected_route_edges / max(1, route_edge_count),
            "single_link_backup_cases_checked": len(backup_stretches),
            "backup_stretch_mean": statistics.mean(backup_stretches) if backup_stretches else "",
            "backup_stretch_p95": sorted(backup_stretches)[int(0.95 * (len(backup_stretches) - 1))] if backup_stretches else "",
            "backup_stretch_max": max(backup_stretches) if backup_stretches else "",
        })
    return rows, all_rows


def choose_failure_case(
    graph: nx.Graph,
    pairs: Sequence[Tuple[int, int]],
    classes_for_pairs: Sequence[int],
    routes: RouteTable,
    potentials: Dict[int, List[dict]],
    prefer_nonzero_class: bool = True,
) -> dict:
    candidates = []
    for idx, ((src, dst), cls) in enumerate(zip(pairs, classes_for_pairs)):
        path = extract_adaptive_path(routes, src, dst, cls)
        hops = potentials[dst][cls]["next_hops"]
        for pos, (v, u) in enumerate(zip(path, path[1:])):
            if len(hops[v]) < 2:
                continue
            fail_edge = norm_edge(v, u)
            after = follow_potential_path(potentials, src, dst, cls, [fail_edge])
            if after is None or after == path:
                continue
            shortest = nx.shortest_path_length(graph, src, dst)
            alt_stretch = (len(after) - 1) / shortest
            candidates.append({
                "flow_index": idx,
                "src": src,
                "dst": dst,
                "class": cls,
                "failed_at_switch": v,
                "primary_next_hop": u,
                "failed_edge": fail_edge,
                "primary_path": path,
                "predicted_backup_path": after,
                "primary_stretch": (len(path) - 1) / shortest,
                "backup_stretch": alt_stretch,
                "class_nonzero": cls > 0,
            })
    if not candidates:
        raise RuntimeError(
            "The selected workload has no route edge with a second tight potential successor. "
            "No meaningful Potential-FF Mininet test can be formed on this topology/workload. "
            "Change --seed or --pairs-file; do not silently substitute an unproved detour."
        )
    if prefer_nonzero_class:
        nonzero = [x for x in candidates if x["class_nonzero"]]
        if nonzero:
            candidates = nonzero
    # Prefer longer affected paths only as a deterministic test-selection rule.
    return sorted(candidates, key=lambda x: (-x["backup_stretch"], -len(x["primary_path"]), x["flow_index"]))[0]


def _clear_switch(switch_name: str) -> None:
    ovs_ofctl(["del-flows", switch_name])
    ovs_ofctl(["del-groups", switch_name])


def _add_switch_tables(
    switch_name: str,
    flow_lines: Sequence[str],
    group_lines: Sequence[str] = (),
) -> None:
    _clear_switch(switch_name)
    if group_lines:
        ovs_ofctl(["add-groups", switch_name, "-"], input_text="\n".join(group_lines) + "\n")
    ovs_ofctl(["add-flows", switch_name, "-"], input_text="\n".join(flow_lines) + "\n")


def _select_gid(base: int, n: int, dest: int, sw: int) -> int:
    return base + dest * n + sw


def _class_gid(base: int, n: int, classes: int, dest: int, cls: int, sw: int) -> int:
    return base + (dest * classes + cls) * n + sw


def install_spf(
    graph: nx.Graph, routes: RouteTable, host_ports: Mapping[int, int],
    link_ports: Mapping[Tuple[int, int], int],
) -> dict:
    n = graph.number_of_nodes()
    flow_lines: Dict[int, List[str]] = {sw: ["priority=0,actions=drop"] for sw in graph.nodes()}
    count = 0
    for dest in sorted(graph.nodes()):
        dst_ip = f"10.0.0.{dest + 1}"
        for sw in sorted(graph.nodes()):
            if sw == dest:
                actions = f"output:{host_ports[sw]}"
            else:
                nh = routes[dest][0][sw]
                actions = f"output:{link_ports[(sw, nh)]}"
            flow_lines[sw].append(f"priority=200,ip,nw_dst={dst_ip},actions={actions}")
            count += 1
    for sw in sorted(graph.nodes()):
        _add_switch_tables(f"s{sw + 1}", flow_lines[sw])
    return {"flow_entries": count + n, "group_entries": 0, "group_buckets": 0}


def install_select_ecmp(
    graph: nx.Graph,
    host_ports: Mapping[int, int],
    link_ports: Mapping[Tuple[int, int], int],
    live_buckets: bool = False,
) -> dict:
    """Install one true OVS SELECT group per switch/destination.

    live_buckets=True adds watch_port to each SELECT bucket. OVS permits
    watch_port on SELECT groups; this is a live-bucket SELECT baseline, not an
    OpenFlow type=ff group. The distinction is kept explicit in result labels.
    """
    n = graph.number_of_nodes()
    base = SELECT_LIVE_GROUP_BASE if live_buckets else SELECT_GROUP_BASE
    distances_by_dest = {
        d: dict(nx.single_source_shortest_path_length(graph, d)) for d in graph.nodes()
    }
    flow_lines: Dict[int, List[str]] = {sw: ["priority=0,actions=drop"] for sw in graph.nodes()}
    group_lines: Dict[int, List[str]] = {sw: [] for sw in graph.nodes()}
    total_buckets = 0
    flow_count = group_count = 0

    for dest in sorted(graph.nodes()):
        dst_ip = f"10.0.0.{dest + 1}"
        for sw in sorted(graph.nodes()):
            if sw == dest:
                flow_lines[sw].append(f"priority=200,ip,nw_dst={dst_ip},actions=output:{host_ports[sw]}")
                flow_count += 1
                continue
            dsw = distances_by_dest[dest][sw]
            next_hops = [u for u in graph.neighbors(sw) if distances_by_dest[dest][u] == dsw - 1]
            next_hops.sort(key=lambda u: stable_int(20261219, "select", dest, sw, u))
            if not next_hops:
                raise AssertionError(f"No SPF ECMP next-hop for {sw}->{dest}")
            if len(next_hops) == 1:
                action = f"output:{link_ports[(sw, next_hops[0])] }"
            else:
                gid = _select_gid(base, n, dest, sw)
                bucket_parts = []
                for u in next_hops:
                    port = link_ports[(sw, u)]
                    watch = f"watch_port={port}," if live_buckets else ""
                    bucket_parts.append(f"bucket=weight=1,{watch}actions=output:{port}")
                group_lines[sw].append(f"group_id={gid},type=select," + ",".join(bucket_parts))
                action = f"group:{gid}"
                group_count += 1
                total_buckets += len(next_hops)
            flow_lines[sw].append(f"priority=200,ip,nw_dst={dst_ip},actions={action}")
            flow_count += 1

    for sw in sorted(graph.nodes()):
        _add_switch_tables(f"s{sw + 1}", flow_lines[sw], group_lines[sw])
    return {"flow_entries": flow_count + n, "group_entries": group_count, "group_buckets": total_buckets}



def install_spf_ff(
    graph: nx.Graph,
    routes: RouteTable,
    host_ports: Mapping[int, int],
    link_ports: Mapping[Tuple[int, int], int],
) -> dict:
    """Native OpenFlow type=ff groups over equal-hop shortest next hops.

    The deterministic SPF parent is bucket 1. Remaining equal-cost SPF next
    hops are local fast-failover buckets; all strictly decrease hop distance.
    """
    n = graph.number_of_nodes()
    distances_by_dest = {
        d: dict(nx.single_source_shortest_path_length(graph, d)) for d in graph.nodes()
    }
    flow_lines: Dict[int, List[str]] = {sw: ["priority=0,actions=drop"] for sw in graph.nodes()}
    group_lines: Dict[int, List[str]] = {sw: [] for sw in graph.nodes()}
    group_count = bucket_count = flow_count = 0
    for dest in sorted(graph.nodes()):
        dst_ip = f"10.0.0.{dest + 1}"
        for sw in sorted(graph.nodes()):
            if sw == dest:
                flow_lines[sw].append(f"priority=200,ip,nw_dst={dst_ip},actions=output:{host_ports[sw]}")
                flow_count += 1
                continue
            dsw = distances_by_dest[dest][sw]
            nhs = [u for u in graph.neighbors(sw) if distances_by_dest[dest][u] == dsw - 1]
            primary = routes[dest][0][sw]
            nhs.sort(key=lambda u: (u != primary, stable_int(20261219, "spf_ff", dest, sw, u)))
            if len(nhs) == 1:
                action = f"output:{link_ports[(sw, nhs[0])] }"
            else:
                gid = _select_gid(SPF_FF_GROUP_BASE, n, dest, sw)
                buckets = []
                for nh in nhs:
                    port = link_ports[(sw, nh)]
                    buckets.append(f"bucket=watch_port={port},actions=output:{port}")
                group_lines[sw].append(f"group_id={gid},type=ff," + ",".join(buckets))
                action = f"group:{gid}"
                group_count += 1
                bucket_count += len(nhs)
            flow_lines[sw].append(f"priority=200,ip,nw_dst={dst_ip},actions={action}")
            flow_count += 1
    for sw in sorted(graph.nodes()):
        _add_switch_tables(f"s{sw + 1}", flow_lines[sw], group_lines[sw])
    return {"flow_entries": flow_count + n, "group_entries": group_count, "group_buckets": bucket_count}

def install_class_routes(
    graph: nx.Graph,
    routes: RouteTable,
    pairs: Sequence[Tuple[int, int]],
    classes_for_pairs: Sequence[int],
    host_ports: Mapping[int, int],
    link_ports: Mapping[Tuple[int, int], int],
    policy: str,
    vlan_base: int,
) -> dict:
    """Install fixed one-next-hop-per-class forwarding (current LA-SPF or MPPR)."""
    n = graph.number_of_nodes()
    classes = len(routes[0])
    flow_lines: Dict[int, List[str]] = {sw: ["priority=0,actions=drop"] for sw in graph.nodes()}
    flow_count = 0
    for dest in sorted(graph.nodes()):
        dst_ip = f"10.0.0.{dest + 1}"
        for cls in range(classes):
            vlan = vlan_base + cls
            vlan_match = f"0x{0x1000 | vlan:04x}"
            for sw in sorted(graph.nodes()):
                if sw == dest:
                    actions = f"pop_vlan,output:{host_ports[sw]}"
                else:
                    nh = routes[dest][cls][sw]
                    actions = f"output:{link_ports[(sw, nh)]}"
                flow_lines[sw].append(
                    f"priority=200,vlan_vid={vlan_match},ip,nw_dst={dst_ip},actions={actions}"
                )
                flow_count += 1

    # The flow's class is selected at ingress and remains fixed end-to-end.
    for (a, b), cls in zip(pairs, classes_for_pairs):
        vlan = vlan_base + int(cls)
        vlan_set = f"0x{0x1000 | vlan:04x}"
        for source, dest in ((a, b), (b, a)):
            src_ip = f"10.0.0.{source + 1}"
            dst_ip = f"10.0.0.{dest + 1}"
            nh = routes[dest][int(cls)][source]
            out_port = link_ports[(source, nh)]
            flow_lines[source].append(
                f"priority=400,in_port={host_ports[source]},ip,nw_src={src_ip},nw_dst={dst_ip},"
                f"actions=push_vlan:0x8100,set_field:{vlan_set}->vlan_vid,output:{out_port}"
            )
            flow_count += 1

    for sw in sorted(graph.nodes()):
        _add_switch_tables(f"s{sw + 1}", flow_lines[sw])
    return {"flow_entries": flow_count + n, "group_entries": 0, "group_buckets": 0}


def install_potential_ff(
    graph: nx.Graph,
    routes: RouteTable,
    potentials: Dict[int, List[dict]],
    pairs: Sequence[Tuple[int, int]],
    classes_for_pairs: Sequence[int],
    host_ports: Mapping[int, int],
    link_ports: Mapping[Tuple[int, int], int],
    vlan_base: int,
) -> dict:
    """Install one type=ff group per (switch,destination,class)."""
    n = graph.number_of_nodes()
    classes = len(routes[0])
    flow_lines: Dict[int, List[str]] = {sw: ["priority=0,actions=drop"] for sw in graph.nodes()}
    group_lines: Dict[int, List[str]] = {sw: [] for sw in graph.nodes()}
    flow_count = group_count = bucket_count = 0

    for dest in sorted(graph.nodes()):
        dst_ip = f"10.0.0.{dest + 1}"
        for cls in range(classes):
            vlan = vlan_base + cls
            vlan_match = f"0x{0x1000 | vlan:04x}"
            for sw in sorted(graph.nodes()):
                if sw == dest:
                    actions = f"pop_vlan,output:{host_ports[sw]}"
                else:
                    next_hops = potentials[dest][cls]["next_hops"][sw]
                    if not next_hops:
                        raise AssertionError(f"Empty potential successor set at {sw}->{dest}, class {cls}")
                    if len(next_hops) == 1:
                        actions = f"output:{link_ports[(sw, next_hops[0])] }"
                    else:
                        gid = _class_gid(POTENTIAL_FF_GROUP_BASE, n, classes, dest, cls, sw)
                        buckets = []
                        for nh in next_hops:
                            port = link_ports[(sw, nh)]
                            buckets.append(f"bucket=watch_port={port},actions=output:{port}")
                        group_lines[sw].append(f"group_id={gid},type=ff," + ",".join(buckets))
                        actions = f"group:{gid}"
                        group_count += 1
                        bucket_count += len(next_hops)
                flow_lines[sw].append(
                    f"priority=200,vlan_vid={vlan_match},ip,nw_dst={dst_ip},actions={actions}"
                )
                flow_count += 1

    for (a, b), cls in zip(pairs, classes_for_pairs):
        vlan = vlan_base + int(cls)
        vlan_set = f"0x{0x1000 | vlan:04x}"
        for source, dest in ((a, b), (b, a)):
            src_ip = f"10.0.0.{source + 1}"
            dst_ip = f"10.0.0.{dest + 1}"
            source_hops = potentials[dest][int(cls)]["next_hops"][source]
            if len(source_hops) == 1:
                forward_action = f"output:{link_ports[(source, source_hops[0])] }"
            else:
                gid = _class_gid(POTENTIAL_FF_GROUP_BASE, n, classes, dest, int(cls), source)
                forward_action = f"group:{gid}"
            flow_lines[source].append(
                f"priority=400,in_port={host_ports[source]},ip,nw_src={src_ip},nw_dst={dst_ip},"
                f"actions=push_vlan:0x8100,set_field:{vlan_set}->vlan_vid,{forward_action}"
            )
            flow_count += 1

    for sw in sorted(graph.nodes()):
        _add_switch_tables(f"s{sw + 1}", flow_lines[sw], group_lines[sw])
    return {"flow_entries": flow_count + n, "group_entries": group_count, "group_buckets": bucket_count}



def install_single_flow_spf_policy(graph, routes, potentials, pair, cls, host_ports, link_ports, kind):
    if kind == "ovs_spf_ff":
        return install_spf_ff(graph, routes["spf"], host_ports, link_ports)
    if kind == "ovs_select_live":
        return install_select_ecmp(graph, host_ports, link_ports, live_buckets=True)
    raise ValueError(kind)

def install_single_flow_class_policy(
    graph: nx.Graph, routes: RouteTable, potentials: Dict[int, List[dict]],
    pair: Tuple[int, int], cls: int, host_ports, link_ports, use_ff: bool,
) -> dict:
    pairs = [pair]
    classes = [cls]
    if use_ff:
        return install_potential_ff(graph, routes, potentials, pairs, classes,
                                     host_ports, link_ports, vlan_base=600)
    return install_class_routes(graph, routes, pairs, classes, host_ports, link_ports,
                                 policy="la_spf_mppr", vlan_base=500)


def find_mininet_link(net, u: int, v: int):
    names = {f"s{u + 1}", f"s{v + 1}"}
    for link in net.links:
        n1, n2 = link.intf1.node.name, link.intf2.node.name
        if {n1, n2} == names:
            i_u = link.intf1 if n1 == f"s{u + 1}" else link.intf2
            i_v = link.intf1 if n1 == f"s{v + 1}" else link.intf2
            return i_u, i_v
    raise RuntimeError(f"Could not find Mininet switch link {u}<->{v}")


def parse_ping_results(output: str) -> dict:
    successes: List[float] = []
    for line in output.splitlines():
        if "bytes from" not in line:
            continue
        m = re.search(r"^\[\s*(\d+(?:\.\d+)?)\s*\]", line)
        if m:
            successes.append(float(m.group(1)))
    sent = received = None
    loss = None
    m = re.search(r"(\d+) packets transmitted,\s*(\d+) (?:packets )?received,\s*([\d.]+)% packet loss", output)
    if m:
        sent, received, loss = int(m.group(1)), int(m.group(2)), float(m.group(3))
    return {"reply_timestamps_epoch": successes, "ping_sent": sent, "ping_received": received, "ping_loss_pct": loss}


def run_failure_trial(
    net,
    graph: nx.Graph,
    routes: RouteTable,
    potentials: Dict[int, List[dict]],
    pair: Tuple[int, int],
    cls: int,
    failed_edge: Edge,
    host_ports,
    link_ports,
    use_ff: bool,
    label: str,
    args: argparse.Namespace,
) -> dict:
    src, dst = pair
    if use_ff:
        installed = install_single_flow_class_policy(graph, routes, potentials, pair, cls,
                                                     host_ports, link_ports, True)
    else:
        installed = install_single_flow_class_policy(graph, routes, potentials, pair, cls,
                                                     host_ports, link_ports, False)
    time.sleep(0.5)

    source = net.get(f"h{src + 1}")
    dest_ip = f"10.0.0.{dst + 1}"
    ping_proc = source.popen(
        ["ping", "-n", "-D", "-i", str(args.ping_interval), "-w",
         str(args.failure_duration + 5), dest_ip],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    iperf_proc = source.popen(
        ["iperf3", "-c", dest_ip, "-p", str(args.iperf_port),
         "-t", str(args.failure_duration), "-J"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )

    time.sleep(args.failure_warmup)
    u, v = failed_edge
    route_path = extract_adaptive_path(routes, src, dst, cls)
    failed_at = None
    failed_next = None
    for x, y in zip(route_path, route_path[1:]):
        if norm_edge(x, y) == norm_edge(u, v):
            failed_at, failed_next = x, y
            break
    if failed_at is None:
        raise RuntimeError(f"Selected failed edge {failed_edge} is not on the selected LA-SPF primary path")
    intf_u, intf_v = find_mininet_link(net, u, v)
    before = capture_port_counters(args.switches)
    failure_epoch = time.time()
    # Bring both switch-facing veth ends down to model a physical link failure.
    intf_u.ifconfig("down")
    intf_v.ifconfig("down")
    time.sleep(0.25)
    desc = ovs_ofctl(["dump-ports-desc", f"s{failed_at + 1}"])
    port_u = link_ports[(failed_at, failed_next)]
    desc_lines = desc.splitlines()
    port_block = []
    in_port_block = False
    for line in desc_lines:
        if re.match(rf"\s*{port_u}\(", line) or re.match(rf"\s*port\s+{port_u}\b", line):
            in_port_block = True
            port_block.append(line)
            continue
        if in_port_block and re.match(r"\s*\d+(?:\([^)]*\))?:", line):
            break
        if in_port_block:
            port_block.append(line)
    port_state_seen = "LINK_DOWN" in "\n".join(port_block)

    try:
        iperf_output, _ = iperf_proc.communicate(timeout=args.failure_duration + 25)
        iperf_rc = iperf_proc.returncode
    except subprocess.TimeoutExpired:
        iperf_proc.kill()
        iperf_output, _ = iperf_proc.communicate()
        iperf_rc = iperf_proc.returncode
    try:
        if ping_proc.poll() is None:
            ping_proc.send_signal(signal.SIGINT)
        ping_output, _ = ping_proc.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        ping_proc.kill()
        ping_output, _ = ping_proc.communicate()

    after = capture_port_counters(args.switches)
    # Restore the testbed link before the next policy.
    intf_u.ifconfig("up")
    intf_v.ifconfig("up")
    time.sleep(0.75)

    bps = received = retrans = None
    iperf_error = ""
    if iperf_output.strip().startswith("{") or "{\n" in iperf_output:
        try:
            bps, received, retrans = parse_iperf3_details(iperf_output)
        except Exception as exc:
            iperf_error = str(exc)
    else:
        iperf_error = iperf_output[-1000:]

    ping = parse_ping_results(ping_output)
    successes = ping["reply_timestamps_epoch"]
    first_after = min((x for x in successes if x >= failure_epoch), default=None)
    last_before = max((x for x in successes if x < failure_epoch), default=None)
    recovery = (first_after - failure_epoch) if first_after is not None else None
    outage_gap = (first_after - last_before) if first_after is not None and last_before is not None else None

    backup_bytes = 0
    backup_nh = None
    if use_ff:
        # Identify the next FF bucket after the failed primary hop.
        if failed_at is not None:
            cand = potentials[dst][cls]["next_hops"][failed_at]
            alternatives = [x for x in cand if norm_edge(failed_at, x) != norm_edge(*failed_edge)]
            if alternatives:
                backup_nh = alternatives[0]
                backup_port = link_ports[(failed_at, backup_nh)]
                backup_bytes = max(0, after.get((failed_at, backup_port), 0) - before.get((failed_at, backup_port), 0))

    return {
        "policy": label,
        "src": src,
        "dst": dst,
        "class": cls,
        "failed_edge": f"{u}-{v}",
        "failed_at_switch": failed_at,
        "primary_path": "-".join(map(str, extract_adaptive_path(routes, src, dst, cls))),
        "predicted_pff_path": "-".join(map(str, follow_potential_path(potentials, src, dst, cls, [failed_edge]) or [])),
        "predicted_backup_next_hop": backup_nh if backup_nh is not None else "",
        "backup_port_tx_bytes": backup_bytes,
        "link_down_seen_by_ovs": port_state_seen,
        "failure_duration_s": args.failure_duration,
        "failure_recovery_latency_s": recovery if recovery is not None else "",
        "last_pre_failure_ping_epoch": last_before if last_before is not None else "",
        "first_post_failure_ping_epoch": first_after if first_after is not None else "",
        "pre_to_post_ping_gap_s": outage_gap if outage_gap is not None else "",
        "ping_sent": ping["ping_sent"] if ping["ping_sent"] is not None else "",
        "ping_received": ping["ping_received"] if ping["ping_received"] is not None else "",
        "ping_loss_pct_total_trial": ping["ping_loss_pct"] if ping["ping_loss_pct"] is not None else "",
        "receiver_goodput_mbps": bps / 1e6 if bps is not None else "",
        "receiver_bytes": received if received is not None else "",
        "sender_retransmits": retrans if retrans is not None else "",
        "iperf_exit_code": iperf_rc,
        "iperf_parse_error": iperf_error,
        "installed_flow_entries": installed["flow_entries"],
        "installed_group_entries": installed["group_entries"],
        "installed_group_buckets": installed["group_buckets"],
    }


def run_throughput_trial(
    net, graph, policy: str, routes, potentials, pairs, la_classes,
    mppr_classes, host_ports, link_ports, args,
) -> Tuple[dict, List[dict]]:
    if policy == "spf":
        state = install_spf(graph, routes["spf"], host_ports, link_ports)
        classes_used = [0] * len(pairs)
    elif policy == "ovs_select":
        state = install_select_ecmp(graph, host_ports, link_ports, live_buckets=False)
        classes_used = [""] * len(pairs)
    elif policy == "ovs_select_live":
        state = install_select_ecmp(graph, host_ports, link_ports, live_buckets=True)
        classes_used = [""] * len(pairs)
    elif policy == "ovs_spf_ff":
        state = install_spf_ff(graph, routes["spf"], host_ports, link_ports)
        classes_used = [0] * len(pairs)
    elif policy == "mppr4":
        state = install_class_routes(graph, routes["mppr4"], pairs, mppr_classes,
                                     host_ports, link_ports, policy, vlan_base=300)
        classes_used = list(mppr_classes)
    elif policy == "la_spf_mppr":
        state = install_class_routes(graph, routes["la_spf"], pairs, la_classes,
                                     host_ports, link_ports, policy, vlan_base=400)
        classes_used = list(la_classes)
    elif policy == "la_spf_potential_ff":
        state = install_potential_ff(graph, routes["la_spf"], potentials, pairs, la_classes,
                                     host_ports, link_ports, vlan_base=400)
        classes_used = list(la_classes)
    else:
        raise ValueError(policy)
    time.sleep(0.5)

    before = capture_port_counters(args.switches)
    start = time.monotonic()
    procs = []
    for idx, (src, dst) in enumerate(pairs):
        host = net.get(f"h{src + 1}")
        p = host.popen(
            ["iperf3", "-c", f"10.0.0.{dst + 1}", "-p", str(args.iperf_port),
             "-t", str(args.duration), "-J"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        procs.append((idx, src, dst, p))

    rows = []
    for idx, src, dst, proc in procs:
        try:
            out, _ = proc.communicate(timeout=args.duration + 30)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, _ = proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError(f"iperf3 failed for {src}->{dst}: {out[-1500:]}")
        bps, byte_count, retrans = parse_iperf3_details(out)
        row = {
            "policy": policy,
            "flow_index": idx,
            "src": src,
            "dst": dst,
            "class": classes_used[idx],
            "receiver_goodput_mbps": bps / 1e6,
            "receiver_bytes": byte_count,
            "sender_retransmits": retrans,
        }
        if policy in ("spf", "mppr4", "la_spf_mppr", "la_spf_potential_ff"):
            if policy == "spf":
                table, route_cls = routes["spf"], 0
            elif policy == "mppr4":
                table, route_cls = routes["mppr4"], int(mppr_classes[idx])
            else:
                table, route_cls = routes["la_spf"], int(la_classes[idx])
            path = extract_adaptive_path(table, src, dst, route_cls)
            shortest = nx.shortest_path_length(graph, src, dst)
            row.update({"primary_path": "-".join(map(str, path)),
                        "primary_hops": len(path) - 1,
                        "primary_stretch": (len(path) - 1) / shortest})
        else:
            row.update({"primary_path": "", "primary_hops": "", "primary_stretch": ""})
        rows.append(row)

    elapsed = time.monotonic() - start
    after = capture_port_counters(args.switches)
    max_util, mean_active_util, active_dirs = directional_link_utilization(
        before, after, graph, {}, link_ports, args.bw, elapsed
    )
    total_bps = sum(float(r["receiver_goodput_mbps"]) for r in rows)
    summary = {
        "policy": policy,
        "flows": len(pairs),
        "aggregate_receiver_goodput_mbps": total_bps,
        "mean_flow_goodput_mbps": statistics.mean([r["receiver_goodput_mbps"] for r in rows]),
        "max_directional_link_util_pct": max_util,
        "mean_active_directional_link_util_pct": mean_active_util,
        "active_link_directions": active_dirs,
        "wall_seconds": elapsed,
        "flow_entries_installed": state["flow_entries"],
        "group_entries_installed": state["group_entries"],
        "group_buckets_installed": state["group_buckets"],
    }
    return summary, rows


def write_manifest(path: Path, args, generation, la_classes, potentials_diag, failure_case):
    doc = {
        "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "python": sys.version,
        "platform": platform.platform(),
        "networkx": nx.__version__,
        "parameters": vars(args),
        "topology": generation,
        "la_spf_hotspot_class_assignment": list(la_classes),
        "potential_ff_failure_case": failure_case,
        "potential_diagnostics": potentials_diag,
        "method_notes": {
            "research_alignment": "This is an additive evaluation of the existing PFJ + centralized/offline LA-SPF-MPPR work. It does not implement Per-Plane Link-State or DSN.",
            "la_spf_mppr": "Uses the existing adaptive_mppr.py route generation and greedy flow-class selection without changing their weights, epsilon, or normal-operation stretch cap.",
            "potential_ff": "For every destination/class/switch, the FF group contains all neighbours satisfying H(v)=w(v,u)+H(u). The existing parent is bucket 1; alternatives follow in deterministic order. The class VLAN is unchanged end-to-end.",
            "proof_scope": "Every installed FF bucket strictly decreases the same positive weighted potential H for the fixed destination/class. Hence switching among these buckets cannot create a forwarding loop. The hop-stretch guarantee is the weighted bound <=(1+epsilon)*d_G; exact backup stretch is measured separately. The normal ingress class selector still enforces its existing stretch_cap only on the primary route.",
            "failure_scope": "The Mininet failure test is a directly detected switch-port/link-down event. It does not claim recovery from silent remote failures without BFD or another liveness mechanism.",
            "select_baseline": "ovs_select is a native OVS SELECT group over all equal-hop shortest next hops. ovs_select_live adds watch_port to SELECT buckets; it is a live-bucket SELECT variant, not an OpenFlow type=ff group. ovs_spf_ff is a separate type=ff group over equal-hop shortest next hops.",
            "control_plane": "Central offline route computation and static OpenFlow 1.3 flow/group installation. No distributed control-plane convergence is measured.",
            "mininet_scope": "Mininet/OVS emulation, not physical-switch hardware results. TCP throughput is measured without concurrent ping; ping is only run in the separate controlled-failure trial.",
        },
    }
    path.write_text(json.dumps(doc, indent=2, default=str), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--switches", type=int, default=30)
    parser.add_argument("--planes", type=int, default=2)
    parser.add_argument("--degree-per-plane", type=int, default=3)
    parser.add_argument("--classes", type=int, default=4)
    parser.add_argument("--trees-per-plane", type=int, default=8)
    parser.add_argument("--pairs-file", default=None, help="CSV with src,dst; defaults to the existing six-flow hotspot workload")
    parser.add_argument("--seed", type=int, default=20261219)
    parser.add_argument("--bw", type=float, default=100.0)
    parser.add_argument("--delay", default="1ms")
    parser.add_argument("--max-queue-size", type=int, default=100)
    parser.add_argument("--duration", type=int, default=10)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--failure-repeats", type=int, default=3)
    parser.add_argument("--flow-demand-mbps", type=float, default=90.0)
    parser.add_argument("--route-epsilon", type=float, default=1.5)
    parser.add_argument("--stretch-cap", type=float, default=1.25)
    parser.add_argument("--iperf-port", type=int, default=5201)
    parser.add_argument("--failure-duration", type=int, default=15)
    parser.add_argument("--failure-warmup", type=float, default=3.0)
    parser.add_argument("--ping-interval", type=float, default=0.05)
    parser.add_argument("--out", default="potential_ff_mininet_results")
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--skip-failure-test", action="store_true")
    parser.add_argument("--skip-mppr4", action="store_true")
    parser.add_argument("--skip-select-live", action="store_true")
    args = parser.parse_args()

    if args.switches % 2 or args.switches < 12:
        parser.error("--switches must be even and >= 12 for the current default PFJ generator")
    if args.classes != 4:
        parser.error("The current research implementation expects exactly four route classes")
    if args.route_epsilon <= 0 or args.stretch_cap < 1 or args.bw <= 0:
        parser.error("epsilon and bandwidth must be positive; stretch-cap must be >= 1")
    if args.duration < 1 or args.repeats < 1 or args.failure_repeats < 1 or args.failure_duration < 5 or args.failure_warmup <= 0:
        parser.error("invalid duration or failure timing")

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    pairs = load_pairs(args.pairs_file, args.switches)

    print("[1/5] Generating the same PFJ topology and current route families...")
    graph, planes, factor_attempts = generate_factorized_graph(
        args.switches, args.degree_per_plane, args.planes, args.seed
    )
    sp_routes = build_shortest_path_routes(graph, 1, args.seed + 11)
    mppr_routes = build_mppr_routes(graph, planes, args.classes, args.trees_per_plane, args.seed + 37)
    la_routes = build_la_spf_mppr_routes(graph, planes, args.classes, args.route_epsilon, args.seed + 11)
    all_routes = {"spf": sp_routes, "mppr4": mppr_routes, "la_spf": la_routes}

    print("[2/5] Constructing tight potential successor sets and checking invariants...")
    potentials = build_potential_successors(
        graph, planes, la_routes, args.classes, args.route_epsilon, args.seed + 11
    )
    diag_rows, _ = potential_diagnostics(graph, la_routes, potentials, args.route_epsilon)
    write_csv(out_dir / "potential_successor_diagnostics.csv", diag_rows)

    # Same current greedy ingress selector as in the LA-SPF-MPPR work.
    la_classes, assignment_trace = select_flow_classes_greedy(
        graph, la_routes, pairs,
        [args.flow_demand_mbps] * len(pairs),
        args.bw, args.stretch_cap,
    )
    assignment_rows = []
    for row in assignment_trace:
        assignment_rows.append({**row, "path": "-".join(map(str, row["path"]))})
    write_csv(out_dir / "la_spf_class_assignments.csv", assignment_rows)

    generation = {
        "factor_attempts": factor_attempts,
        "nodes": graph.number_of_nodes(),
        "edges": graph.number_of_edges(),
        "degree": args.planes * args.degree_per_plane,
        "planes": args.planes,
        "degree_per_plane": args.degree_per_plane,
        "connected": nx.is_connected(graph),
        "edge_disjoint_factors": True,
    }
    failure_case = None
    if not args.skip_failure_test:
        try:
            failure_case = choose_failure_case(graph, pairs, la_classes, la_routes, potentials)
        except RuntimeError as exc:
            print(f"  WARNING: failure case not available: {exc}")

    # Write the graph in the same format as the existing Mininet experiment.
    edge_rows = []
    for plane_idx, plane in enumerate(planes):
        for u, v in sorted(norm_edge(a, b) for a, b in plane.edges()):
            edge_rows.append({"plane": plane_idx, "u": u, "v": v})
    write_csv(out_dir / "topology_edges.csv", edge_rows)
    (out_dir / "topology.json").write_text(json.dumps({
        "nodes": sorted(graph.nodes()),
        "edges": [list(norm_edge(u, v)) for u, v in sorted(graph.edges())],
        "degree": dict(graph.degree()),
        "planes": [{"plane": i, "edges": [list(norm_edge(u, v)) for u, v in sorted(p.edges())]} for i, p in enumerate(planes)],
    }, indent=2), encoding="utf-8")

    print(f"  topology: N={graph.number_of_nodes()}, E={graph.number_of_edges()}, degree={args.planes * args.degree_per_plane}")
    print(f"  factor rejection attempts: {factor_attempts}")
    print(f"  hotspot pairs: {pairs}")
    print(f"  LA-SPF classes: {la_classes}")
    for row in diag_rows:
        print(f"  class {row['class']}: multi-bucket groups={row['fraction_groups_with_backup']:.3f}, "
              f"route-edge local backup coverage={row['single_link_local_backup_coverage']:.3f}, "
              f"mean buckets={row['mean_buckets_per_group']:.3f}")
    if failure_case:
        print(f"  failure case: flow {failure_case['src']}->{failure_case['dst']} class {failure_case['class']}, "
              f"edge {failure_case['failed_edge']}, primary={failure_case['primary_path']}, "
              f"predicted backup={failure_case['predicted_backup_path']}, "
              f"backup stretch={failure_case['backup_stretch']:.3f}")
    write_manifest(out_dir / "manifest.json", args, generation, la_classes, diag_rows, failure_case)

    if args.validate_only:
        print(f"Offline validation completed. Results: {out_dir}")
        return

    if os.geteuid() != 0:
        raise RuntimeError("Run Mininet with sudo/root privileges")
    for binary in ("ovs-ofctl", "iperf3", "ping"):
        require_binary(binary)

    print("[3/5] Starting Mininet/OVS...")
    net = None
    summary_rows: List[dict] = []
    flow_rows: List[dict] = []
    order_rows: List[dict] = []
    failure_rows: List[dict] = []
    try:
        net = build_mininet(graph, args)
        host_ports, link_ports = get_port_maps(net, args.switches)
        for u in sorted(graph.nodes()):
            net.get(f"h{u + 1}").cmd(f"iperf3 -s -p {args.iperf_port} -D")
        time.sleep(1.0)

        policies = ["spf", "ovs_select", "ovs_spf_ff"]
        if not args.skip_select_live:
            policies.append("ovs_select_live")
        if not args.skip_mppr4:
            policies.append("mppr4")
        policies.extend(["la_spf_mppr", "la_spf_potential_ff"])
        print("[4/5] Running matched normal-operation throughput trials...")
        for rep in range(args.repeats):
            order = list(policies)
            random.Random(args.seed + 7919 * (rep + 1)).shuffle(order)
            for order_idx, policy in enumerate(order):
                order_rows.append({"repeat": rep, "execution_order": order_idx,
                                   "policy": policy,
                                   "pairs": ";".join(f"{a}-{b}" for a, b in pairs)})
                # Same workload pairs for every policy and repetition. The
                # LA-SPF class assignment remains the existing greedy policy;
                # MPPR's old cyclic assignment varies deterministically by rep.
                mppr_classes = [(idx + rep) % args.classes for idx in range(len(pairs))]
                print(f"  repeat {rep + 1}/{args.repeats}: running {policy}...")
                summary, flows = run_throughput_trial(
                    net, graph, policy, all_routes, potentials, pairs, la_classes,
                    mppr_classes, host_ports, link_ports, args,
                )
                summary["repeat"] = rep
                for row in flows:
                    row["repeat"] = rep
                summary_rows.append(summary)
                flow_rows.extend(flows)
                print(f"    aggregate receiver goodput={summary['aggregate_receiver_goodput_mbps']:.1f} Mbit/s; "
                      f"flow/group entries={summary['flow_entries_installed']}/{summary['group_entries_installed']}")

        write_csv(out_dir / "throughput_summary.csv", summary_rows)
        write_csv(out_dir / "throughput_flows.csv", flow_rows)
        write_csv(out_dir / "policy_execution_order.csv", order_rows)

        if failure_case and not args.skip_failure_test:
            print("[5/5] Running controlled link-failure trials on the same LA-SPF flow/class/link...")
            pair = (int(failure_case["src"]), int(failure_case["dst"]))
            cls = int(failure_case["class"])
            edge = tuple(failure_case["failed_edge"])
            # Paired failure tests: current LA-SPF without local backup versus
            # the exact same selected class with Potential-FF installed.
            for rep in range(args.failure_repeats):
                for use_ff, label in ((False, "la_spf_mppr_no_ff"), (True, "la_spf_potential_ff")):
                    print(f"  failure repeat {rep + 1}/{args.failure_repeats}: {label}, edge={edge}, class={cls}")
                    row = run_failure_trial(
                        net, graph, la_routes, potentials, pair, cls, edge,
                        host_ports, link_ports, use_ff, label, args,
                    )
                    row["repeat"] = rep
                    failure_rows.append(row)
                    print(f"    loss={row['ping_loss_pct_total_trial']}%, recovery={row['failure_recovery_latency_s']}s, "
                          f"backup bytes={row['backup_port_tx_bytes']}")
            write_csv(out_dir / "failure_results.csv", failure_rows)
        else:
            print("  controlled failure test skipped: no eligible route/class or --skip-failure-test")

    finally:
        if net is not None:
            for u in sorted(graph.nodes()):
                try:
                    net.get(f"h{u + 1}").cmd("killall iperf3 2>/dev/null || true")
                except Exception:
                    pass
            net.stop()
    print(f"Completed. Results: {out_dir}")


if __name__ == "__main__":
    main()
