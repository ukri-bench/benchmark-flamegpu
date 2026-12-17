#! /usr/bin/env python3
import argparse
import json
import pathlib
import re

import matplotlib.pyplot as plt
import pandas as pd
import seaborn as sns

DEFAULT_VARIABLES = ["message_count", "perceived_count"]
# Statistics read from the json, keyed by the label used in the plot
JSON_STATS = {"mean": "mean", "stddev": "standard_deviation", "max": "max"}
STATS = ["mean", "stddev", "max", "total"]
# Keys that may hold the agent count if it is stored in the json
COUNT_KEYS = {"agent_count", "agentcount", "population", "population_size", "pop_size", "num_agents", "n_agents", "count"}


def find_count_in_json(obj):
    """Recursively search config-like sections of the json for an agent count."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key == "steps":
                continue  # per-step data, not config
            if key.lower() in COUNT_KEYS and isinstance(value, int) and not isinstance(value, bool):
                return value
            found = find_count_in_json(value)
            if found is not None:
                return found
    return None


def find_count_in_name(json_file, pattern):
    """Extract the agent count from the file name.

    With a pattern, use its first group. Without one, use the largest number in the name.
    """
    if pattern:
        match = re.search(pattern, json_file.name)
        return int(match.group(1)) if match else None
    numbers = [int(n) for n in re.findall(r"\d+", json_file.stem)]
    return max(numbers) if numbers else None


def parse_steps(data, label, agent, state, variables, agent_count):
    """Turn a loaded simulation log into a long-form DataFrame.

    Columns: file, step_index, variable, stat, value
    "total" (mean * agent_count) is included when agent_count is known.
    """
    rows = []
    for step in data.get("steps", []):
        step_index = step["step_index"]
        try:
            # Each state holds a list of entries; take the first (as in the logged output)
            step_vars = step["agents"][agent][state][0]["variables"]
        except (KeyError, IndexError, TypeError):
            continue
        for variable in variables:
            if variable not in step_vars:
                continue
            values = {stat: step_vars[variable][key] for stat, key in JSON_STATS.items()}
            if agent_count is not None:
                values["total"] = values["mean"] * agent_count
            for stat, value in values.items():
                rows.append(
                    {
                        "file": label,
                        "step_index": step_index,
                        "variable": variable,
                        "stat": stat,
                        "value": value,
                    }
                )

    return pd.DataFrame(rows, columns=["file", "step_index", "variable", "stat", "value"])


def file_labels(input_files):
    """Use the file name as the series label, or the full path if names clash."""
    names = [p.name for p in input_files]
    if len(set(names)) == len(names):
        return names
    return [str(p) for p in input_files]


def main():
    parser = argparse.ArgumentParser("plot boids message count over time")
    parser.add_argument("input", nargs="+", type=pathlib.Path, help="input json files")
    parser.add_argument("-o", "--output", type=pathlib.Path, help="save the figure to this path instead of showing it")
    parser.add_argument("--agent", default="Boid", help="agent name (default: %(default)s)")
    parser.add_argument("--state", default="default", help="agent state (default: %(default)s)")
    parser.add_argument(
        "--variables", nargs="+", default=DEFAULT_VARIABLES, help="variables to plot (default: %(default)s)"
    )
    parser.add_argument(
        "--yscale",
        choices=["linear", "log", "symlog"],
        default="linear",
        help="y axis scale (default: %(default)s)",
    )
    parser.add_argument(
        "--sharey", action="store_true", help="share the y axis across each row (each variable's min/mean/max)"
    )
    parser.add_argument(
        "--agent-count",
        type=int,
        help="number of agents, used for the total (default: read from the json, else from the file name)",
    )
    parser.add_argument(
        "--count-regex",
        help="regex with one group that extracts the agent count from the file name, e.g. 'pop(\\d+)' "
        "(default: the largest number in the file name)",
    )
    parser.add_argument("--dpi", type=int, default=150, help="dpi when saving (default: %(default)s)")
    args = parser.parse_args()

    input_files = [pathlib.Path(p) for p in args.input]
    print(input_files)

    frames = []
    for json_file, label in zip(input_files, file_labels(input_files)):
        with open(json_file, "r") as f:
            data = json.load(f)
        agent_count, source = args.agent_count, "--agent-count"
        if agent_count is None:
            agent_count, source = find_count_in_json(data), "json"
        if agent_count is None:
            agent_count, source = find_count_in_name(json_file, args.count_regex), "file name"
        if agent_count is None:
            print(f"warning: no agent count found for {json_file}; total will not be plotted for it")
        else:
            print(f"{json_file}: agent count {agent_count} (from {source})")
            label = f"{label} (n={agent_count:,})"
        df = parse_steps(data, label, args.agent, args.state, args.variables, agent_count)
        if df.empty:
            print(f"warning: no data for {args.agent}/{args.state} {args.variables} in {json_file}")
            continue
        frames.append(df)

    if not frames:
        raise SystemExit("error: no data to plot")
    df = pd.concat(frames, ignore_index=True)

    sns.set_theme(style="whitegrid")

    stats = [s for s in STATS if s in df["stat"].unique()]
    # One row per variable, one column per statistic, one coloured line per input file
    g = sns.relplot(
        data=df,
        kind="line",
        x="step_index",
        y="value",
        hue="file",
        row="variable",
        col="stat",
        row_order=[v for v in args.variables if v in df["variable"].unique()],
        col_order=stats,
        height=3.2,
        aspect=1.3,
        legend=False,
        facet_kws={"sharex": True, "sharey": "row" if args.sharey else False},
    )
    g.set_axis_labels("Step", "")
    stat_labels = {"mean": "mean", "stddev": "std dev", "max": "max", "total": "total (mean × agents)"}
    for (variable, stat), ax in g.axes_dict.items():
        ax.set_title(f"{variable}: {stat_labels[stat]}")
        if args.yscale == "symlog":
            ax.set_yscale("symlog", linthresh=1)
        else:
            ax.set_yscale(args.yscale)

    # A single figure-level legend, to the right of the grid and outside every axis
    palette = sns.color_palette(n_colors=df["file"].nunique())
    handles = [plt.Line2D([], [], color=c, lw=2) for c in palette]
    g.figure.legend(
        handles,
        list(df["file"].unique()),
        title="File",
        loc="center left",
        bbox_to_anchor=(1.0, 0.5),
        frameon=False,
    )
    g.figure.tight_layout()

    if args.output:
        g.savefig(args.output, dpi=args.dpi, bbox_inches="tight")
        print(f"saved {args.output}")
    else:
        plt.show()


if __name__ == "__main__":
    main()
