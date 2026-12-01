"""read energyplus results databases"""
import argparse
import contextlib
import csv
import io
import os
import re
import sqlite3

from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import inquirer
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import yaml

from idfhub.ast_utils import get_dependencies, eval_expr

INTERVAL_MINUTES = "interval_minutes"

class CheckForFiles:
    """Recherche fichiers suivant extension"""
    def __init__(self, folder_path) -> None:
        """Initialize."""
        self.names: list[str] = []
        self.folder_path: str = os.path.abspath(folder_path)

    def get_names(self) -> list[str]:
        """Return list of files paths."""
        return self.names

    def path(self, name):
        """Return the path"""
        return os.path.join(self.folder_path, name)

    def filter_extension(self, ext="lite") -> None:
        """Filter files with extension ext."""
        folder_path = self.folder_path
        for name in [name for name in os.listdir(folder_path) if name not in [".",".."]]:
            full_path = self.path(name)
            if os.path.isfile(full_path) and name.split(".")[-1] == ext:
                self.names.append(name)


def list_variables(db):
    """list variables stored in the sql"""
    with sqlite3.connect(db) as con:
        rows = con.execute("""
            SELECT DISTINCT
                KeyValue,
                Name,
                Units
            FROM ReportDataDictionary
            ORDER BY Name, KeyValue
        """)
        for key, name, units in rows:
            print(f"{name:50} | {key:40} | {units:10}")


def explore(db):
    """sql exploration
    to identify the periods : main run, design day(s)"""
    with sqlite3.connect(db) as con:
        rows = con.execute("""
            SELECT
                EnvironmentPeriodIndex,
                EnvironmentName
            FROM EnvironmentPeriods
        """).fetchall()
    for row in rows:
        print(row)


def table_info(db, table_name):
    """fetch table info"""
    with sqlite3.connect(db) as con:
        return con.execute(
            f"PRAGMA table_info({table_name})"
        ).fetchall()


def list_table_names(db):
    """List table names."""
    with sqlite3.connect(db) as con:
        return [
            row[0]
            for row in con.execute("""
                SELECT name
                FROM sqlite_master
                WHERE type = 'table'
                ORDER BY name;
            """)
        ]


def energyplus_date(y, mo, d, h, mi,
    tz_name="Europe/Paris",
    mode="human"
):
    """Manage EnergyPlus date/time."""
    tz = ZoneInfo(tz_name)
    # EnergyPlus peut utiliser 24:00 pour la fin de journée.
    dt = datetime(y, mo, d, h % 24, mi, tzinfo=tz)
    if h == 24:
        dt += timedelta(days=1)
    return dt if mode=="human" else int(dt.timestamp())


def fetch(con, name, key, config):
    """fetch datas related to name and key"""
    date_field = "t.Year, t.Month, t.Day, t.Hour, t.Minute"
    rows = con.execute(f"""
        SELECT
            {date_field},
            r.Value
        FROM ReportData r
        JOIN ReportDataDictionary d
            ON r.ReportDataDictionaryIndex =
               d.ReportDataDictionaryIndex
        JOIN Time t
            ON r.TimeIndex = t.TimeIndex
        JOIN EnvironmentPeriods e
            ON t.EnvironmentPeriodIndex =
               e.EnvironmentPeriodIndex
        WHERE d.Name = ?
          AND d.KeyValue = ?
          AND e.EnvironmentName = ?
        ORDER BY t.TimeIndex
    """, (name, key, config["environment"])).fetchall()
    if not rows:
        print(f"WARNING: no data for {name} / {key}")
        return None, None
    dates = []
    for y, mo, d, h, mi, _ in rows:
        dt = energyplus_date(y, mo, d, h, mi)
        dates.append(dt)
    values = [value for *_, value in rows]
    return dates, values


def get_dictionary_indexes(con, config, accumulate=False):
    """Return dictionary indexes for requested variables."""
    variables = []
    # 2 options:
    # - soit on accumule des variables pour des bilans énergétiques
    # - soit on produit des graphiques
    # on ne fait jamais les 2 en même temps
    if accumulate:
        for definition in config.get("accumulate", {}).values():
            if not isinstance(definition, dict):
                continue
            if "expression" not in definition:
                continue
            expression = definition["expression"]
            variables.extend(get_dependencies(expression) - {INTERVAL_MINUTES})
    else:
        for thema in config.get("variables", {}).values():
            if isinstance(thema, list):
                for variable in thema:
                    variables.append(variable)
            if isinstance(thema, str):
                # we have a formula so we must get the dependencies
                variables.extend(get_dependencies(thema))
    variables = list(dict.fromkeys(variables))
    if not variables:
        return {}
    conditions = []
    params = []
    for variable in variables:
        if variable == INTERVAL_MINUTES:
            continue
        conditions.append(
            "(Name = ? AND KeyValue = ?)"
        )
        params.extend([
            config[variable]["name"],
            config[variable]["key"],
        ])
    query = f"""
        SELECT
            ReportDataDictionaryIndex,
            Name,
            KeyValue
        FROM ReportDataDictionary
        WHERE {" OR ".join(conditions)}
    """
    rows = con.execute(query, params).fetchall()
    return {
        (name, key): index
        for index, name, key in rows
    }


