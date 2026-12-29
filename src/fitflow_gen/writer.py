"""Write generated tables to Parquet, labelled as synthetic.

Output must be byte-identical for the same config and seed, so no timestamps,
hostnames or other run-specific values are written into file metadata.
"""

from __future__ import annotations

from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

SYNTHETIC_METADATA = {
    b"synthetic": b"true",
    b"generator": b"fitflow_gen",
    b"notice": b"Synthetic data for a fictional gym chain. Not real customer or business data.",
}


def write_tables(tables: dict[str, pa.Table], out_dir: Path) -> list[Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, table in sorted(tables.items()):
        labelled = table.replace_schema_metadata(
            {**(table.schema.metadata or {}), **SYNTHETIC_METADATA}
        )
        path = out_dir / f"{name}.parquet"
        pq.write_table(labelled, path, compression="zstd")
        written.append(path)
    return written
