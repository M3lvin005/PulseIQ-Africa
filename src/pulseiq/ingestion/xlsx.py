"""Bounded, values-only XLSX intake; never evaluate formulas or follow links."""

from __future__ import annotations

import csv
import hashlib
import posixpath
import re
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import date, datetime, time
from io import BytesIO, StringIO
from pathlib import PurePosixPath
from typing import Never
from xml.etree.ElementTree import ParseError
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring, iterparse
from openpyxl import load_workbook
from openpyxl.utils.cell import coordinate_to_tuple

from pulseiq.privacy import PrivacyPolicy

from .contracts import DEFAULT_UPLOAD_POLICY, IngestedDataset, UploadErrorCode, UploadPolicy, UploadRejected
from .csv import ingest_csv

MAX_EXPANDED_BYTES = 32 * 1024 * 1024
MAX_PART_BYTES = 16 * 1024 * 1024
MAX_ARCHIVE_PARTS = 2000
MAX_WORKSHEETS = 20
_SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_CELL_REFERENCE = re.compile(r"^[A-Z]{1,3}[1-9][0-9]{0,6}$")


def _reject(code: UploadErrorCode, message: str, recovery: str) -> Never:
    raise UploadRejected(code, message, recovery)


def _checked_xml(payload: bytes) -> None:
    depth = 0
    nodes = 0
    for event, element in iterparse(
        BytesIO(payload), events=("start", "end"), forbid_dtd=True, forbid_entities=True, forbid_external=True
    ):
        if event == "start":
            depth += 1
            nodes += 1
            if depth > 64 or nodes > 3_000_000:
                _reject(
                    UploadErrorCode.WORKBOOK_LIMIT,
                    "Workbook XML exceeds safe structural limits.",
                    "Export a smaller, values-only workbook.",
                )
            if element.tag.rsplit("}", 1)[-1] == "Relationship" and (
                element.attrib.get("TargetMode", "").lower() == "external"
            ):
                _reject(
                    UploadErrorCode.UNSUPPORTED_WORKBOOK_CONTENT,
                    "External workbook relationships are unsupported.",
                    "Remove external links, hyperlinks and data connections, then save a values-only XLSX.",
                )
            content_type = element.attrib.get("ContentType", "").lower()
            if any(token in content_type for token in ("macroenabled", "vba", "activex", "macrosheet", "oleobject")):
                _reject(
                    UploadErrorCode.UNSUPPORTED_WORKBOOK_CONTENT,
                    "Macro or embedded executable content is unsupported.",
                    "Save a clean values-only .xlsx without macros or embedded objects.",
                )
        else:
            depth -= 1
            element.clear()


@contextmanager
def _checked_archive(payload: bytes, filename: str, policy: UploadPolicy) -> Iterator[ZipFile]:
    if not payload:
        _reject(UploadErrorCode.EMPTY_FILE, "This workbook is empty.", "Choose a workbook with headers and data rows.")
    if not filename.lower().endswith(".xlsx"):
        _reject(
            UploadErrorCode.UNSUPPORTED_EXTENSION,
            "Choose a standard .xlsx workbook.",
            "Save legacy .xls or macro-enabled files as a clean values-only .xlsx.",
        )
    if len(payload) > policy.max_bytes:
        _reject(
            UploadErrorCode.FILE_TOO_LARGE,
            "The workbook exceeds the upload size limit.",
            "Split the workbook or remove unused sheets and columns.",
        )
    try:
        with ZipFile(BytesIO(payload)) as archive:
            entries = archive.infolist()
            names = [entry.filename for entry in entries]
            if len(entries) > MAX_ARCHIVE_PARTS or len(set(name.casefold() for name in names)) != len(names):
                _reject(
                    UploadErrorCode.WORKBOOK_LIMIT,
                    "Workbook package entries are excessive or ambiguous.",
                    "Re-save a smaller workbook from a trusted spreadsheet editor.",
                )
            total = 0
            for entry in entries:
                path = PurePosixPath(entry.filename)
                if (
                    path.is_absolute()
                    or ".." in path.parts
                    or "\\" in entry.filename
                    or ":" in entry.filename
                    or entry.flag_bits & 1
                    or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                ):
                    _reject(
                        UploadErrorCode.INVALID_WORKBOOK,
                        "The workbook package structure is unsupported.",
                        "Remove encryption and re-save a standard values-only XLSX.",
                    )
                if entry.file_size > MAX_PART_BYTES:
                    _reject(
                        UploadErrorCode.WORKBOOK_LIMIT,
                        "An expanded workbook part exceeds the safe size limit.",
                        "Split the workbook into smaller values-only files.",
                    )
                total += entry.file_size
                if total > MAX_EXPANDED_BYTES:
                    _reject(
                        UploadErrorCode.WORKBOOK_LIMIT,
                        "The expanded workbook exceeds the 32 MiB limit.",
                        "Remove unused content or split the workbook.",
                    )
                lower_name = entry.filename.lower()
                if any(
                    token in lower_name
                    for token in (
                        "vbaproject",
                        "xl/activex/",
                        "xl/embeddings/",
                        "xl/externallinks/",
                        "xl/connections.xml",
                        "xl/querytables/",
                        "xl/macrosheets/",
                    )
                ):
                    _reject(
                        UploadErrorCode.UNSUPPORTED_WORKBOOK_CONTENT,
                        "Active or connected workbook content is unsupported.",
                        "Export the required worksheet into a clean values-only XLSX.",
                    )
                with archive.open(entry) as part:
                    expanded = part.read(MAX_PART_BYTES + 1)
                if len(expanded) != entry.file_size or len(expanded) > MAX_PART_BYTES:
                    _reject(
                        UploadErrorCode.WORKBOOK_LIMIT,
                        "The workbook expansion does not match its declared limits.",
                        "Re-save a smaller standard workbook.",
                    )
                if lower_name.endswith((".xml", ".rels")):
                    _checked_xml(expanded)
            required = {"[Content_Types].xml", "_rels/.rels", "xl/workbook.xml", "xl/_rels/workbook.xml.rels"}
            if not required.issubset(names):
                _reject(
                    UploadErrorCode.INVALID_WORKBOOK,
                    "The standard XLSX workbook parts are missing.",
                    "Re-save this file as a standard .xlsx from your spreadsheet editor.",
                )
            yield archive
    except UploadRejected:
        raise
    except (
        BadZipFile,
        DefusedXmlException,
        ParseError,
        KeyError,
        IndexError,
        ValueError,
        TypeError,
        OSError,
        EOFError,
        RuntimeError,
        NotImplementedError,
        OverflowError,
    ):
        raise UploadRejected(
            UploadErrorCode.INVALID_WORKBOOK,
            "The workbook could not be read safely.",
            "Re-save a clean values-only .xlsx and try again; encrypted or damaged files are unsupported.",
        ) from None