def fetch_for_accumulate(con, config):
    """specific fetch for accumulation"""
    indexes = get_dictionary_indexes(
        con, config, accumulate=True
    )
    if not indexes:
        return {}
    index_to_variable = {
        index: variable
        for variable, index in indexes.items()
    }
    placeholders = ", ".join(
        "?" for _ in index_to_variable
    )
    query = f"""
        SELECT
            r.TimeIndex,
            t.Year,
            t.Month,
            t.Interval,
            r.ReportDataDictionaryIndex,
            r.Value
        FROM ReportData r
        JOIN Time t
            ON r.TimeIndex = t.TimeIndex
        JOIN EnvironmentPeriods e
            ON t.EnvironmentPeriodIndex =
               e.EnvironmentPeriodIndex
        WHERE r.ReportDataDictionaryIndex IN ({placeholders})
          AND e.EnvironmentName = ?
        ORDER BY r.TimeIndex
    """
    params = list(index_to_variable)
    params.append(config["environment"])
    rows = con.execute(query, params).fetchall()
    data = {
        variable: {
            "time_index": [],
            "months": [],
            "years": [],
            "values": [],
            INTERVAL_MINUTES: [],
        }
        for variable in indexes
    }
    for ti, y, mo, interval, dict_index, value in rows:
        variable = index_to_variable[dict_index]
        data[variable]["time_index"].append(ti)
        data[variable]["years"].append(y)
        data[variable]["months"].append(mo)
        data[variable][INTERVAL_MINUTES].append(interval)
        data[variable]["values"].append(value)
    return data


def fetch_many(con, config,
    tz_name="Europe/Paris",
    mode="human"
):
    """Fetch several EnergyPlus variables sharing the same dates."""
    indexes = get_dictionary_indexes(con, config)
    if not indexes:
        return {}
    index_to_variable = {
        index: variable
        for variable, index in indexes.items()
    }
    placeholders = ", ".join(
        "?" for _ in index_to_variable
    )
    query = f"""
        SELECT
            r.TimeIndex,
            t.Year,
            t.Month,
            t.Day,
            t.Hour,
            t.Minute,
            r.ReportDataDictionaryIndex,
            r.Value
        FROM ReportData r
        JOIN Time t
            ON r.TimeIndex = t.TimeIndex
        JOIN EnvironmentPeriods e
            ON t.EnvironmentPeriodIndex =
               e.EnvironmentPeriodIndex
        WHERE r.ReportDataDictionaryIndex IN ({placeholders})
          AND e.EnvironmentName = ?
        ORDER BY r.TimeIndex
    """
    params = list(index_to_variable)
    params.append(config["environment"])
    rows = con.execute(query, params).fetchall()
    data = {
        variable: {
            "dates": [],
            "values": []
        }
        for variable in indexes
    }
    for _, y, mo, d, h, mi, dict_index, value in rows:
        dt = energyplus_date(y, mo, d, h, mi, tz_name=tz_name, mode=mode)
        variable = index_to_variable[dict_index]
        data[variable]["dates"].append(dt)
        data[variable]["values"].append(value)
    return data


def composite_key(config, variable, label=False):
    """return tuple (report name, key)"""
    name = config[variable]["name"]
    key = config[variable]["key"]
    if label:
        label = config[variable].get(
            "label",
            f"{name} — {key}",
        )
        return (name, key), label
    return (name, key)


