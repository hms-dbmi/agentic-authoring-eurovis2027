"""Type-specific handlers for data inspection.

Each handler provides:
  - get_instructions(entry) -> str: How to use query_dataset for this data type
  - sample(entry) -> str: Quick sample of actual data (auto-executed)
"""

from __future__ import annotations

import io
import json
import base64
import struct
import textwrap
from typing import Any

import numpy as np
import pandas as pd
import requests

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

_TIMEOUT = 15  # seconds for HTTP requests


def _truncate(text: str, max_lines: int = 30) -> str:
    lines = text.split("\n")
    if len(lines) > max_lines:
        return "\n".join(lines[:max_lines]) + f"\n... ({len(lines) - max_lines} more lines)"
    return text


def _df_summary(df: pd.DataFrame, name: str = "DataFrame") -> str:
    """Compact summary of a DataFrame."""
    buf = io.StringIO()
    buf.write(f"{name}: {df.shape[0]} rows x {df.shape[1]} cols\n")
    buf.write(f"Columns: {list(df.columns)}\n")
    buf.write(f"Dtypes:\n{df.dtypes.to_string()}\n\n")
    buf.write("First 5 rows:\n")
    buf.write(df.head().to_string(max_colwidth=60))
    buf.write("\n\nValue counts for non-numeric columns:\n")
    for col in df.select_dtypes(include=["object", "category"]).columns[:5]:
        vc = df[col].value_counts()
        top = vc.head(8)
        buf.write(f"  {col}: {len(vc)} unique — top: {dict(top)}\n")
    for col in df.select_dtypes(include=["number"]).columns[:5]:
        buf.write(f"  {col}: min={df[col].min()}, max={df[col].max()}, mean={df[col].mean():.4f}\n")
    return buf.getvalue()


# ===========================================================================
# Group A: CSV handler (requests + pandas)
# ===========================================================================

class CsvHandler:
    """Handles csv-type datasets: download via HTTP, parse with pandas."""

    @staticmethod
    def get_instructions(entry: dict) -> str:
        url = entry["url"]
        sep = entry.get("separator", ",")
        has_header = entry.get("header", True)
        fields = entry.get("fields", [])

        field_desc = "\n".join(
            f"  - {f[0]} ({f[1]})" + (f" — {f[2]}" if len(f) > 2 else "")
            for f in fields
        ) if fields else "  (no field definitions in catalog)"

        header_arg = "0" if has_header else "None"
        col_names = [f[0] for f in fields] if fields and not has_header else None
        names_arg = f", names={col_names}" if col_names else ""

        return textwrap.dedent(f"""\
            Dataset type: CSV (tabular text file)
            URL: {url}
            Separator: {repr(sep)}
            Header row: {has_header}

            Fields:
            {field_desc}

            === How to query with query_dataset ===
            Write Python code using pandas. The code runs in an environment with
            pandas (as pd), numpy (as np), and requests pre-imported.

            Example:
            ```python
            df = pd.read_csv("{url}", sep={repr(sep)}, header={header_arg}{names_arg})
            print(df.head(10))
            print(df.describe())
            print(df["COLUMN_NAME"].value_counts())
            ```
        """)

    @staticmethod
    def _detect_sep(text: str, declared_sep: str) -> str:
        """Auto-detect separator if declared one produces single-column output."""
        first_line = text.split("\n")[0]
        if first_line.count(declared_sep) > 0:
            return declared_sep
        # Try common alternatives
        for alt in ["\t", ",", ";", " "]:
            if alt != declared_sep and first_line.count(alt) > 0:
                return alt
        return declared_sep

    @staticmethod
    def sample(entry: dict) -> str:
        url = entry["url"]
        sep = entry.get("separator", ",")
        has_header = entry.get("header", True)
        fields = entry.get("fields", [])

        header_arg = 0 if has_header else None
        col_names = [f[0] for f in fields] if fields and not has_header else None

        try:
            r = requests.get(url, timeout=_TIMEOUT)
            r.raise_for_status()
            # Auto-detect separator if declared one doesn't split properly
            actual_sep = CsvHandler._detect_sep(r.text, sep)
            kwargs: dict[str, Any] = {"sep": actual_sep, "header": header_arg}
            if col_names:
                kwargs["names"] = col_names
            df = pd.read_csv(io.StringIO(r.text), **kwargs)
            note = ""
            if actual_sep != sep:
                note = f"NOTE: catalog separator={repr(sep)} didn't work; auto-detected {repr(actual_sep)}\n\n"
            return note + _df_summary(df, entry.get("name", "CSV"))
        except Exception as e:
            return f"Error sampling CSV: {e}"


