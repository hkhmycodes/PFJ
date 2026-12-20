#!/usr/bin/env python3
"""Reduced packet-level PFJ/MPPR experiment for Mininet + Open vSwitch.

The script builds a 6-regular PFJ topology as the edge-disjoint union of two
connected 3-regular factors, precomputes multiple forwarding policies, installs
static OpenFlow 1.3 rules, and measures TCP throughput, ping RTT under load,
fixed-size TCP flow completion time, and directional link utilization.

Run as root on a Linux machine with Mininet, Open vSwitch, iperf3, and NetworkX.
Use --validate-only to check graph generation and route integrity without Mininet.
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
import sys
import time
from collections import Counter, defaultdict, deque
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Sequence, Tuple

import networkx as nx

from adaptive_mppr import (
    build_la_spf_mppr_routes,
    select_flow_classes_greedy,
    extract_path as extract_adaptive_path,
    path_stretch as adaptive_path_stretch,
    evaluate_assignment as adaptive_evaluate_assignment,
)

Node = int
Edge = Tuple[int, int]
RouteTable = Dict[Node, List[Dict[Node, Node]]]


def norm_edge(u: int, v: int) -> Edge:
    return (u, v) if u < v else (v, u)


def stable_int(*parts: object) -> int:
    """A repeatable tie-break value (unlike Python's process-randomized hash)."""
    payload = "|".join(str(p) for p in parts).encode("utf-8")
    return int.from_bytes(hashlib.blake2b(payload, digest_size=8).digest(), "big")


def generate_factorized_graph(
    n: int,
    q: int,
    k: int,
    seed: int,
    max_attempts_per_plane: int = 100_000,
) -> Tuple[nx.Graph, List[nx.Graph], List[int]]:
    """Generate K connected q-regular factors with pairwise disjoint edge sets.

    This is sequential rejection sampling. The factors are edge-disjoint but
    are not statistically independent after conditioning on edge disjointness.
    The resulting PFJ distribution is not claimed to be uniform over all
    (K*q)-regular graphs admitting such a factorization.
    """
    if n <= q:
        raise ValueError("switch count must be greater than degree per plane")
    if (n * q) % 2:
        raise ValueError("n * degree_per_plane must be even for a regular graph")
    if k < 1 or q < 1:
        raise ValueError("planes and degree_per_plane must be positive")

    used_edges: set[Edge] = set()
    planes: List[nx.Graph] = []
    attempts_used: List[int] = []

    for plane_idx in range(k):
        accepted = None
        for attempt in range(1, max_attempts_per_plane + 1):
            trial_seed = seed + plane_idx * 10_000_019 + attempt * 104_729
            candidate = nx.random_regular_graph(q, n, seed=trial_seed)
            if not nx.is_connected(candidate):
                continue
            candidate_edges = {norm_edge(u, v) for u, v in candidate.edges()}
            if candidate_edges & used_edges:
                continue
            accepted = candidate
            attempts_used.append(attempt)
            used_edges.update(candidate_edges)
            break
        if accepted is None:
            raise RuntimeError(
                f"Could not generate factor {plane_idx + 1} after "
                f"{max_attempts_per_plane} attempts. Try another seed or smaller K."
            )
        # random_regular_graph already uses labels 0..n-1. Preserve them so
        # every factor refers to the same physical switch identities.
        if set(accepted.nodes()) != set(range(n)):
            raise AssertionError(f"Plane {plane_idx + 1} has an unexpected vertex set")
        planes.append(accepted)

    union = nx.Graph()
    union.add_nodes_from(range(n))
    for plane in planes:
        union.add_edges_from(plane.edges())

    expected_degree = k * q
    degrees = dict(union.degree())
    if len(union) != n or any(deg != expected_degree for deg in degrees.values()):
        raise AssertionError("union is not the expected regular graph")
    if sum(len(p.edges()) for p in planes) != union.number_of_edges():
        raise AssertionError("factor edge sets are not pairwise disjoint")
    if not nx.is_connected(union):
        raise AssertionError("union graph is disconnected")
    return union, planes, attempts_used


def randomized_bfs_tree(graph: nx.Graph, seed: int) -> nx.Graph:
    """Build a spanning BFS tree with randomized root and neighbour order."""
    rng = random.Random(seed)
    nodes = list(graph.nodes())
    root = rng.choice(nodes)
    visited = {root}
    queue = deque([root])
    tree = nx.Graph()
    tree.add_nodes_from(nodes)

    while queue:
        u = queue.popleft()
        neighbours = list(graph.neighbors(u))
        rng.shuffle(neighbours)
        for v in neighbours:
            if v not in visited:
                visited.add(v)
                tree.add_edge(u, v)
                queue.append(v)

    if len(visited) != graph.number_of_nodes() or tree.number_of_edges() != graph.number_of_nodes() - 1:
        raise AssertionError("BFS reference tree is not spanning")
    return tree


def build_shortest_path_routes(graph: nx.Graph, classes: int, seed: int) -> RouteTable:
    """Build one loop-free shortest-path arborescence per destination/class.

    Four classes provide deterministic per-flow tie-breaking among equal-cost
    next hops. This is an ECMP-style baseline, not an OVS SELECT group.
    """
    routes: RouteTable = {}
    nodes = sorted(graph.nodes())
    for dest in nodes:
        dist = nx.single_source_shortest_path_length(graph, dest)
        per_class: List[Dict[Node, Node]] = []
        for cls in range(classes):
            nxt: Dict[Node, Node] = {}
            for u in nodes:
                if u == dest:
                    continue
                candidates = [v for v in graph.neighbors(u) if dist[v] == dist[u] - 1]
                if not candidates:
                    raise AssertionError(f"No descending shortest-path neighbour for {u}->{dest}")
                candidates.sort(key=lambda v: stable_int(seed, "sp", dest, cls, u, v))
                nxt[u] = candidates[0]
            per_class.append(nxt)
        routes[dest] = per_class
    return routes


def build_mppr_routes(
    graph: nx.Graph,
    planes: Sequence[nx.Graph],
    classes: int,
    trees_per_plane: int,
    seed: int,
) -> RouteTable:
    """Build destination-rooted MPPR arborescences using plane potentials.

    For class c, the fixed potential is min tree-distance over the reference
    trees belonging to plane (c mod K). A next hop is selected only from union
    neighbours with strictly lower potential. Previous classes' physical-edge
    use counts are a soft tie-break penalty; they never override descent.
    """
    if classes < 1 or trees_per_plane < 1:
        raise ValueError("classes and trees_per_plane must be positive")

    reference_trees: List[List[nx.Graph]] = []
    for plane_idx, plane in enumerate(planes):
        plane_trees = [
            randomized_bfs_tree(plane, seed + 1_000_003 * plane_idx + 9_973 * tree_idx)
            for tree_idx in range(trees_per_plane)
        ]
        reference_trees.append(plane_trees)

    nodes = sorted(graph.nodes())
    routes: RouteTable = {}
    for dest in nodes:
        # phi_by_plane[p][u] = min_j d_T[p,j](u, dest)
        phi_by_plane: List[Dict[Node, int]] = []
        for plane_trees in reference_trees:
            tree_distances = [
                nx.single_source_shortest_path_length(tree, dest)
                for tree in plane_trees
            ]
            phi = {
                u: min(distance_map[u] for distance_map in tree_distances)
                for u in nodes
            }
            phi_by_plane.append(phi)

        edge_use: Counter[Edge] = Counter()
        per_class: List[Dict[Node, Node]] = []
        for cls in range(classes):
            plane_idx = cls % len(planes)
            phi = phi_by_plane[plane_idx]
            nxt: Dict[Node, Node] = {}
            # Snapshot reuse counts so a class is penalized for earlier classes,
            # rather than for the order in which its own vertices are processed.
            prior_use = edge_use.copy()
            for u in nodes:
                if u == dest:
                    continue
                candidates = [v for v in graph.neighbors(u) if phi[v] < phi[u]]
                if not candidates:
                    raise AssertionError(
                        f"No strictly descending MPPR successor for {u}->{dest}, class {cls}"
                    )
                candidates.sort(
                    key=lambda v: (
                        prior_use[norm_edge(u, v)],
                        phi[v],
                        stable_int(seed, "mppr", dest, cls, u, v),
                    )
                )
                nxt[u] = candidates[0]
            for u, v in nxt.items():
                edge_use[norm_edge(u, v)] += 1
            per_class.append(nxt)
        routes[dest] = per_class
    return routes


def extract_path(routes: RouteTable, source: int, dest: int, cls: int) -> List[int]:
    if source == dest:
        return [source]
    nxt = routes[dest][cls]
    path = [source]
    seen = {source}
    current = source
    while current != dest:
        if current not in nxt:
            raise AssertionError(f"No route from {source} to {dest} in class {cls}")
        current = nxt[current]
        if current in seen:
            raise AssertionError(f"Loop detected in route {source}->{dest}, class {cls}")
        seen.add(current)
        path.append(current)
        if len(path) > len(nxt) + 1:
            raise AssertionError("Route exceeded simple-path bound")
    return path


def validate_routes(graph: nx.Graph, routes: RouteTable, name: str) -> None:
    nodes = sorted(graph.nodes())
    for dest in nodes:
        for cls in range(len(routes[dest])):
            for source in nodes:
                if source != dest:
                    path = extract_path(routes, source, dest, cls)
                    if any(not graph.has_edge(a, b) for a, b in zip(path, path[1:])):
                        raise AssertionError(f"Non-physical hop in {name}: {path}")
                    if path[-1] != dest:
                        raise AssertionError(f"Route does not reach destination in {name}")


def routing_diagnostics(
    graph: nx.Graph,
    route_sets: Mapping[str, RouteTable],
) -> List[dict]:
    rows: List[dict] = []
    nodes = sorted(graph.nodes())
    for policy, routes in route_sets.items():
        hop_lengths: List[int] = []
        stretches: List[float] = []
        pair_disjoint: List[bool] = []
        overlaps: List[float] = []
        class_count = len(routes[nodes[0]])
        for source in nodes:
            for dest in nodes:
                if source == dest:
                    continue
                shortest = nx.shortest_path_length(graph, source, dest)
                class_paths = []
                for cls in range(class_count):
                    path = extract_path(routes, source, dest, cls)
                    hops = len(path) - 1
                    hop_lengths.append(hops)
                    stretches.append(hops / shortest)
                    class_paths.append({norm_edge(a, b) for a, b in zip(path, path[1:])})
                for i in range(class_count):
                    for j in range(i + 1, class_count):
                        common = len(class_paths[i] & class_paths[j])
                        pair_disjoint.append(common == 0)
                        overlaps.append(common / max(1, min(len(class_paths[i]), len(class_paths[j]))))
        rows.append(
            {
                "policy": policy,
                "classes": class_count,
                "mean_hops": statistics.mean(hop_lengths),
                "mean_stretch": statistics.mean(stretches),
                "class_pair_edge_disjoint_fraction": (
                    statistics.mean(pair_disjoint) if pair_disjoint else ""
                ),
                "mean_pairwise_edge_overlap": statistics.mean(overlaps) if overlaps else "",
            }
        )
    return rows


def choose_disjoint_pairs(n: int, count: int, seed: int) -> List[Tuple[int, int]]:
    if count > n // 2:
        raise ValueError(f"flows={count} exceeds the maximum disjoint pairs {n // 2}")
    nodes = list(range(n))
    random.Random(seed).shuffle(nodes)
    return [(nodes[2 * i], nodes[2 * i + 1]) for i in range(count)]


def load_pairs_file(path: str, n: int, expected_count: int) -> List[Tuple[int, int]]:
    """Load a fixed node-disjoint traffic matrix from CSV columns src,dst."""
    pairs: List[Tuple[int, int]] = []
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or not {"src", "dst"}.issubset(reader.fieldnames):
            raise ValueError("pairs file must contain CSV columns named src,dst")
        for row in reader:
            s, t = int(row["src"]), int(row["dst"])
            if s < 0 or t < 0 or s >= n or t >= n or s == t:
                raise ValueError(f"invalid pair in {path}: {(s, t)}")
            pairs.append((s, t))
    if len(pairs) != expected_count:
        raise ValueError(f"pairs file contains {len(pairs)} pairs; --flows={expected_count}")
    endpoints = [node for pair in pairs for node in pair]
    if len(set(endpoints)) != len(endpoints):
        raise ValueError("pairs file must use node-disjoint endpoint pairs")
    return pairs


def write_csv(path: Path, rows: Sequence[dict]) -> None:
    if not rows:
        return
    fields: List[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * pct / 100.0
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    return ordered[lo] * (hi - pos) + ordered[hi] * (pos - lo)


def save_topology(out_dir: Path, graph: nx.Graph, planes: Sequence[nx.Graph]) -> None:
    edge_rows = []
    for plane_idx, plane in enumerate(planes):
        for u, v in sorted(norm_edge(a, b) for a, b in plane.edges()):
            edge_rows.append({"plane": plane_idx, "u": u, "v": v})
    write_csv(out_dir / "topology_edges.csv", edge_rows)
    with (out_dir / "topology.json").open("w", encoding="utf-8") as handle:
        json.dump(
            {
                "nodes": sorted(graph.nodes()),
                "edges": [list(norm_edge(u, v)) for u, v in sorted(graph.edges())],
                "degree": dict(graph.degree()),
                "planes": [
                    {"plane": i, "edges": [list(norm_edge(u, v)) for u, v in sorted(p.edges())]}
                    for i, p in enumerate(planes)
                ],
            },
            handle,
            indent=2,
        )


def make_graph_and_routes(args: argparse.Namespace):
    graph, planes, factor_attempts = generate_factorized_graph(
        args.switches, args.degree_per_plane, args.planes, args.seed
    )
    sp_routes = build_shortest_path_routes(graph, 1, args.seed + 11)
    # Four-class SPF control: class 0 is exactly the single-class SPF path,
    # while three additional shortest-path trees equalize preinstalled FIB state.
    sp4_routes = build_shortest_path_routes(graph, args.classes, args.seed + 11)
    ecmp_routes = build_shortest_path_routes(graph, args.classes, args.seed + 23)
    mppr_routes = build_mppr_routes(
        graph, planes, args.classes, args.trees_per_plane, args.seed + 37
    )
    adaptive_routes = build_la_spf_mppr_routes(
        graph, planes, args.classes, args.route_epsilon, args.seed + 11
    )
    route_sets = {
        "shortest_path": sp_routes,
        "shortest_path_4": sp4_routes,
        "ecmp4": ecmp_routes,
        "mppr4": mppr_routes,
        "la_spf_mppr4": adaptive_routes,
    }
    for policy, routes in route_sets.items():
        validate_routes(graph, routes, policy)
    diagnostics = routing_diagnostics(graph, route_sets)
    generation = {
        "factor_attempts": factor_attempts,
        "nodes": graph.number_of_nodes(),
        "edges": graph.number_of_edges(),
        "degree": args.degree_per_plane * args.planes,
        "planes": args.planes,
        "degree_per_plane": args.degree_per_plane,
        "connected": nx.is_connected(graph),
        "edge_disjoint_factors": True,
    }
    return graph, planes, route_sets, diagnostics, generation


def require_binary(binary: str) -> None:
    from shutil import which

    if which(binary) is None:
        raise RuntimeError(f"Required executable '{binary}' was not found in PATH")


def build_mininet(graph: nx.Graph, args: argparse.Namespace):
    # Import Mininet only for an actual packet-level run, so --validate-only
    # can be used on a normal Python machine.
    from mininet.link import TCLink
    from mininet.net import Mininet
    from mininet.node import OVSSwitch
    from mininet.topo import Topo

    class PFJTopo(Topo):
        def build(self):
            for u in sorted(graph.nodes()):
                sid = f"s{u + 1}"
                self.addSwitch(
                    sid,
                    dpid=f"{u + 1:016x}",
                    protocols="OpenFlow13",
                    failMode="secure",
                )
            for u in sorted(graph.nodes()):
                self.addHost(f"h{u + 1}", ip=f"10.0.0.{u + 1}/24")
                self.addLink(
                    f"h{u + 1}",
                    f"s{u + 1}",
                    bw=args.bw,
                    delay=args.delay,
                )
            for u, v in sorted(norm_edge(a, b) for a, b in graph.edges()):
                self.addLink(f"s{u + 1}", f"s{v + 1}", bw=args.bw, delay=args.delay, max_queue_size=args.max_queue_size)

    topo = PFJTopo()
    net = Mininet(
        topo=topo,
        controller=None,
        switch=OVSSwitch,
        link=TCLink,
        autoSetMacs=True,
        autoStaticArp=True,
    )
    net.start()
    time.sleep(1.0)
    return net


def get_port_maps(net, n: int):
    host_port: Dict[int, int] = {}
    link_port: Dict[Tuple[int, int], int] = {}
    for link in net.links:
        intf1, intf2 = link.intf1, link.intf2
        node1, node2 = intf1.node, intf2.node
        name1, name2 = node1.name, node2.name
        if name1.startswith("s") and name2.startswith("h"):
            sw = int(name1[1:]) - 1
            host_port[sw] = node1.ports[intf1]
        elif name2.startswith("s") and name1.startswith("h"):
            sw = int(name2[1:]) - 1
            host_port[sw] = node2.ports[intf2]
        elif name1.startswith("s") and name2.startswith("s"):
            u, v = int(name1[1:]) - 1, int(name2[1:]) - 1
            link_port[(u, v)] = node1.ports[intf1]
            link_port[(v, u)] = node2.ports[intf2]
    switch_link_count = sum(
        1 for link in net.links
        if link.intf1.node.name.startswith("s") and link.intf2.node.name.startswith("s")
    )
    expected_directions = 2 * switch_link_count
    if len(host_port) != n or len(link_port) != expected_directions:
        raise RuntimeError(
            f"Could not map Mininet ports: hosts={len(host_port)}/{n}, "
            f"directed switch links={len(link_port)}/{expected_directions}"
        )
    return host_port, link_port


def ovs_ofctl(args_list: Sequence[str], input_text: str | None = None) -> str:
    result = subprocess.run(
        ["ovs-ofctl", "-O", "OpenFlow13", *args_list],
        input=input_text,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"ovs-ofctl failed: {' '.join(['ovs-ofctl', *args_list])}\n{result.stderr}\n{result.stdout}"
        )
    return result.stdout


def install_policy_flows(
    net,
    graph: nx.Graph,
    routes: RouteTable,
    policy: str,
    pairs: Sequence[Tuple[int, int]],
    classes_for_pairs: Sequence[int],
    host_ports: Mapping[int, int],
    link_ports: Mapping[Tuple[int, int], int],
) -> int:
    vlan_base = {"shortest_path": 100, "ecmp4": 200, "mppr4": 300, "la_spf_mppr4": 400, "shortest_path_4": 500}[policy]
    class_count = len(routes[0])
    flow_lines: Dict[int, List[str]] = {u: ["priority=0,actions=drop"] for u in graph.nodes()}

    # Destination/class forwarding entries are preinstalled on every switch.
    for dest in sorted(graph.nodes()):
        dst_ip = f"10.0.0.{dest + 1}"
        for cls in range(class_count):
            vlan = vlan_base + cls
            vlan_match = f"0x{0x1000 | vlan:04x}"
            for sw in sorted(graph.nodes()):
                if sw == dest:
                    actions = f"pop_vlan,output:{host_ports[sw]}"
                else:
                    next_hop = routes[dest][cls][sw]
                    out_port = link_ports[(sw, next_hop)]
                    actions = f"output:{out_port}"
                flow_lines[sw].append(
                    f"priority=200,vlan_vid={vlan_match},ip,nw_dst={dst_ip},actions={actions}"
                )

    # Add untagged host-ingress classifiers for the measured pairs, in both
    # directions. The selected VLAN/class remains unchanged along the path.
    for (a, b), cls in zip(pairs, classes_for_pairs):
        vlan = vlan_base + cls
        vlan_set = f"0x{0x1000 | vlan:04x}"
        for source, dest in ((a, b), (b, a)):
            sw = source
            src_ip = f"10.0.0.{source + 1}"
            dst_ip = f"10.0.0.{dest + 1}"
            next_hop = routes[dest][cls][sw]
            out_port = link_ports[(sw, next_hop)]
            flow_lines[sw].append(
                f"priority=400,in_port={host_ports[sw]},ip,nw_src={src_ip},nw_dst={dst_ip},"
                f"actions=push_vlan:0x8100,set_field:{vlan_set}->vlan_vid,output:{out_port}"
            )

    installed = 0
    for sw in sorted(graph.nodes()):
        switch_name = f"s{sw + 1}"
        ovs_ofctl(["del-flows", switch_name])
        batch = "\n".join(flow_lines[sw]) + "\n"
        ovs_ofctl(["add-flows", switch_name, "-"], input_text=batch)
        installed += len(flow_lines[sw])
    return installed


def capture_port_counters(n: int) -> Dict[Tuple[int, int], int]:
    """Return switch-port TX byte counters keyed by (switch-index, port)."""
    counters: Dict[Tuple[int, int], int] = {}
    for sw in range(n):
        output = ovs_ofctl(["dump-ports", f"s{sw + 1}"])
        current_port = None
        for line in output.splitlines():
            header = re.search(r"(?:^\s*port\s+|^\s*)(\d+)(?:\([^)]*\))?:", line)
            if header:
                current_port = int(header.group(1))
            tx = re.search(r"tx pkts=.*?bytes=(\d+)", line)
            if tx and current_port is not None:
                counters[(sw, current_port)] = int(tx.group(1))
    return counters


def parse_ping_output(output: str) -> List[float]:
    return [float(value) for value in re.findall(r"time[=<]([0-9.]+)\s*ms", output)]


def parse_iperf_json(output: str) -> Tuple[float, int]:
    """Return receiver bits/s and received bytes from iperf3 JSON output."""
    try:
        start = output.find("{")
        end = output.rfind("}")
        if start < 0 or end < start:
            raise ValueError("no JSON object in iperf3 output")
        data = json.loads(output[start : end + 1])
        end_data = data.get("end", {})
        summary = end_data.get("sum_received") or end_data.get("sum") or {}
        if not summary:
            streams = end_data.get("streams", [])
            if streams:
                summary = streams[0].get("receiver", {})
        bps = float(summary.get("bits_per_second", 0.0))
        byte_count = int(summary.get("bytes", 0))
        return bps, byte_count
    except Exception as exc:
        raise RuntimeError(f"Could not parse iperf3 JSON: {exc}\n{output[-1500:]}") from exc


def directional_link_utilization(
    before: Mapping[Tuple[int, int], int],
    after: Mapping[Tuple[int, int], int],
    graph: nx.Graph,
    host_ports: Mapping[int, int],
    link_ports: Mapping[Tuple[int, int], int],
    bandwidth_mbps: float,
    elapsed_s: float,
) -> Tuple[float, float, int]:
    values: List[float] = []
    for u, v in graph.edges():
        for a, b in ((u, v), (v, u)):
            port = link_ports[(a, b)]
            delta = max(0, after.get((a, port), 0) - before.get((a, port), 0))
            util = (delta * 8.0 / (bandwidth_mbps * 1_000_000.0 * max(elapsed_s, 1e-6))) * 100.0
            values.append(util)
    active = [value for value in values if value > 0.01]
    return (
        max(values) if values else 0.0,
        statistics.mean(active) if active else 0.0,
        len(active),
    )


def launch_and_collect(
    host,
    command: Sequence[str],
    timeout: float,
) -> Tuple[str, float]:
    start = time.monotonic()
    process = host.popen(list(command), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        output, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        output, _ = process.communicate()
        raise RuntimeError(f"Command timed out: {' '.join(command)}\n{output[-1000:]}")
    elapsed = time.monotonic() - start
    if process.returncode != 0:
        raise RuntimeError(
            f"Command failed ({process.returncode}): {' '.join(command)}\n{output[-1500:]}"
        )
    return output, elapsed


def run_traffic_scenario(
    net,
    graph: nx.Graph,
    routes: RouteTable,
    policy: str,
    rep: int,
    pairs: Sequence[Tuple[int, int]],
    classes_for_pairs: Sequence[int],
    host_ports: Mapping[int, int],
    link_ports: Mapping[Tuple[int, int], int],
    args: argparse.Namespace,
) -> Tuple[dict, List[dict]]:
    installed = install_policy_flows(
        net, graph, routes, policy, pairs, classes_for_pairs, host_ports, link_ports
    )
    time.sleep(0.4)

    before = capture_port_counters(args.switches)
    ping_processes = []
    for (src, dst) in pairs:
        host = net.get(f"h{src + 1}")
        proc = host.popen(
            ["ping", "-n", "-i", "0.1", "-c", str(args.ping_count), f"10.0.0.{dst + 1}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        ping_processes.append((src, dst, proc))

    iperf_processes = []
    start_all = time.monotonic()
    for pair_idx, ((src, dst), cls) in enumerate(zip(pairs, classes_for_pairs)):
        host = net.get(f"h{src + 1}")
        proc = host.popen(
            [
                "iperf3", "-c", f"10.0.0.{dst + 1}", "-p", str(args.iperf_port),
                "-t", str(args.duration), "-J",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        iperf_processes.append((pair_idx, src, dst, cls, proc))

    per_flow: List[dict] = []
    aggregate_bps = 0.0
    for pair_idx, src, dst, cls, proc in iperf_processes:
        try:
            output, _ = proc.communicate(timeout=args.duration + 40)
        except subprocess.TimeoutExpired:
            proc.kill()
            output, _ = proc.communicate()
            raise RuntimeError(f"iperf3 timed out for h{src + 1}->h{dst + 1}: {output[-1000:]}")
        if proc.returncode != 0:
            raise RuntimeError(f"iperf3 failed for h{src + 1}->h{dst + 1}: {output[-1500:]}")
        bps, received_bytes = parse_iperf_json(output)
        aggregate_bps += bps
        per_flow.append(
            {
                "policy": policy,
                "repeat": rep,
                "flow": pair_idx,
                "src_switch": src,
                "dst_switch": dst,
                "route_class": cls,
                "throughput_mbps": bps / 1_000_000.0,
                "received_bytes": received_bytes,
            }
        )

    all_ping_samples: List[float] = []
    for src, dst, proc in ping_processes:
        try:
            output, _ = proc.communicate(timeout=args.ping_count * 0.2 + 15)
        except subprocess.TimeoutExpired:
            proc.kill()
            output, _ = proc.communicate()
        samples = parse_ping_output(output)
        all_ping_samples.extend(samples)
        matching = next(
            row for row in per_flow if row["src_switch"] == src and row["dst_switch"] == dst
        )
        matching["ping_samples"] = len(samples)
        matching["p95_rtt_ms"] = percentile(samples, 95) if samples else ""
        matching["mean_rtt_ms"] = statistics.mean(samples) if samples else ""

    end_all = time.monotonic()
    elapsed = end_all - start_all
    after = capture_port_counters(args.switches)
    max_util, mean_active_util, active_dirs = directional_link_utilization(
        before, after, graph, host_ports, link_ports, args.bw, elapsed
    )

    # A second, fixed-size transfer estimates flow completion time (FCT).
    fct_processes = []
    for pair_idx, ((src, dst), cls) in enumerate(zip(pairs, classes_for_pairs)):
        host = net.get(f"h{src + 1}")
        start = time.monotonic()
        proc = host.popen(
            [
                "iperf3", "-c", f"10.0.0.{dst + 1}", "-p", str(args.iperf_port),
                "-n", f"{args.fct_mb}M", "-J",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        fct_processes.append((pair_idx, src, dst, proc, start))

    fcts: List[float] = []
    pending = list(fct_processes)
    completion_outputs: Dict[int, Tuple[str, float]] = {}
    deadline = time.monotonic() + 120
    # Poll all clients together so each FCT is measured at that client's actual
    # process completion, rather than when a later blocking wait happens.
    while pending:
        still_pending = []
        for pair_idx, src, dst, proc, start in pending:
            if proc.poll() is None:
                still_pending.append((pair_idx, src, dst, proc, start))
                continue
            output, _ = proc.communicate()
            completion_outputs[pair_idx] = (output, time.monotonic() - start)
        pending = still_pending
        if pending and time.monotonic() > deadline:
            for pair_idx, src, dst, proc, _ in pending:
                proc.kill()
            raise RuntimeError("FCT iperf3 batch timed out")
        if pending:
            time.sleep(0.02)

    for pair_idx, src, dst, proc, start in fct_processes:
        output, fct = completion_outputs[pair_idx]
        if proc.returncode != 0:
            raise RuntimeError(f"FCT iperf3 failed for h{src + 1}->h{dst + 1}: {output[-1500:]}")
        _, fct_bytes = parse_iperf_json(output)
        fcts.append(fct)
        per_flow[pair_idx]["fct_seconds"] = fct
        per_flow[pair_idx]["fct_bytes"] = fct_bytes

    summary = {
        "policy": policy,
        "repeat": rep,
        "flows": len(pairs),
        "installed_flows": installed,
        "aggregate_throughput_mbps": aggregate_bps / 1_000_000.0,
        "mean_flow_throughput_mbps": statistics.mean([row["throughput_mbps"] for row in per_flow]),
        "p95_rtt_ms": percentile(all_ping_samples, 95) if all_ping_samples else "",
        "mean_rtt_ms": statistics.mean(all_ping_samples) if all_ping_samples else "",
        "mean_fct_seconds": statistics.mean(fcts) if fcts else "",
        "p95_fct_seconds": percentile(fcts, 95) if fcts else "",
        "max_directional_link_util_pct": max_util,
        "mean_active_directional_link_util_pct": mean_active_util,
        "active_link_directions": active_dirs,
        "throughput_measurement_wall_seconds": elapsed,
    }
    return summary, per_flow



def parse_iperf3_details(output: str) -> Tuple[float, int, int]:
    """Receiver goodput/bytes plus sender retransmissions from client JSON."""
    try:
        start = output.find("{")
        end = output.rfind("}")
        if start < 0 or end < start:
            raise ValueError("no JSON object")
        data = json.loads(output[start:end + 1])
        end_data = data.get("end", {})
        receiver = end_data.get("sum_received") or end_data.get("sum") or {}
        if not receiver:
            streams = end_data.get("streams", [])
            if streams:
                receiver = streams[0].get("receiver", {})
        sender = end_data.get("sum_sent", {})
        bps = float(receiver.get("bits_per_second", 0.0))
        byte_count = int(receiver.get("bytes", 0))
        retransmits = int(sender.get("retransmits", 0) or 0)
        if bps <= 0 or byte_count <= 0:
            raise ValueError("iperf3 returned zero receiver goodput/bytes")
        return bps, byte_count, retransmits
    except Exception as exc:
        raise RuntimeError(f"Could not parse iperf3 JSON: {exc}\n{output[-1500:]}") from exc


def run_traffic_scenario_clean(
    net,
    graph: nx.Graph,
    routes: RouteTable,
    policy: str,
    rep: int,
    pairs: Sequence[Tuple[int, int]],
    classes_for_pairs: Sequence[int],
    host_ports: Mapping[int, int],
    link_ports: Mapping[Tuple[int, int], int],
    args: argparse.Namespace,
) -> Tuple[dict, List[dict]]:
    """Throughput phase first; unloaded ping phase is measured afterwards.

    FCT is intentionally excluded until fixed-size sender/receiver byte
    completion has been validated separately. Ping never overlaps the TCP
    throughput measurement.
    """
    installed = install_policy_flows(
        net, graph, routes, policy, pairs, classes_for_pairs, host_ports, link_ports
    )
    time.sleep(0.5)
    before = capture_port_counters(args.switches)
    start_all = time.monotonic()

    processes = []
    for flow_idx, ((src, dst), cls) in enumerate(zip(pairs, classes_for_pairs)):
        host = net.get(f"h{src + 1}")
        proc = host.popen(
            [
                "iperf3", "-c", f"10.0.0.{dst + 1}", "-p", str(args.iperf_port),
                "-t", str(args.duration), "-J",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        processes.append((flow_idx, src, dst, cls, proc))

    per_flow: List[dict] = []
    aggregate_bps = 0.0
    for flow_idx, src, dst, cls, proc in processes:
        try:
            output, _ = proc.communicate(timeout=args.duration + 40)
        except subprocess.TimeoutExpired:
            proc.kill()
            output, _ = proc.communicate()
            raise RuntimeError(f"iperf3 timed out for h{src + 1}->{dst + 1}: {output[-1000:]}")
        if proc.returncode != 0:
            raise RuntimeError(f"iperf3 failed for h{src + 1}->{dst + 1}: {output[-1500:]}")
        bps, received_bytes, retransmits = parse_iperf3_details(output)
        aggregate_bps += bps
        path = extract_adaptive_path(routes, src, dst, cls)
        shortest_hops = nx.shortest_path_length(graph, src, dst)
        per_flow.append({
            "policy": policy,
            "repeat": rep,
            "flow": flow_idx,
            "src_switch": src,
            "dst_switch": dst,
            "route_class": cls,
            "route_path": "-".join(map(str, path)),
            "route_hops": len(path) - 1,
            "route_stretch": (len(path) - 1) / shortest_hops,
            "throughput_mbps": bps / 1_000_000.0,
            "received_bytes": received_bytes,
            "sender_retransmits": retransmits,
        })

    end_all = time.monotonic()
    elapsed = end_all - start_all
    after = capture_port_counters(args.switches)
    max_util, mean_active_util, active_dirs = directional_link_utilization(
        before, after, graph, host_ports, link_ports, args.bw, elapsed
    )

    # Idle RTT diagnostics are run only after the throughput counters are closed.
    ping_processes = []
    for src, dst in pairs:
        host = net.get(f"h{src + 1}")
        proc = host.popen(
            ["ping", "-n", "-i", "0.1", "-c", str(args.ping_count), f"10.0.0.{dst + 1}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        ping_processes.append((src, dst, proc))

    all_idle_rtts: List[float] = []
    for src, dst, proc in ping_processes:
        try:
            output, _ = proc.communicate(timeout=args.ping_count * 0.2 + 15)
        except subprocess.TimeoutExpired:
            proc.kill()
            output, _ = proc.communicate()
        samples = parse_ping_output(output)
        all_idle_rtts.extend(samples)
        matching = next(row for row in per_flow
                        if row["src_switch"] == src and row["dst_switch"] == dst)
        matching["idle_ping_samples"] = len(samples)
        matching["idle_mean_rtt_ms"] = statistics.mean(samples) if samples else ""
        matching["idle_p95_rtt_ms"] = percentile(samples, 95) if samples else ""

    try:
        load1, load5, load15 = os.getloadavg()
    except (AttributeError, OSError):
        load1 = load5 = load15 = ""

    summary = {
        "policy": policy,
        "repeat": rep,
        "flows": len(pairs),
        "installed_flows": installed,
        "aggregate_throughput_mbps": aggregate_bps / 1_000_000.0,
        "mean_flow_throughput_mbps": statistics.mean([row["throughput_mbps"] for row in per_flow]),
        "idle_p95_rtt_ms": percentile(all_idle_rtts, 95) if all_idle_rtts else "",
        "idle_mean_rtt_ms": statistics.mean(all_idle_rtts) if all_idle_rtts else "",
        "max_directional_link_util_pct": max_util,
        "mean_active_directional_link_util_pct": mean_active_util,
        "active_link_directions": active_dirs,
        "throughput_measurement_wall_seconds": elapsed,
        "host_loadavg_1m": load1,
        "host_loadavg_5m": load5,
        "host_loadavg_15m": load15,
        "fct_measured": False,
    }
    return summary, per_flow

def write_manifest(path: Path, args: argparse.Namespace, generation: dict) -> None:
    manifest = {
        "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "python": sys.version,
        "platform": platform.platform(),
        "networkx": nx.__version__,
        "parameters": vars(args),
        "topology": generation,
        "method_notes": {
            "topology": "Sequential rejection-sampled edge-disjoint connected q-regular factors.",
            "ecmp_baseline": "Four deterministic per-flow tie-break classes over shortest-path next-hop DAGs; not an OVS SELECT group.",
            "shortest_path_4_control": "Four preinstalled shortest-path arborescences with class 0 selected for every flow; matches the four-class forwarding-table size of MPPR/LA-SPF.",
            "mppr": "Original four plane-potential destination-rooted arborescences with cyclic class assignment.",
            "la_spf_mppr4": "Class 0 is an exact shortest-path arborescence; classes 1..3 are positive-weight plane-aware Dijkstra arborescences. The ingress greedily reserves a class using projected directed-link load under a hard stretch cap. The class remains fixed for the flow lifetime.",
            "control_plane": "Central offline route computation and static OpenFlow 1.3 rule installation; no distributed control-plane convergence is measured.",
            "scope": "Mininet/OVS emulation, not hardware-switch performance. Throughput is measured without concurrent ping; idle RTT is measured afterwards. Fixed-size FCT is omitted until transfer completion accounting is validated.",
        },
    }
    with path.open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2, default=str)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--switches", type=int, default=30)
    parser.add_argument("--planes", type=int, default=2)
    parser.add_argument("--degree-per-plane", type=int, default=3)
    parser.add_argument("--classes", type=int, default=4)
    parser.add_argument("--trees-per-plane", type=int, default=8)
    parser.add_argument("--flows", type=int, default=6)
    parser.add_argument("--pairs-file", default=None, help="CSV with fixed node-disjoint src,dst pairs")
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--seed", type=int, default=20261219)
    parser.add_argument("--bw", type=float, default=100.0)
    parser.add_argument("--delay", default="1ms")
    parser.add_argument("--max-queue-size", type=int, default=100)
    parser.add_argument("--duration", type=int, default=10)
    parser.add_argument("--ping-count", type=int, default=20)
    parser.add_argument("--flow-demand-mbps", type=float, default=90.0)
    parser.add_argument("--route-epsilon", type=float, default=1.5)
    parser.add_argument("--stretch-cap", type=float, default=1.25)
    parser.add_argument("--iperf-port", type=int, default=5201)
    parser.add_argument("--out", default="la_spf_mppr_results")
    parser.add_argument("--validate-only", action="store_true")
    args = parser.parse_args()

    if args.switches % 2 != 0:
        parser.error("--switches must be even for the default 3-regular planes")
    if args.switches < 12:
        parser.error("use at least 12 switches")
    if args.classes != 4:
        parser.error("this experiment currently expects exactly four route classes")
    if not (1 <= args.flows <= args.switches // 2):
        parser.error("--flows must be between 1 and switches/2")
    if min(args.repeats, args.duration, args.ping_count, args.max_queue_size) < 1:
        parser.error("repeats, duration, ping-count, and max-queue-size must be positive")
    if args.stretch_cap < 1.0 or args.route_epsilon <= 0:
        parser.error("stretch-cap must be >= 1 and route-epsilon must be positive")

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    print("[1/4] Generating PFJ graph and five routing policies (including SPF-4 state control)...")
    graph, planes, route_sets, diagnostics, generation = make_graph_and_routes(args)
    save_topology(out_dir, graph, planes)
    write_csv(out_dir / "routing_diagnostics.csv", diagnostics)
    write_manifest(out_dir / "manifest.json", args, generation)
    print(f"  graph: N={graph.number_of_nodes()}, E={graph.number_of_edges()}, degree={args.planes * args.degree_per_plane}")
    print(f"  factor rejection attempts: {generation['factor_attempts']}")
    for row in diagnostics:
        print(f"  {row['policy']}: mean stretch={row['mean_stretch']:.3f}, mean hops={row['mean_hops']:.3f}, "
              f"edge-disjoint class-pair fraction={row['class_pair_edge_disjoint_fraction']}")
    if args.pairs_file:
        preflight_pairs = load_pairs_file(args.pairs_file, args.switches, args.flows)
        preflight_classes, preflight_trace = select_flow_classes_greedy(
            graph, route_sets["la_spf_mppr4"], preflight_pairs,
            [args.flow_demand_mbps] * len(preflight_pairs), args.bw, args.stretch_cap,
        )
        baseline_load = adaptive_evaluate_assignment(
            graph, route_sets["la_spf_mppr4"], preflight_pairs, [0] * len(preflight_pairs),
            [args.flow_demand_mbps] * len(preflight_pairs), args.bw,
        )
        selected_load = adaptive_evaluate_assignment(
            graph, route_sets["la_spf_mppr4"], preflight_pairs, preflight_classes,
            [args.flow_demand_mbps] * len(preflight_pairs), args.bw,
        )
        print("  fixed-matrix preflight:")
        print(f"    pairs={preflight_pairs}")
        print(f"    LA-SPF classes={preflight_classes}")
        print(f"    shortest-path projected overload links={baseline_load['over_capacity_directed_links']}, "
              f"peak utilization={baseline_load['max_directed_link_utilization']:.3f}")
        print(f"    LA-SPF projected overload links={selected_load['over_capacity_directed_links']}, "
              f"peak utilization={selected_load['max_directed_link_utilization']:.3f}, "
              f"mean stretch={selected_load['mean_stretch']:.3f}")
        for item in preflight_trace:
            print(f"    flow {item['src']}->{item['dst']}: class {item['class']}, "
                  f"path={item['path']}, stretch={item['stretch']:.3f}")
    if args.validate_only:
        print(f"Validation completed. Artifacts written to: {out_dir}")
        return

    if os.geteuid() != 0:
        raise RuntimeError("Run Mininet with sudo/root privileges")
    for binary in ("ovs-ofctl", "iperf3", "ping"):
        require_binary(binary)

    print("[2/4] Starting Mininet/OVS topology...")
    net = None
    summary_rows: List[dict] = []
    flow_rows: List[dict] = []
    order_rows: List[dict] = []
    assignment_rows: List[dict] = []
    try:
        net = build_mininet(graph, args)
        host_ports, link_ports = get_port_maps(net, args.switches)
        for u in sorted(graph.nodes()):
            net.get(f"h{u + 1}").cmd(f"iperf3 -s -p {args.iperf_port} -D")
        time.sleep(1.0)

        policies = [
            ("shortest_path", route_sets["shortest_path"]),
            ("shortest_path_4", route_sets["shortest_path_4"]),
            ("ecmp4", route_sets["ecmp4"]),
            ("mppr4", route_sets["mppr4"]),
            ("la_spf_mppr4", route_sets["la_spf_mppr4"]),
        ]
        print("[3/4] Running paired policies with randomized order...")
        for rep in range(args.repeats):
            pairs = (load_pairs_file(args.pairs_file, args.switches, args.flows)
                     if args.pairs_file else
                     choose_disjoint_pairs(args.switches, args.flows, args.seed + 5003 * rep))
            policy_order = list(policies)
            random.Random(args.seed + 7919 * (rep + 1)).shuffle(policy_order)
            for order_idx, (policy, routes) in enumerate(policy_order):
                if policy in ("shortest_path", "shortest_path_4"):
                    classes = [0] * len(pairs)
                    assignment_trace = []
                elif policy == "la_spf_mppr4":
                    classes, assignment_trace = select_flow_classes_greedy(
                        graph, routes, pairs,
                        [args.flow_demand_mbps] * len(pairs),
                        args.bw, args.stretch_cap,
                    )
                else:
                    classes = [(idx + rep) % args.classes for idx in range(len(pairs))]
                    assignment_trace = []

                order_rows.append({"repeat": rep, "execution_order": order_idx,
                                   "policy": policy, "pairs": ";".join(f"{a}-{b}" for a,b in pairs)})
                for trace in assignment_trace:
                    assignment_rows.append({"repeat": rep, **{k: ("-".join(map(str,v)) if k == "path" else v)
                                           for k,v in trace.items()}})
                print(f"  repeat {rep + 1}/{args.repeats}, order {order_idx + 1}/4, {policy}, classes={classes}")
                summary, per_flow = run_traffic_scenario_clean(
                    net, graph, routes, policy, rep, pairs, classes,
                    host_ports, link_ports, args,
                )
                summary_rows.append(summary)
                flow_rows.extend(per_flow)
                print(f"    aggregate={summary['aggregate_throughput_mbps']:.1f} Mbit/s, "
                      f"idle P95 RTT={summary['idle_p95_rtt_ms']}, "
                      f"max link util={summary['max_directional_link_util_pct']:.1f}%")

        write_csv(out_dir / "experiment_summary.csv", summary_rows)
        write_csv(out_dir / "flow_results.csv", flow_rows)
        write_csv(out_dir / "policy_execution_order.csv", order_rows)
        write_csv(out_dir / "adaptive_class_assignments.csv", assignment_rows)
        print("[4/4] Completed.")
        print(f"Results: {out_dir}")
        print("Note: fixed-size FCT is intentionally not measured in this version.")
    finally:
        if net is not None:
            for u in sorted(graph.nodes()):
                try:
                    net.get(f"h{u + 1}").cmd("killall iperf3 2>/dev/null || true")
                except Exception:
                    pass
            net.stop()


if __name__ == "__main__":
    main()
