"""Print the saved offline HTML with the bundled macOS WebKit worker."""
from pathlib import Path
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import sys
import zlib
from .contracts import ContractError
from .layout import default_resource_root, resource_directory

_VISUAL_LIBRARY_START = b'<script>/* Shared offline ECharts grammar. Data and financial calculations stay frozen. */'


class PDFConversionError(ContractError):
    """Failure of a local converter while the saved report remains readable."""

    def __init__(self, message):
        super().__init__(message + '。可导出同一报告的HTML。')


def renderer_path(resources=None):
    root=Path(resources or default_resource_root()).resolve()
    development=(root/'products/app/frontend').is_dir()
    directory=root/'result/native-tools' if development else root/'app/tools'
    worker=directory/'ResearchHelperHTMLPDF'
    if directory.is_symlink() or worker.is_symlink() or not worker.is_file() or worker.resolve()!=worker:
        raise PDFConversionError('PDF转换组件缺失，请恢复当前安装包')
    if development:
        try:
            metadata=json.loads((directory/'renderer.json').read_text())
            source=root/'modules/artifactexporter/assets/macos/HTMLPDF.swift'
            current=(metadata.get('sha256')==hashlib.sha256(worker.read_bytes()).hexdigest() and
                metadata.get('source_sha256')==hashlib.sha256(source.read_bytes()).hexdigest())
        except (OSError,ValueError,TypeError,AttributeError):current=False
        if not current:raise PDFConversionError('PDF开发组件不是当前版本，请使用一键构建更新')
    return worker


def _normalize_quartz_xref(data, worker):
    """Fix the single unused zero-offset entry emitted by the signed macOS print worker."""
    empty = b'0000000000 00000 n \n'
    if sys.platform != 'darwin' or empty not in data or b'Quartz PDFContext' not in data:
        return data
    end = re.search(rb'\nstartxref\n(\d{1,10})\n%%EOF\n?\Z', data)
    if not end or data.count(b'\nstartxref\n') != 1 or data.count(b'%%EOF') != 1:
        return data
    start = int(end[1])
    header = re.compile(rb'xref\n0 ([1-9]\d{0,9})\n').match(data, start)
    if not header:
        return data
    count, first = int(header[1]), header.end()
    if not data.startswith(b'trailer\n', first + 20 * count):
        return data
    entries = data[first:first + 20 * count]
    if (not entries.startswith(b'0000000000 65535 f \n') or entries.count(empty) != 1
            or b'/ByteRange' in data or b'/Prev' in data[first + len(entries):]
            or b'/XRefStm' in data[first + len(entries):]):
        return data
    # Require an exact inventory, including unreachable objects. An existing
    # physical object with the bad offset must never be marked free.
    headers = {match.start(): int(match[1]) for match in
               re.finditer(rb'(?m)^([1-9]\d{0,9}) 0 obj(?=[\r\n ])', data)}
    slot = entries.index(empty) // 20
    for number in range(1, count):
        entry = entries[number * 20:(number + 1) * 20]
        if number == slot and entry == empty:
            continue
        if not re.fullmatch(rb'\d{10} 00000 n \n', entry) or headers.pop(int(entry[:10]), None) != number:
            return data
    # PDF permits comments between tokens and leading zeros in object IDs.
    separator = rb'(?:[\x00\t\n\f\r ]|%[^\r\n]*[\r\n])+'
    slot_token = rb'(?<!\d)0*' + str(slot).encode() + separator + rb'0+' + separator + rb'(?:R|obj)\b'
    if headers or re.search(slot_token, data):
        return data

    from pypdf import PdfReader
    from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, StreamObject
    try:
        reader = PdfReader(io.BytesIO(data), strict=True)
        if (set(reader.trailer) != {'/Root', '/Info', '/Size', '/ID'} or reader.trailer['/Size'] != count
                or not re.fullmatch(r'macOS Version .+ Quartz PDFContext', reader.metadata.producer or '')):
            return data
        # Inspect parsed references too: PDF comments may separate object and
        # generation numbers. Scan direct objects without following graph cycles.
        objects = [reader.trailer] + [reader.get_object(IndirectObject(i, 0, reader))
                                      for i in range(1, count) if i != slot]
        while objects:
            obj = objects.pop()
            if isinstance(obj, IndirectObject):
                if obj.generation != 0 or not 0 < obj.idnum < count or obj.idnum == slot:
                    return data
            elif isinstance(obj, DictionaryObject):
                if '/ByteRange' in obj or obj.get('/Type') in ('/Sig', '/XRef', '/ObjStm'):
                    return data
                if isinstance(obj, StreamObject) and '/Filter' in obj:
                    if obj['/Filter'] != '/FlateDecode':
                        return data
                    # pypdf tolerates truncated compressed data. Require zlib's
                    # intact end marker and skip normalization on large streams.
                    inflater = zlib.decompressobj()
                    inflater.decompress(obj._data, 32 * 1024 * 1024)
                    if not inflater.eof or inflater.unused_data:
                        return data
                objects.extend(obj.values())
            elif isinstance(obj, ArrayObject):
                objects.extend(obj)
        # Check the precise private executable which just wrote these bytes.
        subprocess.run(['/usr/bin/codesign', '--verify', '--strict', str(worker)], check=True,
                       capture_output=True, timeout=5)
    except Exception:
        # This optional correction must not conceal damage or break an export
        # which the native engine already completed.
        return data
    result = bytearray(data)
    result[first:first + 10] = f'{slot:010d}'.encode()
    pos = first + 20 * slot
    result[pos:pos + 20] = b'0000000000 00001 f \n'
    return bytes(result)