# ===========================================================================
# Group B: BigWig handler (pyBigWig)
# ===========================================================================

class BigWigHandler:
    """Handles bigwig-type datasets: pyBigWig for binary signal tracks."""

    @staticmethod
    def get_instructions(entry: dict) -> str:
        url = entry["url"]
        assembly = entry.get("assembly", "unknown")

        return textwrap.dedent(f"""\
            Dataset type: BigWig (binary genomic signal track)
            URL: {url}
            Assembly: {assembly}

            === How to query with query_dataset ===
            Write Python code using pyBigWig. Pre-imported: pyBigWig, numpy (as np).

            Example:
            ```python
            import pyBigWig
            bw = pyBigWig.open("{url}")

            # List chromosomes and sizes
            print(dict(list(bw.chroms().items())[:5]))

            # Get signal values for a region
            vals = bw.values("chr1", 1000000, 1010000)
            arr = np.array(vals)
            print(f"Region stats: mean={{np.nanmean(arr):.2f}}, max={{np.nanmax(arr):.2f}}")

            # Get summary statistics (mean over 10 bins)
            stats = bw.stats("chr1", 0, 10000000, nBins=10)
            print("Binned means:", stats)

            # Get intervals with values
            intervals = bw.intervals("chr1", 1000000, 1100000)
            print(f"{{len(intervals)}} intervals in region")
            for iv in intervals[:5]:
                print(f"  {{iv[0]}}-{{iv[1]}}: {{iv[2]:.2f}}")

            bw.close()
            ```
        """)

    @staticmethod
    def sample(entry: dict) -> str:
        url = entry["url"]
        try:
            import pyBigWig
            bw = pyBigWig.open(url)
            header = bw.header()
            chroms = dict(list(bw.chroms().items())[:5])
            first_chrom = list(bw.chroms().keys())[0]
            chrom_len = bw.chroms()[first_chrom]

            # Sample from a mid-region
            mid = chrom_len // 2
            region_size = min(10000, chrom_len)
            vals = bw.values(first_chrom, mid, mid + region_size)
            arr = np.array(vals)

            result = (
                f"BigWig: {entry.get('name', 'unknown')}\n"
                f"Header: {header}\n"
                f"Chromosomes (first 5): {chroms}\n"
                f"Sample region {first_chrom}:{mid}-{mid+region_size}:\n"
                f"  mean={np.nanmean(arr):.4f}, max={np.nanmax(arr):.4f}, "
                f"non-nan={np.count_nonzero(~np.isnan(arr))}/{len(arr)}\n"
            )

            # Get a few intervals
            intervals = bw.intervals(first_chrom, mid, mid + region_size)
            if intervals:
                result += f"  {len(intervals)} intervals in region, first 5:\n"
                for iv in intervals[:5]:
                    result += f"    {iv[0]}-{iv[1]}: {iv[2]:.4f}\n"

            bw.close()
            return result
        except Exception as e:
            return f"Error sampling BigWig: {e}"


# ===========================================================================
# Group C: Tile server handler (HiGlass/Gosling API)
# ===========================================================================

