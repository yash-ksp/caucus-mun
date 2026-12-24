
from pathlib import Path
import argparse
from openpyxl import load_workbook


def read_table(sheet, input_columns):
    """Read input columns, excluding empty rows and calculated fields."""
    rows = sheet.iter_rows(
        max_col=input_columns,
        values_only=True
    )
    headers = next(rows)

    return [
        dict(zip(headers, row))
        for row in rows
        if any(value not in (None, "") for value in row)
    ]


def read_section(rows, header, width):
    """Extract a section from the Conference Setup sheet."""
    start = next(
        i for i, row in enumerate(rows)
        if row[0] == header
    )

    headers = rows[start][:width]
    records = []

    for row in rows[start + 1:]:
        if row[0] in (None, ""):
            break

        records.append(dict(zip(headers, row[:width])))

    return records


def load_conference(path):
    """Load conference inputs from an Excel workbook."""
    workbook = load_workbook(
        path,
        read_only=True,
        data_only=True
    )

    try:
        setup = list(
            workbook["Conference Setup"].iter_rows(
                max_col=6,
                values_only=True
            )
        )

        details = {
            row[0]: row[1]
            for row in setup
            if row[0] in (
                "Conference name",
                "Registration timezone"
            )
        }

        return {
            "details": details,
            "phases": read_section(
                setup, "Registration type", 5
            ),
            "rounds": read_section(
                setup, "Round name", 4
            ),
            "rules": read_section(
                setup, "Rule", 3
            ),
            "committees": read_table(
                workbook["Committees"], 7
            ),
            "registrations": read_table(
                workbook["Registrations"], 12
            ),
            "changes": read_table(
                workbook["Changes"], 9
            ),
        }

    finally:
        workbook.close()


def print_summary(conference):
    """Display baseline conference statistics."""
    committees = conference["committees"]

    confirmed = [
        r for r in conference["registrations"]
        if r["Status"] == "Confirmed"
    ]

    capacity = sum(
        c["Capacity (people)"]
        for c in committees
    )

    positions = sum(
        c["Capacity (people)"] // c["Delegates per position"]
        for c in committees
    )

    demand = sum(
        r["Total delegates"]
        for r in confirmed
    )

    pending = sum(
        r["Status"] == "Pending"
        for r in conference["changes"]
    )

    print("\nCONFERENCE ALLOCATOR v0.1.0")
    print("=" * 45)

    print(conference["details"]["Conference name"])
    print("Timezone:", conference["details"]["Registration timezone"])

    print("\nCONFIGURATION")
    print("Registration phases:", len(conference["phases"]))
    print("Allocation rounds:", len(conference["rounds"]))
    print("Committees:", len(committees))

    print("\nREGISTRATION SUMMARY")
    print("Confirmed schools:", len(confirmed))
    print("Delegate capacity:", f"{capacity:g}")
    print("Assignable positions:", f"{positions:g}")
    print("Registered delegates:", f"{demand:g}")
    print("Unrequested capacity:", f"{capacity - demand:g}")
    print("Pending changes:", pending)

    print("\nBaseline only: changes have not been applied.")
    print("Validation and optimization have not been run.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Read a conference workbook."
    )

    parser.add_argument("workbook", type=Path)
    args = parser.parse_args()

    conference = load_conference(args.workbook)
    print_summary(conference)
