import importlib.util
import os
import shutil
import sqlite3
from pathlib import Path

import pymupdf as fitz
import pytest
from fastapi.testclient import TestClient

import backend.app.config as config_mod
import backend.app.main as main
from backend.app.lan import select_lan_ip, sync_qr_base_url, validate_host_ip
from backend.app.qr.util import decode_image


def test_select_lan_ip_filters_virtual_and_prefers_wifi_ethernet():
    adapters = [
        {
            'name': 'vEthernet (WSL)',
            'description': 'Hyper-V Virtual Ethernet Adapter',
            'status': 'Up',
            'ip': '172.24.160.1',
            'has_default_gateway': True,
            'route_metric': 1,
        },
        {
            'name': 'Tailscale',
            'description': 'Tailscale Tunnel',
            'status': 'Up',
            'ip': '100.64.0.10',
            'has_default_gateway': True,
            'route_metric': 1,
        },
        {
            'name': 'DockerNAT',
            'description': 'Docker Desktop Virtual Adapter',
            'status': 'Up',
            'ip': '192.168.65.2',
            'has_default_gateway': True,
            'route_metric': 1,
        },
        {
            'name': 'Local Area Connection* 2',
            'description': 'Microsoft Wi-Fi Direct Virtual Adapter',
            'status': 'Up',
            'ip': '169.254.109.252',
            'has_default_gateway': False,
            'prefix_origin': 'WellKnown',
        },
        {
            'name': 'Disconnected Ethernet',
            'description': 'Realtek PCIe GbE Family Controller',
            'status': 'Disconnected',
            'ip': '192.168.1.50',
            'has_default_gateway': True,
        },
        {
            'name': 'No Gateway Adapter',
            'description': 'Realtek USB GbE',
            'status': 'Up',
            'ip': '192.168.56.1',
            'has_default_gateway': False,
        },
        {
            'name': 'Wi-Fi',
            'description': 'MediaTek Wi-Fi 6 MT7921 Wireless LAN Card',
            'status': 'Up',
            'ip': '10.240.23.179',
            'has_default_gateway': True,
            'route_metric': 25,
            'interface_metric': 10,
        },
    ]
    picked = select_lan_ip(adapters)
    assert picked is not None
    assert picked['ip'] == '10.240.23.179'
    assert picked['kind'] == 'wifi'

    # Lowest combined metric wins between active Wi-Fi and Ethernet
    picked2 = select_lan_ip([
        adapters[-1],
        {
            'name': 'Ethernet',
            'description': 'Intel Ethernet Connection',
            'status': 'Up',
            'ip': '192.168.1.120',
            'has_default_gateway': True,
            'route_metric': 5,
            'interface_metric': 5,
        },
    ])
    assert picked2['ip'] == '10.240.23.179'  # kind_rank wifi=0 < ethernet=1

    # Returns None if only virtual/link-local/no-gateway adapters exist
    assert select_lan_ip(adapters[:-1]) is None
    assert validate_host_ip('10.240.23.179') == '10.240.23.179'
    with pytest.raises(ValueError):
        validate_host_ip('169.254.1.2')
    with pytest.raises(ValueError):
        validate_host_ip('127.0.0.1')


def test_qr_base_url_sync_is_idempotent_and_preserves_db_and_vectors(tmp_path):
    data = tmp_path / 'data'
    (data / 'qrs').mkdir(parents=True)
    (data / 'vectors').mkdir(parents=True)
    (data / 'documents').mkdir(parents=True)
    (data / 'uploads' / 'processed').mkdir(parents=True)

    # Seed minimal read-only SQLite DB + dummy vector marker + old QR + stamped uploaded PDF
    db_path = data / 'museum.db'
    with sqlite3.connect(db_path) as db:
        db.executescript(
            'CREATE TABLE artifacts (id TEXT PRIMARY KEY, title TEXT, pdf TEXT, source TEXT, payload TEXT);'
        )
        db.execute(
            "INSERT INTO artifacts VALUES ('CMA-101358', 'Shah Jahan', 'CMA-101358.pdf', 'original', 'http://old-host/e/CMA-101358')"
        )
        db.execute(
            "INSERT INTO artifacts VALUES ('UPL-000001', 'Uploaded Bowl', 'UPL-000001_bowl.pdf', 'uploaded', 'http://localhost:5174/artifact/UPL-000001')"
        )
        db.commit()

    (data / 'qrs' / 'CMA-101358.png').write_bytes(b'old-qr-1')
    (data / 'qrs' / 'UPL-000001.png').write_bytes(b'old-qr-2')
    vec_file = data / 'vectors' / 'CMA-101358.faiss'
    vec_file.write_bytes(b'vector-bytes-untouched')

    # Create a 2-page uploaded PDF with MUSEUM-GUIDE-UPLOAD-QR final page
    pdf_doc = fitz.open()
    p1 = pdf_doc.new_page()
    p1.insert_text((72, 72), 'Uploaded Bowl museum record content.')
    p2 = pdf_doc.new_page()
    p2.insert_text((72, 72), 'MUSEUM-GUIDE-UPLOAD-QR\nUPL-000001\nUploaded Bowl')
    pdf_bytes = pdf_doc.tobytes()
    pdf_doc.close()
    (data / 'documents' / 'UPL-000001_bowl.pdf').write_bytes(pdf_bytes)
    (data / 'uploads' / 'processed' / 'UPL-000001_bowl.pdf').write_bytes(pdf_bytes)

    db_before = db_path.read_bytes()
    vec_before = vec_file.read_bytes()
    backups = tmp_path / 'backups'

    first = sync_qr_base_url('https://10.240.23.179:5173', data, data / 'uploads', backups)
    assert first['changed'] is True
    assert first['qr_count'] == 2
    assert first['pdf_count'] == 2
    assert first['backup_dir'] and Path(first['backup_dir']).is_dir()
    assert (Path(first['backup_dir']) / 'qrs' / 'CMA-101358.png').read_bytes() == b'old-qr-1'
    assert decode_image((data / 'qrs' / 'CMA-101358.png').read_bytes()) == 'https://10.240.23.179:5173/artifact/CMA-101358'
    assert decode_image((data / 'qrs' / 'UPL-000001.png').read_bytes()) == 'https://10.240.23.179:5173/artifact/UPL-000001'

    # Uploaded PDF still has 2 pages, page 1 untouched, page 2 updated with new QR
    with fitz.open(data / 'documents' / 'UPL-000001_bowl.pdf') as updated_pdf:
        assert len(updated_pdf) == 2
        assert 'Uploaded Bowl museum record content.' in updated_pdf[0].get_text('text')
        assert 'MUSEUM-GUIDE-UPLOAD-QR' in updated_pdf[1].get_text('text')
        pix = updated_pdf[1].get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
        assert decode_image(pix.tobytes('png')) == 'https://10.240.23.179:5173/artifact/UPL-000001'

    # Database and vectors were not touched at all
    assert db_path.read_bytes() == db_before
    assert vec_file.read_bytes() == vec_before

    # Second run with identical base URL is a no-op
    mtime_before = (data / 'qrs' / 'CMA-101358.png').stat().st_mtime_ns
    second = sync_qr_base_url('https://10.240.23.179:5173/', data, data / 'uploads', backups)
    assert second['changed'] is False
    assert second['qr_count'] == 0
    assert second['pdf_count'] == 0
    assert (data / 'qrs' / 'CMA-101358.png').stat().st_mtime_ns == mtime_before