def render_saved_html(source,*,expected_sha256,resources=None,refresh_chart_layout=False):
    source=Path(source).resolve()
    original=source.read_bytes()
    if hashlib.sha256(original).hexdigest()!=expected_sha256:
        raise ContractError('HTML版本已变化，未转换')
    renderer=renderer_path(resources)
    # Some ZIP installers do not preserve execute bits. Run a private copy;
    # the installed Skill stays read-only and the worker is removed afterwards.
    with tempfile.TemporaryDirectory(prefix='.pdf-render-',dir=source.parent) as folder:
        folder=Path(folder);executable=folder/'ResearchHelperHTMLPDF';target=folder/'report.pdf'
        shutil.copyfile(renderer,executable);executable.chmod(0o755)
        # WebKit opens the file asynchronously. Print the verified bytes to
        # keep the worker independent of subsequent changes to the source.
        print_html = original
        if refresh_chart_layout:
            start = original.find(_VISUAL_LIBRARY_START)
            end = original.find(b'</script>', start) if start >= 0 else -1
            if end > start:
                frontend = resource_directory(resources or default_resource_root(), 'frontend')
                library = b'<script>' + (frontend/'visual-library.js').read_bytes()
                if library != original[start:end]:
                    # Keep the exact archived data, chart choice and source
                    # bytes. Use the current chart layout in the print copy.
                    print_html = original[:start] + library + original[end:]
        # Older saved publications carry their original styles. Apply the
        # current pagination rule only to the private WebKit print copy.
        if b'<section id="risk"' in print_html and b'id="rh-publication-document"' in print_html:
            from .report_designer import RISK_PRINT_STYLE
            risk_style = RISK_PRINT_STYLE.encode('utf-8')
            if risk_style not in print_html:
                print_html = print_html.replace(b'</head>', b'<style>' + risk_style + b'</style></head>', 1)
        print_source = folder/'print-input.html'
        print_source.write_bytes(print_html)
        try:
            result=subprocess.run([str(executable),str(print_source),str(target)],cwd=folder,
                capture_output=True,text=True,timeout=40,
                env={key:value for key,value in os.environ.items() if key not in {'DYLD_INSERT_LIBRARIES','PYTHONPATH'}})
            state=json.loads(result.stdout) if result.stdout else {}
        except (OSError,subprocess.TimeoutExpired,ValueError) as error:
            (source.parent/'pdf-conversion.json').write_text(json.dumps(dict(status='failed',engine='webkit',error_type=type(error).__name__),ensure_ascii=False))
            raise PDFConversionError('PDF转换未完成') from error
        if (result.returncode or not isinstance(state, dict) or
                state.get('status')!='saved' or state.get('engine')!='webkit' or
                any(state.get(key) is not False for key in ('foreground_opened','system_panels_shown','physical_job_sent')) or
                not target.is_file()):
            (source.parent/'pdf-conversion.json').write_text(json.dumps(dict(status='failed',engine='webkit',exit_code=result.returncode,worker=state,diagnostic=result.stderr[-2000:]),ensure_ascii=False))
            raise PDFConversionError('PDF未保存')
        if hashlib.sha256(source.read_bytes()).hexdigest()!=expected_sha256:
            raise ContractError('HTML版本已变化，未保存PDF')
        data=target.read_bytes()
        if not data.startswith(b'%PDF-') or len(data)<1024:raise PDFConversionError('PDF内容不可用')
        return _normalize_quartz_xref(data, executable)
