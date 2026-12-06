"""Safe helpers for keyboard actions on Textual data tables."""

from typing import Optional

from textual.widgets import DataTable


def selected_row_value(table: DataTable) -> Optional[str]:
    """Return the selected row key, or None when the table has no rows."""
    if table.row_count == 0:
        return None
    cell_key = table.coordinate_to_cell_key(table.cursor_coordinate)
    return cell_key.row_key.value
