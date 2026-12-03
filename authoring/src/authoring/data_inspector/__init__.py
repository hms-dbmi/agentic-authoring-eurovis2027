"""Data Inspector: tool1/tool2 for inspecting actual data behind v2 catalog entries.

tool1 = inspect_dataset(catalog_id) -> instructions on how to query the data
tool2 = query_dataset(code)         -> execute Python code, return results
"""

from data_inspector.inspector import inspect_dataset, query_dataset, load_level_catalog

__all__ = ["inspect_dataset", "query_dataset", "load_level_catalog"]
