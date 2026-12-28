import argparse
import json
import os
import secrets
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, 'database.sqlite3')
ENV_PATH = os.path.join(BASE_DIR, '.env')
STATE_PATH = os.path.join(BASE_DIR, '.local_server.json')
LOG_PATH = os.path.join(BASE_DIR, 'local_server.log')
CORE_TABLES = ('users', 'categories', 'products', 'orders', 'order_items', 'repairs')


def prepare_env():
    if not os.path.exists(ENV_PATH):
        template_path = os.path.join(BASE_DIR, '.env.example')
        with open(template_path, 'r', encoding='utf-8') as template:
            contents = template.read()
        contents = contents.replace(
            'replace-with-a-random-secret-at-least-32-characters',
            secrets.token_urlsafe(48),
        )
        with open(ENV_PATH, 'x', encoding='utf-8') as env_file:
            env_file.write(contents)
        print('Created ignored .env with a generated SECRET_KEY.')

    load_dotenv(ENV_PATH, override=True)
    secret_key = os.environ.get('SECRET_KEY', '')
    if len(secret_key) < 32 or secret_key == 'replace-with-a-random-secret-at-least-32-characters':
        raise RuntimeError('Set a unique SECRET_KEY of at least 32 characters in .env.')
    os.environ['APP_ENV'] = 'local'
    os.environ['FLASK_DEBUG'] = '0'
    return secret_key


def table_counts(connection):
    tables = [
        row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    ]
    return {
        table: connection.execute('SELECT COUNT(*) FROM "{}"'.format(table.replace('"', '""'))).fetchone()[0]
        for table in tables
    }


def verify_database(path=DB_PATH):
    if not os.path.isfile(path):
        raise RuntimeError('The existing database.sqlite3 is missing; startup will not create or reset it.')
    connection = sqlite3.connect(path)
    try:
        result = connection.execute('PRAGMA integrity_check').fetchone()[0]
        if result != 'ok':
            raise RuntimeError('SQLite integrity check failed: {}'.format(result))
        missing = [table for table in CORE_TABLES if not connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()]
        if missing:
            raise RuntimeError('Existing database is missing required tables: {}.'.format(', '.join(missing)))
        foreign_key_errors = connection.execute('PRAGMA foreign_key_check').fetchall()
        if foreign_key_errors:
            raise RuntimeError('SQLite foreign-key check found existing violations.')
        version = connection.execute('PRAGMA user_version').fetchone()[0]
        if version > 5:
            raise RuntimeError('Database schema version {} is newer than this application supports.'.format(version))
        counts = table_counts(connection)
        return version, counts
    finally:
        connection.close()


def create_backup(path=DB_PATH):
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    backup_path = '{}.pre_local_{}.bak'.format(path, stamp)
    if os.path.exists(backup_path):
        raise RuntimeError('Refusing to overwrite an existing database backup: {}'.format(backup_path))
    source = sqlite3.connect(path)
    target = sqlite3.connect(backup_path)
    try:
        source.backup(target)
        target.commit()
        result = target.execute('PRAGMA integrity_check').fetchone()[0]
        if result != 'ok':
            raise RuntimeError('The pre-start database backup failed its integrity check.')
        if table_counts(source) != table_counts(target):
            raise RuntimeError('The pre-start backup table counts do not match the live database.')
    finally:
        target.close()
        source.close()
    return backup_path


