"""v0.1.8a persistent storage and non-destructive in-volume SQLite migration."""
import sqlite3
import pytest
from app import config, db


def test_all_artist_data_stays_under_download_and_separate_from_app():
    assert db.database_path() == config.DATA_DIR / 'artist-info' / 'bioscrapper.sqlite3'
    assert db.auth_path() == config.DATA_DIR / 'state' / 'credentials.json'
    assert (config.DATA_DIR / 'images').is_dir()
    assert (config.DATA_DIR / 'albums').is_dir()
    assert db.database_path().exists()


def test_migrates_previous_sqlite_without_touching_images_or_admin_keys():
    creds = db.credentials()
    old_path = config.DATA_DIR / 'state' / 'bioscrapper.sqlite3'
    new_path = db.database_path()
    with db.db() as conn:
        artist = db.upsert_artist(conn, 'Kyla', 25)
        conn.execute("INSERT INTO artist_information(artist_id,identity_source,section,data,source_url,fetched_at) VALUES (?,?,?,?,?,?)",
                     (artist,'kyla','biography','{"content":"Correct artist"}','https://www.last.fm/music/Kyla',123))
        conn.execute("INSERT INTO images(id,artist_id,source_page,source_image,identity_source,relative_path,sha256,mime,size_bytes,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                     ('img1',artist,'https://example.org/page','https://example.org/image',
                      'kyla','images/kyla/image1.jpg','sha','image/jpeg',55,123))
        conn.execute("INSERT INTO artist_identities(id,artist_id,label,disambiguation,musicbrainz_id,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
                     ('identity1',artist,'Kyla','British singer','b1cfbd77-bda6-4de8-a344-eb2f26c4f1ef',123,123))
        conn.execute("INSERT INTO identity_recordings(identity_id,provider,recording_id,title,title_key,isrcs,collected_at) VALUES (?,?,?,?,?,?,?)",
                     ('identity1','musicbrainz','record1','Do You Mind','do you mind','["EEHU32600841"]',123))
    new_path.replace(old_path)  # simulate a working v0.1.8 instance
    assert old_path.exists() and not new_path.exists()
    # An uncheckpointed WAL transaction must be included in the SQLite backup.
    with sqlite3.connect(str(old_path)) as connection:
        connection.execute('PRAGMA journal_mode=WAL')
        connection.execute('PRAGMA wal_autocheckpoint=0')
        connection.execute('INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)',('from_wal','preserved'))
        connection.commit()
        db.init_db()
    assert db.credentials()==creds
    assert old_path.exists(), 'keep the original as a rollback copy'
    assert new_path.exists()
    with db.db() as connection:
        assert connection.execute('SELECT data FROM artist_information WHERE artist_id=?',(artist,)).fetchone()['data']=='{"content":"Correct artist"}'
        assert connection.execute('SELECT relative_path FROM images WHERE artist_id=?',(artist,)).fetchone()['relative_path']=='images/kyla/image1.jpg'
        assert connection.execute('SELECT musicbrainz_id FROM artist_identities WHERE id=?',('identity1',)).fetchone()['musicbrainz_id'].startswith('b1cfbd77')
        assert connection.execute('SELECT isrcs FROM identity_recordings').fetchone()['isrcs']=='["EEHU32600841"]'
        assert connection.execute("SELECT value FROM settings WHERE key='from_wal'").fetchone()['value']=='preserved'
    db.init_db()  # rerunning must not duplicate or replace records
    with db.db() as connection:
        assert connection.execute('SELECT COUNT(*) FROM artists WHERE id=?',(artist,)).fetchone()[0]==1


def test_no_migration_if_target_exists_and_legacy_copy_left_untouched():
    new_path=db.database_path()
    old_path=config.DATA_DIR/'state'/'bioscrapper.sqlite3'
    old_path.write_bytes(b'stale original backup')
    with db.db() as conn:
        conn.execute('INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)',('marker','new database'))
    db.init_db()
    with db.db() as conn:
        assert conn.execute("SELECT value FROM settings WHERE key='marker'").fetchone()['value']=='new database'
    assert old_path.read_bytes()==b'stale original backup'


def test_invalid_legacy_is_not_deleted_or_replaced_with_new_empty_database():
    new_path=db.database_path()
    old_path=config.DATA_DIR/'state'/'bioscrapper.sqlite3'
    new_path.unlink()
    old_path.write_bytes(b'not a sqlite database')
    with pytest.raises(sqlite3.DatabaseError):
        db.init_db()
    assert old_path.read_bytes()==b'not a sqlite database'
    assert not new_path.exists()
    assert not list((config.DATA_DIR/'artist-info').glob('.migration-*.sqlite3'))
