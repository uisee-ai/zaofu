"""Launch the image's native CLI with the selected Workspace inference credential."""

from contextvars import ContextVar
import json
import os
import sys
from pathlib import Path

NATIVE_BIN = Path('/opt/zaofu/providers/node_modules/.bin')
WRAPPER_BIN = Path('/opt/zaofu/cloud-bin')
KEY_FILE = Path('/run/secrets/zaofu-cpa/inference-key')
ACTIVE_GRANT = ContextVar('cpa_model_grant', default=None)
STREAM_MODEL_GRANT = ContextVar('cpa_stream_model_grant', default=None)
GRANT_ENV = 'ZF_CPA_RESERVATION_ID'
URL_VARIABLE = {'codex': 'ZF_CPA_CODEX_URL', 'claude': 'ZF_CPA_CLAUDE_URL'}


def model_clients():
    """UI capability hint. The catalog and the reservation endpoints authorize each choice."""
    if os.environ.get('ZF_CPA_MODEL_GUARD') != '1' and os.environ.get('ZF_CPA_ACCESS_PATH') != 'direct':
        return []
    return [client for cli, client in [('codex', 'codex'), ('claude', 'claude-code')] if os.environ.get(URL_VARIABLE[cli])]


def read_key(path):
    key = path.read_text().strip()
    if not key or any(char.isspace() for char in key) or not key.isascii() or not key.isprintable():
        raise ValueError('invalid Workspace inference credential')
    return key


def native_command(client, args, env, key_file=KEY_FILE):
    argv = [str(NATIVE_BIN / client)]
    env = dict(env)
    url = env.get(URL_VARIABLE[client])
    direct = env.get('ZF_CPA_ACCESS_PATH') == 'direct'
    if direct:
        if env.get('ZF_CPA_MODEL_GUARD') == '1':
            raise ValueError('conflicting CPA access paths')
        if not url and env.get('ZF_CPA_PERSONAL_CLIENT') != client:
            raise ValueError('direct CPA endpoint unavailable')
    if url:
        if env.get('ZF_CPA_MODEL_GUARD') == '1':
            from uuid import UUID
            args = list(args)
            grant = env.pop(GRANT_ENV, '')
            if '--zf-cpa-grant' in args:
                pos = args.index('--zf-cpa-grant')
                if pos + 1 >= len(args):
                    raise ValueError('missing CPA grant')
                grant = args[pos + 1]
                del args[pos:pos + 2]
            # Non-inference commands (including catalog and version) do not hold an execution grant.
            key = str(UUID(grant)) if grant else 'no-execution-grant'
        else:
            key = read_key(key_file)
        if client == 'claude':
            if direct:
                # Surface a revoked Key to this turn before a later administrator resume.
                env['CLAUDE_CODE_MAX_RETRIES'] = '0'
            for name in ('ANTHROPIC_API_KEY', 'CLAUDE_CODE_USE_BEDROCK', 'CLAUDE_CODE_USE_VERTEX',
                         'CLAUDE_CODE_USE_FOUNDRY', 'CLAUDE_CODE_OAUTH_TOKEN'):
                env.pop(name, None)
            env.update(ANTHROPIC_BASE_URL=url, ANTHROPIC_AUTH_TOKEN=key)
        else:
            env['ZF_CPA_INFERENCE_KEY'] = key
            settings = {'model_provider': 'zaofu_cpa', 'model_providers.zaofu_cpa.name': 'ZaoFu CPA',
                        'model_providers.zaofu_cpa.base_url': url, 'model_providers.zaofu_cpa.wire_api': 'responses',
                        'model_providers.zaofu_cpa.env_key': 'ZF_CPA_INFERENCE_KEY'}
            if direct:
                settings['model_providers.zaofu_cpa.supports_websockets'] = False
            for name, value in settings.items():
                argv.extend(['-c', name + '=' + json.dumps(value)])
    return argv + list(args), env


def main():
    client = Path(sys.argv[0]).name
    try:
        argv, env = native_command(client, sys.argv[1:], os.environ)
    except (OSError, ValueError):
        raise SystemExit('Workspace CPA inference credential unavailable') from None
    os.execve(argv[0], argv, env)
