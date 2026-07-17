"""Everything needed to run a single benchmark."""

import subprocess
import threading
import time
from collections.abc import Callable, Iterable
from logging import Logger
from pathlib import Path
from typing import Any

from orchestration.params import Params, Protocol
from orchestration.server import Router, Server


class Benchmark:
    """Single benchmark run."""

    def __init__(
        self,
        params: Params,
        servers: list[Server | Router],
        log: Logger,
        dump: bool,
    ) -> None:
        """Set benchmark parameters."""
        self.params: Params = params
        self.servers: list[Server | Router] = servers
        self.routers: list[Router] = [
            host for host in servers if isinstance(host, Router)
        ]
        self.protocol: Protocol | None = None
        self.log: Logger = log
        self.dump: bool = dump

    def run_threaded(
        self,
        tasks: list[Callable],
        args: Iterable[Any],
    ) -> None:
        """Run a list of lambdas in threads."""
        threads = [
            threading.Thread(
                target=task,
                args=args,
            )
            for task in tasks
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    def init_servers(self) -> None:
        """Initialize servers for running the benchmark."""
        self.run_threaded(
            [router.set_gro for router in self.routers],
            (self.params.gro,),
        )

        client1 = next(
            server for server in self.servers if server.name == "client1"
        )
        client2 = next(
            server for server in self.servers if server.name == "client2"
        )
        router1 = next(
            server for server in self.routers if server.name == "router1"
        )
        router2 = next(
            server for server in self.routers if server.name == "router2"
        )

        # Create basic routes
        self.run_threaded(
            [
                lambda: client1.route_add(client2.ip, router1.ip),
                lambda: client2.route_add(client1.ip, router2.ip),
                lambda: router1.route_add(client2.ip, router2.internal_ip),
                lambda: router2.route_add(client1.ip, router1.internal_ip),
            ],
            [],
        )

        self.run_threaded(
            [server.set_mtu for server in self.servers],
            (self.params.mtu,),
        )

    def init_protocol(self, protocol: Protocol) -> None:
        """Start specified protocol on routers."""
        self.log.info("Activating %s", protocol)
        self.protocol = protocol
        if protocol != "control":
            self.run_threaded(
                [router.init_protocol for router in self.routers],
                (protocol,),
            )
            time.sleep(2)  # give time for protocol to activate

    def cleanup_protocol(self) -> None:
        """Cleanup specified protocol on routers."""
        if self.protocol is None:
            return
        self.log.info("Deactivating %s", self.protocol)
        if self.protocol != "control":
            self.run_threaded(
                [router.cleanup_protocol for router in self.routers],
                (self.protocol,),
            )
            if self.protocol in ["ipsec+route", "ipsec+route+offload"]:
                self.init_servers()  # Routes need to be fixed
            time.sleep(2)  # give time for protocol to deactivate
        self.protocol = None

    def run(self, out_dir: Path) -> None:
        """Run the benchmark with all protocols."""
        self.log.info("=== Starting benchmark runs ===")
        self.init_servers()
        for protocol in self.params.protocols:
            self.init_protocol(protocol)
            for run_number in range(self.params.repetitions):
                self.log.info(
                    "=== Running repetition %i / %i ===",
                    run_number + 1,
                    self.params.repetitions,
                )
                self.out_dir = out_dir / self.generate_directory_name(
                    run_number,
                    protocol,
                )
                try:
                    self.run_single()
                except FileNotFoundError:
                    self.cleanup_protocol()
                    raise
            self.cleanup_protocol()
        self.log.info("=== All runs finished! ===")

    def run_single(self) -> None:
        """Run all benchmark measurements and collect results."""
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.log.info("Results directory: %s", self.out_dir)

        # Identify which server plays which role
        sender = next(
            server for server in self.servers if server.role == "iperf_sender"
        )
        receiver = next(
            server
            for server in self.servers
            if server.role == "iperf_receiver"
        )

        # ------------------------------------------------------------------
        # Phase 1: start all background measurements on router servers
        # ------------------------------------------------------------------
        self.log.info(
            "=== Phase 1: starting measurements ===",
        )

        self.run_threaded(
            [server.start_measurements for server in self.servers],
            (self.params, self.out_dir, self.dump),
        )

        # Brief pause to let tcpdump initialise before traffic flows
        time.sleep(2)

        # ------------------------------------------------------------------
        # Phase 2: start iperf receiver, then sender
        # ------------------------------------------------------------------
        self.log.info("=== Phase 2: starting iperf ===")

        recv_procs = [receiver.start_iperf_receiver(self.params, self.out_dir)]
        if self.params.two_way:
            self.log.info("Setting up two-way traffic")
            recv_procs.append(
                sender.start_iperf_receiver(self.params, self.out_dir),
            )

        time.sleep(1)  # give receiver a moment to bind the port

        send_procs = [
            sender.start_iperf_sender(
                receiver.host,
                self.params,
                self.out_dir,
            ),
        ]
        if self.params.two_way:
            send_procs.append(
                receiver.start_iperf_sender(
                    sender.host,
                    self.params,
                    self.out_dir,
                ),
            )

        # ------------------------------------------------------------------
        # Phase 3: wait for iperf to finish
        # ------------------------------------------------------------------
        self.log.info(
            "=== Phase 3: waiting for iperf to complete (%ds) ===",
            self.params.duration,
        )
        for proc in send_procs:
            proc.wait()
        for proc in recv_procs:
            proc.wait()
        self.log.info("iperf finished")

        # ------------------------------------------------------------------
        # Phase 4: stop background measurements
        # ------------------------------------------------------------------
        self.log.info("=== Phase 4: stopping measurements ===")
        self.terminate_all()

        if self.dump:
            # -----------------------------------------------------------------
            # Phase 5: collect pcap files
            # -----------------------------------------------------------------
            self.log.info("=== Phase 5: collecting pcap files ===")
            self.run_threaded(
                [server.collect_pcap for server in self.servers],
                (self.out_dir,),
            )

            # Failed pcap collections raise in their own thread, check the
            # pcaps and raise if any file is missing
            for server in self.servers:
                server.check_pcap(self.out_dir)

        self.log.info(
            "=== Benchmark complete. Results in: %s ===",
            self.out_dir,
        )

    def terminate_all(self) -> None:
        """Send SIGTERM / kill to every tracked remote process."""
        for server in self.servers:
            for ptype, proc in server.proc_meta.items():
                match ptype:
                    case "iperf_receiver" | "iperf_sender":
                        server.terminate_remote("iperf3")
                    case "tcpdump":
                        if self.dump:
                            server.terminate_remote(ptype)
                    case "mpstat":
                        server.terminate_remote(ptype)
                    case _:
                        pass
                if proc.poll() is None:
                    self.log.info(
                        "[%s] stopping %s (pid %d)",
                        server.name,
                        ptype,
                        proc.pid,
                    )
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                fh = getattr(proc, "out_fh", None)
                if fh and not fh.closed:
                    fh.close()

    def generate_directory_name(self, run_number: int, protocol: str) -> str:
        """Generate directory name from run parameters."""
        return "-".join(
            [
                str(self.params),
                protocol,
                f"run={run_number}",
            ],
        )