class TileServerHandler:
    """Handles tile-server datasets: multivec, vector, beddb, bedpe, cooler.

    These are served via HiGlass-compatible tile server APIs.
    tileset_info gives metadata; tiles endpoint gives actual data.
    """

    # Map catalog type -> tile API datatype for reference
    TYPE_MAP = {
        "multivec": "multivec",
        "vector": "vector",
        "beddb": "gene-annotation",
        "bedpe": "bedlike",
        "cooler": "matrix",
    }

    @staticmethod
    def _parse_tileset_url(url: str) -> tuple[str, str]:
        """Extract base_url and tileset_id from a tileset_info URL.
        e.g. https://server.gosling-lang.org/api/v1/tileset_info/?d=gene-annotation
        -> ('https://server.gosling-lang.org/api/v1', 'gene-annotation')
        """
        # URL format: {base}/tileset_info/?d={id}
        if "tileset_info" in url:
            base = url.split("/tileset_info")[0]
            tid = url.split("d=")[-1]
            return base, tid
        return url, ""

    @staticmethod
    def get_instructions(entry: dict) -> str:
        url = entry["url"]
        dtype = entry["type"]
        base, tid = TileServerHandler._parse_tileset_url(url)
        assembly = entry.get("assembly", "unknown")

        tile_examples = {
            "multivec": f'tiles/?d={tid}.{14}.{0}',
            "vector": f'tiles/?d={tid}.{14}.{0}',
            "beddb": f'tiles/?d={tid}.{7}.{50}',
            "bedpe": f'tiles/?d={tid}.{10}.{0}',
            "cooler": f'tiles/?d={tid}.{7}.{50}.{50}',
        }
        tile_path = tile_examples.get(dtype, f'tiles/?d={tid}.0.0')

        decode_note = ""
        if dtype in ("multivec", "vector"):
            decode_note = textwrap.dedent("""
            NOTE: Multivec/vector tiles return base64-encoded dense arrays.
            Decode with:
            ```python
            import base64, numpy as np
            tile = data[key]
            raw = base64.b64decode(tile["dense"])
            dtype_map = {"float16": np.float16, "float32": np.float32}
            arr = np.frombuffer(raw, dtype=dtype_map[tile["dtype"]])
            arr = arr.reshape(tile["shape"])
            ```
            """)
            if dtype == "multivec":
                decode_note += textwrap.dedent("""
            Units: each value is the SUM over its bin, so values grow with the bin size of the zoom
            level (bin width in bp = resolutions[zoom]). Gosling plots value / bin width, so divide
            by it before comparing with a chart's y-axis or setting a domain.
            """)
        elif dtype == "beddb":
            decode_note = textwrap.dedent("""
            NOTE: BedDB tiles return arrays of records with genomic fields.
            Each record has: xStart, xEnd, chrOffset, importance, uid, fields[].
            The 'fields' array contains the BED columns.
            """)
        elif dtype == "cooler":
            decode_note = textwrap.dedent("""
            NOTE: Cooler tiles return base64-encoded dense matrices (2D).
            Decode similarly to multivec. The tile address is {zoom}.{x}.{y}.
            """)

        extra_meta = ""
        if entry.get("rowNames"):
            rows = entry["rowNames"]
            shown = rows[:10]
            extra_meta += f"\nRow names (first {len(shown)}): {shown}"
            if len(rows) > 10:
                extra_meta += f" ... ({len(rows)} total)"
        if entry.get("categories"):
            extra_meta += f"\nCategories: {entry['categories']}"
        if entry.get("genomicFields"):
            extra_meta += f"\nGenomic fields: {entry['genomicFields']}"
        if entry.get("valueFields"):
            extra_meta += f"\nValue fields: {entry['valueFields']}"

        return textwrap.dedent(f"""\
            Dataset type: {dtype} (tile server)
            Tileset URL: {url}
            Server base: {base}
            Tileset ID: {tid}
            Assembly: {assembly}
            {extra_meta}

            === How to query with query_dataset ===
            Write Python code using requests to query the tile server API.
            Pre-imported: requests, json, numpy (as np), base64.

            Step 1: Get tileset metadata
            ```python
            info = requests.get("{url}").json()
            print(json.dumps(info, indent=2))
            ```

            Step 2: Fetch a tile
            ```python
            tile_url = "{base}/{tile_path}"
            data = requests.get(tile_url).json()
            key = list(data.keys())[0]
            print(data[key])
            ```
            {decode_note}
        """)

    @staticmethod
    def sample(entry: dict) -> str:
        url = entry["url"]
        dtype = entry["type"]
        base, tid = TileServerHandler._parse_tileset_url(url)

        try:
            # Step 1: tileset_info
            r = requests.get(url, timeout=_TIMEOUT)
            r.raise_for_status()
            info_data = r.json()
            info_key = list(info_data.keys())[0]
            info = info_data[info_key]

            result = f"Tile server: {entry.get('name', 'unknown')} (type={dtype})\n"
            result += f"Datatype: {info.get('datatype')}\n"
            result += f"Zoom range: max_zoom={info.get('max_zoom', 'N/A')}\n"
            result += f"Position range: {info.get('min_pos')} - {info.get('max_pos')}\n"

            if info.get("resolutions"):
                result += f"Resolutions: {info['resolutions']}\n"
            if info.get("shape"):
                result += f"Shape: {info['shape']}\n"
            if info.get("chromsizes"):
                cs = info["chromsizes"]
                if isinstance(cs, dict):
                    result += f"Chromosomes: {list(cs.keys())[:5]}...\n"
                elif isinstance(cs, list):
                    result += f"Chromosomes: {cs[:5]}...\n"
            if info.get("row_infos"):
                ri = info["row_infos"]
                result += f"Row infos (first 5): {ri[:5]}... ({len(ri)} total)\n"

            # Step 2: fetch one tile
            if dtype in ("multivec", "vector"):
                # Use a reasonable zoom level
                max_zoom = info.get("max_zoom")
                resolutions = info.get("resolutions", [])
                if resolutions:
                    zoom = len(resolutions) - 1
                else:
                    zoom = min(14, max_zoom or 14)
                tile_url = f"{base}/tiles/?d={tid}.{zoom}.0"
                tr = requests.get(tile_url, timeout=_TIMEOUT)
                tr.raise_for_status()
                tdata = tr.json()
                tkey = list(tdata.keys())[0]
                tile = tdata[tkey]

                if isinstance(tile, dict) and "dense" in tile:
                    raw = base64.b64decode(tile["dense"])
                    np_dtype = {"float16": np.float16, "float32": np.float32}.get(
                        tile.get("dtype", "float32"), np.float32
                    )
                    arr = np.frombuffer(raw, dtype=np_dtype)
                    shape = tile.get("shape", [len(arr)])
                    arr = arr.reshape(shape)
                    result += f"\nSample tile (zoom={zoom}, pos=0: the first tile, at the start of chr1, so often sparse):\n"
                    result += f"  Shape: {arr.shape}, dtype: {arr.dtype}\n"
                    bin_bp = resolutions[zoom] if dtype == "multivec" and zoom < len(resolutions) else None
                    if bin_bp:
                        # tiles hold bin sums; Gosling plots sum / bin width (checked on two multivecs)
                        plotted = arr.astype(float) / bin_bp
                        result += (f"  As Gosling plots them (bin sum / {bin_bp} bp): min={np.nanmin(plotted):.4g}, "
                                   f"max={np.nanmax(plotted):.4g}, mean={np.nanmean(plotted):.4g}\n")
                        result += f"  Raw bin sums: min={np.nanmin(arr):.4g}, max={np.nanmax(arr):.4g}, mean={np.nanmean(arr):.4g}\n"
                        if arr.ndim == 2:
                            result += f"  Per row, as plotted (first 5 rows, mean): {np.round(np.nanmean(plotted, axis=1)[:5], 6)}\n"
                    else:
                        result += f"  Stats: min={np.nanmin(arr):.4f}, max={np.nanmax(arr):.4f}, mean={np.nanmean(arr):.4f}\n"
                        if arr.ndim == 2:
                            result += f"  Row sums: {np.nansum(arr, axis=1)[:5]}\n"
                else:
                    result += f"\nTile data (unexpected format): {str(tile)[:200]}\n"

            elif dtype == "beddb":
                tile_url = f"{base}/tiles/?d={tid}.7.50"
                tr = requests.get(tile_url, timeout=_TIMEOUT)
                tr.raise_for_status()
                tdata = tr.json()
                tkey = list(tdata.keys())[0]
                records = tdata[tkey]
                result += f"\nSample tile (zoom=7, pos=50): {len(records)} records\n"
                for rec in records[:3]:
                    fields = rec.get("fields", [])
                    result += f"  {fields[0] if fields else '?'}:{fields[1] if len(fields)>1 else '?'}-{fields[2] if len(fields)>2 else '?'}"
                    if len(fields) > 3:
                        result += f" name={fields[3]}"
                    result += "\n"

            elif dtype == "bedpe":
                max_zoom = info.get("max_zoom", 22)
                tile_url = f"{base}/tiles/?d={tid}.{max_zoom - 5}.0"
                tr = requests.get(tile_url, timeout=_TIMEOUT)
                tr.raise_for_status()
                tdata = tr.json()
                tkey = list(tdata.keys())[0]
                records = tdata[tkey]
                if isinstance(records, list):
                    result += f"\nSample tile: {len(records)} records\n"
                    for rec in records[:3]:
                        result += f"  {json.dumps(rec)[:150]}\n"
                else:
                    result += f"\nSample tile: {str(records)[:300]}\n"

            elif dtype == "cooler":
                resolutions = info.get("resolutions", [])
                if resolutions:
                    zoom = len(resolutions) - 1
                else:
                    zoom = 7
                tile_url = f"{base}/tiles/?d={tid}.{zoom}.50.50"
                tr = requests.get(tile_url, timeout=_TIMEOUT)
                tr.raise_for_status()
                tdata = tr.json()
                tkey = list(tdata.keys())[0]
                tile = tdata[tkey]

                if isinstance(tile, dict) and "dense" in tile:
                    raw = base64.b64decode(tile["dense"])
                    np_dtype = {"float16": np.float16, "float32": np.float32}.get(
                        tile.get("dtype", "float32"), np.float32
                    )
                    arr = np.frombuffer(raw, dtype=np_dtype)
                    result += f"\nSample tile (zoom={zoom}, pos=50,50):\n"
                    result += f"  {len(arr)} values, min={np.nanmin(arr):.2f}, max={np.nanmax(arr):.2f}, mean={np.nanmean(arr):.2f}\n"
                else:
                    result += f"\nTile data: {str(tile)[:300]}\n"

            return result

        except Exception as e:
            return f"Error sampling tile server: {e}"


