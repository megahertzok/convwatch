"""Seals the recordings, transcripts and recaps of encrypted calls once the keys are protected, and undoes that when they are a
file again. New ones are sealed before they reach the disk (radio.py), so this is for what was there before.
"""
import json, os, threading, time

from core import P, Bad, db, keys, live, lock, log, q, rec_path, ring, save_keys
from keyring import MARK, SEAL, Shut

wake = threading.Event()
state = {"error": "", "busy": False}
PART = 50


def swap(path, turn):
    """Replace a file by its sealed or opened form. The old content is overwritten, as far as the disk allows that."""
    with open(path, "r+b") as old:
        was = old.read()
        new = turn(was)
        if new == was:
            return
        at = os.fstat(old.fileno())
        with open(path + ".part", "wb") as f:
            f.write(new)
            f.flush()
            os.fsync(f.fileno())
        if new.startswith(SEAL):
            with open(path + ".part", "rb") as f:
                if ring.unseal(f.read()) != was:
                    raise OSError("a sealed recording did not read back")
        os.utime(path + ".part", (at.st_atime, at.st_mtime))  # the cleanup goes by age
        os.replace(path + ".part", path)
        if new.startswith(SEAL):
            old.seek(0)
            old.write(bytes(len(was)))
            old.flush()
            os.fsync(old.fileno())


def recordings(where, turn, to):
    done = 0
    while rows := q(f"SELECT id,wav FROM calls WHERE {where} LIMIT {PART}"):
        for r in rows:
            with lock:  # nobody deletes it, or locks the keys, halfway
                if ring.locked:
                    return done
                path, now = rec_path(r["wav"]), to
                try:
                    if path:
                        swap(path, turn)
                except Shut:
                    now = 2  # sealed with a key that is gone
                db.execute("UPDATE calls SET sealed=? WHERE id=?", (now, r["id"]))
            done += 1
            time.sleep(.005)  # receiving goes first
        live.send({"t": "sealing"})
    return done


def texts(turn, only):
    """Everything written down about encrypted calls. "only" says which of the texts still have to be turned."""
    done = 0
    spots = (("texts", "call_id", ("text", "words"), "call_id IN (SELECT id FROM calls WHERE enc)"),
             ("recaps", "id", ("title", "text"), "EXISTS (SELECT 1 FROM json_each(recaps.calls) j JOIN calls c ON c.id=j.value WHERE c.enc)"),
             ("incident_items", "id", ("text",), "call_id IS NULL AND by='Claude' AND " + ("1" if turn == ring.clear else "EXISTS (SELECT 1 FROM recaps r, json_each(r.calls) j JOIN calls c ON c.id=j.value WHERE c.enc AND r.end=incident_items.at)")))
    for table, key, cols, enc in spots:
        for col in cols:
            last = 0
            while rows := q(f"SELECT {key} AS id,{col} AS t FROM {table} WHERE {key}>? AND {col}!='' AND substr({col},1,{len(MARK)}){only}? AND {enc} ORDER BY {key} LIMIT 200", last, MARK):
                last = rows[-1]["id"]
                with lock:
                    if ring.locked:
                        return done
                    for r in rows:
                        if (t := turn(r["t"])) is not None:
                            db.execute(f"UPDATE {table} SET {col}=? WHERE {key}=? AND {col}=?", (t, r["id"], r["t"]))
                            done += 1
    return done


def step(full=True):
    """Now and then for recordings that came in before their call was known to be encrypted, and in full after a change."""
    if ring.locked:
        return
    if ring.strict:
        q("PRAGMA secure_delete=ON")
        done = recordings("enc AND wav IS NOT NULL AND NOT sealed", ring.seal, 1)
        done += texts(ring.hide, "!=") if full or done else 0
        if done:
            finished()
        if done and not ring.locked:
            with lock:  # the database keeps old pages around, with the old texts in them
                room = os.statvfs(P(""))
                if room.f_bavail * room.f_frsize > 2 * os.path.getsize(P("calls.db")) + 2e8:
                    db.execute("VACUUM")
                db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
    elif ring.vault:
        recordings("sealed=1", ring.unseal, 0)
        texts(ring.clear, "=")
        with lock:
            if not ring.strict and not db.execute("SELECT 1 FROM calls WHERE sealed=1 LIMIT 1").fetchone():
                ring.vault = ring.vault_id = None
                save_keys()
        finished()


def finished():
    live.send({"t": "settings"})


def loop():
    full = True
    while True:
        try:
            state["busy"] = True
            step(full)
            state["error"] = ""
        except Exception as e:  # a full disk must not end the thread
            log("sealing:", repr(e))
            state["error"] = "The disk is full." if isinstance(e, OSError) and e.errno == 28 else "Something went wrong while writing. It tries again every few minutes."
        state["busy"] = False
        full = wake.wait(300 if state["error"] else 30) or bool(state["error"])
        wake.clear()


def lose():
    """The passphrase is lost: what was sealed with it can never be opened, so it goes. Recordings of clear calls stay."""
    with lock:
        rows = q("SELECT id,wav FROM calls WHERE sealed")
        for r in rows:
            if path := rec_path(r["wav"]):
                os.remove(path)
        db.execute("UPDATE calls SET wav=NULL,sealed=0 WHERE sealed")
        db.execute(f"DELETE FROM texts WHERE substr(text,1,{len(MARK)})=? OR substr(words,1,{len(MARK)})=?", (MARK, MARK))
        db.execute(f"DELETE FROM recaps WHERE substr(text,1,{len(MARK)})=? OR substr(title,1,{len(MARK)})=?", (MARK, MARK))
        db.execute(f"DELETE FROM incident_items WHERE call_id IS NULL AND substr(text,1,{len(MARK)})=?", (MARK,))
    return len(rows)


def fits(d):
    """Refuse to restore keys from a backup that would leave the recordings here without the key that opens them."""
    ring_there = d["files"].get("keyring.json")
    if ring_there and ring.vault_id and ring_there.get("vault_id") != ring.vault_id and q("SELECT 1 FROM calls WHERE sealed=1 LIMIT 1"):
        raise Bad("The keys in that backup do not open the locked recordings on this computer. Untick the keys, or first choose As a file under Encryption keys and wait until the recordings are unlocked.")
