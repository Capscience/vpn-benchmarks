"""Server dataclass."""

import subprocess
from dataclasses import dataclass
from io import BufferedWriter, TextIOWrapper
from logging import Logger
from pathlib import Path
from typing import Literal

from orchestration.params import Params, Protocol

# tcpdump settings
# optional BPF filter, e.g. "port 1194"
TCPDUMP_FILTER = "host foo-host-01.foobar.fi and host foo-host-02.foobar.fi"
TCPDUMP_SNAPLEN = "96"  # bytes (96 captures headers without payload)

# SSH options shared across all connections
SSH_OPTS = [
    "-o",
    "StrictHostKeyChecking=no",
    "-o",
    "BatchMode=yes",  # never prompt for a password
    "-o",
    "ConnectTimeout=10",
]


@dataclass
class Server:
    """Benchmark server data."""

    name: str
    host: str
    ip: str
    interface: str
    user: str
    role: Literal["iperf_sender", "iperf_receiver", "router"]
    log: Logger
    proc_meta: dict[str, subprocess.Popen[bytes]]

    def tcpdump_options(self) -> list[str]:
        """Get tcpdump options for this server."""
        return ["-i", self.interface, "-s", TCPDUMP_SNAPLEN, TCPDUMP_FILTER]

    def route_add(self, target: str, via: str) -> None:
        """Add a route to the server."""
        result = self._oneshot_remote(
            f"ip route add {target.split('/', maxsplit=1)[0]} "
            f"via {via.split('/', maxsplit=1)[0]}",
        )
        if (
            result.stderr
            and result.stderr != b"RTNETLINK answers: File exists\n"
        ):
            self.log.critical("Creating route failed!")
            result.check_returncode()

    def set_mtu(self, mtu: int) -> None:
        """Set MTU for the server."""
        if mtu not in (1500, 9000):
            msg = f"Invalid MTU (got {mtu}, must be 1500 or 9000)"
            raise ValueError(msg)
        self._oneshot_remote(f"ip link set dev {self.interface} mtu {mtu}")

    def start_iperf_receiver(
        self,
        params: Params,
        out_dir: Path,
    ) -> subprocess.Popen[bytes]:
        """Start iperf3 in server mode; output saved locally via SSH stdout."""
        out_path = out_dir / f"{self.name}_iperf_server.json"
        cmd = f"iperf3 --server --port {
            params.port
        } --one-off --idle-timeout 5 --json"
        with out_path.open("wb") as fh:
            proc = self._start_remote(
                cmd,
                stdout=fh,
            )
            self.proc_meta["iperf_receiver"] = proc
            return proc

    def start_iperf_sender(
        self,
        receiver: str,
        params: Params,
        out_dir: Path,
    ) -> subprocess.Popen[bytes]:
        """Start iperf3 in client mode against the receiver."""
        out_path = out_dir / f"{self.name}_iperf_client.json"
        cmd = (
            f"iperf3 --client {receiver} --port {params.port} "
            f"--time {params.duration} --parallel {params.streams} "
            "--json"
        )
        with out_path.open("wb") as fh:
            proc = self._start_remote(cmd, stdout=fh)
            self.proc_meta["iperf_sender"] = proc
            return proc

    def start_ipmitool(
        self,
        params: Params,
        out_dir: Path,
    ) -> None:
        """Poll IPMI power readings once per second until killed."""
        out_path = out_dir / f"{self.name}_power.txt"
        # Loop forever; the main thread will terminate this process when done.
        cmd = (
            "while true; do "
            '  echo "$(date -Iseconds -u) $(ipmitool dcmi power reading'
            " 2>/dev/null | grep 'Instantaneous'"
            " | awk '{print $4, $5}')\" ; "
            f"  sleep {params.interval} ; "
            "done"
        )
        fh = out_path.open("w")
        proc = self._start_remote(
            cmd,
            stdout=fh,
            stderr=subprocess.DEVNULL,
        )
        proc.out_fh = fh  # ty:ignore[unresolved-attribute]
        self.proc_meta["ipmitool"] = proc

    def start_mpstat(
        self,
        params: Params,
        out_dir: Path,
    ) -> None:
        """Collect per-CPU stats at MPSTAT_INTERVAL second intervals."""
        out_path = out_dir / f"{self.name}_cpu.json"
        cmd = f"mpstat -P ALL {params.interval} -o JSON"
        fh = out_path.open("w")
        proc = self._start_remote(
            cmd,
            stdout=fh,
            stderr=subprocess.DEVNULL,
        )
        proc.out_fh = fh  # ty:ignore[unresolved-attribute]
        self.proc_meta["mpstat"] = proc

    def start_tcpdump(self) -> None:
        """Capture packets on the tunnel interface; pcap pulled after run."""
        remote_pcap = f"/tmp/{self.name}_capture.pcap"  # noqa: S108
        # Make sure no previous pcaps are left
        self._oneshot_remote(f"rm -f {remote_pcap}")
        self._oneshot_remote(f"rm -f {remote_pcap}.gz")

        cmd = " ".join(
            [
                "tcpdump",
                "-w",
                remote_pcap,
                *self.tcpdump_options(),
            ],
        )
        proc = self._start_remote(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        proc.remote_pcap = remote_pcap  # ty:ignore[unresolved-attribute]
        self.proc_meta["tcpdump"] = proc

    def collect_pcap(self, out_dir: Path) -> None:
        """Compress and SCP the pcap file to the results directory."""
        tcpdump_proc = self.proc_meta["tcpdump"]
        remote_pcap = tcpdump_proc.remote_pcap  # ty:ignore[unresolved-attribute]
        remote = f"{self.user}@{self.host}:{remote_pcap}.gz"
        local = out_dir / f"{self.name}_capture.pcap"
        self.log.info("collecting pcap -> %s", local)
        self._oneshot_remote(f"pigz --best {remote_pcap}").check_returncode()
        cmd = ["scp", *SSH_OPTS, remote, str(local)]
        self.log.debug(" ".join(cmd))
        subprocess.run(  # noqa: S603
            cmd,
            check=True,
        )

    def check_pcap(self, out_dir: Path) -> None:
        """Check existence of local pcap file, raise if absent."""
        local = out_dir / f"{self.name}_capture.pcap"
        if not local.exists():
            raise FileNotFoundError

    def start_measurements(self, params: Params, out_dir: Path, dump: bool) -> None:
        """Start all measurements based on role."""
        if dump:
            self.start_tcpdump()
        if self.role == "router":
            self.start_ipmitool(params, out_dir)
            self.start_mpstat(params, out_dir)

    def __ssh_cmd(self, remote_cmd: str) -> list[str]:
        """Build an SSH command list for the named host."""
        return [
            "ssh",
            *SSH_OPTS,
            f"{self.user}@{self.host}",
            remote_cmd,
        ]

    def _start_remote(
        self,
        remote_cmd: str,
        stdout: int | TextIOWrapper | BufferedWriter | None = None,
        stderr: int | TextIOWrapper | BufferedWriter | None = None,
    ) -> subprocess.Popen[bytes]:
        """Launch a remote command via SSH and return the Popen object."""
        cmd = self.__ssh_cmd(remote_cmd)
        self.log.debug(remote_cmd)
        return subprocess.Popen(  # noqa: S603
            cmd,
            stdout=stdout if stdout is not None else subprocess.PIPE,
            stderr=stderr if stderr is not None else subprocess.PIPE,
        )

    def _oneshot_remote(
        self,
        remote_cmd: str,
    ) -> subprocess.CompletedProcess[bytes]:
        """Run a oneshot command and return the completed process."""
        cmd = self.__ssh_cmd(remote_cmd)
        self.log.debug(remote_cmd)
        return subprocess.run(cmd, check=False, capture_output=True)  # noqa: S603

    def terminate_remote(
        self,
        cmd_to_kill: str,
    ) -> subprocess.CompletedProcess[bytes]:
        """Terminate remote process using pkill-command."""
        cmd = self.__ssh_cmd(f"pkill {cmd_to_kill}")
        self.log.info("terminating: %s", cmd_to_kill)
        self.log.debug(" ".join(cmd))
        return subprocess.run(cmd, check=False)  # noqa: S603


@dataclass
class Router(Server):
    """Server with router role."""

    internal_interface: str
    internal_ip: str
    ovpn_ip: str | None
    role: Literal["router"]

    def set_gro(self, enabled: bool) -> None:  # noqa: FBT001
        """Enable or disable generic receive offload."""
        # Remove .1 suffix to affect the actual interface instead of VLAN
        self._oneshot_remote(
            f"ethtool -K {self.interface.removesuffix('.1')} "
            f"gro {'on' if enabled else 'off'}",
        ).check_returncode()
        self._oneshot_remote(
            f"ethtool -K {self.interface.removesuffix('.1')} "
            f"gro {'on' if enabled else 'off'}",
        ).check_returncode()

    def set_mtu(self, mtu: int) -> None:
        """Set MTU for the server."""
        if mtu not in (1500, 9000):
            msg = f"Invalid MTU (got {mtu}, must be 1500 or 9000)"
            raise ValueError(msg)
        # Remove .1 suffix to affect the actual interface instead of VLAN
        self._oneshot_remote(
            f"ip link set dev {self.interface.removesuffix('.1')} mtu {mtu}",
        ).check_returncode()
        self._oneshot_remote(
            f"ip link set dev {self.internal_interface} mtu {mtu}",
        ).check_returncode()

    def init_protocol(self, protocol: str) -> None:
        """Start the specified protocol."""
        match protocol:
            case "control":
                pass
            case "wireguard":
                self._oneshot_remote("wg-quick up wg0").check_returncode()
            case "openvpn":
                self._oneshot_remote("start_ovpn").check_returncode()
            case ipsec if ipsec.startswith("ipsec"):
                # Start IKEv2 daemon
                self._oneshot_remote("ipsec start").check_returncode()
                # Enable offloading if wanted
                if ipsec.endswith("offload"):
                    self._oneshot_remote(
                        "modprobe esp6_offload",
                    ).check_returncode()

                # Start the correct tunnel
                match protocol.split("+"):
                    case ["ipsec"] | ["ipsec", "offload"]:
                        self._oneshot_remote("ipsec start ipsec")
                    case ["ipsec", connection] | [
                        "ipsec",
                        connection,
                        "offload",
                    ]:
                        self._oneshot_remote(f"ipsec start {connection}")
                    case _:
                        msg = "Invalid ipsec variant!"
                        raise ValueError(msg)
            case _:
                msg = "Invalid protocol given!"
                raise ValueError(msg)

    def cleanup_protocol(self, protocol: Protocol) -> None:
        """Cleanup the specified protocol."""
        match protocol:
            case "control":
                pass
            case ipsec if ipsec.startswith("ipsec"):
                self._oneshot_remote("ipsec stop").check_returncode()
                if protocol.endswith("offload"):
                    self._oneshot_remote(
                        "modprobe -r esp6_offload",
                    ).check_returncode()
            case "wireguard":
                self._oneshot_remote("wg-quick down wg0").check_returncode()
            case "openvpn":
                self._oneshot_remote("stop_ovpn").check_returncode()
