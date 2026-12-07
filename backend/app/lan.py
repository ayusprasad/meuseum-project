"""LAN network selection, certificate inspection, and QR base-URL sync helpers."""
import argparse
import io
import ipaddress
import json
import os
import re
import shutil
import sqlite3
import ssl
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import pymupdf as fitz
import qrcode

from backend.app.db.sqlite_util import atomic_write_json

_IGNORED_ADAPTER_RE = re.compile(
    r'(?:vethernet|wsl|hyper-v|docker|virtualbox|vmware|vbox|qemu|kvm|'
    r'tap[-_\s]|tun[-_\s]|wireguard|tailscale|zerotier|anyconnect|cisco|'
    r'openvpn|fortinet|pulse\s*secure|globalprotect|protonvpn|mullvad|'
    r'nordlynx|hamachi|npcap|loopback|pseudo|teredo|6to4|isatap|bluetooth|'
    r'wi-fi\s+direct|vpn|virtual\s+(?:adapter|ethernet|switch))',
    re.I,
)
_WIFI_RE = re.compile(r'\b(?:wi-?fi|wlan|wireless|802\.11)\b', re.I)
_ETHERNET_RE = re.compile(r'\b(?:ethernet|gbe|gigabit)\b', re.I)


def validate_host_ip(value: str) -> str:
    """Validate an explicit IPv4 address for LAN hosting."""
    raw = (value or '').strip()
    try:
        addr = ipaddress.IPv4Address(raw)
    except ipaddress.AddressValueError as exc:
        raise ValueError(f'Invalid IPv4 address: {raw!r}') from exc
    if addr.is_loopback or addr.is_link_local or addr.is_unspecified or addr.is_multicast:
        raise ValueError(f'Host IP must be a reachable LAN IPv4 address, got {raw!r}')
    return str(addr)


def _first_present(mapping: dict, *keys, default=None):
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return default


def select_lan_ip(adapters: list[dict]) -> dict | None:
    """Pick the best active physical LAN IPv4 adapter with a default gateway."""
    candidates = []
    for raw in adapters or []:
        status = str(_first_present(raw, 'status', 'Status', default='')).strip().lower()
        if status != 'up':
            continue
        name = str(_first_present(raw, 'name', 'Name', 'interface_alias', 'InterfaceAlias', default='')).strip()
        desc = str(_first_present(raw, 'description', 'InterfaceDescription', 'desc', default='')).strip()
        label = f'{name} {desc}'.strip()
        if _IGNORED_ADAPTER_RE.search(label):
            continue
        ip_raw = str(_first_present(raw, 'ip', 'ipv4', 'ip_address', 'IPAddress', default='')).strip()
        try:
            addr = ipaddress.IPv4Address(ip_raw)
        except ipaddress.AddressValueError:
            continue
        if addr.is_loopback or addr.is_link_local or addr.is_unspecified or addr.is_multicast:
            continue
        prefix_origin = str(_first_present(raw, 'prefix_origin', 'PrefixOrigin', default='')).strip().lower()
        if prefix_origin == 'wellknown':
            continue
        gw_flag = _first_present(raw, 'has_default_gateway', 'HasDefaultGateway', default=None)
        next_hop = str(_first_present(raw, 'default_gateway', 'next_hop', 'NextHop', default='')).strip()
        if gw_flag is None:
            try:
                gw_addr = ipaddress.IPv4Address(next_hop)
                has_gw = not gw_addr.is_unspecified and not gw_addr.is_loopback
            except ipaddress.AddressValueError:
                has_gw = False
        else:
            has_gw = bool(gw_flag)
        if not has_gw:
            continue
        if _WIFI_RE.search(label):
            kind_rank = 0
        elif _ETHERNET_RE.search(label):
            kind_rank = 1
        else:
            kind_rank = 2
        route_metric = int(_first_present(raw, 'route_metric', 'RouteMetric', default=0) or 0)
        iface_metric = int(_first_present(raw, 'interface_metric', 'InterfaceMetric', default=0) or 0)
        candidates.append((
            kind_rank,
            0 if addr.is_private else 1,
            route_metric + iface_metric,
            str(addr),
            {
                'ip': str(addr),
                'name': name or desc or str(addr),
                'description': desc,
                'metric': route_metric + iface_metric,
                'kind': 'wifi' if kind_rank == 0 else 'ethernet' if kind_rank == 1 else 'other',
            },
        ))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    return candidates[0][4]