def accumulator(db, config, period="month"):
    """Accumulator engine"""
    if period not in ("month", "year"):
        raise ValueError("period must be 'month' or 'year'")
    formulas = config.get("accumulate", {})
    if not formulas:
        return {}
    with sqlite3.connect(db) as con:
        data = fetch_for_accumulate(con, config)
    results = {}
    initial = {"positive": 0.0, "negative": 0.0, "total": 0.0}
    for name, definition in formulas.items():
        if not isinstance(definition, dict):
            continue
        values_by_name = {}
        months = None
        years = None
        time_index = None
        if "expression" not in definition:
            continue
        expression = definition["expression"]
        split_sign = definition.get("split_sign", False)
        dependencies = get_dependencies(expression)
        for variable in dependencies:
            if variable == INTERVAL_MINUTES:
                continue
            source = data[composite_key(config, variable)]
            if time_index is None:
                time_index = source["time_index"]
            elif not np.array_equal(time_index, source["time_index"]):
                raise ValueError(
                    f"Incompatible time intervals in accumulation '{name}': "
                    f"{variable}"
                )
            if months is None:
                months = source["months"]
            if years is None:
                years = source["years"]
            if INTERVAL_MINUTES not in values_by_name:
                values_by_name[INTERVAL_MINUTES] = np.asarray(
                    source[INTERVAL_MINUTES]
                )
            values_by_name[variable] = np.asarray(
                source["values"]
            )
        computed = eval_expr(expression, values_by_name)
        totals = defaultdict(initial.copy)
        for month, year, value in zip(months, years, computed):
            key = (year, month) if period == "month" else year
            value = float(value)
            if split_sign:
                if value > 0:
                    totals[key]["positive"] += value
                elif value < 0:
                    totals[key]["negative"] += -value
            else:
                totals[key]["total"] += value
        results[name] = {
            "split_sign": split_sign,
            "rows": [
                {"period": key, **totals[key]}
                for key in sorted(totals)
            ]
        }
    return results


def print_accumulations(results):
    """Print accumulated formulas."""
    columns = {}
    # column width
    c_w = max(len(name) for name in results) + 5
    header_tab = f"{'Period':<12}"
    for name, result in results.items():
        if result["split_sign"]:
            header_tab += "".join(
                f"{lib:>{c_w}}"
                for lib in (
                    f"{name}_{metric}"
                    for metric in ["tax", "bump"]
                )
            )
            columns[name] = ("positive", "negative")
        else:
            header_tab = f"{header_tab}{name:>{c_w}}"
            columns[name] = ("total",)
    print(header_tab)

    periods = sorted({
        row["period"]
        for result in results.values()
        for row in result["rows"]
    })
    for period in periods:
        if isinstance(period, tuple):
            period_label = f"{period[0]}-{period[1]:02d}"
        else:
            period_label = str(period)
        output_tab = f"{period_label:<12}"
        for name, result in results.items():
            row = next(
                (
                    item for item in result["rows"]
                    if item["period"] == period
                ),
                None,
            )
            if row is not None:
                output_tab += "".join(
                    f"{row[column]:>{c_w}.3f}" for column in columns[name]
                )
            else:
                output_tab += f"{'':>{c_w}}" * len(columns[name])
        print(output_tab)


def filter_hours(dates, values, day_start=None, day_stop=None):
    """Filter time series to keep only data within the specified hours."""
    if day_start is None and day_stop is None:
        return dates, values
    dates = np.asarray(dates)
    values = np.asarray(values)

    hours = np.array([
        date.hour + date.minute / 60 + date.second / 3600
        for date in dates
    ])

    mask = np.ones(len(dates), dtype=bool)

    if day_start is not None:
        mask &= hours >= day_start
    if day_stop is not None:
        mask &= hours <= day_stop

    return dates[mask], values[mask]


def multidb_plot_variables(dbs: dict[str, str], config: dict):
    """Plot variables declared in the yaml for multiple sql databases.
    permits to compare 2 scenarios"""
    nb = len(config["variables"])
    if nb < 1:
        return
    colors = config.get("colors", {})
    day_start = config.get("day_start")
    day_stop = config.get("day_stop")
    with contextlib.ExitStack() as stack:
        cons = {
            db_name: stack.enter_context(sqlite3.connect(db_path))
            for db_name, db_path in dbs.items()
        }
        datas = {
            db_name: fetch_many(con, config)
            for db_name, con in cons.items()
        }
        fig, ax = plt.subplots(nb, 1, sharex=True, squeeze=False)
        if "title" in config:
            fig.suptitle(config["title"])
        ax = ax[:, 0]
        for i, (thema_name, thema) in enumerate(config["variables"].items()):
            if isinstance(thema, str):
                dependencies = get_dependencies(thema)
                values_by_name: dict[str, dict] = {db_name: {} for db_name in cons}
                dates: list = []
                for variable in dependencies:
                    identifier = composite_key(config, variable)
                    for db_name in cons:
                        if not dates:
                            dates = datas[db_name][identifier]["dates"]
                        values_by_name[db_name][variable] = np.array(
                            datas[db_name][identifier]["values"]
                        )
                for db_name in cons:
                    dates, values = filter_hours(
                        dates,
                        eval_expr(thema, values_by_name[db_name])
                    )
                    color = colors.get(db_name)
                    ax[i].plot(dates, values, label=db_name, color=color)
            elif isinstance(thema, list):
                for variable in thema:
                    identifier = composite_key(config, variable)
                    for db_name in cons:
                        dates = datas[db_name][identifier]["dates"]
                        values = datas[db_name][identifier]["values"]
                        dates, values = filter_hours(
                            dates,
                            values,
                            day_start=day_start,
                            day_stop=day_stop
                        )
                        kwargs = {}
                        if config.get("style") == "marker":
                            kwargs = {
                                "linestyle": "None",
                                "marker": ".",
                                "markersize": 2
                            }
                        ax[i].plot(dates, values, label=db_name, **kwargs)
            ax[i].set_ylim(
                config.get("y_bottom"),
                config.get("y_top")
            )
            ax[i].set_xlabel("date")
            ax[i].set_ylabel(
                config.get(thema_name, {}).get("label", thema_name)
            )
            ax[i].grid(True)
            ax[i].legend()
    fig.tight_layout()
    plt.show()


