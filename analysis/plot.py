"""Create plots for visualizing results."""
from orchestration.params import Protocol

from typing import Any

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.axes import Axes
from matplotlib.figure import Figure

CpuSeries = dict[str, dict[str, list[Any]]]


def _extract_series(statistics: list[dict[str, Any]]) -> CpuSeries:
    """Turn an mpstat `statistics` list into per-cpu series.

    Returns {cpu_id: {"timestamps": [...], "util": [...]}}.
    """
    series: CpuSeries = {}
    for sample in statistics:
        timestamp = sample["timestamp"]
        for cpu_entry in sample["cpu-load"]:
            cpu_id = cpu_entry["cpu"]
            utilization = 100.0 - cpu_entry.get("idle", 0.0)
            bucket = series.setdefault(cpu_id, {"timestamps": [], "util": []})
            bucket["timestamps"].append(timestamp)
            bucket["util"].append(utilization)
    return series


def _plot_machine(
    ax: Axes,
    statistics: list[dict[str, Any]],
    subtitle: str,
) -> None:
    """Plot one machine's per-core + total utilization onto `ax`."""
    series = _extract_series(statistics)

    def sort_key(cpu_id: str) -> tuple[int, int]:
        return (1, 0) if cpu_id == "all" else (0, int(cpu_id))

    x_labels: list[str] = []
    for cpu_id in sorted(series.keys(), key=sort_key):
        x_labels = series[cpu_id]["timestamps"]
        y = series[cpu_id]["util"]
        x = range(len(x_labels))

        is_total = cpu_id == "all"
        ax.plot(
            x,
            y,
            label="Total" if is_total else f"CPU {cpu_id}",
            linestyle="--" if is_total else "-",
            linewidth=2.5 if is_total else 1.5,
            color="black" if is_total else None,
        )

    if x_labels:
        step = max(1, len(x_labels) // 10)
        tick_positions = list(range(0, len(x_labels), step))
        ax.set_xticks(tick_positions)
        ax.set_xticklabels(
            [x_labels[i] for i in tick_positions],
            rotation=45,
            ha="right",
        )

    ax.set_xlabel("Time")
    ax.set_ylabel("CPU Utilization (%)")
    ax.set_title(subtitle)
    ax.set_ylim(0, 100)
    ax.grid(visible=True, alpha=0.3)
    ax.legend(loc="upper left", bbox_to_anchor=(1.02, 1))


def plot_mpstat_utilization(
    router1_statistics: list[dict[str, Any]],
    router2_statistics: list[dict[str, Any]],
    title: str = "CPU Utilization",
    output_path: str = "cpu_utilization.png",
) -> Figure:
    """Plot CPU utilization per core plus the total.

    Parameters
    ----------
    router1_statistics : list[dict]
        The `statistics` list from router 1's mpstat JSON output
        (i.e. data["sysstat"]["hosts"][0]["statistics"]).
    router2_statistics : list[dict]
        Same, for router 2.
    title : str
        Overall figure title.
    output_path : str
        File path to save the resulting PNG plot to.

    Returns
    -------
    matplotlib.figure.Figure

    """
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(16, 6))

    _plot_machine(ax1, router1_statistics, "Router 1")
    _plot_machine(ax2, router2_statistics, "Router 2")

    fig.suptitle(title, fontsize=14)
    fig.tight_layout()

    return fig


def plot_speed_comparison(
    results: dict[str, list],
    title: str,
    ax: plt.Axes | None = None,
    unit_divisor: float = 1e9,
    unit_label: str = "Gbps",
) -> Figure:
    """Plot average speed per protocol with error bars.

    Args:
        results: Mapping of protocol name to list of benchmark
            runs, each exposing a stats() method with a `speed`
            field in bits per second.
        title: A title for the plot
        ax: Existing Axes to draw on. A new figure/axes is
            created if not provided.
        unit_divisor: Divisor applied to convert bps into the
            desired display unit.
        unit_label: Label used for the y-axis and value unit.

    Returns:
        The Figure the bar chart was drawn on.

    """
    protocols = list(results.keys())
    means = []
    stds = []

    for protocol in protocols:
        speeds = np.array(
            [run.stats().speed for run in results[protocol]],
            dtype=float,
        )
        speeds /= unit_divisor
        means.append(speeds.mean())
        stds.append(speeds.std(ddof=1) if len(speeds) > 1 else 0.0)

    if ax is None:
        fig, ax = plt.subplots()

    x = np.arange(len(protocols))
    ax.bar(
        x,
        means,
        yerr=stds,
        capsize=5,
        color="steelblue",
        edgecolor="black",
    )
    ax.set_xticks(x)
    ax.set_xticklabels(protocols)
    ax.set_ylim(0, 10)
    ax.set_ylabel(f"Average speed ({unit_label})")
    ax.set_title("VPN Protocol Speed Comparison")

    fig.suptitle(title, fontsize=14)
    fig.tight_layout()

    return fig