def port_available(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(('127.0.0.1', port))
            return True
        except OSError:
            return False


def read_state():
    if not os.path.isfile(STATE_PATH):
        return None
    try:
        with open(STATE_PATH, 'r', encoding='utf-8') as state_file:
            return json.load(state_file)
    except (OSError, ValueError):
        return None


def request_health(url, expected_instance=None):
    try:
        with urllib.request.urlopen(url, timeout=1.5) as response:
            payload = json.loads(response.read().decode('utf-8'))
        return payload.get('status') == 'ok' and (
            expected_instance is None or payload.get('instance') == expected_instance
        )
    except (OSError, ValueError, urllib.error.URLError):
        return False


def running_state():
    state = read_state()
    if state and request_health(state.get('health_url', ''), state.get('instance')):
        return state
    return None


def start_server():
    existing = running_state()
    if existing:
        print('Local server is already running at {}'.format(existing['url']))
        return 0

    prepare_env()
    original_version, original_counts = verify_database()
    backup_path = create_backup()
    print('Verified existing database; schema v{}; backup: {}'.format(original_version, backup_path))

    try:
        import app as application
        with application.app.app_context():
            application.init_db()
    except RuntimeError as error:
        if 'default administrator password' in str(error).lower():
            print('Startup blocked: the existing admin still uses the default password.')
            print('Change it with: .venv\\Scripts\\python.exe change_admin_password.py')
            print('The database was backed up first: {}'.format(backup_path))
            return 2
        raise

    _, migrated_counts = verify_database()
    for table in CORE_TABLES:
        if original_counts.get(table) != migrated_counts.get(table):
            raise RuntimeError('Migration unexpectedly changed the {} row count.'.format(table))
    print('Database migration checks passed; existing account/order/product counts are unchanged.')

    requested_port = int(os.environ.get('PORT', '5000'))
    candidate_ports = [requested_port] + [
        port for port in range(requested_port + 1, requested_port + 11)
    ]
    port = next((candidate for candidate in candidate_ports if port_available(candidate)), None)
    if port is None:
        raise RuntimeError('No available local port found from {} through {}.'.format(
            requested_port, requested_port + 10
        ))

    instance = secrets.token_urlsafe(18)
    url = 'http://127.0.0.1:{}'.format(port)
    health_url = url + '/_local_health'
    env = os.environ.copy()
    env['PORT'] = str(port)
    env['LOCAL_SERVER_INSTANCE'] = instance
    command = [sys.executable, os.path.abspath(__file__), '--serve']
    with open(LOG_PATH, 'a', encoding='utf-8') as log_file:
        options = {
            'stdout': log_file,
            'stderr': subprocess.STDOUT,
            'cwd': BASE_DIR,
            'env': env,
        }
        if os.name == 'nt':
            options['creationflags'] = getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0) | getattr(
                subprocess, 'DETACHED_PROCESS', 0
            )
        else:
            options['start_new_session'] = True
        process = subprocess.Popen(command, **options)

    deadline = time.time() + 15
    while time.time() < deadline:
        if process.poll() is not None:
            raise RuntimeError('Local server exited during startup; inspect local_server.log.')
        if request_health(health_url, instance):
            state = {
                'pid': process.pid,
                'port': port,
                'url': url,
                'health_url': health_url,
                'instance': instance,
                'backup': backup_path,
            }
            with open(STATE_PATH, 'w', encoding='utf-8') as state_file:
                json.dump(state, state_file)
            print('Local server is ready at {}'.format(url))
            print('Log file: {}'.format(LOG_PATH))
            return 0
        time.sleep(0.25)
    try:
        process.terminate()
    except OSError:
        pass
    raise RuntimeError('Local server did not pass its health check; inspect local_server.log.')


def serve():
    os.environ['APP_ENV'] = 'local'
    os.environ['FLASK_DEBUG'] = '0'
    import app as application
    instance = os.environ.get('LOCAL_SERVER_INSTANCE', '')
    application.app.add_url_rule(
        '/_local_health',
        endpoint='_local_health',
        view_func=lambda: application.jsonify(status='ok', instance=instance),
        methods=['GET'],
    )
    application.app.run(
        host='127.0.0.1',
        port=int(os.environ.get('PORT', '5000')),
        debug=False,
        use_reloader=False,
        threaded=True,
    )


def stop_server():
    state = read_state()
    if not state:
        print('No local server state was found.')
        return 1
    if not request_health(state.get('health_url', ''), state.get('instance')):
        print('The recorded server is not responding; no process was terminated.')
        return 1
    pid = int(state['pid'])
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError as error:
        raise RuntimeError('Could not stop local server PID {}: {}'.format(pid, error))

    deadline = time.time() + 10
    while time.time() < deadline:
        if not request_health(state['health_url'], state['instance']):
            try:
                os.remove(STATE_PATH)
            except FileNotFoundError:
                pass
            print('Local server stopped.')
            return 0
        time.sleep(0.25)
    raise RuntimeError('Server PID {} did not stop within 10 seconds.'.format(pid))


def main():
    parser = argparse.ArgumentParser(description='Manage the local Batman Far Stop Flask server.')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--serve', action='store_true', help=argparse.SUPPRESS)
    mode.add_argument('--stop', action='store_true')
    mode.add_argument('--status', action='store_true')
    args = parser.parse_args()
    if args.serve:
        serve()
        return 0
    if args.stop:
        return stop_server()
    if args.status:
        state = running_state()
        if state:
            print('Running at {}'.format(state['url']))
            return 0
        print('Not running.')
        return 1
    return start_server()


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, RuntimeError, sqlite3.Error, ValueError) as error:
        print('Local server error: {}'.format(error), file=sys.stderr)
        sys.exit(1)
