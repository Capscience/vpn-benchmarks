"""Results of a benchmark containing multiple runs."""

import logging
from pathlib import Path

import numpy as np

from analysis.run_results import BenchmarkRunResults


class BenchmarkResults:
    """Class for handling benchmark analysis."""

    def __init__(self, directory: Path) -> None:
        """Validate directory and init object."""
        self.directory: Path = directory
        self.log = logging.getLogger("analysis")
        self.runs: list[BenchmarkRunResults] = []
        self.validate()
        self.runs = []
        for run_dir in self.directory.iterdir():
            try:
                self.runs.append(BenchmarkRunResults(run_dir))
            except:  # noqa: E722, PERF203
                self.log.exception(
                    "Failed to analyze run dir %s!",
                    run_dir,
                )

    def validate(self) -> None:
        """Validate directory and it's contents."""
        error_message = "Invalid benchmark directory!"
        if not self.directory.exists():
            self.log.warning(
                "Benchmark directory %s is missing!",
                self.directory,
            )
            raise ValueError(error_message)
        if not self.directory.is_dir():
            self.log.warning(
                "Benchmark directory %s is not a directory!",
                self.directory,
            )
            raise ValueError(error_message)

    def print_summary(self) -> None:
        """Print the summary of each protocol in benchmark."""
        param_grouped_runs: dict[
            str, dict[str, list[BenchmarkRunResults]],
        ] = {}
        for run in self.runs:
            # Strip `-run=[0-9]+` from run directory name
            params, protocol, _ = run.result_dir.name.rsplit("-", maxsplit=2)
            if params in param_grouped_runs:
                if protocol in param_grouped_runs[params]:
                    param_grouped_runs[params][protocol].append(run)
                else:
                    param_grouped_runs[params][protocol] = [run]
            else:
                param_grouped_runs[params] = {protocol: [run]}

        print("Summary:")  # noqa: T201
        print()  # noqa: T201
        for params, protocol_runs in param_grouped_runs.items():
            print(params)  # noqa: T201
            print()  # noqa: T201
            for protocol, runs in protocol_runs.items():
                stats = np.mean([run.stats() for run in runs])
                if len(runs) > 1:
                    print(f"{protocol} {len(runs)} run average:")  # noqa: T201
                else:
                    print(f"{protocol} stats:")  # noqa: T201
                print(stats)  # noqa: T201

    def detailed_summary(self) -> None:
        """Print the summary of each benchmark run."""
        for run in self.runs:
            print(f"{run.params['protocol']} run {run.params['run']}")  # noqa: T201
            print(run.stats())  # noqa: T201