def test_lan_cors_origin_and_config_defaults(monkeypatch):
    lan_origin = 'https://10.240.23.179:5173'
    orig_origins = list(main.config.CORS_ORIGINS)
    main.config.CORS_ORIGINS[:] = [lan_origin, 'https://localhost:5173']
    try:
        async def warm(*args, **kwargs):
            yield 'ready'
        monkeypatch.setattr(main, 'stream_answer', warm)
        with TestClient(main.app) as client:
            main.limits.clear()
            ok = client.options('/api/match', headers={'Origin': lan_origin, 'Access-Control-Request-Method': 'POST'})
            bad = client.options('/api/match', headers={'Origin': 'https://evil.example', 'Access-Control-Request-Method': 'POST'})
            assert ok.headers.get('access-control-allow-origin') == lan_origin
            assert 'access-control-allow-origin' not in bad.headers
    finally:
        main.config.CORS_ORIGINS[:] = orig_origins

    # Config defaults in LAN_MODE=true and wildcard rejection
    import backend.app.env_loader as env_loader
    monkeypatch.setattr(env_loader, 'load_environment', lambda root: None)
    clean_env = {k: v for k, v in os.environ.items() if k not in {
        'LAN_MODE', 'ALLOWED_ORIGINS', 'CORS_ORIGINS', 'UPLOAD_ENABLED',
        'UPLOAD_REQUIRE_ADMIN_APPROVAL', 'ADMIN_LOCALHOST_ONLY',
    }}
    clean_env['LAN_MODE'] = 'true'
    clean_env['ALLOWED_ORIGINS'] = lan_origin
    monkeypatch.setattr(os, 'environ', clean_env)
    spec = importlib.util.spec_from_file_location('backend.app.test_lan_cfg', config_mod.__file__)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.LAN_MODE is True
    assert mod.UPLOAD_ENABLED is False
    assert mod.UPLOAD_REQUIRE_ADMIN_APPROVAL is True
    assert mod.ADMIN_LOCALHOST_ONLY is True
    assert mod.CORS_ORIGINS == [lan_origin]
    mod.validate_config()

    clean_env['ALLOWED_ORIGINS'] = '*'
    spec2 = importlib.util.spec_from_file_location('backend.app.test_lan_cfg_wild', config_mod.__file__)
    mod2 = importlib.util.module_from_spec(spec2)
    spec2.loader.exec_module(mod2)
    with pytest.raises(ValueError, match='wildcard'):
        mod2.validate_config()


def test_admin_endpoints_blocked_for_non_localhost_in_lan_mode(monkeypatch):
    async def warm(*args, **kwargs):
        yield 'ready'
    monkeypatch.setattr(main, 'stream_answer', warm)
    monkeypatch.setattr(main.config, 'LAN_MODE', True)
    monkeypatch.setattr(main.config, 'ADMIN_LOCALHOST_ONLY', True)
    monkeypatch.setattr(main.config, 'DEBUG', True)

    with TestClient(main.app, client=('127.0.0.1', 50000)) as local_client:
        main.limits.clear()
        assert local_client.get('/api/metrics').status_code == 200
        # Proxied LAN request coming through localhost front proxy with X-Real-IP is blocked
        assert local_client.get('/api/metrics', headers={'X-Real-IP': '10.240.23.50'}).status_code == 403
        assert local_client.get('/api/trace/missing-id', headers={'X-Forwarded-For': '10.240.23.50'}).status_code == 403

    with TestClient(main.app, client=('10.240.23.50', 50000)) as remote_client:
        main.limits.clear()
        assert remote_client.get('/api/metrics').status_code == 403
        assert remote_client.get('/api/trace/missing-id').status_code == 403
        # Public visitor endpoints still work for LAN clients
        assert remote_client.get('/api/health').status_code == 200
        assert remote_client.post('/api/match', json={'payload': 'https://10.240.23.179:5173/artifact/CMA-101358'}).json()['artifact_id'] == 'CMA-101358'
