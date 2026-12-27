import csv
import io
from pathlib import Path

from litefunc import InvalidData


def handler(event, context):
    content = Path(event.file("file").path).read_bytes()
    if b"\0" in content:  # an .xlsx, or a text in UTF-16
        raise InvalidData("@@template.csv.unreadable@@")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:  # Excel on Windows
        text = content.decode("cp1252", errors="replace")

    names = text.partition("\n")[0]
    separator = next((c for c in ";\t" if c in names), ",")  # a comma can be part of a name
    reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=separator)
    rows = []
    try:
        for row in reader:
            if None in row:  # more values than names
                raise InvalidData(f"@@template.csv.columns@@: {reader.line_num}")
            rows.append(row)
    except csv.Error as e:
        raise InvalidData(f"@@template.csv.unreadable@@: {e}") from e
    context.log.info("@@template.csv.log@@", len(rows))
    return rows
