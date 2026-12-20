from pathlib import Path
src=Path('input/mppr_mininet_experiment.py').read_text()
# Import adaptive methods.
src=src.replace('import networkx as nx\n', 'import networkx as nx\n\nfrom adaptive_mppr import (\n    build_la_spf_mppr_routes,\n    select_flow_classes_greedy,\n    extract_path as extract_adaptive_path,\n    path_stretch as adaptive_path_stretch,\n)\n')
# Keep common vertex identifiers across plane factors; avoid independent relabeling.
src=src.replace('''        accepted = nx.convert_node_labels_to_integers(accepted, first_label=0)
        planes.append(accepted)''', '''        # random_regular_graph already uses labels 0..n-1. Preserve them so
        # every factor refers to the same physical switch identities.
        if set(accepted.nodes()) != set(range(n)):
            raise AssertionError(f"Plane {plane_idx + 1} has an unexpected vertex set")
        planes.append(accepted)''')
# Explicit queue setting on every link.
src=src.replace('self.addLink(f"h{u + 1}", f"s{u + 1}", bw=args.bw, delay=args.delay)', 'self.addLink(f"h{u + 1}", f"s{u + 1}", bw=args.bw, delay=args.delay, max_queue_size=args.max_queue_size)')
src=src.replace('self.addLink(f"s{u + 1}", f"s{v + 1}", bw=args.bw, delay=args.delay)', 'self.addLink(f"s{u + 1}", f"s{v + 1}", bw=args.bw, delay=args.delay, max_queue_size=args.max_queue_size)')
# Add VLAN namespace for new policy.
src=src.replace('vlan_base = {"shortest_path": 100, "ecmp4": 200, "mppr4": 300}[policy]', 'vlan_base = {"shortest_path": 100, "ecmp4": 200, "mppr4": 300, "la_spf_mppr4": 400}[policy]')
# Add the adaptive route set.
src=src.replace('''    mppr_routes = build_mppr_routes(
        graph, planes, args.classes, args.trees_per_plane, args.seed + 37
    )
    route_sets = {"shortest_path": sp_routes, "ecmp4": ecmp_routes, "mppr4": mppr_routes}''', '''    mppr_routes = build_mppr_routes(
        graph, planes, args.classes, args.trees_per_plane, args.seed + 37
    )
    adaptive_routes = build_la_spf_mppr_routes(
        graph, planes, args.classes, args.route_epsilon, args.seed + 11
    )
    route_sets = {
        "shortest_path": sp_routes,
        "ecmp4": ecmp_routes,
        "mppr4": mppr_routes,
        "la_spf_mppr4": adaptive_routes,
    }''')
# Insert a clean throughput-focused runner before write_manifest.
marker='\ndef write_manifest(path: Path, args: argparse.Namespace, generation: dict) -> None:\n'
runner=r'''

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
'''
if marker not in src: raise SystemExit('could not find write_manifest marker')
src=src.replace(marker,runner+marker)
# Update manifest notes with new policy details.
src=src.replace('''            "mppr": "Four preinstalled destination-rooted arborescences; each class uses one fixed plane potential and strictly descending union edges.",''', '''            "mppr": "Original four plane-potential destination-rooted arborescences with cyclic class assignment.",
            "la_spf_mppr4": "Class 0 is an exact shortest-path arborescence; classes 1..3 are positive-weight plane-aware Dijkstra arborescences. The ingress greedily reserves a class using projected directed-link load under a hard stretch cap. The class remains fixed for the flow lifetime.",''')
src=src.replace('''            "scope": "Mininet/OVS emulation, not hardware-switch performance or failure-recovery evaluation.",''', '''            "scope": "Mininet/OVS emulation, not hardware-switch performance. Throughput is measured without concurrent ping; idle RTT is measured afterwards. Fixed-size FCT is omitted until transfer completion accounting is validated.",''')
# Replace main() in one piece.
start=src.index('def main() -> None:\n')
end=src.index('\n\nif __name__ == "__main__":',start)
new_main=r'''def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--switches", type=int, default=30)
    parser.add_argument("--planes", type=int, default=2)
    parser.add_argument("--degree-per-plane", type=int, default=3)
    parser.add_argument("--classes", type=int, default=4)
    parser.add_argument("--trees-per-plane", type=int, default=8)
    parser.add_argument("--flows", type=int, default=6)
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
    print("[1/4] Generating PFJ graph and four routing policies...")
    graph, planes, route_sets, diagnostics, generation = make_graph_and_routes(args)
    save_topology(out_dir, graph, planes)
    write_csv(out_dir / "routing_diagnostics.csv", diagnostics)
    write_manifest(out_dir / "manifest.json", args, generation)
    print(f"  graph: N={graph.number_of_nodes()}, E={graph.number_of_edges()}, degree={args.planes * args.degree_per_plane}")
    print(f"  factor rejection attempts: {generation['factor_attempts']}")
    for row in diagnostics:
        print(f"  {row['policy']}: mean stretch={row['mean_stretch']:.3f}, mean hops={row['mean_hops']:.3f}, "
              f"edge-disjoint class-pair fraction={row['class_pair_edge_disjoint_fraction']}")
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
            ("ecmp4", route_sets["ecmp4"]),
            ("mppr4", route_sets["mppr4"]),
            ("la_spf_mppr4", route_sets["la_spf_mppr4"]),
        ]
        print("[3/4] Running paired policies with randomized order...")
        for rep in range(args.repeats):
            pairs = choose_disjoint_pairs(args.switches, args.flows, args.seed + 5003 * rep)
            policy_order = list(policies)
            random.Random(args.seed + 7919 * (rep + 1)).shuffle(policy_order)
            for order_idx, (policy, routes) in enumerate(policy_order):
                if policy == "shortest_path":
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
'''
src=src[:start]+new_main+src[end:]
Path('mppr_mininet_experiment_la_spf.py').write_text(src)