# ===========================================================================
# Group D: VCF handler (pysam)
# ===========================================================================

class VcfHandler:
    """Handles vcf-type datasets: pysam for indexed VCF files."""

    @staticmethod
    def get_instructions(entry: dict) -> str:
        url = entry["url"]
        index_url = entry.get("indexURL", "")
        assembly = entry.get("assembly", "unknown")
        fields = entry.get("fields", [])
        sample_length = entry.get("sampleLength", "unknown")

        field_desc = "\n".join(
            f"  - {f[0]} ({f[1]})" + (f" — {f[2]}" if len(f) > 2 else "")
            for f in fields
        ) if fields else "  (standard VCF fields)"

        optional_fields = entry.get("optionalFields", [])
        opt_desc = "\n".join(
            f"  - {f[0]} ({f[1]})" + (f" — {f[2]}" if len(f) > 2 else "")
            for f in optional_fields
        ) if optional_fields else ""

        return textwrap.dedent(f"""\
            Dataset type: VCF (Variant Call Format, indexed .vcf.gz)
            URL: {url}
            Index URL: {index_url}
            Assembly: {assembly}
            Sample length: {sample_length}

            Fields:
            {field_desc}
            {"Optional fields:" + chr(10) + opt_desc if opt_desc else ""}

            === How to query with query_dataset ===
            Write Python code using pysam. Pre-imported: pysam, pandas (as pd).

            Example:
            ```python
            import pysam
            vcf = pysam.VariantFile("{url}")

            # Get header info
            print("Contigs:", list(vcf.header.contigs)[:5])
            print("Samples:", list(vcf.header.samples)[:5])
            print("Info fields:", list(vcf.header.info)[:10])

            # Fetch variants from a region
            records = []
            for rec in vcf.fetch("chr1", 0, 10000000):
                records.append({{
                    "chrom": rec.chrom, "pos": rec.pos,
                    "ref": rec.ref, "alt": list(rec.alts),
                    "qual": rec.qual,
                }})
                if len(records) >= 100:
                    break

            df = pd.DataFrame(records)
            print(df.describe())
            vcf.close()
            ```
        """)

    @staticmethod
    def sample(entry: dict) -> str:
        url = entry["url"]
        try:
            import pysam
            vcf = pysam.VariantFile(url)
            contigs = list(vcf.header.contigs)[:5]
            samples = list(vcf.header.samples)[:5]
            info_fields = list(vcf.header.info)[:10]

            records = []
            for rec in vcf.fetch():
                records.append({
                    "chrom": rec.chrom, "pos": rec.pos,
                    "ref": rec.ref, "alt": list(rec.alts) if rec.alts else [],
                })
                if len(records) >= 50:
                    break
            vcf.close()

            result = (
                f"VCF: {entry.get('name', 'unknown')}\n"
                f"Contigs (first 5): {contigs}\n"
                f"Samples: {samples}\n"
                f"Info fields (first 10): {info_fields}\n"
                f"First {len(records)} variants:\n"
            )
            df = pd.DataFrame(records)
            result += df.to_string(max_colwidth=40) + "\n"
            if len(df) > 0:
                result += f"\nChrom distribution: {dict(df['chrom'].value_counts().head())}\n"
            return result
        except Exception as e:
            return f"Error sampling VCF: {e}"


