"""Analysis of a single benchmark run."""

import numpy

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

# pcaps are not necessary for analysis, check existence and log a warning if
# missing
ONE_WAY_RUN_FILES: list[str] = [
    "client1_capture.pcap",
    "client1_iperf_client.json",
    "client2_capture.pcap",
    "client2_iperf_server.json",
    "router1_capture.pcap",
    "router1_cpu.json",
    "router1_power.txt",
    "router2_capture.pcap",
    "router2_cpu.json",
    "router2_power.txt",
]
TWO_WAY_RUN_FILES: list[str] = [
    *ONE_WAY_RUN_FILES,
    "client1_iperf_server.json",
    "client2_iperf_client.json",
]


def gigaify(bits: float) -> float:
    """Convert bits to gigabits."""
    return bits / 1_000_000_000


@dataclass
class RunStats:
    """Statistics from a single benchmark run."""

    speed: float = 0
    speed2: float = 0
    data: float = 0
    data2: float = 0
    time: float = 0
    r1_power_avg: float = 0
    r1_cpu_avg: float = 0
    r2_power_avg: float = 0
    r2_cpu_avg: float = 0

    def __add__(self, other: RunStats) -> RunStats:  # noqa: F821
        """Add two objects for calculating average."""
        return RunStats(
            self.speed + other.speed,
            self.speed2 + other.speed2,
            self.data + other.data,
            self.data2 + other.data2,
            self.time + other.time,
            self.r1_power_avg + other.r1_power_avg,
            self.r1_cpu_avg + other.r1_cpu_avg,
            self.r2_power_avg + other.r2_power_avg,
            self.r2_cpu_avg + other.r2_cpu_avg,
        )

    def __truediv__(self, other: int) -> RunStats:  # noqa: F821
        """Divide by int for calculating average."""
        return RunStats(
            self.speed / other,
            self.speed2 / other,
            self.data / other,
            self.data2 / other,
            self.time / other,
            self.r1_power_avg / other,
            self.r1_cpu_avg / other,
            self.r2_power_avg / other,
            self.r2_cpu_avg / other,
        )

    def __str__(self) -> str:
        """Get nicely formatted string for the stats."""
        two_way_speed = (
            f"/ {gigaify(self.speed2):.02f} Gbit/s "
            f"({gigaify((self.speed + self.speed2) / 2):.02f} Gbit/s average) "
            if self.speed2
            else ""
        )
        two_way_data = (
            f"/ {gigaify(self.data2):.02f} GB "
            f"({gigaify(self.data + self.data2):.02f} GB total) "
            if self.data2
            else ""
        )
        return (
            f"{gigaify(self.speed):.02f} Gbit/s {two_way_speed}\n"
            f"{gigaify(self.data):.02f} GB {two_way_data} "
            f"in {self.time:.02f} seconds)\n"
            f"Router 1: {self.r1_cpu_avg:.1f}% CPU "
            f"at {self.r1_power_avg:.1f} W\n"
            f"Router 2: {self.r2_cpu_avg:.1f}% CPU "
            f"at {self.r2_power_avg:.1f} W\n"
        )