def terminal_qr(url: str) -> str:
    """Render a compact terminal QR code string for the given URL."""
    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.make(fit=True)
    buf = io.StringIO()
    qr.print_ascii(out=buf, invert=True)
    return buf.getvalue().rstrip('\n')


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.tmp')
    try:
        with tmp.open('wb') as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _make_qr_png(payload: str) -> bytes:
    buf = io.BytesIO()
    qrcode.make(payload).save(buf, format='PNG')
    return buf.getvalue()


def _update_uploaded_pdf_qr(pdf_path: Path, ident: str, title: str, qr_bytes: bytes) -> bool:
    """Replace the appended QR page on an uploaded PDF without modifying earlier pages."""
    doc = fitz.open(pdf_path)
    try:
        if len(doc) < 1 or 'MUSEUM-GUIDE-UPLOAD-QR' not in doc[-1].get_text('text'):
            return False
        doc.delete_page(-1)
        last = doc.new_page(width=595, height=842)
        last.insert_text((72, 72), 'MUSEUM-GUIDE-UPLOAD-QR', fontsize=9)
        last.insert_text((72, 110), ident, fontsize=18)
        last.insert_textbox(fitz.Rect(72, 130, 520, 205), title, fontsize=13)
        last.insert_image(fitz.Rect(165, 260, 430, 525), stream=qr_bytes)
        updated = doc.tobytes(garbage=4, deflate=True)
    finally:
        doc.close()
    _atomic_write_bytes(pdf_path, updated)
    return True


def sync_qr_base_url(
    base_url: str,
    data_dir: Path,
    upload_dir: Path | None = None,
    backup_root: Path | None = None,
) -> dict:
    """Idempotently update only QR PNGs and uploaded PDF QR pages when base_url changes.

    Never touches SQLite rows or vector stores.
    """
    target_base = base_url.strip().rstrip('/')
    parts = urlsplit(target_base)
    if parts.scheme not in ('http', 'https') or not parts.netloc:
        raise ValueError(f'Invalid QR base URL: {base_url!r}')

    data_dir = Path(data_dir)
    qr_dir = data_dir / 'qrs'
    qr_dir.mkdir(parents=True, exist_ok=True)
    marker_path = qr_dir / '.qr_base_url.json'
    db_path = data_dir / 'museum.db'
    if not db_path.is_file():
        raise FileNotFoundError(f'Missing museum database: {db_path}')

    db = sqlite3.connect(f'{db_path.as_uri()}?mode=ro', uri=True)
    try:
        rows = db.execute('SELECT id, title, pdf, source FROM artifacts ORDER BY id').fetchall()
    finally:
        db.close()

    if marker_path.is_file():
        try:
            marker = json.loads(marker_path.read_text(encoding='utf8'))
        except (OSError, ValueError):
            marker = {}
    else:
        marker = {}

    all_qrs_exist = all((qr_dir / f'{ident}.png').is_file() and (qr_dir / f'{ident}.png').stat().st_size > 0 for ident, _, _, _ in rows)
    if marker.get('base_url') == target_base and all_qrs_exist:
        return {'changed': False, 'base_url': target_base, 'qr_count': 0, 'pdf_count': 0, 'backup_dir': None}

    stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    b_root = Path(backup_root) if backup_root else (data_dir.parent / 'backups')
    backup_dir = b_root / f'qr-backup-{stamp}'
    if backup_dir.exists():
        backup_dir = b_root / f'qr-backup-{stamp}-{os.getpid()}'

    backed_up = False
    existing_qrs = [p for p in qr_dir.glob('*.png') if p.is_file()]
    if existing_qrs:
        (backup_dir / 'qrs').mkdir(parents=True, exist_ok=True)
        for src in existing_qrs:
            shutil.copy2(src, backup_dir / 'qrs' / src.name)
        backed_up = True

    uploads_processed = (Path(upload_dir) if upload_dir else data_dir / 'uploads') / 'processed'
    docs_dir = data_dir / 'documents'
    qr_count = 0
    pdf_count = 0
    seen_pdfs = set()

    for ident, title, pdf_name, source in rows:
        payload = f'{target_base}/artifact/{ident}'
        qr_bytes = _make_qr_png(payload)
        _atomic_write_bytes(qr_dir / f'{ident}.png', qr_bytes)
        qr_count += 1

        if source == 'uploaded' and pdf_name and Path(pdf_name).name == pdf_name:
            for folder, bucket in ((docs_dir, 'documents'), (uploads_processed, 'uploads_processed')):
                candidate = folder / pdf_name
                if not candidate.is_file():
                    continue
                resolved = candidate.resolve()
                if resolved in seen_pdfs:
                    continue
                seen_pdfs.add(resolved)
                with fitz.open(candidate) as probe:
                    has_qr_page = len(probe) >= 1 and 'MUSEUM-GUIDE-UPLOAD-QR' in probe[-1].get_text('text')
                if not has_qr_page:
                    continue
                (backup_dir / bucket).mkdir(parents=True, exist_ok=True)
                shutil.copy2(candidate, backup_dir / bucket / candidate.name)
                backed_up = True
                if _update_uploaded_pdf_qr(candidate, ident, title or ident, qr_bytes):
                    pdf_count += 1

    atomic_write_json(marker_path, {
        'base_url': target_base,
        'qr_count': qr_count,
        'pdf_count': pdf_count,
        'backup_dir': str(backup_dir) if backed_up else None,
        'updated_at': datetime.now(timezone.utc).isoformat(),
    })
    return {
        'changed': True,
        'base_url': target_base,
        'qr_count': qr_count,
        'pdf_count': pdf_count,
        'backup_dir': str(backup_dir) if backed_up else None,
    }