# ===========================================================================
# Group E: BAM handler (pysam)
# ===========================================================================

class BamHandler:
    """Handles bam-type datasets: pysam for indexed BAM files."""

    @staticmethod
    def get_instructions(entry: dict) -> str:
        url = entry["url"]
        index_url = entry.get("indexURL", "")
        assembly = entry.get("assembly", "unknown")

        return textwrap.dedent(f"""\
            Dataset type: BAM (Binary Alignment Map, indexed)
            URL: {url}
            Index URL: {index_url}
            Assembly: {assembly}

            === How to query with query_dataset ===
            Write Python code using pysam. Pre-imported: pysam, pandas (as pd).

            Example:
            ```python
            import pysam
            bam = pysam.AlignmentFile("{url}", "rb")

            # Get reference info
            print("References (first 5):", bam.references[:5])
            print("Mapped reads:", bam.mapped)

            # Fetch reads from a region
            reads = []
            for read in bam.fetch("chr1", 1000000, 1100000):
                reads.append({{
                    "name": read.query_name,
                    "chrom": read.reference_name,
                    "start": read.reference_start,
                    "end": read.reference_end,
                    "mapq": read.mapping_quality,
                    "length": read.query_length,
                    "is_reverse": read.is_reverse,
                }})
                if len(reads) >= 100:
                    break

            df = pd.DataFrame(reads)
            print(df.head(10))
            print(df.describe())
            bam.close()
            ```
        """)

    @staticmethod
    def sample(entry: dict) -> str:
        url = entry["url"]
        try:
            import pysam
            bam = pysam.AlignmentFile(url, "rb")
            refs = list(bam.references[:5])
            try:
                mapped = bam.mapped
            except Exception:
                mapped = "N/A (index stats not available for remote file)"

            reads = []
            for read in bam.fetch():
                reads.append({
                    "chrom": read.reference_name,
                    "start": read.reference_start,
                    "end": read.reference_end,
                    "mapq": read.mapping_quality,
                    "length": read.query_length,
                })
                if len(reads) >= 20:
                    break
            bam.close()

            df = pd.DataFrame(reads)
            result = (
                f"BAM: {entry.get('name', 'unknown')}\n"
                f"References (first 5): {refs}\n"
                f"Mapped reads: {mapped}\n"
                f"Sample reads ({len(df)}):\n{df.to_string()}\n"
            )
            return result
        except Exception as e:
            return f"Error sampling BAM: {e}"


# ===========================================================================
# Handler registry
# ===========================================================================

HANDLERS: dict[str, type] = {
    "csv": CsvHandler,
    "bigwig": BigWigHandler,
    "multivec": TileServerHandler,
    "vector": TileServerHandler,
    "beddb": TileServerHandler,
    "bedpe": TileServerHandler,
    "cooler": TileServerHandler,
    "vcf": VcfHandler,
    "bam": BamHandler,
}


def get_handler(data_type: str):
    """Get the handler class for a given data type."""
    handler = HANDLERS.get(data_type)
    if handler is None:
        raise ValueError(f"No handler for data type '{data_type}'. Known: {list(HANDLERS.keys())}")
    return handler
