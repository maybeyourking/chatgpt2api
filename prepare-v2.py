import base64
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path


LEGACY = Path('/home/chatgpt2api')
TARGET = Path(__file__).resolve().parent


def prepare():
    os.umask(0o077)
    old = json.loads((LEGACY / 'config.json').read_text())
    metadata = json.loads(subprocess.check_output(['docker', 'inspect', 'chatgpt2api-warp']))[0]
    environment = dict(item.split('=', 1) for item in metadata['Config']['Env'] if '=' in item)
    admin_key = environment.get('CHATGPT2API_AUTH_KEY') or old.get('auth-key')
    if not admin_key:
        raise ValueError('Legacy administrator key is missing')
    clearance = dict(old.get('proxy_runtime', {}).get('clearance', {}))
    runtime = dict(old.get('proxy_runtime', {}))
    runtime['clearance'] = {key: value for key, value in clearance.items() if key in {
        'mode', 'cf_cookies', 'cf_clearance', 'user_agent', 'flaresolverr_url',
        'timeout_sec', 'refresh_interval',
    }}
    if not clearance.get('enabled', False):
        runtime['clearance']['mode'] = 'none'
    image_fields = {
        'retention_days': ('image_retention_days', 30),
        'poll_timeout_secs': ('image_poll_timeout_secs', 300),
        'poll_interval_secs': ('image_poll_interval_secs', 5),
        'poll_initial_wait_secs': ('image_poll_initial_wait_secs', 10),
        'account_concurrency': ('image_account_concurrency', 3),
        'min_free_mb': ('image_min_free_mb', 500),
    }
    image = {key: old.get(source, default) for key, (source, default) in image_fields.items()}
    image['storage'] = old.get('image_storage', {'enabled': False, 'mode': 'local'})
    config = {
        'api-key': admin_key,
        'proxy': old.get('proxy', ''),
        'base_url': '',
        'global_system_prompt': old.get('global_system_prompt', ''),
        'default_upstream_model_name': old.get('default_upstream_model_name', 'auto'),
        'default_thinking_effort': old.get('default_thinking_effort', 'auto'),
        'account': {
            'refresh_interval_minute': max(1, int(old.get('refresh_account_interval_minute', 60))),
            'auto_remove_invalid': False,
            'remove_conversation_after_result': old.get('image_remove_conversation_after_result', False),
        },
        'proxy_runtime': runtime,
        'image': image,
        'chat_completion_cache': old.get('chat_completion_cache', {}),
    }
    with (TARGET / 'config.yaml').open('x') as output:
        json.dump(config, output, ensure_ascii=False, indent=2)
        output.write('\n')
    (TARGET / 'data').mkdir(mode=0o700)
    for name in ('accounts.json', 'auth_keys.json'):
        data = json.loads((LEGACY / 'data' / name).read_text())
        with (TARGET / 'data' / ('legacy-' + name)).open('x') as output:
            json.dump(data, output, ensure_ascii=False, indent=2)
            output.write('\n')
    print('Configuration prepared; administrator key preserved; legacy snapshots stored privately')


def stage_accounts():
    source = json.loads((TARGET / 'data' / 'legacy-accounts.json').read_text())
    staged = []
    seen_emails = set()
    for account in source:
        token = account['access_token']
        payload = token.split('.')[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4)))
        auth = claims.get('https://api.openai.com/auth', {})
        profile = claims.get('https://api.openai.com/profile', {})
        email = profile.get('email') or account.get('email')
        if not email or email.casefold() in seen_emails:
            raise ValueError('Missing or duplicate account email')
        seen_emails.add(email.casefold())
        staged.append({
            'access_token': token,
            'refresh_token': account.get('refresh_token') or '',
            'id_token': account.get('id_token') or '',
            'email': email,
            'user_id': auth.get('chatgpt_user_id') or account.get('user_id'),
            'account_id': auth.get('chatgpt_account_id') or account.get('account_id') or '',
            'type': str(auth.get('chatgpt_plan_type') or account.get('type') or 'free').lower(),
            'is_codex': int(claims.get('client_id') == 'app_EMoamEEZ73f0CkXaXp7hrann'),
            'status': '禁用',
            'quota': int(account.get('quota') or 0),
            'proxy': account.get('proxy') or '',
            'remaining': int(account.get('quota') or 0),
            'reset_after': account.get('restore_at'),
            'success': int(account.get('success') or 0),
            'fail': int(account.get('fail') or 0),
            'last_used_at': account.get('last_used_at'),
            'last_refresh_at': account.get('last_token_refresh_at'),
            'last_error': account.get('last_refresh_error'),
            'created_at': account.get('created_at') or '',
            'image_inflight': 0,
        })
    with sqlite3.connect(TARGET / 'data' / 'chatgpt2api.db') as database:
        if database.execute('SELECT COUNT(*) FROM accounts').fetchone()[0]:
            raise ValueError('New database already has accounts; refusing to overwrite')
        if staged:
            columns = tuple(staged[0])
            sql = 'INSERT INTO accounts (' + ','.join(columns) + ') VALUES (' + ','.join('?' for _ in columns) + ')'
            database.executemany(sql, [tuple(item[column] for column in columns) for item in staged])
        count = database.execute('SELECT COUNT(*) FROM accounts').fetchone()[0]
        disabled = database.execute('SELECT COUNT(*) FROM accounts WHERE status=?', ('禁用',)).fetchone()[0]
        integrity = database.execute('PRAGMA integrity_check').fetchone()[0]
        if count != len(source) or disabled != count or integrity != 'ok':
            raise ValueError('Account migration verification failed')
    print(json.dumps({'accounts_staged': count, 'disabled': disabled, 'integrity': integrity}))


if __name__ == '__main__':
    {'prepare': prepare, 'stage-accounts': stage_accounts}[sys.argv[1]]()
