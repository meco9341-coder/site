import getpass
import os
import sqlite3
from datetime import datetime

from dotenv import load_dotenv
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, 'database.sqlite3')


def create_backup():
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    backup_path = os.path.join(BASE_DIR, 'database.sqlite3.pre_admin_password_{}.bak'.format(stamp))
    source = sqlite3.connect(DB_PATH)
    target = sqlite3.connect(backup_path)
    try:
        source.backup(target)
        target.commit()
        result = target.execute('PRAGMA integrity_check').fetchone()[0]
        if result != 'ok':
            raise RuntimeError('The password-change backup failed its integrity check.')
    finally:
        target.close()
        source.close()
    return backup_path


def main():
    load_dotenv(os.path.join(BASE_DIR, '.env'), override=False)
    if not os.path.isfile(DB_PATH):
        raise SystemExit('The existing SQLite database was not found; no database was created.')

    email = input('Admin email [admin@batmanfarstop.local]: ').strip()
    if not email:
        email = 'admin@batmanfarstop.local'
    current_password = getpass.getpass('Current admin password: ')
    new_password = getpass.getpass('New admin password (at least 14 characters): ')
    confirmation = getpass.getpass('Confirm new admin password: ')
    if len(new_password) < 14:
        raise SystemExit('The new password must be at least 14 characters.')
    if new_password in {'Admin123!', 'admin', 'password'}:
        raise SystemExit('Choose a non-default password.')
    if new_password != confirmation:
        raise SystemExit('The new passwords do not match.')

    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    try:
        admin = db.execute(
            'SELECT id, password FROM users WHERE email=? AND role=?',
            (email, 'admin'),
        ).fetchone()
        if admin is None or not check_password_hash(admin['password'], current_password):
            raise SystemExit('Admin email or current password is incorrect; no changes were made.')

        backup_path = create_backup()
        try:
            db.execute('BEGIN IMMEDIATE')
            db.execute(
                'UPDATE users SET password=? WHERE id=? AND role=?',
                (generate_password_hash(new_password), admin['id'], 'admin'),
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
    finally:
        db.close()
    print('Administrator password changed. Backup: {}'.format(backup_path))


if __name__ == '__main__':
    main()