def _worksheets(archive: ZipFile) -> dict[str, str]:
    workbook = fromstring(archive.read("xl/workbook.xml"), forbid_dtd=True)
    relationships = fromstring(archive.read("xl/_rels/workbook.xml.rels"), forbid_dtd=True)
    targets = {element.attrib.get("Id"): element for element in relationships}
    if None in targets or len(targets) != len(relationships):
        _reject(
            UploadErrorCode.INVALID_WORKBOOK,
            "Workbook relationship identifiers are missing or duplicated.",
            "Re-save a standard workbook from your spreadsheet editor.",
        )
    sheets = workbook.findall(f"{{{_SHEET_NS}}}sheets/{{{_SHEET_NS}}}sheet")
    if len(sheets) > MAX_WORKSHEETS:
        _reject(
            UploadErrorCode.WORKBOOK_LIMIT,
            "This workbook exceeds the 20-sheet limit.",
            "Copy the required tables into a smaller workbook.",
        )
    result: dict[str, str] = {}
    seen: set[str] = set()
    for sheet in sheets:
        name = sheet.attrib.get("name", "")
        relation = targets.get(sheet.attrib.get(f"{{{_REL_NS}}}id"))
        if not name or name.casefold() in seen or relation is None:
            _reject(
                UploadErrorCode.INVALID_WORKBOOK,
                "Worksheet names or relationships are ambiguous.",
                "Give each worksheet a unique name and re-save the workbook.",
            )
        seen.add(name.casefold())
        if sheet.attrib.get("state", "visible") != "visible":
            continue
        if relation.attrib.get("Type") != f"{_REL_NS}/worksheet":
            continue
        target = relation.attrib.get("Target", "")
        path = posixpath.normpath(target.lstrip("/") if target.startswith("/") else posixpath.join("xl", target))
        if not path.startswith("xl/worksheets/") or not path.endswith(".xml") or path not in archive.namelist():
            _reject(
                UploadErrorCode.INVALID_WORKBOOK,
                "A worksheet does not refer to a supported package part.",
                "Re-save a standard workbook with visible tabular worksheets.",
            )
        result[name] = path
    if not result:
        _reject(
            UploadErrorCode.INVALID_WORKSHEET,
            "No visible tabular worksheet is available.",
            "Add a visible worksheet with a header row and at least one data row.",
        )
    return result


def workbook_sheet_names(
    payload: bytes,
    *,
    filename: str,
    policy: UploadPolicy = DEFAULT_UPLOAD_POLICY,
) -> tuple[str, ...]:
    """List only visible data-sheet choices after package/security checks."""
    with _checked_archive(payload, filename, policy) as archive:
        return tuple(_worksheets(archive))


