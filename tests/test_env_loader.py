import os
import importlib.util

import pytest

from backend.app import config, env_loader


def test_windows_key_file_is_loaded_without_overriding_process_settings(tmp_path):
    (tmp_path / '.env').write_text('OPENAI_API_KEY=old-test-value\nLLM_MODEL=local-museum\nWEB_SEARCH_PROVIDER=wikipedia\n', encoding='utf8')
    (tmp_path / 'openai.local.env').write_text(
        'OPENAI_API_KEY="new-test-value" # private\r\nWEB_SEARCH_PROVIDER=auto\r\n'
        'LLM_MODEL=should-be-ignored\r\nVITE_API_KEY=should-be-ignored\r\n', encoding='utf-8-sig')
    target = {'OPENAI_WEB_MODEL': 'deployment-model'}
    env_loader.load_environment(tmp_path, target)
    assert target == {'OPENAI_API_KEY': 'new-test-value', 'WEB_SEARCH_PROVIDER': 'auto',
                      'LLM_MODEL': 'local-museum', 'OPENAI_WEB_MODEL': 'deployment-model'}
    target = {'OPENAI_API_KEY': 'deployment-value', 'ENABLE_WEB_FALLBACK': 'false'}
    env_loader.load_environment(tmp_path, target)
    assert target['OPENAI_API_KEY'] == 'deployment-value'
    assert target['ENABLE_WEB_FALLBACK'] == 'false'


@pytest.mark.parametrize('line', ['OPENAI_API_KEY=', 'OPENAI_API_KEY=""',
                                 'OPENAI_API_KEY= # paste here',
                                 'OPENAI_API_KEY="unterminated', '# OPENAI_API_KEY=comment'])
def test_blank_or_malformed_local_key_preserves_env_key(tmp_path, line):
    (tmp_path / '.env').write_text('OPENAI_API_KEY=existing-test-value\n', encoding='utf8')
    (tmp_path / 'openai.local.env').write_text(line, encoding='utf8')
    target = {}
    env_loader.load_environment(tmp_path, target)
    assert target['OPENAI_API_KEY'] == 'existing-test-value'


def test_missing_optional_files_are_ok(tmp_path):
    target = {}
    env_loader.load_environment(tmp_path, target)
    assert target == {}


def test_backend_config_uses_key_file_and_preserves_windows_paths(tmp_path, monkeypatch):
    (tmp_path / '.env').write_text('OPENAI_API_KEY=\nDATASET_DIR=C:\\Museum data\\PDFs\n', encoding='utf8')
    (tmp_path / 'openai.local.env').write_text(
        "OPENAI_API_KEY='local-test-value'\nOPENAI_WEB_MODEL=test-model\n"
        'OPENAI_WEB_TIMEOUT_S=12\nWEB_SEARCH_PROVIDER=auto\nENABLE_WEB_FALLBACK=true\n', encoding='utf8')
    isolated_env = {key: value for key, value in os.environ.items()
                    if key not in env_loader.OPENAI_SETTINGS | {'DATASET_DIR'}}
    monkeypatch.setattr(os, 'environ', isolated_env)
    loader = env_loader.load_environment
    monkeypatch.setattr(env_loader, 'load_environment', lambda root: loader(tmp_path))
    spec = importlib.util.spec_from_file_location('backend.app.test_config', config.__file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    settings = vars(module)
    assert settings['OPENAI_API_KEY'] == 'local-test-value'
    assert settings['OPENAI_WEB_MODEL'] == 'test-model'
    assert settings['OPENAI_WEB_TIMEOUT_S'] == 12
    assert settings['ENABLE_WEB_FALLBACK'] is True
    assert settings['WEB_SEARCH_PROVIDER'] == 'auto'
    assert os.environ['DATASET_DIR'] == r'C:\Museum data\PDFs'
