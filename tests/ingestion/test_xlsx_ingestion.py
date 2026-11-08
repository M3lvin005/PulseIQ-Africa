"""Workbook intake acceptance using real and adversarial OOXML packages."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from openpyxl import Workbook

from pulseiq.ingestion import UploadErrorCode, UploadPolicy, UploadRejected, ingest_xlsx, workbook_sheet_names
from pulseiq.privacy import DEMO_PRIVACY_POLICY


def workbook_bytes(rows: list[list[object]] | None = None) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "Portfolio"
    for row in rows or [["Transaction ID", "Transaction Amount"], ["00123", 1250.5], ["00124", 0]]:
        sheet.append(row)
    other = workbook.create_sheet("Operations")
    other.append(["Team", "Count"])
    other.append(["North", 4])
    hidden = workbook.create_sheet("Hidden")
    hidden.sheet_state = "hidden"
    output = BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


def patch_part(
    payload: bytes, name: str, content: bytes | None = None, *, before: bytes = b"", after: bytes = b""
) -> bytes:
    output = BytesIO()
    with ZipFile(BytesIO(payload)) as source, ZipFile(output, "w", compression=ZIP_DEFLATED) as target:
        for info in source.infolist():
            original = source.read(info)
            target.writestr(
                info.filename,
                (content if content is not None else original.replace(before, after))
                if info.filename == name
                else original,
            )
        if name not in source.namelist():
            target.writestr(name, content or b"")
    return output.getvalue()


def test_selected_worksheet_preserves_text_ids_and_original_file_lineage() -> None:
    payload = workbook_bytes()
    assert workbook_sheet_names(payload, filename="data.XLSX") == ("Portfolio", "Operations")
    result = ingest_xlsx(payload, filename="C:\\private\\data.xlsx", worksheet="Portfolio")
    assert result.dataframe.to_dict("records") == [
        {"transaction_id": "00123", "transaction_amount": "1250.5"},
        {"transaction_id": "00124", "transaction_amount": "0"},
    ]
    assert result.metadata.filename == "data.xlsx"
    assert result.metadata.sha256 == hashlib.sha256(payload).hexdigest()
    assert result.metadata.size_bytes == len(payload)
    assert result.metadata.source_format == "xlsx"
    assert result.metadata.worksheet == "Portfolio"
    assert result.metadata.encoding == "not_applicable"
    assert result.metadata.delimiter == ""
    assert result.header_mappings[0].source == "Transaction ID"
    other = ingest_xlsx(payload, filename="data.xlsx", worksheet="Operations")
    assert other.metadata.sha256 == result.metadata.sha256
    assert other.metadata.worksheet != result.metadata.worksheet
    assert other.dataframe.to_dict("records") == [{"team": "North", "count": "4"}]


def test_typed_dates_booleans_blank_records_and_lexical_na_are_preserved() -> None:
    payload = workbook_bytes(
        [
            ["ID", "Date", "Flag", "Text"],
            ["0001", datetime(2026, 11, 3), False, "NA"],
            [None, None, None, None],
            ["0002", datetime(2026, 11, 4), True, "Line one\nLine two"],
        ]
    )
    result = ingest_xlsx(payload, filename="data.xlsx", worksheet="Portfolio")
    assert result.dataframe.iloc[0].to_dict() == {
        "id": "0001",
        "date": "2026-11-03T00:00:00",
        "flag": "0",
        "text": "NA",
    }
    assert result.dataframe.iloc[1].to_dict() == {"id": "", "date": "", "flag": "", "text": ""}
    assert result.dataframe.iloc[2]["text"] == "Line one\nLine two"


def test_underreported_dimensions_do_not_truncate_the_import() -> None:
    payload = workbook_bytes()
    with ZipFile(BytesIO(payload)) as archive:
        part = re.sub(rb'<dimension ref="[^"]+"', b'<dimension ref="A1"', archive.read("xl/worksheets/sheet1.xml"))
    altered = patch_part(payload, "xl/worksheets/sheet1.xml", part)
    result = ingest_xlsx(altered, filename="data.xlsx", worksheet="Portfolio")
    assert result.metadata.rows == 2
    assert result.metadata.columns == 2


def test_invalid_excel_date_conversion_is_not_imported_as_an_ordinary_text_value() -> None:
    payload = workbook_bytes([["Date"], [datetime(2026, 11, 3)]])
    with ZipFile(BytesIO(payload)) as archive:
        part = re.sub(rb'(<c r="A2"[^>]*><v>)[^<]+', rb"\g<1>1e20", archive.read("xl/worksheets/sheet1.xml"))
    altered = patch_part(payload, "xl/worksheets/sheet1.xml", part)
    with pytest.warns(UserWarning), pytest.raises(UploadRejected) as error:
        ingest_xlsx(altered, filename="data.xlsx", worksheet="Portfolio")
    assert error.value.code is UploadErrorCode.UNSUPPORTED_WORKBOOK_CONTENT


@pytest.mark.parametrize(
    "rows,code",
    [
        ([["Amount", "amount"], [1, 2]], UploadErrorCode.HEADER_COLLISION),
        ([[None, "Amount"], [1, 2]], UploadErrorCode.EMPTY_HEADER),
        ([["Amount"], ["=SUM(1,2)"]], UploadErrorCode.UNSUPPORTED_WORKBOOK_CONTENT),
        ([["Amount"], ["#DIV/0!"]], UploadErrorCode.UNSUPPORTED_WORKBOOK_CONTENT),
        ([["Email"], ["person@example.com"]], UploadErrorCode.RESTRICTED_DATA),
        ([["Amount"]], UploadErrorCode.EMPTY_FILE),
    ],
)
def test_unsafe_or_ambiguous_selected_tables_are_rejected(rows: list[list[object]], code: UploadErrorCode) -> None:
    with pytest.raises(UploadRejected) as error:
        ingest_xlsx(
            workbook_bytes(rows), filename="data.xlsx", worksheet="Portfolio", privacy_policy=DEMO_PRIVACY_POLICY
        )
    assert error.value.code is code
    assert "person@example.com" not in str(error.value)


@pytest.mark.parametrize(
    "policy,code",
    [
        (UploadPolicy(max_bytes=100), UploadErrorCode.FILE_TOO_LARGE),
        (UploadPolicy(max_rows=1), UploadErrorCode.TOO_MANY_ROWS),
        (UploadPolicy(max_columns=1), UploadErrorCode.TOO_MANY_COLUMNS),
    ],
)
def test_compressed_file_and_physical_cell_limits_are_enforced(policy: UploadPolicy, code: UploadErrorCode) -> None:
    with pytest.raises(UploadRejected) as error:
        ingest_xlsx(workbook_bytes(), filename="data.xlsx", worksheet="Portfolio", policy=policy)
    assert error.value.code is code


@pytest.mark.parametrize(
    "payload,filename,code",
    [
        (b"", "data.xlsx", UploadErrorCode.EMPTY_FILE),
        (b"not a workbook", "data.xlsx", UploadErrorCode.INVALID_WORKBOOK),
        (b"data", "data.xls", UploadErrorCode.UNSUPPORTED_EXTENSION),
    ],
)
def test_empty_legacy_and_mislabeled_files_are_rejected(payload: bytes, filename: str, code: UploadErrorCode) -> None:
    with pytest.raises(UploadRejected) as error:
        workbook_sheet_names(payload, filename=filename)
    assert error.value.code is code


@pytest.mark.parametrize(
    "name,content,code",
    [
        ("../escape.xml", b"<x/>", UploadErrorCode.INVALID_WORKBOOK),
        ("/absolute.xml", b"<x/>", UploadErrorCode.INVALID_WORKBOOK),
        ("xl/vbaProject.bin", b"macro", UploadErrorCode.UNSUPPORTED_WORKBOOK_CONTENT),
        ("xl/connections.xml", b"<x/>", UploadErrorCode.UNSUPPORTED_WORKBOOK_CONTENT),
        ("xl/workbook.xml", b'<!DOCTYPE x [<!ENTITY x "boom">]><x>&x;</x>', UploadErrorCode.INVALID_WORKBOOK),
        (
            "extra.xml",
            b'<Relationship TargetMode="External" Target="https://example.com"/>',
            UploadErrorCode.UNSUPPORTED_WORKBOOK_CONTENT,
        ),
        (
            "extra.xml",
            b'<Override ContentType="application/vnd.ms-excel.sheet.macroEnabled.main+xml"/>',
            UploadErrorCode.UNSUPPORTED_WORKBOOK_CONTENT,
        ),
        ("extra.xml", b"<x>" * 65 + b"</x>" * 65, UploadErrorCode.WORKBOOK_LIMIT),
        ("extra.xml", b"<broken", UploadErrorCode.INVALID_WORKBOOK),
    ],
)
def test_hostile_package_parts_are_denied(name: str, content: bytes, code: UploadErrorCode) -> None:
    with pytest.raises(UploadRejected) as error:
        workbook_sheet_names(patch_part(workbook_bytes(), name, content), filename="data.xlsx")
    assert error.value.code is code


@pytest.mark.parametrize(
    "before,after,code",
    [
        (b'r="A2"', b'r="A0"', UploadErrorCode.INVALID_WORKBOOK),
        (b'r="B2"', b'r="A2"', UploadErrorCode.INVALID_WORKBOOK),
        (b'<row r="2"', b'<row r="1"', UploadErrorCode.INVALID_WORKBOOK),
        (b'r="A2"', b'r="A3"', UploadErrorCode.INVALID_WORKBOOK),
        (
            b"</sheetData>",
            b'</sheetData><mergeCells count="1"><mergeCell ref="A1:B1"/></mergeCells>',
            UploadErrorCode.UNSUPPORTED_WORKBOOK_CONTENT,
        ),
    ],
)
def test_invalid_coordinates_duplicates_and_merges_cannot_silently_change_values(
    before: bytes,
    after: bytes,
    code: UploadErrorCode,
) -> None:
    altered = patch_part(workbook_bytes(), "xl/worksheets/sheet1.xml", before=before, after=after)
    with pytest.raises(UploadRejected) as error:
        ingest_xlsx(altered, filename="data.xlsx", worksheet="Portfolio")
    assert error.value.code is code


def test_nonselected_formula_sheet_is_not_imported_and_hidden_sheets_cannot_be_selected() -> None:
    payload = workbook_bytes([["Formula"], ["=1+1"]])
    result = ingest_xlsx(payload, filename="data.xlsx", worksheet="Operations")
    assert result.metadata.worksheet == "Operations"
    for selection in ("Hidden", "Missing"):
        with pytest.raises(UploadRejected) as error:
            ingest_xlsx(payload, filename="data.xlsx", worksheet=selection)
        assert error.value.code is UploadErrorCode.INVALID_WORKSHEET


def test_expanded_part_budget_catches_small_compressed_bomb() -> None:
    bomb = patch_part(workbook_bytes(), "huge.bin", b"x" * (16 * 1024 * 1024 + 1))
    assert len(bomb) < 100_000
    with pytest.raises(UploadRejected) as error:
        workbook_sheet_names(bomb, filename="data.xlsx")
    assert error.value.code is UploadErrorCode.WORKBOOK_LIMIT


def test_excessive_sheet_count_is_rejected_before_openpyxl_reads_values() -> None:
    workbook = Workbook()
    for index in range(20):
        workbook.create_sheet(f"Sheet{index}")
    output = BytesIO()
    workbook.save(output)
    with pytest.raises(UploadRejected) as error:
        workbook_sheet_names(output.getvalue(), filename="data.xlsx")
    assert error.value.code is UploadErrorCode.WORKBOOK_LIMIT


@pytest.mark.parametrize(
    "part,before,after,code",
    [
        ("xl/workbook.xml", b'name="Operations"', b'name="Portfolio"', UploadErrorCode.INVALID_WORKBOOK),
        ("xl/workbook.xml", b'state="visible"', b'state="hidden"', UploadErrorCode.INVALID_WORKSHEET),
        ("xl/_rels/workbook.xml.rels", b'Id="rId2"', b'Id="rId1"', UploadErrorCode.INVALID_WORKBOOK),
        (
            "xl/_rels/workbook.xml.rels",
            b'Target="/xl/worksheets/sheet1.xml"',
            b'Target="../../escape.xml"',
            UploadErrorCode.INVALID_WORKBOOK,
        ),
    ],
)
def test_manifest_ambiguity_and_invisible_data_have_safe_recovery(
    part: str,
    before: bytes,
    after: bytes,
    code: UploadErrorCode,
) -> None:
    with pytest.raises(UploadRejected) as error:
        workbook_sheet_names(patch_part(workbook_bytes(), part, before=before, after=after), filename="data.xlsx")
    assert error.value.code is code


def test_duplicate_package_entries_are_not_resolved_by_first_or_last_wins() -> None:
    output = BytesIO(workbook_bytes())
    with ZipFile(output, "a", compression=ZIP_DEFLATED) as archive, pytest.warns(UserWarning):
        archive.writestr("xl/workbook.xml", b"<x/>")
    with pytest.raises(UploadRejected) as error:
        workbook_sheet_names(output.getvalue(), filename="data.xlsx")
    assert error.value.code is UploadErrorCode.WORKBOOK_LIMIT


def test_total_expansion_and_package_entry_limits_are_bounded() -> None:
    payload = patch_part(workbook_bytes(), "part-one.bin", b"x" * (16 * 1024 * 1024))
    payload = patch_part(payload, "part-two.bin", b"x" * (16 * 1024 * 1024))
    with pytest.raises(UploadRejected) as error:
        workbook_sheet_names(payload, filename="data.xlsx")
    assert error.value.code is UploadErrorCode.WORKBOOK_LIMIT
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for index in range(2001):
            archive.writestr(f"entry{index}", b"")
    with pytest.raises(UploadRejected) as error:
        workbook_sheet_names(output.getvalue(), filename="data.xlsx")
    assert error.value.code is UploadErrorCode.WORKBOOK_LIMIT


def test_normalized_text_size_limit_is_separate_from_compressed_upload_size() -> None:
    payload = workbook_bytes([["Text"], ["x" * 20_000]])
    assert len(payload) < 10_000
    with pytest.raises(UploadRejected) as error:
        ingest_xlsx(payload, filename="data.xlsx", worksheet="Portfolio", policy=UploadPolicy(max_bytes=10_000))
    assert error.value.code is UploadErrorCode.FILE_TOO_LARGE
