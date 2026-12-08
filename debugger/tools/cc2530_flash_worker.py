#!/usr/bin/env python3
"""One-shot CC2530F256 page-preserving flash maintenance worker."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cc2530_probe_io import Probe, parse_hex_bytes  # noqa: E402

FLASH_SIZE = 0x40000
PAGE_SIZE = 0x800
PROTECTED_BYTES = 24


def validate_range(address, data):
    if isinstance(address, bool) or not isinstance(address, int):
        raise ValueError('flash address must be an integer')
    if not data:
        raise ValueError('flash data must not be empty')
    if address < 0 or address + len(data) > FLASH_SIZE:
        raise ValueError(f'flash range must be inside 0x00000..0x{FLASH_SIZE - 1:05x}')
    if address + len(data) > FLASH_SIZE - PROTECTED_BYTES:
        raise ValueError('writing the secondary MAC/lock trailer is not supported')


def _rewrite_pages(probe, originals, updates):
    changed_pages = []
    unchanged_pages = []
    for page, original in originals.items():
        content = updates[page]
        if content == original:
            unchanged_pages.append(page // PAGE_SIZE)
            continue
        probe.erase_page(page)
        probe.write_page(page, content)
        actual = probe.flash(page, PAGE_SIZE)
        if actual != content:
            raise RuntimeError(f'verification failed for flash page {page // PAGE_SIZE}; page may be partially written')
        changed_pages.append(page // PAGE_SIZE)
    return changed_pages, unchanged_pages


def write_range(probe, address, data, expected_sha256=None):
    validate_range(address, data)
    first = address // PAGE_SIZE * PAGE_SIZE
    last = (address + len(data) - 1) // PAGE_SIZE * PAGE_SIZE
    originals = {page: probe.flash(page, PAGE_SIZE) for page in range(first, last + 1, PAGE_SIZE)}
    current = b''.join(originals.values())
    offset = address - first
    selected = current[offset:offset + len(data)]
    if expected_sha256 is not None and hashlib.sha256(selected).hexdigest() != expected_sha256:
        raise RuntimeError('flash contents changed: expected_sha256 does not match; no page was erased')

    updated = bytearray(current)
    updated[offset:offset + len(data)] = data
    updates = {page: bytes(updated[page - first:page - first + PAGE_SIZE]) for page in originals}
    changed_pages, unchanged_pages = _rewrite_pages(probe, originals, updates)
    return {
        'address': address,
        'length': len(data),
        'bytes_changed': sum(a != b for a, b in zip(selected, data)),
        'pages_written': changed_pages,
        'pages_unchanged': unchanged_pages,
        'before_sha256': hashlib.sha256(selected).hexdigest(),
        'after_sha256': hashlib.sha256(data).hexdigest(),
        'verified': True,
    }


def update_image(probe, image, dry_run=False):
    if any(address >= FLASH_SIZE - PROTECTED_BYTES for address in image):
        raise ValueError('updating the secondary MAC/lock trailer is not supported')
    pages = sorted({address // PAGE_SIZE * PAGE_SIZE for address in image})
    originals = {page: probe.flash(page, PAGE_SIZE) for page in pages}
    updates = {}
    bytes_changed = 0
    for page, original in originals.items():
        content = bytearray(original)
        for offset in range(PAGE_SIZE):
            address = page + offset
            if address in image:
                bytes_changed += original[offset] != image[address]
                content[offset] = image[address]
        updates[page] = bytes(content)
    changed = [page // PAGE_SIZE for page in pages if updates[page] != originals[page]]
    unchanged = [page // PAGE_SIZE for page in pages if updates[page] == originals[page]]
    result = {
        'dry_run': dry_run,
        'image_bytes': len(image),
        'bytes_changed': bytes_changed,
        'pages_scanned': [page // PAGE_SIZE for page in pages],
        'pages_would_update': changed,
        'pages_updated': [],
        'pages_unchanged': unchanged,
        'verified': not dry_run,
    }
    if not dry_run:
        updated, unchanged = _rewrite_pages(probe, originals, updates)
        result.update(pages_updated=updated, pages_unchanged=unchanged)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('request', type=Path)
    args = parser.parse_args()
    request = json.loads(args.request.read_text())
    probe = Probe(request['library'])
    try:
        if request.get('operation', 'write') == 'update':
            content = Path(request['ihx_path']).read_bytes()
            digest = hashlib.sha256(content).hexdigest()
            if request.get('image_sha256') is not None and digest != request['image_sha256']:
                raise RuntimeError('session IHX changed before update; no page was erased')
            image = parse_hex_bytes(content)
            result = update_image(probe, image, request.get('dry_run', False))
            result['image_sha256'] = digest
        else:
            result = write_range(probe, request['address'], bytes.fromhex(request['data']),
                                 request.get('expected_sha256'))
    finally:
        probe.close()
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