def _sheet_bounds(archive: ZipFile, path: str, policy: UploadPolicy) -> tuple[int, int]:
    max_row = 0
    max_column = 0
    active_row = 0
    previous_column = 0
    for event, element in iterparse(BytesIO(archive.read(path)), events=("start", "end"), forbid_dtd=True):
        tag = element.tag.rsplit("}", 1)[-1]
        if event == "start":
            if tag == "row":
                reference = element.attrib.get("r", "")
                if not re.fullmatch(r"[1-9][0-9]{0,6}", reference) or int(reference) <= active_row:
                    _reject(
                        UploadErrorCode.INVALID_WORKBOOK,
                        "Worksheet rows are invalid or unordered.",
                        "Re-save a standard flat table with ordered row references.",
                    )
                active_row = int(reference)
                previous_column = 0
                if active_row > policy.max_rows + 1:
                    _reject(
                        UploadErrorCode.TOO_MANY_ROWS,
                        "The selected worksheet exceeds the row limit.",
                        "Remove unused formatted rows or split the table.",
                    )
            continue
        if tag in {"f", "mergeCell"} or (tag == "c" and element.attrib.get("t") == "e"):
            _reject(
                UploadErrorCode.UNSUPPORTED_WORKBOOK_CONTENT,
                "The selected worksheet contains formulas, merged cells or Excel errors.",
                "Use one flat table with unmerged headers and calculated results pasted as values.",
            )
        if tag == "c":
            reference = element.attrib.get("r", "")
            if not _CELL_REFERENCE.fullmatch(reference):
                _reject(
                    UploadErrorCode.INVALID_WORKBOOK,
                    "A worksheet cell reference is invalid.",
                    "Re-save a standard XLSX with a flat table starting in A1.",
                )
            row, column = coordinate_to_tuple(reference)
            if row != active_row or column <= previous_column:
                _reject(
                    UploadErrorCode.INVALID_WORKBOOK,
                    "Worksheet cell positions are inconsistent or duplicated.",
                    "Re-save a standard flat table with unique, ordered cells.",
                )
            previous_column = column
            max_row, max_column = max(max_row, row), max(max_column, column)
            if row > policy.max_rows + 1:
                _reject(
                    UploadErrorCode.TOO_MANY_ROWS,
                    "The selected worksheet exceeds the row limit.",
                    "Split the table into smaller worksheets, including unused formatted rows.",
                )
            if column > policy.max_columns:
                _reject(
                    UploadErrorCode.TOO_MANY_COLUMNS,
                    "The selected worksheet exceeds the column limit.",
                    "Remove unused columns, including unused formatted cells.",
                )
        element.clear()
    return max_row, max_column


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    return str(value)


def ingest_xlsx(
    payload: bytes,
    *,
    filename: str,
    worksheet: str,
    policy: UploadPolicy = DEFAULT_UPLOAD_POLICY,
    privacy_policy: PrivacyPolicy | None = None,
) -> IngestedDataset:
    """Parse an explicitly selected flat sheet through the shared CSV trust boundary."""
    with _checked_archive(payload, filename, policy) as archive:
        sheets = _worksheets(archive)
        if worksheet not in sheets:
            _reject(
                UploadErrorCode.INVALID_WORKSHEET,
                "Choose a visible worksheet from this workbook.",
                "Select a worksheet again; the workbook may have changed.",
            )
        max_row, max_column = _sheet_bounds(archive, sheets[worksheet], policy)
        if max_row < 2 or max_column < 1:
            _reject(
                UploadErrorCode.EMPTY_FILE,
                "The worksheet needs a header and at least one data row.",
                "Place one flat table starting at A1.",
            )
        output = BytesIO()
        with closing(load_workbook(BytesIO(payload), read_only=True, data_only=False, keep_links=False)) as workbook:
            sheet = workbook[worksheet]
            sheet.reset_dimensions()
            for cells in sheet.iter_rows(max_row=max_row, max_col=max_column, values_only=False):
                if any(cell.data_type in {"e", "f"} for cell in cells):
                    _reject(
                        UploadErrorCode.UNSUPPORTED_WORKBOOK_CONTENT,
                        "A selected cell contains a formula or an invalid calculated value.",
                        "Correct Excel errors and paste calculated results as values before importing.",
                    )
                row_buffer = StringIO(newline="")
                csv.writer(row_buffer, lineterminator="\n").writerow([_cell_text(cell.value) for cell in cells])
                encoded = row_buffer.getvalue().encode("utf-8")
                if output.tell() + len(encoded) > policy.max_bytes:
                    _reject(
                        UploadErrorCode.FILE_TOO_LARGE,
                        "The normalized worksheet exceeds the data size limit.",
                        "Split the table or reduce large text columns.",
                    )
                output.write(encoded)
        result = ingest_csv(
            output.getvalue(),
            filename="worksheet.csv",
            policy=policy,
            preserve_lexical_values=True,
            privacy_policy=privacy_policy,
            delimiter=",",
        )
        metadata = replace(
            result.metadata,
            filename=PurePosixPath(filename.replace("\\", "/")).name,
            size_bytes=len(payload),
            sha256=hashlib.sha256(payload).hexdigest(),
            encoding="not_applicable",
            delimiter="",
            source_format="xlsx",
            worksheet=worksheet,
        )
        return replace(result, metadata=metadata)