def inspect_cert(cert_path: Path, expected_ip: str | None = None) -> dict:
    """Inspect a PEM certificate for validity window and SAN match using Python's stdlib decoder."""
    cert_path = Path(cert_path)
    if not cert_path.is_file():
        return {'valid': False, 'reason': 'missing', 'san_ips': [], 'san_dns': [], 'not_after': None}
    try:
        info = ssl._ssl._test_decode_cert(str(cert_path))
    except Exception as exc:
        return {'valid': False, 'reason': f'unreadable:{type(exc).__name__}', 'san_ips': [], 'san_dns': [], 'not_after': None}

    sans = info.get('subjectAltName', ())
    san_ips = [val for kind, val in sans if kind == 'IP Address']
    san_dns = [val for kind, val in sans if kind == 'DNS']
    not_after_raw = info.get('notAfter')
    expired = False
    expiring_soon = False
    if not_after_raw:
        try:
            expires_at = ssl.cert_time_to_seconds(not_after_raw)
            remaining = expires_at - time.time()
            expired = remaining <= 0
            expiring_soon = remaining < 7 * 86400
        except Exception:
            pass
    ip_match = True if not expected_ip else (expected_ip in san_ips)
    valid = (not expired) and (not expiring_soon) and ip_match
    reason = 'ok'
    if expired:
        reason = 'expired'
    elif expiring_soon:
        reason = 'expiring_soon'
    elif not ip_match:
        reason = 'ip_mismatch'
    return {
        'valid': valid,
        'reason': reason,
        'san_ips': san_ips,
        'san_dns': san_dns,
        'not_after': not_after_raw,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description='Museum Artifact Guide LAN utilities')
    sub = parser.add_subparsers(dest='cmd', required=True)

    p_sel = sub.add_parser('select-ip')
    p_sel.add_argument('--input', default='-')

    p_qr = sub.add_parser('qr')
    p_qr.add_argument('url')

    p_sync = sub.add_parser('sync-qr')
    p_sync.add_argument('--base-url', required=True)
    p_sync.add_argument('--data-dir', default='data')
    p_sync.add_argument('--upload-dir', default=None)
    p_sync.add_argument('--backup-root', default=None)

    p_cert = sub.add_parser('check-cert')
    p_cert.add_argument('--cert', required=True)
    p_cert.add_argument('--ip', default=None)

    args = parser.parse_args(argv)
    if args.cmd == 'select-ip':
        raw = sys.stdin.read() if args.input == '-' else Path(args.input).read_text(encoding='utf-8-sig')
        payload = json.loads(raw) if raw.strip() else []
        if isinstance(payload, dict):
            payload = [payload]
        chosen = select_lan_ip(payload)
        print(json.dumps(chosen))
        return 0 if chosen else 1
    if args.cmd == 'qr':
        if hasattr(sys.stdout, 'reconfigure'):
            sys.stdout.reconfigure(encoding='utf-8')
        print(terminal_qr(args.url))
        return 0
    if args.cmd == 'sync-qr':
        result = sync_qr_base_url(
            args.base_url,
            Path(args.data_dir),
            upload_dir=Path(args.upload_dir) if args.upload_dir else None,
            backup_root=Path(args.backup_root) if args.backup_root else None,
        )
        print(json.dumps(result))
        return 0
    if args.cmd == 'check-cert':
        print(json.dumps(inspect_cert(Path(args.cert), expected_ip=args.ip)))
        return 0
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
