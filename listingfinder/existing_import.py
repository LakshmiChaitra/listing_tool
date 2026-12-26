"""Extract website addresses from uploaded Excel and PDF files."""
from contextlib import closing
from io import BytesIO
from itertools import chain, islice
from pathlib import PurePosixPath
import re
from urllib.parse import urlsplit
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from listingfinder.engine import extract

MAX_IMPORT_BYTES = 5_000_000
MAX_DOMAINS = 5_000
MAX_WORKBOOK_BYTES = 40_000_000
MAX_CELLS = 150_000
MAX_PDF_PAGES = 150
# Keep e-mail addresses out of the bare-domain match and capture full URLs first.
URL_CHARACTERS = r'[^\s<>"\x27()\[\]{};,\u201c\u201d]'
WEBSITES = re.compile(
    rf'https?://{URL_CHARACTERS}+'
    rf'|(?<![\w.@/%-])(?:[\w-]+\.)+[^\W\d_]{{2,63}}(?![\w.@%-])(?:[/?#]{URL_CHARACTERS}*)?',
    re.I,
)


def websites_in_text(text):
    for match in WEBSITES.finditer(text):
        address = match.group().rstrip('.:!?')
        if '://' not in address:
            address = 'https://' + address
        try:
            url = urlsplit(address)
            if not url.hostname or url.username is not None:
                continue
            host = url.hostname.rstrip('.').lower().encode('idna').decode()
        except (UnicodeError, ValueError):
            continue
        if len(host) <= 253 and extract(host).suffix:
            yield host, url


def excel_values(data):
    with ZipFile(BytesIO(data)) as archive:
        entries = archive.infolist()
        if sum(entry.file_size for entry in entries) > MAX_WORKBOOK_BYTES:
            raise ValueError('The Excel workbook is too large to read. Split it into smaller files.')
        # Excel relationships can contain links even when the cell just says "Click here".
        for entry in entries:
            path = PurePosixPath(entry.filename)
            if path.parent.as_posix() != 'xl/worksheets/_rels' or path.suffix != '.rels':
                continue
            relationships = archive.read(entry)
            if b'<!DOCTYPE' in relationships.replace(b'\x00', b'').upper():
                raise ValueError('The Excel workbook contains unsupported XML.')
            for item in ElementTree.fromstring(relationships):
                if item.get('Type', '').endswith('/hyperlink') and item.get('TargetMode') == 'External':
                    target = item.get('Target', '')
                    if target.lower().startswith(('http://', 'https://')):
                        yield target
        # Reject documents with DTDs before passing their XML to the workbook reader.
        for entry in entries:
            if entry.filename.endswith(('.xml', '.rels')):
                if b'<!DOCTYPE' in archive.read(entry).replace(b'\x00', b'').upper():
                    raise ValueError('The Excel workbook contains unsupported XML.')

    workbook = load_workbook(BytesIO(data), read_only=True, data_only=False, keep_links=False)
    try:
        cells = chain.from_iterable(chain.from_iterable(sheet.values) for sheet in workbook.worksheets)
        for index, value in enumerate(islice(cells, MAX_CELLS + 1)):
            if index == MAX_CELLS:
                raise ValueError('The Excel workbook has too many cells to check at once. Split it into smaller files.')
            if isinstance(value, str):
                yield value
    finally:
        workbook.close()


def pdf_values(data):
    reader = PdfReader(BytesIO(data))
    if reader.is_encrypted:
        raise ValueError('Unlock the PDF before uploading it.')
    if len(reader.pages) > MAX_PDF_PAGES:
        raise ValueError(f'Split the PDF into files of {MAX_PDF_PAGES} pages or fewer.')
    for page in reader.pages:
        for ref in page.get('/Annots') or []:
            annotation = ref.get_object()
            if annotation.get('/Subtype') != '/Link':
                continue
            action = annotation.get('/A')
            if action:
                action = action.get_object()
                if action.get('/S') == '/URI' and isinstance(action.get('/URI'), str):
                    uri = action['/URI']
                    if uri.lower().startswith(('http://', 'https://')):
                        yield uri
        yield page.extract_text() or ''


def uploaded_websites(filename, data):
    if not data or len(data) > MAX_IMPORT_BYTES:
        raise ValueError('Choose a non-empty Excel or PDF file up to 5 MB.')
    suffix = PurePosixPath(filename).suffix.lower()
    readers = {'.xlsx': excel_values, '.pdf': pdf_values}
    if suffix not in readers:
        raise ValueError('Choose an Excel (.xlsx) or PDF (.pdf) file.')
    try:
        with closing(readers[suffix](data)) as values:
            for text in values:
                yield from websites_in_text(text)
    except (BadZipFile, ElementTree.ParseError, InvalidFileException, PyPdfError,
            KeyError, TypeError, OSError, RuntimeError) as error:
        raise ValueError('This file could not be read. Try exporting a fresh Excel or PDF copy.') from error


def require_addresses(addresses):
    if not addresses:
        raise ValueError('No website addresses found. If the PDF is scanned, upload a copy with selectable text or clickable links.')


def import_hosts(filename, data):
    hosts = set()
    with closing(uploaded_websites(filename, data)) as websites:
        for host, _ in websites:
            hosts.add(host)
            if len(hosts) > MAX_DOMAINS:
                raise ValueError('Import up to 5,000 website addresses at a time.')
    require_addresses(hosts)
    return sorted(hosts)


def import_links(filename, data, limit):
    links = {}
    with closing(uploaded_websites(filename, data)) as websites:
        for host, url in websites:
            try:
                port = url.port
            except ValueError:
                continue
            if port not in (None, 443 if url.scheme == 'https' else 80):
                continue
            link = url._replace(netloc=host, fragment='').geturl()
            if len(link) <= 2048:
                links.setdefault(link, None)
                if len(links) > limit:
                    return {'links': list(links)[:limit], 'truncated': True}
    require_addresses(links)
    return {'links': list(links), 'truncated': False}
