"""Dataclass for benchmark parameters."""

from dataclasses import dataclass
from typing import Literal

Protocol = Literal[
    "control",
    "ipsec",
    "ipsec+offload",
    "ipsec+pcpu",
    "ipsec+pcpu+offload",
    "ipsec+route",
    "ipsec+route+offload",
    "ipsec+iptfs",
    "ipsec+iptfs+offload",
    "wireguard",
    "openvpn",
]


@dataclass
class Params:
    """Benchmark parameters."""

    port: int
    duration: int
    streams: int
    interval: int
    repetitions: int
    mtu: Literal[1500, 9000]
    gro: bool
    two_way: bool
    protocols: list[Protocol]

    def __str__(self) -> str:
        """Return string representation of params."""
        parts = []
        for field, value in self.__dict__.items():
            if field in ["port", "interval", "repetitions", "protocols"]:
                continue
            parts.append(f"{field}={value}")
        return "-".join(parts)
