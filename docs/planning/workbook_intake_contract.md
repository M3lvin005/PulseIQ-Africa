# Temporary Excel intake contract

## Supported workflow

An anonymous user confirms that the file is synthetic/de-identified, uploads a standard `.xlsx`, chooses one visible tabular worksheet, reviews normalized headers and quality, confirms business meaning/currency, and uses the same analytics, investigation and report flows as CSV. No account, database, saved credential or durable file write is required. The app processes the uploaded workbook in server memory; hosted upload/session expiry and secure erasure remain operational acceptance work.

The selected sheet must contain one flat table starting at A1, with a non-empty unique header per column. Selection is explicit, including a single-sheet workbook. A different sheet in the same workbook is a different source selection even though the original-file SHA-256 is identical. Switching resets the model/currency context. Existing investigations preserve their original snapshots. A rejected source leaves the last successfully loaded dataset active and displays that fact.

## Values and provenance

- Shared CSV normalization, header-collision checks, privacy screening and downstream assessment are reused. The normalized comma delimiter is explicit, so single-column data is not subject to delimiter guessing.
- Excel text stays lexical: leading zeroes and literal `NA` values are preserved. Typed numbers use underlying values rather than display formats; identifiers requiring zero padding must be stored as text in the source.
- Typed dates/times become ISO strings; booleans become 0/1. Blank records between populated rows remain present for quality review. Display filters and hidden row/column settings do not remove records. Only visible worksheets are selectable.
- The original workbook filename, byte size and SHA-256 remain in ingestion metadata, along with `source_format=xlsx` and the exact worksheet name. CSV retains its prior defaults. Encoding/delimiter are not presented as original workbook properties.
- Privacy screening covers the selected imported table, not every metadata field or hidden worksheet in the uploaded file. The user attestation applies to the entire file; this is not a guarantee that all personal information can be detected.

## Bounds and unsupported content

- 10 MiB uploaded file and 10 MiB normalized table, 100,000 data rows plus the header, and 200 columns by default.
- At most 20 sheets, 2,000 ZIP entries, 16 MiB per expanded package part and 32 MiB total expanded contents. XML has depth/node limits and DTD/entity/external-entity processing is forbidden.
- Check actual cell/row positions, unique ordered references and physical bounds before parsing values. Do not trust a producer's declared worksheet dimensions. Explicit read bounds prevent inflated dimensions and `reset_dimensions()` prevents underreported dimensions from hiding records.
- Reject legacy `.xls`, `.xlsm`, encrypted/damaged packages, duplicate/ambiguous entries, path traversal, unsupported ZIP compression, macros/ActiveX/embedded executable objects, external links/hyperlinks/data connections, and malformed XML.
- Reject cell formulas, Excel errors and merged cells in the selected worksheet. Do not calculate formulas or trust cached formula values. Recovery is a clean flat worksheet with calculated results pasted as values. Formulas in an unselected worksheet are not imported or evaluated.
- This in-process prototype has bounded inputs but does not establish a hard memory/CPU deadline. Isolated worker limits and live-host handling remain required before a production upload boundary is accepted.

## Verification and remaining scope

Test real OOXML parsing and adversarial packages, original-file provenance, sheet switching, lexical identifiers, typed dates, blank rows, column collisions, privacy rejection, formulas/errors/merges, expanded-content budgets, invalid coordinates, and safe preservation of the active source after rejection. AppTest mocks only native uploader transport; selection, parsing, analysis and report generation execute the actual app paths. Live browser/native-upload accessibility verification remains separate.

The reader uses openpyxl 3.1.5 with defusedxml 0.7.1, plus explicit package/XML checks. Primary references: [read-only mode and worksheet dimensions](https://openpyxl.readthedocs.io/en/stable/optimized.html), [reader parameters](https://openpyxl.readthedocs.io/en/stable/api/openpyxl.reader.excel.html), and [XML security guidance](https://openpyxl.readthedocs.io/en/stable/).

Durable quarantine/scanning/normalization workers still support their existing CSV contract. XLSX worker activation, scheduled workbook refresh, connected storage, reconciliation and pilot acceptance are not completed by this temporary intake feature.