def plot_variable(ax, dates, values, label, overlay_years=False, color=None):
    """plot a single serie on an matplotlib axe"""
    if not overlay_years:
        ax.plot(
            dates,
            values,
            label=label,
            color=color
        )
        return
    # overlay mode
    # Regroupement par année
    yearly_data = defaultdict(
        lambda: ([], [])
    )
    for date, value in zip(dates, values):
        year = date.year
        yearly_data[year][0].append(
            date.replace(year=2000)
        )
        yearly_data[year][1].append(value)
    for year, (year_dates, year_values) in (
        yearly_data.items()
    ):
        ax.plot(
            year_dates,
            year_values,
            label=year
        )


def plot_variables(db, config, overlay_years=True):
    """Plot variables declared in the yaml.
    For a single database !
    overlay mode to overlap successive years
    TODO : prise en compte des années bisextiles
    """
    nb = len(config["variables"])
    if nb < 1:
        return
    fig, ax = plt.subplots(
        nb,
        1,
        sharex=True,
        squeeze=False,
    )
    if "title" in config:
        fig.suptitle(config["title"])
    ax = ax[:, 0]
    with sqlite3.connect(db) as con:
        data = fetch_many(con, config)
        for i, (thema_name, thema) in enumerate(
            config["variables"].items()
        ):
            if isinstance(thema, str):
                variables = get_dependencies(thema)
                values_by_name = {}
                dates = []
                for variable in variables:
                    identifier = composite_key(config, variable)
                    if not dates:
                        dates = data[identifier]["dates"]
                    values_by_name[variable] = np.array(
                        data[identifier]["values"]
                    )
                plot_variable(
                    ax[i],
                    dates,
                    eval_expr(thema, values_by_name),
                    label=None,
                    overlay_years=overlay_years
                )
                ax[i].set_ylabel(
                    config.get(thema_name, {}).get("label", thema_name)
                )
            if isinstance(thema, list):
                labels = {}
                identifiers = {}
                first_variable = None
                for variable in thema:
                    if not first_variable:
                        first_variable = variable
                    identifiers[variable], labels[variable] = composite_key(
                        config, variable, label=True
                    )
                if "stack" in thema_name:
                    values = [
                        data[identifiers[variable]]["values"]
                        for variable in thema
                    ]
                    ax[i].stackplot(
                        data[identifiers[first_variable]]["dates"],
                        *values,
                        labels=labels.values()
                    )
                else:
                    for variable in thema:
                        plot_variable(
                            ax[i],
                            data[identifiers[variable]]["dates"],
                            data[identifiers[variable]]["values"],
                            labels[variable],
                            overlay_years=overlay_years,
                            color=config.get("colors", {}).get(variable)
                        )
                ax[i].set_ylabel(thema_name)
            ax[i].grid(True)
    if overlay_years:
        for axis in ax:
            axis.xaxis.set_major_locator(
                mdates.MonthLocator()
            )
            axis.xaxis.set_major_formatter(
                mdates.DateFormatter("%b")
            )
        handles, labels = ax[0].get_legend_handles_labels()
        fig.legend(
            handles,
            labels,
            loc="upper center",
            bbox_to_anchor=(0.5, 0.96),
            ncol=5,
        )
        fig.tight_layout(rect=[0, 0, 1, 0.92])
    else:
        for axis in ax:
            axis.legend()
        fig.tight_layout()
    plt.show()


def safe_filename(name):
    """Return a filesystem-safe filename."""
    return re.sub(r'[<>:"/\\|?*]', "_", name)