class BenchmarkRunResults:
    """Results of a single benchmark run."""

    def __init__(self, result_dir: Path) -> None:
        """Read results in result_dir to initialize the object."""
        self.result_dir: Path = result_dir
        self.log = logging.getLogger(self.result_dir.name)
        self.validate_result_dir()
        self.params = self.parse_params()
        self.iperf_clients = self.parse_iperf(
            "client1_iperf_client.json",
            "client2_iperf_client.json",
        )
        self.iperf_servers = self.parse_iperf(
            "client1_iperf_server.json",
            "client2_iperf_server.json",
        )
        # Start and end times for trimming measurements
        self.start = datetime.fromtimestamp(
            self.iperf_clients[0]["start"]["timestamp"]["timesecs"],
        ).astimezone(UTC)
        self.end = self.start + timedelta(
            seconds=self.iperf_clients[0]["end"]["sum_received"]["seconds"],
        )
        self.router1_cpu = self.parse_cpu("router1_cpu.json")
        self.router2_cpu = self.parse_cpu("router2_cpu.json")
        self.router1_power = self.parse_power("router1_power.txt")
        self.router2_power = self.parse_power("router2_power.txt")

    def validate_result_dir(self) -> None:
        """Check that all run files exist."""
        error_message = "Invalid run directory"
        # Validate the directory itself
        if not self.result_dir.exists():
            self.log.warning("Run directory %s is missing!", self.result_dir)
            raise ValueError(error_message)
        if not self.result_dir.is_dir():
            self.log.warning(
                "Run directory %s is not a self.result_dir!",
                self.result_dir,
            )
            raise ValueError(error_message)

        # Choose file list
        check_files = (
            TWO_WAY_RUN_FILES
            if "two_way=True" in self.result_dir.name
            else ONE_WAY_RUN_FILES
        )
        # Check all missing files and throw at the end if needed files are
        # missing
        valid = True
        for file in check_files:
            if not (self.result_dir / file).exists():
                self.log.warning(
                    "Missing file %s!",
                    file,
                )
                # Missing pcap is fine, warn but don't invalidate
                if not file.endswith(".pcap"):
                    valid = False
        if not valid:
            raise ValueError(error_message)

    def stats(self) -> RunStats:
        """Get run statistics."""
        return RunStats(
            speed=self.speed(),
            speed2=self.speed(1),
            data=self.data(),
            data2=self.data(1),
            time=self.time(),
            r1_power_avg=self.average_power(1),
            r1_cpu_avg=self.average_cpu_percentage(1),
            r2_power_avg=self.average_power(2),
            r2_cpu_avg=self.average_cpu_percentage(2),
        )

    def speed(self, index: Literal[0, 1] = 0) -> float:
        """Get run data transmit speed."""
        if index == 1 and self.params["two_way"] == "False":
            return 0.0
        return self.iperf_clients[index]["end"]["sum_received"][
            "bits_per_second"
        ]

    def data(self, index: Literal[0, 1] = 0) -> float:
        """Get run transmitted data."""
        if index == 1 and self.params["two_way"] == "False":
            return 0.0
        return self.iperf_clients[index]["end"]["sum_received"]["bytes"]

    def time(self) -> float:
        """Get run duration."""
        if self.params["two_way"] == "True":
            return (
                sum(
                    data["end"]["sum_received"]["seconds"]
                    for data in self.iperf_clients
                )
                / 2
            )
        return self.iperf_clients[0]["end"]["sum_received"]["seconds"]

    def parse_params(self) -> dict[str, str]:
        """Convert run directory name to dictionary with run parameters."""
        params = {}
        for part in self.result_dir.name.split("-"):
            if "=" not in part:
                params["protocol"] = part
            else:
                param, value = part.split("=", maxsplit=1)
                params[param] = value
        return params

    def parse_cpu(self, filename: str) -> list[dict]:
        """Parse and return CPU statistics from filename.

        Return value format:
        [
            {
                "timestamp": "05:32:29 PM",
                "cpu-load": [
                    {"cpu": "all", "usr": 0.75, ..., "idle": 98.26},
                    {"cpu": "0", "usr": 1.98, ..., "idle": 97.03},
                    {"cpu": "1", "usr": 0.98, ..., "idle": 97.06},
                    {"cpu": "2", "usr": 0.00, ..., "idle": 99.00},
                    {"cpu": "3", "usr": 0.00, ..., "idle": 100.00}
                ]
            },
            ...
        ]
        """
        with (self.result_dir / filename).open() as file:
            data = json.load(file)
        date = data["sysstat"]["hosts"][0].get("date", "")
        return [
            measurement
            for measurement in data["sysstat"]["hosts"][0]["statistics"]
            if self.start - timedelta(seconds=1)
            <= _parse_mpstat_datetime(measurement["timestamp"], date)
            <= self.end + timedelta(seconds=1)
        ]

    def parse_power(self, filename: str) -> list[dict]:
        """Parse and return power statistics from filename.

        Return value format:
        [
            {
                "timestamp": str,
                "reading": int,
            },
            ...
        ]
        """
        with (self.result_dir / filename).open() as file:
            lines = file.readlines()
        power_statistics = []
        for line in lines:
            split = line.split()
            if len(split) != 3:  # noqa: PLR2004
                self.log.warning(
                    "Skipping invalid power line in %s",
                    (self.result_dir / filename).name,
                )
                continue
            ts_string, reading, _ = split
            ts = datetime.fromisoformat(ts_string)
            if (
                self.start - timedelta(seconds=1)
                <= ts
                <= self.end + timedelta(seconds=1)
            ):
                power_statistics.append(
                    {
                        "timestamp": ts,
                        "reading": int(reading),
                    },
                )
        return power_statistics

    def parse_iperf(self, *filenames: str) -> list[dict]:
        """Read and parse iperf output from file."""
        output: list[dict] = []
        for filename in filenames:
            path = self.result_dir / filename
            if path.exists():
                self.log.info("Parsing %s", path.name)
                with path.open() as file:
                    output.append(json.load(file))
        return output

    def average_cpu_percentage(self, router_number: Literal[1, 2] | None) -> float:
        """Calculate average CPU utilization for a router."""
        match router_number:
            case 1:
                stats = self.router1_cpu
            case 2:
                stats = self.router2_cpu
            case _:
                stats = self.router1_cpu + self.router2_cpu
        utilization_values = []
        for row in stats:
            cpu_load_all = row["cpu-load"][0]
            # "all" should always be first, raise if expectation was invalid
            if cpu_load_all["cpu"] != "all":
                self.log.critical("First row in cpu-loads was not 'all'!")
                raise ValueError
            utilization_values.append(100 - cpu_load_all["idle"])
        return numpy.mean(utilization_values)

    def average_power(self, router_number: Literal[1, 2] | None) -> float:
        """Calculate average power consumption for a router."""
        match router_number:
            case None:
                return numpy.mean(
                    [
                        row["reading"]
                        for row in self.router1_power + self.router2_power
                    ],
                )
            case 1:
                return numpy.mean(
                    [row["reading"] for row in self.router1_power],
                )
            case 2:
                return numpy.mean(
                    [row["reading"] for row in self.router2_power],
                )


def _parse_mpstat_datetime(timestamp: str, date: str) -> datetime:
    """Parse one mpstat entry's timestamp into a `datetime`."""
    return datetime.strptime(
        f"{date} {timestamp}",
        "%m/%d/%Y %I:%M:%S %p",
    ).astimezone(UTC)
