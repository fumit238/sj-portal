"""画面の表を、そのまま Excel（.xlsx）のファイルにして渡す。

追加のソフトを入れなくても動くよう、Excel ファイルの中身（XML）をここで直接組み立てる。
- 罫線・見出しの色・列の幅・折り返しを付け、画面と同じ「表」の形で開ける。
- 印刷の設定（A4横・1ページの幅に収める）も入れておく。
- 文字はすべて「文字列」として書き込むので、「=」で始まっても数式として実行されない。
"""

import io
import re
import zipfile
from urllib.parse import quote
from xml.sax.saxutils import escape

from django.http import HttpResponse

XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# 書式の番号（styles.xml の cellXfs の並び）
NORMAL, HEAD, CELL, TITLE, CENTER, NOTE, ROW_HEAD, EMPTY = range(8)

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _column(index):
    name = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        name = chr(65 + rest) + name
    return name


class Sheet:
    def __init__(self, title, *, landscape=True, fit_height=0):
        self.title = re.sub(r"[\[\]:*?/\\]", "", title)[:31] or "Sheet1"
        self.rows = []
        self.widths = {}
        self.merges = []
        self.landscape = landscape
        self.fit_height = fit_height  # 0 = 縦は何ページでもよい
        self.freeze_row = 0
        self.filter_range = ""
        self.repeat_rows = ""

    def add(self, values, style=CELL, height="auto"):
        """1行追加する。値は文字列・数値・(値, 書式) のいずれか。

        height="auto" のときは、折り返した文字が隠れないよう行の高さを見積もる
        （Excel はファイルを開いたときに行の高さを自動で合わせないため）。
        """
        cells = []
        for value in values:
            cells.append(value if isinstance(value, tuple) else (value, style))
        if height == "auto":
            height = self._height(cells)
        self.rows.append((cells, height))
        return len(self.rows)  # 行番号（1始まり）

    def _height(self, cells):
        lines = 1
        for index, (value, _) in enumerate(cells):
            if value is None or isinstance(value, (int, float)):
                continue
            width = self.widths.get(index, 9)
            per_line = max(1, int(width / 1.9))  # 全角1文字 ≒ 幅 1.9
            count = sum(max(1, -(-len(part) // per_line)) for part in str(value).split(chr(10)))
            lines = max(lines, count)
        return None if lines == 1 else round(lines * 16.5 + 4, 1)

    def blank(self, height=None):
        self.rows.append(([], height))

    def merge(self, row, first_col, last_col):
        self.merges.append(f"{_column(first_col)}{row}:{_column(last_col)}{row}")

    def _cell(self, ref, value, style):
        if value is None or value == "":
            return f'<c r="{ref}" s="{style}"/>'
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return f'<c r="{ref}" s="{style}"><v>{value}</v></c>'
        text = escape(_CONTROL.sub("", str(value)))
        return f'<c r="{ref}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'

    def xml(self):
        out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
               '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
               'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
               '<sheetPr><pageSetUpPr fitToPage="1"/></sheetPr>']
        if self.freeze_row:
            top = f"A{self.freeze_row + 1}"
            out.append(f'<sheetViews><sheetView workbookViewId="0"><pane ySplit="{self.freeze_row}" topLeftCell="{top}" '
                       f'activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>')
        else:
            out.append('<sheetViews><sheetView workbookViewId="0"/></sheetViews>')
        out.append('<sheetFormatPr defaultRowHeight="18"/>')
        if self.widths:
            out.append("<cols>")
            for index in sorted(self.widths):
                out.append(f'<col min="{index + 1}" max="{index + 1}" width="{self.widths[index]}" customWidth="1"/>')
            out.append("</cols>")
        out.append("<sheetData>")
        for number, (cells, height) in enumerate(self.rows, start=1):
            size = f' ht="{height}" customHeight="1"' if height else ""
            out.append(f'<row r="{number}"{size}>')
            out.extend(self._cell(f"{_column(i)}{number}", value, style) for i, (value, style) in enumerate(cells))
            out.append("</row>")
        out.append("</sheetData>")
        if self.filter_range:
            out.append(f'<autoFilter ref="{self.filter_range}"/>')
        if self.merges:
            out.append(f'<mergeCells count="{len(self.merges)}">')
            out.extend(f'<mergeCell ref="{ref}"/>' for ref in self.merges)
            out.append("</mergeCells>")
        out.append('<printOptions horizontalCentered="1"/>')
        out.append('<pageMargins left="0.4" right="0.4" top="0.5" bottom="0.5" header="0.2" footer="0.2"/>')
        orientation = "landscape" if self.landscape else "portrait"
        out.append(f'<pageSetup paperSize="9" orientation="{orientation}" fitToWidth="1" fitToHeight="{self.fit_height}"/>')
        out.append('<headerFooter><oddFooter>&amp;C&amp;P / &amp;N</oddFooter></headerFooter>')
        out.append("</worksheet>")
        return "".join(out)


_STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<fonts count="4">
<font><sz val="11"/><name val="游ゴシック"/><family val="3"/><charset val="128"/></font>
<font><b/><sz val="11"/><name val="游ゴシック"/><family val="3"/><charset val="128"/></font>
<font><b/><sz val="16"/><color rgb="FF1B3352"/><name val="游ゴシック"/><family val="3"/><charset val="128"/></font>
<font><sz val="10"/><color rgb="FF4A5562"/><name val="游ゴシック"/><family val="3"/><charset val="128"/></font>
</fonts>
<fills count="4">
<fill><patternFill patternType="none"/></fill>
<fill><patternFill patternType="gray125"/></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FFDCE4EF"/><bgColor indexed="64"/></patternFill></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FFF3F4F6"/><bgColor indexed="64"/></patternFill></fill>
</fills>
<borders count="2">
<border><left/><right/><top/><bottom/><diagonal/></border>
<border><left style="thin"><color rgb="FF7B8594"/></left><right style="thin"><color rgb="FF7B8594"/></right><top style="thin"><color rgb="FF7B8594"/></top><bottom style="thin"><color rgb="FF7B8594"/></bottom><diagonal/></border>
</borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="8">
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>
<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>
<xf numFmtId="0" fontId="2" fillId="0" borderId="0" xfId="0" applyFont="1" applyAlignment="1"><alignment vertical="center"/></xf>
<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>
<xf numFmtId="0" fontId="3" fillId="0" borderId="0" xfId="0" applyFont="1"/>
<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>
<xf numFmtId="0" fontId="0" fillId="3" borderId="1" xfId="0" applyFill="1" applyBorder="1"/>
</cellXfs>
<cellStyles count="1"><cellStyle name="標準" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>"""


def workbook_bytes(*sheets):
    names = [escape(sheet.title, {'"': "&quot;"}) for sheet in sheets]
    defined = "".join(
        f'<definedName name="_xlnm.Print_Titles" localSheetId="{index}">\'{names[index]}\'!{sheet.repeat_rows}</definedName>'
        for index, sheet in enumerate(sheets) if sheet.repeat_rows
    )
    defined = f"<definedNames>{defined}</definedNames>" if defined else ""
    overrides = "".join(
        f'<Override PartName="/xl/worksheets/sheet{number}.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        for number in range(1, len(sheets) + 1)
    )
    sheet_list = "".join(
        f'<sheet name="{name}" sheetId="{number}" r:id="rId{number}"/>' for number, name in enumerate(names, start=1)
    )
    relations = "".join(
        f'<Relationship Id="rId{number}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        f'Target="worksheets/sheet{number}.xml"/>'
        for number in range(1, len(sheets) + 1)
    )
    styles_id = len(sheets) + 1
    parts = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            f"{overrides}"
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            "</Types>"
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>"
        ),
        "xl/workbook.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f"<sheets>{sheet_list}</sheets>{defined}</workbook>"
        ),
        "xl/_rels/workbook.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{relations}"
            f'<Relationship Id="rId{styles_id}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            "</Relationships>"
        ),
        "xl/styles.xml": _STYLES,
    }
    for number, sheet in enumerate(sheets, start=1):
        parts[f"xl/worksheets/sheet{number}.xml"] = sheet.xml()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, content in parts.items():
            archive.writestr(path, content.encode("utf-8"))
    return buffer.getvalue()


def xlsx_response(filename, *sheets):
    response = HttpResponse(workbook_bytes(*sheets), content_type=XLSX_TYPE)
    response["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(filename)}"
    response["Cache-Control"] = "no-store"
    return response