def open_chunk(output_dir, base_name, chunk_number):
    """open chunk"""
    filename = (
        f"{base_name}.csv"
        if chunk_number == 1
        else f"{base_name}_{chunk_number:03d}.csv"
    )
    filepath = output_dir / filename
    csvfile = filepath.open(
        "w",
        newline="",
        encoding="utf-8",
    )
    writer = csv.writer(csvfile)
    writer.writerow(["timestamp", "value"])
    print(f"Exporting: {filepath}")
    return csvfile, writer


def export_variables_csv_chunk(db, config,
    output_dir="exports",
    tz_name="Europe/Paris",
    max_size_mb=1.5,
):
    """Export variables declared in the yaml to CSV files.
    One CSV file per variable, split into chunks if needed.
    First column: Unix timestamp (seconds).
    Second column: value.
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    max_size = int(max_size_mb * 1_000_000)
    with sqlite3.connect(db) as con:
        data = fetch_many(
            con,
            config,
            tz_name=tz_name,
            mode="timestamp",
        )
        for _, thema in config["variables"].items():
            # on n'applique pas les formules, on peut faire du postprocessing ailleurs
            dependencies = thema
            if isinstance(thema, str):
                dependencies = get_dependencies(thema)
            for variable in dependencies:
                identifier = composite_key(config, variable)
                # Export in chunks.
                chunk_index = 1
                current_size = 0
                try:
                    csvfile, writer = open_chunk(
                        output_dir,
                        safe_filename(identifier[0]),
                        chunk_index,
                    )
                    current_size = 0
                    for date, value in zip(
                        data[identifier]["dates"],
                        data[identifier]["values"]
                    ):
                        buffer = io.StringIO(newline="")
                        row_writer = csv.writer(buffer)
                        row_writer.writerow([date, value])
                        row = buffer.getvalue()
                        row_size = len(row.encode("utf-8"))
                        if (
                            current_size + row_size > max_size
                            and current_size > 0
                        ):
                            csvfile.close()
                            chunk_index += 1
                            csvfile, writer = open_chunk(
                                output_dir,
                                safe_filename(identifier[0]),
                                chunk_index,
                            )
                            current_size = 0
                        writer.writerow([date, value])
                        current_size += row_size
                finally:
                    if csvfile is not None:
                        csvfile.close()


def main():
    """main"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--list_tables", action="store_true")
    parser.add_argument("--plot", action="store_true")
    parser.add_argument("--explore", action="store_true")
    parser.add_argument("--csv", action="store_true")
    parser.add_argument("--accumulate", action="store_true")
    parser.add_argument("--period", choices=("month", "year"), default="month")
    parser.add_argument("--yml", default="sql.yaml")
    parser.add_argument("--tz", default="Europe/Paris")
    parser.add_argument("--mb", default=2)
    parser.add_argument("--table_info")
    parser.add_argument("--overlay", default=0)

    args = parser.parse_args()
    with open(args.yml, encoding="utf-8") as f:
        sql_config = yaml.safe_load(f)
    databases = {}
    sql_db_paths = CheckForFiles(
        folder_path=sql_config.get('path')
    )
    sql_db_paths.filter_extension(
        ext="sql"
    )
    remaining = sql_db_paths.get_names().copy()
    while remaining:
        answers = inquirer.prompt([
            inquirer.List(
                "file",
                message="Choose a file",
                choices=remaining,
            ),
            inquirer.Text(
                "name",
                message="Short label for legend",
            ),
        ])
        filename = answers["file"]
        databases[answers["name"]] = sql_db_paths.path(filename)
        remaining.remove(filename)

        if not remaining:
            break

        if not inquirer.confirm(
            "Add another file ?",
            default=False,
        ):
            break
    if args.list:
        for database in databases.values():
            list_variables(database)
        return

    if args.list_tables:
        for database in databases.values():
            print(list_table_names(database))
        return

    if args.table_info:
        print(args.table_info)
        for database in databases.values():
            for line in table_info(database, args.table_info):
                print(line)
        return

    if args.csv:
        for database in databases.values():
            export_variables_csv_chunk(
                database,
                sql_config,
                tz_name=args.tz,
                max_size_mb=args.mb
            )
        return

    if args.accumulate:
        for label, database in databases.items():
            print(label)
            print_accumulations(
                accumulator(database, sql_config, period=args.period)
            )
        return

    if args.plot:
        if len(databases) == 1:
            print(databases.values())
            plot_variables(
                next(iter(databases.values())),
                sql_config,
                overlay_years=args.overlay
            )
            return
        multidb_plot_variables(databases, sql_config)
        return

    if args.explore:
        for database in databases.values():
            explore(database)


if __name__ == "__main__":
    main()
